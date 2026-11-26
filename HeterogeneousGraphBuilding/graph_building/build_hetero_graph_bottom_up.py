"""
Build heterogeneous graph with BOTTOM-UP bidirectional edges

This version uses bottom-up information flow with explicit reverse relations:
- File → Commit (files inform commits about changes)
- Commit → PR (commits inform PR about content)
- Author → Commit (authors inform commits about expertise)
- Author → PR (authors inform PR about their contribution)
- File ↔ File (file relationships - IMPORT-BASED)

Reverse relations are added to enable bidirectional message passing:
- Commit → File
- PR → Commit
- Commit → Author
- PR → Author

This design allows:
1. Code-level features (files) to flow upward to PR
2. Developer expertise (authors) to inform PR risk
3. PR node to aggregate all bottom-up signals
4. Bidirectional refinement across node types
"""

import logging
import os
import sys
import pickle
import json
import numpy as np
from typing import Dict, Any, Optional, List, Set, Tuple
import pymongo
from datetime import datetime

BASE_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if BASE_DIR not in sys.path:
    sys.path.insert(0, BASE_DIR)

from author_extractor import AuthorFeatureExtractor
from edge_builders import FileToFileEdgeBuilder
from file_content_fetcher import FileContentFetcher
from utils import resolve_collection_names

logging.basicConfig(level=logging.INFO, format='%(asctime)s - %(levelname)s - %(message)s')
logger = logging.getLogger(__name__)
AUTHOR_PR_INDEX_CACHE_VERSION = 6
DEFAULT_PR_COMMIT_AUTHORS_MAP_DIR = os.path.join(BASE_DIR, "artifacts")
PR_COMMIT_AUTHORS_MAP_CACHE: Dict[str, Dict[int, List[str]]] = {}
PR_COMMIT_AUTHORS_MAP_SAVED: Set[str] = set()


def _safe_parse_datetime(ts: Any) -> Optional[datetime]:
    """Parse datetime from common Mongo timestamp formats."""
    if not ts:
        return None
    if isinstance(ts, datetime):
        return ts
    if isinstance(ts, str):
        try:
            return datetime.fromisoformat(ts.replace('Z', '+00:00'))
        except Exception:
            return None
    return None


def _extract_commit_author_keys_from_pr_doc(pr_doc: Dict[str, Any]) -> Set[str]:
    """Extract normalized commit author keys (email only) from a PR document."""
    keys: Set[str] = set()
    if not isinstance(pr_doc, dict):
        return keys
    for commit in pr_doc.get('commits', []) or []:
        norm = _normalize_author_key(commit.get('author_email'))
        if norm:
            keys.add(norm)
    return keys


def _build_pr_commit_authors_map(
    prs_source_collection: pymongo.collection.Collection,
    prs_with_files_collection: pymongo.collection.Collection,
) -> Dict[int, List[str]]:
    """
    Build mapping: pr_number -> sorted list of unique commit authors (email keys only).
    """
    pr_to_authors: Dict[int, Set[str]] = {}

    for pr_doc in prs_source_collection.find({}, {'pr_number': 1, 'commits.author_email': 1}):
        pr_num = pr_doc.get('pr_number')
        if pr_num is None:
            continue
        pr_num = int(pr_num)
        keys = pr_to_authors.setdefault(pr_num, set())
        keys.update(_extract_commit_author_keys_from_pr_doc(pr_doc))

    for pr_doc in prs_with_files_collection.find({}, {'pr_number': 1, 'commits.author_email': 1}):
        pr_num = pr_doc.get('pr_number')
        if pr_num is None:
            continue
        pr_num = int(pr_num)
        keys = pr_to_authors.setdefault(pr_num, set())
        keys.update(_extract_commit_author_keys_from_pr_doc(pr_doc))

    return {pr_num: sorted(list(keys)) for pr_num, keys in pr_to_authors.items()}


def _save_pr_commit_authors_map(pr_to_commit_authors: Dict[int, List[str]], output_path: str) -> None:
    """Save PR -> commit authors map as a JSON file."""
    if not output_path:
        return
    out_dir = os.path.dirname(output_path)
    if out_dir:
        os.makedirs(out_dir, exist_ok=True)
    serializable = {
        str(pr_num): authors
        for pr_num, authors in sorted(pr_to_commit_authors.items(), key=lambda x: int(x[0]))
    }
    with open(output_path, 'w', encoding='utf-8') as f:
        json.dump(serializable, f, indent=2, ensure_ascii=True)
    logger.info(f"Saved PR->commit-authors map to {output_path} ({len(serializable)} PRs)")


def _default_pr_commit_authors_map_path(repo_owner: str, repo_name: str) -> str:
    """Default JSON path for PR->commit-authors mapping."""
    filename = f"pr_commit_authors_map_{repo_owner}_{repo_name}.json"
    return os.path.join(DEFAULT_PR_COMMIT_AUTHORS_MAP_DIR, filename)


def _get_cached_pr_commit_authors_map(
    prs_source_collection: pymongo.collection.Collection,
    prs_with_files_collection: pymongo.collection.Collection,
    repo_owner: str,
    repo_name: str,
    output_path: Optional[str] = None,
) -> Dict[int, List[str]]:
    """
    Build PR->commit-authors map once per process/repo+db and reuse it.
    """
    cache_key = f"{prs_source_collection.database.name}:{repo_owner}/{repo_name}"
    cached = PR_COMMIT_AUTHORS_MAP_CACHE.get(cache_key)
    if cached is None:
        cached = _build_pr_commit_authors_map(prs_source_collection, prs_with_files_collection)
        PR_COMMIT_AUTHORS_MAP_CACHE[cache_key] = cached
        logger.info(
            f"Built and cached PR->commit-authors map for {len(cached)} PRs "
            f"({repo_owner}/{repo_name}, db={prs_source_collection.database.name})"
        )

    if output_path and cache_key not in PR_COMMIT_AUTHORS_MAP_SAVED:
        _save_pr_commit_authors_map(cached, output_path)
        PR_COMMIT_AUTHORS_MAP_SAVED.add(cache_key)

    return cached


