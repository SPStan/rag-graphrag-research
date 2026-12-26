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
        q: {"fold": j, router.BASE: {"score": 0.0, "graph": False}}
        for j, g in enumerate(folds)
        for q in g
    }
    selections = [
        {
            "choice": {
                "reg": str([1, 0.1, 10, 1, 10][i]),
                "threshold": "dense" if i == 3 else i / 10,
            },
            "attainable": i != 3,
        }
        for i in range(5)
    ]
    before = router.nested(
        rows, folds, cached, tmp_path / "first", selections=selections
    )
    records = router.e7.cost.read_json(tmp_path / "first/thresholds.json")
    baseline = [r for r in records if r["method"] == router.BASE]
    assert len(baseline) == 5
    for i, ref in enumerate(selections):
        for src in [before[i][router.BASE], baseline[i]]:
            assert src["reg"] == ref["choice"]["reg"]
            assert src["threshold"] == ref["choice"]["threshold"]
            assert src["attainable"] is ref["attainable"]
        assert baseline[i]["feasible"] is ref["attainable"]
    bad = copy.deepcopy(selections)
    bad[0]["choice"]["threshold"] = "hippo"
    with pytest.raises(ValueError, match="old route"):
        router.nested(rows, folds, cached, tmp_path / "bad", selections=bad)
    assert len(fake) == 50
    assert before[0][router.BASE]["available_by_fold"] == [9] * 4
    for arm in (router.SUBSET, router.EA):
        assert len(before[0][arm]["decisions"]) == 3
        assert before[0][arm]["available_by_fold"] == [6] * 4
        assert before[0][arm]["eligible"] == 8
    assert router.score_block(rows, before)[router.EA]["n"] == 15
    changed = copy.deepcopy(rows)
    for q in folds[0]:
        for method in ("dense", "hippo"):
            changed[q][method].update(em=0, f1=0.15, llm=700)
    after = router.nested(
        changed, folds, cached, tmp_path / "second", selections=selections
    )
    assert before[0] == after[0]
    assert not set(folds[0]) & set().union(*(t for t, _ in fake[:10]))


def test_frozen_source_both_directions(tmp_path, fake):
    rows, folds = sample()
    texts = {"other": "SOURCE TOPIC 0", "novel": "Target topic 8"}
    result = router.prepare_direction(
        rows, folds, texts, tmp_path / "direct", pairs_sha256="f" * 64
    )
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
        rows,
        folds,
        dict(reversed(list(texts.items()))),
        tmp_path / "permuted",
        pairs_sha256="f" * 64,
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
    sealed = router.prepare_direction(
        rows, folds, remap, tmp_path, pairs_sha256=router.e7.sha(target)
    )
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
    policy = router.prepare_direction(
        rows, folds, texts, tmp_path, pairs_sha256="f" * 64
    )
    decisions = policy[router.BASE]["decisions"]
    rows["0"]["hippo"]["llm"] = 99999
    with pytest.raises(ValueError, match="checkpoint"):
        router.prepare_direction(rows, folds, texts, tmp_path, pairs_sha256="f" * 64)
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
    policies = router.prepare_direction(
        rows, folds, texts, tmp_path, pairs_sha256="f" * 64
    )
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
    assert cfg["transfer"] == "source-locked"
    assert cfg["main"] == router.BASE
    assert cfg["code"]["router_ablation.py"] == router.text_sha(router.HERE)
    assert cfg["summary"] == router.text_sha(router.SUMMARY / "e7-targets.json")
    assert router.summary(cfg) == (router.SUMMARY / "e7-transfer.md").read_text(
        encoding="utf8"
    )


@pytest.mark.parametrize(
    ("branch", "name", "value"),
    [
        ("dense", "f1", 0.38),
        ("hippo", "em", 1),
        ("hippo", "llm", 123),
        ("dense", "llm", None),
        ("dense", "bge", 31),
        ("hippo", "usage", {"reader": {"prompt_tokens": 81}}),
        ("hippo", "run_id", "different-run"),
        ("dense", "status", "attempted_failed"),
        ("dense", "recall", 0.4),
    ],
)
def test_reject_metric_or_cost_swap_even_with_unchanged_question_and_ids(
    tmp_path, fake, branch, name, value
):
    source, blocks = sample()
    receiver = {
        "recv-" + q: dict(r, text="Receiving synthetic " + q)
        for q, r in copy.deepcopy(source).items()
    }
    texts = {q: r["text"] for q, r in receiver.items()}
    decisions = router.prepare_direction(
        source, blocks, texts, tmp_path, pairs_sha256=router.e7.sha(receiver)
    )
    pin = router.e7.sha(decisions)
    before = copy.deepcopy(decisions)
    changed = copy.deepcopy(receiver)
    changed["recv-0"][branch][name] = value
    assert texts == {q: r["text"] for q, r in changed.items()}
    with pytest.raises(ValueError, match="target snapshot"):
        router.report_transfer(tmp_path, pin, changed)
    assert router.read_sealed(tmp_path, pin) == before
    assert router.report_transfer(tmp_path, pin, receiver)[router.BASE]["n"] == len(
        receiver
    )


