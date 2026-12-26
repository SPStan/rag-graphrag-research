from copy import deepcopy

import numpy as np
import pytest
from scripts import e7_targets as target


def sample(n):
    rows = {}
    for i in range(n):
        dense = {"f1": 0.3, "em": i % 2, "recall": 0.5, "llm": 2, "bge": 1}
        hippo = {
            "f1": (i % 3) / 2,
            "em": float(i % 3 == 2),
            "recall": (i % 3) / 2,
            "llm": 10,
            "bge": 1,
        }
        row = dict(text=f"what is token{i} group{i % 3}", dense=dense, hippo=hippo)
        row["targets"] = target.targets(row)
        rows[str(i)] = row
    return rows


def test_no_held_out_influence(tmp_path):
    pytest.importorskip("sklearn")
    rows = sample(25)
    held = list(rows)[20:]
    groups = [list(rows)[i : i + 5] for i in range(0, 20, 5)]

    def trial(data, folder):
        train = {q: r for q, r in data.items() if q not in held}
        return target.outer(
            train, {q: data[q]["text"] for q in held}, groups, tmp_path / folder
        )

    expected = trial(rows, "one")
    changed = deepcopy(rows)
    for q in held:
        changed[q]["targets"] = {k: 999 for k in target.GRID}
        for m in ("dense", "hippo"):
            changed[q][m] = {"f1": -999, "llm": 1000000}
    assert expected == trial(dict(reversed(list(changed.items()))), "two")
    assert set(expected) == set(target.GRID)
    for i in range(4):
        fit = target.cost.read_json(tmp_path / "one" / f"inner-{i}.json")["payload"]
        assert sorted(fit["test"]) == sorted(groups[i])
        assert not set(fit["train"]) & set(groups[i] + held)
    saved = target.cost.read_json(tmp_path / "one/refit.json")["payload"]
    assert not any(
        "token2" in word and len(word.split()[-1]) == 7
        for word in saved["transform"]["terms"]
    )


def test_missing_duplicate_and_normalized_overlap(tmp_path):
    rows = sample(5)
    with pytest.raises(ValueError):
        target.outer(rows, {}, [list(rows)] * 2, tmp_path)
    with pytest.raises(ValueError):
        target.tune(rows, {"1": {"0": 0.5}})
    with pytest.raises(ValueError):
        target.features(rows, {})
    pytest.importorskip("sklearn")
    with pytest.raises(ValueError, match="overlap"):
        target.predict(rows, {"6": rows["0"]["text"].upper()}, target.GRID)


def test_constant_and_resume(tmp_path, monkeypatch):
    pytest.importorskip("sklearn")
    train = sample(4)
    for n, r in enumerate(train.values()):
        r["text"] = chr(ord("a") + n)
        r["targets"]["A_logit"] = 1
    path = tmp_path / "fit.json"
    model = target.checkpoint(path, train, {"a": "else"}, target.GRID)
    assert model["models"]["A_logit"]["1"]["scores"] == {"a": 1}
    monkeypatch.setattr(target, "predict", lambda *a: pytest.fail("second fit"))
    assert model == target.checkpoint(path, train, {"a": "else"}, target.GRID)
    with pytest.raises(ValueError):
        target.checkpoint(path, train, {"a": "other"}, target.GRID)


def test_signed_grid_and_ties():
    rows = sample(6)
    assert [np.sign(v["targets"]["B_Ridge"]) for v in list(rows.values())[:3]] == [
        -1,
        0,
        1,
    ]
    assert rows["0"]["targets"]["C_Ridge"] < 0
    assert not target.gate(0.5, 0.5)
    result = target.tune(
        rows, {"10": dict.fromkeys(rows, 0.5), "1": dict.fromkeys(rows, 0.5)}
    )
    assert result["choice"]["reg"] == "10" and result["choice"]["threshold"] == "dense"
    assert len(result["grid"]) == 46
    for row in rows.values():
        row["dense"]["llm"] = 7
    assert not target.tune(rows, {"1": dict.fromkeys(rows, 0.5)})["attainable"]


def test_paired_sampling_and_components():
    groups = target.components({"a": ["x"], "b": ["x", "y"], "c": ["y"], "d": ["z"]})
    assert groups == [["a", "b", "c"], ["d"]]
    rows = sample(6)
    decisions = {q: {key: {"graph": int(q) % 2} for key in target.GRID} for q in rows}
    cols = target.features(rows, decisions)
    for _ in range(2):
        draws = target.resample(
            cols, [[i] for i in range(6)], np.random.default_rng(42), 100
        )
        assert not draws["C-A.G"].any()
        assert not draws["C-A.f1"].any()
        assert np.allclose(
            draws["C_Ridge.random_share_for_cost"], draws["C_Ridge.share"]
        )
    assert target.interval(np.array([1.0, np.nan])) == {"ci95": None, "invalid": 1}


def test_preserve_checkpoint(tmp_path):
    path = tmp_path / "data.json"
    target.save(path, {"v": 0})
    with pytest.raises(ValueError):
        target.save(path, {"v": 1})
    assert target.cost.read_json(path) == {"v": 0}


def test_unattainable_equal_cost_is_not_clipped():
    rows = sample(4)
    for i, r in enumerate(rows.values()):
        r["hippo"]["llm"] = 3 if i % 2 else 1
    flags = {q: {m: {"graph": int(q) % 2} for m in target.GRID} for q in rows}
    means = {k: np.mean(x) for k, x in target.features(rows, flags).items()}
    assert np.isnan(target.statistics(means)["C_Ridge.G"])


