"""PyTorch sequence models of the foul-predictor study (`foul-seqmodel-v1`; spec section 10F,
``foul_spec.sequence_models()``). Every constant is imported from ``foul_spec``.

Three heads, two encoders, five final networks (``NETWORKS`` = ``foul_spec.FINAL_NETWORKS``):

- ``seq_only`` (``seq_only_gru``, ``seq_only_transformer``): an event encoder over the last ``K`` play-by-play events
  strictly before the possession's start event (``foul_sequences.slice_batch``: same game only, left-padded, most
  recent event last, offense-relative), then the head.
- ``nn_features`` (``nn_features``): ``foul_features.MAIN_TREE_FEATURES`` only (standardized with training-only
  statistics, clipped to +-10, NaN -> 0 plus one missing indicator per numeric column, ``prev_end`` one-hot over
  ``foul_state.PREV_END`` plus a missing indicator) through the feature layer Linear(n, 128) - GELU - Dropout(0.1),
  then the head.
- ``nn_fused`` (``nn_fused_gru``, ``nn_fused_transformer``): the encoder summary concatenated with the same feature
  layer, then the head.

Head: Linear(width, 128) - GELU - Dropout(0.1) - Linear(128, 1) -> logit.

**Event inputs** (per event; pads are zero and masked): embeddings of the token (32; ``foul_sequences`` vocabulary,
``<PAD>`` = 0), team side, shot result and period code (4 each), and ``EVENT_NUMERIC``: clock, seconds since the
previous event, offense score margin, shot distance, court x/y scaled by the fixed constants
``foul_spec.SEQUENCE_EVENT_SCALING`` (never data statistics), the counted-foul and possession-start flags, a
real-event flag, missing indicators for margin/distance/x/y and the 13 qualifier bits. ``action_number`` is never an
input. The concatenated event vector is projected to ``hidden`` (d_model). Encoders: ``torch.nn.GRU(layers,
hidden)`` (left padding enters as zero vectors; the summary is the output at the last position, the most recent
event) or a pre-norm ``torch.nn.TransformerEncoder(layers)`` (d_model = hidden, 4 heads, feed-forward 2 x hidden,
learned positional embeddings over K + 1 positions, a learned summary token appended after the most recent event,
padded positions masked, no causal mask; the summary is the output at the summary token).

**Training** (``foul_spec.SEQUENCE_OPTIMIZER``): AdamW (learning rate 1e-3, weight decay 1e-2, betas (0.9, 0.999),
eps 1e-8), binary cross-entropy on the logit, batch 512, gradient-norm clip 1.0, no learning-rate schedule. Batch
order of epoch e (0-based): ``default_rng(stream("sequence_batches", e)).permutation`` of the training rows, the same
for every configuration. ``torch.manual_seed(SEED)`` before each network is built. Device: MPS when available, else
CPU (recorded); MPS training is not bit-reproducible, so the frozen weights are the reference and frozen networks
score on the CPU.

**Search on the tuning fold** (``search``; ``foul_spec.SEQUENCE_SEARCH``), each (head, architecture) separately:
early stopping on the main early-stopping holdout (``foul_model.holdout_mask`` over the tuning-fold training games),
log loss after every epoch, stop after 2 epochs without a strict improvement, keep the best epoch's weights. Step (a):
every configuration of the grid (K x layers x hidden = 12, declared order) on a 50% whole-game subsample of the
non-holdout tuning-fold training games (``stream("sequence_subsample")``), at most 6 epochs. Step (b): the 2 best
step-(a) configurations (tuning score, ties grid order) retrained on all non-holdout tuning-fold training games, at
most 15 epochs. Tuning score: 2023-24 log loss of the best-holdout-epoch weights. The lowest step-(b) score (ties
grid order) fixes the configuration and the epoch count e*. ``nn_features``: one configuration, step (b) only.

**Final** (``final``): each network refit on all training seasons for exactly e* epochs without early stopping;
raw probabilities (no calibration; networks are compared on raw probabilities).

**Persistence.** ``SeqModel.save`` writes ``model_state.npz`` (the state_dict as plain arrays, fixed zip timestamps,
no pickle), ``model.json`` (config, scaler statistics, vocabulary sha256, history, device, versions, constants, the
state file's sha256) and ``SHA256SUMS``; ``SeqModel.load`` verifies both hashes. ``predict_frozen(ctx)`` is the
``foul_runner`` predictor hook: it loads ``<ctx.model_dir>/seqmodel/<network>/`` for every network on the CPU,
checks the training seasons and returns ``p_<network>``.

**Inputs.** The feature directory and the sequence store must be the bound Stage 2 runs (``features_v5``,
``sequences_v3``: receipts checked against the committed alignment report). Targets are read only through
``foul_lock.load_targets``; every written log loss is preceded by ``foul_lock.summarize_guard``. ``main`` installs
``foul_guard`` first; no process pool is used.

CLI (new output directories only)::

  python -m whistle_research.foul_seqmodel tune --features F --sequences S --split dev --output O [--networks ...]
  python -m whistle_research.foul_seqmodel final --tune O [O2 ...] --features F --sequences S --output MODELS/seqmodel
"""

from __future__ import annotations

import argparse
import hashlib
import io
import json
import math
import platform
import sys
import time
import zipfile
from dataclasses import asdict, dataclass
from pathlib import Path

import numpy as np
import pandas as pd

from whistle_research import foul_features, foul_guard, foul_lock, foul_model, foul_sequences, foul_spec
from whistle_research.foul_state import PREV_END

try:  # optional analysis extra (requirements-foul.lock); the core install has no torch
    import torch
    from torch import nn
    from torch.nn import functional as F
except ImportError:  # pragma: no cover - core install only
    torch = nn = F = None

SEQMODEL_VERSION = "foul-seqmodel-v1"

# --- registry and inputs -------------------------------------------------------------------------
HEADS = tuple(foul_spec.SEQUENCE_HEADS)                 # seq_only, nn_features, nn_fused
ARCHITECTURES = tuple(foul_spec.SEQUENCE_ARCHITECTURES)  # gru, transformer
NETWORKS = tuple(foul_spec.FINAL_NETWORKS)
NETWORK_PARTS = {"seq_only_gru": ("seq_only", "gru"), "seq_only_transformer": ("seq_only", "transformer"),
                 "nn_features": ("nn_features", None), "nn_fused_gru": ("nn_fused", "gru"),
                 "nn_fused_transformer": ("nn_fused", "transformer")}
SEQUENCE_HEADS = ("seq_only", "nn_fused")
TARGETS = (foul_spec.PRIMARY_TARGET, *foul_spec.SECONDARY_TARGETS)
DEFAULT_TARGET = foul_spec.PRIMARY_TARGET
FEATURE_COLUMNS = tuple(foul_features.MAIN_TREE_FEATURES)
CATEGORY_LEVELS = {"prev_end": tuple(PREV_END)}
GAME_TYPES = tuple(foul_spec.GAME_TYPES)

# --- seeds and the declared search (foul_spec) ---------------------------------------------------
SEED = foul_spec.SEED
SMOKE_STREAM = 3          # --limit-games / --smoke development runs only (never a study result)
K_GRID = tuple(foul_spec.SEQUENCE_GRID["k"])
LAYERS_GRID = tuple(foul_spec.SEQUENCE_GRID["layers"])
HIDDEN_GRID = tuple(foul_spec.SEQUENCE_GRID["hidden"])
STEP_A_GAME_FRACTION = foul_spec.SEQUENCE_SEARCH["step_a_game_fraction"]
STEP_A_MAX_EPOCHS = foul_spec.SEQUENCE_SEARCH["step_a_max_epochs"]
STEP_B_TOP = foul_spec.SEQUENCE_SEARCH["step_b_top"]
STEP_B_MAX_EPOCHS = foul_spec.SEQUENCE_SEARCH["step_b_max_epochs"]
FEATURES_ONLY_MAX_EPOCHS = foul_spec.SEQUENCE_SEARCH["features_only_max_epochs"]
PATIENCE = foul_spec.SEQUENCE_SEARCH["patience"]

# --- optimisation (foul_spec.SEQUENCE_OPTIMIZER) ---------------------------------------------------
BATCH_SIZE = foul_spec.SEQUENCE_OPTIMIZER["batch_size"]
EVAL_BATCH_SIZE = 1024       # scoring only (bounds MPS memory); results do not depend on it
LEARNING_RATE = foul_spec.SEQUENCE_OPTIMIZER["learning_rate"]
WEIGHT_DECAY = foul_spec.SEQUENCE_OPTIMIZER["weight_decay"]
ADAM_BETAS = tuple(foul_spec.SEQUENCE_OPTIMIZER["betas"])
ADAM_EPS = foul_spec.SEQUENCE_OPTIMIZER["eps"]
GRAD_CLIP_NORM = foul_spec.SEQUENCE_OPTIMIZER["grad_clip_norm"]

