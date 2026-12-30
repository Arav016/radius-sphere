"""Generate random single-line mutants on lines a given test executes (host side).

  python dev/proxy_mutants.py <map.json.gz> <sqlglot checkout> <out.json> <test number>:<count> ... [--seed=N]

Operators mirror the hidden commits: comparison flips, is/==, and/or,
True/False, integer constants +-1, arithmetic flips, `not` removal.
Output: [{"id", "target", "path", "line", "content"}], content = whole mutated file.
"""

from __future__ import annotations

import ast
import json
import random
import re
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from selector.maps import Maps  # noqa: E402

OPS = [
    (r" == ", " != "), (r" != ", " == "), (r" < ", " <= "), (r" <= ", " < "),
    (r" > ", " >= "), (r" >= ", " > "), (r" is not ", " is "), (r" is ", " is not "),
    (r" and ", " or "), (r" or ", " and "), (r"\bTrue\b", "False"), (r"\bFalse\b", "True"),
    (r" \+ ", " - "), (r" - ", " + "), (r"\bnot ", ""), (r" in ", " not in "),
]


def mutate(line: str, rng: random.Random) -> str | None:
    code = line.split("#", 1)[0]
    cands = []
    for pat, rep in OPS:
        for m in re.finditer(pat, code):
            cands.append((m.start(), m.end(), rep))
    for m in re.finditer(r"(?<![\w.])(\d+)(?![\w.])", code):
        v = int(m.group(1))
        cands.append((m.start(), m.end(), str(v + rng.choice((-1, 1)) if v > 0 else 1)))
    if not cands:
        return None
    s, e, rep = rng.choice(cands)
    return line[:s] + rep + line[e:]


_FUNC: dict[str, set[int]] = {}


def func_lines(repo: Path, path: str) -> set[int]:
    """Lines inside function bodies (changes there are what the heavy-test
    decision is about; import-time lines break every test)."""
    if path not in _FUNC:
        tree = ast.parse((repo / path).read_text())
        out = set()
        for node in ast.walk(tree):
            if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
                out.update(range(node.body[0].lineno, node.end_lineno + 1))
        _FUNC[path] = out
    return _FUNC[path]


def main() -> None:
    args = [a for a in sys.argv[1:] if not a.startswith("--")]
    seed = int(next((a.split("=")[1] for a in sys.argv if a.startswith("--seed=")), "1"))
    rng = random.Random(seed)
    maps = Maps(Path(args[0]))
    repo = Path(args[1])
    out = []
    for spec in args[3:]:
        num, count = (int(x) for x in spec.split(":"))
        bit = 1 << num
        covered = []
        for path, table in maps._lines.items():
            if not path.startswith("sqlglot/"):
                continue
            for ln, i in table.items():
                if maps._mask(i) & bit:
                    covered.append((path, int(ln)))
        covered = [pl for pl in covered if pl[1] in func_lines(repo, pl[0])]
        rng.shuffle(covered)
        made = 0
        for path, ln in covered:
            if made >= count:
                break
            text = (repo / path).read_text()
            lines = text.split("\n")
            if ln - 1 >= len(lines):
                continue
            new = mutate(lines[ln - 1], rng)
            if new is None or new == lines[ln - 1]:
                continue
            lines[ln - 1] = new
            content = "\n".join(lines)
            try:
                ast.parse(content)
            except SyntaxError:
                continue
            out.append({"id": f"m{num}_{made:03d}", "target": num, "path": path, "line": ln,
                        "content": content})
            made += 1
        print(f"test {num}: {len(covered)} covered lines, {made} mutants", file=sys.stderr)
    Path(args[2]).write_text(json.dumps(out))


if __name__ == "__main__":
    main()
