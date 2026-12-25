"""Invented branches only. No experiment artifacts or estimators."""

import copy
import socket

import pytest
from scripts import router_ablation as router


@pytest.fixture(autouse=True)
def no_http_or_models(monkeypatch):
    def denied(*a, **kw):
        pytest.fail("network or training")

    monkeypatch.setattr(socket.socket, "connect", denied)
    monkeypatch.setattr(router.e7, "predict", denied)


def sample():
    rows = {}
    for i in range(15):
        left = i % 3 == 0
        right = i % 3 == 1
        rows[str(i)] = {
            "text": f"Source topic {i}",
            "dense": {"em": int(left), "f1": float(left), "llm": 1, "bge": 3},
            "hippo": {"em": int(right), "f1": float(right), "llm": 5, "bge": 9},
        }
    folds = [list(rows)[i : i + 3] for i in range(0, 15, 3)]
    return rows, folds


@pytest.fixture
def fake(monkeypatch):
    calls = []

    def synthetic(path, train, texts, specs):
        assert not train.keys() & texts.keys()
        assert all(set(r) == {"text", "targets"} for r in train.values())
        assert all(isinstance(v, str) for v in texts.values())
        calls.append((list(train), list(texts)))
        models = {}
        for k, grid in specs.items():
            models[k] = {
                str(v): {
                    "scores": {
                        q: float(int(t.split()[-1]) % 3 == 1) for q, t in texts.items()
                    },
                    "parameters": {"constant": 0},
                }
                for v in grid
            }
        return {"models": models, "transform": {}}

    monkeypatch.setattr(router.e7, "checkpoint", synthetic)
    return calls


def test_composition_and_signed_targets():
    rows, _ = sample()
    a, b, c = (router.subset(rows, m) for m in router.ARM)
    assert len(a) == 15 and b.keys() == c.keys() and len(c) == 10
    assert a["2"]["targets"]["C_Ridge"] == 0
    assert b["0"]["targets"]["C_Ridge"] == -1
    assert b["1"]["targets"]["C_Ridge"] == 1
    for q, r in c.items():
        assert (
            r["targets"]["A_logit"]
            == 1 - rows[q]["dense"]["em"]
            == rows[q]["hippo"]["em"]
        )


def test_nested_full_validation_and_held_costs(tmp_path, fake):
    rows, folds = sample()
    cached = {
        q: {"fold": j, router.BASE: {"graph": False}}
        for j, g in enumerate(folds)
        for q in g
    }
    before = router.nested(rows, folds, cached, tmp_path / "first")
    assert len(fake) == 50
    for arm in (router.SUBSET, router.EA):
        assert len(before[0][arm]["decisions"]) == 3
        assert before[0][arm]["available_by_fold"] == [6] * 4
        assert before[0][arm]["eligible"] == 8
    assert router.score_block(rows, before)[router.EA]["n"] == 15
    changed = copy.deepcopy(rows)
    for q in folds[0]:
        for method in ("dense", "hippo"):
            changed[q][method].update(em=0, f1=0.15, llm=700)
    after = router.nested(changed, folds, cached, tmp_path / "second")
    assert before[0] == after[0]
    assert not set(folds[0]) & set().union(*(t for t, _ in fake[:10]))


def test_frozen_source_both_directions(tmp_path, fake):
    rows, folds = sample()
    texts = {"other": "SOURCE TOPIC 0", "novel": "Target topic 8"}
    result = router.prepare_direction(rows, folds, texts, tmp_path / "direct")
    assert all("0" not in t for t, _ in fake)
    for arm, quality in result.items():
        assert quality["decisions"].keys() == texts.keys()
        model = router.e7.cost.read_json(tmp_path / "direct" / arm / "frozen.json")
        assert router.e7.sha(model) == quality["frozen"]
        assert quality["threshold"] == model["selection"]["threshold"]
        assert quality["decisions"]["novel"]["graph"] == router.e7.gate(
            0, quality["threshold"]
        )
    other = router.prepare_direction(
        rows, folds, dict(reversed(list(texts.items()))), tmp_path / "permuted"
    )
    assert result == other
    assert not router.route({"tie": 0.25}, 0.25)["tie"]["graph"]


def test_unavailable_even_one_empty_inner_fold(tmp_path, fake):
    rows, folds = sample()
    for q, r in rows.items():
        if q not in folds[0]:
            r["hippo"]["em"] = r["dense"]["em"]
    result = router.fit_source(rows, folds, router.EA, {"new": "Other 4"}, tmp_path)
    assert result["status"] == "unavailable" and not fake
    assert router.score_block(rows, [{arm: result for arm in router.ARM}])[
        router.SUBSET
    ] == {"status": "unavailable"}


def test_counterfactuals_and_real_cost():
    rows, _ = sample()
    decisions = {q: {"graph": r["hippo"]["em"] == 1} for q, r in rows.items()}
    report = router.paired(sorted(rows), rows, decisions)
    assert report["policy"]["llm"] == pytest.approx(7 / 3)
    assert report["policy"]["bge"] == 5
    assert report["random_at_cost"] == pytest.approx(1 / 3)
    assert report["G"] == pytest.approx(1 / 3)
    rows["1"]["hippo"]["llm"] = None
    assert router.paired(list(rows), rows, decisions)["budget"] == "unknown"
    with pytest.raises(ValueError):
        router.paired(list(rows) + ["1"], rows, decisions)


