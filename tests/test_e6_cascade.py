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


def test_figure_paths_fail_before_calculation_and_saving_is_exclusive(
    tmp_path, monkeypatch
):
    output = tmp_path / "report.json"
    existing = tmp_path / "existing.png"
    existing.write_bytes(b"keep")
    monkeypatch.setattr(
        e6, "build_reports", lambda *_a, **_kw: pytest.fail("build ran")
    )
    common = ["--artifact-root", str(tmp_path), "--output", str(output)]
    with pytest.raises(FileExistsError):
        e6.main([*common, "--figure", str(existing)])
    with pytest.raises(ValueError, match="distinct"):
        e6.main([*common, "--figure", str(output)])
    fresh = tmp_path / "figure.png"
    with pytest.raises(ValueError, match="distinct"):
        e6.main([*common, "--figure", str(fresh), "--table", str(fresh)])
    assert not output.exists()
    assert existing.read_bytes() == b"keep"

    def save(stream, **kwargs):
        assert kwargs["format"] == "png"
        stream.write(b"PNG")

    fig = SimpleNamespace(savefig=save)
    e6.save_figure(fig, fresh)
    with pytest.raises(FileExistsError):
        e6.save_figure(fig, fresh)
    assert fresh.read_bytes() == b"PNG"


def test_ner_cli_pins_model_and_writes_metrics_resources_and_artifacts(
    tmp_path, monkeypatch
):
    import json
    import sys

    model_dir = tmp_path / "model"
    model_dir.mkdir()
    meta = {"lang": "en", "name": "core_web_sm", "version": "3.8.0"}
    (model_dir / "meta.json").write_text(json.dumps(meta), encoding="utf-8")
    (model_dir / "weights").write_bytes(b"fixture")
    sha = e6.ner_tree_sha256(model_dir)
    questions = {
        str(i): f"Question_{i} Other" if i % 2 else f"Question_{i}" for i in range(300)
    }
    pairs = {qid: pair() for qid in questions}
    rows = {qid: {"question": question} for qid, question in questions.items()}
    folds_sha = e6.digest(e6.frozen_folds(questions))
    monkeypatch.setattr(e6, "FOLD_PINS", {"musique": folds_sha})
    monkeypatch.setattr(
        e6, "load_pairs", lambda *_: (pairs, rows, {"run_id": "fixture"})
    )
    seen = []

    class Model:
        pipe_names = ["ner"]

        def __init__(self):
            self.meta = meta

        def __call__(self, text):
            seen.append(text)
            return SimpleNamespace(ents=text.split())

    loaded = []

    def load(path):
        loaded.append(path)
        return Model()

    monkeypatch.setitem(
        sys.modules, "spacy", SimpleNamespace(load=load, __version__="3.8.9")
    )
    output, figure, table = [
        tmp_path / name for name in ("out.json", "out.png", "out.md")
    ]

    def plot(report, path, *, ner=None):
        assert "ner_router" not in report["datasets"]["musique"]["policies"]
        assert ner["datasets"]["musique"]["policy"]["f1"] == 0.5
        e6.save_figure(
            SimpleNamespace(savefig=lambda stream, **_: stream.write(b"plot")), path
        )

    monkeypatch.setattr(e6, "plot", plot)
    args = [
        "--artifact-root",
        str(tmp_path),
        "--output",
        str(output),
        "--figure",
        str(figure),
        "--table",
        str(table),
    ]
    with pytest.raises(SystemExit):
        e6.main([*args, "--ner-model-dir", str(model_dir)])
    ner_output = tmp_path / "ner.json"
    pins = [
        "--ner-model-dir",
        str(model_dir),
        "--ner-sha256",
        sha,
        "--ner-output",
        str(ner_output),
        "--spacy-version",
    ]
    with pytest.raises(ValueError, match="version pin"):
        e6.main([*args, *pins, "3.8.8"])
    (model_dir / "weights").write_bytes(b"tampered")
    with pytest.raises(ValueError, match="SHA-256 mismatch"):
        e6.main([*args, *pins, "3.8.9"])
    (model_dir / "weights").write_bytes(b"fixture")
    assert not loaded and not seen and not output.exists()
    e6.main([*args, *pins, "3.8.9"])
    import hashlib

    report = json.loads(output.read_text(encoding="utf-8"))
    ner = json.loads(ner_output.read_text(encoding="utf-8"))
    assert report == e6.build(tmp_path)
    e6.write_report(e6.build(tmp_path), tmp_path / "baseline-only.json")
    assert output.read_bytes() == (tmp_path / "baseline-only.json").read_bytes()
    assert ner["status"] == "measured"
    assert ner["baseline_run_id"] == report["offline_run_id"]
    assert ner["baseline_sha256"] == hashlib.sha256(output.read_bytes()).hexdigest()
    assert ner["model_tree_sha256"] == sha
    assert ner["load_resources"]["cpu_seconds"] >= 0
    measured = ner["datasets"]["musique"]
    assert measured["resources"]["python_peak_bytes"] > 0
    assert measured["policy"]["query_tokens_per_question"]["llm"]["value"] == 2.5
    assert (
        measured["random_equal_cost"]["query_tokens_per_question"]["llm"]["value"]
        == 2.5
    )
    assert seen == list(questions.values()) and len(loaded) == 1
    markdown = table.read_text(encoding="utf-8")
    assert "NER resources" in markdown
    assert "Random at E6 cost" in markdown and "Random at NER cost" in markdown
    assert figure.read_bytes() == b"plot"


