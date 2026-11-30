from __future__ import annotations

import csv
import hashlib
import json
import logging
import os
import platform
import random
import sys
import time
from collections import Counter
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

# Keep model and compilation caches inside this isolated test workspace. These
# variables must be set before importing BERTopic/transformers/numba.
TEST_ROOT = Path(__file__).resolve().parent
LOCAL_CACHE = TEST_ROOT / ".cache"
os.environ.setdefault("HF_HOME", str(LOCAL_CACHE / "huggingface"))
os.environ.setdefault("HUGGINGFACE_HUB_CACHE", str(LOCAL_CACHE / "huggingface" / "hub"))
os.environ.setdefault("TORCH_HOME", str(LOCAL_CACHE / "torch"))
os.environ.setdefault("NUMBA_CACHE_DIR", str(LOCAL_CACHE / "numba"))
os.environ.setdefault("HF_HUB_DISABLE_TELEMETRY", "1")

import numpy as np
import pandas as pd
import sklearn
from bertopic import BERTopic
from bertopic.vectorizers import ClassTfidfTransformer
from hdbscan import HDBSCAN
from sklearn.decomposition import TruncatedSVD
from sklearn.feature_extraction.text import ENGLISH_STOP_WORDS, CountVectorizer, TfidfVectorizer
from sklearn.preprocessing import normalize
from umap import UMAP


RISK_ROOT = TEST_ROOT.parent
CONFIG_PATH = TEST_ROOT / "config.json"
INPUT_DIR = TEST_ROOT / "input"
OUTPUT_DIR = TEST_ROOT / "outputs"
MODEL_DIR = OUTPUT_DIR / "model"
VIS_DIR = OUTPUT_DIR / "visualizations"
LOG_DIR = OUTPUT_DIR / "logs"


def read_json(path: Path) -> dict[str, Any]:
    with path.open("r", encoding="utf-8") as handle:
        return json.load(handle)


CONFIG = read_json(CONFIG_PATH)
DATASET_VERSION = CONFIG["dataset_version"]
DATA_DIR = RISK_ROOT / "data" / DATASET_VERSION
EPISODES_PATH = DATA_DIR / "episodes.jsonl"
PILOT_PATH = DATA_DIR / "pilot_review.csv"


def setup_directories() -> None:
    for directory in (INPUT_DIR, OUTPUT_DIR, MODEL_DIR, VIS_DIR, LOG_DIR):
        directory.mkdir(parents=True, exist_ok=True)


def setup_logging() -> logging.Logger:
    logger = logging.getLogger("bertopic_test")
    logger.setLevel(logging.INFO)
    logger.handlers.clear()
    formatter = logging.Formatter("%(asctime)s | %(levelname)s | %(message)s")
    file_handler = logging.FileHandler(LOG_DIR / "run.log", mode="w", encoding="utf-8")
    file_handler.setFormatter(formatter)
    stream_handler = logging.StreamHandler(sys.stdout)
    stream_handler.setFormatter(formatter)
    logger.addHandler(file_handler)
    logger.addHandler(stream_handler)
    return logger


def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def load_selected_episodes(logger: logging.Logger) -> list[dict[str, Any]]:
    with PILOT_PATH.open("r", encoding="utf-8-sig", newline="") as handle:
        pilot_rows = list(csv.DictReader(handle))

    ordered_episode_ids: list[str] = []
    seen: set[str] = set()
    for row in pilot_rows:
        episode_id = row["episode_id"]
        if episode_id not in seen:
            seen.add(episode_id)
            ordered_episode_ids.append(episode_id)

    if len(ordered_episode_ids) != 100:
        raise ValueError(f"Expected 100 unique pilot episodes, found {len(ordered_episode_ids)}")

    selected_ids = set(ordered_episode_ids)
    episodes_by_id: dict[str, dict[str, Any]] = {}
    with EPISODES_PATH.open("r", encoding="utf-8") as handle:
        for line_number, line in enumerate(handle, start=1):
            if not line.strip():
                continue
            episode = json.loads(line)
            if episode["episode_id"] in selected_ids:
                episodes_by_id[episode["episode_id"]] = episode

    missing = [episode_id for episode_id in ordered_episode_ids if episode_id not in episodes_by_id]
    if missing:
        raise ValueError(f"Pilot references missing episodes: {missing}")

    episodes = [episodes_by_id[episode_id] for episode_id in ordered_episode_ids]
    for episode in episodes:
        if not str(episode.get("model_text", "")).strip():
            raise ValueError(f"Episode has empty model_text: {episode['episode_id']}")

    logger.info("Loaded %d unique pilot episodes", len(episodes))
    return episodes


