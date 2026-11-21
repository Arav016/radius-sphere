"""Fingerprint the state of every sqlglot class after import.

  python -m selector.fingerprint <sqlglot_root> <out.json>      (or fingerprint(root))

Imports every module under <root>/sqlglot in sorted order, then hashes the
value of every attribute in every sqlglot class's own __dict__ ("module:qual"
-> {attr: digest}) and every module global ("module" -> {name: digest}).

Comparing the pinned commit's fingerprint with a patched tree's tells exactly
which class attributes end up different once import-time code (metaclasses,
class bodies that copy a parent's tables, __init_subclass__, ...) has run.
Digests are deterministic across processes: no ids, set elements are sorted,
line numbers are left out of code objects (so moving a function down a few
lines does not change it). Values that cannot be hashed faithfully get a
unique digest, so they always count as changed.
"""

from __future__ import annotations

import enum
import functools
import hashlib
import importlib
import json
import os
import re
import sys
import types

_UNIQUE = [0]


def _modules(root: str) -> list[str]:
    out = []
    base = os.path.join(root, "sqlglot")
    for dirpath, _, files in os.walk(base, followlinks=True):
        for f in files:
            if not f.endswith(".py"):
                continue
            rel = os.path.relpath(os.path.join(dirpath, f), root)[:-3].replace(os.sep, ".")
            if rel.endswith(".__init__"):
                rel = rel[: -len(".__init__")]
            if rel.endswith("__main__"):
                continue
            out.append(rel)
    return sorted(out)


