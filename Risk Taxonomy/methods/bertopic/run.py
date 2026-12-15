"""Fit or apply a reproducible BERTopic + Gemini risk taxonomy."""

from __future__ import annotations

import argparse
import csv
import json
import platform
import sys
import time
from collections import Counter, defaultdict
from pathlib import Path
from typing import Any


METHOD_DIR = Path(__file__).resolve().parent
PROJECT_ROOT = METHOD_DIR.parents[2]
sys.path.insert(0, str(METHOD_DIR.parent))

from common.dataset import (  # noqa: E402
    create_run_directory,
    load_documents,
    sample_documents,
    write_input_manifest,
    write_json,
)
from gemini_labeling import label_topics, load_environment, require_api_key  # noqa: E402


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--input", required=True, help="episodes.jsonl, episodes.csv, or extracted dataset folder"
    )
    parser.add_argument("--mode", choices=("fit", "transform"), default="fit")
    parser.add_argument("--split", default="discovery")
    parser.add_argument("--max-docs", type=int, default=0, help="0 uses the entire selected split")
    parser.add_argument("--config", default=str(METHOD_DIR / "config.json"))
    parser.add_argument("--output-root", default=str(METHOD_DIR / "outputs"))
    parser.add_argument("--model-dir", help="Required in transform mode")
    parser.add_argument("--allow-pending-review", action="store_true")
    parser.add_argument(
        "--skip-llm",
        action="store_true",
        help="Fit BERTopic without Gemini labels (local debugging only).",
    )
    parser.add_argument(
        "--llm-model",
        help="Override the Gemini model configured in config.json.",
    )
    parser.add_argument(
        "--target-topics",
        type=int,
        help=(
            "Override config target_topics. This is the requested number of "
            "non-outlier topics; topic -1 remains the outlier bucket."
        ),
    )
    return parser.parse_args()


def load_config(path: str) -> dict[str, Any]:
    with Path(path).open("r", encoding="utf-8") as handle:
        return json.load(handle)


def make_model(config: dict[str, Any]):
    from bertopic import BERTopic
    from bertopic.vectorizers import ClassTfidfTransformer
    from hdbscan import HDBSCAN
    from sklearn.feature_extraction.text import ENGLISH_STOP_WORDS, CountVectorizer
    from umap import UMAP

    vector = config["vectorizer"]
    stop_words = sorted(set(ENGLISH_STOP_WORDS).union(vector["domain_stop_words"]))
    return BERTopic(
        embedding_model=None,
        umap_model=UMAP(
            n_neighbors=config["umap"]["n_neighbors"],
            n_components=config["umap"]["n_components"],
            min_dist=config["umap"]["min_dist"],
            metric=config["umap"]["metric"],
            random_state=config["random_seed"],
            low_memory=True,
        ),
        hdbscan_model=HDBSCAN(
            min_cluster_size=config["hdbscan"]["min_cluster_size"],
            min_samples=config["hdbscan"]["min_samples"],
            metric="euclidean",
            cluster_selection_method="eom",
            prediction_data=True,
        ),
        vectorizer_model=CountVectorizer(
            stop_words=stop_words,
            ngram_range=(vector["ngram_min"], vector["ngram_max"]),
            min_df=vector["min_df"],
            token_pattern=vector.get(
                "token_pattern", r"(?u)\b\w\w+\b"
            ),
        ),
        ctfidf_model=ClassTfidfTransformer(
            bm25_weighting=True,
            reduce_frequent_words=True,
        ),
        top_n_words=config["top_words"],
        calculate_probabilities=False,
        verbose=True,
    )


def encode(documents: list[Any], config: dict[str, Any]):
    from sentence_transformers import SentenceTransformer
    import numpy as np

    encoder = SentenceTransformer(config["embedding_model"])
    problem_texts = [item.problem_text or item.text for item in documents]
    embeddings = encoder.encode(
        problem_texts,
        batch_size=config["embedding_batch_size"],
        show_progress_bar=True,
        convert_to_numpy=True,
        normalize_embeddings=True,
    )

    strategy = config.get("embedding_strategy", {})
    if strategy.get("name", "problem_repair_mean") == "problem_repair_mean":
        repair_indices = [index for index, item in enumerate(documents) if item.repair_text]
        if repair_indices:
            repair_embeddings = encoder.encode(
                [documents[index].repair_text for index in repair_indices],
                batch_size=config["embedding_batch_size"],
                show_progress_bar=True,
                convert_to_numpy=True,
                normalize_embeddings=True,
            )
            problem_weight = float(strategy.get("problem_weight", 0.5))
            if not 0.0 <= problem_weight <= 1.0:
                raise ValueError("embedding_strategy.problem_weight must be between 0 and 1")
            repair_weight = 1.0 - problem_weight
            for repair_position, document_index in enumerate(repair_indices):
                combined = (
                    problem_weight * embeddings[document_index]
                    + repair_weight * repair_embeddings[repair_position]
                )
                norm = np.linalg.norm(combined)
                embeddings[document_index] = combined / norm if norm else combined
    return embeddings


