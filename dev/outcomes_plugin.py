"""pytest plugin: record which tests fail, using the track's definition of failure.

A test fails when pytest reports a failure, an error or a timeout for it (any
phase, any subtest), or when its file cannot be imported (collection error).
Writes {"failed": [nodeid...], "collect_errors": [path...], "passed": [...]}
to the file named by $OUTCOMES_PATH at session end.
"""

import json
import os

_failed: set[str] = set()
_seen: set[str] = set()
_collect_errors: set[str] = set()
_durations: dict[str, float] = {}


def pytest_collection_modifyitems(session, config, items):
    """Drop tests whose node id is EXACTLY listed in $EXACT_DESELECT (pytest's own
    --deselect matches by prefix, so deselecting test_scope would drop test_scope_warning)."""
    path = os.environ.get("EXACT_DESELECT")
    if not path:
        return
    drop = set(open(path).read().split("\n")) - {""}
    kept = [item for item in items if item.nodeid not in drop]
    removed = [item for item in items if item.nodeid in drop]
    if removed:
        config.hook.pytest_deselected(items=removed)
        items[:] = kept


def pytest_runtest_logreport(report):
    _seen.add(report.nodeid)
    if report.when in ("setup", "call", "teardown"):
        _durations[report.nodeid] = _durations.get(report.nodeid, 0.0) + report.duration
    if report.failed:
        _failed.add(report.nodeid)


def pytest_collectreport(report):
    if report.failed:
        _collect_errors.add(report.nodeid)


def pytest_sessionfinish(session, exitstatus):
    # Under xdist only the controller writes.
    if hasattr(session.config, "workerinput"):
        return
    path = os.environ.get("OUTCOMES_PATH")
    if not path:
        return
    with open(path, "w") as handle:
        json.dump(
            {
                "failed": sorted(_failed),
                "collect_errors": sorted(_collect_errors),
                "seen": sorted(_seen),
                "durations": _durations,
            },
            handle,
        )