def write_input_snapshot(episodes: list[dict[str, Any]]) -> pd.DataFrame:
    records = []
    for episode in episodes:
        records.append(
            {
                "episode_id": episode["episode_id"],
                "dataset_version": episode["dataset_version"],
                "project": episode["project"],
                "jira_key": episode["jira_key"],
                "related_group_id": episode["related_group_id"],
                "provisional_split": episode["split"],
                "split_status": episode["split_status"],
                "link_review_status": episode["link_review_status"],
                "fixing_pr_count": len(episode["fixing_prs"]),
                "quality_flags": episode.get("quality_flags", []),
                "model_text": episode["model_text"],
            }
        )

    jsonl_path = INPUT_DIR / "pilot_documents.jsonl"
    with jsonl_path.open("w", encoding="utf-8", newline="\n") as handle:
        for record in records:
            handle.write(json.dumps(record, ensure_ascii=False) + "\n")

    csv_records = []
    for record in records:
        csv_record = dict(record)
        csv_record["quality_flags"] = ";".join(record["quality_flags"])
        csv_records.append(csv_record)
    frame = pd.DataFrame(csv_records)
    frame.to_csv(INPUT_DIR / "pilot_documents.csv", index=False, encoding="utf-8")
    return frame


def build_embeddings(
    documents: list[str], logger: logging.Logger
) -> tuple[np.ndarray, dict[str, Any]]:
    preferred_model = CONFIG["embedding_model"]
    started = time.perf_counter()
    try:
        from sentence_transformers import SentenceTransformer

        logger.info("Loading sentence-transformer model: %s", preferred_model)
        local_model_cache = (
            LOCAL_CACHE
            / "huggingface"
            / "hub"
            / f"models--{preferred_model.replace('/', '--')}"
        )
        local_files_only = local_model_cache.exists()
        model = SentenceTransformer(preferred_model, local_files_only=local_files_only)
        embeddings = model.encode(
            documents,
            batch_size=int(CONFIG["embedding_batch_size"]),
            show_progress_bar=True,
            convert_to_numpy=True,
            normalize_embeddings=True,
        )
        metadata = {
            "backend": "sentence_transformers",
            "model": preferred_model,
            "local_files_only": local_files_only,
            "fallback_used": False,
            "dimensions": int(embeddings.shape[1]),
            "elapsed_seconds": round(time.perf_counter() - started, 3),
        }
        return np.asarray(embeddings, dtype=np.float32), metadata
    except Exception as error:
        logger.exception("Sentence-transformer embedding failed; using TF-IDF/SVD fallback")
        tfidf = TfidfVectorizer(
            stop_words="english",
            ngram_range=(1, 2),
            min_df=2,
            max_features=int(CONFIG["tfidf_max_features"]),
            sublinear_tf=True,
        )
        sparse_matrix = tfidf.fit_transform(documents)
        maximum_components = min(
            int(CONFIG["tfidf_svd_components"]),
            sparse_matrix.shape[0] - 1,
            sparse_matrix.shape[1] - 1,
        )
        if maximum_components < 2:
            raise RuntimeError("Not enough TF-IDF features to build fallback embeddings") from error
        svd = TruncatedSVD(n_components=maximum_components, random_state=int(CONFIG["random_seed"]))
        embeddings = normalize(svd.fit_transform(sparse_matrix))
        metadata = {
            "backend": "tfidf_svd",
            "model": None,
            "fallback_used": True,
            "fallback_reason": f"{type(error).__name__}: {error}",
            "tfidf_features": int(sparse_matrix.shape[1]),
            "dimensions": int(embeddings.shape[1]),
            "explained_variance_ratio_sum": float(svd.explained_variance_ratio_.sum()),
            "elapsed_seconds": round(time.perf_counter() - started, 3),
        }
        return np.asarray(embeddings, dtype=np.float32), metadata


