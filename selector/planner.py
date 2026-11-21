"""Decide, for one commit, which tests could fail and which of those to verify.

Output is a Plan:
  certain   tests included without running (a module that no longer imports)
  candidates tests that could fail; light ones get verified by running them,
            heavy ones are included as they are
  everything True when the commit cannot be analysed (run every test)
  files     the patched file contents, for building the verification tree
"""

from __future__ import annotations

import ast
import posixpath
import re
from dataclasses import dataclass, field
from pathlib import Path

from . import analyze, equiv, patchset
from .maps import Maps

PYTEST_CONFIG_FILES = {"pytest.ini", "tox.ini", "setup.cfg", "pyproject.toml"}


@dataclass
class Plan:
    certain: int = 0
    candidates: int = 0
    everything: bool = False
    files: dict[str, bytes | None] = field(default_factory=dict)  # path -> new content (None = deleted)
    reasons: list[str] = field(default_factory=list)
    unverifiable: bool = False  # e.g. binary patch: cannot build the patched tree
    # Modules whose import-time code changed: import them on the patched tree;
    # if one fails, every test that imports it fails.
    import_check: dict[str, str] = field(default_factory=dict)  # module name -> path
    # Looped giant tests (maps.split): tests selected for a reason that cannot
    # be narrowed to particular queries, and for the rest the queries reached.
    whole: int = 0
    split: dict[int, int] = field(default_factory=dict)  # test -> query mask (-1 = all)
    # Class-level changes (selector/attrs.py can narrow them): the tests they
    # contributed, what candidates/whole were without them, whether every one
    # is in sqlglot/, and (path, first line) of functions whose code changed.
    def_mask: int = 0
    base_candidates: int = 0
    base_whole: int = 0
    defs_in_package: bool = True
    changed_lines: dict = field(default_factory=dict)  # path -> old lines in function bodies
    def_targets: list = field(default_factory=list)  # ("module:Class.Qual" | None, names)

    def narrow_definitions(self, mask: int) -> None:
        self.candidates = self.base_candidates | mask
        self.whole = self.base_whole | mask
        self.def_mask = mask


def module_name(path: str) -> str:
    mod = path[:-3] if path.endswith(".py") else path
    if mod.endswith("/__init__"):
        mod = mod[: -len("/__init__")]
    return mod.replace("/", ".")


def _function_starts(tree: ast.AST, start: int, end: int) -> set[int]:
    out = set()
    for node in ast.walk(tree):
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.Lambda)):
            first = min([node.lineno] + [d.lineno for d in getattr(node, "decorator_list", [])])
            if start <= first <= end:
                out.add(first)
    return out


def _class_node(tree: ast.AST, qualname: str):
    parts = qualname.split(".")
    nodes = tree.body
    found = None
    for part in parts:
        found = None
        for n in nodes:
            if isinstance(n, ast.ClassDef) and n.name == part:
                found = n
                break
        if found is None:
            return None
        nodes = found.body
    return found


def _pytest_config_touched(path: str, old: bytes | None, new: bytes | None) -> bool:
    name = posixpath.basename(path)
    if name == "conftest.py":
        return True
    if name not in PYTEST_CONFIG_FILES or "/" in path:
        return False
    if name == "pytest.ini":
        return True

    def sections(data: bytes | None) -> dict[str, bytes]:
        out: dict[str, list[bytes]] = {}
        cur = b""
        for line in (data or b"").split(b"\n"):
            m = re.match(rb"^\s*\[([^\]]+)\]", line)
            if m:
                cur = m.group(1).strip()
            out.setdefault(cur.decode("latin-1"), []).append(line)
        return {k: b"\n".join(v) for k, v in out.items()}

    a, b = sections(old), sections(new)
    for key in set(a) | set(b):
        if a.get(key) != b.get(key) and ("pytest" in key):
            return True
    return False