# --- architecture (foul_spec.SEQUENCE_ARCHITECTURE) ----------------------------------------------
_ARCH = foul_spec.SEQUENCE_ARCHITECTURE
TOKEN_DIM, SIDE_DIM, SHOT_DIM, PERIOD_DIM = _ARCH["token_dim"], _ARCH["side_dim"], _ARCH["shot_dim"], _ARCH["period_dim"]
MAX_PERIOD_CODE = _ARCH["max_period_code"]
TRANSFORMER_HEADS = _ARCH["transformer_heads"]
TRANSFORMER_FF_MULT = _ARCH["transformer_ff_mult"]
EMBEDDING_INIT_STD = _ARCH["embedding_init_std"]
HEAD_HIDDEN = _ARCH["head_hidden"]
DROPOUT = _ARCH["dropout"]
FEATURE_Z_CLIP = _ARCH["feature_z_clip"]

# --- fixed event scaling (foul_spec.SEQUENCE_EVENT_SCALING; no data statistics) --------------------
_SCALE = foul_spec.SEQUENCE_EVENT_SCALING
CLOCK_SCALE = _SCALE["clock_scale"]
SINCE_PREV_CLIP, SINCE_PREV_SCALE = _SCALE["since_prev_clip"], _SCALE["since_prev_scale"]
MARGIN_CLIP, MARGIN_SCALE = _SCALE["margin_clip"], _SCALE["margin_scale"]
SHOT_DISTANCE_CLIP, SHOT_DISTANCE_SCALE = _SCALE["shot_distance_clip"], _SCALE["shot_distance_scale"]
COURT_CENTER, COURT_SCALE = _SCALE["court_center"], _SCALE["court_scale"]
PROB_CLIP = foul_spec.CLIP

N_SIDES = 4               # offense, defense, none, pad (foul_sequences.SIDE_PAD)
N_SHOTS = 4               # none, made, missed, pad (foul_sequences.SHOT_PAD)
EVENT_NUMERIC = ("clock", "seconds_since_prev", "score_margin_offense", "shot_distance", "x", "y",
                 "is_foul_counted", "possession_start", "real_event", "score_margin_offense_missing",
                 "shot_distance_missing", "x_missing", "y_missing",
                 *(f"qualifier_{q}" for q in foul_sequences.QUALIFIERS))
FROZEN_SUBDIR = "seqmodel"   # frozen models: <model_dir>/seqmodel/<network>/
SCORING_DEVICE = "cpu"       # frozen networks score on the CPU
PREDICTION_COLUMNS = {network: f"p_{network}" for network in NETWORKS}
STATE_FILE = "model_state.npz"
SIDECAR_FILE = "model.json"
SUMS_FILE = "SHA256SUMS"
DEVICES = ("auto", "cpu", "mps")
_ZIP_TIME = (1980, 1, 1, 0, 0, 0)

assert set(NETWORK_PARTS) == set(NETWORKS) and {h for h, _ in NETWORK_PARTS.values()} == set(HEADS)
assert foul_spec.SEQUENCE_ARCHITECTURE["activation"] == "GELU"
assert foul_spec.SEQUENCE_ARCHITECTURE["transformer_norm"] == "pre-norm"
assert foul_spec.SEQUENCE_OPTIMIZER["optimizer"] == "AdamW" and foul_spec.SEQUENCE_OPTIMIZER["learning_rate_schedule"] is None
assert tuple(EVENT_NUMERIC[:13]) == tuple(foul_spec.SEQUENCE_EVENT_NUMERIC[:13])


class SeqModelError(ValueError):
    """Fail-closed refusal: inputs, a split or a stored model that cannot be trusted."""


def _require_torch():
    if torch is None:
        raise SeqModelError("torch is not installed; install the optional extras in requirements-foul.lock")


# ----------------------------------------------------------------------------- configurations

@dataclass(frozen=True)
class SeqConfig:
    """Encoder configuration; ``arch`` is None for ``nn_features`` (no encoder)."""

    arch: str | None = None
    k: int | None = None
    layers: int | None = None
    hidden: int | None = None

    def __post_init__(self):
        if self.arch is None:
            if (self.k, self.layers, self.hidden) != (None, None, None):
                raise SeqModelError("a features-only configuration has no encoder settings")
            return
        if self.arch not in ARCHITECTURES:
            raise SeqModelError(f"unknown architecture {self.arch!r}")
        for name in ("k", "layers", "hidden"):
            value = getattr(self, name)
            if type(value) is not int or value < 1:
                raise SeqModelError(f"{name} must be a positive integer")
        if self.arch == "transformer" and self.hidden % TRANSFORMER_HEADS:
            raise SeqModelError("transformer hidden size must be divisible by TRANSFORMER_HEADS")

    @property
    def key(self) -> str:
        return "features_only" if self.arch is None else f"{self.arch}_k{self.k}_l{self.layers}_h{self.hidden}"


FEATURES_ONLY = SeqConfig()


def network_grid(network: str) -> tuple:
    """Declared configurations of ``network`` (K x layers x hidden in declared order, 12; ``nn_features``: one)."""
    if network not in NETWORKS:
        raise SeqModelError(f"unknown network {network!r}; expected one of {NETWORKS}")
    _, arch = NETWORK_PARTS[network]
    if arch is None:
        return (FEATURES_ONLY,)
    return tuple(SeqConfig(arch, k, n, h) for k in K_GRID for n in LAYERS_GRID for h in HIDDEN_GRID)


def head_of(network: str) -> str:
    return NETWORK_PARTS[network][0]


def _check_network_config(network: str, config: SeqConfig) -> None:
    if network not in NETWORKS:
        raise SeqModelError(f"unknown network {network!r}; expected one of {NETWORKS}")
    arch = NETWORK_PARTS[network][1]
    if (arch is None) != (config.arch is None) or (arch is not None and config.arch != arch):
        raise SeqModelError(f"{config.key} is not a configuration of {network}")


# ----------------------------------------------------------------------------- splits

@dataclass(frozen=True)
class Split:
    """Season roles (each season = its regular season + playoffs); never a test season."""

    name: str
    tuning_train: tuple[str, ...]
    tuning_eval: tuple[str, ...]
    final_train: tuple[str, ...]

    def __post_init__(self):
        for role in ("tuning_train", "tuning_eval", "final_train"):
            seasons = tuple(getattr(self, role))
            object.__setattr__(self, role, seasons)
            if not seasons or len(set(seasons)) != len(seasons):
                raise SeqModelError(f"{role} must list distinct seasons")
            outside = sorted(set(seasons) - set(foul_spec.TRAINING_SEASONS))
            if outside:
                raise SeqModelError(f"{role} names non-training seasons {outside}; test seasons are never fitted")
        if set(self.tuning_train) & set(self.tuning_eval):
            raise SeqModelError("tuning_train and tuning_eval overlap")
        if not set(self.tuning_train) <= set(self.final_train):
            raise SeqModelError("final_train must contain every tuning_train season")


def _from_model_split(name: str) -> Split:
    s = foul_model.SPLITS[name]
    return Split(name, tuple(s.tune_train), tuple(s.tune_eval), tuple(s.train))


DEV_SPLIT = _from_model_split("dev")
REAL_SPLIT = _from_model_split("real")
SPLITS = {"dev": DEV_SPLIT, "real": REAL_SPLIT}


def as_split(split) -> Split:
    """A ``Split`` from a name, a ``Split``, a mapping or any object with the three role attributes."""
    if isinstance(split, Split):
        return split
    if isinstance(split, str):
        if split not in SPLITS:
            raise SeqModelError(f"unknown split {split!r}")
        return SPLITS[split]
    get = split.get if isinstance(split, dict) else (lambda k: getattr(split, k))
    return Split(str(get("name")), tuple(get("tuning_train")), tuple(get("tuning_eval")), tuple(get("final_train")))


# ----------------------------------------------------------------------------- hashing and files

def _sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with Path(path).open("rb") as stream:
        for chunk in iter(lambda: stream.read(1 << 20), b""):
            digest.update(chunk)
    return digest.hexdigest()


def module_hashes() -> dict:
    here = Path(__file__).parent
    return {name: _sha256_file(here / f"{name}.py")
            for name in ("foul_seqmodel", "foul_model", "foul_spec", "foul_sequences", "foul_features", "foul_state",
                         "foul_lock", "foul_guard")}


def vocabulary_sha256(vocabulary) -> str:
    return _sha256_bytes(json.dumps(list(vocabulary), separators=(",", ":")).encode("utf-8"))


def _write_json(path: Path, payload) -> bytes:
    data = (json.dumps(payload, indent=2, sort_keys=True, allow_nan=False) + "\n").encode("utf-8")
    with Path(path).open("xb") as stream:
        stream.write(data)
    return data


