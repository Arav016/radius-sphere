"""Generate synthetic commits against the pinned sqlglot checkout (dev only).

  python dev/gen_corpus.py <sqlglot_checkout> <out_commits_dir> --n 200 --seed 1

Each commit is a real `git diff` of one or more random edits. Kinds cover what
the samples show (operator/constant flips, comment insertions, fixture
corruption, multi-file) and what they do not (class-level constants, deleted /
duplicated statements, new methods, default arguments, docstrings, syntax
errors, infinite loops, test-file edits, helpers, new / deleted files, docs,
config). The corpus is labeled by running the full suite; it is never shipped.
"""

from __future__ import annotations

import argparse
import ast
import io
import json
import random
import string
import subprocess
import tokenize
from pathlib import Path

OP_SWAPS = {
    "==": ["!="], "!=": ["=="], "<": ["<=", ">"], "<=": ["<", ">="], ">": [">=", "<"],
    ">=": [">", "<="], "+": ["-"], "-": ["+"], "*": ["+"], "//": ["/"], "%": ["//"],
}
NAME_SWAPS = {
    "and": ["or"], "or": ["and"], "True": ["False"], "False": ["True"], "is": ["=="],
    "None": ["0", "False"], "in": ["not in"], "not": [""], "break": ["continue"],
    "continue": ["break"], "any": ["all"], "all": ["any"], "min": ["max"], "max": ["min"],
}
COMMENTS = ["# Kept for backwards compatibility", "# Cheap check first", "# TODO: revisit",
            "# Mirrors the behavior of the reference implementation", "# noqa: E501",
            "# Intentionally not cached", "# Keep in sync with the generator", "# type: ignore"]


def git(repo: Path, *args: str) -> str:
    return subprocess.run(["git", *args], cwd=repo, capture_output=True, text=True, check=True).stdout


