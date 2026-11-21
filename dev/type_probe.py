"""pytest plugin: record the runtime types reaching every identity/equality
comparison in sqlglot, over a whole test run on the pinned commit.

Every `a is b`, `a is not b`, `a == b`, `a != b` in sqlglot/*.py is rewritten
at import so that each operand of such an operator passes through a recorder
that notes type(operand) and returns it unchanged (evaluation order and the
number of evaluations are unchanged; positions are kept for tracebacks).

Output ($TYPE_PROBE_OUT, one file per process): {path: {"line:col": {operand
index: [type descriptor, ...]}}} plus the outcome of every test, so that a run
in which instrumentation broke something can be detected.

Load with: -p type_probe (it must be imported before sqlglot).
"""

from __future__ import annotations

import ast
import enum
import importlib.abc
import importlib.machinery
import importlib.util
import json
import os
import sys

ROOT = os.environ.get("TYPE_PROBE_ROOT", "/sqlglot")
PKG = os.path.join(ROOT, "sqlglot") + os.sep
OPS = (ast.Is, ast.IsNot, ast.Eq, ast.NotEq)

_SEEN: dict[tuple, set] = {}
_failed: set[str] = set()
_seen_tests: set[str] = set()

# Single-operator comparisons also record operand VALUES (weak-mutation
# profile). For each such site: the set of outcome signatures of every
# comparison operator on the pair actually compared, and (capped) the set of
# distinct value pairs. Only "plain" builtin values are recorded; one non-plain
# pair makes the site opaque (None) so nothing is ever inferred from it.
VAL_CAP = 48
_SIG: dict[tuple, set | None] = {}
_VALS: dict[tuple, set | None] = {}
_SLOT: dict[tuple, object] = {}
_PAIRS: dict[tuple, set] = {}
_SCALARS = (type(None), bool, int, float, str, bytes)
_CONTAINERS = (tuple, frozenset, set)
_getframe = sys._getframe


def _plain(x, depth=0) -> bool:
    t = type(x)
    if t in _SCALARS:
        return True
    if t in _CONTAINERS and depth < 3 and len(x) <= 64:
        return all(_plain(e, depth + 1) for e in x)
    return False


def _canon(x):
    """JSON-able tagged form of a plain value; None if too large to keep."""
    t = type(x)
    if x is None:
        return ["N"]
    if t is bool:
        return ["b", x]
    if t is int:
        return ["i", str(x)]
    if t is float:
        return ["f", x.hex()]
    if t is str:
        return ["s", x] if len(x) <= 300 else None
    if t is bytes:
        return ["y", x.hex()] if len(x) <= 300 else None
    items = [_canon(e) for e in x]
    if any(i is None for i in items):
        return None
    if t is tuple:
        return ["t", items]
    return ["S" if t is frozenset else "set", sorted(items, key=repr)]


def _try(f):
    try:
        r = f()
    except Exception:  # noqa: BLE001
        return "x"
    return "T" if r is True else "F" if r is False else "?"


def _signature(a, b) -> str:
    return "".join((
        _try(lambda: a < b), _try(lambda: a <= b), _try(lambda: a == b), _try(lambda: a != b),
        _try(lambda: a > b), _try(lambda: a >= b), _try(lambda: a in b), _try(lambda: a not in b),
        "T" if a is b else "F", "F" if a is b else "T",
    ))


def _r1(key, value):
    s = _SEEN.get(key + (0,))
    if s is None:
        s = _SEEN[key + (0,)] = set()
    s.add(type(value))
    _SLOT[key + (id(_getframe(1)),)] = value
    return value


def _r2(key, value):
    s = _SEEN.get(key + (1,))
    if s is None:
        s = _SEEN[key + (1,)] = set()
    s.add(type(value))
    left = _SLOT.pop(key + (id(_getframe(1)),), _SLOT)
    sig = _SIG.get(key, ())
    if sig is None:
        return value
    if left is _SLOT or not (_plain(left) and _plain(value)):
        _SIG[key] = _VALS[key] = None
        return value
    if sig == ():
        sig = _SIG[key] = set()
        _VALS[key] = set()
        _PAIRS[key] = set()
    pairs = _PAIRS[key]
    try:
        pair = (type(left), left, type(value), value, left is value)
        if pair in pairs:
            return value
        if len(pairs) < 4096:
            pairs.add(pair)
    except TypeError:  # an unhashable set inside; just record it
        pass
    sig.add(_signature(left, value))
    vals = _VALS[key]
    if vals is not None:
        ca, cb = _canon(left), _canon(value)
        if ca is None or cb is None:
            _VALS[key] = None
        else:
            vals.add(json.dumps([ca, cb], separators=(",", ":")))
            if len(vals) > VAL_CAP:
                _VALS[key] = None
    return value


