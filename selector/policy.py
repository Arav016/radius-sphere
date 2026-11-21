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


def choose(plan, maps, duration_ms: dict[int, int], costs: Costs, unknown: int = 0):
    """Per-commit decision shared by main.py and dev/eval.py.
    Returns (include, verify, subsets): subsets maps a looped giant test that
    is to be verified to the mask of its queries to run."""
    candidates = plan.candidates
    if candidates or plan.certain:
        candidates |= unknown
    base = bits(plan.certain)
    rest = bits(candidates & ~plan.certain)
    if plan.unverifiable:
        return sorted(base + rest), [], {}
    run_s = maps.run_s
    subsets = {}
    for n, q in plan.split.items():
        if q == -1 or (plan.whole | plan.certain | unknown) >> n & 1 or not candidates >> n & 1:
            continue
        subsets[n] = q
    if subsets:
        run_s = dict(run_s)
        for n, q in subsets.items():
            run_s[n] = maps.split[n].cost(q)
    include, verify = decide(base, rest, duration_ms, run_s, costs, uncapped=set(subsets))
    return sorted(include), verify, {n: q for n, q in subsets.items() if n in verify}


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