@pytest.mark.parametrize("kind", ["rename", "delete", "extra", "shuffle"])
def test_pin_covers_whole_id_binding(tmp_path, fake, kind):
    source, groups = sample()
    receiver = {"receiving-" + q: dict(r, text="Test " + q) for q, r in source.items()}
    expect = router.e7.sha(receiver)
    decisions = router.prepare_direction(
        source,
        groups,
        {q: r["text"] for q, r in receiver.items()},
        tmp_path,
        pairs_sha256=expect,
    )
    pin = router.e7.sha(decisions)
    if kind == "shuffle":
        reverse = dict(reversed(list(receiver.items())))
        assert router.report_transfer(
            tmp_path, pin, receiver
        ) == router.report_transfer(tmp_path, pin, reverse)
        return
    if kind == "delete":
        receiver.pop("receiving-3")
    if kind == "rename":
        receiver["new"] = receiver.pop("receiving-3")
    if kind == "extra":
        receiver["extra"] = receiver["receiving-1"]
    with pytest.raises(ValueError, match="text changed"):
        router.report_transfer(tmp_path, pin, receiver)


def test_source_only_change_of_receiver_budget(tmp_path, fake):
    source, groups = sample()
    receiver = {
        "recv-" + q: dict(r, text="Receiving entity " + q)
        for q, r in copy.deepcopy(source).items()
    }
    texts = {q: r["text"] for q, r in receiver.items()}
    first = router.prepare_direction(
        source, groups, texts, tmp_path / "lo", pairs_sha256=router.e7.sha(receiver)
    )
    for r in receiver.values():
        r["dense"]["llm"] = 9999
        r["hippo"]["f1"] = 0
    second = router.prepare_direction(
        source, groups, texts, tmp_path / "hi", pairs_sha256=router.e7.sha(receiver)
    )
    results = router.report_transfer(tmp_path / "hi", router.e7.sha(second), receiver)
    for m in router.ARM:
        assert first[m]["decisions"] == second[m]["decisions"]
        assert first[m]["frozen"] == second[m]["frozen"]
        assert first[m]["threshold"] == second[m]["threshold"]
        assert results[m]["budget"] == "over" and results[m]["n"] == len(receiver)
        assert results[m]["policy"]["llm"] > results[m]["budget_llm"]


def test_choice_requires_full_parameters():
    sealed = {
        "status": "sealed",
        "threshold": 0.1,
        "decisions": {"0": {"score": 0.1, "graph": False}},
    }
    with pytest.raises(ValueError, match="missing choice"):
        router.save_selection_table(None, [["0"]], [dict.fromkeys(router.ARM, sealed)])


def test_legitimate_binary_control_constant_and_ties():
    rows, _ = sample()
    for r in rows.values():
        r["hippo"].update(em=1, f1=1)
        r["dense"].update(em=0, f1=0)
    data = router.subset(rows, router.EA)
    assert all(r["targets"]["A_logit"] == 1 for r in data.values())
    assert not router.route({"q": 1.0}, 1.0)["q"]["graph"]


def test_synthetic_table_composition_and_fold_denominators(tmp_path, fake):
    from scripts import e7_ablation_study as study

    rows, folds = sample()
    for row in rows.values():
        for method in ("hippo", "dense"):
            row[method]["recall"] = row[method]["em"]
    texts = {"blind-" + q: r["text"].replace("Source", "Held") for q, r in rows.items()}
    receiver = {
        "blind-" + q: dict(r, text=texts["blind-" + q]) for q, r in rows.items()
    }
    locked = router.prepare_direction(
        rows, folds, texts, tmp_path, pairs_sha256=router.e7.sha(receiver)
    )
    pin = router.e7.sha(locked)
    table = study.join_direction(tmp_path, pin, receiver, [[q] for q in receiver], 50)
    assert set(table["point"]) == set(router.ARM)
    assert all(table["point"][a]["n"] == 15 for a in router.ARM)
    assert len(table["paired"]) == 3
    assert len(table["intervals"]["support"]) == 6
    for arm in router.ARM:
        assert table["settings"][arm]["threshold"] == locked[arm]["threshold"]
        assert (
            table["intervals"]["questions"][arm]["f1"]["ci95"]
            == table["intervals"]["support"][arm]["f1"]["ci95"]
        )
    text = study.report("Synthetic", {"X": table})
    assert all(key in text for key in router.ARM)
    assert "over" not in text
    assert not any(q in text for q in texts)


