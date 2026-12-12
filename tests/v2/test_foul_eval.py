"""Offline tests for foul_eval: hand-computed metrics, bootstrap contracts, Holm, the bar decision table."""

import itertools
import json
import math

import numpy as np
import pandas as pd
import pytest
from sklearn.metrics import average_precision_score, confusion_matrix, precision_recall_curve, roc_auc_score
from statsmodels.stats.multitest import multipletests

from whistle_research import foul_eval as fe
from whistle_research import foul_guard, foul_spec, plan_stage5


def _random(seed=3, n=600, games=40, ties=False):
    rng = np.random.default_rng(seed)
    game = np.sort(rng.integers(games, size=n))
    z = rng.normal(size=n)
    y = (rng.random(n) < 1 / (1 + np.exp(-(-1.5 + z)))).astype(float)
    a = 1 / (1 + np.exp(-(-1.5 + 0.8 * z + 0.3 * rng.normal(size=n))))
    b = 1 / (1 + np.exp(-(-1.5 + 0.3 * z + 0.3 * rng.normal(size=n))))
    if ties:
        a, b = np.round(a, 2), np.round(b, 2)
    return y, a, b, np.array([f"00220{g:05d}" for g in game])


# --- validation and proper scores -----------------------------------------------------------------------------

def test_clip_and_validation():
    assert fe.clip([0.0, 0.5, 1.0]).tolist() == [1e-6, 0.5, 1 - 1e-6]
    for bad in ([0.5, np.nan], [1.2], [-0.1]):
        with pytest.raises(ValueError):
            fe.clip(bad)
    with pytest.raises(ValueError, match="binary"):
        fe.log_loss_rows([1, np.nan], [0.5, 0.5])
    with pytest.raises(ValueError, match="binary"):
        fe.log_loss_rows([1, 2], [0.5, 0.5])
    with pytest.raises(ValueError, match="shape"):
        fe.log_loss_rows([1, 0], [0.5])


def test_log_loss_hand_values():
    rows = fe.log_loss_rows([1, 0], [0.8, 0.3])
    assert rows == pytest.approx([-math.log(0.8), -math.log(0.7)], abs=1e-15)
    assert fe.mean_log_loss([1, 0], [0.8, 0.3]) == pytest.approx((-math.log(0.8) - math.log(0.7)) / 2)
    # clipping at 1e-6: a confident miss costs -ln(1e-6), not infinity
    assert fe.log_loss_rows([1], [0.0])[0] == pytest.approx(-math.log(1e-6))


def test_base_rate_log_loss_and_mcfadden_hand_values():
    expected = -(0.25 * math.log(0.25) + 0.75 * math.log(0.75))
    assert fe.base_rate_log_loss([1, 0, 0, 0], 0.25) == pytest.approx(expected)
    # the GIVEN (training) rate, not the evaluated rows' own rate
    assert fe.base_rate_log_loss([1, 1, 0, 0], 0.25) == pytest.approx(-(0.5 * math.log(0.25) + 0.5 * math.log(0.75)))
    assert fe.mcfadden(0.5, 0.625) == pytest.approx(0.2)
    assert fe.pooled_base_rate([1, 0, 0, 0, 0]) == 0.2
    for bad in (0, 1, -0.1, np.nan):
        with pytest.raises(ValueError):
            fe.base_rate_log_loss([1, 0], bad)
    with pytest.raises(ValueError):
        fe.mcfadden(0.5, 0.0)


def test_brier_and_skill_hand_values():
    assert fe.brier([1, 0], [0.8, 0.3]) == pytest.approx(0.065)
    assert fe.brier_skill([1, 0], [0.8, 0.3], 0.5) == pytest.approx(1 - 0.065 / 0.25)


# --- ranking ---------------------------------------------------------------------------------------------------

def test_roc_auc_hand_values_with_ties():
    assert fe.roc_auc([0, 0, 1, 1], [0.1, 0.4, 0.35, 0.8]) == pytest.approx(0.75)
    # tie between a positive and a negative counts 1/2: (0.5 + 1 + 1 + 1) / 4
    assert fe.roc_auc([0, 1, 0, 1], [0.2, 0.2, 0.1, 0.5]) == pytest.approx(0.875)
    y, a, _, _ = _random(ties=True)
    assert fe.roc_auc(y, a) == pytest.approx(roc_auc_score(y, np.clip(a, 1e-6, 1 - 1e-6)), abs=1e-12)
    with pytest.raises(ValueError, match="both outcome classes"):
        fe.roc_auc([1, 1], [0.2, 0.3])


