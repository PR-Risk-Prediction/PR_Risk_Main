"""
Reading the MongoDB documents a PR graph is built from, in batches.

PRs_With_Files and ML_Features have no index on pr_number, so one query per PR scans the collection
each time. Reading 200 PRs per query keeps a corpus build from spending its time in MongoDB.
Moved here from study/real_pr.py (load_records), with the collection names made explicit.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Dict, Iterable, Iterator, List, Optional, Tuple

ML_PROJECTION = {"raw_diff": 0, "cleaned_diff": 0}
RAW_PROJECTION = {"files.patch": 0, "commits.files.patch": 0}


@dataclass(frozen=True)
class CollectionNames:
    ml: str            # ML_Features_<owner>_<repo> (or its _corrected variant)
    files: str         # PRs_With_Files_<owner>_<repo>
    prs: str           # PRs_<owner>_<repo>

    @classmethod
    def for_repo(cls, db, repo_owner: str, repo_name: str) -> "CollectionNames":
        """The names the graph builder itself uses (utils.resolve_collection_names)."""
        from utils import resolve_collection_names
        ml, files, _ = resolve_collection_names(db, repo_owner, repo_name)
        return cls(ml=ml, files=files, prs=f"PRs_{repo_owner}_{repo_name}")

    def as_dict(self) -> Dict[str, str]:
        return {"ml": self.ml, "files": self.files, "prs": self.prs}


@dataclass
class PRDocuments:
    pr_number: int
    ml: dict                       # ML_Features document
    raw: dict                      # PRs_With_Files document
    commit_shas: List[str]         # the PR's commits on GitHub, from the PRs collection


def iter_pr_documents(db, prs: Iterable[int], names: CollectionNames, batch: int = 200,
                      patches: bool = False) -> Iterator[Tuple[int, Optional[PRDocuments], str]]:
    """Yields (pr_number, documents or None, reason) in the order given. Patches are left out unless asked for."""
    prs = list(prs)
    raw_projection = None if patches else RAW_PROJECTION
    for i in range(0, len(prs), batch):
        chunk = prs[i:i + batch]
        ml = {d["pr_number"]: d for d in db[names.ml].find({"pr_number": {"$in": chunk}}, ML_PROJECTION)}
        raw = {d["pr_number"]: d for d in db[names.files].find({"pr_number": {"$in": chunk}}, raw_projection)}
        shas = {d["pr_number"]: [c.get("sha") for c in d.get("commits") or []]
                for d in db[names.prs].find({"pr_number": {"$in": chunk}}, {"pr_number": 1, "commits.sha": 1})}
        for n in chunk:
            if n not in ml or n not in raw or n not in shas:
                yield n, None, "missing document"
                continue
            yield n, PRDocuments(pr_number=int(n), ml=ml[n], raw=raw[n], commit_shas=shas[n]), "ok"