def probability_values(probabilities: Any, count: int) -> list[float | None]:
    if probabilities is None:
        return [None] * count
    try:
        import numpy as np

        values = np.asarray(probabilities)
        if values.ndim == 1:
            return [float(value) for value in values]
        return [float(values[index].max()) for index in range(count)]
    except Exception:
        return [None] * count


def topic_labels(model: Any) -> dict[int, str]:
    info = model.get_topic_info()
    label_column = "CustomName" if "CustomName" in info.columns else "Name"
    return {
        int(row["Topic"]): str(row[label_column])
        for _, row in info.iterrows()
    }


def output_run_name(
    args: argparse.Namespace,
    config: dict[str, Any],
    document_count: int,
    llm_enabled: bool,
) -> str:
    """Build a compact, human-readable experiment identifier."""
    strategy = config.get("embedding_strategy", {})
    problem_weight = float(strategy.get("problem_weight", 0.5))
    weight_tag = f"{problem_weight:.2f}".replace(".", "p")
    target = int(config.get("target_topics", 0) or 0)
    target_tag = str(target) if target > 0 else "natural"
    llm_tag = "gemini" if llm_enabled else "no_llm"
    return (
        f"bertopic_{args.mode}_{args.split}_n{document_count}_"
        f"pw{weight_tag}_target{target_tag}_{llm_tag}_seed{config['random_seed']}"
    )


def topic_count_summary(topics: list[int]) -> dict[str, Any]:
    """Return auditable real-topic and outlier counts."""
    sizes = Counter(int(topic) for topic in topics)
    real_topics = sorted(topic for topic in sizes if topic != -1)
    return {
        "non_outlier_topic_count": len(real_topics),
        "non_outlier_topic_ids": real_topics,
        "outlier_present": -1 in sizes,
        "outlier_document_count": sizes.get(-1, 0),
        "document_count_by_topic": {
            str(topic): sizes[topic] for topic in sorted(sizes)
        },
    }


def reduce_to_target_topics(
    model: Any,
    texts: list[str],
    topics: Any,
    target_topics: int | None,
) -> tuple[list[int], Any, dict[str, Any]]:
    """Reduce to a fixed number of real topics and preserve an auditable mapping."""
    original_topics = [int(topic) for topic in topics]
    before = topic_count_summary(original_topics)
    requested = int(target_topics or 0)
    if requested < 0:
        raise ValueError("target_topics must be 0 (disabled) or a positive integer")

    reduction_applied = requested > 0 and before["non_outlier_topic_count"] > requested
    bertopic_nr_topics: int | None = None
    if reduction_applied:
        # BERTopic 0.17.x counts the -1 bucket in nr_topics, then subtracts it
        # internally before clustering. Add one so `requested` always means the
        # number of non-outlier topics in this runner.
        bertopic_nr_topics = requested + (1 if before["outlier_present"] else 0)
        model.reduce_topics(texts, nr_topics=bertopic_nr_topics)
        reduced_topics = [int(topic) for topic in model.topics_]
        probabilities = model.probabilities_
    else:
        reduced_topics = original_topics
        probabilities = model.probabilities_

    if len(original_topics) != len(reduced_topics):
        raise RuntimeError("Topic reduction changed the number of document assignments")
    if any(original == -1 and reduced != -1 for original, reduced in zip(original_topics, reduced_topics)):
        raise RuntimeError("Topic reduction did not preserve the -1 outlier bucket")

    mapped_values: dict[int, set[int]] = defaultdict(set)
    for original, reduced in zip(original_topics, reduced_topics):
        mapped_values[original].add(reduced)
    ambiguous = {
        original: sorted(values)
        for original, values in mapped_values.items()
        if len(values) != 1
    }
    if ambiguous:
        raise RuntimeError(f"Original topics mapped to multiple reduced topics: {ambiguous}")
    mapping = {
        str(original): next(iter(values))
        for original, values in sorted(mapped_values.items())
    }

    after = topic_count_summary(reduced_topics)
    audit = {
        "target_non_outlier_topics": requested or None,
        "reduction_applied": reduction_applied,
        "bertopic_nr_topics_argument": bertopic_nr_topics,
        "before": before,
        "after": after,
        "original_to_reduced_topic": mapping,
    }
    return reduced_topics, probabilities, audit