def test_pr_auc_hand_value_and_sklearn():
    # thresholds .9/.8/.7/.1: precision 1, 1/2, 2/3, 1/2; recall 1/2, 1/2, 1, 1
    assert fe.pr_auc([1, 0, 1, 0], [0.9, 0.8, 0.7, 0.1]) == pytest.approx(0.5 * 1 + 0.5 * 2 / 3)
    for ties in (False, True):
        y, a, _, _ = _random(ties=ties)
        assert fe.pr_auc(y, a) == pytest.approx(average_precision_score(y, np.clip(a, 1e-6, 1 - 1e-6)), abs=1e-12)


def test_threshold_max_f1_hand_value():
    best = fe.threshold_max_f1([1, 0, 1, 0], [0.9, 0.8, 0.7, 0.1])
    assert best == {"threshold": 0.7, "f1": pytest.approx(0.8), "precision": pytest.approx(2 / 3), "recall": 1.0}


@pytest.mark.parametrize("ties", [False, True])
def test_threshold_max_f1_matches_stage0_sklearn_rule(ties):
    y, a, _, _ = _random(seed=11, n=2000, ties=ties)
    p = np.clip(a, 1e-6, 1 - 1e-6)
    prec, rec, thr = precision_recall_curve(y, p)
    f1 = 2 * prec * rec / np.clip(prec + rec, 1e-12, None)
    assert fe.threshold_max_f1(y, a)["threshold"] == pytest.approx(float(thr[np.argmax(f1[:-1])]))


def test_threshold_max_f1_exact_tie_goes_to_lowest_threshold():
    # .9 -> tp1 fp0: F1 = 2/3 ; .5 -> tp2 fp1 + ... construct equal F1 at two thresholds
    y = [1, 0, 0, 1]
    p = [0.9, 0.6, 0.5, 0.4]
    # .9: 2/(1+0+2)=2/3 ; .6: 2/(2+2)=1/2 ; .5: 2/(3+2)=2/5 ; .4: 4/(4+2)=2/3
    assert fe.threshold_max_f1(y, p)["threshold"] == 0.4


def test_no_undeclared_operating_points():
    # Recall at fixed precision is not declared in foul-predictor-v1 (it would need a dated amendment).
    assert not hasattr(fe, "recall_at_precision") and not hasattr(fe, "precision_at_recall")


# --- calibration and classification ------------------------------------------------------------------------------

def test_calibration_hand_values():
    # perfectly calibrated two-point data: 1/5 at p=.2 and 3/5 at p=.6 -> slope 1, intercepts 0
    y = [1, 0, 0, 0, 0, 1, 1, 1, 0, 0]
    p = [0.2] * 5 + [0.6] * 5
    record = fe.calibration(y, p)
    assert record["slope"] == pytest.approx(1.0, abs=1e-9)
    assert record["slope_fit_intercept"] == pytest.approx(0.0, abs=1e-9)
    assert record["intercept"] == pytest.approx(0.0, abs=1e-9)
    # saturated two-point fit: a + b*logit(.2) = logit(.5), a + b*logit(.6) = logit(.75)
    y = [1, 1, 0, 0, 1, 1, 1, 0]
    p = [0.2] * 4 + [0.6] * 4
    b = math.log(3) / (math.log(1.5) + math.log(4))
    record = fe.calibration(y, p)
    assert record["slope"] == pytest.approx(b, abs=1e-9)
    assert record["slope_fit_intercept"] == pytest.approx(b * math.log(4), abs=1e-9)
    assert record["intercept"] == pytest.approx(plan_stage5.calibration_intercept(np.array(y, float), np.array(p)))