def _npz_bytes(arrays: dict) -> bytes:
    """``numpy.savez`` layout with fixed zip timestamps and sorted members (byte-reproducible, no pickle)."""
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, mode="w", compression=zipfile.ZIP_DEFLATED) as archive:
        for name in sorted(arrays):
            array = np.ascontiguousarray(arrays[name])
            if array.dtype.hasobject:
                raise SeqModelError(f"object array {name} cannot be stored")
            member = io.BytesIO()
            np.lib.format.write_array(member, array, allow_pickle=False)
            info = zipfile.ZipInfo(f"{name}.npy", date_time=_ZIP_TIME)
            info.compress_type = zipfile.ZIP_DEFLATED
            archive.writestr(info, member.getvalue())
    return buffer.getvalue()


def constants() -> dict:
    """Every design constant this module applies (all from ``foul_spec``; for receipts)."""
    return {
        "version": SEQMODEL_VERSION, "spec_id": foul_spec.SPEC_ID, "heads": list(HEADS),
        "architectures": list(ARCHITECTURES), "networks": list(NETWORKS),
        "network_parts": {k: list(v) for k, v in NETWORK_PARTS.items()},
        "feature_columns": list(FEATURE_COLUMNS), "category_levels": {k: list(v) for k, v in CATEGORY_LEVELS.items()},
        "seed": SEED, "streams": {"sequence_subsample": foul_spec.stream("sequence_subsample"),
                                  "sequence_batches": "stream('sequence_batches', e) = [SEED, 7000, 2, e], e 0-based",
                                  "early_stopping_holdout": foul_spec.stream("early_stopping_holdout")},
        "smoke_stream": SMOKE_STREAM, "grid": foul_spec.SEQUENCE_GRID, "search": foul_spec.SEQUENCE_SEARCH,
        "optimizer": foul_spec.SEQUENCE_OPTIMIZER, "eval_batch_size": EVAL_BATCH_SIZE,
        "architecture": foul_spec.SEQUENCE_ARCHITECTURE, "event_scaling": foul_spec.SEQUENCE_EVENT_SCALING,
        "event_numeric": list(EVENT_NUMERIC), "prob_clip": PROB_CLIP,
        "gru_summary": "output at the last position (the most recent event)",
        "transformer_summary": "output at the learned summary token appended after the most recent event",
        "calibration": "none (raw probabilities)",
        "splits": {name: asdict(s) for name, s in SPLITS.items()},
    }


# ----------------------------------------------------------------------------- hand-built features

@dataclass(frozen=True)
class FeatureScaler:
    """Training-only standardization: z = clip((x - mean) / scale), NaN -> 0 plus missing indicators."""

    numeric: tuple[str, ...]
    mean: tuple[float, ...]
    scale: tuple[float, ...]
    categorical: tuple[tuple[str, tuple[str, ...]], ...]

    @property
    def names(self) -> list[str]:
        out = [*self.numeric, *(f"{c}_missing" for c in self.numeric)]
        for column, levels in self.categorical:
            out += [*(f"{column}={level}" for level in levels), f"{column}_missing"]
        return out

    def transform(self, frame: pd.DataFrame) -> np.ndarray:
        missing_cols = [c for c in (*self.numeric, *(c for c, _ in self.categorical)) if c not in frame.columns]
        if missing_cols:
            raise SeqModelError(f"feature frame lacks {missing_cols[:5]}")
        x = _numeric_block(frame, self.numeric)
        missing = ~np.isfinite(x)
        z = (x - np.asarray(self.mean)) / np.asarray(self.scale)
        z = np.clip(np.where(missing, 0.0, z), -FEATURE_Z_CLIP, FEATURE_Z_CLIP)
        parts = [z, missing.astype(np.float64)]
        for column, levels in self.categorical:
            parts.append(_one_hot(frame[column], column, levels))
        return np.concatenate(parts, axis=1).astype(np.float32)

    def to_json(self) -> dict:
        return {"numeric": list(self.numeric), "mean": list(self.mean), "scale": list(self.scale),
                "categorical": [[c, list(levels)] for c, levels in self.categorical]}

    @classmethod
    def from_json(cls, payload: dict) -> FeatureScaler:
        return cls(tuple(payload["numeric"]), tuple(float(v) for v in payload["mean"]),
                   tuple(float(v) for v in payload["scale"]),
                   tuple((c, tuple(levels)) for c, levels in payload["categorical"]))


def _numeric_block(frame: pd.DataFrame, columns) -> np.ndarray:
    if not columns:
        return np.zeros((len(frame), 0))
    out = np.empty((len(frame), len(columns)), dtype=np.float64)
    for j, column in enumerate(columns):
        values = pd.to_numeric(frame[column].astype(object).where(frame[column].notna(), np.nan), errors="raise")
        out[:, j] = np.asarray(values, dtype=np.float64)
    out[~np.isfinite(out)] = np.nan
    return out


def _one_hot(series: pd.Series, column: str, levels) -> np.ndarray:
    """One column per declared level plus a missing indicator; an undeclared category is refused."""
    values = series.astype(object)
    missing = series.isna().to_numpy(bool)
    out = np.zeros((len(values), len(levels) + 1), dtype=np.float64)
    known = np.zeros(len(values), dtype=bool)
    for j, level in enumerate(levels):
        hit = (values == level).to_numpy(bool) & ~missing
        out[:, j] = hit
        known |= hit
    if (~known & ~missing).any():
        bad = sorted({str(v) for v in values[~known & ~missing]})
        raise SeqModelError(f"{column} has undeclared categories {bad[:5]}")
    out[:, -1] = missing
    return out


def fit_scaler(frame: pd.DataFrame, columns=FEATURE_COLUMNS) -> FeatureScaler:
    """Statistics from the training rows only (population SD; all-missing -> mean 0, SD 0 -> scale 1)."""
    columns = tuple(columns)
    foul_guard.assert_no_forbidden_predictors(columns)
    leaked = sorted(set(columns) & (foul_features.TARGET_LIKE | set(TARGETS)))
    if leaked:
        raise SeqModelError(f"target-like columns among the features: {leaked}")
    categorical = tuple(c for c in columns if c in foul_features.CATEGORICAL_FEATURES)
    undeclared = [c for c in categorical if c not in CATEGORY_LEVELS]
    if undeclared:
        raise SeqModelError(f"categorical features without declared levels: {undeclared}")
    numeric = tuple(c for c in columns if c not in categorical)
    x = _numeric_block(frame, numeric)
    mean, scale = [], []
    for j in range(x.shape[1]):
        col = x[:, j][np.isfinite(x[:, j])]
        m = float(col.mean()) if col.size else 0.0
        s = float(col.std()) if col.size else 1.0
        mean.append(m)
        scale.append(s if math.isfinite(s) and s > 0 else 1.0)
    return FeatureScaler(numeric, tuple(mean), tuple(scale), tuple((c, CATEGORY_LEVELS[c]) for c in categorical))


# ----------------------------------------------------------------------------- event encoding

def encode_events(sliced: dict) -> dict:
    """Model inputs from a ``foul_sequences.slice_batch`` result (pads zero; ``action_number`` unused)."""
    mask = np.asarray(sliced["mask"], dtype=bool)

    def scaled(name, center, scale, clip=None, flag=False):
        raw = np.asarray(sliced[name], dtype=np.float32)
        finite = np.isfinite(raw)
        value = np.where(finite, raw, center)
        if clip is not None:
            value = np.clip(value, -clip, clip)
        value = np.where(mask, (value - center) / scale, 0.0).astype(np.float32)
        return (value, (mask & ~finite).astype(np.float32)) if flag else value

    margin, margin_missing = scaled("score_margin_offense", 0.0, MARGIN_SCALE, MARGIN_CLIP, flag=True)
    distance, distance_missing = scaled("shot_distance", 0.0, SHOT_DISTANCE_SCALE, SHOT_DISTANCE_CLIP, flag=True)
    x, x_missing = scaled("x", COURT_CENTER, COURT_SCALE, flag=True)
    y, y_missing = scaled("y", COURT_CENTER, COURT_SCALE, flag=True)
    bits = np.asarray(sliced["qualifier_bits"], dtype=np.int64)
    qualifiers = ((bits[..., None] >> np.arange(len(foul_sequences.QUALIFIERS))) & 1).astype(np.float32)
    real = mask.astype(np.float32)
    numeric = np.concatenate([np.stack([
        scaled("clock", 0.0, CLOCK_SCALE), scaled("seconds_since_prev", 0.0, SINCE_PREV_SCALE, SINCE_PREV_CLIP),
        margin, distance, x, y, np.asarray(sliced["is_foul_counted"], np.float32) * real,
        np.asarray(sliced["possession_start"], np.float32) * real, real, margin_missing, distance_missing,
        x_missing, y_missing], axis=-1), qualifiers * real[..., None]], axis=-1)
    return {"tokens": np.where(mask, sliced["token"], foul_sequences.PAD_ID).astype(np.int64),
            "side": np.where(mask, sliced["team_side"], foul_sequences.SIDE_PAD).astype(np.int64),
            "shot": np.where(mask, sliced["shot_result"], foul_sequences.SHOT_PAD).astype(np.int64),
            "period": np.where(mask, np.clip(sliced["period"], 1, MAX_PERIOD_CODE), 0).astype(np.int64),
            "numeric": numeric.astype(np.float32), "mask": mask}


