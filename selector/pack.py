"""Split selected tests across workers to minimise  max load + 2 s per worker."""

from __future__ import annotations

WORKER_COST_MS = 2000
MAX_WORKERS = 8


def pack(numbers: list[int], duration_ms: dict[int, int]) -> list[list[int]]:
    if not numbers:
        return []
    ordered = sorted(numbers, key=lambda n: (-duration_ms[n], n))
    best_cost, best = None, None
    for k in range(1, min(MAX_WORKERS, len(ordered)) + 1):
        loads = [0] * k
        bins: list[list[int]] = [[] for _ in range(k)]
        for n in ordered:  # longest first onto the least-loaded worker
            i = loads.index(min(loads))
            bins[i].append(n)
            loads[i] += duration_ms[n]
        cost = max(loads) + WORKER_COST_MS * k
        if best_cost is None or cost < best_cost:
            best_cost, best = cost, bins
    return [b for b in best if b]


def cost_ms(workers: list[list[int]], duration_ms: dict[int, int]) -> int:
    workers = [w for w in workers if w]
    if not workers:
        return 0
    return max(sum(duration_ms[n] for n in w) for w in workers) + WORKER_COST_MS * len(workers)