class Selector:
    def __init__(self, maps: Maps, pristine_root: Path, heavy_seconds: float,
                 durations: dict[int, float], def_budget: float):
        self.maps = maps
        self.root = pristine_root
        self.heavy_seconds = heavy_seconds
        self.durations = durations
        self.def_budget = def_budget  # seconds of light tests we accept verifying for a definition change
        self.heavy_mask = 0
        for n, s in durations.items():
            if s >= heavy_seconds:
                self.heavy_mask |= 1 << n

    def light_seconds(self, mask: int) -> float:
        total = 0.0
        m = mask & ~self.heavy_mask
        while m:
            low = m & -m
            total += self.durations[low.bit_length() - 1]
            m ^= low
        return total

    def plan(self, patch: bytes) -> Plan:
        plan = Plan()
        try:
            fps = patchset.parse(patch)
        except patchset.PatchError as error:
            plan.everything = True
            plan.reasons.append(f"unparseable patch: {error}")
            return plan
        if not fps:
            plan.reasons.append("empty patch")
            return plan
        for fp in fps:
            try:
                self._file(fp, plan)
            except patchset.PatchError as error:
                plan.everything = True
                plan.reasons.append(f"{fp.path}: {error}")
            except Exception as error:  # noqa: BLE001 - never crash on one file
                plan.everything = True
                plan.reasons.append(f"{fp.path}: internal error {type(error).__name__}: {error}")
        plan.base_candidates, plan.base_whole = plan.candidates, plan.whole
        self._whole(plan, plan.def_mask)
        return plan

    def _read(self, path: str | None) -> bytes | None:
        if path is None:
            return None
        p = self.root / path
        if not p.is_file():
            raise patchset.PatchError(f"{path} not in pristine tree")
        return p.read_bytes()

    def _file(self, fp: patchset.FilePatch, plan: Plan) -> None:
        m = self.maps
        old = self._read(fp.old_path) if fp.old_path else None
        if fp.binary:
            plan.unverifiable = True
            for p in fp.paths:
                self._whole(plan, m.openers(p) | m.importers(p) | m.listers(posixpath.dirname(p)))
            plan.reasons.append(f"{fp.path}: binary")
            if fp.path.endswith(".py") or posixpath.basename(fp.path) == "conftest.py":
                plan.everything = True
            return
        new = patchset.apply(old, fp)
        if fp.new_path is not None:
            plan.files[fp.new_path] = new
        if fp.old_path is not None and fp.old_path != fp.new_path:
            plan.files[fp.old_path] = None  # deleted or renamed away

        for p in fp.paths:
            if _pytest_config_touched(p, old if p == fp.old_path else None, new if p == fp.new_path else None):
                plan.everything = True
                plan.reasons.append(f"{p}: pytest configuration")
                return

        # Anyone who reads the file as data, or lists its directory when it
        # appears or disappears.
        for p in fp.paths:
            self._whole(plan, m.openers(p))
        if fp.old_path != fp.new_path:
            for p in fp.paths:
                self._whole(plan, m.listers(posixpath.dirname(p)))

        is_py = fp.path.endswith(".py")
        if not is_py:
            plan.reasons.append(f"{fp.path}: data file -> openers")
            return

        if fp.old_path is None or fp.new_path is None or fp.old_path != fp.new_path:
            # Module added, removed or moved: whoever imported the old one.
            if fp.old_path is not None:
                self._whole(plan, m.importers(fp.old_path))
            if fp.new_path is not None:
                try:
                    ast.parse(new or b"")
                except (SyntaxError, ValueError):
                    pass
            plan.reasons.append(f"{fp.path}: module added/removed/renamed")
            return

        findings = analyze.analyze_python(
            fp.path, old, new, fp.changed_old_lines(), fp.insertion_points(),
            fp.changed_new_lines(), fp.replaced_new_lines(),
        )
        if not findings:
            plan.reasons.append(f"{fp.path}: no semantic change")
            return
        if self._equivalent_swaps(fp.path, old, new):
            plan.reasons.append(f"{fp.path}: only comparisons changed, and they agree on every value the suite feeds them")
            return
        old_tree = None
        for f in findings:
            if f.kind == "global":
                plan.everything = True
                plan.reasons.append(f"{fp.path}: {f.why}")
            elif f.kind == "syntax_error":
                imp = m.importers(fp.path)
                plan.certain |= imp
                plan.whole |= imp
                plan.reasons.append(f"{fp.path}: syntax error -> {bin(imp).count('1')} importers")
            elif f.kind == "lines":
                if f.func is not None:
                    plan.changed_lines.setdefault(fp.path, set()).update(f.lines)
                t = m.lines(fp.path, f.lines)
                if f.func is not None:
                    called = m.called(fp.path, f.func)
                    if called is not None:
                        t &= called
                plan.candidates |= t
                self._split(plan, t, fp.path, f)
                plan.reasons.append(f"{fp.path}: {f.why} -> {bin(t).count('1')}")
            elif f.kind == "function":
                if f.func is not None:
                    plan.changed_lines.setdefault(fp.path, set()).update(f.lines)
                called = m.called(fp.path, f.func) if f.func is not None else None
                t = called if called is not None else m.lines(fp.path, f.lines)
                plan.candidates |= t
                self._split(plan, t, fp.path, f)
                plan.reasons.append(f"{fp.path}: {f.why} -> {bin(t).count('1')}")
            elif f.kind == "definition":
                if old_tree is None:
                    old_tree = analyze.parse(old, fp.path)
                if fp.path.startswith("sqlglot/"):
                    plan.import_check[module_name(fp.path)] = fp.path
                t = self._definition(fp.path, old_tree, f)
                plan.def_mask |= t
                owner = f"{module_name(fp.path)}:{f.owner}" if f.owner else None
                plan.def_targets.append((owner, frozenset(f.names)))
                if not fp.path.startswith("sqlglot/"):
                    plan.defs_in_package = False
                plan.reasons.append(f"{fp.path}: definition {f.owner}.{sorted(f.names)} -> {bin(t).count('1')}")

    def _equivalent_swaps(self, path: str, old: bytes, new: bytes) -> bool:
        """True when the file's only changes are to comparisons, and at every
        changed comparison everything the whole suite fed it (on the pinned
        commit) gives the same result before and after: see selector/equiv.py.
        A patched run then matches the pristine one step for step."""
        if self.maps.types is None or self.maps.values is None or not path.startswith("sqlglot/"):
            return False
        try:
            changes = analyze.compare_changes(analyze.parse(old, path), analyze.parse(new, path))
        except (SyntaxError, ValueError, RecursionError):
            return False
        if not changes:
            return False
        return equiv.proven(path, changes, self.maps.types, self.maps.values)

    @staticmethod
    def _whole(plan: Plan, mask: int) -> None:
        plan.candidates |= mask
        plan.whole |= mask

    def _split(self, plan: Plan, tests: int, path: str, f: analyze.Finding) -> None:
        """For looped giant tests among `tests`, record which queries the
        function-body change reaches. Nothing attributable means all."""
        hit = tests & self.maps.split_mask
        while hit:
            low = hit & -hit
            n = low.bit_length() - 1
            hit ^= low
            q = self.maps.split[n].queries_for(path, f.lines, f.func, f.kind)
            if q == 0:
                q = -1
            prev = plan.split.get(n, 0)
            plan.split[n] = -1 if (q == -1 or prev == -1) else prev | q

    def _tree(self, path: str):
        cache = self.__dict__.setdefault("_trees", {})
        if path not in cache:
            try:
                cache[path] = ast.parse((self.root / path).read_bytes())
            except (OSError, SyntaxError, ValueError):
                cache[path] = None
        return cache[path]

    def _refined(self, path: str, tree: ast.AST, owner: str | None, names: frozenset[str],
                 depth: int, seen: set) -> int:
        """Tests that can observe a change to `names` defined at owner level
        (owner=None: module level) of `path`."""
        m = self.maps
        module = module_name(path)
        class_starts = {
            min([n.lineno] + [d.lineno for d in n.decorator_list])
            for n in ast.walk(tree) if isinstance(n, ast.ClassDef)
        }
        if owner:
            refined = m.instantiators(f"{module}:{owner}")
            node = _class_node(tree, owner)
            if node is not None:
                refined |= m.calls_in_span(path, node.lineno, node.end_lineno, exclude=class_starts)
            # explicit Class.NAME reads elsewhere
            refined |= self._refs(names, depth, seen)
            return refined
        if names and "*" not in names and all(n in m.refs for n in names):
            # Module-level constants: exactly the code that references them.
            return self._refs(names, depth, seen)
        refined = 0
        for cls in m.classes_in_module(module):
            refined |= m.instantiators(cls)
        refined |= m.calls_in_span(path, 2, 10**9, exclude=class_starts)
        refined |= self._refs(names, depth, seen)
        return refined

    def _refs(self, names: frozenset[str], depth: int, seen: set) -> int:
        m = self.maps
        out = 0
        for name in names:
            for f, scope in m.refs.get(name, ()):
                if scope > 0:
                    c = m.called(f, scope)
                    out |= c if c is not None else 0
                    continue
                line = -scope
                if (f, line) in seen:
                    continue
                seen.add((f, line))
                tree = self._tree(f)
                if tree is None or depth >= 4:
                    out |= m.importers(f)
                    continue
                unit = analyze.innermost(analyze.build_units(tree), line)
                if unit.kind in ("function", "lambda"):
                    c = m.called(f, unit.start)
                    out |= c if c is not None else m.importers(f)
                    continue
                stmt = analyze.innermost_stmt(unit.node, line)
                stmt_names = frozenset(analyze._target_names(stmt)) if stmt is not None else frozenset({"*"})
                owner = unit.qualname if unit.kind == "class" else None
                out |= self._refined(f, tree, owner, stmt_names, depth + 1, seen)
        return out

    def _definition(self, path: str, old_tree: ast.AST, f: analyze.Finding) -> int:
        """Tests a class- or module-level change can affect.

        importers: every test that loaded the module (sound superset: code that
        is never imported cannot matter). refined: tests that instantiated an
        affected class (or subclass / nested class), called a function defined
        in the changed scope, or ran code referencing a changed module-level
        name. Light tests: verify all importers when that is cheap, else the
        refined set. Heavy tests: refined only. Import-time failures are caught
        separately by the import check.
        """
        m = self.maps
        importers = m.importers(path)
        if tests_from_tests_dir(path):
            return importers
        refined = self._refined(path, old_tree, f.owner, f.names, 0, set())
        if importers:
            refined &= importers
        if self.light_seconds(importers) <= self.def_budget:
            return (importers & ~self.heavy_mask) | (refined & self.heavy_mask)
        return refined


def tests_from_tests_dir(path: str) -> bool:
    return path.startswith("tests/")
