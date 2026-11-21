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
            if not plan.everything and (plan.candidates or plan.certain):
                plan.candidates |= unknown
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
        jobs = []
        for cid, plan in plans.items():
            if plan.everything:
                answers[cid] = all_numbers
                continue
            base = bits(plan.certain)
            rest = bits(plan.candidates & ~plan.certain)
            if plan.unverifiable:
                include, to_verify = base + rest, []
            else:
                include, to_verify = policy.decide(base, rest, duration_ms, maps.run_s, costs)
            answers[cid] = sorted(include)
            verify_mask = 0
            for n in to_verify:
                verify_mask |= 1 << n
            if not plan.unverifiable and (to_verify or plan.import_check):
                jobs.append((cid, verify_mask))

        clock = verify.Clock(BUDGET - (time.monotonic() - start))
        jobs.sort(key=lambda job: -sum(maps.run_s.get(n, 1.0) for n in bits(job[1])))

        third_party = set()
        for cid, mask in jobs:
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

    def finish(job, failing: set[int]) -> None:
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
        wall = max(5.0, min(clock.left() - 10, 30 + 4 * est))
        pid = verify.fork_tests(job["farm"], [t["id"] for t in candidates], files, PER_TEST_TIMEOUT)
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
            job.update(stage="import", modules=mods, deadline=time.monotonic() + 60)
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
            cid, mask = pending.popleft()
            start({"cid": cid, "plan": plans[cid], "tests": bits(mask), "farm": None})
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
