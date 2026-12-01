"""Pack the exact base/head source blobs needed by the S12 engine into read-only SQLite."""

from __future__ import annotations

import argparse
import csv
import hashlib
import json
import pickle
import sqlite3
import zlib
from pathlib import Path
from typing import Iterable

from common import OUTPUTS
from s12_replay import DEFAULT_CLONE, DEFAULT_GRAPH_DIR, PRClone

DEFAULT_BASELINES = OUTPUTS / "s12" / "localisation_baselines"
DEFAULT_CACHE = OUTPUTS / "s12" / "source_cache.sqlite"


class SQLiteSourceCache:
    """`PRClone.file_at`-compatible reader for the transferred source subset."""
    def __init__(self, path: Path):
        self.path = Path(path)
        self.connection = sqlite3.connect(f"file:{self.path.as_posix()}?mode=ro", uri=True)
        self.metadata = {key: json.loads(value) for key, value in
                         self.connection.execute("select key,value from metadata")}
        if self.metadata.get("format") != "s12-source-cache-v1":
            raise ValueError("unsupported S12 source cache")

    def file_at(self, sha: str, path: str) -> bytes | None:
        row = self.connection.execute(
            "select content from source where commit_sha=? and path=?", (str(sha), str(path)),
        ).fetchone()
        return None if row is None else zlib.decompress(row[0])

    def close(self) -> None:
        self.connection.close()


def baseline_prs(path: Path) -> list[int]:
    csv.field_size_limit(2 ** 31 - 1)
    with open(path, newline="", encoding="utf-8") as handle:
        return sorted({int(row["pr_number"]) for row in csv.DictReader(handle)})


def _identity(rows: Iterable[tuple[str, str, bytes]]) -> str:
    digest = hashlib.sha256()
    for commit, path, content in rows:
        digest.update(commit.encode("ascii") + b"\0" + path.encode("utf-8") + b"\0")
        digest.update(hashlib.sha256(content).digest())
    return digest.hexdigest()


def build_cache(prs: Iterable[int], graph_dir: Path, clone_path: Path, output: Path) -> dict:
    prs = list(prs)
    output.parent.mkdir(parents=True, exist_ok=True)
    temporary = output.with_suffix(output.suffix + ".tmp")
    if temporary.exists():
        temporary.unlink()
    connection = sqlite3.connect(temporary)
    connection.execute("create table source (commit_sha text, path text, content blob, sha256 text, "
                       "primary key (commit_sha, path)) without rowid")
    connection.execute("create table metadata (key text primary key, value text) without rowid")
    clone = PRClone(clone_path)
    try:
        for number, pr_number in enumerate(prs, 1):
            with open(graph_dir / f"PR_{pr_number}.pkl", "rb") as handle:
                graph = pickle.load(handle)
            build = graph.get("build") or {}
            base, head = str(build.get("base") or ""), str(build.get("head") or "")
            store = graph["file"]
            paths = list(store.get("filenames") or [])
            old_paths = list(store.get("old_paths") or [""] * len(paths))
            for commit, path in [(base, old or path) for path, old in zip(paths, old_paths)] + \
                                [(head, path) for path in paths]:
                if not commit or not path:
                    continue
                content = clone.file_at(commit, path)
                if content is None:
                    continue
                connection.execute(
                    "insert or ignore into source values (?, ?, ?, ?)",
                    (commit, path, zlib.compress(content, level=9), hashlib.sha256(content).hexdigest()),
                )
            if number % 25 == 0:
                connection.commit()
            print(f"[{number}/{len(prs)}] PR {pr_number}", flush=True)
    finally:
        clone.close()

    connection.commit()
    stored = connection.execute("select commit_sha,path,content from source order by commit_sha,path").fetchall()
    decoded = [(commit, path, zlib.decompress(content)) for commit, path, content in stored]
    manifest = {
        "format": "s12-source-cache-v1",
        "prs": len(set(prs)),
        "blobs": len(decoded),
        "identity": _identity(decoded),
    }
    for key, value in manifest.items():
        connection.execute("insert into metadata values (?, ?)", (key, json.dumps(value)))
    connection.commit()
    connection.execute("vacuum")
    connection.close()
    temporary.replace(output)
    return manifest


def parse_args(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--baseline-dir", type=Path, default=DEFAULT_BASELINES)
    parser.add_argument("--graph-dir", type=Path, default=DEFAULT_GRAPH_DIR)
    parser.add_argument("--clone", type=Path, default=DEFAULT_CLONE)
    parser.add_argument("--output", type=Path, default=DEFAULT_CACHE)
    return parser.parse_args(argv)


def main(argv=None) -> None:
    args = parse_args(argv)
    if args.output.exists():
        raise SystemExit(f"refusing to overwrite existing cache: {args.output}")
    prs = baseline_prs(args.baseline_dir / "localisation_baselines.csv")
    manifest = build_cache(prs, args.graph_dir, args.clone, args.output)
    print(json.dumps(manifest, indent=2))
    print(f"wrote {args.output}")


if __name__ == "__main__":
    main()