class Gen:
    def __init__(self, repo: Path, rng: random.Random):
        self.repo = repo
        self.rng = rng
        files = git(repo, "ls-files").split("\n")
        self.src = [f for f in files if f.startswith("sqlglot/") and f.endswith(".py")]
        self.tests_py = [f for f in files if f.startswith("tests/") and f.endswith(".py")
                         and "/fixtures/" not in f]
        self.fixtures = [f for f in files if f.startswith("tests/fixtures/") and f.endswith(".sql")]
        self.docs = [f for f in files if f.endswith(".md")]
        # Bias toward files that matter: weight by size.
        self.src_w = [max(1, (repo / f).stat().st_size) ** 0.5 for f in self.src]

    def pick_src(self) -> str:
        return self.rng.choices(self.src, self.src_w)[0]

    def read(self, f: str) -> str:
        return (self.repo / f).read_text(encoding="utf-8")

    def write(self, f: str, text: str) -> None:
        (self.repo / f).write_text(text, encoding="utf-8", newline="\n")

    # --- edit kinds; each returns a description or None if not applicable ---------
    def token_flip(self, f: str, scope: str = "function") -> str | None:
        text = self.read(f)
        try:
            tree = ast.parse(text)
        except SyntaxError:
            return None
        func_lines, class_lines = set(), set()
        for node in ast.walk(tree):
            if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
                func_lines.update(range(node.body[0].lineno, node.end_lineno + 1))
        for node in ast.walk(tree):
            if isinstance(node, ast.ClassDef):
                for s in node.body:
                    if not isinstance(s, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
                        class_lines.update(range(s.lineno, s.end_lineno + 1))
        wanted = func_lines if scope == "function" else (class_lines - func_lines)
        toks = []
        for tok in tokenize.generate_tokens(io.StringIO(text).readline):
            if tok.start[0] not in wanted:
                continue
            if tok.type == tokenize.OP and tok.string in OP_SWAPS:
                toks.append(tok)
            elif tok.type == tokenize.NAME and tok.string in NAME_SWAPS:
                toks.append(tok)
            elif tok.type == tokenize.NUMBER and tok.string.isdigit():
                toks.append(tok)
        self.rng.shuffle(toks)
        lines = text.split("\n")
        for tok in toks[:20]:
            (row, col), (_, ecol) = tok.start, tok.end
            if tok.type == tokenize.NUMBER:
                v = int(tok.string)
                rep = str(v + self.rng.choice([-1, 1]) if v else 1)
            else:
                rep = self.rng.choice(OP_SWAPS.get(tok.string) or NAME_SWAPS[tok.string])
            line = lines[row - 1]
            new_line = line[:col] + rep + line[ecol:]
            if tok.string == "not" and rep == "":
                new_line = line[:col] + line[ecol:].lstrip()
            cand = lines[:row - 1] + [new_line] + lines[row:]
            new_text = "\n".join(cand)
            try:
                if ast.dump(ast.parse(new_text)) == ast.dump(tree):
                    continue
            except SyntaxError:
                continue
            self.write(f, new_text)
            return f"{scope} token {tok.string!r}->{rep!r} {f}:{row}"
        return None

    def comment(self, f: str) -> str | None:
        lines = self.read(f).split("\n")
        for _ in range(30):
            i = self.rng.randrange(1, len(lines))
            ref = lines[i] if lines[i].strip() else lines[i - 1]
            indent = ref[: len(ref) - len(ref.lstrip())]
            cand = lines[:i] + [indent + self.rng.choice(COMMENTS)] + lines[i:]
            text = "\n".join(cand)
            try:
                ast.parse(text)
            except SyntaxError:
                continue
            self.write(f, text)
            return f"comment {f}:{i + 1}"
        return None

    def stmt_edit(self, f: str, how: str) -> str | None:
        text = self.read(f)
        try:
            tree = ast.parse(text)
        except SyntaxError:
            return None
        stmts = []
        for node in ast.walk(tree):
            if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
                for s in node.body:
                    if s.lineno == s.end_lineno and not isinstance(s, (ast.Return,)) or how != "delete":
                        stmts.append((node, s))
        if not stmts:
            return None
        self.rng.shuffle(stmts)
        lines = text.split("\n")
        for fn, s in stmts[:15]:
            a, b = s.lineno - 1, s.end_lineno
            block = lines[a:b]
            indent = block[0][: len(block[0]) - len(block[0].lstrip())]
            if how == "delete":
                if len(fn.body) == 1:
                    cand = lines[:a] + [indent + "pass"] + lines[b:]
                else:
                    cand = lines[:a] + lines[b:]
            elif how == "duplicate":
                cand = lines[:b] + block + lines[b:]
            elif how == "return_none":
                cand = lines[:a] + [indent + "return None"] + lines[a:]
            elif how == "loop":
                cand = lines[:a] + [indent + "while True:", indent + "    pass"] + lines[a:]
            elif how == "raise":
                cand = lines[:a] + [indent + "raise ValueError('boom')"] + lines[a:]
            else:
                return None
            new_text = "\n".join(cand)
            try:
                if ast.dump(ast.parse(new_text)) == ast.dump(tree):
                    continue
            except SyntaxError:
                continue
            self.write(f, new_text)
            return f"stmt {how} {f}:{s.lineno}"
        return None

    def default_arg(self, f: str) -> str | None:
        text = self.read(f)
        tree = ast.parse(text)
        cands = []
        for node in ast.walk(tree):
            if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
                for d in node.args.defaults + [d for d in node.args.kw_defaults if d is not None]:
                    if isinstance(d, ast.Constant) and isinstance(d.value, (bool, int)) and d.lineno == d.end_lineno:
                        cands.append(d)
        if not cands:
            return None
        d = self.rng.choice(cands)
        lines = text.split("\n")
        line = lines[d.lineno - 1]
        v = d.value
        rep = str(not v) if isinstance(v, bool) else str(v + 1)
        lines[d.lineno - 1] = line[:d.col_offset] + rep + line[d.end_col_offset:]
        self.write(f, "\n".join(lines))
        return f"default {v!r}->{rep} {f}:{d.lineno}"

    def docstring(self, f: str) -> str | None:
        text = self.read(f)
        tree = ast.parse(text)
        cands = [n for n in ast.walk(tree) if isinstance(n, (ast.FunctionDef, ast.ClassDef))
                 and ast.get_docstring(n) and isinstance(n.body[0], ast.Expr)]
        if not cands:
            return None
        n = self.rng.choice(cands)
        lines = text.split("\n")
        i = n.body[0].lineno - 1
        lines[i] = lines[i].replace('"""', '"""Note: ', 1) if '"""' in lines[i] else lines[i]
        self.write(f, "\n".join(lines))
        return f"docstring {f}:{i + 1}"

    def new_method(self, f: str) -> str | None:
        text = self.read(f)
        tree = ast.parse(text)
        classes = [n for n in tree.body if isinstance(n, ast.ClassDef)]
        if not classes:
            return None
        c = self.rng.choice(classes)
        name = self.rng.choice(["column_sql", "table_sql", "_parse_table", "_parse_primary", "anonymous_sql",
                                "cast_sql", "_parse_column", "select_sql", "literal_sql", "__repr__"])
        lines = text.split("\n")
        indent = " " * (c.col_offset + 4)
        body = [f"{indent}def {name}(self, *args, **kwargs):", f"{indent}    return super().{name}(*args, **kwargs)"
                if self.rng.random() < 0.5 else f"{indent}    return None"]
        lines = lines[:c.end_lineno] + [""] + body + lines[c.end_lineno:]
        self.write(f, "\n".join(lines))
        return f"new method {name} in {c.name} {f}"

    def syntax_error(self, f: str) -> str | None:
        lines = self.read(f).split("\n")
        i = self.rng.randrange(len(lines))
        lines[i] = lines[i] + " )"
        self.write(f, "\n".join(lines))
        return f"syntax error {f}:{i + 1}"

    def fixture(self, f: str, comment: bool = False) -> str | None:
        lines = self.read(f).split("\n")
        idx = [i for i, l in enumerate(lines) if l.strip() and not l.startswith(("#", "--"))]
        if not idx:
            return None
        i = self.rng.choice(idx)
        if comment:
            text = self.rng.choice(["-- note", "# note: x", "-- TODO"])
            lines = lines[:i] + [text] + lines[i:]
            self.write(f, "\n".join(lines))
            return f"fixture comment {f}:{i + 1}"
        words = lines[i].split(" ")
        j = self.rng.randrange(len(words))
        junk = self.rng.choice(["1", "x", "42", "(", "AND", "xa", ","])
        if self.rng.random() < 0.5:
            words.insert(j, junk)
        else:
            w = words[j]
            if len(w) > 1:
                k = self.rng.randrange(len(w))
                words[j] = w[:k] + w[k + 1:]
            else:
                words.insert(j, junk)
        lines[i] = " ".join(words)
        self.write(f, "\n".join(lines))
        return f"fixture {f}:{i + 1}"

    def test_edit(self) -> str | None:
        f = self.rng.choice(self.tests_py)
        return self.token_flip(f) or self.comment(f)

    def new_file(self) -> str | None:
        d = self.rng.choice(["sqlglot/dialects", "sqlglot/optimizer", "sqlglot/typing", "tests/fixtures/optimizer",
                             "tests", "sqlglot"])
        name = "".join(self.rng.choices(string.ascii_lowercase, k=6))
        path = f"{d}/{name}.{'sql' if 'fixtures' in d else 'py'}"
        content = "SELECT 1;\nSELECT 1;\n" if path.endswith(".sql") else "X = 1\n"
        (self.repo / path).write_text(content, newline="\n")
        git(self.repo, "add", "-N", path)
        return f"new file {path}"

    def delete_file(self) -> str | None:
        f = self.rng.choice(self.src + self.fixtures)
        (self.repo / f).unlink()
        return f"delete {f}"

    def doc_edit(self) -> str | None:
        f = self.rng.choice(self.docs or ["README.md"])
        p = self.repo / f
        p.write_text(p.read_text(encoding="utf-8") + "\nMore notes.\n", encoding="utf-8", newline="\n")
        return f"doc {f}"

    def one(self) -> str | None:
        r = self.rng.random()
        kinds = [
            (0.30, lambda: self.token_flip(self.pick_src())),
            (0.08, lambda: self.token_flip(self.pick_src(), scope="class")),
            (0.10, lambda: self.comment(self.pick_src())),
            (0.14, lambda: self.fixture(self.rng.choice(self.fixtures))),
            (0.02, lambda: self.fixture(self.rng.choice(self.fixtures), comment=True)),
            (0.05, lambda: self.stmt_edit(self.pick_src(), "delete")),
            (0.03, lambda: self.stmt_edit(self.pick_src(), "duplicate")),
            (0.03, lambda: self.stmt_edit(self.pick_src(), "return_none")),
            (0.01, lambda: self.stmt_edit(self.pick_src(), "loop")),
            (0.02, lambda: self.stmt_edit(self.pick_src(), "raise")),
            (0.03, lambda: self.default_arg(self.pick_src())),
            (0.02, lambda: self.docstring(self.pick_src())),
            (0.03, lambda: self.new_method(self.pick_src())),
            (0.02, lambda: self.syntax_error(self.pick_src())),
            (0.05, lambda: self.test_edit()),
            (0.02, lambda: self.new_file()),
            (0.01, lambda: self.delete_file()),
            (0.04, lambda: self.doc_edit()),
        ]
        acc = 0.0
        for w, fn in kinds:
            acc += w
            if r <= acc:
                return fn()
        return kinds[0][1]()


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("repo", type=Path)
    ap.add_argument("out", type=Path)
    ap.add_argument("--n", type=int, default=200)
    ap.add_argument("--seed", type=int, default=1)
    ap.add_argument("--prefix", default="s")
    a = ap.parse_args()
    rng = random.Random(a.seed)
    a.out.mkdir(parents=True, exist_ok=True)
    gen = Gen(a.repo, rng)
    meta = {}
    made = 0
    while made < a.n:
        git(a.repo, "reset", "-q")
        git(a.repo, "checkout", "-q", "--", ".")
        git(a.repo, "clean", "-qfd")
        edits = 1 if rng.random() < 0.8 else rng.randint(2, 3)
        descs = []
        for _ in range(edits):
            try:
                d = gen.one()
            except Exception as error:  # noqa: BLE001
                d = None
            if d:
                descs.append(d)
        diff = git(a.repo, "diff", "--no-color")
        if not descs or not diff.strip():
            continue
        cid = f"{a.prefix}{made:03d}"
        (a.out / f"{cid}.patch").write_text(diff, newline="\n")
        meta[cid] = descs
        made += 1
    git(a.repo, "reset", "-q")
    git(a.repo, "checkout", "-q", "--", ".")
    git(a.repo, "clean", "-qfd")
    (a.out.parent / f"{a.out.name}_meta.json").write_text(json.dumps(meta, indent=1))
    print(f"wrote {made} commits")


if __name__ == "__main__":
    main()
