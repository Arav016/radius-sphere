"""Blast Radius selector: for each commit, print which tests to run and how to
split them across workers. Logs go to stderr; stdout carries only answers.

Pipeline per commit:
  1. plan     static analysis + maps -> candidate tests (select.py)
  2. verify   run the cheap candidates on the patched tree; keep real failures
  3. include  heavy candidates (too expensive to run here) as they are
  4. pack     split across workers to minimise the simulated time

Every failure mode degrades toward running more tests, never fewer.
"""

from __future__ import annotations

import json
import os
import sys
import time
import traceback
from collections import deque
from pathlib import Path

APP = Path(__file__).resolve().parent.parent
DATA = Path(os.environ.get("BR_DATA", "/data"))
PRISTINE = Path(os.environ.get("BR_SQLGLOT", "/opt/sqlglot"))
MAP_PATH = Path(os.environ.get("BR_MAP", str(APP / "map" / "blast_map.json.gz")))
TMP = Path(os.environ.get("BR_TMP", "/tmp"))
BUDGET = float(os.environ.get("BR_BUDGET", "150"))  # wall seconds for the whole batch
HEAVY_SECONDS = float(os.environ.get("BR_HEAVY", "1.0"))
DEF_BUDGET = float(os.environ.get("BR_DEF_BUDGET", "3.0"))
PER_TEST_TIMEOUT = float(os.environ.get("BR_TEST_TIMEOUT", "20"))
OVERHEAD_S = float(os.environ.get("BR_OVERHEAD", "1.5"))
P_PASS = float(os.environ.get("BR_PPASS", "0.5"))
MAX_RUN_S = float(os.environ.get("BR_MAX_RUN", "8"))
WORKERS = int(os.environ.get("BR_PARALLEL", "2"))
# Heavy-test bet (see policy._bet): tests at least this long are dropped when
# every light candidate passes here. "off" disables it.
_BET = os.environ.get("BR_BET_SECONDS", "off")
BET_MS = None if _BET == "off" else int(float(_BET) * 1000)
BET_BUDGET = float(os.environ.get("BR_BET_BUDGET", "3.0"))  # CPU s of light evidence per commit
# Heavy-test proxies (a calculated risk, see policy.choose and the verify
# plugin): a heavy test is verified through a scaled-down copy of itself and
# included only if that fails. "off" includes heavy tests whole as before.
PROXIES_ON = os.environ.get("BR_PROXIES", "on") != "off"
# nodeid -> (proxy name, CPU seconds of running it here)
HEAVY_PROXIES = {
    "tests/test_parser.py::TestParser::test_max_nodes": ("max_nodes", 1.2),
    "tests/test_generator.py::TestGenerator::test_generator_memory": ("generator_memory", 2.4),
}


def log(*args) -> None:
    print(*args, file=sys.stderr, flush=True)


