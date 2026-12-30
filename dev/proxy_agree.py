"""Does a heavy test's proxy agree with the full test? Runs inside br-dev.

  python /devtools/proxy_agree.py <mutants.json> <tests.json> <proxies.json> <out.jsonl> [workers]

proxies.json: {test number: {"proxy": name} | {"subset": {"method", "attr", "keep"}}}
For every mutant, runs the full target test and its proxy on the patched tree
(selector symlink farm, selector verify plugin) and appends
{"id", "target", "full_fail", "proxy_fail", "full_s", "proxy_s"} to out.jsonl.
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
import time
from multiprocessing import Pool
from pathlib import Path

sys.path.insert(0, "/sel")
from selector import verify  # noqa: E402

PRISTINE = Path("/sqlglot")


def run(farm: Path, nodeid: str, extra: dict, timeout: int) -> tuple[bool, float]:
    tag = str(time.monotonic_ns())
    sel, out = farm / f".sel{tag}", farm / f".out{tag}.json"
    sel.write_text(nodeid)
    env = dict(os.environ, PYTHONPATH=f"{farm}:/selector_plugin", BR_SELECT=str(sel), BR_OUT=str(out),
               SKIP_INTEGRATION="0", PYTHONDONTWRITEBYTECODE="1", **extra)
    t0 = time.monotonic()
    try:
        subprocess.run([sys.executable, "-m", "pytest", "-q", "-p", "no:cacheprovider", "-p", "br_verify",
                        "-p", "no:xdist", "-o", "addopts=", "--timeout", str(timeout), "--rootdir", str(farm),
                        nodeid.split("::")[0]], cwd=farm, env=env, stdout=subprocess.DEVNULL,
                       stderr=subprocess.DEVNULL, timeout=timeout + 60)
    except subprocess.TimeoutExpired:
        return True, time.monotonic() - t0
    dt = time.monotonic() - t0
    if not out.exists():
        return True, dt
    data = json.loads(out.read_text())
    return (nodeid in data["failed"] or nodeid not in data["seen"]), dt


def job(args):
    m, nodeid, proxy = args
    farm = verify.build_tree(PRISTINE, {m["path"]: m["content"].encode()}, Path("/tmp"))
    try:
        if "proxy" in proxy:
            extra = {"BR_PROXY": json.dumps({nodeid: proxy["proxy"]})}
        else:
            extra = {"BR_SUBSET": json.dumps({nodeid: proxy["subset"]})}
        pf, ps = run(farm, nodeid, extra, 120)
        ff, fs = run(farm, nodeid, {}, int(os.environ.get("FULL_TIMEOUT", "600")))
    finally:
        verify.remove_tree(farm)
    return {"id": m["id"], "target": m["target"], "path": m["path"], "line": m["line"],
            "full_fail": ff, "proxy_fail": pf, "full_s": round(fs, 1), "proxy_s": round(ps, 1)}


def main() -> None:
    mutants = json.loads(Path(sys.argv[1]).read_text())
    tests = {t["number"]: t for t in json.loads(Path(sys.argv[2]).read_text())["tests"]}
    proxies = {int(k): v for k, v in json.loads(Path(sys.argv[3]).read_text()).items()}
    out = Path(sys.argv[4])
    workers = int(sys.argv[5]) if len(sys.argv) > 5 else 4
    done = set()
    if out.exists():
        done = {json.loads(line)["id"] for line in out.read_text().splitlines() if line.strip()}
    work = [(m, tests[m["target"]]["id"], proxies[m["target"]]) for m in mutants
            if m["id"] not in done and m["target"] in proxies]
    with Pool(workers) as pool, out.open("a") as fh:
        for r in pool.imap_unordered(job, work):
            fh.write(json.dumps(r) + "\n")
            fh.flush()
            print(f"{r['id']}: full={'F' if r['full_fail'] else 'p'} proxy={'F' if r['proxy_fail'] else 'p'} "
                  f"({r['full_s']}s / {r['proxy_s']}s)", flush=True)


if __name__ == "__main__":
    main()
