"""Measure per-test CPU cost the way the selector verifies (runs in the submission image).
  python /dev/time_tests.py /data/tests.json /out/run_s.json"""
import json, os, resource, subprocess, sys, time
tests = json.load(open(sys.argv[1]))["tests"]
skip = {"tests/test_parser.py::TestParser::test_max_nodes", "tests/test_executor.py::TestExecutor::test_execute_tpcds"}
sel = [t["id"] for t in tests if t["id"] not in skip]
open("/tmp/sel.txt", "w").write("\n".join(sel))
env = {**os.environ, "PYTHONPATH": "/opt/sqlglot:/app/selector/plugin", "BR_SELECT": "/tmp/sel.txt",
       "BR_OUT": "/tmp/out.json", "SKIP_INTEGRATION": "0", "PYTHONDONTWRITEBYTECODE": "1"}
t0 = time.time()
subprocess.run([sys.executable, "-m", "pytest", "-q", "-p", "no:cacheprovider", "-p", "br_verify", "-p", "no:xdist",
                "--timeout", "300", "tests"], cwd="/opt/sqlglot", env=env, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
r = resource.getrusage(resource.RUSAGE_CHILDREN)
d = json.load(open("/tmp/out.json"))
by_id = {t["id"]: t["number"] for t in tests}
run_s = {by_id[k]: round(v, 3) for k, v in d["durations"].items() if k in by_id}
for k in skip:
    run_s[by_id[k]] = 1000.0
json.dump({"run_s": run_s, "failed": d["failed"], "wall": time.time() - t0, "cpu": r.ru_utime + r.ru_stime}, open(sys.argv[2], "w"))
print("tests", len(run_s), "failed", d["failed"], "wall", round(time.time() - t0, 1), "cpu", round(r.ru_utime + r.ru_stime, 1))
