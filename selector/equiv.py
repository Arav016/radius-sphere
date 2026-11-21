"""Prove that changed comparisons cannot change any test (weak mutation).

The map holds, for every comparison in sqlglot, what was observed over one
whole run of the test suite on the pinned commit:

  types   {path: {"line:col": {operand index: [[type, identity_eq, enum], ...]}}}
  values  {path: {"line:col": {"sig": [...] | None, "vals": [...] | None}}}
          single-operator comparisons only. "sig" is the set of outcome
          signatures: for each pair of plain builtin values actually compared,
          the result of every comparison operator on that pair (T/F, x for an
          exception), in _SIG_ORDER. "vals" is the set of distinct value pairs
          (None once there were too many). Either is None as soon as one
          operand was not a plain builtin value.

If a patch changes only comparisons, and at every changed comparison every
pair observed anywhere in the suite gives the same result under the old and
the new comparison, then each test runs exactly as on the pinned commit: up to
the first point where the two runs could differ they are identical, so that
point sees an observed pair, where the results agree. Comparisons never
evaluated in the suite trivially qualify (no test reaches them).
"""

from __future__ import annotations

import ast
import json
import math

_SIG_ORDER = {ast.Lt: 0, ast.LtE: 1, ast.Eq: 2, ast.NotEq: 3, ast.Gt: 4, ast.GtE: 5,
              ast.In: 6, ast.NotIn: 7, ast.Is: 8, ast.IsNot: 9}
_NONE = "builtins.NoneType"


def identity_agrees(left, right) -> bool:
    """is vs == agree for every observed pair of operand types: one side is
    always None and the other compares by identity, or both sides are always
    members of one Enum whose == is identity."""
    only_none = lambda side: all(t[0] == _NONE for t in side)  # noqa: E731
    identity_or_none = lambda side: all(t[0] == _NONE or t[1] for t in side)  # noqa: E731
    if only_none(right) and identity_or_none(left):
        return True
    if only_none(left) and identity_or_none(right):
        return True
    names = {t[0] for t in left} | {t[0] for t in right}
    return len(names) == 1 and all(t[2] for t in left + right)


_SWAPS = {frozenset({ast.Is, ast.Eq}), frozenset({ast.IsNot, ast.NotEq})}


def _decode(c):
    tag = c[0]
    if tag == "N":
        return None
    if tag == "b":
        return bool(c[1])
    if tag == "i":
        return int(c[1])
    if tag == "f":
        return float.fromhex(c[1])
    if tag == "s":
        return c[1]
    if tag == "y":
        return bytes.fromhex(c[1])
    items = [_decode(e) for e in c[1]]
    if tag == "t":
        return tuple(items)
    if tag == "S":
        return frozenset(items)
    if tag == "set":
        return set(items)
    raise ValueError(tag)


def _same_value(a, b) -> bool:
    """Equal and of identical type, recursively (1 vs 1.0 vs True differ)."""
    if type(a) is not type(b):
        return False
    if isinstance(a, float):
        return a == b or (math.isnan(a) and math.isnan(b))
    if isinstance(a, tuple):
        return len(a) == len(b) and all(_same_value(x, y) for x, y in zip(a, b))
    if isinstance(a, (set, frozenset)):
        return a == b and sorted(map(repr, a)) == sorted(map(repr, b))
    return a == b


_PLAIN = (type(None), bool, int, float, str, bytes)


def _plain(x, depth=0) -> bool:
    if type(x) in _PLAIN:
        return True
    if type(x) in (tuple, frozenset, set) and depth < 3 and len(x) <= 64:
        return all(_plain(e, depth + 1) for e in x)
    return False


def _apply(op, a, b):
    if op is ast.Lt:
        return a < b
    if op is ast.LtE:
        return a <= b
    if op is ast.Eq:
        return a == b
    if op is ast.NotEq:
        return a != b
    if op is ast.Gt:
        return a > b
    if op is ast.GtE:
        return a >= b
    if op is ast.In:
        return a in b
    if op is ast.NotIn:
        return a not in b
    if op in (ast.Is, ast.IsNot):
        # identity of decoded values is only meaningful for singletons
        if not any(v is None or type(v) is bool for v in (a, b)):
            raise ValueError("identity of non-singletons")
        return (a is b) if op is ast.Is else (a is not b)
    raise ValueError(op)


