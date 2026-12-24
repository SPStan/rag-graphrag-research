"""Fail closed before any future assignment of the protected question lists."""

import argparse
import hashlib
import json
from pathlib import Path

EXPECTED = {
    "musique": (
        212,
        "7ef630a2408d7453129925747b7eb3f3c2657c03cc6d2bd80a9e5b2ba882fefe",
    ),
    "hotpotqa": (
        133,
        "d787a5b77137ef0299835a4b3ad5b6f8bc7db18ccb19513434192699f671ebc9",
    ),
}


def verify(directory, expected=EXPECTED):
    """Check one immutable audit directory. No sorting, routing or scoring."""
    summary = json.loads((directory / "summary.json").read_bytes())
    if set(summary) != set(expected):
        raise ValueError("require both datasets from the same audit")
    for dataset, (size, sha) in expected.items():
        row = summary[dataset]
        history = row["history"]
        attempts = history["attempts"]
        if (
            history["history_admission_complete"] is not True
            or history["gaps"] != {}
            or attempts["started"] != attempts["bound"]
            or attempts["started"] <= 0
            or any(
                attempts[key] != 0
                for key in (
                    "unresolved",
                    "unresolved_shared_scope",
                    "bound_candidate_overlap",
                    "verified_history_candidate_overlap",
                )
            )
        ):
            raise ValueError(f"incomplete or overlapping history: {dataset}")
        path = directory / f"{dataset}-candidates.json"
        if path.is_symlink():
            raise ValueError("use original files in one audit directory")
        content = path.read_bytes()
        ids = json.loads(content)
        if (
            row["filtering"]["selected"] != size
            or not isinstance(ids, list)
            or len(ids) != size
            or len(set(ids)) != size
            or row["candidates_sha256"] != sha
            or hashlib.sha256(content).hexdigest() != sha
        ):
            raise ValueError(f"candidate size or SHA mismatch: {dataset}")


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("audit_directory", type=Path)
    args = parser.parse_args(argv)
    try:
        verify(args.audit_directory)
    except (OSError, KeyError, TypeError, ValueError) as exc:
        raise SystemExit(
            "Admission deferred: invalid or incomplete audit inputs"
        ) from exc
    print("History gate passed. Separate approval is still required.")


if __name__ == "__main__":
    main()
