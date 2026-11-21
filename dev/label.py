"""Ground-truth labeler. Runs inside the br-dev image.

For each patch: copy pristine sqlglot, `git apply` the patch, run the FULL test
suite (split into parallel groups so heavy tests do not starve each other), and
record which tests.json numbers fail under the track's definition.

Usage (in container):
  python /devtools/label.py <commits_dir> <tests.json> <out.json> [commit ids...]

Output: {"commits": {id: {"failing": [...], "apply_ok": bool, "unseen": [...],
                          "collect_errors": [...], "seconds": wall}}}
Re-running with the same out.json skips commits already labeled.
"""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
import tempfile
import time
from pathlib import Path

PRISTINE = Path("/sqlglot")
HEAVY_SECONDS = 1.0  # tests at least this slow (reference timing) run outside the light pool
LIGHT_WORKERS = int(os.environ.get("LIGHT_WORKERS", "3"))
TIMEOUT = os.environ.get("LABEL_TIMEOUT", "300")


def run_group(work: Path, out: Path, args: list[str], deselect: Path | None = None) -> subprocess.Popen:
    env = dict(os.environ)
    if deselect is not None:
        env["EXACT_DESELECT"] = str(deselect)
    env["PYTHONPATH"] = f"{work}:/devtools"
    env["OUTCOMES_PATH"] = str(out)
    env["SKIP_INTEGRATION"] = "0"
    cmd = [
        sys.executable, "-m", "pytest", "-p", "outcomes_plugin", "-p", "no:cacheprovider",
        "-q", "--timeout", TIMEOUT, *args,
    ]
    if os.environ.get("LABEL_INPROCESS") == "1":
        cmd[3:3] = ["-p", "inproc_plugin"]
    return subprocess.Popen(cmd, cwd=work, env=env, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)


_MAPS = None


def file_level_affected(patch: Path, tests: list[dict]) -> set[str] | None:
    """Node ids of tests that touched (imported, opened, executed or listed the
    directory of) any file the patch changes. None = cannot tell, run all.
    Coarse on purpose: this only skips tests with no contact at all."""
    global _MAPS
    only = os.environ.get("LABEL_ONLY_JSON")
    if only:
        # {commit id: [test ids]}: ground truth restricted to a superset the
        # caller vouches for (e.g. what the previous, validated rule selects)
        table = json.loads(Path(only).read_text())
        if patch.stem in table:
            return set(table[patch.stem])
    path = os.environ.get("LABEL_SKIP_MAP")
    if not path:
        return None
    sys.path.insert(0, "/sel")
    from selector.maps import Maps
    from selector import patchset
    if _MAPS is None:
        _MAPS = Maps(Path(path))
    m = _MAPS
    try:
        fps = patchset.parse(patch.read_bytes())
    except Exception:
        return None
    mask = 0
    if os.environ.get("LABEL_LINE_LEVEL") == "1":
        # Only tests that executed a changed line can be affected by an edit
        # confined to the inside of one expression (validation corpora only).
        for fp in fps:
            if not fp.path.startswith("sqlglot/") or not fp.path.endswith(".py"):
                return None
            lines = fp.changed_old_lines()
            if not lines:
                return None
            mask |= m.lines(fp.path, lines)
        return {t["id"] for t in tests if mask >> t["number"] & 1}
    for fp in fps:
        for p in fp.paths:
            name = p.rsplit("/", 1)[-1]
            if name in ("conftest.py", "pytest.ini", "tox.ini", "setup.cfg", "pyproject.toml"):
                return None
            mask |= m.importers(p) | m.openers(p)
            table = m._lines.get(p, {})
            for i in set(table.values()):
                mask |= m._mask(i)
            for i in set(m._calls.get(p, {}).values()):
                mask |= m._mask(i)
            d = p.rsplit("/", 1)[0] if "/" in p else ""
            mask |= m.listers(d)
    return {t["id"] for t in tests if mask >> t["number"] & 1}


