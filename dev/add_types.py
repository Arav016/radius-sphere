"""Merge type_probe output into a compiled map (run in the br-dev image, so the
recorded type names can be resolved against pristine sqlglot).

  python dev/add_types.py <map.json.gz> <probe_prefix> <out.json.gz>

Flags per type, recomputed here from the live class:
  identity  __eq__ and __ne__ are object's own (== and != mean is / is not
            against anything that does not override them either)
  enum      an Enum whose __eq__ is not Python code (Enum's own, or a builtin
            mixin like str/int); members of one Enum are unique, so == is `is`
Unresolvable names get neither flag (conservative).
"""

from __future__ import annotations

import builtins
import enum
import glob
import gzip
import importlib
import json
import sys
import types
from pathlib import Path


def resolve(name: str):
    if name == "builtins.NoneType":
        return type(None)
    module, _, qual = name.rpartition(".")
    # qualified names may be nested (A.B); try the longest importable module prefix
    parts = name.split(".")
    for cut in range(len(parts) - 1, 0, -1):
        mod_name, attrs = ".".join(parts[:cut]), parts[cut:]
        try:
            obj = importlib.import_module(mod_name) if mod_name != "builtins" else builtins
        except Exception:  # noqa: BLE001
            continue
        try:
            for a in attrs:
                obj = getattr(obj, a)
        except AttributeError:
            continue
        if isinstance(obj, type):
            return obj
    return None


def flags(name: str) -> list:
    t = resolve(name)
    if t is None:
        return [name, False, False]
    identity = t.__eq__ is object.__eq__ and t.__ne__ is object.__ne__
    is_enum = isinstance(t, enum.EnumMeta) and not isinstance(t.__eq__, types.FunctionType) \
        and not isinstance(t.__ne__, types.FunctionType)
    return [name, identity, is_enum]


def main() -> None:
    map_path, prefix, out_path = Path(sys.argv[1]), sys.argv[2], Path(sys.argv[3])
    sys.path.insert(0, "/sqlglot")
    merged: dict[str, dict[str, dict[str, set]]] = {}
    failed, seen = set(), set()
    files = sorted(glob.glob(prefix + ".*.json"))
    values: dict[str, dict[str, dict]] = {}
    for f in files:
        d = json.loads(Path(f).read_text())
        for rel, sites in d.get("values", {}).items():
            for site, v in sites.items():
                cur = values.setdefault(rel, {}).setdefault(site, {"sig": set(), "vals": set()})
                for field in ("sig", "vals"):
                    if v[field] is None or cur[field] is None:
                        cur[field] = None
                    else:
                        cur[field].update(v[field])
        failed.update(d["failed"])
        seen.update(d["seen"])
        for rel, sites in d["sites"].items():
            for site, ops in sites.items():
                for k, descs in ops.items():
                    merged.setdefault(rel, {}).setdefault(site, {}).setdefault(k, set()).update(
                        x["n"] for x in descs)
    print(f"{len(files)} probe files, {len(seen)} tests seen, {len(failed)} failed: {sorted(failed)[:10]}")
    if failed:
        print("WARNING: instrumentation run had failures; profile may be incomplete")
    cache: dict[str, list] = {}
    out: dict = {}
    nsites = 0
    for rel, sites in merged.items():
        for site, ops in sites.items():
            nsites += 1
            for k, names in ops.items():
                out.setdefault(rel, {}).setdefault(site, {})[k] = [
                    cache.setdefault(n, flags(n)) for n in sorted(names)]
    data = json.loads(gzip.decompress(map_path.read_bytes()))
    data["types"] = out
    VAL_CAP = 48
    for rel, sites in values.items():
        for site, v in sites.items():
            if v["sig"] is None:
                v["vals"] = None
            if v["vals"] is not None and len(v["vals"]) > VAL_CAP:
                v["vals"] = None
            for field in ("sig", "vals"):
                if v[field] is not None:
                    v[field] = sorted(v[field])
    data["values"] = values
    print(f"value sites: {sum(len(x) for x in values.values())}, "
          f"opaque: {sum(v['sig'] is None for x in values.values() for v in x.values())}")
    data["types_meta"] = {"failed": sorted(failed), "seen": len(seen)}
    out_path.write_bytes(gzip.compress(json.dumps(data, separators=(",", ":")).encode(), 9))
    print(f"{nsites} sites, {len(cache)} types; wrote {out_path} ({out_path.stat().st_size / 1e6:.2f} MB)")
    for n, fl in sorted(cache.items())[:0]:
        print(fl)


if __name__ == "__main__":
    main()
