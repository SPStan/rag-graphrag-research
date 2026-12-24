from types import SimpleNamespace

import pytest

from scripts import e6_cascade as e6
from scripts.routing_cost import Cost, Outcome, Pair, Tokens, evaluate


def pair(dense=1, hippo=4, quality=1):
    return Pair(
        Outcome(0, 0, Cost(Tokens(dense))), Outcome(1, quality, Cost(Tokens(hippo)))
    )


def test_thresholds_and_missing_signals():
    signals = {"a": -0.8, "b": -0.5, "c": -0.5, "d": None}
    cuts = e6.thresholds(signals)
    assert cuts[0] == -0.8 and cuts[50] == cuts[100] == -0.5
    assert e6.decisions(signals, -0.5) == set()
    assert e6.decisions(signals, -0.8) == {"b", "c"}
    assert e6.decisions(signals, "all") == set(signals)
    assert (
        e6.saved_signal({"retrieval": {"scores": [-0.1, -0.2, -0.4, -0.6, -0.8]}})
        == 0.1
    )
    assert e6.saved_signal({"retrieval": {}}) is None


def test_crossfit_only_uses_training_outcomes():
    ids = list("abcdefghij")
    pairs = {qid: pair() for qid in ids}
    folds = [ids[i : i + 2] for i in range(0, 10, 2)]
    signals = {qid: idx / 10 for idx, qid in enumerate(ids)}
    _, _, curve, before = e6.crossfit(pairs, signals, folds)
    _, _, _, after = e6.crossfit(
        {**pairs, "a": pair(dense=100, quality=0)}, signals, folds
    )
    assert before[0] == after[0] and before[0]["train_n"] == 8
    assert curve["none"] == set()
    assert curve["all"] == pairs.keys()
    all_graph = evaluate(pairs, curve["all"], mode="cascade")
    assert all_graph.f1 == 1 and all_graph.query.llm.value == 5
    with pytest.raises(ValueError, match="coverage"):
        e6.crossfit(pairs, signals, folds + [folds[0]])


def test_tie_uses_dense_and_unreachable_budget_is_disclosed():
    signals = {"a": 1, "b": 0}
    assert e6.fit({"a": pair(quality=0), "b": pair(quality=0)}, signals) == (
        "none",
        True,
    )
    assert e6.fit({"a": pair(dense=3), "b": pair(dense=3)}, signals) == ("none", False)
    assert e6.fit({"a": pair(), "b": pair()}, {"a": None, "b": None}) == ("none", True)


def test_folds_group_normalized_duplicates():
    rows = {"a": " Ａ B ", "b": "a   b", "c": "another"}
    folds = e6.frozen_folds(rows)
    assert any({"a", "b"} <= set(fold) for fold in folds)
    assert folds == e6.frozen_folds(dict(reversed(list(rows.items()))))


def test_ner_routes_only_from_entity_count():
    calls = []

    def recognize(text):
        calls.append(text)
        return text.split()

    assert e6.ner_choices({"1": "", "2": "One", "3": "One Two"}, recognize) == {"3"}
    assert calls == ["", "One", "One Two"]
    with pytest.raises(ValueError, match="3.8.0"):
        e6.spacy_entities(
            SimpleNamespace(meta={"name": "core_web_sm", "version": "3.7.0"})
        )
