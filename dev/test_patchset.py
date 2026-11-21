"""Edge-case tests for selector.patchset against real git diffs (host-side)."""
import os, subprocess, sys, tempfile
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from selector import patchset

def git(repo, *a, **kw):
    return subprocess.run(["git", "-c", "core.autocrlf=false", *a], cwd=repo, capture_output=True, check=True, **kw).stdout

def case(name, setup, change):
    with tempfile.TemporaryDirectory() as d:
        repo = Path(d)
        git(repo, "init", "-q")
        git(repo, "config", "user.email", "x@x"); git(repo, "config", "user.name", "x")
        for p, c in setup.items():
            (repo / p).parent.mkdir(parents=True, exist_ok=True); (repo / p).write_bytes(c)
        git(repo, "add", "-A"); git(repo, "commit", "-qm", "base")
        base = {p: (repo / p).read_bytes() for p in setup}
        change(repo)
        git(repo, "add", "-A")
        diff = git(repo, "diff", "--cached", "-M", "--no-color")
        expected = {}
        for p in set(base) | {str(x.relative_to(repo)).replace(os.sep, "/") for x in repo.rglob("*") if x.is_file() and ".git" not in x.parts}:
            f = repo / p
            expected[p] = f.read_bytes() if f.exists() else None
        fps = patchset.parse(diff)
        got = dict((p, c) for p, c in base.items())
        for fp in fps:
            old = base.get(fp.old_path) if fp.old_path else None
            new = patchset.apply(old, fp)
            if fp.old_path and fp.old_path != fp.new_path:
                got[fp.old_path] = None
            if fp.new_path:
                got[fp.new_path] = new
        ok = all(got.get(p) == expected.get(p) for p in set(got) | set(expected))
        print(("PASS" if ok else "FAIL"), name, [(fp.old_path, fp.new_path, fp.rename) for fp in fps])
        if not ok:
            for p in set(got) | set(expected):
                if got.get(p) != expected.get(p): print("   ", p, got.get(p), expected.get(p))
        return ok

body = b"".join(b"line %d\n" % i for i in range(1, 40))
results = [
    case("modify", {"a.py": body}, lambda r: (r / "a.py").write_bytes(body.replace(b"line 5\n", b"LINE 5\n"))),
    case("multi-hunk", {"a.py": body}, lambda r: (r / "a.py").write_bytes(body.replace(b"line 2\n", b"x\n").replace(b"line 35\n", b"y\nz\n"))),
    case("add file", {"a.py": body}, lambda r: (r / "b.py").write_bytes(b"X = 1\n")),
    case("delete file", {"a.py": body, "b.py": b"X = 1\n"}, lambda r: (r / "b.py").unlink()),
    case("rename", {"a.py": body}, lambda r: os.rename(r / "a.py", r / "c.py")),
    case("rename+modify", {"a.py": body}, lambda r: ((r / "c.py").write_bytes(body.replace(b"line 9\n", b"nine\n")), (r / "a.py").unlink())),
    case("no eol old", {"a.py": body + b"tail"}, lambda r: (r / "a.py").write_bytes(body + b"tail2")),
    case("add eol", {"a.py": body + b"tail"}, lambda r: (r / "a.py").write_bytes(body + b"tail\n")),
    case("remove eol", {"a.py": body}, lambda r: (r / "a.py").write_bytes(body[:-1])),
    case("crlf", {"a.py": body.replace(b"\n", b"\r\n")}, lambda r: (r / "a.py").write_bytes(body.replace(b"\n", b"\r\n").replace(b"line 7", b"seven"))),
    case("insert at top", {"a.py": body}, lambda r: (r / "a.py").write_bytes(b"# c\n" + body)),
    case("append at end", {"a.py": body}, lambda r: (r / "a.py").write_bytes(body + b"more\n")),
    case("empty to content", {"a.py": b""}, lambda r: (r / "a.py").write_bytes(b"x\n")),
    case("nested dir new", {"a.py": body}, lambda r: ((r / "d/e").mkdir(parents=True), (r / "d/e/f.sql").write_bytes(b"SELECT 1;\n"))),
]
print("all passed" if all(results) else "FAILURES")
