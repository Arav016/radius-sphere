"""Class-level constant edits for validating selector/attrs.py.

  python dev/gen_classcorpus.py <sqlglot_git_checkout> <out_dir> <n> [seed]

Each commit tweaks one literal inside a class-body assignment in sqlglot
(int +-1, bool flip, str edit, None <-> False), in a random class.
"""
import ast, json, random, subprocess, sys
from pathlib import Path


def git(repo, *a):
    return subprocess.run(["git", *a], cwd=repo, capture_output=True, text=True, check=True).stdout


def sites(text):
    tree = ast.parse(text)
    out = []
    for cls in ast.walk(tree):
        if not isinstance(cls, ast.ClassDef):
            continue
        for st in cls.body:
            if not isinstance(st, (ast.Assign, ast.AnnAssign)) or st.value is None:
                continue
            for node in ast.walk(st.value):
                if isinstance(node, ast.Constant) and node.lineno == node.end_lineno and \
                        type(node.value) in (int, bool, str) and not isinstance(node.value, bytes):
                    out.append((cls.name, node))
    return out


def mutate(v):
    if type(v) is bool:
        return repr(not v)
    if type(v) is int:
        return repr(v + random.choice((1, -1)))
    if type(v) is str:
        return repr(v + "_X" if v else "X")
    return None


def main():
    repo, out, n = Path(sys.argv[1]), Path(sys.argv[2]), int(sys.argv[3])
    random.seed(int(sys.argv[4]) if len(sys.argv) > 4 else 3)
    files = [f for f in git(repo, "ls-files").split("\n") if f.startswith("sqlglot/") and f.endswith(".py")]
    pool = []
    for f in files:
        text = (repo / f).read_text(encoding="utf-8")
        for cname, node in sites(text):
            pool.append((f, cname, node.lineno, node.col_offset, node.end_col_offset, node.value))
    random.shuffle(pool)
    out.mkdir(parents=True, exist_ok=True)
    meta = {}
    made = 0
    for f, cname, ln, c0, c1, v in pool:
        if made >= n:
            break
        text = (repo / f).read_text(encoding="utf-8")
        lines = text.split("\n")
        line = lines[ln - 1]
        seg = line[c0:c1]
        try:
            if ast.literal_eval(seg) != v:
                continue
        except Exception:
            continue
        new = mutate(v)
        if new is None:
            continue
        lines[ln - 1] = line[:c0] + new + line[c1:]
        (repo / f).write_text("\n".join(lines), encoding="utf-8", newline="\n")
        diff = git(repo, "diff", "--no-color")
        git(repo, "checkout", "-q", "--", f)
        cid = f"k{made:03d}"
        (out / f"{cid}.patch").write_text(diff, newline="\n")
        meta[cid] = [f, cname, ln, seg, new]
        made += 1
    (out.parent / f"{out.name}_meta.json").write_text(json.dumps(meta, indent=1))
    print(made, "commits")


if __name__ == "__main__":
    main()
