"""pytest plugin: record, for each test run in its own forked process, which
class attributes it reads, and on which class.

Every module under $ATTR_PROBE_ROOT/sqlglot and $ATTR_PROBE_ROOT/tests is
rewritten at import so that:

  obj.NAME            (load; NAME assigned in some sqlglot class body, or set
                       on a class object anywhere in sqlglot)
                       -> __br_ga__(obj, "NAME")
  getattr / hasattr   -> recording versions (name known at run time)
  obj.__dict__, vars(obj), dir(obj), inspect.getmembers(obj)
                       -> recorded as a wildcard read of every attribute

A read is keyed by the class the lookup starts from (obj itself for a class,
type(obj) otherwise), so a change to class C attribute A can affect exactly
the reads (K, A) with C in K.__mro__. Reads through super() are keyed "*".

All sqlglot modules are imported eagerly before recording starts: whatever
import-time code derives from a class attribute is visible in the post-import
state, which selector/fingerprint.py compares directly. Reads during test
collection are 'setup' reads (they count for every test). Each test then runs
in a forked child of the collected session, so caches filled by one test
never hide a read from another.

  ATTR_PROBE_OUT=<dir>  ATTR_SHARD=i/n
  pytest -p attr_probe -p inproc_plugin -p no:cacheprovider --assert=plain ...
"""

from __future__ import annotations

import ast
import builtins
import importlib
import importlib.abc
import importlib.machinery
import json
import os
import sys
import types

ROOT = os.path.realpath(os.environ.get("ATTR_PROBE_ROOT", "/sqlglot"))
PKG = os.path.join(ROOT, "sqlglot") + os.sep
TESTS = os.path.join(ROOT, "tests") + os.sep
OUT = os.environ.get("ATTR_PROBE_OUT", "/tmp/attr_probe")

_CUR: set = set()
_ModuleType = types.ModuleType
_super = super
_getattr, _hasattr, _vars, _dir = getattr, hasattr, vars, dir


def _key(obj):
    if isinstance(obj, type):
        return obj
    t = type(obj)
    if t is _ModuleType:
        return None
    if t is _super:
        return "*"
    return t


def _ga(obj, name):
    k = _key(obj)
    if k is not None:
        _CUR.add((k, name))
    return _getattr(obj, name)


def _getattr_rec(obj, name, *default):
    if type(name) is str:
        k = _key(obj)
        if k is not None:
            _CUR.add((k, name))
    return _getattr(obj, name, *default)


def _hasattr_rec(obj, name):
    if type(name) is str:
        k = _key(obj)
        if k is not None:
            _CUR.add((k, name))
    return _hasattr(obj, name)


def _wild(obj):
    k = _key(obj)
    if k is not None:
        _CUR.add((k, "*"))
    return obj


def _vars_rec(*args):
    if args:
        _wild(args[0])
    return _vars(*args)


def _dir_rec(*args):
    if args:
        _wild(args[0])
    return _dir(*args)


builtins.__br_ga__ = _ga
builtins.__br_getattr__ = _getattr_rec
builtins.__br_hasattr__ = _hasattr_rec
builtins.__br_wild__ = _wild
builtins.__br_vars__ = _vars_rec
builtins.__br_dir__ = _dir_rec


def _names() -> set[str]:
    """Attribute names that can hold class-level data in sqlglot: assigned in
    a class body, or stored as an attribute of something other than self."""
    names: set[str] = set()
    for dirpath, _, files in os.walk(PKG):
        for f in files:
            if not f.endswith(".py"):
                continue
            try:
                tree = ast.parse(open(os.path.join(dirpath, f), encoding="utf-8").read())
            except SyntaxError:
                continue
            for node in ast.walk(tree):
                if isinstance(node, ast.ClassDef):
                    for st in node.body:
                        targets = []
                        if isinstance(st, ast.Assign):
                            targets = st.targets
                        elif isinstance(st, (ast.AnnAssign, ast.AugAssign)):
                            targets = [st.target]
                        for tgt in targets:
                            for n in ast.walk(tgt):
                                if isinstance(n, ast.Name):
                                    names.add(n.id)
                elif isinstance(node, ast.Attribute) and isinstance(node.ctx, ast.Store):
                    if not (isinstance(node.value, ast.Name) and node.value.id == "self"):
                        names.add(node.attr)
                elif isinstance(node, ast.Call) and isinstance(node.func, ast.Name) and node.func.id == "setattr":
                    if len(node.args) >= 2 and isinstance(node.args[1], ast.Constant) and isinstance(node.args[1].value, str):
                        names.add(node.args[1].value)
    return {n for n in names if not (n.startswith("__") and n.endswith("__"))}


NAMES = _names()