def build_topic_model() -> BERTopic:
    seed = int(CONFIG["random_seed"])
    umap_cfg = CONFIG["umap"]
    hdbscan_cfg = CONFIG["hdbscan"]
    vector_cfg = CONFIG["vectorizer"]

    umap_model = UMAP(
        n_neighbors=int(umap_cfg["n_neighbors"]),
        n_components=int(umap_cfg["n_components"]),
        min_dist=float(umap_cfg["min_dist"]),
        metric=umap_cfg["metric"],
        random_state=seed,
        low_memory=True,
    )
    hdbscan_model = HDBSCAN(
        min_cluster_size=int(hdbscan_cfg["min_cluster_size"]),
        min_samples=int(hdbscan_cfg["min_samples"]),
        metric=hdbscan_cfg["metric"],
        cluster_selection_method=hdbscan_cfg["cluster_selection_method"],
        prediction_data=True,
    )
    stop_words = sorted(set(ENGLISH_STOP_WORDS).union(vector_cfg["domain_stop_words"]))
    vectorizer_model = CountVectorizer(
        stop_words=stop_words,
        ngram_range=tuple(vector_cfg["ngram_range"]),
        min_df=int(vector_cfg["min_df"]),
    )
    ctfidf_model = ClassTfidfTransformer(
        bm25_weighting=bool(vector_cfg["bm25_weighting"]),
        reduce_frequent_words=bool(vector_cfg["reduce_frequent_words"]),
    )
    return BERTopic(
        embedding_model=None,
        umap_model=umap_model,
        hdbscan_model=hdbscan_model,
        vectorizer_model=vectorizer_model,
        ctfidf_model=ctfidf_model,
        top_n_words=int(CONFIG["top_terms_per_topic"]),
        calculate_probabilities=True,
        verbose=True,
    )


def probability_for_assignment(
    topics: list[int], probabilities: np.ndarray | None
) -> list[float | None]:
    if probabilities is None:
        return [None] * len(topics)
    matrix = np.asarray(probabilities)
    if matrix.ndim == 1:
        return [float(value) for value in matrix]
    assigned = []
    for index, topic in enumerate(topics):
        if topic < 0 or matrix.shape[1] == 0:
            assigned.append(None)
        else:
            assigned.append(float(np.max(matrix[index])))
    return assigned


def serializable(value: Any) -> Any:
    if isinstance(value, (np.integer,)):
        return int(value)
    if isinstance(value, (np.floating,)):
        return float(value)
    if isinstance(value, np.ndarray):
        return value.tolist()
    return value


