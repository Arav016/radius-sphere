"""Compile per-test probe outputs into the selector's map (runs on the host).

  python dev/compile_map.py <tests.json> <probe_dir> <class_tree.json> <out.json.gz> <sqlglot_src>

Every relation is "thing -> set of tests", stored as an index into a
deduplicated list of bitmasks (hex strings; bit i = test number i):

  lines     path -> line -> tests that executed it (during the test, or during
            the collection that preceded it in the same fresh process)
  calls     path -> co_firstlineno -> tests in which that code object started
  opens     path -> tests that opened the file as data
  imports   path -> tests that loaded the module through the import system
  listdirs  dir  -> tests that listed the directory
  classes   "module:qualname" -> tests that instantiated exactly that class
  file_tests test file -> its tests
  mro       class -> its MRO (within sqlglot)

Everything is derived from running the pinned commit's own tests.
"""

from __future__ import annotations

import gzip
import json
import sys
from collections import defaultdict
from pathlib import Path


def build_refs(src_root: Path) -> dict:
    """name -> [[file, scope]] for every reference to a name that some sqlglot
    module defines at module level. scope = co_firstlineno of the enclosing
    function/lambda, or -line for a module/class-level statement at that line."""
    import ast
    files = sorted(str(p.relative_to(src_root)).replace("\\", "/")
                   for p in list((src_root / "sqlglot").rglob("*.py")) + list((src_root / "tests").rglob("*.py")))
    trees = {}
    for f in files:
        try:
            trees[f] = ast.parse((src_root / f).read_bytes())
        except SyntaxError:
            pass
    defined: set[str] = set()
    for f, tree in trees.items():
        if not f.startswith("sqlglot/"):
            continue
        for node in tree.body:
            targets = []
            if isinstance(node, ast.Assign):
                targets = node.targets
            elif isinstance(node, (ast.AnnAssign, ast.AugAssign)):
                targets = [node.target]
            for t in targets:
                for n in ast.walk(t):
                    if isinstance(n, ast.Name):
                        defined.add(n.id)
    refs: dict[str, set] = defaultdict(set)

    def visit(node, scope, f):
        for child in ast.iter_child_nodes(node):
            if isinstance(child, (ast.FunctionDef, ast.AsyncFunctionDef, ast.Lambda)):
                first = min([child.lineno] + [d.lineno for d in getattr(child, "decorator_list", [])])
                # decorators and defaults run in the enclosing scope
                for d in getattr(child, "decorator_list", []):
                    visit_expr(d, scope, f)
                for d in child.args.defaults + [x for x in child.args.kw_defaults if x is not None]:
                    visit_expr(d, scope, f)
                visit(child, first, f)
                continue
            if scope is None and isinstance(child, ast.stmt):
                visit(child, -child.lineno, f)
                continue
            if isinstance(child, ast.Name) and child.id in defined:
                refs[child.id].add((f, scope))
            elif isinstance(child, ast.Attribute) and child.attr in defined:
                refs[child.attr].add((f, scope))
            elif isinstance(child, ast.alias):
                name = child.name.split(".")[-1]
                if name in defined:
                    refs[name].add((f, scope))
            visit(child, scope, f)

    def visit_expr(e, scope, f):
        for n in ast.walk(e):
            if isinstance(n, ast.Name) and n.id in defined:
                refs[n.id].add((f, scope if scope is not None else -e.lineno))

    for f, tree in trees.items():
        visit(tree, None, f)
    return {k: sorted([list(x) for x in v]) for k, v in sorted(refs.items())}


