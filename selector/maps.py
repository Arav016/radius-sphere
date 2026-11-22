"""Load the compiled map and answer 'which tests depend on X' as bitmasks."""

from __future__ import annotations

import gzip
import json
from pathlib import Path


class Maps:
    def __init__(self, path: Path):
        data = json.loads(gzip.decompress(path.read_bytes()))
        self.n: int = data["n"]
        self._sets: list[str] = data["sets"]
        self._cache: dict[int, int] = {}
        self._lines: dict[str, dict[str, int]] = data["lines"]
        self._calls: dict[str, dict[str, int]] = data["calls"]
        self._opens: dict[str, int] = data["opens"]
        self._imports: dict[str, int] = data["imports"]
        self._listdirs: dict[str, int] = data["listdirs"]
        self._classes: dict[str, int] = data["classes"]
        self._file_tests: dict[str, int] = data["file_tests"]
        self.mro: dict[str, list[str]] = data["mro"]
        self.refs: dict[str, list] = data.get("refs", {})
        # measured CPU seconds to run each test here (in-process pool, 1 DuckDB thread)
        self.run_s: dict[int, float] = {int(k): v for k, v in data.get("run_s", {}).items()}
        self.missing: list[int] = data["missing"]
        self.failed_pristine: list[int] = data["failed_pristine"]
        self.all = (1 << self.n) - 1
        self._descendants: dict[str, list[str]] | None = None
        # Runtime types reaching each is / is not / == / != operand over the
        # whole suite: {path: {"line:col": {operand index: [[type, identity_eq, enum]]}}}
        self.types: dict | None = data.get("types")
        # Values reaching each single-operator comparison (see selector/equiv.py)
        self.values: dict | None = data.get("values")
        # Per-test class-attribute reads + pristine fingerprint (selector/attrs.py)
        self.attr: dict | None = data.get("attr")
        # Looped giant tests mapped per query (test number -> SplitMap)
        self.split: dict[int, SplitMap] = {int(k): SplitMap(v) for k, v in data.get("split", {}).items()}
        self.split_mask = 0
        for k in self.split:
            self.split_mask |= 1 << k
        # CPU of collecting each test file in a verification run, beyond the
        # fixed start (pytest + sqlglot import), measured in the scoring image.
        self.collect_base, self.collect_s = 0.7, {}
        cpath = path.parent / "collect_cost.json"
        if cpath.exists():
            c = json.loads(cpath.read_text())
            self.collect_base, self.collect_s = c["base"], c["files"]
        self.test_file: dict[int, str] = {}
        for f, i in self._file_tests.items():
            m = self._mask(i)
            while m:
                low = m & -m
                self.test_file.setdefault(low.bit_length() - 1, f)
                m ^= low

    def _mask(self, i: int | None) -> int:
        if i is None:
            return 0
        m = self._cache.get(i)
        if m is None:
            m = self._cache[i] = int(self._sets[i], 16)
        return m

    # -- line / call coverage ------------------------------------------------
    def lines(self, path: str, lines) -> int:
        table = self._lines.get(path)
        if not table:
            return 0
        m = 0
        for ln in lines:
            m |= self._mask(table.get(str(ln)))
        return m

    def called(self, path: str, first_line: int) -> int | None:
        """Tests in which the code object starting at first_line ran; None when
        the map has no record of that code object at all."""
        table = self._calls.get(path)
        if not table:
            return None
        i = table.get(str(first_line))
        return None if i is None else self._mask(i)

    def calls_in_span(self, path: str, start: int, end: int, exclude: set[int] = frozenset()) -> int:
        table = self._calls.get(path)
        if not table:
            return 0
        m = 0
        for k, i in table.items():
            ln = int(k)
            if start <= ln <= end and ln not in exclude:
                m |= self._mask(i)
        return m

    # -- files ------------------------------------------------------------------
    def openers(self, path: str) -> int:
        return self._mask(self._opens.get(path))

    def importers(self, path: str) -> int:
        return self._mask(self._imports.get(path))

    def listers(self, directory: str) -> int:
        return self._mask(self._listdirs.get(directory))

    def file_tests(self, test_file: str) -> int:
        return self._mask(self._file_tests.get(test_file))

    def known_file(self, path: str) -> bool:
        return path in self._lines or path in self._imports or path in self._opens

    # -- classes ------------------------------------------------------------------
    def descendants(self, key: str) -> list[str]:
        if self._descendants is None:
            d: dict[str, list[str]] = {}
            for cls, chain in self.mro.items():
                for base in chain:
                    d.setdefault(base, []).append(cls)
            self._descendants = d
        return self._descendants.get(key, [key])

    def _nested_children(self) -> dict[str, list[str]]:
        if getattr(self, "_nested", None) is None:
            nested: dict[str, list[str]] = {}
            for cls in self.mro:
                module, _, qual = cls.partition(":")
                if "." in qual:
                    nested.setdefault(f"{module}:{qual.rsplit('.', 1)[0]}", []).append(cls)
            self._nested = nested
        return self._nested

    def related_classes(self, key: str) -> set[str]:
        """key, its subclasses, classes nested in any of those, and so on."""
        nested = self._nested_children()
        out: set[str] = set()
        stack = [key]
        while stack:
            k = stack.pop()
            if k in out:
                continue
            out.add(k)
            stack.extend(self.descendants(k))
            stack.extend(nested.get(k, ()))
        return out

    def instantiators(self, key: str) -> int:
        """Tests that instantiated class `key`, a subclass, or a class nested
        in it (or in a subclass)."""
        m = 0
        for r in self.related_classes(key):
            m |= self._mask(self._classes.get(r))
        return m

    def classes_in_module(self, module: str) -> list[str]:
        prefix = module + ":"
        return [c for c in self.mro if c.startswith(prefix)]


class SplitMap:
    """Per-query map of one looped test (e.g. TPC-DS execution): which of its
    queries reach a line or function. Code reached during import/setUpClass
    is 'setup' and affects every query."""

    ALL = -1

    def __init__(self, d: dict):
        self.nodeid: str = d["nodeid"]
        self.method: str = d["method"]
        self.attr: str = d["attr"]
        self.n: int = d["n"]
        self.setup_cpu: float = d["setup_cpu"]
        self.q_cpu: list[float] = d["q_cpu"]
        self._setup_lines = {f: set(v) for f, v in d["setup_lines"].items()}
        self._setup_calls = {f: set(v) for f, v in d["setup_calls"].items()}
        self._lines: dict[str, dict[str, int]] = d["lines"]
        self._calls: dict[str, dict[str, int]] = d["calls"]
        self._sets = [int(s, 16) for s in d["sets"]]

    def queries_for(self, path: str, lines, func: int | None, kind: str) -> int:
        """Query mask a function-body change can affect, or ALL when the change
        reaches setup code or cannot be attributed to particular queries."""
        lines = set(lines)
        if lines & self._setup_lines.get(path, set()):
            return self.ALL
        if kind == "function" and (func is None or func in self._setup_calls.get(path, ())):
            return self.ALL
        called = None
        if func is not None:
            i = self._calls.get(path, {}).get(str(func))
            called = 0 if i is None else self._sets[i]
        if kind == "function":
            if called is None:
                return self.ALL
            return called
        table = self._lines.get(path, {})
        q = 0
        for ln in lines:
            i = table.get(str(ln))
            if i is not None:
                q |= self._sets[i]
        if called is not None:
            q &= called
        return q

    def cost(self, qmask: int) -> float:
        total = self.setup_cpu
        for i in range(self.n):
            if qmask >> i & 1:
                total += self.q_cpu[i]
        return total