class _Rewriter(ast.NodeTransformer):
    def visit_Attribute(self, node: ast.Attribute):
        self.generic_visit(node)
        if not isinstance(node.ctx, ast.Load):
            return node
        if node.attr == "__dict__":
            call = ast.Call(func=ast.Name("__br_wild__", ast.Load()), args=[node.value], keywords=[])
            node.value = call
            ast.copy_location(call, node)
            return node
        if node.attr in NAMES and not node.attr.startswith("__"):
            call = ast.Call(func=ast.Name("__br_ga__", ast.Load()),
                            args=[node.value, ast.Constant(node.attr)], keywords=[])
            return ast.copy_location(call, node)
        return node

    def visit_Call(self, node: ast.Call):
        self.generic_visit(node)
        f = node.func
        if isinstance(f, ast.Name) and f.id in ("getattr", "hasattr", "vars", "dir"):
            node.func = ast.copy_location(ast.Name(f"__br_{f.id}__", ast.Load()), f)
        elif isinstance(f, ast.Attribute) and f.attr == "getmembers" and node.args:
            node.args[0] = ast.copy_location(
                ast.Call(func=ast.Name("__br_wild__", ast.Load()), args=[node.args[0]], keywords=[]), node.args[0])
        return node


class _Loader(importlib.machinery.SourceFileLoader):
    def source_to_code(self, data, path, *, _optimize=-1):
        tree = ast.parse(data, filename=path)
        tree = _Rewriter().visit(tree)
        ast.fix_missing_locations(tree)
        return compile(tree, path, "exec", dont_inherit=True, optimize=_optimize)

    def get_code(self, fullname):
        path = self.get_filename(fullname)
        return self.source_to_code(self.get_data(path), path)


class _Finder(importlib.abc.MetaPathFinder):
    def find_spec(self, name, path=None, target=None):
        spec = importlib.machinery.PathFinder.find_spec(name, path)
        if spec is None or not spec.origin or not spec.origin.endswith(".py"):
            return None
        origin = os.path.realpath(spec.origin)
        if not (origin.startswith(PKG) or origin.startswith(TESTS)):
            return None
        spec.loader = _Loader(name, spec.origin)
        return spec


assert "sqlglot" not in sys.modules, "attr_probe must load before sqlglot"
sys.meta_path.insert(0, _Finder())


def _eager_import() -> list[str]:
    failed = []
    mods = []
    for dirpath, _, files in os.walk(PKG):
        for f in files:
            if f.endswith(".py"):
                rel = os.path.relpath(os.path.join(dirpath, f), ROOT)[:-3].replace(os.sep, ".")
                if rel.endswith(".__init__"):
                    rel = rel[: -len(".__init__")]
                if not rel.endswith("__main__"):
                    mods.append(rel)
    for m in sorted(mods):
        try:
            importlib.import_module(m)
        except BaseException:  # noqa: BLE001
            failed.append(m)
    return failed


_EAGER_FAILED = _eager_import()
_CUR.clear()


def _fmt(k) -> str:
    if k == "*":
        return "*"
    return f"{getattr(k, '__module__', '?')}:{getattr(k, '__qualname__', '?')}"


_MRO: dict[str, list[str]] = {}


def _dump(reads: set) -> list[str]:
    out = []
    for k, name in list(reads):
        q = _fmt(k)
        if k != "*" and q not in _MRO:
            try:
                _MRO[q] = [_fmt(c) for c in k.__mro__]
            except Exception:  # noqa: BLE001
                _MRO[q] = [q]
        out.append(f"{q}|{name}")
    return sorted(out)


_setup_dumped = False
_index = 0


def pytest_collection_modifyitems(session, config, items):
    i, n = (int(x) for x in os.environ.get("ATTR_SHARD", "0/1").split("/"))
    keep = [it for j, it in enumerate(items) if j % n == i]
    items[:] = keep


def pytest_runtest_protocol(item, nextitem):
    global _setup_dumped, _index
    from _pytest.runner import runtestprotocol

    shard = os.environ.get("ATTR_SHARD", "0/1").replace("/", "of")
    os.makedirs(OUT, exist_ok=True)
    if not _setup_dumped:
        _setup_dumped = True
        with open(os.path.join(OUT, f"setup.{shard}.json"), "w") as h:
            json.dump({"setup": _dump(_CUR), "eager_failed": _EAGER_FAILED, "names": sorted(NAMES)}, h)
        _CUR.clear()
    _index += 1
    path = os.path.join(OUT, f"t.{shard}.{_index}.json")
    pid = os.fork()
    if pid == 0:
        code = 0
        try:
            _CUR.clear()
            reports = runtestprotocol(item, log=False, nextitem=None)
            failed = any(r.failed for r in reports)
            reads = _dump(_CUR)
            with open(path + ".tmp", "w") as h:
                json.dump({"nodeid": item.nodeid, "failed": failed, "reads": reads, "mro": _MRO}, h)
            os.replace(path + ".tmp", path)
        except BaseException:  # noqa: BLE001
            code = 1
            import traceback
            with open(path + ".err", "w") as h:
                h.write(traceback.format_exc())
        finally:
            os._exit(code)
    _, status = os.waitpid(pid, 0)
    if not os.path.exists(path):
        with open(path, "w") as h:
            json.dump({"nodeid": item.nodeid, "failed": True, "crashed": status, "reads": None, "mro": {}}, h)
    return True