def main() -> int:
    # Anything that writes to fd 1 (a library, a stray print) lands on stderr.
    answer_fd = os.dup(1)
    os.dup2(2, 1)
    sys.stdout = sys.stderr

    start = time.monotonic()
    tests = json.loads((DATA / "tests.json").read_text())["tests"]
    by_number = {t["number"]: t for t in tests}
    duration_ms = {t["number"]: int(t["seconds"] * 1000 + 0.5) for t in tests}
    all_numbers = sorted(by_number)
    patches = sorted((DATA / "commits").glob("*.patch"))
    commit_ids = [p.stem for p in patches]
    answers: dict[str, list[int]] = {}

    try:
        sys.path.insert(0, str(APP))
        from selector.maps import Maps
        from selector.planner import Plan, Selector
        from selector import pack as packing
        from selector import policy, verify

        maps = Maps(MAP_PATH)
        if maps.n != len(tests):
            raise RuntimeError(f"map has {maps.n} tests, tests.json has {len(tests)}")
        durations = {t["number"]: t["seconds"] for t in tests}
        selector = Selector(maps, PRISTINE, HEAVY_SECONDS, durations, DEF_BUDGET)
        heavy = selector.heavy_mask
        # Tests the map knows nothing reliable about are always candidates.
        unknown = 0
        for n in list(maps.missing) + list(maps.failed_pristine):
            unknown |= 1 << n
        log(f"loaded map in {time.monotonic() - start:.2f}s; {len(patches)} commits")

        plans: dict[str, Plan] = {}
        for p in patches:
            try:
                plan = selector.plan(p.read_bytes())
            except Exception:  # noqa: BLE001
                log(f"{p.stem}: planning crashed\n{traceback.format_exc()}")
                plan = Plan(everything=True)
            plans[p.stem] = plan
            log(f"{p.stem}: {'; '.join(plan.reasons)[:400]}")

        def bits(mask: int) -> list[int]:
            out = []
            while mask:
                low = mask & -mask
                out.append(low.bit_length() - 1)
                mask ^= low
            return out

        costs = policy.Costs(OVERHEAD_S, P_PASS, MAX_RUN_S)
        if maps.attr:
            try:
                narrow_definitions(plans, maps, duration_ms, verify, start)
            except Exception:  # noqa: BLE001 - keep the plans as they are
                log(f"definition narrowing crashed\n{traceback.format_exc()}")
        proxies = None
        if PROXIES_ON:
            proxies = {t["number"]: HEAVY_PROXIES[t["id"]] for t in tests if t["id"] in HEAVY_PROXIES}
        jobs = []
        for cid, plan in plans.items():
            if plan.everything:
                answers[cid] = all_numbers
                continue
            include, to_verify, subsets, bet = policy.choose(plan, maps, duration_ms, costs, unknown, BET_MS, BET_BUDGET,
                                                             proxies)
            answers[cid] = include
            if bet:
                log(f"{cid}: bet - {len(bet)} heavy test(s) only if one of {len(to_verify)} light fails")
            verify_mask = 0
            for n in to_verify:
                verify_mask |= 1 << n
            if not plan.unverifiable and (to_verify or plan.import_check):
                jobs.append((cid, verify_mask, subsets, bet))
            elif bet:  # cannot verify: the bet is off
                answers[cid] = sorted(set(include) | set(bet) | set(to_verify))
            if subsets:
                log(f"{cid}: verifying {len(subsets)} heavy test(s) on a subset or proxy: "
                    + ", ".join(f"{by_number[n]['id'].rsplit('::', 1)[1]}[{q if isinstance(q, str) else bin(q).count('1')}"
                                f"/{'proxy' if isinstance(q, str) else maps.split[n].n}]" for n, q in subsets.items()))

        clock = verify.Clock(BUDGET - (time.monotonic() - start))
        jobs.sort(key=lambda job: -sum(maps.run_s.get(n, 1.0) for n in bits(job[1]) if n not in job[2]))

        third_party = set()
        for cid, mask, _subsets, _bet in jobs:
            files = {by_number[n]["file"] for n in bits(mask)}
            if files & {"tests/test_optimizer.py", "tests/test_executor.py"}:
                third_party.add("duckdb")
            if "tests/test_executor.py" in files:
                third_party.update({"numpy", "pandas"})
        if jobs:
            t0 = time.monotonic()
            verify.preload(sorted(third_party))
            log(f"preloaded pytest + {sorted(third_party)} in {time.monotonic() - t0:.2f}s")
        results = run_jobs(jobs, plans, by_number, maps, verify, clock, bits)
        for cid, failing in results.items():
            answers[cid] = sorted(set(answers[cid]) | failing)

        lines = []
        for cid in commit_ids:
            workers = packing.pack(answers.get(cid, all_numbers), duration_ms)
            lines.append(json.dumps({"commit": cid, "workers": workers}, separators=(",", ":")))
    except Exception:  # noqa: BLE001 - last resort: run everything everywhere
        log(f"selector crashed, falling back to all tests\n{traceback.format_exc()}")
        workers = _fallback_pack(all_numbers, duration_ms)
        lines = [json.dumps({"commit": cid, "workers": workers}, separators=(",", ":"))
                 for cid in commit_ids]

    payload = ("\n".join(lines) + "\n").encode() if lines else b""
    view = memoryview(payload)
    while view:
        written = os.write(answer_fd, view)
        view = view[written:]
    try:
        import resource
        own = resource.getrusage(resource.RUSAGE_SELF)
        kids = resource.getrusage(resource.RUSAGE_CHILDREN)
        cpu = own.ru_utime + own.ru_stime + kids.ru_utime + kids.ru_stime
        log(f"done in {time.monotonic() - start:.1f}s wall, {cpu:.2f}s CPU (self+children)")
    except Exception:  # noqa: BLE001
        log(f"done in {time.monotonic() - start:.1f}s")
    return 0


FP_MIN_GAIN_MS = float(os.environ.get("BR_FP_MIN_GAIN", "4000"))
FP_TIMEOUT = float(os.environ.get("BR_FP_TIMEOUT", "40"))