class SeqDataset:
    """Rows of a sequence store plus their hand-built features and targets, served in batches.

    ``batch(indices)`` returns numpy arrays: ``tokens/side/shot/period`` (n, K) int64, ``numeric``
    (n, K, len(EVENT_NUMERIC)) float32, ``mask`` (n, K) bool (when ``k`` is set), ``features`` (n, F) float32 (when
    given) and ``y`` (n,) float32 (when given). Histories come only from ``foul_sequences.slice_batch``: events
    strictly before each row's start event, same game.
    """

    def __init__(self, store, store_rows, features=None, y=None, k: int | None = None):
        self.store = store
        self.store_rows = np.asarray(store_rows, dtype=np.int64).reshape(-1)
        n = len(self.store_rows)
        self.features = None if features is None else np.asarray(features, dtype=np.float32)
        self.y = None if y is None else np.asarray(y, dtype=np.float32).reshape(-1)
        if self.features is not None and self.features.shape[0] != n:
            raise SeqModelError("features and store rows differ in length")
        if self.y is not None and (len(self.y) != n or not np.isin(self.y, (0.0, 1.0)).all()):
            raise SeqModelError("targets must be 0/1 and aligned with the rows")
        if k is not None and (type(k) is not int or k < 1):
            raise SeqModelError("k must be a positive integer")
        self.k = k

    def __len__(self) -> int:
        return len(self.store_rows)

    def batch(self, indices) -> dict:
        indices = np.asarray(indices, dtype=np.int64).reshape(-1)
        out = {}
        if self.k is not None:
            out.update(encode_events(foul_sequences.slice_batch(self.store, self.store_rows[indices], self.k)))
        if self.features is not None:
            out["features"] = self.features[indices]
        if self.y is not None:
            out["y"] = self.y[indices]
        return out

    def __getitem__(self, i: int) -> dict:
        return {name: values[0] for name, values in self.batch([i]).items()}


def batch_indices(n: int, batch_size: int, rng=None):
    """Index arrays covering ``range(n)``; ``rng.permutation(n)`` order when given (last batch may be short)."""
    order = np.arange(n) if rng is None else rng.permutation(n)
    for start in range(0, n, batch_size):
        yield order[start:start + batch_size]


def batch_rng(epoch: int):
    """Generator of the batch order of epoch ``epoch`` (0-based): ``stream("sequence_batches", epoch)``."""
    return np.random.default_rng(foul_spec.stream("sequence_batches", int(epoch)))


# ----------------------------------------------------------------------------- data loading

def align_rows(frame: pd.DataFrame, store) -> np.ndarray:
    """Store row of every frame row by (game_id, possession_number); refuses any unmatched row."""
    index = pd.DataFrame({"game_id": np.asarray(store.index["game_id"]).astype(str),
                          "possession_number": np.asarray(store.index["possession_number"]).astype(np.int64),
                          "_store_row": np.arange(len(store), dtype=np.int64)})
    if index.duplicated(["game_id", "possession_number"]).any():
        raise SeqModelError("sequence store has duplicate keys")
    keys = pd.DataFrame({"game_id": frame["game_id"].astype(str).to_numpy(),
                         "possession_number": frame["possession_number"].astype(np.int64).to_numpy()})
    merged = keys.merge(index, on=["game_id", "possession_number"], how="left", validate="m:1")
    if merged["_store_row"].isna().any():
        raise SeqModelError("feature rows missing from the sequence store")
    rows = merged["_store_row"].to_numpy(np.int64)
    if "season" in frame.columns and "season" in store.index:
        if (np.asarray(store.index["season"])[rows].astype(str) != frame["season"].astype(str).to_numpy()).any():
            raise SeqModelError("feature and sequence-store seasons disagree")
    return rows


def check_sequence_binding(sequences_dir) -> str:
    """Spec section 3: the sequence store must be the bound Stage 2 run (its receipt sha256 equals the committed
    alignment report's ``sequences_receipt_sha256``)."""
    sha = _sha256_file(Path(sequences_dir) / "receipt.json")
    if sha != foul_model.stage2_binding().get("sequences_receipt_sha256"):
        raise SeqModelError(f"{sequences_dir}/receipt.json is not the bound Stage 2 sequence receipt")
    return sha


def read_features(features_dir: Path, seasons, purpose: str) -> tuple[pd.DataFrame, dict]:
    """Feature rows of ``seasons`` from the bound Stage 2 feature directory (``foul_model.verify_features_dir``:
    receipt and locked manifest checked against the committed alignment report), read only through
    ``foul_lock.load_locked_frame``, which refuses a locked season before any file is touched."""
    features_dir = Path(features_dir)
    try:
        info = foul_model.verify_features_dir(features_dir)
    except foul_model.ModelError as exc:
        raise SeqModelError(str(exc)) from None
    receipt = json.loads((features_dir / "receipt.json").read_text(encoding="utf-8"))
    frame = foul_lock.load_locked_frame(features_dir, foul_features.FEATURE_TABLE, sorted(set(seasons)), purpose)
    if list(frame.columns) != [*foul_features.KEYS, *foul_features.FEATURE_COLUMNS]:
        raise SeqModelError("feature table columns differ from the declared keys + FEATURE_GROUPS")
    if foul_features.TARGET_LIKE & set(frame.columns):
        raise SeqModelError("feature table carries a target-like column")
    foul_guard.assert_no_forbidden_predictors(FEATURE_COLUMNS)  # the columns this module models
    return frame, {**receipt, "binding": info}


def load_rows(features: pd.DataFrame, features_dir: Path, seasons, target: str, purpose: str) -> pd.DataFrame:
    """Feature rows of ``seasons`` (all game types) with ``y`` from ``foul_lock.load_targets`` (1:1), sorted by
    (game_id, possession_number)."""
    if target not in TARGETS:
        raise SeqModelError(f"unknown target {target!r}")
    seasons = tuple(seasons)
    rows = features[features["season"].astype(str).isin(seasons)]
    if set(rows["game_type"].astype(str)) - set(GAME_TYPES):
        raise SeqModelError("unknown game types among the rows")
    rows = rows[[*foul_features.KEYS, *FEATURE_COLUMNS]].copy()
    rows["game_id"] = rows["game_id"].astype(str)
    targets = foul_lock.load_targets(features_dir, list(seasons), purpose)
    targets = targets[["game_id", "possession_number", target]].copy()
    targets["game_id"] = targets["game_id"].astype(str)
    merged = rows.merge(targets, on=["game_id", "possession_number"], how="outer", validate="1:1", indicator=True)
    if (merged["_merge"] != "both").any():
        raise SeqModelError("target rows differ from the feature rows")
    y = pd.to_numeric(merged[target], errors="raise")
    if y.isna().any() or not y.isin((0, 1)).all():
        raise SeqModelError(f"{target} must be 0/1 for every row")
    merged = merged.drop(columns="_merge").rename(columns={target: "y"})
    merged["y"] = y.astype(np.int8)
    return merged.sort_values(["game_id", "possession_number"], kind="mergesort").reset_index(drop=True)


def subsample_games(frame: pd.DataFrame, fraction: float = STEP_A_GAME_FRACTION) -> pd.DataFrame:
    """Step (a) whole-game subsample: ``default_rng(stream("sequence_subsample")).permutation`` over the frame's
    games sorted by game_id; the first floor(fraction * n + 0.5) games."""
    if not 0 < fraction <= 1:
        raise SeqModelError("fraction must be in (0, 1]")
    games = np.unique(frame["game_id"].astype(str).to_numpy())
    keep = max(1, math.floor(fraction * len(games) + 0.5))
    order = np.random.default_rng(foul_spec.stream("sequence_subsample")).permutation(len(games))
    chosen = set(games[order[:keep]])
    return frame[frame["game_id"].astype(str).isin(chosen)].reset_index(drop=True)