def test_reliability_table_bins():
    p = np.round(np.arange(1, 21) / 21, 6)
    y = np.array([0, 1] * 10, dtype=float)
    table = fe.reliability_table(y, p)
    assert [b["count"] for b in table["equal_count"]] == [2] * 10
    assert table["equal_count"][0]["mean_predicted"] == pytest.approx((p[0] + p[1]) / 2)
    assert table["equal_count"][0]["observed_rate"] == 0.5
    # spec section 9: only the 10 equal-count bins are declared (no fixed-width table)
    assert set(table) == {"equal_count", "equal_count_bins"} and table["equal_count_bins"] == 10
    # ties keep the given row order (callers pass rows sorted by game_id, possession_number)
    tied = fe.reliability_table([1, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0], [0.5] * 12, bins=6)["equal_count"]
    assert [b["positives"] for b in tied] == [1, 0, 0, 0, 0, 0]
    uneven = fe.reliability_table(np.zeros(23), np.linspace(0.1, 0.3, 23))["equal_count"]
    assert sorted({b["count"] for b in uneven}) == [2, 3] and sum(b["count"] for b in uneven) == 23


def test_classification_report_hand_values():
    y, p = [1, 0, 1, 0, 1], [0.9, 0.6, 0.4, 0.2, 0.7]
    report = fe.classification_report(y, p, 0.5)
    assert (report["tp"], report["fp"], report["fn"], report["tn"]) == (2, 1, 1, 1)
    assert report["precision"] == pytest.approx(2 / 3) and report["recall"] == pytest.approx(2 / 3)
    assert report["f1"] == pytest.approx(2 / 3) and report["accuracy"] == pytest.approx(3 / 5)
    assert report["confusion_matrix"] == confusion_matrix(y, np.array(p) >= 0.5).tolist() == [[1, 1], [1, 2]]
    # threshold is inclusive (p >= t); nothing predicted positive -> precision undefined
    assert fe.classification_report(y, p, 0.9)["tp"] == 1
    assert fe.classification_report(y, p, 0.95)["precision"] is None


def test_endgame_mask():
    mask = fe.endgame_mask([1, 4, 4, 5, 4], [10, 180, 181, 0, 179.9])
    assert mask.tolist() == [False, True, False, True, True]
    with pytest.raises(ValueError):
        fe.endgame_mask([4, np.nan], [10, 10])


def test_secondary_metrics_bundle():
    y, a, _, _ = _random()
    record = fe.secondary_metrics(y, a, 0.2, threshold=0.3)
    assert record["roc_auc"] == pytest.approx(fe.roc_auc(y, a))
    assert record["mcfadden"] == pytest.approx(1 - fe.mean_log_loss(y, a) / fe.base_rate_log_loss(y, 0.2))
    # No undeclared skill over the scored rows' own prevalence (the base rate is the pooled training rate; G owns the
    # training-subset base rate): review finding STAT-2 / R9.
    assert not any(k.startswith("mcfadden_") for k in record)
    assert record["classification"]["threshold"] == 0.3
    assert len(record["reliability"]["equal_count"]) == 10
    json.dumps(record)


# --- bootstrap ------------------------------------------------------------------------------------------------

def test_season_key():
    # foul_spec.SEASON_INDEX: k = 1, 2, 3 for the scored seasons; 0 for development, tuning and training seasons.
    assert (fe.season_key("2024-25"), fe.season_key("2025-26"), fe.season_key("2026-27")) == (1, 2, 3)
    assert fe.season_key("2021-22") == 0 and fe.season_key("1999-00") == 0
    for bad in ("2024-26", "24-25", "2024/25"):
        with pytest.raises(ValueError):
            fe.season_key(bad)


def test_bootstrap_weights_follow_the_declared_rng():
    weights = fe.bootstrap_weights(5, 2024, resamples=7)
    draws = np.random.default_rng([fe.SEED, 2024]).integers(5, size=(7, 5))
    expected = np.stack([np.bincount(row, minlength=5) for row in draws]).astype(float)
    assert np.array_equal(weights, expected)
    assert not np.array_equal(weights, fe.bootstrap_weights(5, 2025, resamples=7))
    for bad in (-1, True, 1.5):
        with pytest.raises(ValueError):
            fe.bootstrap_weights(5, bad)
    with pytest.raises(ValueError, match="two games"):
        fe.bootstrap_weights(1, 0)