def narrow_definitions(plans, maps, duration_ms, verify, start) -> None:
    """Class-level changes: fingerprint the patched tree's classes and keep
    only tests that read an attribute whose value changed (selector/attrs.py).
    Only where the class-level tests are worth more than a fingerprint."""
    from selector import attrs as attr_rule
    from selector import pack as packing

    index = attr_rule.AttrIndex(maps.attr, maps)

    def cost(mask: int) -> int:
        nums = []
        while mask:
            low = mask & -mask
            nums.append(low.bit_length() - 1)
            mask ^= low
        if not nums:
            return 0
        return packing.cost_ms(packing.pack(nums, duration_ms), duration_ms)

    todo = []
    for cid, plan in plans.items():
        if plan.everything or plan.unverifiable or not plan.def_mask or not plan.defs_in_package:
            continue
        low = attr_rule.lower_bound(index, plan.def_targets)
        if low is None:
            continue
        full = cost(plan.candidates | plan.certain)
        gain = full - cost(plan.base_candidates | plan.certain | low)
        if gain >= FP_MIN_GAIN_MS:
            todo.append((gain, cid))
    todo.sort(reverse=True)
    pending = deque(cid for _, cid in todo)
    active: dict = {}
    deadline = time.monotonic() + min(60.0, max(0.0, BUDGET * 0.35 - (time.monotonic() - start)))
    while pending or active:
        while pending and len(active) < max(1, WORKERS) and time.monotonic() < deadline:
            cid = pending.popleft()
            plan = plans[cid]
            try:
                farm = verify.build_tree(PRISTINE, plan.files, TMP)
            except Exception:  # noqa: BLE001
                continue
            out = str(farm) + ".fp.json"
            proc = attr_rule.start_fingerprint(str(APP), str(farm), out, index.unstable)
            active[cid] = (proc, farm, out, time.monotonic())
        if not active:
            break
        time.sleep(0.05)
        for cid, (proc, farm, out, t0) in list(active.items()):
            timed_out = time.monotonic() - t0 > FP_TIMEOUT
            if proc.poll() is None and not timed_out:
                continue
            if proc.poll() is None:
                proc.kill()
                proc.wait()
            del active[cid]
            try:
                if proc.returncode == 0 and os.path.exists(out):
                    new = json.loads(Path(out).read_text())
                    from selector import fingerprint as fpmod
                    delta = fpmod.diff(index.fp, new)
                    mask, why = attr_rule.refine(index, delta, plans[cid].changed_lines)
                    plan = plans[cid]
                    if mask is None:
                        log(f"{cid}: class-level change kept as is ({why})")
                    else:
                        before = bin(plan.def_mask).count("1")
                        plan.narrow_definitions(mask)
                        plan.import_check.clear()  # every module imported fine
                        plan.reasons.append(f"class state changed: {why or 'nothing'} -> "
                                            f"{bin(mask).count('1')} readers (was {before})")
                        log(f"{cid}: class-level change narrowed {before} -> {bin(mask).count('1')}: {why}")
                else:
                    log(f"{cid}: fingerprint failed (rc={proc.returncode}{', timeout' if timed_out else ''})")
            except Exception:  # noqa: BLE001
                log(f"{cid}: narrowing crashed\n{traceback.format_exc()}")
            finally:
                for f in (out, out + ".unstable.json", out + ".tmp"):
                    try:
                        os.unlink(f)
                    except OSError:
                        pass
                verify.remove_tree(farm)