def limit_games(frame: pd.DataFrame, n_games: int) -> pd.DataFrame:
    """Development smoke runs only: ``n_games`` whole games per season (``default_rng([SEED, SMOKE_STREAM])``)."""
    parts = []
    for season in sorted(frame["season"].astype(str).unique()):
        part = frame[frame["season"].astype(str) == season]
        games = np.unique(part["game_id"].astype(str).to_numpy())
        keep = min(len(games), int(n_games))
        chosen = set(games[np.random.default_rng([SEED, SMOKE_STREAM]).choice(len(games), keep, replace=False)])
        parts.append(part[part["game_id"].astype(str).isin(chosen)])
    return pd.concat(parts, ignore_index=True).sort_values(["game_id", "possession_number"],
                                                           kind="mergesort").reset_index(drop=True)


# ----------------------------------------------------------------------------- metrics

def clip_probabilities(p) -> np.ndarray:
    return np.clip(np.asarray(p, dtype=np.float64), PROB_CLIP, 1.0 - PROB_CLIP)


def log_loss(y, p) -> float:
    y = np.asarray(y, dtype=np.float64)
    p = clip_probabilities(p)
    return float(-np.mean(y * np.log(p) + (1.0 - y) * np.log1p(-p)))


def _sigmoid(z) -> np.ndarray:
    z = np.asarray(z, dtype=np.float64)
    return np.exp(-np.logaddexp(0.0, -z))


# ----------------------------------------------------------------------------- networks

_Module = nn.Module if nn is not None else object


class EventEncoder(_Module):
    """Event embedding + GRU or Transformer encoder -> (batch, hidden) summary."""

    def __init__(self, vocab_size: int, config: SeqConfig):
        _require_torch()
        super().__init__()
        hidden = config.hidden
        self.arch = config.arch
        self.k = config.k
        self.token = nn.Embedding(vocab_size, TOKEN_DIM, padding_idx=foul_sequences.PAD_ID)
        self.side = nn.Embedding(N_SIDES, SIDE_DIM)
        self.shot = nn.Embedding(N_SHOTS, SHOT_DIM)
        self.period = nn.Embedding(MAX_PERIOD_CODE + 1, PERIOD_DIM)
        self.project = nn.Linear(TOKEN_DIM + SIDE_DIM + SHOT_DIM + PERIOD_DIM + len(EVENT_NUMERIC), hidden)
        if self.arch == "gru":
            self.rnn = nn.GRU(hidden, hidden, num_layers=config.layers, batch_first=True,
                              dropout=DROPOUT if config.layers > 1 else 0.0)
        else:
            self.summary_token = nn.Parameter(torch.zeros(1, 1, hidden))
            self.position = nn.Parameter(torch.zeros(1, config.k + 1, hidden))   # K events + the summary token
            nn.init.normal_(self.summary_token, std=EMBEDDING_INIT_STD)
            nn.init.normal_(self.position, std=EMBEDDING_INIT_STD)
            layer = nn.TransformerEncoderLayer(hidden, TRANSFORMER_HEADS, TRANSFORMER_FF_MULT * hidden, DROPOUT,
                                               activation="gelu", batch_first=True, norm_first=True)
            self.encoder = nn.TransformerEncoder(layer, config.layers, enable_nested_tensor=False)
        self.width = hidden

    def forward(self, batch: dict):
        mask = batch["mask"]
        if mask.shape[1] != self.k:
            raise SeqModelError(f"batch has K={mask.shape[1]}, the encoder was built for K={self.k}")
        x = torch.cat([self.token(batch["tokens"]), self.side(batch["side"]), self.shot(batch["shot"]),
                       self.period(batch["period"]), batch["numeric"]], dim=-1)
        x = self.project(x) * mask.unsqueeze(-1).to(x.dtype)
        if self.arch == "gru":
            out, _ = self.rnn(x)
            return out[:, -1]
        n = x.shape[0]
        x = torch.cat([x, self.summary_token.expand(n, -1, -1)], dim=1) + self.position
        padding = torch.cat([~mask, torch.zeros(n, 1, dtype=torch.bool, device=mask.device)], dim=1)
        out = self.encoder(x, src_key_padding_mask=padding)
        return out[:, -1]


class FoulNet(_Module):
    """One network: encoder summary and/or feature layer -> head -> logit."""

    def __init__(self, network: str, config: SeqConfig, n_features: int, vocab_size: int):
        _require_torch()
        _check_network_config(network, config)
        super().__init__()
        self.network = network
        head = head_of(network)
        self.encoder = EventEncoder(vocab_size, config) if head in SEQUENCE_HEADS else None
        self.feature_layer = (nn.Sequential(nn.Linear(n_features, HEAD_HIDDEN), nn.GELU(), nn.Dropout(DROPOUT))
                              if head != "seq_only" else None)
        width = (self.encoder.width if self.encoder is not None else 0) + (HEAD_HIDDEN if self.feature_layer else 0)
        self.head = nn.Sequential(nn.Linear(width, HEAD_HIDDEN), nn.GELU(), nn.Dropout(DROPOUT),
                                  nn.Linear(HEAD_HIDDEN, 1))

    def forward(self, batch: dict):
        parts = []
        if self.encoder is not None:
            parts.append(self.encoder(batch))
        if self.feature_layer is not None:
            parts.append(self.feature_layer(batch["features"]))
        return self.head(torch.cat(parts, dim=-1)).squeeze(-1)


def pick_device(requested: str = "auto") -> str:
    _require_torch()
    if requested not in DEVICES:
        raise SeqModelError(f"device must be one of {DEVICES}")
    if requested == "auto":
        return "mps" if torch.backends.mps.is_available() else "cpu"
    if requested == "mps" and not torch.backends.mps.is_available():
        raise SeqModelError("MPS was requested but is not available")
    return requested


def _sync(device: str) -> None:
    if device == "mps":
        torch.mps.synchronize()


def _to_tensors(batch: dict, device: str) -> dict:
    return {name: torch.from_numpy(np.ascontiguousarray(values)).to(device) for name, values in batch.items()}


def _state_arrays(net) -> dict:
    return {name: tensor.detach().cpu().numpy().copy() for name, tensor in net.state_dict().items()}


def _load_state_arrays(net, arrays: dict, device: str) -> None:
    expected = set(net.state_dict())
    if set(arrays) != expected:
        raise SeqModelError("stored state differs from the network's parameters")
    net.load_state_dict({name: torch.from_numpy(np.array(arrays[name])).to(device) for name in expected}, strict=True)


# ----------------------------------------------------------------------------- estimator

