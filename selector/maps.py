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
