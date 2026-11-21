"""Narrow class-level ("definition") changes to the tests that read what changed.

Two pieces of data, both from the pinned commit:

  maps.attr["reads"]   per test, the class attributes it read, keyed by the class
                       the lookup started from ("module:qual|NAME"; "K|*" for
                       a read of every attribute, "*|NAME" through super());
                       recorded with each test in its own process after every
                       sqlglot module was imported (dev/attr_probe.py)
  maps.attr["fp"]      fingerprint of every sqlglot class attribute and module
                       global after import (selector/fingerprint.py)

At scoring time the patched tree is fingerprinted the same way. The diff is
the complete set of class attributes whose post-import value differs, with
whatever metaclasses and class bodies derived from the edit. A test whose
behaviour changes must then either read one of those attributes, or run
changed function code, which line/call coverage already covers. Anything the
diff cannot vouch for sends the commit back to the old rule (refine -> None):
changed module globals holding data, added or removed classes, modules that
stop importing, changed attributes the probe did not instrument, function
objects that changed without a matching code change in the patch, or a
changed attribute that some test read during collection.
"""

from __future__ import annotations


class AttrIndex:
    def __init__(self, data: dict, maps):
        self.maps = maps
        self.names: set[str] = set(data["names"])
        self.fp: dict = data["fp"]
        self.unstable: list[str] = data.get("unstable", [])
        # entries whose value differs between identical runs (leftover loop
        # variables over sets of classes, ...): always treated as changed
        self.volatile: list[str] = data.get("volatile", [])
        # every attribute name loaded as `obj.NAME` anywhere in sqlglot/ or
        # tests/: a name outside `names` is only safe if it is not in here
        self.static_loads: set[str] = set(data.get("static_loads", []))
        self.mro: dict[str, set[str]] = {k: set(v) for k, v in data["mro"].items()}
        self.setup: set[str] = set(data["setup"])
        self.bad: int = int(data.get("bad", "0"), 16)
        # attr name -> [(class key, set index)]
        self.by_name: dict[str, list[tuple[str, int]]] = {}
        for key, idx in data["reads"].items():
            k, _, name = key.rpartition("|")
            self.by_name.setdefault(name, []).append((k, idx))

    def _matches(self, k: str, cls: str) -> bool:
        if k == "*":
            return True
        chain = self.mro.get(k)
        return chain is None or cls in chain  # unknown chain: assume it matches

    def readable(self, cls: str, name: str) -> int | None:
        """readers(), or None when some read of `name` could have gone
        unrecorded (a static `obj.NAME` load the probe did not instrument)."""
        if name not in self.names and (name in self.static_loads or name.startswith("__")):
            return None
        return self.readers(cls, name)

    def readers(self, cls: str, name: str) -> int | None:
        """Tests that read attribute `name` through `cls` or a subclass; None
        when a collection-time read makes it untraceable."""
        for key in self.setup:
            k, _, n = key.rpartition("|")
            if n in (name, "*") and self._matches(k, cls):
                return None
        mask = 0
        for n in (name, "*"):
            for k, idx in self.by_name.get(n, ()):
                if self._matches(k, cls):
                    mask |= self.maps._mask(idx)
        return mask


def lower_bound(index: AttrIndex, targets: list) -> int | None:
    """Tests that narrowing will keep for sure (readers of the attributes the
    patch edits directly), or None when narrowing cannot work or cannot be
    bounded (module-level edits, '*')."""
    mask = index.bad
    for owner, names in targets:
        if owner is None:
            return None  # module-level data: refine() always keeps the old rule
        if "*" in names:
            return index.bad
        for name in names:
            r = index.readable(owner, name)
            if r is None:
                return None
            mask |= r
    return mask


def refine(index: AttrIndex, delta: dict, changed: dict[str, set[int]]) -> tuple[int | None, str]:
    """Mask of tests the definition changes can affect, or None to keep the
    old rule. `changed`: old-file lines the patch changes inside function
    bodies (line/call coverage already covers tests running them)."""

    def explained(entry) -> bool:
        if not entry[2]:
            return False
        path, first, last = _loc(entry[2])
        return any(first <= ln <= last for ln in changed.get(path, ()))

    if delta["failed"]:
        return None, f"import fails: {delta['failed'][:3]}"
    if delta["classes"]:
        return None, f"classes added/removed: {delta['classes'][:3]}"
    for module, name, old, new in delta["globals"]:
        if old is not None and new is not None and old[0] == "f" and new[0] == "f" and explained(old):
            continue
        return None, f"module global {module}.{name} changed"
    mask = index.bad
    hits = []
    volatile = set(index.volatile)
    for key in index.volatile:
        cls, _, name = key.rpartition("|")
        if ":" not in cls:
            continue  # a module global: compared below like any other
        r = index.readable(cls, name)
        if r is None:
            return None, f"volatile {cls}.{name} cannot be traced"
        mask |= r
    for cls, name, old, new in delta["attrs"]:
        if f"{cls}|{name}" in volatile:
            continue
        if old is not None and new is not None and old[0] == "f" and new[0] == "f":
            if explained(old):
                continue  # a method whose body changed: coverage handles it
            if name not in index.names and name in index.static_loads:
                return None, f"{cls}.{name} (function) changed without its code changing"
        r = index.readable(cls, name)
        if r is None:
            return None, f"{cls}.{name}: reads not fully recorded"
        mask |= r
        hits.append(f"{cls.rsplit(':', 1)[-1]}.{name}")
    return mask, ", ".join(hits[:6]) + (" ..." if len(hits) > 6 else "")


def _loc(s: str) -> tuple[str, int, int]:
    path, first, last = s.rsplit(":", 2)
    return path, int(first), int(last)


def start_fingerprint(app: str, farm: str, out: str, unstable: list[str]):
    """Fingerprint the patched tree in a fresh interpreter (fixed hash seed,
    like the pristine fingerprint). Returns the Popen."""
    import json as _json
    import os
    import subprocess
    import sys

    unstable_path = out + ".unstable.json"
    with open(unstable_path, "w") as h:
        _json.dump(unstable, h)
    code = ("import sys; sys.path.insert(0, sys.argv[1]); "
            "sys.argv = [sys.argv[0]] + sys.argv[2:]; "
            "from selector import fingerprint as f; f.main()")
    env = {
        "PATH": os.environ.get("PATH", "/usr/local/bin:/usr/bin:/bin"),
        "HOME": os.environ.get("HOME", "/tmp"),
        "PYTHONHASHSEED": "0",
        "PYTHONDONTWRITEBYTECODE": "1",
        "SKIP_INTEGRATION": "0",
    }
    return subprocess.Popen([sys.executable, "-I", "-c", code, app, farm, out, unstable_path],
                            cwd=farm, env=env, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
