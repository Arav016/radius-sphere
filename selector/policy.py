"""Verify-or-include decision for one commit (shared by main.py and dev/eval.py).

Including a test costs its RECORDED seconds in simulated time (when it lands
on the busiest worker) plus worker overhead. Running it here costs its ACTUAL
CPU seconds, plus a fixed overhead per verification run, and the score is
charged for both. Some tests are cheaper to run than to include (their
recorded time includes a process pool we avoid). Most are not.

decide() tries verifying the k cheapest-to-run candidates (k = 0..n) and keeps
the k with the lowest expected cost, where with probability p_pass every
verified test passes and with 1 - p_pass they are all assumed to fail.
Nothing here looks at what kind of change the commit is.
"""

from __future__ import annotations

from dataclasses import dataclass

from . import pack


@dataclass
class Costs:
    overhead_s: float  # fixed CPU of one verification run
    p_pass: float  # prior that a verified candidate set has no failure
    max_run_s: float  # never run a test whose own CPU estimate exceeds this


def bits(mask: int) -> list[int]:
    out = []
    while mask:
        low = mask & -mask
        out.append(low.bit_length() - 1)
        mask ^= low
    return out


def _sim(numbers: list[int], duration_ms: dict[int, int]) -> float:
    return pack.cost_ms(pack.pack(numbers, duration_ms), duration_ms) / 1000


def choose(plan, maps, duration_ms: dict[int, int], costs: Costs, unknown: int = 0,
           bet_ms: int | None = None, bet_budget_s: float = 3.0, proxies: dict | None = None):
    """Per-commit decision shared by main.py and dev/eval.py.
    Returns (include, verify, subsets, bet): subsets maps a looped giant test
    that is to be verified to the mask of its queries to run; bet lists heavy
    tests that join the answer only if some verified test fails (or the run
    does not complete). proxies: {heavy test number: (proxy name, CPU s)}
    enables heavy-test proxies; a subsets value that is a str names one."""
    candidates = plan.candidates
    if candidates or plan.certain:
        candidates |= unknown
    base = bits(plan.certain)
    rest = bits(candidates & ~plan.certain)
    if plan.unverifiable:
        return sorted(base + rest), [], {}, []
    # A looped giant test narrowed to a few queries is verified exactly (below);
    # the bet only replaces including heavy tests whole.
    cheap_split = any(q != -1 and candidates >> n & 1
                      and maps.split[n].cost(q) < 0.5 * duration_ms.get(n, 0) / 1000
                      for n, q in plan.split.items())
    if bet_ms is not None and not cheap_split:
        out = _bet(base, rest, maps, duration_ms, costs, bet_ms, bet_budget_s)
        if out is not None:
            return out
    run_s = maps.run_s
    subsets = {}
    fixed = plan.whole | plan.certain | unknown
    # A proxy cannot stand in for a test that reads a changed data file, sees
    # a module appear or vanish, or certainly fails; class-level changes are fine.
    no_proxy = plan.base_whole | plan.certain | unknown
    for n in sorted(maps.split):
        if not candidates >> n & 1:
            continue
        q = -1 if fixed >> n & 1 else plan.split.get(n, -1)
        sm = maps.split[n]
        if proxies is not None and not no_proxy >> n & 1:
            if q == -1 or sm.cost(q) > sm.setup_cpu + SPLIT_PROXY_S:
                q = split_proxy(sm, q)  # a sample of its queries: a risk, not a proof
        elif fixed >> n & 1:
            continue
        if q == -1:
            continue
        subsets[n] = q
    for n, (name, cpu) in (proxies or {}).items():
        if candidates >> n & 1 and not no_proxy >> n & 1 and n not in subsets:
            subsets[n] = name  # a scaled-down copy of the heavy test: a risk, not a proof
    if subsets:
        run_s = dict(run_s)
        for n, q in subsets.items():
            run_s[n] = proxies[n][1] if isinstance(q, str) else maps.split[n].cost(q)
    include, verify = decide(base, rest, duration_ms, run_s, costs, uncapped=set(subsets))
    return sorted(include), verify, {n: q for n, q in subsets.items() if n in verify}, []


# Heavy-test proxies (main.py: BR_PROXIES). A looped heavy test whose change
# cannot be pinned to a few cheap queries runs on a sample instead: the
# cheapest queries that reach the change (or, when that is unknown, the
# cheapest queries overall) up to SPLIT_PROXY_S of CPU beyond its setup.
SPLIT_PROXY_S = 2.5


def split_proxy(sm, q: int) -> int:
    pool = [i for i in range(sm.n) if q == -1 or q >> i & 1]
    pool.sort(key=lambda i: (sm.q_cpu[i], i))
    keep, spent = 0, 0.0
    for i in pool:
        if keep and spent + sm.q_cpu[i] > SPLIT_PROXY_S:
            break
        keep |= 1 << i
        spent += sm.q_cpu[i]
    return keep


BET_MIN_SAMPLE = 3
# A large light sample whose failure rate stays under BET_NARROW_RATE marks a
# narrow breakage: the heavy tests are dropped even though something failed.
# On every labelled commit where a heavy test failed, at least 18% of the
# sampled light tests failed as well; narrow breakages ran at 0-5%.
BET_NARROW_N = 30
BET_NARROW_RATE = 0.03


