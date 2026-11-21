"""Evaluate the planner against ground-truth labels, on the host, in seconds.

  python dev/eval.py <map.json.gz> <sqlglot_checkout> <commits_dir> <labels.json> [--verbose]

labels.json: either the organizers' answers.json ({"commits": {id: {"failing": [...]}}})
or a label.py output (same shape). For each commit:

  MISS       a failing test outside certain ∪ candidates (verification cannot save it)
  sim        simulated ms assuming verification keeps exactly the failing light tests
  verify_s   recorded seconds of light candidates that would be run (CPU proxy)
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from selector.maps import Maps  # noqa: E402
from selector.planner import Selector  # noqa: E402
from selector import pack  # noqa: E402
from selector import policy  # noqa: E402

VERIFY_OVERHEAD_S = 1.0  # rough CPU of one pytest process start + collection


def bits(mask: int) -> set[int]:
    out = set()
    while mask:
        low = mask & -mask
        out.add(low.bit_length() - 1)
        mask ^= low
    return out


def main() -> None:
    map_path, repo, commits_dir, labels_path = map(Path, sys.argv[1:5])
    verbose = "--verbose" in sys.argv
    heavy_s = float(next((a.split("=")[1] for a in sys.argv if a.startswith("--heavy=")), 1.0))
    def_budget = float(next((a.split("=")[1] for a in sys.argv if a.startswith("--def=")), 3.0))
    overhead = float(next((a.split("=")[1] for a in sys.argv if a.startswith("--overhead=")), 1.5))
    p_pass = float(next((a.split("=")[1] for a in sys.argv if a.startswith("--ppass=")), 0.5))
    max_run = float(next((a.split("=")[1] for a in sys.argv if a.startswith("--maxrun=")), 8.0))
    costs = policy.Costs(overhead, p_pass, max_run)
    tests_path = ROOT / "blast-radius-sample" / "sample" / "tests.json"
    tests = json.loads(tests_path.read_text())["tests"]
    durations = {t["number"]: t["seconds"] for t in tests}
    dms = {t["number"]: int(t["seconds"] * 1000 + 0.5) for t in tests}
    by_number = {t["number"]: t for t in tests}
    labels = json.loads(labels_path.read_text())["commits"]
    maps = Maps(map_path)
    sel = Selector(maps, repo, heavy_s, durations, def_budget)
    unknown = 0
    for n in maps.missing + maps.failed_pristine:
        unknown |= 1 << n

    tot_sim = tot_oracle = tot_verify = 0
    misses = 0
    jobs = 0
    for patch in sorted(commits_dir.glob("*.patch")):
        cid = patch.stem
        if cid not in labels or labels[cid].get("failing") is None:
            continue
        failing = set(labels[cid]["failing"])
        plan = sel.plan(patch.read_bytes())
        run_s = maps.run_s
        if plan.everything:
            selected = set(durations)
            verify_set = []
        else:
            cands = plan.candidates | (unknown if (plan.candidates or plan.certain) else 0)
            base = policy.bits(plan.certain)
            light_l = policy.bits(cands & ~plan.certain)
            if plan.unverifiable:
                base, light_l = base + light_l, []
            include, verify_set = policy.decide(base, light_l, dms, run_s, costs)
            selected = set(include) | (set(verify_set) & failing)
            missed = failing - set(include) - set(verify_set)
            if missed:
                misses += 1
                print(f"MISS {cid}: {len(missed)} tests not candidates: "
                      f"{[by_number[n]['id'] for n in sorted(missed)][:5]}")
                print(f"     reasons: {plan.reasons}")
                selected |= missed
        light_cands = set(verify_set)
        sim = pack.cost_ms(pack.pack(sorted(selected), dms), dms)
        oracle = pack.cost_ms(pack.pack(sorted(failing), dms), dms)
        vs = sum(maps.run_s.get(n, 10.0) for n in light_cands) + (overhead if light_cands else 0)
        if light_cands:
            jobs += 1
        tot_sim += sim
        tot_oracle += oracle
        tot_verify += vs
        if verbose or sim - oracle > 3000:
            print(f"{cid}: fail={len(failing)} sel={len(selected)} light_cands={len(light_cands)} "
                  f"sim={sim / 1000:.1f}s oracle={oracle / 1000:.1f}s verify={vs:.1f}s "
                  f"{'EVERYTHING ' if plan.everything else ''}| {'; '.join(plan.reasons)[:300]}")
    n = len([c for c in labels if labels[c].get("failing") is not None])
    print(f"\ncommits={n} misses={misses} sim={tot_sim / 1000:.1f}s oracle={tot_oracle / 1000:.1f}s "
          f"verify_test_s={tot_verify:.1f} verify_jobs={jobs} "
          f"est_total={(tot_sim / 1000) + tot_verify + 300 * misses:.1f}s")


if __name__ == "__main__":
    main()
