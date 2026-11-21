"""Record the MRO of every class defined in sqlglot (runs inside br-dev).

  python /devtools/class_tree.py /out/class_tree.json
Output: {"module:qualname": ["module:qualname", ...MRO within sqlglot...]}
"""
import importlib
import json
import pkgutil
import sys

import sqlglot

for info in pkgutil.walk_packages(sqlglot.__path__, prefix="sqlglot."):
    if info.name == "sqlglot.__main__":
        continue
    try:
        importlib.import_module(info.name)
    except Exception as error:  # noqa: BLE001
        print("skip", info.name, error, file=sys.stderr)

tree = {}
for name, module in list(sys.modules.items()):
    if module is None or not (name == "sqlglot" or name.startswith("sqlglot.")):
        continue
    stack = list(vars(module).values())
    while stack:
        cls = stack.pop()
        if not isinstance(cls, type) or cls.__module__ != name:
            continue
        key = f"{cls.__module__}:{cls.__qualname__}"
        if key in tree:
            continue
        tree[key] = [f"{b.__module__}:{b.__qualname__}" for b in cls.__mro__
                     if b.__module__.startswith("sqlglot")]
        stack.extend(v for v in vars(cls).values() if isinstance(v, type))
json.dump(tree, open(sys.argv[1], "w"))
print(len(tree), "classes")