def _normalize_author_key(value: Any) -> Optional[str]:
    """Normalize author key and exclude anonymized identifiers."""
    if not isinstance(value, str):
        return None
    key = value.strip().lower()
    if not key or key.startswith('anon_'):
        return None
    return key


def _build_author_pr_index_from_ml(
    ml_features_collection: pymongo.collection.Collection,
    prs_source_collection: pymongo.collection.Collection,
    prs_with_files_collection: pymongo.collection.Collection,
    ml_id_email_collection: pymongo.collection.Collection,
) -> Dict[str, List[Tuple[datetime, int]]]:
    """
    Build index from ML + PR collections:
    author_key -> list of (pr_created_at, pr_number) sorted asc.
    Uses commit author email only (`commit.author_email`).
    """
    _ = ml_id_email_collection  # kept for backward-compatible signature

    # Build PR-number -> commit-author keys map
    pr_keys_map: Dict[int, Set[str]] = {}

    for pr_doc in prs_source_collection.find({}, {'pr_number': 1, 'author': 1, 'commits': 1}):
        pr_num = pr_doc.get('pr_number')
        if pr_num is None:
            continue
        pr_num = int(pr_num)
        keys = pr_keys_map.setdefault(pr_num, set())
        for c in pr_doc.get('commits', []) or []:
            norm = _normalize_author_key(c.get('author_email'))
            if norm:
                keys.add(norm)

    for pr_doc in prs_with_files_collection.find({}, {'pr_number': 1, 'author': 1, 'commits': 1}):
        pr_num = pr_doc.get('pr_number')
        if pr_num is None:
            continue
        pr_num = int(pr_num)
        keys = pr_keys_map.setdefault(pr_num, set())
        for c in pr_doc.get('commits', []) or []:
            norm = _normalize_author_key(c.get('author_email'))
            if norm:
                keys.add(norm)

    author_index: Dict[str, List[Tuple[datetime, int]]] = {}
    cursor = ml_features_collection.find(
        {},
        {
            'pr_number': 1,
            'pr_created_at': 1,
            'author_login': 1,
            'author': 1
        }
    ).sort('pr_created_at', 1)

    for doc in cursor:
        created_at = _safe_parse_datetime(doc.get('pr_created_at'))
        if not created_at:
            continue

        keys = set()

        pr_num = doc.get('pr_number')
        if pr_num is None:
            continue

        # Use author keys collected from PR/commit data for this PR number.
        keys.update(pr_keys_map.get(int(pr_num), set()))

        for key in keys:
            author_index.setdefault(key, []).append((created_at, int(pr_num)))

    return author_index


def _load_author_pr_index_from_mongo(
    index_collection: pymongo.collection.Collection,
) -> Dict[str, List[Tuple[datetime, int]]]:
    """Load cached author->ordered PR list index from Mongo."""
    author_index: Dict[str, List[Tuple[datetime, int]]] = {}
    for doc in index_collection.find({}, {'_id': 1, 'prs': 1}):
        key = doc.get('_id')
        if key == '__meta__':
            continue
        prs = doc.get('prs', [])
        if not isinstance(key, str) or not isinstance(prs, list):
            continue

        pairs: List[Tuple[datetime, int]] = []
        for item in prs:
            if not isinstance(item, dict):
                continue
            created_at = _safe_parse_datetime(item.get('pr_created_at'))
            pr_num = item.get('pr_number')
            if created_at is None or pr_num is None:
                continue
            pairs.append((created_at, int(pr_num)))

        pairs.sort(key=lambda x: x[0])
        author_index[key] = pairs

    return author_index


def _save_author_pr_index_to_mongo(
    index_collection: pymongo.collection.Collection,
    author_index: Dict[str, List[Tuple[datetime, int]]],
) -> None:
    """Persist author->ordered PR list index to Mongo (one doc per author key)."""
    if not author_index:
        return

    # Replace full cache content so stale anonymous keys are removed.
    index_collection.delete_many({'_id': {'$ne': '__meta__'}})

    for author_key, prs in author_index.items():
        payload = {
            '_id': author_key,
            'prs': [
                {'pr_number': int(pr_num), 'pr_created_at': created_at.isoformat()}
                for created_at, pr_num in prs
            ],
            'updated_at': datetime.utcnow().isoformat()
        }
        index_collection.replace_one({'_id': author_key}, payload, upsert=True)

    index_collection.replace_one(
        {'_id': '__meta__'},
        {
            '_id': '__meta__',
            'cache_version': AUTHOR_PR_INDEX_CACHE_VERSION,
            'updated_at': datetime.utcnow().isoformat()
        },
        upsert=True
    )