def label_one(patch: Path, tests: list[dict]) -> dict:
    start = time.time()
    affected = file_level_affected(patch, tests)
    skipped = set()
    if affected is not None:
        skipped = {t["id"] for t in tests} - affected
        tests_run = [t for t in tests if t["id"] in affected]
    else:
        tests_run = tests
    root = Path(tempfile.mkdtemp(prefix="label-"))
    work = root / "s"
    shutil.copytree(PRISTINE, work, symlinks=True)
    applied = subprocess.run(
        ["git", "apply", "--whitespace=nowarn", str(patch)], cwd=work, capture_output=True, text=True
    )
    if applied.returncode != 0:
        shutil.rmtree(root, ignore_errors=True)
        return {"failing": None, "apply_ok": False, "apply_error": applied.stderr[-2000:]}

    all_heavy = [t["id"] for t in tests if t["seconds"] >= HEAVY_SECONDS]
    heavy = sorted((t for t in tests_run if t["seconds"] >= HEAVY_SECONDS), key=lambda t: -t["seconds"])
    biggest = [t["id"] for t in heavy[:1] if t["seconds"] >= 20]
    others = [t["id"] for t in heavy if t["id"] not in biggest]
    deselect_file = root / "deselect.txt"
    deselect_file.write_text("\n".join(all_heavy + sorted(skipped)))

    # Memory-aware schedule for a 4 GB box: light pool and the other heavy
    # tests together (in-process pools keep memory low); the biggest alone.
    outs = [root / "biggest.json", root / "light.json", root / "others.json"]
    light_args = ["tests"] + (["-n", str(LIGHT_WORKERS)] if LIGHT_WORKERS > 1 else [])
    procs = []
    if any(t["seconds"] < HEAVY_SECONDS for t in tests_run):
        procs.append(run_group(work, outs[1], light_args, deselect_file))
    if others:
        procs.append(run_group(work, outs[2], others))
    for p in procs:
        p.wait()
    if biggest:
        run_group(work, outs[0], biggest).wait()

    failed: set[str] = set()
    durations: dict[str, float] = {}
    seen: set[str] = set()
    collect_errors: set[str] = set()
    missing_reports = []
    for o in outs:
        if not o.exists():
            if (o.name == "biggest.json" and not biggest) or (o.name == "others.json" and not others) or (
                    o.name == "light.json" and not any(t["seconds"] < HEAVY_SECONDS for t in tests_run)):
                continue
            missing_reports.append(o.name)
            continue
        data = json.loads(o.read_text())
        failed.update(data["failed"])
        durations.update(data.get("durations", {}))
        seen.update(data["seen"])
        collect_errors.update(data["collect_errors"])

    failing = []
    unseen = []
    for t in tests:
        nid = t["id"]
        bad = nid in failed or any(
            ce == t["file"] or nid.startswith(ce + "::") or ce in ("", "tests", ".")
            for ce in collect_errors
        )
        if nid in skipped:
            continue
        if not bad and nid not in seen:
            unseen.append(t["number"])
            bad = True  # a test that never reported counts as failing (e.g. crashed worker)
        if bad:
            failing.append(t["number"])
    shutil.rmtree(root, ignore_errors=True)
    return {
        "failing": failing,
        "apply_ok": True,
        "unseen": unseen,
        "collect_errors": sorted(collect_errors),
        "missing_reports": missing_reports,
        "seconds": round(time.time() - start, 1),
        "skipped_file_level": len(skipped),
        "durations": {t["number"]: round(durations[t["id"]], 3) for t in tests if t["id"] in durations},
    }


def main() -> None:
    commits_dir, tests_path, out_path = Path(sys.argv[1]), Path(sys.argv[2]), Path(sys.argv[3])
    only = set(sys.argv[4:])
    tests = json.loads(tests_path.read_text())["tests"]
    result = json.loads(out_path.read_text()) if out_path.exists() else {"commits": {}}
    patches = sorted(commits_dir.glob("*.patch"))
    if only:
        patches = [p for p in patches if p.stem in only]
    for patch in patches:
        if patch.stem in result["commits"]:
            continue
        info = label_one(patch, tests)
        result["commits"][patch.stem] = info
        out_path.write_text(json.dumps(result, indent=1))
        n = None if info["failing"] is None else len(info["failing"])
        print(f"{patch.stem}: failing={n} unseen={len(info.get('unseen', []))} "
              f"t={info.get('seconds')}s", flush=True)


if __name__ == "__main__":
    main()