def bet_siblings(heavy, maps) -> set[str]:
    """Test files of the heavy tests. When a heavy test failed on a labelled
    commit, light tests in its own file failed with it; cheap files elsewhere
    can all pass while the heavy test breaks."""
    return {maps.test_file.get(n, "?") for n in heavy}


def bet_keeps_heavy(sample: set[int], failing: set[int], heavy=(), maps=None) -> bool:
    """After the light sample ran: must the heavy tests be included?
    `failing` holds everything that counts as failing for the job (sample
    tests that failed or did not run, importers of a broken module)."""
    if not failing:
        return False
    if failing - sample:
        return True  # an import broke, or something outside the sample
    if maps is not None and any(maps.test_file.get(n) in bet_siblings(heavy, maps) for n in failing):
        return True  # a light test next to a heavy one broke
    if len(sample) < BET_NARROW_N:
        return True
    return len(failing & sample) >= BET_NARROW_RATE * len(sample)


BET_MIN_SIBLINGS = 5


def _bet(base: list[int], rest: list[int], maps, duration_ms: dict[int, int],
         costs: Costs, bet_ms: int, bet_budget_s: float):
    """Heavy-test bet (NOT a proof). Heavy end-to-end tests (>= bet_ms) are
    dropped when a sample of the light candidates covering the change runs
    here and shows no broad breakage; otherwise they are included. Light
    candidates not sampled stay in the answer, so the only exposure is a heavy
    test failing while the sample looks clean. Basis (labelled commits): a
    heavy test of this size never failed without light tests failing too,
    concentrated in the heavy test's own file, and in at least 14% of a
    sample. Used only when running the sample costs less than it can save."""
    heavy = [n for n in rest if duration_ms.get(n, 0) >= bet_ms]
    if not heavy:
        return None
    light = [n for n in rest if duration_ms.get(n, 0) < bet_ms]
    run_s = maps.run_s
    by_file: dict[str, list[int]] = {}
    for n in light:
        if run_s.get(n, 1e9) <= costs.max_run_s:
            by_file.setdefault(maps.test_file.get(n, "?"), []).append(n)
    siblings = bet_siblings(heavy, maps)
    # Sibling files first (whatever they cost to collect), then the files
    # cheapest to collect; cheapest tests first within a file; start +
    # collection + run CPU within the budget.
    order = sorted(by_file, key=lambda f: (f not in siblings, maps.collect_s.get(f, 0.5), f))
    sample, spent = [], maps.collect_base
    for f in order:
        extra = maps.collect_s.get(f, 0.5)
        if spent + extra >= bet_budget_s:
            continue
        spent += extra
        for n in sorted(by_file[f], key=lambda n: (run_s[n], n)):
            if spent + run_s[n] > bet_budget_s:
                break
            sample.append(n)
            spent += run_s[n]
    if len(sample) < BET_MIN_SAMPLE:
        return None  # not enough light evidence: keep the heavy tests
    chosen = set(sample)
    sib_all = sum(len(by_file.get(f, ())) for f in siblings)
    sib_got = sum(1 for n in sample if maps.test_file.get(n) in siblings)
    if sib_got < min(BET_MIN_SIBLINGS, sib_all):
        return None  # the heavy tests' own files are not covered well enough
    others = [n for n in light if n not in chosen]
    full = _sim(base + rest, duration_ms)
    if_pass = _sim(base + others, duration_ms)
    if spent >= full - if_pass:
        return None
    return sorted(base + others), sorted(sample), {}, sorted(heavy)


def decide(base: list[int], light: list[int], duration_ms: dict[int, int],
           run_s: dict[int, float], costs: Costs, uncapped=frozenset()) -> tuple[list[int], list[int]]:
    """Return (include, verify): include goes straight into the answer,
    verify gets run and only its failures are added."""
    include = list(base)
    runnable = []
    for n in light:
        if n not in uncapped and run_s.get(n, 1e9) > costs.max_run_s:
            include.append(n)
        else:
            runnable.append(n)
    if not runnable:
        return include, []
    # Best value first: recorded seconds an inclusion costs per CPU second a
    # run costs. Every prefix length is still tried, so "verify everything"
    # (which can empty the answer) is always considered.
    runnable.sort(key=lambda n: (-duration_ms.get(n, 0) / max(run_s.get(n, 1e9), 1e-3), n))
    everything = _sim(include + runnable, duration_ms)
    best_k, best_cost = 0, everything
    cpu = costs.overhead_s
    # Evaluate prefixes; for large sets sample k to keep this cheap.
    n = len(runnable)
    ks = range(1, n + 1) if n <= 60 else sorted({*range(1, 21), *range(20, n + 1, max(1, n // 40)), n})
    prefix_cpu = [0.0]
    for x in runnable:
        prefix_cpu.append(prefix_cpu[-1] + run_s.get(x, 1e9))
    for k in ks:
        rest = runnable[k:]
        if_pass = _sim(include + rest, duration_ms)
        expected = cpu + prefix_cpu[k] + costs.p_pass * if_pass + (1 - costs.p_pass) * everything
        if expected < best_cost:
            best_k, best_cost = k, expected
    if best_k == 0:
        return include + runnable, []
    return include + runnable[best_k:], runnable[:best_k]