def build_heterogeneous_graph_bottom_up(
    pr_number: int,
    repo_owner: str,
    repo_name: str,
    db_name: str = None,
    mongo_uri: str = "mongodb://localhost:27017/",
    stats_path: Optional[str] = None,
    use_file_file_edges: bool = False,
    use_embeddings: bool = False,
    use_imports: bool = False,
    disable_file_code_embedding: bool = False,
    n_similar_prs: int = 0,
    similar_pr_mode: str = "cosine",
    pr_commit_authors_map_output: Optional[str] = None,
    db: Optional[pymongo.database.Database] = None,
    pr_features_doc: Optional[Dict[str, Any]] = None,
    pr_raw_doc: Optional[Dict[str, Any]] = None,
    author_extractor: Optional[AuthorFeatureExtractor] = None,
    file_name_aliases: Optional[Dict[str, str]] = None,
) -> Optional[Dict[str, Any]]:
    """
    Build heterogeneous graph with BOTTOM-UP information flow
    
    Edge Direction Philosophy:
    - Traditional top-down: PR → Commit → File (broadcast from target)
    - Bottom-up (this script): File → Commit → PR (aggregate to target)
    
    Bottom-up advantages for bug prediction:
    1. Code features (files) flow upward to PR prediction
    2. Developer patterns (authors) inform PR risk assessment
    3. PR node aggregates ALL signals from code/developers
    4. More natural: "bugs come from code" → code informs PR
    
    Args:
        pr_number: PR number to build graph for
        repo_owner: Repository owner
        repo_name: Repository name
        db_name: MongoDB database name
        mongo_uri: MongoDB connection string
        stats_path: Path to feature statistics pickle file (optional, for normalization)
        use_file_file_edges: Whether to create file-file edges (default: False)
        use_embeddings: Whether to use text embeddings (default: False)
        use_imports: If True, fetch file content and parse imports (SLOW but accurate)
                     If False, use only same-directory for file-file edges (FAST)
        disable_file_code_embedding: If True, skip CodeBERT for file patches (use zeros)
        n_similar_prs: Number of related past PRs to link to the main PR (default: 0)
        similar_pr_mode: Related PR selection strategy:
            - "cosine": top-N by PR feature cosine similarity
            - "same_author_recent": latest prior PRs by same authors as target PR
            - "author_overlap_recent": highest author-overlap prior PRs, then most recent
        pr_commit_authors_map_output: Optional JSON path to export PR->commit_authors map
        db: An open database to use instead of connecting to mongo_uri. It is not closed here.
        pr_features_doc, pr_raw_doc: The target PR's ML_Features and PRs_With_Files documents, used
            instead of reading them from the database. The empirical study (study/real_pr.py) passes
            edited copies to build the graph of a smaller real PR. Both or neither.
        author_extractor: An AuthorFeatureExtractor to reuse, so that its cache of earlier authors'
            history is shared across many builds of the same PR.
        file_name_aliases: For the target PR only, older names of its files mapped to the file's
            name in pr_raw_doc['files'], so that a commit row under a file's old name links to it.
            Each commit then links to each file at most once. Graphs built from a PR's real change
            pass this (graph_building/real_change.py); None keeps the inherited behaviour exactly.

    Returns:
        Dictionary containing the heterogeneous graph with bottom-up edges
    """

    # Connect to MongoDB, unless the caller passes an open database
    own_client = db is None
    if own_client:
        client = pymongo.MongoClient(mongo_uri)
        db = client[db_name] if db_name else client['apache_kafka']
    else:
        client = db.client
    
    # Get collection names with fallback for ML_Features naming variants
    ml_collection, files_collection, _ = resolve_collection_names(db, repo_owner, repo_name)
    author_index_collection_name = f"Author_PR_Index_{repo_owner}_{repo_name}"
    prs_source_collection_name = f"PRs_{repo_owner}_{repo_name}"
    
    ml_features_collection = db[ml_collection]
    prs_with_files_collection = db[files_collection]
    # The author index is a derived cache; PRISM_WORK_DB keeps it out of the source database.
    work_db_name = os.getenv("PRISM_WORK_DB")
    author_index_collection = (client[work_db_name] if work_db_name else db)[author_index_collection_name]
    prs_source_collection = db[prs_source_collection_name]
    ml_id_email_collection = db['ML_Features_id_email']
    
    logger.info(f"Building BOTTOM-UP graph for PR #{pr_number} in {repo_owner}/{repo_name}")
    
    # Step 1: Fetch PR features (or take the caller's document)
    if (pr_features_doc is None) != (pr_raw_doc is None):
        raise ValueError("Pass both pr_features_doc and pr_raw_doc, or neither")
    pr_features = pr_features_doc if pr_features_doc is not None else \
        ml_features_collection.find_one({'pr_number': pr_number})
    if pr_features is None:
        logger.warning(f"PR #{pr_number} not found in ML_Features")
        return None

    # Step 2: Fetch PR raw data with commits and files (or take the caller's document)
    pr_raw_data = pr_raw_doc if pr_raw_doc is not None else \
        prs_with_files_collection.find_one({'pr_number': pr_number})
    if pr_raw_data is None:
        logger.warning(f"PR #{pr_number} not found in PRs_with_Files")
        return None

    # Extract commits from pr_raw_data (same as original script)
    commits = pr_raw_data.get('commits', [])
    if not commits:
        logger.warning(f"PR #{pr_number} has no commits")
        if own_client:
            client.close()
        return None
    
    # Extract files (deduplicated across commits)
    files_list = pr_raw_data.get('files', [])
    if not files_list:
        logger.warning(f"PR #{pr_number} has no file data")
        # Could still build graph without files if needed
    
    # Step 3: Extract unique authors with historical features
    if author_extractor is None:
        author_extractor = AuthorFeatureExtractor(db, repo_owner, repo_name)
    authors, author_id_to_idx, commit_to_author_mapping = author_extractor.extract_unique_authors_from_pr(
        pr_features, pr_raw_data
    )
    
    logger.info(f"Extracted {len(commits)} commits, {len(files_list)} files, {len(authors)} unique authors")
    
    # Step 4: Initialize node encoders
    if use_embeddings:
        from node_encoders_with_embedding import PRNodeEncoder, CommitNodeEncoder, FileNodeEncoder, AuthorNodeEncoder
        logger.info("Using node encoders WITH embeddings")
    else:
        from node_encoders import PRNodeEncoder, CommitNodeEncoder, FileNodeEncoder, AuthorNodeEncoder
        logger.info("Using node encoders WITHOUT embeddings")
    
    # Create encoders with optional feature normalization
    # If stats_path is provided, features will be normalized using dataset statistics
    pr_encoder = PRNodeEncoder(stats_path=stats_path)
    commit_encoder = CommitNodeEncoder(stats_path=stats_path)
    if use_embeddings:
        # Embedding encoder supports disabling code embeddings for faster runs/debugging.
        file_encoder = FileNodeEncoder(
            stats_path=stats_path,
            disable_code_embedding=disable_file_code_embedding
        )
    else:
        # Non-embedding encoder has no disable_code_embedding parameter.
        file_encoder = FileNodeEncoder(stats_path=stats_path)
    author_encoder = AuthorNodeEncoder(stats_path=stats_path)
    
    # Step 5: Encode node features
    pr_created_at = pr_features.get('pr_created_at') or pr_raw_data.get('createdAt')
    pr_node_features = pr_encoder.encode(pr_features)
    
    # Step 5b: Find related PRs (if requested)
    similar_pr_features = []
    similar_pr_edges = np.array([[], []], dtype=np.int64)
    similar_pr_numbers = []
    related_pr_selection_metadata: Dict[str, Any] = {
        'mode': None,
        'target_pr_number': int(pr_number),
        'target_pr_created_at': pr_created_at,
        'requested_n_similar_prs': int(n_similar_prs),
        'selected_count': 0,
        'selected': []
    }
    
    if n_similar_prs > 0:
        mode = (similar_pr_mode or "cosine").strip().lower()
        related_pr_selection_metadata['mode'] = mode
        logger.info(f"Searching for {n_similar_prs} related PRs (mode={mode})...")

        if mode == 'same_author_recent':
            target_time = _safe_parse_datetime(pr_created_at)
            author_keys: Set[str] = set()
            author_index: Dict[str, List[Tuple[datetime, int]]] = {}

            # Ensure author index cache exists for this repo/db whenever this mode is used.
            meta_doc = author_index_collection.find_one({'_id': '__meta__'}, {'cache_version': 1})
            cache_version = meta_doc.get('cache_version') if meta_doc else None
            if author_index_collection.estimated_document_count() > 0 and cache_version == AUTHOR_PR_INDEX_CACHE_VERSION:
                author_index = _load_author_pr_index_from_mongo(author_index_collection)
                logger.info(
                    f"Loaded cached author->PR index from {author_index_collection_name} "
                    f"({len(author_index)} authors)"
                )
            else:
                logger.info(
                    f"Author index missing/stale in {author_index_collection_name}; "
                    "building from ML_Features + commit authors and caching..."
                )
                author_index = _build_author_pr_index_from_ml(
                    ml_features_collection,
                    prs_source_collection,
                    prs_with_files_collection,
                    ml_id_email_collection
                )
                _save_author_pr_index_to_mongo(author_index_collection, author_index)
                logger.info(
                    f"Cached author->PR index in {author_index_collection_name} "
                    f"({len(author_index)} authors)"
                )

            # Commit-author-only strategy: overlap keys come from commit authors only.
            for c in pr_raw_data.get('commits', []) or []:
                norm = _normalize_author_key(c.get('author_email'))
                if norm:
                    author_keys.add(norm)

            if target_time and author_keys:
                picked_pr_numbers: Set[int] = set()
                candidate_overlap_counts: Dict[int, int] = {}
                matched_author_keys = 0
                keys_with_prior = 0
                for key in author_keys:
                    key_items = author_index.get(key, [])
                    if key_items:
                        matched_author_keys += 1

                    key_prior = 0
                    for cand_time, cand_pr in reversed(key_items):
                        cand_pr_int = int(cand_pr)
                        if cand_pr_int == pr_number:
                            continue
                        if cand_time >= target_time:
                            continue
                        picked_pr_numbers.add(cand_pr_int)
                        candidate_overlap_counts[cand_pr_int] = candidate_overlap_counts.get(cand_pr_int, 0) + 1
                        key_prior += 1

                    if key_prior > 0:
                        keys_with_prior += 1

                if picked_pr_numbers:
                    candidate_docs = list(ml_features_collection.find({'pr_number': {'$in': list(picked_pr_numbers)}}))
                else:
                    candidate_docs = []

                ranked = sorted(
                    candidate_docs,
                    key=lambda d: _safe_parse_datetime(d.get('pr_created_at')) or datetime.min,
                    reverse=True
                )[:n_similar_prs]

                for cand in ranked:
                    try:
                        similar_pr_features.append(pr_encoder.encode(cand))
                        similar_pr_numbers.append(cand.get('pr_number'))
                    except Exception:
                        continue

                related_pr_selection_metadata.update({
                    'target_author_keys_count': len(author_keys),
                    'author_keys_in_index': matched_author_keys,
                    'author_keys_with_prior': keys_with_prior,
                    'unique_prior_pr_candidates': len(picked_pr_numbers)
                })
                related_pr_selection_metadata['selected'] = [
                    {
                        'pr_number': int(c.get('pr_number')),
                        'pr_created_at': c.get('pr_created_at')
                    }
                    for c in ranked
                    if c.get('pr_number') is not None
                ]

                logger.info(
                    f"Found {len(similar_pr_features)} prior related PRs "
                    f"from {len(author_keys)} target authors"
                )
                if ranked:
                    preview = []
                    for cand in ranked[: min(5, len(ranked))]:
                        cand_pr = int(cand.get('pr_number') or -1)
                        cand_time = _safe_parse_datetime(cand.get('pr_created_at'))
                        overlap = candidate_overlap_counts.get(cand_pr, 0)
                        preview.append(
                            f"#{cand_pr}(overlap={overlap}, created_at={cand_time.isoformat() if cand_time else 'None'})"
                        )
                    logger.info("same_author_recent top candidates: " + ", ".join(preview))
                logger.info(
                    f"{mode} diagnostics: "
                    f"author_keys_total={len(author_keys)}, "
                    f"author_keys_in_index={matched_author_keys}, "
                    f"author_keys_with_prior={keys_with_prior}, "
                    f"unique_prior_pr_candidates={len(picked_pr_numbers)}"
                )
            else:
                logger.warning(f"Could not select {mode} PRs (missing target time or author keys)")
        elif mode == 'author_overlap_recent':
            target_time = _safe_parse_datetime(pr_created_at)
            map_output_path = pr_commit_authors_map_output or _default_pr_commit_authors_map_path(
                repo_owner, repo_name
            )
            pr_to_commit_authors = _get_cached_pr_commit_authors_map(
                prs_source_collection,
                prs_with_files_collection,
                repo_owner,
                repo_name,
                output_path=map_output_path,
            )
            target_author_list = pr_to_commit_authors.get(int(pr_number), [])
            target_authors = set(target_author_list)

            # Fallback: use current PR raw commits if map is missing this PR.
            if not target_authors:
                for c in pr_raw_data.get('commits', []) or []:
                    norm = _normalize_author_key(c.get('author_email'))
                    if norm:
                        target_authors.add(norm)
                target_author_list = sorted(list(target_authors))

            if target_time and target_authors:
                candidate_pr_numbers = [p for p in pr_to_commit_authors.keys() if int(p) != int(pr_number)]
                candidate_times: Dict[int, datetime] = {}

                if candidate_pr_numbers:
                    for doc in ml_features_collection.find(
                        {'pr_number': {'$in': candidate_pr_numbers}},
                        {'pr_number': 1, 'pr_created_at': 1}
                    ):
                        cand_pr = doc.get('pr_number')
                        if cand_pr is None:
                            continue
                        cand_time = _safe_parse_datetime(doc.get('pr_created_at'))
                        if cand_time and cand_time < target_time:
                            candidate_times[int(cand_pr)] = cand_time

                ranked_candidates: List[Tuple[int, int, datetime]] = []
                for cand_pr, cand_time in candidate_times.items():
                    cand_authors = set(pr_to_commit_authors.get(int(cand_pr), []))
                    overlap_count = len(target_authors.intersection(cand_authors))
                    if overlap_count > 0:
                        ranked_candidates.append((int(cand_pr), overlap_count, cand_time))

                ranked_candidates.sort(key=lambda x: (x[1], x[2]), reverse=True)
                selected = ranked_candidates[:n_similar_prs]
                selected_pr_numbers = [item[0] for item in selected]

                if selected_pr_numbers:
                    selected_docs = list(
                        ml_features_collection.find({'pr_number': {'$in': selected_pr_numbers}})
                    )
                    docs_by_pr = {
                        int(d.get('pr_number')): d
                        for d in selected_docs
                        if d.get('pr_number') is not None
                    }

                    for cand_pr in selected_pr_numbers:
                        cand_doc = docs_by_pr.get(int(cand_pr))
                        if not cand_doc:
                            continue
                        try:
                            similar_pr_features.append(pr_encoder.encode(cand_doc))
                            similar_pr_numbers.append(int(cand_pr))
                        except Exception:
                            continue

                related_pr_selection_metadata.update({
                    'target_commit_authors': target_author_list,
                    'target_commit_authors_count': len(target_author_list),
                    'prior_candidates_count': len(candidate_times),
                    'overlap_candidates_count': len(ranked_candidates)
                })
                related_pr_selection_metadata['selected'] = [
                    {
                        'pr_number': int(cand_pr),
                        'overlap_count': int(overlap_count),
                        'pr_created_at': cand_time.isoformat()
                    }
                    for cand_pr, overlap_count, cand_time in selected
                ]

                logger.info(
                    f"Built PR->commit-authors map for {len(pr_to_commit_authors)} PRs; "
                    f"target PR has {len(target_author_list)} commit authors"
                )
                logger.info(
                    f"author_overlap_recent diagnostics: "
                    f"prior_candidates={len(candidate_times)}, "
                    f"overlap_candidates={len(ranked_candidates)}, "
                    f"selected={len(similar_pr_numbers)}"
                )
            else:
                logger.warning(
                    "Could not select author_overlap_recent PRs "
                    "(missing target timestamp or commit authors)"
                )
        elif mode == 'cosine':
            query = {'pr_number': {'$ne': pr_number}}
            if pr_created_at:
                query['pr_created_at'] = {'$lt': pr_created_at}

            candidates_cursor = ml_features_collection.find(query).sort('pr_created_at', -1).limit(5000)
            cand_vecs = []
            cand_pr_numbers = []

            target_vec = np.array(pr_node_features)
            target_norm = np.linalg.norm(target_vec)

            for cand in candidates_cursor:
                try:
                    cand_vecs.append(pr_encoder.encode(cand))
                    cand_pr_numbers.append(cand.get('pr_number'))
                except Exception:
                    continue

            if cand_vecs:
                cand_matrix = np.array(cand_vecs)
                cand_norms = np.linalg.norm(cand_matrix, axis=1)
                cand_norms[cand_norms == 0] = 1e-10
                if target_norm == 0:
                    target_norm = 1e-10

                sims = np.dot(cand_matrix, target_vec) / (cand_norms * target_norm)
                k = min(len(sims), n_similar_prs)
                top_k_indices = np.argsort(sims)[-k:][::-1]

                logger.info(f"Found {k} similar PRs (max sim: {sims[top_k_indices[0]]:.4f})")
                for idx in top_k_indices:
                    similar_pr_features.append(cand_vecs[idx])
                    similar_pr_numbers.append(cand_pr_numbers[idx])

                related_pr_selection_metadata['selected'] = [
                    {
                        'pr_number': int(cand_pr_numbers[idx]),
                        'cosine_similarity': float(sims[idx])
                    }
                    for idx in top_k_indices
                    if cand_pr_numbers[idx] is not None
                ]
        else:
            logger.warning(
                f"Unsupported similar_pr_mode='{similar_pr_mode}'. "
                "Skipping additional PR selection."
            )

        if similar_pr_features:
            src, dst = [], []
            for i in range(len(similar_pr_features)):
                sim_node_idx = i + 1
                src.extend([sim_node_idx, 0])
                dst.extend([0, sim_node_idx])
            similar_pr_edges = np.array([src, dst], dtype=np.int64)
        related_pr_selection_metadata['selected_count'] = len(similar_pr_numbers)

    # Expand graph to include all selected related PR subgraphs (commits/files/authors).
    related_unique_pr_numbers: List[int] = []
    seen_related: Set[int] = set()
    for cand_pr in similar_pr_numbers:
        if cand_pr is None:
            continue
        cand_pr_int = int(cand_pr)
        if cand_pr_int == int(pr_number) or cand_pr_int in seen_related:
            continue
        seen_related.add(cand_pr_int)
        related_unique_pr_numbers.append(cand_pr_int)

    pr_node_numbers = [int(pr_number)] + related_unique_pr_numbers

    # Only related PRs need reading here: the target's documents are set just below either way.
    feature_docs = list(
        ml_features_collection.find(
            {'pr_number': {'$in': pr_node_numbers}}
        )
    ) if related_unique_pr_numbers else []
    pr_features_by_number: Dict[int, Dict[str, Any]] = {
        int(d.get('pr_number')): d
        for d in feature_docs
        if d.get('pr_number') is not None
    }
    pr_features_by_number[int(pr_number)] = pr_features

    raw_docs = list(
        prs_with_files_collection.find(
            {'pr_number': {'$in': pr_node_numbers}}
        )
    ) if related_unique_pr_numbers else []
    pr_raw_by_number: Dict[int, Dict[str, Any]] = {
        int(d.get('pr_number')): d
        for d in raw_docs
        if d.get('pr_number') is not None
    }
    pr_raw_by_number[int(pr_number)] = pr_raw_data

    final_pr_numbers: List[int] = []
    pr_feature_matrix: List[np.ndarray] = []
    for curr_pr in pr_node_numbers:
        curr_doc = pr_features_by_number.get(int(curr_pr))
        if curr_doc is None:
            logger.warning(f"Skipping PR node #{curr_pr}: missing ML features")
            continue
        try:
            pr_feature_matrix.append(pr_encoder.encode(curr_doc))
            final_pr_numbers.append(int(curr_pr))
        except Exception as exc:
            logger.warning(f"Skipping PR node #{curr_pr}: PR encoding failed ({exc})")

    if not final_pr_numbers or int(pr_number) not in final_pr_numbers:
        logger.warning(f"Target PR #{pr_number} PR-node encoding failed; cannot build graph")
        if own_client:
            client.close()
        return None

    target_pr_idx = final_pr_numbers.index(int(pr_number))
    if target_pr_idx != 0:
        # Ensure target PR remains node 0 for backward compatibility.
        final_pr_numbers[0], final_pr_numbers[target_pr_idx] = final_pr_numbers[target_pr_idx], final_pr_numbers[0]
        pr_feature_matrix[0], pr_feature_matrix[target_pr_idx] = pr_feature_matrix[target_pr_idx], pr_feature_matrix[0]

    # Rebuild PR↔PR edges so every related PR connects to the target PR node 0.
    if len(final_pr_numbers) > 1:
        src, dst = [], []
        for pr_idx in range(1, len(final_pr_numbers)):
            src.extend([pr_idx, 0])
            dst.extend([0, pr_idx])
        similar_pr_edges = np.array([src, dst], dtype=np.int64)
    else:
        similar_pr_edges = np.array([[], []], dtype=np.int64)

    related_pr_selection_metadata['selected_count'] = max(0, len(final_pr_numbers) - 1)

    # Step 6: Encode and merge node/edge data from each selected PR subgraph.
    from edge_builders import (
        FileToCommitEdgeBuilder,
        FileToFileEdgeBuilder,
        reverse_edge_index
    )

    def _append_edge_lists(dst_src: List[int], dst_tgt: List[int], edge_index: np.ndarray,
                           src_offset: int = 0, tgt_offset: int = 0) -> None:
        if edge_index is None or edge_index.size == 0:
            return
        dst_src.extend((edge_index[0] + src_offset).tolist())
        dst_tgt.extend((edge_index[1] + tgt_offset).tolist())

    def _build_edge_index(src: List[int], dst: List[int]) -> np.ndarray:
        if not src:
            return np.array([[], []], dtype=np.int64)
        return np.array([src, dst], dtype=np.int64)

    file_to_commit_builder = FileToCommitEdgeBuilder()
    file_to_file_builder = FileToFileEdgeBuilder(
        use_imports=use_imports,
        use_directory_structure=True
    )

    commit_node_features: List[np.ndarray] = []
    file_node_features: List[np.ndarray] = []
    author_node_features: List[np.ndarray] = []
    file_patches: List[str] = []
    file_names: List[str] = []
    author_identifiers: List[str] = []
    # Which PR subgraph each node came from (0 = the target PR, 1.. = related PRs), so that
    # explanations can tell the target's own commits, files and authors from its context.
    commit_owner: List[int] = []
    file_owner: List[int] = []
    author_owner: List[int] = []
    author_is_pr_author: List[int] = []

    file_to_commit_src: List[int] = []
    file_to_commit_dst: List[int] = []
    commit_to_pr_src: List[int] = []
    commit_to_pr_dst: List[int] = []
    author_to_commit_src: List[int] = []
    author_to_commit_dst: List[int] = []
    author_to_pr_src: List[int] = []
    author_to_pr_dst: List[int] = []
    file_to_file_src: List[int] = []
    file_to_file_dst: List[int] = []

    for pr_idx, curr_pr in enumerate(final_pr_numbers):
        curr_features = pr_features_by_number.get(int(curr_pr))
        curr_raw = pr_raw_by_number.get(int(curr_pr))
        if curr_features is None or curr_raw is None:
            logger.warning(f"Skipping PR subgraph #{curr_pr}: missing feature/raw data")
            continue

        curr_commits = curr_raw.get('commits', []) or []
        curr_files = curr_raw.get('files', []) or []

        curr_authors, _, curr_commit_to_author = author_extractor.extract_unique_authors_from_pr(
            curr_features, curr_raw
        )

        commit_offset = len(commit_node_features)
        file_offset = len(file_node_features)
        author_offset = len(author_node_features)

        for i, commit in enumerate(curr_commits):
            commit_features = commit_encoder.encode(
                commit,
                commit_position=i,
                total_commits=len(curr_commits),
                pr_created_at=curr_features.get('pr_created_at') or curr_raw.get('createdAt')
            )
            commit_node_features.append(commit_features)
            commit_owner.append(pr_idx)
            commit_to_pr_src.append(commit_offset + i)
            commit_to_pr_dst.append(pr_idx)

        for file_data in curr_files:
            file_features = file_encoder.encode(file_data)
            file_node_features.append(file_features)
            file_patches.append(file_data.get('patch', ''))
            file_names.append(file_data.get('filename', file_data.get('path', '')))
            file_owner.append(pr_idx)

        for author in curr_authors:
            author_features = author_encoder.encode(author)
            author_node_features.append(author_features)
            author_identifiers.append(author.get('identifier', ''))
            author_owner.append(pr_idx)
            author_is_pr_author.append(int(bool(author.get('is_pr_author', False))))

        for local_commit_idx, local_author_idx in curr_commit_to_author.items():
            author_to_commit_src.append(author_offset + int(local_author_idx))
            author_to_commit_dst.append(commit_offset + int(local_commit_idx))

        pr_author_local_idx = None
        for author in curr_authors:
            if author.get('is_pr_author', False):
                pr_author_local_idx = int(author.get('node_index', -1))
                break
        if pr_author_local_idx is not None and pr_author_local_idx >= 0:
            author_to_pr_src.append(author_offset + pr_author_local_idx)
            author_to_pr_dst.append(pr_idx)

        file_path_to_idx = {
            f.get('filename', f.get('path', '')): i
            for i, f in enumerate(curr_files)
        }
        aliases = file_name_aliases if (file_name_aliases is not None and pr_idx == 0) else None
        commit_to_files_mapping: List[List[int]] = []
        for commit in curr_commits:
            commit_files = commit.get('files', []) or []
            file_indices: List[int] = []
            for cf in commit_files:
                file_path = cf.get('filename', cf.get('path', ''))
                if aliases is not None and file_path not in file_path_to_idx:
                    file_path = aliases.get(file_path, file_path)
                if file_path in file_path_to_idx:
                    index = file_path_to_idx[file_path]
                    if aliases is None or index not in file_indices:
                        file_indices.append(index)
            commit_to_files_mapping.append(file_indices)

        local_file_to_commit = file_to_commit_builder.build_edges(commit_to_files_mapping)
        _append_edge_lists(
            file_to_commit_src,
            file_to_commit_dst,
            local_file_to_commit,
            src_offset=file_offset,
            tgt_offset=commit_offset
        )

        if use_file_file_edges and len(curr_files) > 1:
            if use_imports:
                logger.info(f"Fetching file content from GitHub for {len(curr_files)} files (PR #{curr_pr})...")
                fetcher = FileContentFetcher()
                try:
                    blob_urls = {}
                    for i, file_data in enumerate(curr_files):
                        blob_url = file_data.get('blob_url')
                        if blob_url:
                            blob_urls[i] = blob_url
                    file_codes = fetcher.fetch_multiple_files(blob_urls) if blob_urls else {}
                    logger.info(f"Successfully fetched {len(file_codes)}/{len(blob_urls)} files (PR #{curr_pr})")
                finally:
                    fetcher.close()
            else:
                file_codes = {}

            local_file_to_file = file_to_file_builder.build_edges(
                files=curr_files,
                file_codes=file_codes
            )
            _append_edge_lists(
                file_to_file_src,
                file_to_file_dst,
                local_file_to_file,
                src_offset=file_offset,
                tgt_offset=file_offset
            )

    file_to_commit_edges = _build_edge_index(file_to_commit_src, file_to_commit_dst)
    commit_to_pr_edges = _build_edge_index(commit_to_pr_src, commit_to_pr_dst)
    author_to_commit_edges = _build_edge_index(author_to_commit_src, author_to_commit_dst)
    author_to_pr_edges = _build_edge_index(author_to_pr_src, author_to_pr_dst)
    file_to_file_edges = _build_edge_index(file_to_file_src, file_to_file_dst)

    commit_to_file_edges = reverse_edge_index(file_to_commit_edges)
    pr_to_commit_edges = reverse_edge_index(commit_to_pr_edges)
    commit_to_author_edges = reverse_edge_index(author_to_commit_edges)
    pr_to_author_edges = reverse_edge_index(author_to_pr_edges)
    
    # Step 7: Construct graph with TUPLE KEYS and BIDIRECTIONAL relations
    graph = {
        'pr_number': pr_number,
        'repo_owner': repo_owner,
        'repo_name': repo_name,
        'pr_created_at': pr_created_at,
        'label': int(pr_features.get('is_buggy', 0)),
        'graph_version': '5.0-bidirectional-bottom-up-expanded-related-prs',
        'related_pr_selection': related_pr_selection_metadata,
        
        # Node features
        'pr': {
            'x': np.array(pr_feature_matrix, dtype=np.float32),
            'num_nodes': len(pr_feature_matrix),
            'pr_numbers': final_pr_numbers
        },
        'commit': {
            'x': np.array(commit_node_features, dtype=np.float32) if commit_node_features else np.array([]),
            'num_nodes': len(commit_node_features),
            'owner_pr': commit_owner
        },
        'file': {
            'x': np.array(file_node_features, dtype=np.float32) if file_node_features else np.array([]),
            'num_nodes': len(file_node_features),
            'patch': file_patches,
            'filenames': file_names,
            'owner_pr': file_owner
        },
        'author': {
            'x': np.array(author_node_features, dtype=np.float32) if author_node_features else np.array([]),
            'num_nodes': len(author_node_features),
            'identifiers': author_identifiers,
            'owner_pr': author_owner,
            'is_pr_author': author_is_pr_author
        },
        
        # BOTTOM-UP EDGES + REVERSE RELATIONS
        # Information flows FROM code/developers TO PR, plus reverse edges for symmetry
        # Using TUPLE KEYS for PyTorch Geometric compatibility
        # Format: ('source_node_type', 'relation_name', 'target_node_type')
        
        ('file', 'modified_by', 'commit'): {
            'edge_index': file_to_commit_edges
        },
        ('commit', 'rev_modified_by', 'file'): {
            'edge_index': commit_to_file_edges
        },
        ('commit', 'belongs_to', 'pr'): {
            'edge_index': commit_to_pr_edges
        },
        ('pr', 'rev_belongs_to', 'commit'): {
            'edge_index': pr_to_commit_edges
        },
        ('author', 'authored', 'commit'): {
            'edge_index': author_to_commit_edges
        },
        ('commit', 'rev_authored', 'author'): {
            'edge_index': commit_to_author_edges
        },
        ('author', 'created', 'pr'): {
            'edge_index': author_to_pr_edges
        },
        ('pr', 'rev_created', 'author'): {
            'edge_index': pr_to_author_edges
        },
        ('file', 'relates_to', 'file'): {
            'edge_index': file_to_file_edges
        },
        ('pr', 'similar_to', 'pr'): {
            'edge_index': similar_pr_edges
        },
    }
    
    # Log edge counts
    logger.info(f"✅ BOTTOM-UP graph built successfully for PR #{pr_number}")
    logger.info(f"   Nodes: PR={graph['pr']['num_nodes']}, "
                f"Commits={graph['commit']['num_nodes']}, "
                f"Files={graph['file']['num_nodes']}, "
                f"Authors={graph['author']['num_nodes']}")
    logger.info(f"   Bottom-Up Edges: "
                f"File→Commit={file_to_commit_edges.shape[1]}, "
                f"Commit→PR={commit_to_pr_edges.shape[1]}, "
                f"Author→Commit={author_to_commit_edges.shape[1]}, "
                f"Author→PR={author_to_pr_edges.shape[1]}, "
                f"File↔File={file_to_file_edges.shape[1]}, "
                f"PR↔PR={similar_pr_edges.shape[1]}")
    logger.info(f"   Reverse Edges: "
                f"Commit→File={commit_to_file_edges.shape[1]}, "
                f"PR→Commit={pr_to_commit_edges.shape[1]}, "
                f"Commit→Author={commit_to_author_edges.shape[1]}, "
                f"PR→Author={pr_to_author_edges.shape[1]}")

    # A client opened here is closed here; a database passed in belongs to the caller.
    if own_client:
        client.close()
    return graph