class _Hasher:
    def __init__(self, sort_all: bool = False, root: str = ""):
        self.root = root
        self.sort_all = sort_all  # every container compared as a bag (unstable entries)
        self.memo: dict[int, str] = {}
        self.keep: list = []  # keep memoized objects alive so ids stay unique
        self.active: dict[int, int] = {}  # id -> depth, objects being hashed
        self.low = 1 << 30  # shallowest in-progress ancestor referenced so far

    def h(self, x) -> str:
        t = type(x)
        if t is str and self.root and self.root in x:
            x = x.replace(self.root, "<ROOT>")  # paths into the checkout: same in any copy
        if x is None or t in (bool, int, float, complex, str, bytes):
            return _digest(f"{t.__name__}:{x!r}")
        key = id(x)
        got = self.memo.get(key)
        if got is not None:
            return got
        depth = self.active.get(key)
        if depth is not None:
            # a back reference: the digest of everything between here and
            # that ancestor depends on where the walk entered the cycle, so
            # none of it is memoized (see below)
            self.low = min(self.low, depth)
            return "cycle"
        my_depth = len(self.active)
        self.active[key] = my_depth
        saved_low, self.low = self.low, 1 << 30
        try:
            d = self._h(x, t)
        except RecursionError:
            d = self._unique()
        finally:
            del self.active[key]
        if self.low >= my_depth:
            self.memo[key] = d  # no reference to anything still in progress
            self.keep.append(x)
            self.low = saved_low
        else:
            self.low = min(saved_low, self.low)
        return d

    def _unique(self) -> str:
        _UNIQUE[0] += 1
        return f"unique{os.getpid()}:{_UNIQUE[0]}"

    def _h(self, x, t) -> str:
        if t.__module__ == "typing" or t is types.GenericAlias or t is getattr(types, "UnionType", None):
            return _digest(f"typing:{x!r}")
        if t.__module__ == "_abc" or t.__name__ in ("RLock", "lock") and t.__module__ == "_thread":
            return _digest(f"opaque-ok:{_qual(t)}")  # caches / locks: no semantic state
        if t.__module__ == "datetime":
            return _digest(f"datetime:{x!r}")
        if t.__name__ == "_tuplegetter":
            return _digest(f"tuplegetter:{x.__reduce__()[1][0]}")
        if t in (type({}.keys()), type({}.values()), type({}.items())):
            return _digest(t.__name__ + ":" + ",".join(self.h(e) for e in x))
        if isinstance(x, enum.Enum):
            return _digest(f"enum:{_qual(t)}.{x.name}")
        if isinstance(x, type):
            return _digest(f"class:{_qual(x)}")
        if t is types.ModuleType:
            return _digest(f"module:{x.__name__}")
        if t in (tuple, list):
            parts = [self.h(e) for e in x]
            if self.sort_all:
                parts.sort()
            return _digest(t.__name__ + ":" + ",".join(parts))
        if t is types.MappingProxyType:
            x = dict(x)
            t = dict
        if t is dict or (isinstance(x, dict) and t.__module__ in ("builtins", "collections")):
            items = [f"{self.h(k)}={self.h(v)}" for k, v in x.items()]
            if self.sort_all or any(_identity_hashed(k) for k in x):
                # keyed by classes/functions/objects hashed by address: when
                # built from a set their order is random in every process, so
                # no test can rely on it; compare as a mapping
                items.sort()
            body = ",".join(items)
            extra = self.h(getattr(x, "default_factory", None))
            return _digest(f"{_qual(t)}:{extra}:{body}")
        if t in (set, frozenset):
            return _digest(t.__name__ + ":" + ",".join(sorted(self.h(e) for e in x)))
        if t is types.FunctionType:
            return _digest("fn:" + ",".join([
                x.__qualname__, self.code(x.__code__), self.h(x.__defaults__), self.h(x.__kwdefaults__),
                self.h(tuple(c.cell_contents if _cell_ok(c) else "<empty>" for c in (x.__closure__ or ()))),
                self.h(dict(x.__dict__)),
            ]))
        if t in (staticmethod, classmethod):
            return _digest(f"{t.__name__}:{self.h(x.__func__)}")
        if t is property:
            return _digest(f"property:{self.h(x.fget)},{self.h(x.fset)},{self.h(x.fdel)}")
        if t is functools.partial:
            return _digest(f"partial:{self.h(x.func)},{self.h(x.args)},{self.h(x.keywords)}")
        if t is types.MethodType:
            return _digest(f"method:{self.h(x.__func__)},{self.h(x.__self__)}")
        if t is types.BuiltinFunctionType or t is types.BuiltinMethodType:
            owner = getattr(x, "__self__", None)
            if owner is None or isinstance(owner, types.ModuleType):
                return _digest(f"builtin:{getattr(x, '__module__', '')}.{x.__qualname__}")
            if isinstance(owner, type):
                return _digest(f"builtin:{_qual(owner)}.{x.__name__}")
            return self._unique()
        if t is types.CodeType:
            return self.code(x)
        if t is re.Pattern:
            return _digest(f"re:{x.pattern!r}:{x.flags}")
        if t in (types.WrapperDescriptorType, types.MethodDescriptorType, types.GetSetDescriptorType,
                 types.MemberDescriptorType, types.ClassMethodDescriptorType):
            return _digest(f"descr:{_qual(x.__objclass__)}.{x.__name__}")
        if isinstance(x, functools.cached_property):
            return _digest(f"cached_property:{self.h(x.func)}")
        # Generic objects: their type plus their attributes. Without either a
        # __dict__ or __slots__ we cannot see their state: unique.
        state = []
        has_state = False
        d = getattr(x, "__dict__", None)
        if isinstance(d, dict):
            has_state = True
            state.append(self.h(dict(d)))
        for klass in t.__mro__:
            for s in klass.__dict__.get("__slots__", ()) if isinstance(klass.__dict__.get("__slots__", ()), (tuple, list)) else ():
                has_state = True
                state.append(f"{s}={self.h(getattr(x, s, '<unset>'))}")
        if not has_state or t.__module__ == "builtins":
            return self._unique()
        return _digest(f"obj:{_qual(t)}:" + ",".join(state))

    def code(self, c: types.CodeType) -> str:
        consts = ",".join(self.code(k) if isinstance(k, types.CodeType) else self.h(k) for k in c.co_consts)
        return _digest("code:" + ",".join([
            c.co_name, c.co_code.hex(), consts, repr(c.co_names), repr(c.co_varnames),
            repr(c.co_freevars), repr(c.co_cellvars), str(c.co_flags), str(c.co_argcount),
            str(c.co_kwonlyargcount), str(c.co_posonlyargcount),
            c.co_exceptiontable.hex() if hasattr(c, "co_exceptiontable") else "",
        ]))


def _identity_hashed(k) -> bool:
    t = type(k)
    if isinstance(k, type) or t in (types.FunctionType, types.BuiltinFunctionType, types.MethodType):
        return True
    return getattr(t, "__hash__", None) is object.__hash__


def _cell_ok(c) -> bool:
    try:
        c.cell_contents
        return True
    except ValueError:
        return False


def _qual(t) -> str:
    return f"{getattr(t, '__module__', '?')}:{getattr(t, '__qualname__', getattr(t, '__name__', '?'))}"


def _digest(s: str) -> str:
    return hashlib.blake2b(s.encode("utf-8", "surrogatepass"), digest_size=10).hexdigest()


