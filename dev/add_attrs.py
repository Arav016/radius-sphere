"""Merge dev/attr_probe.py output and the pristine fingerprint into a map.
Run in the br-dev image (same Python as scoring):

  python dev/add_attrs.py <map.json.gz> <probe_dir> <tests.json> <sqlglot_root> <out.json.gz>

Tests whose probe run failed or is missing go into "bad" (always included
when the attribute rule narrows a commit).
"""

from __future__ import annotations

import glob
import gzip
import json
import os
import subprocess
import sys
import tempfile
from pathlib import Path

APP = Path(__file__).resolve().parents[1]
if not (APP / "selector").exists():
    APP = Path("/app")
sys.path.insert(0, str(APP))

from selector import fingerprint as fpmod  # noqa: E402


def run_fp(root: str, unstable: list[str]) -> dict:
    with tempfile.TemporaryDirectory() as d:
        out = os.path.join(d, "fp.json")
        un = os.path.join(d, "un.json")
        Path(un).write_text(json.dumps(unstable))
        code = ("import sys; sys.path.insert(0, sys.argv[1]); sys.argv = [sys.argv[0]] + sys.argv[2:]; "
                "from selector import fingerprint as f; f.main()")
        env = dict(os.environ, PYTHONHASHSEED="0", PYTHONDONTWRITEBYTECODE="1")
        env.pop("PYTHONPATH", None)
        subprocess.run([sys.executable, "-I", "-c", code, str(APP), root, out, un], cwd=root, env=env, check=True,
                       stdout=subprocess.DEVNULL)
        return json.loads(Path(out).read_text())


def main() -> None:
    map_path, probe, tests_path, root, out_path = sys.argv[1:6]
    data = json.loads(gzip.decompress(Path(map_path).read_bytes()))
    tests = json.loads(Path(tests_path).read_text())["tests"]
    number = {t["id"]: t["number"] for t in tests}

    setup, names, mro = set(), set(), {}
    for f in glob.glob(os.path.join(probe, "setup.*.json")):
        d = json.loads(Path(f).read_text())
        setup.update(d["setup"])
        names.update(d["names"])
        if d["eager_failed"]:
            print("WARNING eager import failed:", d["eager_failed"])
    reads: dict[str, int] = {}
    bad = 0
    seen = set()
    failed = []
    for f in glob.glob(os.path.join(probe, "t.*.json")):
        d = json.loads(Path(f).read_text())
        n = number.get(d["nodeid"])
        if n is None:
            continue
        seen.add(n)
        mro.update(d.get("mro", {}))
        if d["failed"] or d["reads"] is None:
            bad |= 1 << n
            failed.append(d["nodeid"])
            continue
        bit = 1 << n
        for key in d["reads"]:
            reads[key] = reads.get(key, 0) | bit
    for n in range(data["n"]):
        if n not in seen:
            bad |= 1 << n
    # tests that start other processes: their reads there are not recorded
    import ast as _ast
    spawners = []
    for t in tests:
        f = Path(root, t["file"])
        name = t["id"].split("::")[-1].split("[")[0]
        try:
            tree = _ast.parse(f.read_text(encoding="utf-8"))
        except (OSError, SyntaxError):
            continue
        for node in _ast.walk(tree):
            if isinstance(node, (_ast.FunctionDef, _ast.AsyncFunctionDef)) and node.name == name:
                src = _ast.dump(node)
                if any(w in src for w in ("subprocess", "Popen", "'system'", "'fork'")):
                    bad |= 1 << t["number"]
                    spawners.append(t["id"])
    print("tests that spawn processes (always included):", spawners)
    print(f"{len(seen)} tests probed, {len(failed)} failed: {failed[:8]}, "
          f"{data['n'] - len(seen)} missing; {len(reads)} read keys; {len(setup)} setup reads")

    # pristine fingerprint. Entries that change under semantically empty
    # perturbations (other paths, recompiles) are hashed as bags; those still
    # changing are volatile (always treated as changed).
    stab_out = os.path.join(tempfile.mkdtemp(), "stab.json")
    subprocess.run([sys.executable, str(APP / "dev" / "fp_stability.py"), root, stab_out, "6"], check=True)
    stab = json.loads(Path(stab_out).read_text())
    unstable, volatile = stab["unstable"], stab["volatile"]
    fp1, fp2 = run_fp(root, unstable), run_fp(root, unstable)
    still = fpmod.diff(fp1, fp2)
    vol = set(volatile)
    still["attrs"] = [x for x in still["attrs"] if f"{x[0]}|{x[1]}" not in vol]
    still["globals"] = [x for x in still["globals"] if f"{x[0]}|{x[1]}" not in vol]
    if still["attrs"] or still["globals"] or still["classes"]:
        raise SystemExit(f"still unstable in place: {still['attrs'][:5]} {still['globals'][:5]}")
    print(f"fingerprint: {len(fp1['classes'])} classes, unstable {len(unstable)}, volatile {volatile}, "
          f"cpu {fp1['cpu']:.2f}s")

    import ast
    static_loads = set()
    for sub in ("sqlglot", "tests"):
        for f in Path(root, sub).rglob("*.py"):
            try:
                tree = ast.parse(f.read_text(encoding="utf-8"))
            except (SyntaxError, UnicodeDecodeError):
                continue
            for node in ast.walk(tree):
                if isinstance(node, ast.Attribute) and isinstance(node.ctx, ast.Load):
                    static_loads.add(node.attr)

    sets = data["sets"]
    index = {h: i for i, h in enumerate(sets)}

    def idx(mask: int) -> int:
        h = format(mask, "x")
        i = index.get(h)
        if i is None:
            i = index[h] = len(sets)
            sets.append(h)
        return i

    fp1.pop("cpu", None)
    data["attr"] = {
        "names": sorted(names),
        "reads": {k: idx(m) for k, m in sorted(reads.items())},
        "setup": sorted(setup),
        "mro": mro,
        "fp": fp1,
        "unstable": unstable,
        "volatile": volatile,
        "static_loads": sorted(static_loads),
        "bad": format(bad, "x"),
    }
    Path(out_path).write_bytes(gzip.compress(json.dumps(data, separators=(",", ":")).encode(), 9))
    print(f"wrote {out_path} ({os.path.getsize(out_path) / 1e6:.2f} MB)")


if __name__ == "__main__":
    main()
