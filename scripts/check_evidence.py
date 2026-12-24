"""Checks that every evidence file of the product entries exists at its commit. It only reads.

    python scripts/check_evidence.py --repo <path to the repository that holds the evidence>
"""

from __future__ import annotations

import argparse
import os
import subprocess
from pathlib import Path

from gatehouse import registry
from gatehouse.config import REGISTRY_DIR

PATH_FROM = "GATEHOUSE_EVIDENCE_REPO"


def exists(repo: Path, commit: str, path: str) -> bool:
    return subprocess.run(["git", "-C", str(repo), "cat-file", "-e", f"{commit}:{path}"], capture_output=True).returncode == 0


def missing(found, repo: Path) -> tuple[int, list[str]]:
    """How many files were looked up, and what is wrong."""
    looked_up, wrong = 0, []
    for product in found.all("product").values():
        live = product.get("live_commit", "")
        parts = [(c["id"], c["commit"], c["evidence"]) for c in product["claims"]] + [(l["id"], live, l.get("evidence", [])) for l in product["limits"]]
        for id, commit, files in parts:
            looked_up += len(files)
            wrong += [f"{product['id']} / {id}: {f} is not in commit {commit[:7]}" for f in files if not exists(repo, commit, f)]
        for claim in product["claims"]:
            if not claim["evidence"]:
                wrong.append(f"{product['id']} / {claim['id']}: has no evidence")
            if claim["commit"] != live:
                wrong.append(f"{product['id']} / {claim['id']}: was shown for {claim['commit'][:7]}, the live commit is {live[:7]}")
    return looked_up, wrong


def main() -> int:
    options = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    options.add_argument("--repo", type=Path, default=os.environ.get(PATH_FROM), help=f"or set {PATH_FROM}")
    options.add_argument("--registry", type=Path, default=REGISTRY_DIR)
    given = options.parse_args()
    if given.repo is None:
        options.error(f"--repo is needed (or {PATH_FROM})")
    found = registry.load(given.registry)
    looked_up, wrong = missing(found, given.repo)
    for line in [*found.problems, *wrong]:
        print(f"MISSING  {line}")
    print(f"{looked_up} evidence files looked up, {len(wrong)} problems.")
    return 1 if wrong or found.problems else 0


if __name__ == "__main__":
    raise SystemExit(main())
