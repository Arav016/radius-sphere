"""pytest plugin that records, for ONE test run in a fresh process, everything the
selector's maps are built from (all derived from the pinned sqlglot commit):

  lines         source lines executed while the test ran (setup+call+teardown)
  collect_lines source lines executed before the test started (imports, collection)
  opens         files opened as data during the test (fixtures, source read as text)
  import_opens  source files loaded by the import system during the test
  listdirs      directories listed during the test
  classes       sqlglot classes instantiated during the test ("module:qualname")
  outcome       whether the test passed on the pristine commit

Output: JSON written to $PROBE_OUT. Root of the checkout: $SQLGLOT_ROOT (default cwd).
"""

from __future__ import annotations

import enum
import json
import os
import sys

import coverage

sys.path.insert(0, os.environ.get("BR_PLUGIN_DIR", "/selector_plugin"))
import inprocess_pool  # noqa: E402

inprocess_pool.install()

ROOT = os.path.realpath(os.environ.get("SQLGLOT_ROOT", os.getcwd()))
_phase = "collect"
_opens: dict[str, set[str]] = {"collect": set(), "test": set()}
_import_opens: dict[str, set[str]] = {"collect": set(), "test": set()}
_listdirs: dict[str, set[str]] = {"collect": set(), "test": set()}
_failed = False
_ran = False


def _rel(path) -> str | None:
    try:
        path = os.fsdecode(path)
    except TypeError:
        return None
    if not isinstance(path, str):
        return None
    full = os.path.realpath(os.path.join(os.getcwd(), path))
    if full == ROOT or not full.startswith(ROOT + os.sep):
        return None
    return os.path.relpath(full, ROOT).replace(os.sep, "/")


def _from_import_system() -> bool:
    frame = sys._getframe(2)
    while frame is not None:
        name = frame.f_code.co_filename
        if name.startswith("<frozen importlib") or "importlib/_bootstrap" in name:
            return True
        frame = frame.f_back
    return False


def _audit(event, args):
    try:
        if _phase not in _opens:
            return
    except TypeError:  # interpreter shutdown: module globals already cleared
        return
    if event == "open":
        rel = _rel(args[0])
        if rel is None or rel.endswith(".pyc"):
            return
        if _from_import_system():
            _import_opens[_phase].add(rel)
        else:
            _opens[_phase].add(rel)
    elif event in ("os.listdir", "os.scandir"):
        rel = _rel(args[0] if args and args[0] is not None else ".")
        if rel is not None:
            _listdirs[_phase].add(rel)


sys.addaudithook(_audit)

# Function-level call recording: which code objects (functions, lambdas,
# methods) START executing in each phase. Exact for "did this test call f".
_calls: dict[str, set] = {"collect": set(), "test": set()}
_MON = sys.monitoring
_TOOL = _MON.PROFILER_ID
_root_prefix = ROOT + os.sep


def _on_start(code, offset):
    calls = _calls.get(_phase)
    if calls is not None and code.co_filename.startswith(_root_prefix):
        rel = os.path.relpath(code.co_filename, ROOT).replace(os.sep, "/")
        calls.add((rel, code.co_firstlineno, code.co_qualname))
    return _MON.DISABLE


_MON.use_tool_id(_TOOL, "blast-radius-probe")
_MON.register_callback(_TOOL, _MON.events.PY_START, _on_start)
_MON.set_events(_TOOL, _MON.events.PY_START)

_cov = coverage.Coverage(
    data_file=None,
    config_file=False,
    source=[os.path.join(ROOT, "sqlglot"), os.path.join(ROOT, "tests")],
    branch=False,
)
_cov.start()
_cov.switch_context("collect")


_classes_by_phase: dict[str, set[str]] = {"collect": set(), "test": set()}
_wrapped_roots: set = set()


def _make_new(original):
    def __new__(cls, *args, **kwargs):
        bucket = _classes_by_phase.get(_phase)
        if bucket is not None:
            bucket.add(f"{cls.__module__}:{cls.__qualname__}")
        if original is object.__new__:
            return original(cls)
        return original(cls, *args, **kwargs)

    return staticmethod(__new__)


def _wrap_module_classes(module):
    """Wrap __new__ on every ROOT class (no sqlglot base) defined in module, so
    instantiating it or any subclass records the concrete class."""
    for value in list(vars(module).values()):
        stack = [value]
        while stack:
            cls = stack.pop()
            if not isinstance(cls, type) or not cls.__module__.startswith("sqlglot"):
                continue
            if cls.__module__ != module.__name__ or cls in _wrapped_roots:
                continue
            stack.extend(v for v in vars(cls).values() if isinstance(v, type))  # nested classes
            bases = [b for b in cls.__mro__[1:] if b is not object]
            if any(b.__module__.startswith("sqlglot") for b in bases):
                continue
            if bases or issubclass(cls, enum.Enum):
                continue
            _wrapped_roots.add(cls)
            try:
                cls.__new__ = _make_new(cls.__new__)
            except (TypeError, AttributeError):
                pass


class _PostExecFinder:
    """Meta path finder that wraps sqlglot loaders so classes are instrumented
    right after their module executes (import-time instantiations included)."""

    def find_spec(self, name, path=None, target=None):
        if not (name == "sqlglot" or name.startswith("sqlglot.")):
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
            _wrap_module_classes(module)

        loader.exec_module = exec_module
        return spec


sys.meta_path.insert(0, _PostExecFinder())


def pytest_collection_finish(session):
    for name, module in list(sys.modules.items()):
        if module is not None and (name == "sqlglot" or name.startswith("sqlglot.")):
            _wrap_module_classes(module)


def pytest_runtest_setup(item):
    global _phase, _ran
    _phase = "test"
    _ran = True
    _cov.switch_context("test")
    _MON.restart_events()


def pytest_runtest_logreport(report):
    global _failed
    if report.failed:
        _failed = True


def pytest_sessionfinish(session, exitstatus):
    global _phase
    _phase = "done"
    _cov.stop()
    data = _cov.get_data()
    lines: dict[str, list[int]] = {}
    collect_lines: dict[str, list[int]] = {}
    for filename in data.measured_files():
        rel = _rel(filename)
        if rel is None:
            continue
        by_line = data.contexts_by_lineno(filename)
        test_lines = sorted(n for n, ctx in by_line.items() if "test" in ctx)
        coll_lines = sorted(n for n, ctx in by_line.items() if "collect" in ctx)
        if test_lines:
            lines[rel] = test_lines
        if coll_lines:
            collect_lines[rel] = coll_lines
    out = {
        "ran": _ran,
        "failed": _failed,
        "lines": lines,
        "collect_lines": collect_lines,
        "opens": {k: sorted(v) for k, v in _opens.items()},
        "import_opens": {k: sorted(v) for k, v in _import_opens.items()},
        "listdirs": {k: sorted(v) for k, v in _listdirs.items()},
        "classes": {k: sorted(v) for k, v in _classes_by_phase.items()},
        "calls": {k: sorted(v) for k, v in _calls.items()},
    }
    with open(os.environ["PROBE_OUT"], "w") as handle:
        json.dump(out, handle)
