from deeptutor.learning.bkt import BKTParameters
from deeptutor.learning.personal_training import fit_rows, score


def test_insufficient_records_do_not_fit():
    assert fit_rows([])["status"] == "insufficient_data"


def test_holdout_uses_only_suffix_for_metrics():
    result = score([[0] * 8 + [1] * 2], BKTParameters())
    assert result["n"] == 2
    assert result["log_loss"] > 0
    assert 0 <= result["brier"] <= 1


def test_fit_is_finite_and_does_not_claim_activation():
    import math

    rows = [
        dict(sequence_id=str(s), timestamp=i, observation_id=f"{s}-{i}", correct=int(i > 8))
        for s in range(3)
        for i in range(25)
    ]
    result = fit_rows(rows)
    assert result["status"] in {"validated_candidate", "rejected"}
    assert result["validation_metrics"]["n"] == 15
    assert math.isfinite(result["validation_metrics"]["log_loss"])
    assert "activated" not in result


def test_unconfigured_personal_model_keeps_default_diagnosis(tmp_path, monkeypatch):
    from deeptutor.learning.personal_training import active_parameters

    monkeypatch.setattr("deeptutor.runtime.home.get_runtime_home", lambda: tmp_path)
    assert active_parameters(object(), "p", "k", "scope") is None


def test_new_sparse_skill_does_not_block_two_mature_sequences():
    rows = [
        dict(sequence_id=str(s), timestamp=i, observation_id=f"{s}-{i}", correct=int(i > 8))
        for s in range(2)
        for i in range(30)
    ]
    rows.append(dict(sequence_id="new", timestamp=0, observation_id="new-0", correct=1))
    result = fit_rows(rows)
    assert result["status"] in {"validated_candidate", "rejected"}
    assert result["n"] == 60 and result["sequences"] == 2
    assert result["readiness"]["sparse_rows"] == 1
    assert result["validation_metrics"]["n"] == 12


def test_correct_only_data_does_not_train_even_when_n_is_large():
    rows = [
        dict(sequence_id=str(s), timestamp=i, observation_id=f"{s}-{i}", correct=1)
        for s in range(2)
        for i in range(30)
    ]
    assert fit_rows(rows)["status"] == "insufficient_data"


def test_sparse_rows_cannot_be_counted_towards_fifty():
    rows = [
        dict(sequence_id=str(s), timestamp=i, observation_id=f"{s}-{i}", correct=i % 2)
        for s in range(2)
        for i in range(20)
    ]
    rows += [
        dict(
            sequence_id="sparse" + str(i),
            timestamp=0,
            observation_id="sparse" + str(i),
            correct=i % 2,
        )
        for i in range(20)
    ]
    result = fit_rows(rows)
    assert result["status"] == "insufficient_data" and result["n"] == 40
    assert result["readiness"]["total_rows"] == 60


def test_duplicate_observation_is_not_independent_training_data():
    import pytest

    row = dict(sequence_id="s", timestamp=1, observation_id="same", correct=1)
    with pytest.raises(ValueError, match="重复"):
        fit_rows([row, row])


def test_only_prefix_labels_decide_whether_fitting_is_possible():
    rows = [
        dict(sequence_id=str(s), timestamp=i, observation_id=f"{s}-{i}", correct=int(i < 20))
        for s in range(2)
        for i in range(25)
    ]
    result = fit_rows(rows)
    assert result["status"] == "insufficient_data"
    assert result["readiness"]["fit_rows"] == 40
    assert result["readiness"]["holdout_rows"] == 10
    assert result["readiness"]["fit_incorrect"] == 0
    assert "validation_metrics" not in result


def test_holdout_cannot_change_fitted_parameters():
    rows = [
        dict(sequence_id=str(s), timestamp=i, observation_id=f"{s}-{i}", correct=int(i > 8))
        for s in range(2)
        for i in range(25)
    ]
    before = fit_rows(rows)
    after = fit_rows([dict(r, correct=0) if r["timestamp"] >= 20 else r for r in rows])
    assert before["parameters"] == after["parameters"]
    assert before["validation_metrics"] != after["validation_metrics"]