class SeqModel:
    """sklearn-style estimator for one network (``NETWORKS``).

    ``fit(frame, y, store=None, *, eval_frame=None, eval_y=None, epochs=None, max_epochs=..., patience=...)``: with
    ``epochs`` it trains exactly that many epochs (the final refit); otherwise it early-stops on the evaluation rows'
    log loss (the main early-stopping holdout) and keeps the best epoch's weights (``best_epoch_``). ``frame`` holds
    ``game_id``, ``possession_number`` (and ``season``) plus ``FEATURE_COLUMNS``; ``store`` is a
    ``foul_sequences.SequenceStore``. ``predict_foul`` returns clipped raw probabilities (n,).
    """

    def __init__(self, network: str, config: SeqConfig | None = None, *, store=None, device: str = "auto",
                 seed: int = SEED, batch_size: int = BATCH_SIZE):
        config = FEATURES_ONLY if config is None and network == "nn_features" else config
        if config is None:
            raise SeqModelError(f"{network} needs an encoder configuration")
        _check_network_config(network, config)
        self.network, self.config, self.store = network, config, store
        self.device, self.seed, self.batch_size = device, seed, batch_size
        self.net_ = None

    @property
    def head(self) -> str:
        return head_of(self.network)

    # -- data
    def _store(self, store):
        store = store if store is not None else self.store
        if self.head in SEQUENCE_HEADS:
            if store is None:
                raise SeqModelError(f"{self.network} needs a sequence store")
            if self.net_ is not None and vocabulary_sha256(store.vocabulary) != self.vocabulary_sha256_:
                raise SeqModelError("sequence store vocabulary differs from the one the model was trained on")
        return store

    def _dataset(self, frame: pd.DataFrame, store, y=None) -> SeqDataset:
        rows = align_rows(frame, store) if self.head in SEQUENCE_HEADS else np.arange(len(frame))
        features = self.scaler_.transform(frame) if self.head != "seq_only" else None
        return SeqDataset(store, rows, features, y, self.config.k)

    # -- training
    def fit(self, frame: pd.DataFrame, y, store=None, *, eval_frame=None, eval_y=None, epochs: int | None = None,
            max_epochs: int = STEP_B_MAX_EPOCHS, patience: int = PATIENCE, log=None):
        _require_torch()
        store = self._store(store)
        if (epochs is None) == (eval_frame is None):
            raise SeqModelError("give either a fixed epoch count or evaluation rows for early stopping")
        if epochs is not None and (type(epochs) is not int or epochs < 1):
            raise SeqModelError("epochs must be a positive integer")
        if eval_frame is not None and (eval_y is None or len(eval_y) != len(eval_frame)):
            raise SeqModelError("evaluation rows need aligned targets")
        self.device_ = pick_device(self.device)
        self.scaler_ = fit_scaler(frame)
        self.n_features_ = len(self.scaler_.names)
        self.vocabulary_size_ = len(store.vocabulary) if store is not None else 0
        self.vocabulary_sha256_ = vocabulary_sha256(store.vocabulary) if store is not None else None
        train = self._dataset(frame, store, y)
        evaluation = None if eval_frame is None else (self._dataset(eval_frame, store), np.asarray(eval_y, float))
        torch.manual_seed(self.seed)
        net = FoulNet(self.network, self.config, self.n_features_, max(self.vocabulary_size_, 2)).to(self.device_)
        self.net_ = net
        optimizer = torch.optim.AdamW(net.parameters(), lr=LEARNING_RATE, betas=ADAM_BETAS, eps=ADAM_EPS,
                                      weight_decay=WEIGHT_DECAY)
        history, best, best_epoch, best_state, stale = [], math.inf, None, None, 0
        for epoch in range(1, (epochs or max_epochs) + 1):
            _sync(self.device_)
            started = time.perf_counter()
            train_loss = self._train_epoch(net, optimizer, train, batch_rng(epoch - 1))
            _sync(self.device_)
            record = {"epoch": epoch, "train_loss": train_loss, "train_seconds": time.perf_counter() - started}
            if evaluation is not None:
                started = time.perf_counter()
                loss = log_loss(evaluation[1], self._predict(net, evaluation[0]))
                record.update(holdout_log_loss=loss, eval_seconds=time.perf_counter() - started)
                if loss < best:
                    best, best_epoch, best_state, stale = loss, epoch, _state_arrays(net), 0
                else:
                    stale += 1
            history.append(record)
            if log is not None:
                log(record)
            if evaluation is not None and stale >= patience:
                break
        if evaluation is not None:
            if best_state is None:
                raise SeqModelError("no epoch reached a finite holdout log loss")
            _load_state_arrays(net, best_state, self.device_)
        elif not math.isfinite(history[-1]["train_loss"]):
            raise SeqModelError("training loss is not finite")
        net.eval()
        self.history_ = history
        self.epochs_trained_ = len(history)
        self.best_epoch_ = best_epoch if evaluation is not None else epochs
        self.best_holdout_log_loss_ = best if evaluation is not None else None
        self.n_train_rows_ = int(len(frame))
        self.n_train_games_ = int(frame["game_id"].nunique())
        self.train_seasons_ = sorted(frame["season"].astype(str).unique()) if "season" in frame.columns else None
        return self

    def _train_epoch(self, net, optimizer, data: SeqDataset, rng) -> float:
        net.train()
        total, count = torch.zeros((), dtype=torch.float32, device=self.device_), 0
        for indices in batch_indices(len(data), self.batch_size, rng):
            batch = _to_tensors(data.batch(indices), self.device_)
            optimizer.zero_grad(set_to_none=True)
            loss = F.binary_cross_entropy_with_logits(net(batch), batch["y"])
            loss.backward()
            nn.utils.clip_grad_norm_(net.parameters(), GRAD_CLIP_NORM)
            optimizer.step()
            total = total + loss.detach() * len(indices)
            count += len(indices)
        return float(total.item()) / max(count, 1)

    def _predict(self, net, data: SeqDataset) -> np.ndarray:
        net.eval()
        logits = []
        with torch.no_grad():
            for indices in batch_indices(len(data), EVAL_BATCH_SIZE):
                batch = _to_tensors(data.batch(indices), self.device_)
                logits.append(net(batch).detach().cpu().numpy().astype(np.float64))
        return clip_probabilities(_sigmoid(np.concatenate(logits) if logits else np.zeros(0)))

    # -- prediction
    def predict_foul(self, frame: pd.DataFrame, store=None) -> np.ndarray:
        if self.net_ is None:
            raise SeqModelError("model is not fitted")
        return self._predict(self.net_, self._dataset(frame, self._store(store)))

    def predict_proba(self, frame: pd.DataFrame, store=None) -> np.ndarray:
        p = self.predict_foul(frame, store)
        return np.column_stack([1.0 - p, p])

    # -- persistence
    def sidecar(self) -> dict:
        return {
            "version": SEQMODEL_VERSION, "network": self.network, "head": self.head, "config": asdict(self.config),
            "config_key": self.config.key, "seed": self.seed, "batch_size": self.batch_size,
            "n_features": self.n_features_, "feature_names": self.scaler_.names, "scaler": self.scaler_.to_json(),
            "vocabulary_size": self.vocabulary_size_, "vocabulary_sha256": self.vocabulary_sha256_,
            "training": {"history": self.history_, "epochs_trained": self.epochs_trained_,
                         "best_epoch": self.best_epoch_, "best_holdout_log_loss": self.best_holdout_log_loss_,
                         "rows": self.n_train_rows_, "games": self.n_train_games_, "seasons": self.train_seasons_,
                         "device": self.device_},
            "constants": constants(), "module_sha256": module_hashes(), "environment": environment(self.device_),
        }

    def save(self, directory: Path) -> dict:
        if self.net_ is None:
            raise SeqModelError("model is not fitted")
        directory = Path(directory)
        directory.mkdir(parents=True, exist_ok=False)
        state = _npz_bytes(_state_arrays(self.net_))
        with (directory / STATE_FILE).open("xb") as stream:
            stream.write(state)
        sidecar = {**self.sidecar(), "state_file": STATE_FILE, "state_sha256": _sha256_bytes(state),
                   "state_bytes": len(state)}
        data = _write_json(directory / SIDECAR_FILE, sidecar)
        sums = f"{_sha256_bytes(state)}  {STATE_FILE}\n{_sha256_bytes(data)}  {SIDECAR_FILE}\n"
        with (directory / SUMS_FILE).open("x", encoding="utf-8") as stream:
            stream.write(sums)
        return {"state_sha256": sidecar["state_sha256"], "sidecar_sha256": _sha256_bytes(data),
                "state_bytes": len(state)}

    @classmethod
    def load(cls, directory: Path, store=None, device: str = "cpu") -> SeqModel:
        _require_torch()
        directory = Path(directory)
        sidecar_bytes = (directory / SIDECAR_FILE).read_bytes()
        state = (directory / STATE_FILE).read_bytes()
        sums = {}
        for line in (directory / SUMS_FILE).read_text(encoding="utf-8").splitlines():
            digest, name = line.split("  ", 1)
            sums[name] = digest
        sidecar = json.loads(sidecar_bytes)
        if sums.get(SIDECAR_FILE) != _sha256_bytes(sidecar_bytes):
            raise SeqModelError("model.json differs from SHA256SUMS")
        if not (sums.get(STATE_FILE) == sidecar.get("state_sha256") == _sha256_bytes(state)):
            raise SeqModelError("model state differs from its recorded sha256")
        if sidecar.get("version") != SEQMODEL_VERSION:
            raise SeqModelError("model was saved by another version")
        model = cls(sidecar["network"], SeqConfig(**sidecar["config"]), store=store, device=device,
                    seed=sidecar["seed"], batch_size=sidecar["batch_size"])
        model.device_ = pick_device(device)
        model.scaler_ = FeatureScaler.from_json(sidecar["scaler"])
        model.n_features_ = sidecar["n_features"]
        model.vocabulary_size_ = sidecar["vocabulary_size"]
        model.vocabulary_sha256_ = sidecar["vocabulary_sha256"]
        training = sidecar["training"]
        model.history_, model.epochs_trained_ = training["history"], training["epochs_trained"]
        model.best_epoch_, model.best_holdout_log_loss_ = training["best_epoch"], training["best_holdout_log_loss"]
        model.n_train_rows_, model.n_train_games_ = training["rows"], training["games"]
        model.train_seasons_ = training["seasons"]
        net = FoulNet(model.network, model.config, model.n_features_, max(model.vocabulary_size_, 2)).to(model.device_)
        with np.load(io.BytesIO(state), allow_pickle=False) as arrays:
            _load_state_arrays(net, {name: arrays[name] for name in arrays.files}, model.device_)
        net.eval()
        model.net_ = net
        model.sidecar_ = sidecar
        return model


def make(name: str, config: SeqConfig | None = None, **kwargs) -> SeqModel:
    """Registry entry point (``foul_model`` names): an unfitted ``SeqModel`` for network ``name``."""
    if name not in NETWORKS:
        raise SeqModelError(f"unknown registry name {name!r}")
    return SeqModel(name, config, **kwargs)


