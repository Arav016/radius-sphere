"""Turn one changed file into findings the maps can answer.

The analysis is structural, never a lookup of known edits:

* Removed/replaced lines are located in the OLD syntax tree, added lines in the
  NEW tree. Each location belongs to a unit: a function body, a lambda body, a
  class body or the module body.
* A change inside a function/lambda body is a runtime change: only tests that
  executed that statement (old tree) can behave differently. A pure insertion
  into an existing function maps to every test that executed that function.
* A change at class or module level (assignments, def/class headers, decorators,
  imports, new or removed definitions) is a definition change of its owner.
* A unit whose syntax tree is identical before and after (comments, blank
  lines, formatting) contributes nothing, except to tests that read the file
  as text, which the caller always adds.
* Compile-level effects (a name becoming local, a function becoming a
  generator, changed closures) widen a runtime change to the whole function.
* A file that no longer compiles breaks every test that imports it.
"""

from __future__ import annotations

import ast
from dataclasses import dataclass, field

FUNC_TYPES = (ast.FunctionDef, ast.AsyncFunctionDef)


@dataclass
class Finding:
    kind: str  # "lines" | "function" | "definition" | "syntax_error" | "global"
    path: str
    lines: frozenset[int] = frozenset()  # old-file lines (kind lines/function)
    owner: str | None = None  # class qualname for definition changes; None = module
    names: frozenset[str] = frozenset()  # names defined/changed at owner level; "*" = any
    func: int | None = None  # co_firstlineno (old file) of the enclosing function/lambda
    why: str = ""


@dataclass
class Unit:
    key: tuple  # qualname path with occurrence index, e.g. (("Foo", 0), ("bar", 0))
    kind: str  # "module" | "class" | "function" | "lambda"
    node: ast.AST
    start: int  # first line including decorators
    end: int
    body_start: int  # first line of the body region
    parent: "Unit | None" = None
    children: list = field(default_factory=list)

    @property
    def qualname(self) -> str:
        return ".".join(name for name, _ in self.key)

    @property
    def class_qualname(self) -> str | None:
        """Qualname of the innermost class this unit is (or is directly inside)."""
        unit = self
        while unit is not None and unit.kind != "class":
            if unit.kind in ("function", "lambda"):
                return None
            unit = unit.parent
        return unit.qualname if unit is not None else None


def _dump(node: ast.AST) -> str:
    return ast.dump(node, annotate_fields=False, include_attributes=False)


def build_units(tree: ast.Module) -> Unit:
    root = Unit((), "module", tree, 1, 10**9, 1)

    def visit(node: ast.AST, parent: Unit, counts: dict):
        for child in ast.iter_child_nodes(node):
            unit = None
            if isinstance(child, (ast.ClassDef, *FUNC_TYPES)):
                name = child.name
                idx = counts.get(name, 0)
                counts[name] = idx + 1
                start = min([child.lineno] + [d.lineno for d in child.decorator_list])
                body_start = child.body[0].lineno if child.body else child.lineno
                unit = Unit(
                    parent.key + ((name, idx),),
                    "class" if isinstance(child, ast.ClassDef) else "function",
                    child, start, child.end_lineno, body_start, parent,
                )
            elif isinstance(child, ast.Lambda):
                idx = counts.get("<lambda>", 0)
                counts["<lambda>"] = idx + 1
                unit = Unit(
                    parent.key + (("<lambda>", idx),), "lambda", child,
                    child.lineno, child.end_lineno, child.body.lineno, parent,
                )
            if unit is not None:
                parent.children.append(unit)
                visit(child, unit, {})
            else:
                visit(child, parent, counts)

    visit(tree, root, {})
    return root


def innermost(unit: Unit, line: int) -> Unit:
    for child in unit.children:
        if child.start <= line <= child.end:
            return innermost(child, line)
    return unit


def index_units(root: Unit) -> dict[tuple, Unit]:
    out = {}
    stack = [root]
    while stack:
        u = stack.pop()
        out[u.key] = u
        stack.extend(u.children)
    return out