def main() -> None:
    tests = json.loads(Path(sys.argv[1]).read_text())["tests"]
    probe_dir = Path(sys.argv[2])
    mro = json.loads(Path(sys.argv[3]).read_text())
    out_path = Path(sys.argv[4])
    src_root = Path(sys.argv[5]) if len(sys.argv) > 5 else None
    run_s = {}
    if len(sys.argv) > 6:
        # median measured duration per test across labeled runs (in-process pool)
        import statistics
        doc = json.loads(Path(sys.argv[6]).read_text())
        if "run_s" in doc:  # dev/time_tests.py output
            run_s = {int(k): v for k, v in doc["run_s"].items()}
        else:
            per: dict[int, list[float]] = defaultdict(list)
            for info in doc["commits"].values():
                for k, v in (info.get("durations") or {}).items():
                    per[int(k)].append(v)
            run_s = {n: round(statistics.median(v), 3) for n, v in per.items()}

    lines: dict[str, dict[int, int]] = defaultdict(lambda: defaultdict(int))
    calls: dict[str, dict[int, int]] = defaultdict(lambda: defaultdict(int))
    opens: dict[str, int] = defaultdict(int)
    imports: dict[str, int] = defaultdict(int)
    listdirs: dict[str, int] = defaultdict(int)
    classes: dict[str, int] = defaultdict(int)
    file_tests: dict[str, int] = defaultdict(int)
    collect_groups: dict[int, tuple[int, dict]] = {}  # hash -> (mask, collect_lines)
    missing, failed_pristine = [], []

    for t in tests:
        n = t["number"]
        bit = 1 << n
        file_tests[t["file"]] |= bit
        path = probe_dir / f"{n}.json"
        if not path.exists():
            missing.append(n)
            continue
        d = json.loads(path.read_text())
        if not d.get("ran") or d.get("failed"):
            failed_pristine.append(n)
        for f, ls in d["lines"].items():
            m = lines[f]
            for ln in ls:
                m[ln] |= bit
        key = hash(json.dumps(d["collect_lines"], sort_keys=True))
        if key in collect_groups:
            mask, cl = collect_groups[key]
            collect_groups[key] = (mask | bit, cl)
        else:
            collect_groups[key] = (bit, d["collect_lines"])
        for phase in ("collect", "test"):
            for f, first, _qual in d["calls"][phase]:
                calls[f][first] |= bit
            for f in d["opens"][phase]:
                opens[f] |= bit
            for f in d["import_opens"][phase]:
                imports[f] |= bit
            for f in d["listdirs"][phase]:
                listdirs[f] |= bit
            for c in d["classes"][phase]:
                classes[c] |= bit

    for mask, cl in collect_groups.values():
        for f, ls in cl.items():
            m = lines[f]
            for ln in ls:
                m[ln] |= mask

    sets: list[str] = []
    index: dict[int, int] = {}

    def idx(mask: int) -> int:
        i = index.get(mask)
        if i is None:
            i = index[mask] = len(sets)
            sets.append(format(mask, "x"))
        return i

    out = {
        "n": len(tests),
        "lines": {f: {str(ln): idx(m) for ln, m in sorted(d.items())} for f, d in sorted(lines.items())},
        "calls": {f: {str(ln): idx(m) for ln, m in sorted(d.items())} for f, d in sorted(calls.items())},
        "opens": {f: idx(m) for f, m in sorted(opens.items())},
        "imports": {f: idx(m) for f, m in sorted(imports.items())},
        "listdirs": {f: idx(m) for f, m in sorted(listdirs.items())},
        "classes": {c: idx(m) for c, m in sorted(classes.items())},
        "file_tests": {f: idx(m) for f, m in sorted(file_tests.items())},
        "mro": mro,
        "refs": build_refs(src_root) if src_root else {},
        "run_s": run_s,
        "missing": missing,
        "failed_pristine": failed_pristine,
        "sets": sets,
    }
    raw = json.dumps(out, separators=(",", ":")).encode()
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_bytes(gzip.compress(raw, 9))
    print(f"tests={len(tests)} missing={len(missing)} failed_pristine={failed_pristine} "
          f"sets={len(sets)} raw={len(raw) / 1e6:.1f}MB gz={out_path.stat().st_size / 1e6:.1f}MB")


if __name__ == "__main__":
    main()