def test_policy_seal_cannot_be_rebound(tmp_path, fake):
    source, groups = sample()
    receiver = {"q": {**source["0"], "text": "Test entity 1"}}
    texts = {"q": receiver["q"]["text"]}
    routes = router.prepare_direction(
        source, groups, texts, tmp_path, pairs_sha256=router.e7.sha(receiver)
    )
    pin = router.e7.sha(routes)
    changed = copy.deepcopy(receiver)
    changed["q"]["hippo"] = dict(changed["q"]["hippo"], llm=456)
    # Forging metadata must not authorize different outcomes.
    binding = tmp_path / "binding.json"
    original = router.e7.cost.read_json(binding)
    original["target_pairs_sha256"] = router.e7.sha(changed)
    binding.write_bytes(router.e7.canonical(original))
    with pytest.raises(ValueError, match="target snapshot"):
        router.report_transfer(tmp_path, pin, changed)
    with pytest.raises(ValueError, match="outcome drift"):
        router.frozen_table(routes, pin, changed)


def test_journal_replacement_and_same_fold_text_cannot_change_reg(fake, tmp_path):
    rows, blocks = sample()
    strings = {"a": "external 2"}
    data = router.prepare_direction(
        rows, blocks, strings, tmp_path, pairs_sha256="0" * 64
    )
    f = tmp_path / router.BASE / "frozen.json"
    row = router.e7.cost.read_json(f)
    row["selection"]["reg"] = "999"
    f.write_bytes(router.e7.canonical(row))
    assert router.read_sealed(tmp_path, router.e7.sha(data)) == data
    assert router.e7.sha(row) != data[router.BASE]["frozen"]


@pytest.mark.parametrize(
    "name",
    ["pairs.json", "support.json", "folds.json", "predictions.json", "config.json"],
)
def test_authenticated_private_containers_fail_closed(tmp_path, name):
    from scripts import e7_locked as lock

    path = tmp_path / name
    router.e7.save(path, {"q": {"f1": 0.75, "llm": 3000}})
    pins = {name: router.file_sha(path)}
    assert lock.authenticated(tmp_path, pins, name)["q"]["llm"] == 3000
    path.write_bytes(path.read_bytes().replace(b"3000", b"3001"))
    with pytest.raises(ValueError):
        lock.authenticated(tmp_path, pins, name)


def test_runtime_rejects_unpinned_sklearn(monkeypatch):
    from scripts import e7_locked as lock

    cfg = router.e7.cost.read_json(lock.PLAN)
    monkeypatch.setattr(
        lock.platform, "python_version", lambda: cfg["versions_train"]["python"]
    )
    monkeypatch.setattr(
        lock,
        "version",
        lambda k: "1.9.1" if k == "scikit-learn" else cfg["versions"][k],
    )
    with pytest.raises(ValueError, match="runtime"):
        lock.runtime(cfg)


def test_one_changed_weight_breaks_global_commitment(tmp_path):
    from scripts import e7_locked as lock

    for label in ("left-to-right", "right-to-left"):
        router.e7.save(tmp_path / label / "model.json", {"coef": [1.0]})
    before = router.e7.sha(lock.inventory(tmp_path))
    (tmp_path / "right-to-left" / "model.json").write_text("{}")
    assert router.e7.sha(lock.inventory(tmp_path)) != before


def test_external_commitment_precedes_loading_evaluation(tmp_path, monkeypatch):
    from scripts import e7_locked as lock

    pinfile = tmp_path / "root.json"
    router.e7.save(pinfile, {"decisions": {"left": "1", "right": "2"}})
    digest = router.text_sha(pinfile)
    pinfile.write_bytes(pinfile.read_bytes().replace(b'"2"', b'"3"'))
    monkeypatch.setattr(
        lock, "authenticate", lambda folder: pytest.fail("opened before commitment")
    )
    with pytest.raises(ValueError, match="digest"):
        lock.grade(None, None, pinfile, digest, None)