def test_paired_bootstrap_ratio_matches_explicit_resampling():
    games = np.array(["g3", "g1", "g1", "g2", "g3", "g3"])
    diff = np.array([0.3, -1.0, 0.5, 0.2, -0.4, 0.2])
    result = fe.paired_bootstrap(diff, games, 7, resamples=50)
    unique = np.array(["g1", "g2", "g3"])  # sorted game ids define the draw columns
    sums = np.array([-0.5, 0.2, 0.1])  # no resample of three games sums to exactly 0
    counts = np.array([2.0, 1.0, 3.0])
    draws = np.random.default_rng([fe.SEED, 7]).integers(3, size=(50, 3))
    stat = sums[draws].sum(axis=1) / counts[draws].sum(axis=1)
    assert result["estimate"] == pytest.approx(diff.mean())
    assert result["interval_95"] == pytest.approx(np.quantile(stat, [0.025, 0.975]).tolist())
    assert result["interval_99_5"] == pytest.approx(np.quantile(stat, [0.0025, 0.9975]).tolist())
    le, ge = int(np.sum(stat <= 0)), int(np.sum(stat >= 0))
    assert result["p_value"] == pytest.approx(min(1, 2 * min(1 + le, 1 + ge) / 51))
    assert result["games"] == len(unique) and result["rows"] == 6 and result["season_index"] == [7]


def test_bootstrap_is_reproducible_and_row_order_free():
    y, a, b, games = _random()
    first = fe.paired_log_loss(y, a, b, games, 2021)
    assert fe.paired_log_loss(y, a, b, games, 2021) == first
    order = np.random.default_rng(0).permutation(len(y))
    shuffled = fe.paired_log_loss(y[order], a[order], b[order], games[order], 2021)
    for key in ("interval_95", "interval_99_5"):
        assert shuffled[key] == pytest.approx(first[key], abs=1e-12)
    assert fe.paired_log_loss(y, a, b, games, 2022)["interval_95"] != first["interval_95"]


def test_percentile_summary_p_value_hand_values():
    # p = min(1, 2 * min(1 + #le, 1 + #ge) / (B + 1)): never 0 (foul_spec.BOOTSTRAP_P_VALUE).
    assert fe.percentile_summary([-1, -2, 3, 0], 0.0)["p_value"] == 1.0  # 2 * min(4, 3) / 5 > 1
    assert fe.percentile_summary([-1, -2, -3, 1], 0.0)["p_value"] == pytest.approx(0.8)  # 2 * 2 / 5
    assert fe.percentile_summary([-1, -2, -3, -1], 0.0)["p_value"] == pytest.approx(0.4)  # 2 * 1 / 5
    assert fe.percentile_summary(-np.ones(2000), -1.0)["p_value"] == pytest.approx(2 / 2001)
    record = fe.percentile_summary([1.0, np.nan, 2.0], 1.5)
    assert record["undefined_resamples"] == 1 and record["interval_95"] == pytest.approx([1.025, 1.975])


def test_plan_reuse_checks_rows():
    y, a, b, games = _random()
    plan = fe.GameBootstrap(games, 2021)
    assert fe.paired_log_loss(y, a, b, games, 2021, plan=plan) == fe.paired_log_loss(y, a, b, games, 2021)
    with pytest.raises(ValueError):
        fe.paired_log_loss(y, a, b, games[::-1], 2021, plan=plan)
    with pytest.raises(ValueError):
        fe.paired_log_loss(y[:-1], a[:-1], b[:-1], None, 2021, plan=plan)


# --- AUC bootstrap and DeLong -----------------------------------------------------------------------------------

@pytest.mark.parametrize("ties", [False, True])
def test_auc_pair_matrix_gives_exact_resampled_auc(ties):
    y, a, _, games = _random(ties=ties)
    unique, codes = fe.game_index(games)
    matrix = fe.auc_pair_matrix(y, a, codes, len(unique))
    pos = np.bincount(codes, weights=y, minlength=len(unique))
    neg = np.bincount(codes, minlength=len(unique)) - pos
    assert matrix.sum() / (pos.sum() * neg.sum()) == pytest.approx(fe.roc_auc(y, a), abs=1e-14)
    weights = fe.bootstrap_weights(len(unique), 3, resamples=5)
    p = np.clip(a, 1e-6, 1 - 1e-6)
    for w in weights:
        rows = np.concatenate([np.flatnonzero(codes == g).repeat(int(k)) for g, k in enumerate(w) if k])
        explicit = roc_auc_score(y[rows], p[rows])
        assert w @ matrix @ w / ((w @ pos) * (w @ neg)) == pytest.approx(explicit, abs=1e-12)


