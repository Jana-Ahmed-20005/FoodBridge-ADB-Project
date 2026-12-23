"""Nested-loop join and hash join for FoodBridge tables (M3 - P2)."""
from collections import defaultdict

JOIN_TYPES = ("inner", "left", "right", "full")


def _as_tuple(cols):
    return (cols,) if isinstance(cols, str) else tuple(cols)


def _join_key(row, cols):
    vals = tuple(row.get(c) for c in cols)
    # In SQL, NULL never matches NULL
    return None if any(v is None for v in vals) else vals


def _load_rows(source):
    items = source.scan() if hasattr(source, "scan") else source
    rows = []
    for item in items:
        if isinstance(item, tuple) and len(item) == 2 and isinstance(item[1], dict):
            rows.append(item[1])
        elif isinstance(item, dict):
            rows.append(item)
        else:
            raise TypeError(f"Expected dict or (RID, dict), got {type(item).__name__}")
    return rows


def _all_cols(rows, required):
    cols = []
    for r in rows:
        for k in r:
            if k not in cols:
                cols.append(k)
    for c in required:
        if c not in cols:
            cols.append(c)
    return cols


def _combine(left_row, right_row, left_cols, right_cols, left_prefix=None, right_prefix=None):
    out = {}
    for c in left_cols:
        name = f"{left_prefix}{c}" if left_prefix else c
        out[name] = None if left_row is None else left_row.get(c)

    for c in right_cols:
        if right_prefix:
            name = f"{right_prefix}{c}"
        elif c in out:
            name = f"right_{c}"
        else:
            name = c
        out[name] = None if right_row is None else right_row.get(c)
    return out


def _check_args(left_on, right_on, join_type):
    jt = join_type.lower()
    if jt not in JOIN_TYPES:
        raise ValueError(f"Unsupported join_type: {join_type!r}")
    l_on = _as_tuple(left_on)
    r_on = _as_tuple(left_on if right_on is None else right_on)
    if not l_on or len(l_on) != len(r_on):
        raise ValueError("left_on and right_on must be non-empty and have the same length")
    return jt, l_on, r_on


def nested_loop_join(
    left, right, left_on, right_on=None, *,
    join_type="inner", left_prefix=None, right_prefix=None,
):
    jt, l_on, r_on = _check_args(left_on, right_on, join_type)
    left_rows = _load_rows(left)
    right_rows = _load_rows(right)
    l_cols = _all_cols(left_rows, l_on)
    r_cols = _all_cols(right_rows, r_on)

    right_matched = [False] * len(right_rows)
    out = []

    for l_row in left_rows:
        l_key = _join_key(l_row, l_on)
        found = False
        if l_key is not None:
            for j, r_row in enumerate(right_rows):
                if l_key == _join_key(r_row, r_on):
                    out.append(_combine(l_row, r_row, l_cols, r_cols, left_prefix, right_prefix))
                    found = True
                    right_matched[j] = True
        if not found and jt in ("left", "full"):
            out.append(_combine(l_row, None, l_cols, r_cols, left_prefix, right_prefix))

    if jt in ("right", "full"):
        for j, r_row in enumerate(right_rows):
            if not right_matched[j]:
                out.append(_combine(None, r_row, l_cols, r_cols, left_prefix, right_prefix))

    return out


def hash_join(
    left, right, left_on, right_on=None, *,
    join_type="inner", left_prefix=None, right_prefix=None,
):
    jt, l_on, r_on = _check_args(left_on, right_on, join_type)
    left_rows = _load_rows(left)
    right_rows = _load_rows(right)
    l_cols = _all_cols(left_rows, l_on)
    r_cols = _all_cols(right_rows, r_on)

    # Build hash table on the left side
    table = defaultdict(list)
    for i, l_row in enumerate(left_rows):
        key = _join_key(l_row, l_on)
        if key is not None:
            table[key].append(i)

    left_matched = [False] * len(left_rows)
    out = []

    # Probe with the right side
    for r_row in right_rows:
        key = _join_key(r_row, r_on)
        if key is not None and key in table:
            for i in table[key]:
                left_matched[i] = True
                out.append(_combine(left_rows[i], r_row, l_cols, r_cols, left_prefix, right_prefix))
        elif jt in ("right", "full"):
            out.append(_combine(None, r_row, l_cols, r_cols, left_prefix, right_prefix))

    if jt in ("left", "full"):
        for i, l_row in enumerate(left_rows):
            if not left_matched[i]:
                out.append(_combine(l_row, None, l_cols, r_cols, left_prefix, right_prefix))

    return out


def join_tables(
    left_table, right_table, left_on, right_on=None, *,
    algorithm="hash", join_type="inner", left_prefix=None, right_prefix=None,
):
    algo = algorithm.lower()
    if algo == "hash":
        return hash_join(
            left_table, right_table, left_on, right_on,
            join_type=join_type, left_prefix=left_prefix, right_prefix=right_prefix,
        )
    if algo in ("nested_loop", "nlj"):
        return nested_loop_join(
            left_table, right_table, left_on, right_on,
            join_type=join_type, left_prefix=left_prefix, right_prefix=right_prefix,
        )
    raise ValueError(f"Unsupported join algorithm: {algorithm!r}")
