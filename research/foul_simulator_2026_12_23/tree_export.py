"""Compact, exact export of LightGBM boosters for the browser and the standard-library-plus-numpy Python engine.

A *head* is one or more boosters whose raw scores (log-odds) are averaged. Split thresholds are stored once per
feature as float64 text; each split keeps a one-byte index into that table. Leaf values are float32, so a probability
differs from LightGBM's by less than 1e-6. Row counts are kept for path-dependent TreeSHAP.
"""

from __future__ import annotations

import base64

import numpy as np

FORMAT = "foul-forecast-trees-v1"
DEFAULT_LEFT, MISSING_NAN = 1, 2


def _walk(node, splits, leaves, counts):
    """Depth-first node list: children are split indices, or ~leaf index."""
    if "split_index" not in node:
        leaves.append(node["leaf_value"])
        counts.append(node.get("leaf_count", 0))
        return ~(len(leaves) - 1)
    if node["decision_type"] != "<=" or node["missing_type"] not in ("None", "NaN"):
        raise ValueError(f"unsupported split {node['decision_type']}/{node['missing_type']}")
    index = len(splits)
    splits.append(None)
    left = _walk(node["left_child"], splits, leaves, counts)
    right = _walk(node["right_child"], splits, leaves, counts)
    flags = (DEFAULT_LEFT if node["default_left"] else 0) | (MISSING_NAN if node["missing_type"] == "NaN" else 0)
    splits[index] = (node["split_feature"], node["threshold"], left, right, flags)
    return index


def _pack(values, dtype) -> str:
    return base64.b64encode(np.asarray(values, dtype=dtype).tobytes()).decode()


def export_head(boosters, names) -> dict:
    """One head from boosters that share the feature order ``names``."""
    sizes, splits, leaves, counts, init = [], [], [], [], 0.0
    for booster in boosters:
        dump = booster.dump_model()
        if dump["feature_names"] != list(names) or dump["num_class"] != 1:
            raise ValueError("booster features differ from the declared design")
        for tree in dump["tree_info"]:
            s, v, c = [], [], []
            root = _walk(tree["tree_structure"], s, v, c)
            if root < 0:  # a stump without a split is a constant
                init += v[0]
                continue
            sizes.append(len(s))
            splits.extend(s)
            leaves.extend(v)
            counts.extend(c)
    thresholds = [sorted({s[1] for s in splits if s[0] == j}) for j in range(len(names))]
    if max(map(len, thresholds)) > 256 or max(sizes) > 127 or len(names) > 256:
        raise ValueError("model does not fit the compact format")
    where = [{t: i for i, t in enumerate(table)} for table in thresholds]
    return {
        "format": FORMAT, "features": list(names), "boosters": len(boosters), "init": init, "thresholds": thresholds,
        "tree_splits": _pack(sizes, "u1"), "feature": _pack([s[0] for s in splits], "u1"),
        "bin": _pack([where[s[0]][s[1]] for s in splits], "u1"), "left": _pack([s[2] for s in splits], "i1"),
        "right": _pack([s[3] for s in splits], "i1"), "flags": _pack([s[4] for s in splits], "u1"),
        "leaf": _pack(leaves, "<f4"), "count": _pack(counts, "<u4"),
    }