def _stmt_lists(node: ast.AST):
    for name in ("body", "orelse", "finalbody", "handlers", "cases"):
        value = getattr(node, name, None)
        if isinstance(value, list):
            yield value


def innermost_stmt(container: ast.AST, line: int) -> ast.stmt | None:
    """Innermost statement (not crossing into nested defs/classes) containing line."""
    best = None
    for stmts in _stmt_lists(container):
        for s in stmts:
            if not hasattr(s, "lineno"):
                continue
            if s.lineno <= line <= s.end_lineno:
                best = s
                if isinstance(s, (ast.ClassDef, *FUNC_TYPES)):
                    return s
                deeper = innermost_stmt(s, line)
                return deeper or s
    return best


def head_span(s: ast.AST) -> range:
    """Lines whose execution means statement s ran: for compound statements the
    header up to the first nested statement, else the whole statement."""
    first_child = None
    for stmts in _stmt_lists(s):
        for c in stmts:
            if hasattr(c, "lineno"):
                first_child = c.lineno if first_child is None else min(first_child, c.lineno)
    end = s.end_lineno
    if first_child is not None and first_child > s.lineno:
        end = first_child - 1
    return range(s.lineno, end + 1)


def _target_names(s: ast.AST) -> set[str]:
    names: set[str] = set()
    if isinstance(s, (ast.ClassDef, *FUNC_TYPES)):
        names.add(s.name)
    elif isinstance(s, (ast.Assign, ast.AugAssign, ast.AnnAssign)):
        targets = s.targets if isinstance(s, ast.Assign) else [s.target]
        for t in targets:
            for n in ast.walk(t):
                if isinstance(n, ast.Name):
                    names.add(n.id)
                elif isinstance(n, ast.Attribute):
                    names.add(n.attr)
    elif isinstance(s, (ast.Import, ast.ImportFrom)):
        for a in s.names:
            names.add((a.asname or a.name).split(".")[0])
    else:
        names.add("*")
    return names


def _code_signature(tree: ast.Module, filename: str) -> dict[str, tuple]:
    """Per-function compile-level facts keyed by qualname-ish path."""
    try:
        code = compile(tree, filename, "exec", dont_inherit=True)
    except (SyntaxError, ValueError):
        return {}
    out: dict[str, tuple] = {}

    def walk(co, prefix):
        name = f"{prefix}.{co.co_name}" if prefix else co.co_name
        key = name
        k = 0
        while key in out:
            k += 1
            key = f"{name}#{k}"
        out[key] = (
            co.co_varnames, co.co_cellvars, co.co_freevars, co.co_flags,
            co.co_argcount, co.co_kwonlyargcount, co.co_posonlyargcount,
        )
        for c in co.co_consts:
            if hasattr(c, "co_code"):
                walk(c, name)

    walk(code, "")
    return out


