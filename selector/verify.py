"""Run candidate tests against a patched copy of sqlglot and report failures.

The patched tree is a symlink farm in /tmp: only directories on the path to a
changed file are real; everything else (including the pristine __pycache__
with precompiled bytecode) links back to the read-only checkout. Building one
costs milliseconds and a few KB of /tmp.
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

PLUGIN_DIR = Path(__file__).resolve().parent / "plugin"


def build_tree(pristine: Path, files: dict[str, bytes | None], where: Path) -> Path:
    farm = Path(tempfile.mkdtemp(prefix="farm-", dir=where))
    # Directories that must be real: every ancestor of a changed path.
    real_dirs = {""}
    for path in files:
        parts = path.split("/")[:-1]
        for i in range(1, len(parts) + 1):
            real_dirs.add("/".join(parts[:i]))
    changed = set(files)

    def fill(rel: str) -> None:
        src_dir = pristine / rel if rel else pristine
        dst_dir = farm / rel if rel else farm
        dst_dir.mkdir(parents=True, exist_ok=True)
        names = set(os.listdir(src_dir)) if src_dir.is_dir() else set()
        # Files that the patch adds directly in this directory.
        for path in changed:
            head, _, name = path.rpartition("/")
            if head == rel:
                names.add(name)
        for name in sorted(names):
            child = f"{rel}/{name}" if rel else name
            if child in changed:
                content = files[child]
                if content is not None:
                    (dst_dir / name).write_bytes(content)
                continue
            if child in real_dirs:
                fill(child)
                continue
            os.symlink(src_dir / name, dst_dir / name)

    fill("")
    return farm


def run_tests(
    farm: Path,
    test_ids: list[str],
    test_files: list[str],
    per_test_timeout: float,
    wall_timeout: float,
) -> tuple[set[str], set[str], set[str]] | None:
    """Returns (failed ids, seen ids, collect-error node ids), or None when the
    run could not finish (timeout, crash): the caller must then assume every
    candidate fails."""
    select = farm / ".br_select"
    out = farm / ".br_out.json"
    select.write_text("\n".join(test_ids))
    env = {
        "PATH": os.environ.get("PATH", "/usr/local/bin:/usr/bin:/bin"),
        "HOME": os.environ.get("HOME", "/tmp"),
        "PYTHONPATH": f"{farm}{os.pathsep}{PLUGIN_DIR}",
        "PYTHONDONTWRITEBYTECODE": "1",
        "SKIP_INTEGRATION": "0",
        "BR_SELECT": str(select),
        "BR_OUT": str(out),
        "OMP_NUM_THREADS": "1",
        "OPENBLAS_NUM_THREADS": "1",
        "MKL_NUM_THREADS": "1",
        "TMPDIR": str(farm.parent),
    }
    cmd = [
        sys.executable, "-m", "pytest", "-q", "-p", "no:cacheprovider", "-p", "br_verify",
        "-p", "no:xdist", "-o", "addopts=", "--timeout", str(int(per_test_timeout)),
        "--rootdir", str(farm), *test_files,
    ]
    try:
        proc = subprocess.run(
            cmd, cwd=farm, env=env, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
            timeout=wall_timeout,
        )
    except subprocess.TimeoutExpired:
        return None
    if not out.exists():
        return None
    data = json.loads(out.read_text())
    _ = proc.returncode
    return set(data["failed"]), set(data["seen"]), set(data["collect_errors"])


def import_check(farm: Path, modules: list[str], wall_timeout: float) -> list[str]:
    """Import each module on the patched tree in a fresh interpreter; return
    the modules that fail (a timeout counts as a failure)."""
    code = "\n".join([
        "import importlib, json, sys",
        "bad = []",
        "for m in sys.argv[1:]:",
        "    try:",
        "        importlib.import_module(m)",
        "    except BaseException:",
        "        bad.append(m)",
        "sys.stderr.write('BR_IMPORT ' + json.dumps(bad) + chr(10))",
    ])
    env = {
        "PATH": os.environ.get("PATH", "/usr/local/bin:/usr/bin:/bin"),
        "HOME": os.environ.get("HOME", "/tmp"),
        "PYTHONPATH": str(farm),
        "PYTHONDONTWRITEBYTECODE": "1",
        "SKIP_INTEGRATION": "0",
    }
    try:
        proc = subprocess.run([sys.executable, "-c", code, *modules], cwd=farm, env=env,
                              stdout=subprocess.DEVNULL, stderr=subprocess.PIPE, timeout=wall_timeout)
    except subprocess.TimeoutExpired:
        return list(modules)
    for line in proc.stderr.decode("utf-8", "replace").splitlines():
        if line.startswith("BR_IMPORT "):
            return json.loads(line[len("BR_IMPORT "):])
    return list(modules)


def remove_tree(farm: Path) -> None:
    shutil.rmtree(farm, ignore_errors=True)


def failing_numbers(
    result, candidates: list[dict]
) -> set[int]:
    """Map a run result onto candidate test numbers. Anything uncertain fails."""
    if result is None:
        return {t["number"] for t in candidates}
    failed, seen, collect_errors = result
    out = set()
    for t in candidates:
        nid = t["id"]
        if nid in failed or nid not in seen:
            out.add(t["number"])
            continue
        for ce in collect_errors:
            if ce in ("", ".", "tests") or ce == t["file"] or nid.startswith(ce + "::"):
                out.add(t["number"])
                break
    return out


class Clock:
    def __init__(self, budget: float):
        self.start = time.monotonic()
        self.budget = budget

    def left(self) -> float:
        return self.budget - (time.monotonic() - self.start)


# ---------------------------------------------------------------------------
# Fork server: the selector process preloads pytest and heavy third-party
# libraries once, then forks one child per verification. sqlglot itself is
# never imported in the parent, so each child imports it from its own patched
# tree exactly like a fresh interpreter would.
# ---------------------------------------------------------------------------

import signal  # noqa: E402

_PRELOADED = False


def preload(third_party: list[str]) -> None:
    global _PRELOADED
    if str(PLUGIN_DIR) not in sys.path:
        sys.path.insert(0, str(PLUGIN_DIR))
    import pytest  # noqa: F401
    import _pytest.unittest  # noqa: F401
    import br_verify  # noqa: F401  (installs the in-process pool and the DuckDB cap)
    for name in third_party:
        try:
            __import__(name)
        except Exception:  # noqa: BLE001
            pass
    if "duckdb" in sys.modules:
        br_verify._patch_duckdb(sys.modules["duckdb"])
    _PRELOADED = True


def _child_env(farm: Path, extra: dict) -> None:
    os.environ.update({
        "PYTHONDONTWRITEBYTECODE": "1",
        "SKIP_INTEGRATION": "0",
        "TMPDIR": str(farm.parent),
        "OMP_NUM_THREADS": "1",
        "OPENBLAS_NUM_THREADS": "1",
        "MKL_NUM_THREADS": "1",
        **extra,
    })
    tempfile.tempdir = None
    devnull = os.open(os.devnull, os.O_RDWR)
    os.dup2(devnull, 0)
    os.dup2(devnull, 1)
    os.dup2(devnull, 2)
    os.chdir(farm)
    sys.path.insert(0, str(farm))


def fork_tests(farm: Path, test_ids: list[str], test_files: list[str],
               per_test_timeout: float, subsets: dict | None = None, proxies: dict | None = None,
               exitfirst: bool = False) -> int:
    """Start a child that runs the tests; returns its pid. Results land in
    farm/.br_out.json (read them with read_result). subsets: {nodeid:
    {"method", "attr", "keep"}} runs a looped test on part of its queries."""
    select = farm / ".br_select"
    select.write_text("\n".join(test_ids))
    extra = {"BR_SELECT": str(select), "BR_OUT": str(farm / ".br_out.json")}
    if subsets:
        extra["BR_SUBSET"] = json.dumps(subsets)
    if proxies:
        extra["BR_PROXY"] = json.dumps(proxies)  # {nodeid: proxy name}
    pid = os.fork()
    if pid:
        return pid
    try:
        signal.signal(signal.SIGINT, signal.SIG_DFL)
        signal.signal(signal.SIGTERM, signal.SIG_DFL)
        _child_env(farm, extra)
        import pytest
        import br_verify

        pytest.main(
            ["-q", "-p", "no:cacheprovider", "-p", "no:xdist", "-o", "addopts=",
             *(["-x"] if exitfirst else []),
             "--timeout", str(int(per_test_timeout)), "--rootdir", str(farm), *test_files],
            plugins=[br_verify],
        )
    except BaseException:  # noqa: BLE001
        pass
    finally:
        os._exit(0)


def fork_import_check(farm: Path, modules: list[str]) -> int:
    pid = os.fork()
    if pid:
        return pid
    try:
        _child_env(farm, {})
        import importlib

        bad = []
        for m in modules:
            try:
                importlib.import_module(m)
            except BaseException:  # noqa: BLE001
                bad.append(m)
        (farm / ".br_import.json").write_text(json.dumps(bad))
    except BaseException:  # noqa: BLE001
        pass
    finally:
        os._exit(0)


def read_result(farm: Path):
    out = farm / ".br_out.json"
    if not out.exists():
        return None
    try:
        data = json.loads(out.read_text())
    except ValueError:
        return None
    return set(data["failed"]), set(data["seen"]), set(data["collect_errors"])


def read_import_result(farm: Path, modules: list[str]) -> list[str]:
    out = farm / ".br_import.json"
    if not out.exists():
        return list(modules)
    try:
        return json.loads(out.read_text())
    except ValueError:
        return list(modules)


def kill(pid: int) -> None:
    try:
        os.kill(pid, signal.SIGKILL)
    except OSError:
        pass
