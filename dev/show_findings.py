"""Print analyzer findings for each patch (host-side debugging aid)."""
import sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from selector import patchset, analyze

repo = Path(sys.argv[1])
for p in sorted(Path(sys.argv[2]).glob("*.patch")):
    for fp in patchset.parse(p.read_bytes()):
        if not fp.path.endswith(".py"):
            print(p.stem, fp.path, "-> data file"); continue
        old = (repo / fp.old_path).read_bytes()
        new = patchset.apply(old, fp)
        fs = analyze.analyze_python(fp.path, old, new, fp.changed_old_lines(), fp.insertion_points(),
                                    fp.changed_new_lines(), fp.replaced_new_lines())
        print(p.stem, fp.path, "->", [(f.kind, sorted(f.lines)[:6] if f.lines else f.owner, sorted(f.names), f.why) for f in fs] or "NO-OP (AST equal)")