def write_topic_reduction_audit(output: Path, audit: dict[str, Any]) -> None:
    write_json(output / "topic_reduction.json", audit)
    with (output / "original_to_reduced_topics.csv").open(
        "w", encoding="utf-8-sig", newline=""
    ) as handle:
        writer = csv.DictWriter(
            handle,
            fieldnames=("original_topic_id", "reduced_topic_id"),
        )
        writer.writeheader()
        for original, reduced in audit["original_to_reduced_topic"].items():
            writer.writerow(
                {
                    "original_topic_id": original,
                    "reduced_topic_id": reduced,
                }
            )


def append_experiment_summary(
    summary_path: Path,
    *,
    output: Path,
    mode: str,
    documents_used: int,
    config: dict[str, Any],
    reduction_audit: dict[str, Any] | None,
    final_topic_summary: dict[str, Any],
    llm_enabled: bool,
    llm_summary: dict[str, Any] | None,
    source_metadata: dict[str, Any],
    elapsed_seconds: float,
) -> None:
    """Append one completed fit to the shared BERTopic comparison CSV."""
    fields = (
        "run_folder", "completed_at_utc", "mode", "split", "documents_used",
        "problem_weight", "repair_weight", "target_topics", "reduction_applied",
        "initial_topics", "final_topics", "classified_documents", "outlier_documents",
        "outlier_rate_percent", "largest_topic_documents", "smallest_topic_documents",
        "topic_sizes_json", "llm_enabled", "llm_model", "topics_labeled",
        "topics_using_fallback", "random_seed", "elapsed_seconds", "source_sha256",
        "result_path",
    )
    summary_path.parent.mkdir(parents=True, exist_ok=True)
    if summary_path.is_file():
        with summary_path.open("r", encoding="utf-8-sig", newline="") as handle:
            if any(row.get("run_folder") == output.name for row in csv.DictReader(handle)):
                return

    strategy = config.get("embedding_strategy", {})
    problem_weight = float(strategy.get("problem_weight", 0.5))
    after = final_topic_summary
    topic_sizes = {
        topic: int(count)
        for topic, count in after["document_count_by_topic"].items()
        if topic != "-1"
    }
    outliers = int(after["outlier_document_count"])
    topic_counts = list(topic_sizes.values())
    row = {
        "run_folder": output.name,
        "completed_at_utc": output.name.split("_", 1)[0],
        "mode": mode,
        "split": source_metadata.get("selected_split", ""),
        "documents_used": documents_used,
        "problem_weight": problem_weight,
        "repair_weight": round(1.0 - problem_weight, 6),
        "target_topics": int(config.get("target_topics", 0) or 0),
        "reduction_applied": (
            bool(reduction_audit["reduction_applied"])
            if reduction_audit is not None else ""
        ),
        "initial_topics": (
            int(reduction_audit["before"]["non_outlier_topic_count"])
            if reduction_audit is not None else ""
        ),
        "final_topics": int(after["non_outlier_topic_count"]),
        "classified_documents": documents_used - outliers,
        "outlier_documents": outliers,
        "outlier_rate_percent": round(100.0 * outliers / documents_used, 3),
        "largest_topic_documents": max(topic_counts, default=0),
        "smallest_topic_documents": min(topic_counts, default=0),
        "topic_sizes_json": json.dumps(topic_sizes, separators=(",", ":")),
        "llm_enabled": llm_enabled,
        "llm_model": config.get("llm", {}).get("model", "") if llm_enabled else "",
        "topics_labeled": (llm_summary or {}).get("topics_labeled", ""),
        "topics_using_fallback": (llm_summary or {}).get("topics_using_fallback", ""),
        "random_seed": config["random_seed"],
        "elapsed_seconds": elapsed_seconds,
        "source_sha256": source_metadata.get("source_sha256", ""),
        "result_path": str(output),
    }
    is_new = not summary_path.exists() or summary_path.stat().st_size == 0
    encoding = "utf-8-sig" if is_new else "utf-8"
    with summary_path.open("a", encoding=encoding, newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=fields)
        if is_new:
            writer.writeheader()
        writer.writerow(row)


def write_assignments(path: Path, documents, topics, probabilities, labels) -> None:
    confidence = probability_values(probabilities, len(documents))
    with path.open("w", encoding="utf-8-sig", newline="") as handle:
        writer = csv.DictWriter(
            handle,
            fieldnames=(
                "episode_id",
                "project",
                "jira_key",
                "split",
                "topic_id",
                "topic_label",
                "confidence",
            ),
        )
        writer.writeheader()
        for item, topic, score in zip(documents, topics, confidence):
            topic_id = int(topic)
            writer.writerow(
                {
                    "episode_id": item.episode_id,
                    "project": item.project,
                    "jira_key": item.jira_key,
                    "split": item.split,
                    "topic_id": topic_id,
                    "topic_label": (
                        "Outlier" if topic_id == -1 else labels.get(topic_id, "")
                    ),
                    "confidence": "" if score is None else score,
                }
            )


