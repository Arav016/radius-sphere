"""Find fingerprint entries that change when nothing semantic changes: copies of
the checkout at different paths, with and without bytecode, with comment-only
edits to random modules. Usage: python dev/fp_stability.py <sqlglot_root> <out.json> [rounds]"""
import json, os, random, shutil, subprocess, sys, tempfile
from pathlib import Path
APP = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(APP))
from selector import fingerprint as fpmod

def run(root, unstable):
    out = tempfile.mktemp(suffix=".json"); un = out + ".un"
    Path(un).write_text(json.dumps(sorted(unstable)))
    env = dict(os.environ, PYTHONHASHSEED="0"); env.pop("PYTHONPATH", None)
    code = ("import sys; sys.path.insert(0, sys.argv[1]); sys.argv=[sys.argv[0]]+sys.argv[2:]; "
            "from selector import fingerprint as f; f.main()")
    subprocess.run([sys.executable, "-I", "-c", code, str(APP), str(root), out, un], cwd=str(root), env=env,
                   stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, check=True)
    d = json.loads(Path(out).read_text()); os.unlink(out); os.unlink(un); return d

def perturbed(src, rng, k):
    base = Path(tempfile.mkdtemp(prefix="x" * rng.randint(1, 30)))
    root = base / ("r" * rng.randint(1, 20))
    shutil.copytree(Path(src) / "sqlglot", root / "sqlglot",
                    ignore=None if rng.random() < 0.5 else shutil.ignore_patterns("__pycache__"))
    mods = sorted((root / "sqlglot").rglob("*.py"))
    for f in rng.sample(mods, k):
        f.write_text(f.read_text(encoding="utf-8") + "\n# perturbation\n", encoding="utf-8")
        pyc = f.parent / "__pycache__"
        for p in pyc.glob(f.stem + ".*.pyc") if pyc.exists() else []:
            p.unlink()
    return base, root

def main():
    src, out = sys.argv[1], sys.argv[2]
    rounds = int(sys.argv[3]) if len(sys.argv) > 3 else 4
    rng = random.Random(1)
    ref = run(Path(src).resolve(), set())
    unstable = set()
    for i in range(rounds):
        base, root = perturbed(src, rng, rng.randint(0, 3))
        d = fpmod.diff(ref, run(root, set()))
        shutil.rmtree(base, ignore_errors=True)
        unstable |= {f"{c}|{a}" for c, a, *_ in d["attrs"]} | {f"{m}|{k}" for m, k, *_ in d["globals"]}
        print("round", i, "unstable so far", len(unstable), flush=True)
    ref2 = run(Path(src).resolve(), unstable)
    volatile = set()
    for i in range(rounds):
        base, root = perturbed(src, rng, rng.randint(0, 3))
        d = fpmod.diff(ref2, run(root, unstable))
        shutil.rmtree(base, ignore_errors=True)
        volatile |= {f"{c}|{a}" for c, a, *_ in d["attrs"]} | {f"{m}|{k}" for m, k, *_ in d["globals"]}
        print("bag round", i, "volatile so far", sorted(volatile), flush=True)
    Path(out).write_text(json.dumps({"unstable": sorted(unstable), "volatile": sorted(volatile)}, indent=1))

if __name__ == "__main__":
    main()