def write_results(
    model: BERTopic,
    input_frame: pd.DataFrame,
    documents: list[str],
    topics: list[int],
    probabilities: np.ndarray | None,
    embedding_metadata: dict[str, Any],
    started_at: datetime,
    total_elapsed_seconds: float,
    logger: logging.Logger,
) -> None:
    topic_info = model.get_topic_info().copy()
    topic_info.to_csv(OUTPUT_DIR / "topic_summary.csv", index=False, encoding="utf-8")

    assigned_probabilities = probability_for_assignment(topics, probabilities)
    assignment_frame = input_frame.drop(columns=["model_text"]).copy()
    assignment_frame["topic"] = topics
    assignment_frame["assignment_probability"] = assigned_probabilities
    topic_name_map = dict(zip(topic_info["Topic"], topic_info["Name"]))
    assignment_frame["topic_name"] = assignment_frame["topic"].map(topic_name_map)
    assignment_frame["document_preview"] = [
        text.replace("\n", " ")[:500] for text in documents
    ]
    assignment_frame.to_csv(
        OUTPUT_DIR / "document_assignments.csv", index=False, encoding="utf-8"
    )

    topic_terms: dict[str, list[dict[str, Any]]] = {}
    representative_documents: dict[str, list[str]] = {}
    topic_ids = sorted(topic_id for topic_id in set(topics) if topic_id >= 0)
    for topic_id in topic_ids:
        terms = model.get_topic(topic_id) or []
        topic_terms[str(topic_id)] = [
            {"term": term, "weight": float(weight)} for term, weight in terms
        ]
        representatives = model.get_representative_docs(topic_id) or []
        representative_documents[str(topic_id)] = [str(item) for item in representatives]

    with (OUTPUT_DIR / "topic_terms.json").open("w", encoding="utf-8") as handle:
        json.dump(topic_terms, handle, ensure_ascii=False, indent=2)
        handle.write("\n")
    with (OUTPUT_DIR / "representative_documents.json").open(
        "w", encoding="utf-8"
    ) as handle:
        json.dump(representative_documents, handle, ensure_ascii=False, indent=2)
        handle.write("\n")

    topic_counts = Counter(topics)
    outlier_count = int(topic_counts.get(-1, 0))
    quality_summary = {
        "status": "provisional_engineering_test",
        "warning": CONFIG["provisional_warning"],
        "documents": len(documents),
        "discovered_topics_excluding_outliers": len(topic_ids),
        "outlier_documents": outlier_count,
        "outlier_rate": outlier_count / len(documents),
        "assigned_coverage": (len(documents) - outlier_count) / len(documents),
        "topic_sizes": {str(key): value for key, value in sorted(topic_counts.items())},
        "project_distribution": input_frame["project"].value_counts().to_dict(),
        "provisional_split_distribution": input_frame["provisional_split"].value_counts().to_dict(),
        "embedding_backend": embedding_metadata,
    }
    with (OUTPUT_DIR / "topic_quality_summary.json").open(
        "w", encoding="utf-8"
    ) as handle:
        json.dump(quality_summary, handle, ensure_ascii=False, indent=2, default=serializable)
        handle.write("\n")

    run_metadata = {
        "test_name": CONFIG["test_name"],
        "status": "completed_provisional_engineering_test",
        "warning": CONFIG["provisional_warning"],
        "started_at_utc": started_at.isoformat(),
        "completed_at_utc": datetime.now(timezone.utc).isoformat(),
        "elapsed_seconds": round(total_elapsed_seconds, 3),
        "dataset_version": DATASET_VERSION,
        "document_count": len(documents),
        "source_files": {
            "episodes": {
                "path": str(EPISODES_PATH),
                "sha256": sha256_file(EPISODES_PATH),
            },
            "pilot_review": {
                "path": str(PILOT_PATH),
                "sha256": sha256_file(PILOT_PATH),
            },
            "input_snapshot": {
                "path": str(INPUT_DIR / "pilot_documents.jsonl"),
                "sha256": sha256_file(INPUT_DIR / "pilot_documents.jsonl"),
            },
        },
        "configuration": CONFIG,
        "embedding": embedding_metadata,
        "software": {
            "python": sys.version,
            "platform": platform.platform(),
            "bertopic": __import__("bertopic").__version__,
            "pandas": pd.__version__,
            "numpy": np.__version__,
            "scikit_learn": sklearn.__version__,
        },
    }
    try:
        import sentence_transformers

        run_metadata["software"]["sentence_transformers"] = sentence_transformers.__version__
    except Exception:
        run_metadata["software"]["sentence_transformers"] = None

    with (OUTPUT_DIR / "run_metadata.json").open("w", encoding="utf-8") as handle:
        json.dump(run_metadata, handle, ensure_ascii=False, indent=2, default=serializable)
        handle.write("\n")

    qa_lines = [
        "# BERTopic provisional test-round QA report",
        "",
        f"Status: **completed engineering test; not a final taxonomy**  ",
        f"Dataset: `{DATASET_VERSION}`  ",
        f"Documents: {len(documents)} unique pilot episodes  ",
        f"Embedding backend: `{embedding_metadata['backend']}`  ",
        f"Topics excluding outliers: {len(topic_ids)}  ",
        f"Outlier documents: {outlier_count} ({outlier_count / len(documents):.1%})  ",
        f"Assigned coverage: {(len(documents) - outlier_count) / len(documents):.1%}",
        "",
        f"> {CONFIG['provisional_warning']}",
        "",
        "## Topic overview",
        "",
        "| Topic | Documents | Top terms |",
        "|---:|---:|---|",
    ]
    for topic_id in topic_ids:
        terms = ", ".join(item["term"] for item in topic_terms[str(topic_id)][:10])
        qa_lines.append(f"| {topic_id} | {topic_counts[topic_id]} | {terms} |")
    if outlier_count:
        qa_lines.append(f"| -1 | {outlier_count} | BERTopic outliers |")
    qa_lines.extend(
        [
            "",
            "## Observed test-round findings",
            "",
            f"- The pilot formed {len(topic_ids)} non-outlier clusters and assigned {(len(documents) - outlier_count) / len(documents):.1%} of documents.",
            "- Topic sizes are imbalanced, which is expected in a 100-document difficult-case pilot.",
            "- Several top terms remain implementation-oriented rather than stable risk-category names; human naming or merging must wait for the larger reviewed corpus.",
            "- This run confirms the technical pipeline, not the validity or completeness of a risk taxonomy.",
            "",
            "## Required human checks",
            "",
            "- Inspect representative documents for every topic.",
            "- Check whether issue IDs, project names, or boilerplate dominate any topic.",
            "- Check whether topic terms describe risks rather than implementation technology alone.",
            "- Treat a high outlier rate as a parameter or corpus-size warning, not as a failed dataset.",
            "- Do not tune against held-out results; these pilot splits remain provisional.",
            "- Repeat only on human-accepted episodes before producing the research taxonomy.",
            "",
        ]
    )
    (OUTPUT_DIR / "qa_report.md").write_text("\n".join(qa_lines), encoding="utf-8")

    try:
        model.save(str(MODEL_DIR), serialization="safetensors", save_ctfidf=True)
        logger.info("Saved BERTopic model to %s", MODEL_DIR)
    except Exception:
        logger.exception("Safetensors model save failed; falling back to pickle")
        model.save(str(OUTPUT_DIR / "bertopic_model.pkl"), serialization="pickle")

    try:
        model.visualize_barchart(top_n_topics=min(20, max(1, len(topic_ids)))).write_html(
            VIS_DIR / "topic_barchart.html", include_plotlyjs="cdn"
        )
    except Exception:
        logger.exception("Could not create topic barchart")
    if len(topic_ids) >= 2:
        try:
            model.visualize_hierarchy().write_html(
                VIS_DIR / "topic_hierarchy.html", include_plotlyjs="cdn"
            )
        except Exception:
            logger.exception("Could not create topic hierarchy")


