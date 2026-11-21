"""Per-query probe for the giant looped tests (TPC-DS / TPC-H execution).

test_execute_tpcds runs ~100 independent queries and fails if any one does.
This records, for each query on its own, the source lines and functions it
reaches, starting from a fresh fork taken right after setUpClass (so lazily
initialised code is attributed to every query that needs it). Code reached by
import and setUpClass is recorded separately as "setup": a change there
affects every query.

Each child runs the real test method with the instance's query list cut down
to one query, so the path (pool, pickling, parse, execute, compare) is the
test's own.

Usage (br-dev image, cwd=/sqlglot):
  PYTHONPATH=/sqlglot:/selector_plugin python /devtools/probe_split.py /out/split_probe.json
"""

from __future__ import annotations

import json
import os
import resource
import sys

ROOT = "/sqlglot/"
SPLIT = [
    ("tests/test_executor.py::TestExecutor::test_execute_tpcds", "test_execute_tpcds", "tpcds_sqls"),
    ("tests/test_executor.py::TestExecutor::test_execute_tpch", "test_execute_tpch", "tpch_sqls"),
]
TOOL = 4
mon = sys.monitoring


def cpu() -> float:
    a = resource.getrusage(resource.RUSAGE_SELF)
    b = resource.getrusage(resource.RUSAGE_CHILDREN)
    return a.ru_utime + a.ru_stime + b.ru_utime + b.ru_stime


class Recorder:
    def __init__(self) -> None:
        self.lines: dict[str, set[int]] = {}
        self.calls: set[tuple[str, int]] = set()

    def start(self) -> None:
        lines, calls = self.lines, self.calls

        def on_line(code, line):
            f = code.co_filename
            if f.startswith(ROOT):
                lines.setdefault(f[len(ROOT):], set()).add(line)
            return mon.DISABLE

        def on_start(code, offset):
            f = code.co_filename
            if f.startswith(ROOT):
                calls.add((f[len(ROOT):], code.co_firstlineno))
            return mon.DISABLE

        mon.use_tool_id(TOOL, "br-split")
        mon.register_callback(TOOL, mon.events.LINE, on_line)
        mon.register_callback(TOOL, mon.events.PY_START, on_start)
        mon.set_events(TOOL, mon.events.LINE | mon.events.PY_START)
        mon.restart_events()

    def stop(self) -> None:
        mon.set_events(TOOL, 0)
        mon.register_callback(TOOL, mon.events.LINE, None)
        mon.register_callback(TOOL, mon.events.PY_START, None)
        mon.free_tool_id(TOOL)

    def dump(self) -> dict:
        return {"lines": {f: sorted(v) for f, v in self.lines.items()},
                "calls": sorted([f, n] for f, n in self.calls)}


def main() -> None:
    out_path = sys.argv[1]
    os.chdir(ROOT)
    os.environ["SKIP_INTEGRATION"] = "0"
    import inprocess_pool
    inprocess_pool.install()
    import br_verify  # noqa: F401  (DuckDB capped to one thread, like at scoring time)

    setup = Recorder()
    c0 = cpu()
    setup.start()
    import tests.test_executor as te
    te.TestExecutor.setUpClass()
    setup.stop()
    result = {"setup": {**setup.dump(), "cpu": round(cpu() - c0, 3)}, "tests": {}}
    print(f"setup cpu {result['setup']['cpu']}s", flush=True)

    for nodeid, method, attr in SPLIT:
        queries = getattr(te.TestExecutor, attr)
        rows = []
        for i in range(len(queries)):
            r, w = os.pipe()
            pid = os.fork()
            if pid == 0:
                os.close(r)
                payload = {"ok": False}
                try:
                    rec = Recorder()
                    t0 = cpu()
                    rec.start()
                    inst = te.TestExecutor(method)
                    setattr(inst, attr, [queries[i]])
                    try:
                        getattr(inst, method)()
                        payload["ok"] = True
                    except BaseException as error:  # noqa: BLE001
                        payload["error"] = repr(error)[:300]
                    rec.stop()
                    payload.update(rec.dump())
                    payload["cpu"] = round(cpu() - t0, 3)
                finally:
                    with os.fdopen(w, "w") as handle:
                        json.dump(payload, handle)
                    os._exit(0)
            os.close(w)
            with os.fdopen(r) as handle:
                data = handle.read()
            os.waitpid(pid, 0)
            row = json.loads(data) if data else {"ok": False, "error": "no output"}
            rows.append(row)
            print(f"{method} q{i}: ok={row.get('ok')} cpu={row.get('cpu')} "
                  f"lines={sum(len(v) for v in row.get('lines', {}).values())} {row.get('error', '')}",
                  flush=True)
        result["tests"][nodeid] = {"attr": attr, "queries": rows}
    with open(out_path, "w") as handle:
        json.dump(result, handle)


if __name__ == "__main__":
    main()