def _rec(key, value):
    s = _SEEN.get(key)
    if s is None:
        s = _SEEN[key] = set()
    s.add(type(value))
    return value


import builtins  # noqa: E402

builtins.__br_type_rec__ = _rec
builtins.__br_r1__ = _r1
builtins.__br_r2__ = _r2


class _Rewriter(ast.NodeTransformer):
    def __init__(self, rel: str):
        self.rel = rel

    def visit_Compare(self, node: ast.Compare):
        self.generic_visit(node)
        wanted = set()
        for i, op in enumerate(node.ops):
            if isinstance(op, OPS) or len(node.ops) == 1:
                wanted.update((i, i + 1))
        if not wanted:
            return node
        operands = [node.left, *node.comparators]
        site = f"{node.lineno}:{node.col_offset}"
        if len(node.ops) == 1:
            key = ast.Tuple(elts=[ast.Constant(self.rel), ast.Constant(site)], ctx=ast.Load())
            for k, name in ((0, "__br_r1__"), (1, "__br_r2__")):
                call = ast.Call(func=ast.Name(id=name, ctx=ast.Load()), args=[key, operands[k]], keywords=[])
                ast.copy_location(call, operands[k])
                ast.fix_missing_locations(call)
                operands[k] = call
            node.left, node.comparators = operands[0], operands[1:]
            return node
        for k in sorted(wanted):
            expr = operands[k]
            call = ast.Call(
                func=ast.Name(id="__br_type_rec__", ctx=ast.Load()),
                args=[ast.Tuple(elts=[ast.Constant(self.rel), ast.Constant(site), ast.Constant(k)],
                                ctx=ast.Load()), expr],
                keywords=[],
            )
            ast.copy_location(call, expr)
            ast.fix_missing_locations(call)
            operands[k] = call
        node.left, node.comparators = operands[0], operands[1:]
        return node


class _Loader(importlib.machinery.SourceFileLoader):
    def source_to_code(self, data, path, *, _optimize=-1):  # noqa: D401
        tree = ast.parse(data, filename=path)
        rel = os.path.relpath(path, ROOT).replace(os.sep, "/")
        tree = _Rewriter(rel).visit(tree)
        ast.fix_missing_locations(tree)
        return compile(tree, path, "exec", dont_inherit=True, optimize=_optimize)

    def get_code(self, fullname):  # never use cached bytecode
        path = self.get_filename(fullname)
        return self.source_to_code(self.get_data(path), path)


class _Finder(importlib.abc.MetaPathFinder):
    def find_spec(self, name, path=None, target=None):
        if name != "sqlglot" and not name.startswith("sqlglot."):
            return None
        spec = importlib.machinery.PathFinder.find_spec(name, path)
        if spec is None or not spec.origin or not spec.origin.startswith(PKG) or not spec.origin.endswith(".py"):
            return spec
        spec.loader = _Loader(name, spec.origin)
        return spec


if not any(isinstance(f, _Finder) for f in sys.meta_path):
    assert "sqlglot" not in sys.modules, "type_probe must load before sqlglot"
    sys.meta_path.insert(0, _Finder())


def _describe(t: type) -> dict:
    d = {"n": f"{t.__module__}.{t.__qualname__}"}
    d["id"] = getattr(t, "__eq__", None) is object.__eq__ and getattr(t, "__ne__", None) is object.__ne__
    if isinstance(t, enum.EnumMeta):
        d["enum"] = True
    return d


def pytest_runtest_logreport(report):
    _seen_tests.add(report.nodeid)
    if report.failed:
        _failed.add(report.nodeid)


def pytest_sessionfinish(session, exitstatus):
    out = os.environ.get("TYPE_PROBE_OUT")
    if not out:
        return
    worker = os.environ.get("PYTEST_XDIST_WORKER", "main")
    sites: dict[str, dict[str, dict[str, list]]] = {}
    for (rel, site, k), types in _SEEN.items():
        sites.setdefault(rel, {}).setdefault(site, {})[str(k)] = sorted(
            (_describe(t) for t in types), key=lambda d: d["n"])
    values: dict[str, dict[str, dict]] = {}
    for (rel, site), sig in _SIG.items():
        vals = _VALS.get((rel, site))
        values.setdefault(rel, {})[site] = {
            "sig": None if sig is None else sorted(sig),
            "vals": None if vals is None else sorted(vals),
        }
    with open(f"{out}.{worker}.json", "w") as handle:
        json.dump({"sites": sites, "values": values, "failed": sorted(_failed),
                   "seen": sorted(_seen_tests)}, handle)