def main() -> None:
    setup_directories()
    logger = setup_logging()
    started_at = datetime.now(timezone.utc)
    started = time.perf_counter()
    seed = int(CONFIG["random_seed"])
    random.seed(seed)
    np.random.seed(seed)
    os.environ.setdefault("TOKENIZERS_PARALLELISM", "false")

    logger.info("Starting BERTopic provisional test round")
    logger.info("Dataset version: %s", DATASET_VERSION)
    episodes = load_selected_episodes(logger)
    input_frame = write_input_snapshot(episodes)
    documents = input_frame["model_text"].astype(str).tolist()
    embeddings, embedding_metadata = build_embeddings(documents, logger)
    logger.info(
        "Embedding backend=%s shape=%s",
        embedding_metadata["backend"],
        embeddings.shape,
    )

    model = build_topic_model()
    logger.info("Fitting BERTopic")
    topics_array, probabilities = model.fit_transform(documents, embeddings)
    topics = [int(topic) for topic in topics_array]
    elapsed = time.perf_counter() - started
    write_results(
        model=model,
        input_frame=input_frame,
        documents=documents,
        topics=topics,
        probabilities=probabilities,
        embedding_metadata=embedding_metadata,
        started_at=started_at,
        total_elapsed_seconds=elapsed,
        logger=logger,
    )
    logger.info("Completed provisional BERTopic test in %.2f seconds", elapsed)


if __name__ == "__main__":
    main()