def test_replay_cannot_train_or_accept_corruption(tmp_path, monkeypatch):
    target.save(tmp_path / "sealed-run.json", {"files": {}})
    target.save(tmp_path / "changed.json", {})
    monkeypatch.setattr(target, "run", lambda *a: pytest.fail("training during replay"))
    with pytest.raises(ValueError, match="snapshot"):
        target.publish(tmp_path, tmp_path / "out")


def test_signed_difference_and_branch_cost():
    rows = sample(6)
    decisions = {q: {m: {"graph": int(q) % 2} for m in target.GRID} for q in rows}
    values = target.features(rows, decisions)
    assert values["C_Ridge.llm"] == [2, 10] * 3
    assert values["C_Ridge.f1"] == [0.3, 0.5, 0.3, 0, 0.3, 1]
    assert target.components({"x": ["1"], "y": ["1"], "z": ["2"]}) == [
        ["x", "y"],
        ["z"],
    ]


def test_observed_support_is_not_transitive():
    labels = {"a": [1], "b": [1, 2], "c": [2]}
    assert target.direct_overlap(labels, {"a": 0, "b": 0, "c": 1}) == 2
    assert len(target.components(labels)[0]) == 3


def test_no_writes_inside_snapshot(tmp_path):
    import pytest

    folder = tmp_path / "private"
    folder.mkdir()
    for output, fig in [
        (folder / "report", None),
        (tmp_path / "report", folder / "image.png"),
        (folder.with_name("PRIVATE") / "report", None),
    ]:
        with pytest.raises(ValueError, match="outside"):
            target.publish(folder, output, fig)
    assert not list(folder.iterdir())


def test_replay_chain_and_pretraining_barrier(monkeypatch, tmp_path):
    import hashlib
    from scripts import e6_oracle as oracle

    folder = target.cost.ROOT / "results/summary"
    pins = target.cost.read_json(folder / "e7-replay-pins.json")
    sealed = target.cost.read_json(folder / "e7-targets.json")
    assert pins["training_snapshot"] == sealed["snapshot_sha256"]
    assert pins["training"] == pins["post"] == 0
    paths = {
        "scripts/" + n + ".py"
        for n in ("e6_cascade", "e6_oracle", "routing_cost", "e7_targets")
    }
    paths.update(
        "results/summary/" + n + ".json"
        for n in ("e6-cascade", "e6-ner", "e6-oracle", "routing-cost", "e7-targets")
    )
    assert paths == pins["current"].keys() == pins["initial"].keys()
    for path, digest in pins["current"].items():
        assert (
            hashlib.sha256(
                (target.cost.ROOT / path).read_text(encoding="utf8").encode()
            ).hexdigest()
            == digest
        ), path
    for key, val in sealed["config"]["sources"].items():
        label = "e7_targets" if key == "e7" else key.split(".")[-1]
        assert val == pins["initial"]["scripts/" + label + ".py"]
    old = target.cost.read_json(folder / "e6-ner.json")["measurement_origin"]
    assert old["baseline_sha256"] == pins["initial"]["results/summary/e6-cascade.json"]
    assert old["measured_sha256"] == pins["initial"]["results/summary/e6-ner.json"]
    baseline = target.cost.read_json(folder / "e6-cascade.json")
    bound = target.cost.read_json(folder / "e6-oracle.json")
    assert (
        bound["ner_sha256"]
        == oracle.NER_SHA
        == pins["current"]["results/summary/e6-ner.json"]
    )
    assert bound["e6_sha256"] == pins["current"]["results/summary/e6-cascade.json"]
    assert bound["code_sha256_lf"] == pins["current"]["scripts/e6_oracle.py"]
    assert baseline["code_sha256_lf"] == pins["current"]["scripts/e6_cascade.py"]
    summaries = {
        name: target.cost.read_json(folder / (name + ".json"))
        for name in ("routing-cost", "e6-cascade", "e6-oracle")
    }
    monkeypatch.setattr(target, "version", lambda _: "1.7.2")
    monkeypatch.setattr(
        target.platform, "python_version_tuple", lambda: ("3", "12", "6")
    )
    monkeypatch.setattr(target.cost, "build", lambda _: summaries["routing-cost"])
    monkeypatch.setattr(target.e6, "build", lambda _: summaries["e6-cascade"])
    monkeypatch.setattr(oracle, "build", lambda _: summaries["e6-oracle"])

    class ReachedInputs(Exception):
        pass

    def inputs(*a):
        raise ReachedInputs

    monkeypatch.setattr(target, "inputs", inputs)
    monkeypatch.setattr(target, "predict", lambda *a: pytest.fail("no fitting"))
    local = tmp_path / ".cache" / "trial"
    with pytest.raises(ReachedInputs):
        target.run(tmp_path, tmp_path, local)
    for name, key in [
        ("e6-cascade", "offline_run_id"),
        ("e6-oracle", "code_sha256_lf"),
    ]:
        with monkeypatch.context() as mp:
            mp.setitem(summaries[name], key, "0" * 64)
            with pytest.raises(ValueError, match="baseline replay mismatch"):
                target.run(tmp_path, tmp_path, local)
    assert not local.exists()