@pytest.mark.parametrize("ties", [False, True])
def test_auc_pair_matrix_is_chunk_invariant(monkeypatch, ties):
    y, a, _, games = _random(seed=9, ties=ties)
    unique, codes = fe.game_index(games)
    whole = fe.auc_pair_matrix(y, a, codes, len(unique))
    monkeypatch.setattr(fe, "AUC_CHUNK_CELLS", 3 * len(unique))  # three positives per chunk
    assert np.array_equal(fe.auc_pair_matrix(y, a, codes, len(unique)), whole)
    p = np.clip(a, 1e-6, 1 - 1e-6)
    slow = np.zeros_like(whole)
    for i in np.flatnonzero(y == 1):
        for j in np.flatnonzero(y == 0):
            slow[codes[i], codes[j]] += (p[i] > p[j]) + 0.5 * (p[i] == p[j])
    assert np.array_equal(whole, slow)


def test_paired_auc_bootstrap_contract():
    y, a, b, games = _random(n=900, games=60)
    result = fe.paired_auc_bootstrap(y, a, b, games, 2021, resamples=300)
    assert result["auc_model"] == pytest.approx(fe.roc_auc(y, a))
    assert result["auc_reference"] == pytest.approx(fe.roc_auc(y, b))
    assert result["estimate"] == pytest.approx(result["auc_model"] - result["auc_reference"])
    assert result["interval_95"][0] < result["estimate"] < result["interval_95"][1]
    assert result == fe.paired_auc_bootstrap(y, a, b, games, 2021, resamples=300)
    same = fe.paired_auc_bootstrap(y, a, a, games, 2021, resamples=50)
    assert same["estimate"] == 0 and same["interval_95"] == [0.0, 0.0] and same["p_value"] == 1.0


def _slow_delong(y, a, b):
    pos, neg = np.flatnonzero(y == 1), np.flatnonzero(y == 0)
    m, n = len(pos), len(neg)
    v10, v01, aucs = [], [], []
    for p in (a, b):
        psi = (p[pos][:, None] > p[neg][None, :]) + 0.5 * (p[pos][:, None] == p[neg][None, :])
        aucs.append(psi.mean())
        v10.append(psi.mean(axis=1))
        v01.append(psi.mean(axis=0))
    s10, s01 = np.cov(np.vstack(v10)), np.cov(np.vstack(v01))
    var = (s10[0, 0] + s10[1, 1] - 2 * s10[0, 1]) / m + (s01[0, 0] + s01[1, 1] - 2 * s01[0, 1]) / n
    return aucs[0] - aucs[1], math.sqrt(var)


@pytest.mark.parametrize("ties", [False, True])
def test_delong_matches_pairwise_definition(ties):
    y, a, b, _ = _random(n=300, ties=ties)
    result = fe.delong_test(y, a, b)
    delta, se = _slow_delong(y, np.clip(a, 1e-6, 1 - 1e-6), np.clip(b, 1e-6, 1 - 1e-6))
    assert result["delta"] == pytest.approx(delta, abs=1e-12)
    assert result["se"] == pytest.approx(se, rel=1e-9)
    assert result["p_value"] == pytest.approx(math.erfc(abs(delta / se) / math.sqrt(2)), rel=1e-9)
    assert fe.delong_test(y, a, a)["p_value"] == 1.0


# --- Holm ---------------------------------------------------------------------------------------------------------

def test_holm_known_example_and_statsmodels():
    assert fe.holm([0.01, 0.04, 0.03, 0.005]).tolist() == pytest.approx([0.03, 0.06, 0.06, 0.02])
    p = np.random.default_rng(5).random(11) ** 3
    assert fe.holm(p) == pytest.approx(multipletests(p, method="holm")[1])
    assert fe.holm([0.5, 0.9]).tolist() == [1.0, 1.0]
    with pytest.raises(ValueError):
        fe.holm([0.1, 1.2])


