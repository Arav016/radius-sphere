"""Compare selector.patchset.apply against `git apply` byte-for-byte on a directory of patches."""
import subprocess, sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from selector import patchset

repo = Path(sys.argv[1]); patches = sorted(Path(sys.argv[2]).glob("*.patch"))
bad = 0
for p in patches:
    data = p.read_bytes()
    fps = patchset.parse(data)
    mine = {}
    for fp in fps:
        old = (repo / fp.old_path).read_bytes() if fp.old_path else None
        mine[fp.path] = patchset.apply(old, fp)
    r = subprocess.run(["git", "apply", str(p.resolve())], cwd=repo, capture_output=True, text=True)
    if r.returncode:
        print(p.stem, "git apply failed:", r.stderr.strip()); bad += 1; continue
    for path, content in mine.items():
        f = repo / path
        ref = f.read_bytes() if f.exists() else None
        if ref != content:
            print(p.stem, "MISMATCH", path); bad += 1
    subprocess.run(["git", "checkout", "-q", "--", "."], cwd=repo)
    subprocess.run(["git", "clean", "-qfd"], cwd=repo)
    ins = {fp.path: (sorted(fp.changed_old_lines()), sorted(fp.insertion_points())) for fp in fps}
    print(p.stem, "ok", ins)
print("bad", bad)