def run_jobs(jobs, plans, by_number, maps, verify, clock, bits) -> dict[str, set[int]]:
    """Run verification jobs as forked children, at most WORKERS at a time.
    Each job: optional import check, then the selected tests. Anything that
    does not finish in time counts as failing."""
    results: dict[str, set[int]] = {}
    pending = deque(jobs)
    active: dict[int, dict] = {}

    def conservative(job) -> set[int]:
        out = set(job["tests"])
        for path in job["plan"].import_check.values():
            out |= set(bits(maps.importers(path)))
        return out

    from selector import policy

    def finish(job, failing: set[int]) -> None:
        if job.get("bet") and policy.bet_keeps_heavy(set(job["tests"]), failing, job["bet"], maps):
            failing = failing | set(job["bet"])  # broad breakage (or unknown): keep heavy tests
        results[job["cid"]] = failing
        if job.get("farm") is not None:
            verify.remove_tree(job["farm"])

    def start_tests(job) -> None:
        candidates = [by_number[n] for n in job["tests"]]
        if not candidates:
            finish(job, set())
            return
        files = sorted({t["file"] for t in candidates})
        est = sum(maps.run_s.get(t["number"], t["seconds"]) for t in candidates)
        est += maps.collect_base + sum(maps.collect_s.get(f, 0.5) for f in files)
        subsets, proxied = {}, {}
        timeout = PER_TEST_TIMEOUT
        for n, q in job.get("subsets", {}).items():
            if isinstance(q, str):
                proxied[by_number[n]["id"]] = q
                est += HEAVY_PROXIES[by_number[n]["id"]][1] - maps.run_s.get(n, 0.0)
                timeout = max(timeout, 30)
                continue
            sm = maps.split[n]
            subsets[sm.nodeid] = {"method": sm.method, "attr": sm.attr,
                                  "keep": [i for i in range(sm.n) if q >> i & 1]}
            est += sm.cost(q) - maps.run_s.get(n, 0.0)
            timeout = max(timeout, 3 * sm.cost(q) + 10)
        # A run that overstays its estimate (an infinite loop, say) is killed and
        # every candidate counts as failing, so a tight deadline is always safe.
        wall = max(4.0, min(clock.left() - 10, 4 + 3 * est))
        pid = verify.fork_tests(job["farm"], [t["id"] for t in candidates], files, timeout, subsets, proxied,
                                exitfirst=bool(job.get("bet")) and len(candidates) < policy.BET_NARROW_N)
        job.update(stage="tests", deadline=time.monotonic() + wall, t0=time.monotonic())
        active[pid] = job

    def start(job) -> None:
        if clock.left() < 15:
            log(f"{job['cid']}: out of time, including {len(job['tests'])} unverified")
            finish(job, conservative(job))
            return
        try:
            job["farm"] = verify.build_tree(PRISTINE, job["plan"].files, TMP)
        except Exception:  # noqa: BLE001
            log(f"{job['cid']}: could not build tree", traceback.format_exc())
            finish(job, conservative(job))
            return
        if job["plan"].import_check:
            mods = sorted(job["plan"].import_check)
            pid = verify.fork_import_check(job["farm"], mods)
            job.update(stage="import", modules=mods, deadline=time.monotonic() + 15)
            active[pid] = job
        else:
            start_tests(job)

    def done(job, ok: bool) -> None:
        try:
            if job["stage"] == "import":
                broken = verify.read_import_result(job["farm"], job["modules"]) if ok else job["modules"]
                if broken:
                    extra = set()
                    for mod in broken:
                        extra |= set(bits(maps.importers(job["plan"].import_check[mod])))
                    log(f"{job['cid']}: import of {broken} fails -> {len(extra)} importers")
                    finish(job, set(job["tests"]) | extra)
                    return
                start_tests(job)
                return
            result = verify.read_result(job["farm"]) if ok else None
            candidates = [by_number[n] for n in job["tests"]]
            failing = verify.failing_numbers(result, candidates)
            log(f"{job['cid']}: verified {len(candidates)} -> {len(failing)} failing "
                f"({time.monotonic() - job['t0']:.1f}s{'' if result else ', run incomplete'})")
            finish(job, failing)
        except Exception:  # noqa: BLE001
            log(f"{job['cid']}: verification crashed", traceback.format_exc())
            finish(job, conservative(job))

    while pending or active:
        while pending and len(active) < max(1, WORKERS):
            cid, mask, subsets, bet = pending.popleft()
            start({"cid": cid, "plan": plans[cid], "tests": bits(mask), "farm": None,
                   "subsets": subsets, "bet": bet})
        if not active:
            continue
        pid, _status = os.waitpid(-1, os.WNOHANG)
        if pid == 0:
            now = time.monotonic()
            for p, job in list(active.items()):
                if now > job["deadline"]:
                    verify.kill(p)
                    job["timed_out"] = True
            time.sleep(0.005)
            continue
        job = active.pop(pid, None)
        if job is None:
            continue
        done(job, not job.pop("timed_out", False))
    return results


def _fallback_pack(numbers: list[int], duration_ms: dict[int, int]) -> list[list[int]]:
    try:
        from selector import pack as packing
        return packing.pack(numbers, duration_ms)
    except Exception:  # noqa: BLE001
        return [numbers]


if __name__ == "__main__":
    sys.exit(main())