# --- the bar ------------------------------------------------------------------------------------------------------

def _expected_category(s1, p1, s2, p2):
    if s1 and s2:
        return "useful" if p1 and p2 else "real_but_below_bar"
    if not s1 and not s2:
        return "unsupported"
    return "inconclusive"


@pytest.mark.parametrize("s1,p1,s2,p2", list(itertools.product([True, False], repeat=4)))
def test_decide_all_sixteen_combinations(s1, p1, s2, p2):
    results = {"2024-25": {"statistical": s1, "practical": p1}, "2025-26": {"statistical": s2, "practical": p2}}
    category = fe.decide(results)
    assert category == _expected_category(s1, p1, s2, p2)
    assert category == foul_spec.decision_category(results)


def test_decide_table_counts_and_fail_closed():
    counts = {c: 0 for c in fe.CATEGORIES}
    for s1, p1, s2, p2 in itertools.product([True, False], repeat=4):
        counts[fe.decide({"2024-25": {"statistical": s1, "practical": p1},
                          "2025-26": {"statistical": s2, "practical": p2}})] += 1
    assert counts == {"useful": 1, "real_but_below_bar": 3, "unsupported": 4, "inconclusive": 8}
    with pytest.raises(foul_spec.SpecError):
        fe.decide({"2024-25": {"statistical": True, "practical": True}})
    with pytest.raises(TypeError):
        fe.decide([{"statistical": True, "practical": True}, {"statistical": True, "practical": True}])
    with pytest.raises(TypeError):
        fe.decide({"2024-25": {"statistical": 1, "practical": True}, "2025-26": {"statistical": True, "practical": True}})
    with pytest.raises(KeyError):
        fe.decide({"2024-25": {"statistical": True}, "2025-26": {"statistical": True, "practical": True}})
    # a withheld comparison makes the decision 'withheld' (not a category)
    assert fe.decide({"2024-25": {"withheld": "reference nonconvergence"},
                      "2025-26": {"statistical": True, "practical": True}}) == fe.WITHHELD


def test_bar_test_values_and_flags():
    y, a, b, games = _random(n=3000, games=120)
    rate = 0.2
    result = fe.bar_test(y, a, b, games, rate, 2024, resamples=400)
    assert result["ll_model"] == pytest.approx(fe.mean_log_loss(y, a))
    assert result["ll_base"] == pytest.approx(fe.base_rate_log_loss(y, rate))
    assert result["skill"] == pytest.approx(fe.mcfadden(result["ll_model"], result["ll_base"]))
    assert result["delta_mean_log_loss"] == pytest.approx(fe.mean_log_loss(y, a) - fe.mean_log_loss(y, b))
    paired = fe.paired_log_loss(y, a, b, games, 2024, resamples=400)
    assert result["delta_interval_95"] == paired["interval_95"] and result["p_value"] == paired["p_value"]
    assert result["statistical"] is (result["delta_interval_95"][1] < 0)
    assert result["practical"] is (result["skill"] >= fe.PRACTICAL_SKILL)
    assert result["skill_interval_95"][0] < result["skill"] < result["skill_interval_95"][1]
    assert result["statistical"] and result["season_index"] == [2024]
    # identical predictions: interval [0, 0] is not entirely below 0
    tie = fe.bar_test(y, a, a, games, rate, 2024, resamples=100)
    assert tie["delta_interval_95"] == [0.0, 0.0] and tie["statistical"] is False and tie["p_value"] == 1.0
    # a worse model fails the statistical condition
    assert fe.bar_test(y, b, a, games, rate, 2024, resamples=100)["statistical"] is False
    category = fe.decide({"2024-25": result, "2025-26": tie})
    assert category == "inconclusive"


