"""Offline failures the read-only manuscript audit must catch before accepting any arithmetic."""
import hashlib

import numpy as np
import pandas as pd
import pytest

from research.foul_predictors_2026_12_11.stage6 import audit_predictions as audit


def test_hash_is_checked_before_consumption(tmp_path):
    path = tmp_path / "predictions.pkl"
    path.write_bytes(b"original")
    digest = hashlib.sha256(b"original").hexdigest()
    assert audit.checked(path, digest) == b"original"
    path.write_bytes(b"changed")
    with pytest.raises(ValueError, match="hash mismatch"):
        audit.checked(path, digest)


def sample():
    return pd.DataFrame({"game_id": ["a", "a", "b"], "possession_number": [1, 2, 1],
                         "season": ["old", "old", "new"], "y_any": [1, 0, 1]})


def test_pairing_requires_the_same_game_possession_keys_and_seasons():
    rows = sample()
    pred = rows.drop(columns=["y_any"]).assign(p=[.1, .2, .3])
    assert audit.align(rows, pred.iloc[::-1]).p.tolist() == [.1, .2, .3]
    for bad in (pred.iloc[1:], pred.iloc[[0, 0, 2]], pred.assign(season="old"),
                pred.assign(game_id=["a", "a", "c"]), pred.assign(possession_number=[1, 2, None])):
        with pytest.raises(ValueError):
            audit.align(rows, bad)


def test_lags_require_missing_values_at_game_edges():
    frame = sample().assign(period=[1, 4, 2], clock=[20, 180, 60], endgame_window=[0, 1, 0],
                            recent_foul=[np.nan, 1., np.nan], lag_1=[np.nan, 1., np.nan])
    for j in range(2, 11):
        frame[f"lag_{j}"] = np.nan
    audit.check_history(frame)
    for name, idx, bad in [("lag_1", 2, 0), ("lag_2", 1, 1), ("recent_foul", 0, 0), ("endgame_window", 1, 0),
                           ("possession_number", 1, 3)]:
        altered = frame.copy()
        altered.loc[idx, name] = bad
        with pytest.raises((AssertionError, ValueError)):
            audit.check_history(altered)


def test_tied_scores_enter_together_and_smallest_optimal_threshold_wins():
    # Predict one of two positives or all four rows. Both give F1 = 2/3.
    frame = pd.DataFrame({"game_id": ["a"] * 4, "oof_fold": [0] * 4, "y_any": [1, 1, 0, 0],
                          "main": [.9, .3, .3, .3]})
    frame["main@calibrated"] = frame.main
    expected = {"threshold": .3, "f1": 2 / 3}
    audit.threshold_check(frame, expected)
    with pytest.raises(ValueError, match="threshold"):
        audit.threshold_check(frame, {**expected, "threshold": .9})
    with pytest.raises(ValueError, match="fold"):
        audit.threshold_check(frame.assign(oof_fold=[0, 1, 0, 0]), expected)


def test_paired_bootstrap_preserves_multiplicity_and_possession_weight():
    draws = np.array([[0, 0], [0, 1], [1, 1]])
    result, ci, wide, p = audit.paired(draws, np.array([0, 0, 0, 1]), np.array([1., 1., 1., -1.]))
    assert result == .5 and p == 1.
    np.testing.assert_allclose(ci, [-.925, .975])
    np.testing.assert_allclose(wide, [-.9925, .9975])


@pytest.mark.parametrize(("y", "p"), [([np.nan], [.5]), ([2], [.5]), ([0], [np.nan]), ([1], [1.01])])
def test_loss_rejects_unknown_labels_and_invalid_forecasts(y, p):
    with pytest.raises(ValueError):
        audit.loss(np.array(y), np.array(p))


def test_clipping_creates_ties_for_ranking_calibration_and_threshold():
    frame = sample().iloc[:2].assign(oof_fold=0, main=[2e-9, 1e-9])
    frame["main@calibrated"] = frame.main
    audit.threshold_check(frame, {"threshold": 1e-6, "f1": 2 / 3})
    prob = audit.clipped(np.array([0., 1e-9, 2e-9, 1.]))
    assert np.isfinite(audit.logit(prob)).all()
    assert audit.roc_auc_score(frame.y_any, prob[1:3]) == .5
    np.testing.assert_allclose(audit.loss(np.array([1, 0]), np.array([0., 1.])), -np.log(1e-6))


def test_dates_must_match_independent_metadata_even_within_season():
    frame = sample().assign(season="old", date=["2022-01-01", "2022-01-01", "2022-01-02"])
    meta = frame.loc[[0, 2], ["game_id", "date"]]
    audit.check_dates(frame, meta)
    with pytest.raises(ValueError, match="date"):
        audit.check_dates(frame, meta.assign(date=meta.date.tolist()[::-1]))
    with pytest.raises(ValueError, match="metadata game id"):
        audit.check_dates(frame, meta.iloc[[0, 1, 0]])


def test_all_declared_secondary_estimates_are_required():
    results = {
        "analysis_F": {"models": dict.fromkeys(audit.ingest.FAMILY_IDS.values()),
                       "vs_reference": dict.fromkeys(audit.ingest.FAMILY_IDS.values()),
                       "pairs": dict.fromkeys(audit.ingest.PAIRED.values())},
        "analysis_H": {"table": [{"target": "y_shooting"}, {"target": "y_nonshooting"}]},
        "analysis_M": {"points": [{"fraction": f, "seed": s} for f in [.1, .2, .35, .5, .75, 1.] for s in range(3)]},
    }
    audit.check_season_inventory(results)
    for section, key in (("F", "models"), ("F", "vs_reference"), ("F", "pairs"), ("H", "table"), ("M", "points")):
        with pytest.raises(ValueError, match="missing"):
            name = "analysis_" + section
            audit.check_season_inventory({**results, name: {**results[name], key: []}})
    points = results["analysis_M"]["points"]
    points[-1] = points[0]
    with pytest.raises(ValueError, match="duplicate"):
        audit.check_season_inventory(results)
