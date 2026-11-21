"""For a corpus: which commits does the attribute rule narrow, to what.
Writes <out>.json: {"only": {cid: [test ids the old rule selects]},
"narrowed": {cid: [test numbers kept]}} for LABEL_ONLY_JSON labeling and checking.

  python dev/attr_validate.py <map> <sqlglot> <commits_dir> <out.json> [--all]
"""
import json, sys
from pathlib import Path
ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT)); sys.path.insert(0, str(ROOT / "dev"))
import eval as ev
from selector.maps import Maps
from selector.planner import Selector

def main():
    map_path, repo, cdir, out = map(Path, sys.argv[1:5])
    tests = json.loads((ROOT / "blast-radius-sample/sample/tests.json").read_text())["tests"]
    ids = {t["number"]: t["id"] for t in tests}
    dms = {t["number"]: int(t["seconds"] * 1000 + .5) for t in tests}
    maps = Maps(map_path)
    sel = Selector(maps, repo, 1.0, {t["number"]: t["seconds"] for t in tests}, 3.0)
    if "--all" in sys.argv:
        ev.FP_MIN_GAIN_MS = -1
    only, narrowed = {}, {}
    for p in sorted(cdir.glob("*.patch")):
        plan = sel.plan(p.read_bytes())
        if plan.everything or not plan.def_mask:
            continue
        old = plan.candidates | plan.certain
        ev.narrow_on_host(plan, maps, repo, dms, p.stem)
        new = plan.candidates | plan.certain
        if new != old:
            only[p.stem] = [ids[n] for n in sorted(ev.bits(old))]
            narrowed[p.stem] = sorted(ev.bits(new))
            print(p.stem, len(ev.bits(old)), "->", len(ev.bits(new)), plan.reasons[0][:120], flush=True)
        elif plan.reasons and plan.reasons[-1].startswith("[attrs kept"):
            print(p.stem, "kept:", plan.reasons[-1][:150], flush=True)
    out.write_text(json.dumps({"only": only, "narrowed": narrowed}))

main()
