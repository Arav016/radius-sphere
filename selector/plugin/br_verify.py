"""pytest plugin used when the selector runs candidate tests on a patched tree.

* Records failures under the track's definition (failure, error or timeout in
  any phase or subtest; a file that fails to import fails all its tests).
* Caps DuckDB at one thread. Tests open in-memory DuckDB connections whose
  worker threads otherwise burn CPU that the score charges; results do not
  depend on the thread count.
Writes {"failed": [...], "seen": [...], "collect_errors": [...]} to $BR_OUT.
"""

from __future__ import annotations

import json
import os
import sys

try:
    import inprocess_pool

    inprocess_pool.install()
except Exception:  # noqa: BLE001
    pass

_failed: set[str] = set()
_seen: set[str] = set()
_collect_errors: set[str] = set()
_durations: dict[str, float] = {}


def _patch_duckdb(module) -> None:
    original = getattr(module, "connect", None)
    if original is None or getattr(original, "_br_wrapped", False):
        return

    def connect(*args, **kwargs):
        config = dict(kwargs.get("config") or {})
        config.setdefault("threads", 1)
        kwargs["config"] = config
        return original(*args, **kwargs)

    connect._br_wrapped = True
    module.connect = connect


class _DuckDBFinder:
    def find_spec(self, name, path=None, target=None):
        if name != "duckdb":
            return None
        for finder in sys.meta_path:
            if finder is self or not hasattr(finder, "find_spec"):
                continue
            spec = finder.find_spec(name, path, target)
            if spec is not None:
                break
        else:
            return None
        loader = spec.loader
        if loader is None or not hasattr(loader, "exec_module"):
            return spec
        original_exec = loader.exec_module

        def exec_module(module):
            original_exec(module)
            _patch_duckdb(module)

        loader.exec_module = exec_module
        return spec


if "duckdb" in sys.modules:
    _patch_duckdb(sys.modules["duckdb"])
else:
    sys.meta_path.insert(0, _DuckDBFinder())


def pytest_collection_modifyitems(session, config, items):
    """Keep only the exact node ids listed in $BR_SELECT (one per line).
    pytest's own node-id arguments would also do, but the list can be long."""
    path = os.environ.get("BR_SELECT")
    if not path:
        return
    _apply_subsets(items)
    keep = set(open(path).read().split("\n")) - {""}
    selected = [item for item in items if item.nodeid in keep]
    removed = [item for item in items if item.nodeid not in keep]
    if removed:
        config.hook.pytest_deselected(items=removed)
    items[:] = selected


_SUBSETS: dict = {}


def _apply_subsets(items) -> None:
    """$BR_SUBSET = {nodeid: {"method", "attr", "keep"}}: run a looped test
    (one that iterates over a class-level list of queries) on the listed query
    indices only. Applied in pytest_runtest_call, after setUpClass has built
    the list: the list is narrowed on that test's own instance, so other tests
    of the class see the full list, and the test's own code does the executing
    and comparing. If it cannot be applied the test simply runs in full."""
    raw = os.environ.get("BR_SUBSET")
    if raw:
        _SUBSETS.update(json.loads(raw))
    raw = os.environ.get("BR_PROXY")
    if raw:
        _PROXIES.update(json.loads(raw))


# --- Proxies: a scaled-down copy of a heavy test (same assertions, same code
# paths, smaller input). A RISK, not a proof: a pass is taken as the heavy
# test passing. A failure, error or crash of the proxy counts as the heavy
# test failing, so it is then included.
_PROXIES: dict = {}


def _proxy_max_nodes(tc):
    # tests/test_parser.py::TestParser::test_max_nodes with width 200 instead
    # of 10000 (about 40k nodes instead of 2M) and limits scaled to match.
    from sqlglot import exp, parse_one
    from sqlglot.errors import ParseError

    tc.assertIsInstance(parse_one("SELECT 1", max_nodes=1_000_000), exp.Select)
    cols = [f"col{i}" for i in range(500)]
    sql = f"SELECT {','.join(cols)} FROM t"
    tc.assertIsInstance(parse_one(sql, max_nodes=1_000_000), exp.Select)
    width, depth = 200, 100
    expr = "x" + "=x" * depth
    sql = f"SELECT {','.join(expr for _ in range(width))}"
    with tc.assertRaises(ParseError) as ctx:
        parse_one(sql, max_nodes=20_000)
    tc.assertIn("Maximum number of AST nodes", str(ctx.exception))
    with tc.assertRaises(ParseError) as ctx:
        parse_one(sql, max_nodes=5_000)
    tc.assertIn("(5000)", str(ctx.exception))
    with tc.assertRaises(ParseError):
        parse_one("SELECT " + ",".join(f"x={i}" for i in range(100)), max_nodes=5)
    tc.assertIsInstance(parse_one("SELECT 1, 2, 3"), exp.Select)
    # The same query shape just under a generous limit must still parse.
    small = f"SELECT {','.join(expr for _ in range(20))}"
    tc.assertIsInstance(parse_one(small, max_nodes=1_000_000), exp.Select)


def _proxy_generator_memory(tc):
    # tests/test_generator.py::TestGenerator::test_generator_memory with 20
    # warm-up and 200 measured instantiations per dialect instead of 100 and
    # 1000: a leak of 8 bytes or more per generator still exceeds 1024.
    import gc
    import tracemalloc

    from sqlglot.dialects import Dialect, Dialects

    for name in Dialects:
        dialect = Dialect.get_or_raise(name)
        for _ in range(20):
            dialect.generator()
        gc.collect()
        tracemalloc.start()
        try:
            before = tracemalloc.get_traced_memory()[0]
            for _ in range(200):
                dialect.generator()
            gc.collect()
            after = tracemalloc.get_traced_memory()[0]
        finally:
            tracemalloc.stop()
        tc.assertLess(after - before, 1024, name)


PROXY_FUNCS = {"max_nodes": _proxy_max_nodes, "generator_memory": _proxy_generator_memory}


def pytest_runtest_call(item):
    name = _PROXIES.get(item.nodeid)
    if name:
        fn = PROXY_FUNCS.get(name)
        tc = getattr(item, "instance", None)
        if fn is not None and tc is not None:
            item.runtest = lambda: fn(tc)  # an exception fails the item
        return
    spec = _SUBSETS.get(item.nodeid)
    if not spec:
        return
    instance = getattr(item, "instance", None)
    full = getattr(type(instance), spec["attr"], None) if instance is not None else None
    if not isinstance(full, list):
        return
    setattr(instance, spec["attr"], [full[i] for i in spec["keep"] if i < len(full)])


def pytest_runtest_logreport(report):
    _seen.add(report.nodeid)
    if report.when in ("setup", "call", "teardown"):
        _durations[report.nodeid] = _durations.get(report.nodeid, 0.0) + report.duration
    if report.failed:
        _failed.add(report.nodeid)


def pytest_collectreport(report):
    if report.failed:
        _collect_errors.add(report.nodeid)


def pytest_sessionfinish(session, exitstatus):
    path = os.environ.get("BR_OUT")
    if not path:
        return
    with open(path, "w") as handle:
        json.dump({"failed": sorted(_failed), "seen": sorted(_seen),
                   "collect_errors": sorted(_collect_errors), "durations": _durations}, handle)
