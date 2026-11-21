"""Probe every test in tests.json in its own fresh process (runs inside br-dev).

  python /devtools/build_map.py <tests.json> <out_dir> [--jobs N]

Writes <out_dir>/<number>.json per test (see probe_plugin.py). Resumable: tests
whose output exists are skipped. Light tests run N at a time; tests with a
recorded time >= HEAVY run two at a time, and the very largest runs alone.
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

HEAVY = 1.0
ROOT = "/sqlglot"


def probe(test: dict, out_dir: Path) -> tuple[int, float, bool]:
    out = out_dir / f"{test['number']}.json"
    if out.exists():
        return test["number"], 0.0, True
    tmp = out_dir / f".{test['number']}.json.part"
    env = dict(os.environ)
    env.update(
        PROBE_OUT=str(tmp),
        SQLGLOT_ROOT=ROOT,
        PYTHONPATH=f"{ROOT}:/devtools",
        BR_PLUGIN_DIR="/selector_plugin",
        SKIP_INTEGRATION="0",
    )
    start = time.time()
    subprocess.run(
        [sys.executable, "-m", "pytest", "-q", "-p", "probe_plugin", "-p", "no:cacheprovider",
         "--timeout", "1200", test["id"]],
        cwd=ROOT, env=env, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
    )
    ok = tmp.exists()
    if ok:
        tmp.rename(out)
    return test["number"], time.time() - start, ok


def main() -> None:
    tests = json.loads(Path(sys.argv[1]).read_text())["tests"]
    out_dir = Path(sys.argv[2])
    out_dir.mkdir(parents=True, exist_ok=True)
    jobs = int(sys.argv[sys.argv.index("--jobs") + 1]) if "--jobs" in sys.argv else 5

    light = [t for t in tests if t["seconds"] < HEAVY]
    heavy = sorted((t for t in tests if t["seconds"] >= HEAVY), key=lambda t: -t["seconds"])
    done = 0
    failed = []
    start = time.time()

    def report(result):
        nonlocal done
        number, seconds, ok = result
        done += 1
        if not ok:
            failed.append(number)
        if done % 50 == 0 or not ok:
            print(f"{done}/{len(tests)} elapsed={time.time() - start:.0f}s "
                  f"last={number} ok={ok}", flush=True)

    for batch, width in ((light, jobs), (heavy[1:], 2), (heavy[:1], 1)):
        with ThreadPoolExecutor(width) as pool:
            for result in pool.map(lambda t: probe(t, out_dir), batch):
                report(result)
    print(f"done {done} tests in {time.time() - start:.0f}s; no output for {failed}", flush=True)


if __name__ == "__main__":
    main()