def test_global_two_phase_freeze_prevents_receiver_rebinding(
    tmp_path, monkeypatch, fake
):
    # The offline CI environment has no sklearn. No estimator runs in this test.
    import sys
    from types import ModuleType

    stub = ModuleType("sklearn.exceptions")
    stub.ConvergenceWarning = type("ConvergenceWarning", (Warning,), {})
    monkeypatch.setitem(sys.modules, "sklearn.exceptions", stub)
    from scripts import e7_locked as lock

    e7 = router.e7
    cfg = router.e7.cost.read_json(lock.PLAN)
    cfg["directions"] = [["left", "right"], ["right", "left"]]
    data = {}
    for label in ("left", "right"):
        rows, folds = sample()
        if label == "right":
            rows = {str(int(q) + 50): x for q, x in rows.items()}
            folds = [[str(int(q) + 50) for q in group] for group in folds]
        for row in rows.values():
            row["text"] = label + " " + row["text"]
        data[label] = (rows, folds, [[q] for q in rows])
    monkeypatch.setattr(lock, "authenticate", lambda path: (cfg, {}, data))
    monkeypatch.setattr(router, "outcome_pin", lambda _, ds: e7.sha(data[ds][0]))

    def baseline(snapshot, ds, cfg):
        rows, folds, _ = data[ds]
        cached = {}
        configs = []
        for i, held in enumerate(folds):
            lab = tmp_path / ds / str(i)
            decision = router.fit_source(
                {q: r for q, r in rows.items() if q not in held},
                folds[:i] + folds[i + 1 :],
                router.BASE,
                {q: rows[q]["text"] for q in held},
                lab,
            )
            configs.append(e7.cost.read_json(lab / router.BASE / "selection.json"))
            for q, entry in decision["decisions"].items():
                cached[q] = {"fold": i, router.BASE: entry}
        return cached, configs

    monkeypatch.setattr(router, "saved_control", baseline)
    monkeypatch.setattr(
        lock.study,
        "join_direction",
        lambda path, pin, rows, groups: router.report_transfer(path, pin, rows),
    )
    monkeypatch.setattr(
        lock.study,
        "join_nested",
        lambda path, pin, rows, groups: {
            "verified": len(router.read_sealed(path, pin))
        },
    )
    monkeypatch.setattr(lock.study, "report", lambda title, sections: title)
    folder = tmp_path / ".cache" / "sealed"
    external = tmp_path / "external.json"
    monkeypatch.setattr(lock, "diagnostics", lambda *args: {})
    lock.freeze(tmp_path, folder, external)
    pin = router.text_sha(external)
    lock.grade(tmp_path, folder, external, pin, tmp_path / "first")
    assert len(e7.cost.read_json(tmp_path / "first.json")["sections"]) == 4
    source = folder / "right-to-left" / "binding.json"
    source.write_bytes(source.read_bytes() + b" ")
    with pytest.raises(ValueError, match="decisions"):
        lock.grade(tmp_path, folder, external, pin, tmp_path / "second")
    assert not (tmp_path / "second.json").exists()


def test_pending_plan_cannot_fit_or_grade(monkeypatch, tmp_path):
    from scripts import e7_locked as lock

    monkeypatch.setattr(lock, "read", lambda p: {"transfer": "pending"})
    for phase in ("freeze", "grade"):
        with monkeypatch.context() as mp:
            mp.setattr(lock, "freeze", lambda *args: pytest.fail("fit before release"))
            mp.setattr(lock, "grade", lambda *args: pytest.fail("score before release"))
            with pytest.raises(ValueError, match="authorization"):
                lock.main([phase, "--snapshot", str(tmp_path)])


def test_sealed_publication_only_allows_exact_review_transition():
    from scripts import e7_locked as lock

    saved = lock.read(lock.PROOF)
    active = lock.read(lock.PLAN)
    report = lock.read(router.SUMMARY / "e7-transfer-paired.json")
    sha = report["lock_sha256"]
    assert sha == router.text_sha(lock.PROOF) == lock.ORIGINAL_LOCK
    assert lock.e7.sha(saved) == lock.ORIGINAL_RECORD
    assert router.text_sha(lock.PLAN) == lock.PLAN_SHA
    assert lock.e7.sha(active) == lock.PLAN_CONFIG_SHA
    current = dict(
        saved,
        plan=lock.PLAN_SHA,
        code={n: router.text_sha(router.HERE.parent / n) for n in saved["code"]},
    )
    assert current["code"]["e6_oracle.py"] != saved["code"]["e6_oracle.py"]
    assert lock.verify_replay_binding(current, saved, sha, active)
    assert not lock.verify_replay_binding(current, saved, "0" * 64, active)
    for k in current.keys() - {"plan", "code"}:
        assert not lock.verify_replay_binding(
            dict(current, **{k: None}), saved, sha, active
        )
    for name in current["code"]:
        drift = dict(current, code={**current["code"], name: "0" * 64})
        assert not lock.verify_replay_binding(drift, saved, sha, active)
    assert not lock.verify_replay_binding(
        current, dict(saved, artifacts="0" * 64), sha, active
    )
    assert not lock.verify_replay_binding(current, saved, sha, dict(active, seed=41))
    assert lock.verify_replay_binding(current, current, "new run", active)