def representative_ids(model, documents) -> dict[str, list[str]]:
    text_to_ids: dict[str, list[str]] = defaultdict(list)
    for item in documents:
        text_to_ids[item.text].append(item.episode_id)
    result: dict[str, list[str]] = {}
    for topic_id in model.get_topic_info()["Topic"].tolist():
        if int(topic_id) == -1:
            continue
        ids: list[str] = []
        for text in model.get_representative_docs(int(topic_id)) or []:
            ids.extend(text_to_ids.get(text, []))
        result[str(int(topic_id))] = ids
    return result


def main() -> None:
    args = parse_args()
    config = load_config(args.config)
    if args.llm_model:
        config.setdefault("llm", {})["model"] = args.llm_model
    if args.target_topics is not None:
        config["target_topics"] = args.target_topics
    load_environment(PROJECT_ROOT, METHOD_DIR)
    llm_enabled = bool(config.get("llm", {}).get("enabled", True)) and not args.skip_llm
    if args.mode == "fit" and llm_enabled:
        require_api_key(config["llm"])
    if args.mode == "fit" and args.split != "discovery":
        raise ValueError("Fit the taxonomy on --split discovery. Use transform for frozen evaluation.")
    if args.mode == "transform" and not args.model_dir:
        raise ValueError("--model-dir is required in transform mode")

    all_documents, source_metadata = load_documents(
        args.input,
        split=args.split,
        allow_pending_review=args.allow_pending_review,
    )
    documents = sample_documents(
        all_documents,
        maximum=args.max_docs,
        seed=config["random_seed"],
        project_aware=True,
    )
    if args.mode == "fit" and len(documents) < config["hdbscan"]["min_cluster_size"] * 2:
        raise ValueError("Use at least twice min_cluster_size documents for a meaningful test.")

    run_name = output_run_name(args, config, len(documents), llm_enabled)
    output = create_run_directory(args.output_root, run_name)
    write_input_manifest(output / "input_manifest.json", documents)
    texts = [item.text for item in documents]
    started = time.perf_counter()
    embeddings = encode(documents, config)

    if args.mode == "fit":
        model = make_model(config)
        topics, probabilities = model.fit_transform(texts, embeddings)
        topics, probabilities, reduction_audit = reduce_to_target_topics(
            model,
            texts,
            topics,
            config.get("target_topics"),
        )
        write_topic_reduction_audit(output, reduction_audit)
        llm_summary: dict[str, Any] | None = None
        if llm_enabled:
            labels, llm_summary = label_topics(
                model,
                documents,
                config["llm"],
                output,
            )
            if labels:
                model.set_topic_labels(labels)
            if llm_summary["topics_labeled"] == 0:
                print(
                    "WARNING: Gemini did not label any topics. Review "
                    "llm_topic_labels.csv for API errors; c-TF-IDF fallbacks were used."
                )
        model_path = output / "model"
        model.save(
            model_path,
            serialization="safetensors",
            save_ctfidf=True,
            save_embedding_model=config["embedding_model"],
        )
        model.get_topic_info().to_csv(output / "topics.csv", index=False, encoding="utf-8-sig")
        terms = {
            str(topic): [
                {"term": term, "weight": float(weight)}
                for term, weight in (model.get_topic(topic) or [])
            ]
            for topic in model.get_topics()
        }
        write_json(output / "topic_terms.json", terms)
        write_json(output / "representative_episode_ids.json", representative_ids(model, documents))
    else:
        from bertopic import BERTopic

        model = BERTopic.load(args.model_dir)
        topics, probabilities = model.transform(texts, embeddings)
        llm_summary = None
        reduction_audit = None

    write_assignments(
        output / "assignments.csv",
        documents,
        topics,
        probabilities,
        topic_labels(model),
    )
    elapsed_seconds = round(time.perf_counter() - started, 3)
    metadata = {
        "method": "BERTopic + Gemini LLM" if llm_enabled else "BERTopic",
        "mode": args.mode,
        "source": source_metadata,
        "documents_used": len(documents),
        "config": config,
        "model_dir": args.model_dir,
        "llm_enabled": llm_enabled,
        "llm_summary": llm_summary,
        "topic_reduction": reduction_audit,
        "elapsed_seconds": elapsed_seconds,
        "python": platform.python_version(),
    }
    write_json(output / "run_metadata.json", metadata)
    append_experiment_summary(
        Path(args.output_root).expanduser().resolve() / "experiment_results.csv",
        output=output,
        mode=args.mode,
        documents_used=len(documents),
        config=config,
        reduction_audit=reduction_audit,
        final_topic_summary=topic_count_summary([int(topic) for topic in topics]),
        llm_enabled=llm_enabled,
        llm_summary=llm_summary,
        source_metadata=source_metadata,
        elapsed_seconds=elapsed_seconds,
    )
    print(f"Finished. Results: {output}")


if __name__ == "__main__":
    main()
