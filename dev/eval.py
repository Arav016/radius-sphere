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


_HOST_FP: dict = {}
FP_MIN_GAIN_MS = 4000


def narrow_on_host(plan, maps, repo: Path, dms, cid) -> None:
    """eval-only twin of main.narrow_definitions: fingerprint a patched copy
    of the host checkout against the host's own pristine fingerprint."""
    import os
    import shutil
    import subprocess
    import tempfile
    from selector import attrs as attr_rule
    from selector import fingerprint as fpmod

    def cost(mask):
        nums = sorted(bits(mask))
        return pack.cost_ms(pack.pack(nums, dms), dms) if nums else 0

    index = attr_rule.AttrIndex(maps.attr, maps)
    low = attr_rule.lower_bound(index, plan.def_targets)
    if low is None:
        return
    gain = cost(plan.candidates | plan.certain) - cost(plan.base_candidates | plan.certain | low)
    if gain < FP_MIN_GAIN_MS:
        return
    plan.reasons.insert(0, "[fingerprinted]")

    def run(root):
        out = tempfile.mktemp(suffix=".json")
        un = out + ".un"
        Path(un).write_text(json.dumps(index.unstable))
        env = dict(os.environ, PYTHONHASHSEED="0", PYTHONDONTWRITEBYTECODE="1")
        env.pop("PYTHONPATH", None)
        code = ("import sys; sys.path.insert(0, sys.argv[1]); sys.argv = [sys.argv[0]] + sys.argv[2:]; "
                "from selector import fingerprint as f; f.main()")
        subprocess.run([sys.executable, "-I", "-c", code, str(ROOT), str(root), out, un], cwd=str(root),
                       env=env, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=120)
        d = json.loads(Path(out).read_text())
        os.unlink(out); os.unlink(un)
        return d

    if "pristine" not in _HOST_FP:
        _HOST_FP["pristine"] = run(repo.resolve())
    tmp = Path(tempfile.mkdtemp())
    try:
        shutil.copytree(repo / "sqlglot", tmp / "sqlglot", ignore=shutil.ignore_patterns("__pycache__"))
        for path, content in plan.files.items():
            if not path.startswith("sqlglot/"):
                continue
            target = tmp / path
            if content is None:
                target.unlink(missing_ok=True)
            else:
                target.parent.mkdir(parents=True, exist_ok=True)
                target.write_bytes(content)
        new = run(tmp)
    finally:
        shutil.rmtree(tmp, ignore_errors=True)
    delta = fpmod.diff(_HOST_FP["pristine"], new)
    mask, why = attr_rule.refine(index, delta, plan.changed_lines)
    if mask is None:
        plan.reasons.append(f"[attrs kept: {why}]")
        return
    before = bin(plan.def_mask).count("1")
    plan.narrow_definitions(mask)
    plan.import_check.clear()
    plan.reasons.insert(0, f"[attrs {before}->{bin(mask).count('1')}: {why}]")


def main() -> None:
    map_path, repo, commits_dir, labels_path = map(Path, sys.argv[1:5])
    verbose = "--verbose" in sys.argv
    attrs_on = "--attrs" in sys.argv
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
        if attrs_on and maps.attr and not plan.everything and plan.def_mask and plan.defs_in_package:
            narrow_on_host(plan, maps, repo, dms, cid)
        run_s = maps.run_s
        if plan.everything:
            selected = set(durations)
            verify_set = []
        else:
            include, verify_set, subsets = policy.choose(plan, maps, dms, costs, unknown)
            run_s = dict(maps.run_s)
            for n, q in subsets.items():
                run_s[n] = maps.split[n].cost(q)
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
        vs = sum(run_s.get(n, 10.0) for n in light_cands) + (overhead if light_cands else 0)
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