def test_overrun_no_second_routing_and_unmatched_price():
    rows, _ = sample()
    for q, r in rows.items():
        r["hippo"]["llm"] = 0 if int(q) % 3 else 3
    decisions = {q: {"graph": int(q) % 3 == 0} for q in rows}
    result = router.paired(list(rows), rows, decisions)
    assert result["budget"] == "over" and result["G"] is None
    assert result["policy"]["llm"] == pytest.approx(5 / 3)
    assert result["share"] == pytest.approx(1 / 3)
    for q, r in rows.items():
        r["hippo"]["llm"] = 1
    assert router.paired(list(rows), rows, decisions)["price_share"] == 0.5


def test_source_tuning_infeasible_or_tie():
    rows, _ = sample()
    scores = {str(k): dict.fromkeys(rows, 0.0) for k in (10, 1, 0.1)}
    assert router.e7.tune(rows, scores)["choice"]["threshold"] == "dense"
    for r in rows.values():
        r["dense"]["llm"] = 10
    result = router.e7.tune(rows, scores)
    assert not result["attainable"] and result["choice"]["threshold"] == "dense"


def test_split_and_lock_rejected(tmp_path):
    rows, folds = sample()
    rows["0"]["text"] = rows["4"]["text"].upper()
    with pytest.raises(ValueError, match="duplicate"):
        router.groups_ok(rows, folds)
    with pytest.raises(ValueError, match="partition"):
        router.groups_ok(rows, folds * 2)
    with pytest.raises(ValueError, match="summary drift"):
        router.preflight(tmp_path, {"summary": "invalid"})


def test_two_phase_join_and_paired_interval(tmp_path, fake):
    rows, folds = sample()
    subject = {
        q: dict(v, text=v["text"].replace("Source", "Sink")) for q, v in rows.items()
    }
    texts = {q: r["text"] for q, r in subject.items()}
    remap = {str(100 + int(q)): v for q, v in texts.items()}
    target = {str(100 + int(q)): r for q, r in subject.items()}
    with pytest.raises(FileNotFoundError):
        router.report_transfer(tmp_path, "not-yet", {})
    sealed = router.prepare_direction(rows, folds, remap, tmp_path)
    pin = router.e7.sha(sealed)
    result = router.report_transfer(tmp_path, pin, target)
    assert all(r["n"] == 15 for r in result.values())
    assert all(r["threshold"] == sealed[k]["threshold"] for k, r in result.items())
    with pytest.raises(ValueError, match="snapshot"):
        router.report_transfer(tmp_path, "bad", target)
    target["100"]["text"] = "new"
    with pytest.raises(ValueError, match="text changed"):
        router.report_transfer(tmp_path, pin, target)
    for row in rows.values():
        for method in ("dense", "hippo"):
            row[method]["recall"] = 1.0
    choices = {q: {"graph": int(q) % 2 == 0} for q in rows}
    methods = dict.fromkeys(router.ARM, choices)
    ci = router.intervals(rows, methods, folds, 70)
    assert ci[router.EA + "-" + router.SUBSET]["f1"]["ci95"] == [0, 0]
    with pytest.raises(ValueError, match="partition"):
        router.intervals(rows, methods, folds[:3], 50)


def test_held_out_label_changes_never_change_frozen_route(tmp_path, fake):
    rows, folds = sample()
    texts = {"q": "receiving side 3"}
    policy = router.prepare_direction(rows, folds, texts, tmp_path)
    decisions = policy[router.BASE]["decisions"]
    rows["0"]["hippo"]["llm"] = 99999
    with pytest.raises(ValueError, match="checkpoint"):
        router.prepare_direction(rows, folds, texts, tmp_path)
    assert (
        router.e7.cost.read_json(tmp_path / router.BASE / "decisions.json") == decisions
    )


def test_no_bypass_snapshot(tmp_path, monkeypatch):
    monkeypatch.setattr(
        router, "prepare_direction", lambda *args: pytest.fail("no experiment")
    )
    with pytest.raises(SystemExit):
        router.main(["--snapshot", str(tmp_path), "--fit"])
    with pytest.raises(SystemExit):
        router.main(["--snapshot", str(tmp_path), "--transfer"])
    with pytest.raises(ValueError, match="non-finite"):
        router.route({"1": float("nan")}, "dense")


def test_empty_source_fold_not_resampled(tmp_path, fake):
    rows, folds = sample()
    texts = {"copy" + q: rows[q]["text"] for q in folds[0]}
    policies = router.prepare_direction(rows, folds, texts, tmp_path)
    assert not fake
    assert all(model["status"] == "unavailable" for model in policies.values())


def test_unavailable_when_price_unknown():
    rows, _ = sample()
    for v in rows.values():
        v["hippo"]["llm"] = None
    report = router.paired(list(rows), rows, dict.fromkeys(rows, {"graph": False}))
    assert report["budget"] == "unknown" and report["policy"]["llm"] == 1
    assert report["G"] is None and report["random_at_cost"] is None
    with pytest.raises(ValueError, match="boolean"):
        router.paired(list(rows), rows, dict.fromkeys(rows, {"graph": 1}))


def test_saved_final_settings_are_locked():
    cfg = router.e7.cost.read_json(router.SUMMARY / "e7-ablation-plan.json")
    assert cfg["transfer"] == "pending"
    assert cfg["main"] == router.BASE
    assert cfg["code"]["router_ablation.py"] == router.text_sha(router.HERE)
    assert cfg["summary"] == router.text_sha(router.SUMMARY / "e7-targets.json")
    assert router.summary(cfg) == (router.SUMMARY / "e7-transfer.md").read_text(
        encoding="utf8"
    )
