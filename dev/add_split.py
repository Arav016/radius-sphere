"""Add per-query maps for the looped giant tests to a compiled map.

  python dev/add_split.py <map.json.gz> <split_probe.json> <tests.json> <out.json.gz> [setup_run_s] [q_scale]

setup_run_s: measured CPU of the setup at scoring time (no recording);
defaults to the probe's own figure.
"""

from __future__ import annotations

import gzip
import json
import sys
from pathlib import Path


def main() -> None:
    map_path, probe_path, tests_path, out_path = map(Path, sys.argv[1:5])
    setup_run_s = float(sys.argv[5]) if len(sys.argv) > 5 else None
    q_scale = float(sys.argv[6]) if len(sys.argv) > 6 else 1.0  # probe CPU -> unrecorded CPU
    data = json.loads(gzip.decompress(map_path.read_bytes()))
    probe = json.loads(probe_path.read_text())
    number = {t["id"]: t["number"] for t in json.loads(tests_path.read_text())["tests"]}
    split = {}
    for nodeid, info in probe["tests"].items():
        rows = info["queries"]
        bad = [i for i, r in enumerate(rows) if not r.get("ok")]
        if bad:
            print(f"{nodeid}: queries {bad} did not pass pristine; not splitting")
            continue
        sets: list[str] = []
        index: dict[int, int] = {}

        def idx(mask: int) -> int:
            if mask not in index:
                index[mask] = len(sets)
                sets.append(format(mask, "x"))
            return index[mask]

        lines: dict[str, dict[int, int]] = {}
        calls: dict[str, dict[int, int]] = {}
        for q, r in enumerate(rows):
            for f, lns in r["lines"].items():
                t = lines.setdefault(f, {})
                for ln in lns:
                    t[ln] = t.get(ln, 0) | (1 << q)
            for f, first in r["calls"]:
                t = calls.setdefault(f, {})
                t[first] = t.get(first, 0) | (1 << q)
        setup_calls: dict[str, list[int]] = {}
        for f, first in probe["setup"]["calls"]:
            setup_calls.setdefault(f, []).append(first)
        split[str(number[nodeid])] = {
            "nodeid": nodeid,
            "method": nodeid.rsplit("::", 1)[1],
            "attr": info["attr"],
            "n": len(rows),
            "setup_cpu": setup_run_s if setup_run_s is not None else probe["setup"]["cpu"],
            "q_cpu": [round(r["cpu"] * q_scale, 3) for r in rows],
            "setup_lines": probe["setup"]["lines"],
            "setup_calls": setup_calls,
            "lines": {f: {str(k): idx(v) for k, v in t.items()} for f, t in lines.items()},
            "calls": {f: {str(k): idx(v) for k, v in t.items()} for f, t in calls.items()},
            "sets": sets,
        }
        print(f"{nodeid}: {len(rows)} queries, {len(sets)} distinct query sets, "
              f"query cpu {sum(r['cpu'] for r in rows):.1f}s")
    data["split"] = split
    out_path.write_bytes(gzip.compress(json.dumps(data, separators=(",", ":")).encode(), 9))
    print(f"wrote {out_path} ({out_path.stat().st_size / 1e6:.2f} MB)")


if __name__ == "__main__":
    main()