def fit(name: str, frame, y, store=None, *, config: SeqConfig | None = None, device: str = "auto", **kwargs):
    """Fit registry model ``name``; keyword arguments go to ``SeqModel.fit``."""
    return make(name, config, store=store, device=device).fit(frame, y, **kwargs)


def predict(model: SeqModel, frame, store=None) -> np.ndarray:
    """Clipped raw foul probabilities (n,)."""
    return model.predict_foul(frame, store)


def predict_frozen(ctx) -> pd.DataFrame:
    """``foul_runner`` predictor hook: ``p_<network>`` (raw) for every scored row from the five frozen networks.

    Fails closed unless every network is present, each was trained on exactly the scoring split's training seasons,
    and the scored season is not among them. No outcome is read here.
    """
    _require_torch()
    sequences = (getattr(ctx, "inputs", None) or {}).get("sequences")
    if sequences is None:
        raise SeqModelError("the scoring context has no 'sequences' input directory")
    store = (getattr(ctx, "cache", None) or {}).get("sequence_store")  # the runner's one locked read, if made
    if store is None:
        store = foul_sequences.SequenceStore.load(Path(sequences), [str(ctx.season)],
                                                  f"{SEQMODEL_VERSION}: event history of the scored season "
                                                  f"{ctx.season}", verify=True)
    elif not isinstance(store, foul_sequences.SequenceStore) or \
            not {str(ctx.season)} <= set(np.asarray(store.index["season"]).astype(str)):
        raise SeqModelError("the preloaded sequence store does not hold the scored season")
    frame = ctx.features
    expected = sorted(str(s) for s in ctx.split.train_seasons)
    if str(ctx.season) in expected or set(frame["season"].astype(str)) != {str(ctx.season)}:
        raise SeqModelError("scored rows must be exactly the scored season, outside the training seasons")
    out = frame[["game_id", "possession_number"]].copy()
    for network in NETWORKS:
        model = SeqModel.load(Path(ctx.model_dir) / FROZEN_SUBDIR / network, store=store, device=SCORING_DEVICE)
        if model.network != network or model.train_seasons_ != expected:
            raise SeqModelError(f"{network}: frozen model was trained on {model.train_seasons_}, not {expected}")
        out[PREDICTION_COLUMNS[network]] = model.predict_foul(frame, store)
    return out


def environment(device: str | None = None) -> dict:
    out = {"python": platform.python_version(), "numpy": np.__version__, "pandas": pd.__version__,
           "platform": platform.platform(), "device": device}
    if torch is not None:
        out.update(torch=torch.__version__, mps_available=bool(torch.backends.mps.is_available()),
                   cpu_threads=torch.get_num_threads())
    return out


# ----------------------------------------------------------------------------- search

def _run_record(model: SeqModel, step: str, tuning_loss: float, rows: int, games: int) -> dict:
    seconds = [h["train_seconds"] for h in model.history_]
    return {"step": step, "config": model.config.key, "best_epoch": model.best_epoch_,
            "best_holdout_log_loss": model.best_holdout_log_loss_, "tuning_log_loss": tuning_loss,
            "epochs_run": model.epochs_trained_, "train_rows": rows, "train_games": games,
            "seconds_per_epoch": float(np.mean(seconds)),
            "eval_seconds_per_epoch": float(np.mean([h["eval_seconds"] for h in model.history_])),
            "history": model.history_}


def search(network: str, train: pd.DataFrame, evaluation: pd.DataFrame, store=None, *, grid=None,
           device: str = "auto", log=None, max_epochs: dict | None = None) -> dict:
    """The declared search for one network (one (head, architecture)) on one tuning fold; rows carry ``y``.

    ``train`` = the tuning-fold training rows: the main early-stopping holdout (``foul_model.holdout_mask``) is taken
    from them and every fit early-stops on it; ``evaluation`` = the tuning evaluation rows, which only score the
    best-holdout-epoch weights (tuning score). Returns the run records, the chosen configuration and epoch count e*
    and the step-(b) winner as a fitted ``SeqModel`` under ``"model"`` (with its tuning predictions).
    ``grid`` and ``max_epochs`` ({'a': .., 'b': ..}) narrow the search for development smoke runs only.
    """
    grid = tuple(network_grid(network) if grid is None else grid)
    for config in grid:
        _check_network_config(network, config)
    limits = {"a": STEP_A_MAX_EPOCHS, "b": STEP_B_MAX_EPOCHS if network != "nn_features" else FEATURES_ONLY_MAX_EPOCHS,
              **(max_epochs or {})}
    say = log or (lambda *_: None)
    held = foul_model.holdout_mask(train["game_id"].to_numpy())
    fit_rows, holdout = train[~held].reset_index(drop=True), train[held].reset_index(drop=True)
    y_eval = evaluation["y"].to_numpy()

    def run(config, rows, step, cap):
        model = make(network, config, store=store, device=device)
        model.fit(rows, rows["y"].to_numpy(), eval_frame=holdout, eval_y=holdout["y"].to_numpy(),
                  max_epochs=cap, patience=PATIENCE,
                  log=lambda r: say(f"{network} {step} {config.key} epoch {r['epoch']}: train_loss "
                                    f"{r['train_loss']:.5f} holdout_log_loss {r['holdout_log_loss']:.5f} "
                                    f"({r['train_seconds']:.1f}s + {r['eval_seconds']:.1f}s)"))
        p_eval = model.predict_foul(evaluation, store)
        return model, _run_record(model, step, log_loss(y_eval, p_eval), len(rows), rows["game_id"].nunique()), p_eval

    records = []
    if network == "nn_features":
        candidates = list(grid)
    else:
        sub = subsample_games(fit_rows, STEP_A_GAME_FRACTION)
        scored = []
        for order, config in enumerate(grid):
            _model, record, _ = run(config, sub, "a", limits["a"])
            records.append(record)
            scored.append((record["tuning_log_loss"], order, config))
        candidates = [config for _loss, _order, config in sorted(scored, key=lambda t: (t[0], t[1]))[:STEP_B_TOP]]
        candidates.sort(key=grid.index)
    best = None
    for config in candidates:
        model, record, p_eval = run(config, fit_rows, "b", limits["b"])
        records.append(record)
        if best is None or record["tuning_log_loss"] < best[1]["tuning_log_loss"]:
            best = (model, record, p_eval)
    model, record, p_eval = best
    return {"network": network, "head": head_of(network), "arch": NETWORK_PARTS[network][1],
            "chosen": asdict(model.config), "chosen_key": model.config.key, "epochs": model.best_epoch_,
            "chosen_tuning_log_loss": record["tuning_log_loss"],
            "chosen_best_holdout_log_loss": record["best_holdout_log_loss"],
            "step_b_candidates": [c.key for c in candidates], "grid": [c.key for c in grid],
            "max_epochs": limits,
            "holdout": {"games": int(holdout["game_id"].nunique()), "rows": int(len(holdout)),
                        "stream": foul_spec.stream("early_stopping_holdout")},
            "step_a_rows": None if network == "nn_features" else {"games": int(sub["game_id"].nunique()),
                                                                  "rows": int(len(sub))},
            "runs": records, "model": model, "tuning_predictions": p_eval}


# ----------------------------------------------------------------------------- CLI

def _load_inputs(args, seasons, purpose):
    features, features_receipt = read_features(args.features, seasons, f"{purpose}: features")
    sequences_sha = check_sequence_binding(args.sequences)
    store = foul_sequences.SequenceStore.load(args.sequences, sorted(set(seasons)), f"{purpose}: event history",
                                              verify=True)
    rows = load_rows(features, args.features, seasons, args.target, purpose)
    del features
    if args.limit_games:
        rows = limit_games(rows, args.limit_games)
    inputs = {"features_receipt_sha256": _sha256_file(Path(args.features) / "receipt.json"),
              "features_manifest_sha256": features_receipt["features_manifest_sha256"],
              "features_content_sha256": features_receipt.get("features_content_sha256"),
              "sequences_receipt_sha256": sequences_sha,
              "vocabulary_sha256": vocabulary_sha256(store.vocabulary)}
    return rows, store, inputs


def _access_log(start: int = 0) -> list[dict]:
    """This run's ``foul_lock.access_log()`` entries (from index ``start``) without local directory paths (receipts
    stay portable)."""
    return [{k: v for k, v in record.items() if k not in ("target_dir", "dir")}
            for record in foul_lock.access_log()[start:]]


def _rows_summary(frame: pd.DataFrame) -> dict:
    """Row and game counts per season and game type (no outcomes)."""
    out = {}
    for (season, game_type), part in frame.groupby(["season", "game_type"], sort=True):
        out[f"{season}/{game_type}"] = {"rows": int(len(part)), "games": int(part["game_id"].nunique())}
    return out


def _unchanged(before: dict) -> None:
    if module_hashes() != before:
        raise SeqModelError("a bound module changed during the run; the run is void")