def test_practical_threshold_is_inclusive(monkeypatch):
    y, a, b, games = _random(n=3000, games=120)
    skill = fe.bar_test(y, a, b, games, 0.2, 0, resamples=20)["skill"]
    monkeypatch.setattr(foul_spec, "SKILL_THRESHOLD", skill)
    assert fe.bar_test(y, a, b, games, 0.2, 0, resamples=20)["practical"] is True
    monkeypatch.setattr(foul_spec, "SKILL_THRESHOLD", float(np.nextafter(skill, np.inf)))
    assert fe.bar_test(y, a, b, games, 0.2, 0, resamples=20)["practical"] is False


# --- CLI ----------------------------------------------------------------------------------------------------------

@pytest.fixture
def unguard():
    was = foul_guard.is_installed()
    yield
    if not was:
        foul_guard.uninstall()


def test_cli_bench_runs(capsys, unguard):
    assert fe.main(["bench", "--rows", "4000", "--games", "80"]) == 0
    out = json.loads(capsys.readouterr().out)
    assert out["synthetic"] is True and out["games"] == 80
    assert set(out["timings"]) >= {"bar_test_seconds", "paired_auc_bootstrap_seconds", "delong_seconds"}


def _write_predictions(tmp_path, seasons):
    rows = []
    for k, season in enumerate(seasons):
        y, a, b, games = _random(seed=20 + k, n=800, games=30)
        rows.append(pd.DataFrame({"game_id": [f"{k}{g}" for g in games], "possession_number": np.arange(800),
                                  "season": season, "p_model": a, "p_reference": b, "y_any": y,
                                  "period": np.where(np.arange(800) % 5 == 0, 4, 2),
                                  "clock": np.arange(800) % 300}))
    frame = pd.concat(rows, ignore_index=True)
    path = tmp_path / "pred.pkl"
    frame.drop(columns=["y_any"]).to_pickle(path)
    return frame, path


def test_cli_evaluate_development_seasons(tmp_path, capsys, unguard):
    from whistle_research import foul_lock

    frame, path = _write_predictions(tmp_path, ["2020-21", "2021-22"])
    foul_lock.write_targets(frame[["game_id", "possession_number", "season", "y_any"]], tmp_path / "t")
    out = tmp_path / "out"
    assert fe.main(["evaluate", "--predictions", str(path), "--targets", str(tmp_path / "t"),
                    "--base-rate", "0.2", "--output", str(out), "--threshold", "0.3"]) == 0
    report = json.loads((out / "eval.json").read_text())
    receipt = json.loads((out / "receipt.json").read_text())
    part = frame[frame["season"] == "2021-22"]
    bar = report["results"]["2021-22"]["bar_rule_values"]
    assert bar["skill"] == pytest.approx(1 - fe.mean_log_loss(part["y_any"], part["p_model"])
                                         / fe.base_rate_log_loss(part["y_any"], 0.2))
    assert bar["season_index"] == [0] and "endgame" in report["results"]["2021-22"]
    assert receipt["target_access"][-1]["seasons"] == ["2020-21", "2021-22"]
    with pytest.raises(FileExistsError):
        fe.main(["evaluate", "--predictions", str(path), "--targets", str(tmp_path / "t"),
                 "--base-rate", "0.2", "--output", str(out)])


def test_cli_evaluate_refuses_test_seasons(tmp_path, unguard):
    _, path = _write_predictions(tmp_path, ["2021-22", "2024-25"])
    with pytest.raises(ValueError, match="Stage 5 runner"):
        fe.main(["evaluate", "--predictions", str(path), "--targets", str(tmp_path / "missing"),
                 "--base-rate", "0.2", "--output", str(tmp_path / "out")])
    assert not (tmp_path / "out").exists()


def test_subset_and_training_streams_follow_the_spec():
    assert fe.subset_stream(2, "playoffs") == (2, 1008)  # analysis O: [SEED, 2, 1008]
    assert fe.subset_stream(1, "endgame") == (1, 1000) and fe.training_season_stream(3) == (0, 1103)
    plan = fe.GameBootstrap(np.array(["a", "b", "c"]), fe.subset_stream(1, "other"), resamples=4)
    draws = np.random.default_rng([fe.SEED, 1, 1001]).integers(3, size=(4, 3))
    assert np.array_equal(plan.weights, np.stack([np.bincount(r, minlength=3) for r in draws]).astype(float))
    with pytest.raises(ValueError):
        fe.subset_stream(1, "undeclared")
