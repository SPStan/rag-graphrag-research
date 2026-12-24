import hashlib
import json

import pytest

from scripts.check_history_admission import main, verify


def test_missing_summary_blocks_even_if_lists_exist(tmp_path):
    with pytest.raises(SystemExit, match="deferred"):
        main([str(tmp_path)])


@pytest.mark.parametrize(
    "defect",
    [
        "missing_dataset",
        "history_admission_complete",
        "gaps",
        "unresolved",
        "unresolved_shared_scope",
        "bound_candidate_overlap",
        "verified_history_candidate_overlap",
        "bound",
        "selected",
        "sha",
        "content",
    ],
)
def test_both_datasets_must_pass_in_one_audit(tmp_path, defect):
    summary, pins = {}, {}
    for ds in ("musique", "hotpotqa"):
        data = json.dumps([ds]).encode()
        (tmp_path / f"{ds}-candidates.json").write_bytes(data)
        sha = hashlib.sha256(data).hexdigest()
        pins[ds] = (1, sha)
        summary[ds] = {
            "candidates_sha256": sha,
            "filtering": {"selected": 1},
            "history": {
                "history_admission_complete": True,
                "gaps": {},
                "attempts": {
                    "started": 2,
                    "bound": 2,
                    "unresolved": 0,
                    "unresolved_shared_scope": 0,
                    "bound_candidate_overlap": 0,
                    "verified_history_candidate_overlap": 0,
                },
            },
        }
    path = tmp_path / "summary.json"
    path.write_text(json.dumps(summary), encoding="utf-8")
    verify(tmp_path, pins)
    row = summary["hotpotqa"]
    if defect == "missing_dataset":
        del summary["hotpotqa"]
    elif defect == "sha":
        row["candidates_sha256"] = "0" * 64
    elif defect == "content":
        (tmp_path / "hotpotqa-candidates.json").write_bytes(b"[]")
    elif defect == "selected":
        row["filtering"]["selected"] = 2
    elif defect == "gaps":
        row["history"]["gaps"] = {"unreferenced_legacy_journals": 1}
    elif defect == "history_admission_complete":
        row["history"][defect] = False
    else:
        row["history"]["attempts"][defect] = 1
    path.write_text(json.dumps(summary), encoding="utf-8")
    with pytest.raises(ValueError):
        verify(tmp_path, pins)