def analyze_python(path: str, old: bytes, new: bytes, changed_old: set[int],
                   insert_points: set[int], changed_new: set[int],
                   replaced_new: set[int]) -> list[Finding]:
    """changed_old: removed/replaced old lines. insert_points: pure-insertion
    positions in old coordinates. changed_new: added new lines. replaced_new:
    the subset of added lines that sit next to removed lines (replacements)."""
    try:
        new_tree = ast.parse(new, filename=path)
    except (SyntaxError, ValueError) as error:
        return [Finding("syntax_error", path, why=f"does not compile: {error}")]
    try:
        old_tree = ast.parse(old, filename=path)
    except (SyntaxError, ValueError):
        return [Finding("global", path, why="pristine file does not parse")]

    if _dump(old_tree) == _dump(new_tree):
        return []  # comments / formatting only

    old_root, new_root = build_units(old_tree), build_units(new_tree)
    old_units, new_units = index_units(old_root), index_units(new_root)
    findings: list[Finding] = []

    def unit_changed(key: tuple) -> bool:
        a, b = old_units.get(key), new_units.get(key)
        if a is None or b is None:
            return True
        return _dump(a.node) != _dump(b.node)

    def body_lines(u: Unit) -> frozenset[int]:
        return frozenset(range(u.body_start, u.end + 1))

    def definition(u: Unit, stmt_names: set[str], why: str):
        # A definition change of unit u's owner. For a function/lambda unit this
        # means its header changed: the function itself plus its owner.
        if u.kind in ("function", "lambda"):
            old_u = old_units.get(u.key)
            if old_u is not None:
                findings.append(Finding("function", path, body_lines(old_u), func=old_u.start,
                                        why=why + " (header)"))
            parent = u.parent
            name = u.key[-1][0] if u.kind == "function" else "*"
            owner = parent.class_qualname if parent.kind == "class" else None
            if parent.kind in ("function", "lambda"):
                # nested def: the enclosing function changed at runtime
                op = old_units.get(parent.key)
                if op is not None:
                    findings.append(Finding("function", path, body_lines(op), func=op.start,
                                            why=why + " (nested def)"))
                return
            findings.append(Finding("definition", path, owner=owner, names=frozenset({name}), why=why))
            return
        owner = u.qualname if u.kind == "class" else None
        findings.append(Finding("definition", path, owner=owner, names=frozenset(stmt_names), why=why))

    def locate(tree_units: dict, root: Unit, line: int, side: str, replaced: bool):
        u = innermost(root, line)
        if not unit_changed(u.key):
            return
        if u.kind == "lambda":
            old_u = old_units.get(u.key)
            if old_u is None:
                definition(u.parent if u.parent else u, {"*"}, f"{side} new lambda")
                return
            findings.append(Finding("function", path, frozenset(range(old_u.start, old_u.end + 1)),
                                    func=old_u.start, why=f"{side} lambda change"))
            return
        if u.kind == "function":
            if line < u.body_start:
                definition(u, {u.key[-1][0]}, f"{side} def header line {line}")
                return
            old_u = old_units.get(u.key)
            if old_u is None:
                definition(u, {u.key[-1][0]}, f"{side} new function")
                return
            if side == "old":
                s = innermost_stmt(u.node, line)
                span = head_span(s) if s is not None else range(line, line + 1)
                findings.append(Finding("lines", path, frozenset(span), func=old_u.start,
                                        why=f"old line {line}"))
            elif not replaced:
                findings.append(Finding("function", path, body_lines(old_u), func=old_u.start,
                                        why=f"insert at new line {line}"))
            return
        # class or module body
        if u.kind == "class" and line < u.body_start:
            definition(u, {"*"}, f"{side} class header line {line}")
            parent = u.parent
            owner = parent.qualname if parent.kind == "class" else None
            findings.append(Finding("definition", path, owner=owner,
                                    names=frozenset({u.key[-1][0]}), why=f"{side} class header"))
            return
        s = innermost_stmt(u.node, line)
        names = _target_names(s) if s is not None else {"*"}
        definition(u, names, f"{side} {u.kind}-level line {line}")

    for line in sorted(changed_old):
        locate(old_units, old_root, line, "old", False)
    for line in sorted(changed_new):
        locate(new_units, new_root, line, "new", line in replaced_new)

    # Compile-level effects widen runtime changes to whole functions.
    old_sig, new_sig = _code_signature(old_tree, path), _code_signature(new_tree, path)
    if old_sig and new_sig:
        changed_funcs = {k for k in set(old_sig) | set(new_sig) if old_sig.get(k) != new_sig.get(k)}
        if changed_funcs:
            for key, u in old_units.items():
                if u.kind != "function":
                    continue
                dotted = "<module>." + ".".join(n for n, _ in key)
                if any(c == dotted or c.startswith(dotted + ".") or c.startswith(dotted + "#")
                       for c in changed_funcs):
                    findings.append(Finding("function", path, body_lines(u), func=u.start,
                                            why="compile-level change"))
    return findings
