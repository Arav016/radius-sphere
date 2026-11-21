"""Validation commits for the comparison-equivalence rule (selector/equiv.py).

  python dev/gen_valcorpus.py <map.json.gz> <sqlglot_git_checkout> <out_dir> [n_proven] [n_rejected]

Mutates single-line, single-operator comparisons in sqlglot (relational
operator swaps, == / != / in / not in / is swaps, and integer constant
+-1 tweaks), asks the rule whether each is provably a no-op, and writes the
proven ones reached by the most tests (plus some rejected but executed ones as a
control) as patches. Ground truth then comes from label.py: every proven
commit must break nothing.
"""

from __future__ import annotations

import ast
import os
import json
import random
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from selector import analyze, equiv  # noqa: E402
from selector.maps import Maps  # noqa: E402

OP_TEXT = {ast.Lt: "<", ast.LtE: "<=", ast.Gt: ">", ast.GtE: ">=", ast.Eq: "==", ast.NotEq: "!=",
           ast.In: "in", ast.NotIn: "not in", ast.Is: "is", ast.IsNot: "is not"}
SWAPS = {ast.Lt: [ast.LtE, ast.Gt], ast.LtE: [ast.Lt, ast.GtE], ast.Gt: [ast.GtE, ast.Lt],
         ast.GtE: [ast.Gt, ast.LtE], ast.Eq: [ast.NotEq, ast.Is], ast.NotEq: [ast.Eq, ast.IsNot],
         ast.Is: [ast.Eq], ast.IsNot: [ast.NotEq], ast.In: [ast.NotIn], ast.NotIn: [ast.In]}


def git(repo: Path, *args: str) -> str:
    return subprocess.run(["git", *args], cwd=repo, capture_output=True, text=True, check=True).stdout


def candidates(text: str):
    """(line_index, new_line, kind) for single-line single-op comparisons."""
    lines = text.split("\n")
    tree = ast.parse(text)
    for node in ast.walk(tree):
        if not isinstance(node, ast.Compare) or len(node.ops) != 1:
            continue
        left, right = node.left, node.comparators[0]
        if node.lineno != node.end_lineno or left.end_lineno != node.lineno or right.lineno != node.lineno:
            continue
        li = node.lineno - 1
        line = lines[li]
        gap = line[left.end_col_offset:right.col_offset]
        op = type(node.ops[0])
        if gap.strip() != OP_TEXT[op]:
            continue
        for new_op in SWAPS.get(op, []):
            new_gap = gap.replace(OP_TEXT[op], OP_TEXT[new_op], 1)
            yield li, line[:left.end_col_offset] + new_gap + line[right.col_offset:], f"op {OP_TEXT[op]}->{OP_TEXT[new_op]}"
        for side in (left, right):
            if isinstance(side, ast.Constant) and type(side.value) is int:
                seg = line[side.col_offset:side.end_col_offset]
                if seg != str(side.value):
                    continue
                for d in (1, -1):
                    v = side.value + d
                    if v < 0:
                        continue
                    yield li, line[:side.col_offset] + str(v) + line[side.end_col_offset:], f"const {side.value}->{v}"


def main() -> None:
    map_path, repo, out = Path(sys.argv[1]), Path(sys.argv[2]), Path(sys.argv[3])
    n_proven = int(sys.argv[4]) if len(sys.argv) > 4 else 18
    n_rejected = int(sys.argv[5]) if len(sys.argv) > 5 else 4
    maps = Maps(map_path)
    rng = random.Random(7)
    proven, rejected = [], []
    files = [f for f in git(repo, "ls-files").split("\n") if f.startswith("sqlglot/") and f.endswith(".py")]
    for f in files:
        text = (repo / f).read_text(encoding="utf-8")
        try:
            cands = list(candidates(text))
        except SyntaxError:
            continue
        lines = text.split("\n")
        old_tree = ast.parse(text)
        for li, new_line, kind in cands:
            new_lines = list(lines)
            new_lines[li] = new_line
            new_text = "\n".join(new_lines)
            try:
                changes = analyze.compare_changes(old_tree, ast.parse(new_text))
            except SyntaxError:
                continue
            if not changes:
                continue
            reach = bin(maps.lines(f, [li + 1])).count("1")
            if reach == 0:
                continue
            ok = equiv.proven(f, changes, maps.types, maps.values)
            (proven if ok else rejected).append((reach, f, li, lines[li], new_line, kind))
    print(f"{len(proven)} proven, {len(rejected)} rejected (executed sites)")
    def category(kind: str) -> str:
        if kind.startswith("const"):
            return "const"
        a, b = kind[3:].split("->")
        if a in ("<", "<=", ">", ">=") or b in ("<", "<=", ">", ">="):
            return "rel"
        if "in" in (a, b) or "not in" in (a, b):
            return "in"
        return "is/=="
    only = os.environ.get("VAL_ONLY")
    if only:
        proven = [p for p in proven if category(p[5]) == only]
        rejected = [p for p in rejected if category(p[5]) == only]
    chosen, per_file = [], {}
    by_cat: dict[str, list] = {}
    for p in proven:
        by_cat.setdefault(category(p[5]), []).append(p)
    for cat, items in sorted(by_cat.items()):
        print(cat, len(items))
    quota = max(1, n_proven // max(1, len(by_cat)))
    for cat, items in sorted(by_cat.items()):
        items.sort(key=lambda x: -x[0])
        pool = items[: quota * 2] + rng.sample(items, min(len(items), quota * 4))
        got = 0
        for p in pool:
            if got >= quota:
                break
            if per_file.get(p[1], 0) >= 2 or p in chosen:
                continue
            per_file[p[1]] = per_file.get(p[1], 0) + 1
            chosen.append(p)
            got += 1
    controls = rng.sample(rejected, min(n_rejected, len(rejected)))
    out.mkdir(parents=True, exist_ok=True)
    meta = {}
    for i, (reach, f, li, old_line, new_line, kind) in enumerate(chosen + controls):
        cid = f"v{i:03d}"
        text = (repo / f).read_text(encoding="utf-8")
        lines = text.split("\n")
        lines[li] = new_line
        (repo / f).write_text("\n".join(lines), encoding="utf-8", newline="\n")
        diff = git(repo, "diff", "--no-color")
        git(repo, "checkout", "-q", "--", f)
        (out / f"{cid}.patch").write_text(diff, newline="\n")
        meta[cid] = [i < len(chosen), reach, f, li + 1, kind, old_line.strip(), new_line.strip()]
        print(cid, meta[cid])
    (out.parent / f"{out.name}_meta.json").write_text(json.dumps(meta, indent=1))


if __name__ == "__main__":
    main()