# Command-line interface
if __name__ == "__main__":
    import argparse
    
    parser = argparse.ArgumentParser(description='Build heterogeneous graph with bottom-up edges for a single PR')
    parser.add_argument('--pr-number', type=int, required=True, help='PR number')
    parser.add_argument('--repo-owner', type=str, default='apache', help='Repository owner')
    parser.add_argument('--repo-name', type=str, default='kafka', help='Repository name')
    parser.add_argument('--db-name', type=str, default='prism_kafka_test', help='MongoDB database name')
    parser.add_argument('--use-file-edges', action='store_true', help='Include file-file edges')
    parser.add_argument('--use-embeddings', action='store_true', help='Use text embeddings')
    parser.add_argument('--disable-file-code-embedding', action='store_true',
                        help='Skip CodeBERT for file patches (use zeros)')
    parser.add_argument('--n-similar-prs', type=int, default=0, help='Number of similar PRs to link')
    parser.add_argument('--similar-pr-mode', type=str, default='cosine',
                        choices=['cosine', 'same_author_recent', 'author_overlap_recent'],
                        help='How to choose related PRs')
    parser.add_argument('--pr-commit-authors-map-output', type=str, default=None,
                        help='Optional JSON output path for PR->commit_authors map')
    parser.add_argument('--output', type=str, help='Path to save the graph (pickle format)')
    
    args = parser.parse_args()
    
    graph = build_heterogeneous_graph_bottom_up(
        pr_number=args.pr_number,
        repo_owner=args.repo_owner,
        repo_name=args.repo_name,
        db_name=args.db_name,
        use_file_file_edges=args.use_file_edges,
        use_embeddings=args.use_embeddings,
        disable_file_code_embedding=args.disable_file_code_embedding,
        n_similar_prs=args.n_similar_prs,
        similar_pr_mode=args.similar_pr_mode,
        pr_commit_authors_map_output=args.pr_commit_authors_map_output
    )
    
    if graph:
        if args.output:
            out_dir = os.path.dirname(args.output)
            if out_dir:
                os.makedirs(out_dir, exist_ok=True)
            with open(args.output, 'wb') as f:
                pickle.dump(graph, f)
            print(f"\n✅ Graph saved to {args.output}")

        print("\n✅ Graph built successfully!")
        print(f"\nGraph Structure:")
        print(f"  Version: {graph.get('graph_version', 'N/A')}")
        print(f"  Nodes: PR={graph['pr']['num_nodes']}, "
              f"Commits={graph['commit']['num_nodes']}, "
              f"Files={graph['file']['num_nodes']}, "
              f"Authors={graph['author']['num_nodes']}")
        print(f"\n  Bottom-Up + Reverse Edges:")
        print(f"    File → Commit: {graph[('file', 'modified_by', 'commit')]['edge_index'].shape[1]}")
        print(f"    Commit → File: {graph[('commit', 'rev_modified_by', 'file')]['edge_index'].shape[1]}")
        print(f"    Commit → PR: {graph[('commit', 'belongs_to', 'pr')]['edge_index'].shape[1]}")
        print(f"    PR → Commit: {graph[('pr', 'rev_belongs_to', 'commit')]['edge_index'].shape[1]}")
        print(f"    Author → Commit: {graph[('author', 'authored', 'commit')]['edge_index'].shape[1]}")
        print(f"    Commit → Author: {graph[('commit', 'rev_authored', 'author')]['edge_index'].shape[1]}")
        print(f"    Author → PR: {graph[('author', 'created', 'pr')]['edge_index'].shape[1]}")
        print(f"    PR → Author: {graph[('pr', 'rev_created', 'author')]['edge_index'].shape[1]}")
        print(f"    File ↔ File: {graph[('file', 'relates_to', 'file')]['edge_index'].shape[1]}")
        print(f"    PR ↔ PR (Similar): {graph[('pr', 'similar_to', 'pr')]['edge_index'].shape[1]}")
    else:
        print("❌ Failed to build graph")
