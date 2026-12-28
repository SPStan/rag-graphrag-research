"""Public artifacts only. No private snapshots or estimator calls."""

import json
from pathlib import Path
import sys

import pytest

from scripts import public_replay as replay


def test_tables_offline(tmp_path, monkeypatch, capsys):
    def blocked(*args, **kwargs):
        pytest.fail("network attempted")

    monkeypatch.setattr("socket.socket.connect", blocked)
    monkeypatch.setattr("socket.getaddrinfo", blocked)
    out = tmp_path / "new"
    monkeypatch.setattr(
        sys, "argv", ["public_replay", "--tables-only", "--out", str(out)]
    )
    assert replay.main() == 0
    assert {file.name for file in out.iterdir()} == {
        "e6-cascade.md",
        "e7-targets.public.md",
    }
    log = capsys.readouterr().out
    assert "PREFIX e7-targets.public.md" in log and "SKIP E7 overlap" in log
    with pytest.raises(FileExistsError):
        replay.main()


def test_checkout_alias_before_mkdir(tmp_path, monkeypatch):
    root = tmp_path / "case66"
    root.mkdir()
    alias = tmp_path / "CASE66"
    if not alias.exists():
        # Exercise physical identity on case-sensitive CI as well.
        alias.mkdir()
        samefile = Path.samefile
        monkeypatch.setattr(
            Path,
            "samefile",
            lambda path, other: (path == alias and other == root)
            or samefile(path, other),
        )
    monkeypatch.setattr(replay, "ROOT", root)
    monkeypatch.setattr(
        sys, "argv", ["replay", "--tables-only", "--out", str(alias / "probe55")]
    )
    with pytest.raises(SystemExit, match="2"):
        replay.main()
    assert not list(root.iterdir()) and not list(alias.iterdir())


def test_manifest_rejects_missing_and_changed_inputs(tmp_path, monkeypatch):
    monkeypatch.setattr(replay, "SUMMARY", tmp_path)
    pins = {"current": dict.fromkeys(replay.CURRENT, "0" * 64)}
    manifest = tmp_path / "e7-replay-pins.json"
    manifest.write_text(json.dumps(pins))
    with pytest.raises(ValueError, match="SHA-256"):
        replay.inputs()
    pins["current"].pop("results/summary/e6-ner.json")
    manifest.write_text(json.dumps(pins))
    with pytest.raises(ValueError, match="manifest"):
        replay.inputs()


def test_prefix_requires_boundary_and_exact_content(tmp_path, monkeypatch):
    out = tmp_path / "e7-targets.public.md"
    ref = tmp_path / "e7-targets.md"
    monkeypatch.setattr(replay, "SUMMARY", tmp_path)
    out.write_bytes(b"table\n")
    ref.write_bytes(out.read_bytes())
    with pytest.raises(ValueError, match="boundary"):
        replay.compare(out)
    ref.write_bytes(
        b"table\r\n\r\n### Shared supporting passages across training and validation\r\n"
    )
    assert replay.compare(out)
    out.write_bytes(b"tab")
    assert not replay.compare(out)


def test_png_and_existing_tree(tmp_path, monkeypatch):
    monkeypatch.setattr(replay, "SUMMARY", tmp_path)
    (tmp_path / "chart.png").write_bytes(b"published")
    candidate = tmp_path / "replay" / "chart.png"
    candidate.parent.mkdir()
    candidate.write_bytes(b"changed")
    assert not replay.compare(candidate)
    monkeypatch.setattr(sys, "argv", ["public_replay", "--out", str(Path("results"))])
    with pytest.raises(SystemExit, match="2"):
        replay.main()
