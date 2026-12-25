"""Fail closed before any future assignment of the protected question lists."""

import argparse
import hashlib
import json
import os
import stat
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


def original_file(path):
    """Inspect the directory entry itself before opening any audit document."""
    meta = path.lstat()
    if (
        not stat.S_ISREG(meta.st_mode)
        or getattr(meta, "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT
        or meta.st_nlink != 1
    ):
        raise ValueError("use original files in one audit directory")
    with path.open("rb") as handle:
        if not os.path.samestat(meta, os.fstat(handle.fileno())):
            raise ValueError("audit file changed during admission")
        return handle.read()


def verify(directory, expected=EXPECTED):
    """Check one immutable audit directory. No sorting, routing or scoring."""
    if any(
        d.is_symlink() or (hasattr(d, "is_junction") and d.is_junction())
        for d in (directory.absolute(), *directory.absolute().parents)
    ):
        raise ValueError("use original files in one audit directory")
    summary = json.loads(original_file(directory / "summary.json"))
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
        content = original_file(path)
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