def _classes(mod: types.ModuleType):
    """Classes defined in `mod`, nested ones included."""
    seen = set()
    stack = [v for v in vars(mod).values() if isinstance(v, type)]
    while stack:
        c = stack.pop()
        if id(c) in seen or c.__module__ != mod.__name__:
            continue
        seen.add(id(c))
        yield c
        stack.extend(v for v in vars(c).values() if isinstance(v, type))


_FUNCLIKE = (types.FunctionType, staticmethod, classmethod, property, functools.cached_property,
             types.MethodType, types.BuiltinFunctionType)


def _entry(hs: _Hasher, bag: _Hasher, v, unstable: bool, root: str) -> list:
    digest = (bag if unstable else hs).h(v)
    if isinstance(v, _FUNCLIKE):
        f = v
        for _ in range(3):
            f = getattr(f, "__func__", None) or getattr(f, "fget", None) or getattr(f, "func", None) or f
        code = getattr(f, "__code__", None)
        loc = None
        if code is not None and code.co_filename.startswith(root):
            last = max((ln for _, _, ln in code.co_lines() if ln is not None), default=code.co_firstlineno)
            loc = f"{os.path.relpath(code.co_filename, root).replace(os.sep, '/')}:{code.co_firstlineno}:{last}"
        return ["f", digest, loc]
    return ["d", digest]


def fingerprint(root: str, unstable: set | None = None) -> dict:
    """unstable: {"module:qual|attr" or "module|name"} hashed as bags."""
    unstable = unstable or set()
    sys.path.insert(0, root)
    failed = []
    for m in _modules(root):
        try:
            importlib.import_module(m)
        except BaseException:  # noqa: BLE001
            failed.append(m)
    hs, bag = _Hasher(root=root), _Hasher(sort_all=True, root=root)
    classes: dict[str, dict[str, list]] = {}
    globals_: dict[str, dict[str, list]] = {}
    pkg = os.path.join(root, "sqlglot")
    for name in sorted(n for n in sys.modules if n == "sqlglot" or n.startswith("sqlglot.")):
        mod = sys.modules[name]
        if mod is None or not (getattr(mod, "__file__", None) or "").startswith(pkg):
            continue
        globals_[name] = {k: _entry(hs, bag, v, f"{name}|{k}" in unstable, root)
                          for k, v in vars(mod).items() if not k.startswith("__")}
        for c in _classes(mod):
            q = _qual(c)
            classes[q] = {k: _entry(hs, bag, v, f"{q}|{k}" in unstable, root)
                          for k, v in vars(c).items() if k not in ("__dict__", "__weakref__", "__doc__")}
    return {"classes": classes, "globals": globals_, "failed": failed}


def diff(old: dict, new: dict) -> dict:
    """Changed entries between two fingerprints:
      attrs    [(class, attr, old_entry | None, new_entry | None)]
      classes  classes present in only one of them
      globals  [(module, name, old_entry | None, new_entry | None)]
      failed   modules that fail to import only in `new`"""
    attrs, classes, globals_ = [], [], []
    oc, nc = old["classes"], new["classes"]
    for q in sorted(set(oc) | set(nc)):
        if q not in oc or q not in nc:
            classes.append(q)
            continue
        a, b = oc[q], nc[q]
        for k in sorted(set(a) | set(b)):
            ea, eb = a.get(k), b.get(k)
            if ea is None or eb is None or ea[:2] != eb[:2]:
                attrs.append((q, k, ea, eb))
    og, ng = old["globals"], new["globals"]
    for m in sorted(set(og) | set(ng)):
        a, b = og.get(m, {}), ng.get(m, {})
        for k in sorted(set(a) | set(b)):
            ea, eb = a.get(k), b.get(k)
            if ea is None or eb is None or ea[:2] != eb[:2]:
                globals_.append((m, k, ea, eb))
    return {"attrs": attrs, "classes": classes, "globals": globals_,
            "failed": sorted(set(new["failed"]) - set(old["failed"]))}


def main() -> None:
    root, out = os.path.realpath(sys.argv[1]), sys.argv[2]
    unstable = set(json.loads(open(sys.argv[3]).read())) if len(sys.argv) > 3 else set()
    import time
    t = time.process_time()
    fp = fingerprint(root, unstable)
    fp["cpu"] = time.process_time() - t
    with open(out + ".tmp", "w") as handle:
        json.dump(fp, handle, separators=(",", ":"))
    os.replace(out + ".tmp", out)


if __name__ == "__main__":
    main()