def _smoke_settings(args) -> tuple[dict | None, dict | None]:
    if not args.smoke:
        return None, None
    if args.split != "dev":
        raise SeqModelError("--smoke is development-only")
    return {"first_config_only": True}, {"a": 2, "b": 2}


def _tune(args, log) -> dict:
    access_start = len(foul_lock.access_log())
    modules = module_hashes()
    split = as_split(args.split)
    if split.name == "real" and (args.limit_games or args.smoke):
        raise SeqModelError("the real split tunes the declared grid on every row")
    seasons = (*split.tuning_train, *split.tuning_eval)
    rows, store, inputs = _load_inputs(args, seasons, f"{SEQMODEL_VERSION} tuning ({split.name} split)")
    season = rows["season"].astype(str)
    train = rows[season.isin(split.tuning_train)].reset_index(drop=True)
    evaluation = rows[season.isin(split.tuning_eval)].reset_index(drop=True)
    guard = foul_lock.summarize_guard(list(seasons))
    smoke, caps = _smoke_settings(args)
    output = Path(args.output)
    output.mkdir(parents=True, exist_ok=False)
    results, predictions = {}, evaluation[["game_id", "possession_number", "season", "game_type"]].copy()
    for network in args.networks:
        grid = network_grid(network)[:1] if smoke else None
        result = search(network, train, evaluation, store, grid=grid, device=args.device, log=log, max_epochs=caps)
        model = result.pop("model")
        predictions[network] = result.pop("tuning_predictions")
        result["tuning_model"] = {"path": f"tuning_models/{network}", **model.save(output / "tuning_models" / network)}
        result["device"] = model.device_
        results[network] = result
    predictions.to_pickle(output / "tuning_predictions.pkl")
    _unchanged(modules)
    receipt = {
        "version": SEQMODEL_VERSION, "command": "tune", "ok": True, "split": asdict(split), "target": args.target,
        "networks": list(args.networks), "smoke_limit_games": args.limit_games, "smoke": bool(args.smoke),
        "smoke_note": ("development smoke run (game subsample and/or first configuration, capped epochs); not a "
                       "study result") if (args.limit_games or args.smoke) else None,
        "label": "tuning-fold results (Stage 4): they choose the configuration and e*; not held-out evidence",
        "inputs": inputs, "rows": {"tuning_train": _rows_summary(train), "tuning_eval": _rows_summary(evaluation)},
        "results": results, "tuning_predictions_sha256": _sha256_file(output / "tuning_predictions.pkl"),
        "constants": constants(), "module_sha256": modules, "environment": environment(),
        "outcome_lock": {"summarize_guard_seasons": list(seasons), "lock_evaluated": guard.state.get("lock_evaluated"),
                         "target_access": _access_log(access_start)},
    }
    _write_json(output / "receipt.json", receipt)
    return receipt


def _tuned_networks(tune_dirs) -> tuple[dict, dict, dict]:
    """Merge tuning receipts (one or more ``tune`` runs, e.g. networks tuned in separate processes).

    Every receipt must be an ok run of this version and module, with the same split, target, inputs and smoke
    settings; each network may come from one receipt only. Returns (results by network, the common receipt fields,
    receipt sha256 by directory name).
    """
    merged, common, hashes = {}, None, {}
    current = module_hashes()
    for directory in map(Path, tune_dirs):
        tuned = json.loads((directory / "receipt.json").read_text(encoding="utf-8"))
        if tuned.get("ok") is not True or tuned.get("command") != "tune" or tuned.get("version") != SEQMODEL_VERSION:
            raise SeqModelError(f"{directory.name}: not an ok tune run of this version")
        if tuned["module_sha256"] != current:
            changed = sorted(k for k in current if tuned["module_sha256"].get(k) != current[k])
            raise SeqModelError(f"{directory.name}: modules changed since the tuning run: {changed}")
        shared = {k: tuned[k] for k in ("split", "target", "inputs", "smoke_limit_games", "smoke")}
        if common is not None and shared != common:
            raise SeqModelError(f"{directory.name}: split, target, inputs or smoke settings differ between tune runs")
        common = shared
        for network in tuned["networks"]:
            if network in merged:
                raise SeqModelError(f"{network} was tuned in more than one run")
            merged[network] = tuned["results"][network]
        hashes[directory.name] = _sha256_file(directory / "receipt.json")
    if common is None:
        raise SeqModelError("no tuning run given")
    return merged, common, hashes


def _final(args, log) -> dict:
    access_start = len(foul_lock.access_log())
    modules = module_hashes()
    tuned_networks, tuned, tuning_hashes = _tuned_networks(args.tune)
    if (tuned.get("smoke_limit_games") or tuned.get("smoke")) and not (args.limit_games or args.allow_smoke):
        raise SeqModelError("a smoke tuning run cannot fix a study refit")
    split = as_split(tuned["split"]["name"])
    if split.name == "real":
        missing = [n for n in NETWORKS if n not in tuned_networks]
        if missing or args.limit_games:
            raise SeqModelError(f"the real split refits all five networks on every row (missing {missing})")
    args.target = tuned["target"]
    rows, store, inputs = _load_inputs(args, split.final_train, f"{SEQMODEL_VERSION} final refit ({split.name})")
    for key in ("features_manifest_sha256", "sequences_receipt_sha256", "vocabulary_sha256"):
        if inputs[key] != tuned["inputs"][key]:
            raise SeqModelError(f"{key} differs from the tuning run")
    output = Path(args.output)
    output.mkdir(parents=True, exist_ok=False)
    models = {}
    for network in (n for n in NETWORKS if n in tuned_networks):
        chosen = tuned_networks[network]
        model = make(network, SeqConfig(**chosen["chosen"]), store=store, device=args.device)
        model.fit(rows, rows["y"].to_numpy(), epochs=int(chosen["epochs"]),
                  log=lambda r, n=network: log(f"{n} final epoch {r['epoch']}: train_loss {r['train_loss']:.5f} "
                                               f"({r['train_seconds']:.1f}s)"))
        models[network] = {"path": network, "config": chosen["chosen_key"], "epochs": chosen["epochs"],
                           **model.save(output / network),
                           "seconds_per_epoch": float(np.mean([h["train_seconds"] for h in model.history_])),
                           "device": model.device_}
    _unchanged(modules)
    receipt = {
        "version": SEQMODEL_VERSION, "command": "final", "ok": True, "split": asdict(split), "target": args.target,
        "tuning_receipts_sha256": tuning_hashes, "smoke_limit_games": args.limit_games,
        "smoke": bool(tuned.get("smoke")), "inputs": inputs, "rows": _rows_summary(rows), "models": models,
        "constants": constants(), "module_sha256": modules, "environment": environment(),
        "outcome_lock": {"target_access": _access_log(access_start)},
    }
    _write_json(output / "receipt.json", receipt)
    return receipt


def main(argv=None) -> int:
    foul_guard.install()
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    commands = parser.add_subparsers(dest="command", required=True)
    for name, text in (("tune", "the declared search on a split's tuning fold"),
                       ("final", "refit the tuned networks on the split's final training seasons")):
        sub = commands.add_parser(name, help=text)
        sub.add_argument("--features", type=Path, required=True, help="Stage 2 features directory (features_v5)")
        sub.add_argument("--sequences", type=Path, required=True, help="Stage 2 sequence store (sequences_v3)")
        sub.add_argument("--output", type=Path, required=True, help="new output directory")
        sub.add_argument("--device", choices=DEVICES, default="auto")
        sub.add_argument("--limit-games", type=int, default=0, help="development smoke runs only: games per season")
        if name == "tune":
            sub.add_argument("--split", choices=sorted(SPLITS), required=True)
            sub.add_argument("--target", choices=TARGETS, default=DEFAULT_TARGET)
            sub.add_argument("--networks", nargs="+", choices=NETWORKS, default=list(NETWORKS))
            sub.add_argument("--smoke", action="store_true",
                             help="development only: the first configuration of each grid, at most 2 epochs per step")
        else:
            sub.add_argument("--tune", type=Path, nargs="+", required=True,
                             help="tuning run directories (networks may be tuned in separate runs)")
            sub.add_argument("--allow-smoke", action="store_true",
                             help="development only: accept a smoke tuning run")
    args = parser.parse_args(argv)
    _require_torch()

    def log(message):
        print(message if isinstance(message, str) else json.dumps(message), flush=True)

    receipt = _tune(args, log) if args.command == "tune" else _final(args, log)
    print(json.dumps({"ok": receipt["ok"], "command": receipt["command"], "split": receipt["split"]["name"],
                      "output": str(args.output)}, sort_keys=True), flush=True)
    return 0 if receipt["ok"] else 1


if __name__ == "__main__":
    sys.exit(main())