def _bad_identity_literal(node: ast.Compare) -> bool:
    """`x is 1`-style comparisons: identity against a non-singleton literal
    depends on interning and compiles with a SyntaxWarning; never prove."""
    if not any(isinstance(op, (ast.Is, ast.IsNot)) for op in node.ops):
        return False
    for operand in (node.left, *node.comparators):
        if isinstance(operand, ast.Constant) and not any(operand.value is c for c in (None, True, False, Ellipsis)):
            return True
        if isinstance(operand, (ast.Tuple, ast.Set, ast.List, ast.Dict, ast.JoinedStr, ast.UnaryOp)):
            return True
    return False


def _literal(node):
    try:
        return True, ast.literal_eval(node)
    except (ValueError, TypeError, SyntaxError, MemoryError, RecursionError):
        return False, None


def _cmp_proven(old: ast.Compare, new: ast.Compare, types_site, value_site) -> bool:
    if _bad_identity_literal(new):
        return False
    old_op, new_op = type(old.ops[0]), type(new.ops[0])
    old_ops = [old.left, old.comparators[0]]
    new_ops = [new.left, new.comparators[0]]
    literal_changed: dict[int, tuple] = {}
    for k in (0, 1):
        if ast.dump(old_ops[k]) != ast.dump(new_ops[k]):
            ok_o, vo = _literal(old_ops[k])
            ok_n, vn = _literal(new_ops[k])
            if not (ok_o and ok_n and _plain(vo) and _plain(vn)):
                return False
            literal_changed[k] = (vo, vn)

    if types_site is None and value_site is None:
        return True  # never evaluated anywhere in the suite

    # pure is <-> == swap on non-plain operands: the type rule
    if not literal_changed and frozenset({old_op, new_op}) in _SWAPS and types_site is not None:
        left, right = types_site.get("0"), types_site.get("1")
        if left is not None and right is not None and identity_agrees(left, right):
            return True

    if value_site is None:
        return False
    if not literal_changed:
        sigs = value_site.get("sig")
        if sigs is None:
            return False
        i, j = _SIG_ORDER.get(old_op), _SIG_ORDER.get(new_op)
        if i is None or j is None:
            return False
        for s in sigs:
            if s[i] not in "TF" or s[i] != s[j]:
                return False
        return True

    vals = value_site.get("vals")
    if vals is None:
        return False
    for raw in vals:
        try:
            pair = [_decode(c) for c in json.loads(raw)]
        except (ValueError, TypeError, IndexError):
            return False
        new_pair = list(pair)
        for k, (vo, vn) in literal_changed.items():
            if not _same_value(pair[k], vo):
                return False  # the profile disagrees with the source; trust neither
            new_pair[k] = vn
        try:
            r_old = _apply(old_op, *pair)
            r_new = _apply(new_op, *new_pair)
        except Exception:  # noqa: BLE001 - anything unusual: not proven
            return False
        if type(r_old) is not bool or r_old is not r_new:
            return False
    return True


def proven(path: str, changes: list[tuple], types: dict | None, values: dict | None) -> bool:
    """Every changed comparison in `changes` (analyze.compare_changes) agrees
    on everything the suite fed it."""
    if not changes or types is None or values is None:
        return False
    t_file = types.get(path, {})
    v_file = values.get(path, {})
    for ch in changes:
        if ch[0] == "op":
            _, line, col, i, old_op, new_op = ch
            if frozenset({old_op, new_op}) not in _SWAPS:
                return False
            site = t_file.get(f"{line}:{col}")
            if site is None:
                continue
            left, right = site.get(str(i)), site.get(str(i + 1))
            if left is None or right is None or not identity_agrees(left, right):
                return False
        else:
            _, line, col, old, new = ch
            key = f"{line}:{col}"
            if not _cmp_proven(old, new, t_file.get(key), v_file.get(key)):
                return False
    return True
