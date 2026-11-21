"""Windows-friendly `make sample`: build the image, run it under the scorer's
limits on a commits directory, and score the output.

  python dev/run_sample.py [--data blast-radius-sample/sample] [--answers <answers.json>] [--no-build]
"""
import argparse, subprocess, sys, time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
ap = argparse.ArgumentParser()
ap.add_argument("--data", default=str(ROOT / "blast-radius-sample" / "sample"))
ap.add_argument("--answers", default=None)
ap.add_argument("--image", default="blast-radius-entry")
ap.add_argument("--no-build", action="store_true")
ap.add_argument("--out", default=str(ROOT / "output.jsonl"))
a = ap.parse_args()
data = Path(a.data).resolve()
answers = Path(a.answers).resolve() if a.answers else data / "answers.json"
if not a.no_build:
    subprocess.run(["docker", "build", "--platform", "linux/amd64", "-t", a.image, str(ROOT)], check=True)
flags = ["--rm", "--platform", "linux/amd64", "--network", "none", "--cpus", "2",
         "--memory", "4096m", "--memory-swap", "4096m", "--pids-limit", "256", "--read-only",
         "--tmpfs", "/tmp:rw,size=64m,mode=1777", "--cap-drop", "ALL",
         "--security-opt", "no-new-privileges", "--user", "65534:65534", "--env", "HOME=/tmp",
         "-v", f"{data / 'commits'}:/data/commits:ro", "-v", f"{data / 'tests.json'}:/data/tests.json:ro"]
t0 = time.time()
with open(a.out, "wb") as out:
    r = subprocess.run(["docker", "run", *flags, a.image], stdout=out)
print(f"container exit={r.returncode} wall={time.time() - t0:.1f}s", file=sys.stderr)
subprocess.run([sys.executable, str(ROOT / "blast-radius-sample" / "score.py"), str(data), str(answers), a.out])