def test_macos_output_aliases_and_ner_resume(tmp_path):
    with pytest.raises(ValueError, match="distinct"):
        e6.validate_outputs(tmp_path / "E6.JSON", tmp_path / "e6.json")
    with pytest.raises(ValueError, match="distinct"):
        e6.validate_outputs(tmp_path / "caf\u00e9.png", tmp_path / "cafe\u0301.PNG")
    calls = []

    def fake(text):
        calls.append(text)
        return [SimpleNamespace(label_="ORG") for _ in text.split()]

    directory = tmp_path / ".cache" / "ner"
    questions = {"a": "one", "b": "one two"}
    first = e6.record_entities(questions, fake, directory, {"pin": 1})
    assert first[0] == {"b"} and first[1] == {"1": 1, "2": 1}
    assert first == e6.record_entities(questions, fake, directory, {"pin": 1})
    assert len(calls) == 2
    with pytest.raises(ValueError, match="frozen inputs"):
        e6.record_entities(questions, fake, directory, {"pin": 2})


def test_saved_ner_reverse_resource_order():
    report = {"datasets": {"musique": {}, "hotpotqa": {}}}
    ner = {
        "load_resources": {"cpu_seconds": 1, "python_peak_bytes": 10},
        "datasets": {
            "hotpotqa": {"resources": {"cpu_seconds": 3, "python_peak_bytes": 30}},
            "musique": {"resources": {"cpu_seconds": 2, "python_peak_bytes": 20}},
        },
    }
    labels, profiles = e6.resource_stages(report, ner)
    assert list(
        zip(
            labels,
            [p["cpu_seconds"] for p in profiles],
            [p["python_peak_bytes"] for p in profiles],
            strict=True,
        )
    ) == [("Load", 1, 10), ("musique", 2, 20), ("hotpotqa", 3, 30)]
    del ner["datasets"]["musique"]
    with pytest.raises(ValueError, match="resource dataset"):
        e6.resource_stages(report, ner)


def test_casefold_private_and_report(tmp_path):
    model = tmp_path / ".cache" / "Model"
    model.mkdir(parents=True)
    for leaf in ("private", "report.json"):
        with pytest.raises(ValueError, match="outside"):
            e6.validate_outputs(model.with_name("MODEL") / leaf, protected_root=model)
    e6.protect_tree(model, model.with_name("Models"))


def test_signed_release_matches_current_code_and_original_ner():
    import hashlib

    def sha(path):
        return hashlib.sha256(path.read_text(encoding="utf8").encode()).hexdigest()

    root = e6.cost.ROOT / "results/summary"
    saved = root / "e6-cascade.json"
    baseline = e6.cost.read_json(saved)
    ner = e6.cost.read_json(
        root / "e6-ner.json",
        "6f70bb1c09b270833adf71d613a4e0654c9dc559f0223346c898d8fd122e0d70",
    )
    assert baseline["code_sha256_lf"] == sha(e6.Path(e6.__file__))
    assert baseline["routing_cost_code_sha256_lf"] == sha(e6.Path(e6.cost.__file__))
    expected = e6.digest(
        [
            baseline["code_sha256_lf"],
            baseline["routing_cost_code_sha256_lf"],
            [
                {
                    k: baseline["datasets"][ds]["inputs"][k]
                    for k in (
                        "run_id",
                        "evaluation_sha256",
                        "fold_sha256",
                        "split_sha256",
                    )
                }
                for ds in e6.FOLD_PINS
            ],
        ]
    )
    assert expected == baseline["offline_run_id"] == ner["baseline_run_id"]
    assert sha(saved) == ner["baseline_sha256"]
    assert ner["measurement_origin"] == {
        "baseline_run_id": "f9302d0950d4cc24dc9c0be32903438b71d9ed01b00920cf54ee3e98c7f815fd",
        "baseline_sha256": "0f4d82fc445df83d1ef326342e58c2aa7ca6ff6657a02175939303e970c0e442",
        "code_sha256_lf": "970585ccd38dcba0818f0a0745ca8cb366ca53b823135408651d942a3e09f92f",
        "commit": "4c8ab5a6cdbbb4fb57a544c9735085504d4e057f",
        "measured_sha256": "61b8dc55b67524d3320a616400cddafe8baa11022341e9ea85236f01da093d9d",
    }
