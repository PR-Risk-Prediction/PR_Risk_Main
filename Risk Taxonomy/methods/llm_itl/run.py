"""Prepare PR-risk data and run the authors' official NVDM + LLM-ITL code."""

from __future__ import annotations

import argparse
import contextlib
import csv
import html
import os
import platform
import runpy
import shutil
import sys
import time
from pathlib import Path
from typing import Any


METHOD_DIR = Path(__file__).resolve().parent
OFFICIAL_REPO = METHOD_DIR / "official_repo"
DATASET_PREFIX = "PRRiskTaxonomy"
sys.path.insert(0, str(METHOD_DIR.parent))

from common.dataset import (  # noqa: E402
    create_run_directory,
    load_documents,
    sample_documents,
    write_input_manifest,
    write_json,
)


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--input", required=True, help="Analysis-ready episodes.csv/jsonl")
    parser.add_argument("--max-train-docs", type=int, default=0)
    parser.add_argument("--max-test-docs", type=int, default=0)
    parser.add_argument(
        "--test-split", choices=("development", "held_out_evaluation"), default="development"
    )
    parser.add_argument("--vocabulary-size", type=int, default=5000)
    parser.add_argument("--min-document-frequency", type=int, default=3)
    parser.add_argument("--max-document-frequency", type=float, default=0.95)
    parser.add_argument("--topics", type=int, default=5)
    parser.add_argument("--topic-words", type=int, default=10)
    parser.add_argument("--epochs", type=int, default=10)
    parser.add_argument("--batch-size", type=int, default=200)
    parser.add_argument("--learning-rate", type=float, default=0.001)
    parser.add_argument("--llm-steps", type=int, default=3)
    parser.add_argument("--inference-batch-size", type=int, default=5)
    parser.add_argument("--max-new-tokens", type=int, default=300)
    parser.add_argument("--refine-weight", type=float, default=200.0)
    parser.add_argument(
        "--instruction",
        choices=("refine_labelTokenProbs", "refine_wordIntrusion"),
        default="refine_labelTokenProbs",
    )
    parser.add_argument("--llm", default="meta-llama/Meta-Llama-3-8B-Instruct")
    parser.add_argument("--llm-itl", action="store_true")
    parser.add_argument("--prepare-only", action="store_true")
    parser.add_argument("--seed", type=int, default=42)
    parser.add_argument("--output-root", default=str(METHOD_DIR / "outputs"))
    parser.add_argument("--allow-pending-review", action="store_true")
    return parser.parse_args()


class Tee:
    """Write official training output to both the terminal and an audit log."""

    def __init__(self, *streams: Any) -> None:
        self.streams = streams

    def write(self, value: str) -> int:
        for stream in self.streams:
            stream.write(value)
            stream.flush()
        return len(value)

    def flush(self) -> None:
        for stream in self.streams:
            stream.flush()


def prepare_dataset(args: argparse.Namespace, output: Path, dataset_name: str) -> dict[str, Any]:
    import numpy as np
    from scipy.io import savemat
    from sklearn.feature_extraction.text import ENGLISH_STOP_WORDS, CountVectorizer

    discovery, discovery_meta = load_documents(
        args.input, split="discovery", allow_pending_review=args.allow_pending_review
    )
    test_corpus, test_meta = load_documents(
        args.input, split=args.test_split, allow_pending_review=args.allow_pending_review
    )
    train_documents = sample_documents(
        discovery, maximum=args.max_train_docs, seed=args.seed, project_aware=True
    )
    test_documents = sample_documents(
        test_corpus, maximum=args.max_test_docs, seed=args.seed + 1, project_aware=True
    )

    # Preserve negation: it changes the meaning of software-failure statements.
    stop_words = set(ENGLISH_STOP_WORDS) - {"no", "not", "nor", "never"}
    vectorizer = CountVectorizer(
        lowercase=True,
        stop_words=sorted(stop_words),
        min_df=args.min_document_frequency,
        max_df=args.max_document_frequency,
        max_features=args.vocabulary_size,
        token_pattern=r"(?u)\b[a-zA-Z][a-zA-Z0-9_./-]{1,}\b",
    )
    bow_train = vectorizer.fit_transform(item.text for item in train_documents)
    bow_test = vectorizer.transform(item.text for item in test_documents)
    vocabulary = vectorizer.get_feature_names_out().tolist()
    if len(vocabulary) < args.topics * args.topic_words:
        raise ValueError(
            f"Only {len(vocabulary)} vocabulary terms remain; need at least "
            f"topics × topic-words = {args.topics * args.topic_words}."
        )

    prepared_dir = output / "prepared"
    prepared_dir.mkdir(parents=True, exist_ok=True)
    dataset_path = prepared_dir / f"{dataset_name}.mat"
    savemat(
        dataset_path,
        {
            "bow_train": bow_train,
            "bow_test": bow_test,
            "voc": np.asarray(vocabulary, dtype=object).reshape(-1, 1),
            "labels_train": np.zeros((len(train_documents), 1), dtype=np.int64),
            "labels_test": np.zeros((len(test_documents), 1), dtype=np.int64),
            "train_ids": np.asarray([item.episode_id for item in train_documents], dtype=object).reshape(-1, 1),
            "test_ids": np.asarray([item.episode_id for item in test_documents], dtype=object).reshape(-1, 1),
        },
        do_compression=True,
    )
    write_input_manifest(output / "train_manifest.json", train_documents)
    write_input_manifest(output / "test_manifest.json", test_documents)
    write_json(output / "vocabulary.json", vocabulary)
    return {
        "dataset_name": dataset_name,
        "dataset_path": str(dataset_path),
        "discovery_source": discovery_meta,
        "test_source": test_meta,
        "test_split": args.test_split,
        "train_documents": len(train_documents),
        "test_documents": len(test_documents),
        "vocabulary_terms": len(vocabulary),
        "bow_train_shape": list(bow_train.shape),
        "bow_test_shape": list(bow_test.shape),
    }


def run_official(args: argparse.Namespace, output: Path, preparation: dict[str, Any]) -> dict[str, str]:
    import torch

    if not OFFICIAL_REPO.is_dir():
        raise FileNotFoundError("official_repo is missing; run setup.sh on the CUDA server first")
    if not torch.cuda.is_available():
        raise RuntimeError(
            "The official NVDM implementation calls CUDA directly. Use --prepare-only on CPU, "
            "or run training on the CUDA server."
        )
    if args.llm_itl and args.llm_steps >= args.epochs:
        raise ValueError("--llm-steps must be smaller than --epochs to retain an NTM warm-up stage")

    dataset_name = preparation["dataset_name"]
    official_dataset = OFFICIAL_REPO / "datasets" / f"{dataset_name}.mat"
    official_dataset.parent.mkdir(parents=True, exist_ok=True)
    shutil.copy2(preparation["dataset_path"], official_dataset)

    original_cwd = Path.cwd()
    original_argv = sys.argv[:]
    sys.path.insert(0, str(OFFICIAL_REPO))
    log_path = output / "training.log"
    try:
        os.chdir(OFFICIAL_REPO)
        from topic_models.hyperparameters import hyperparamters

        hyperparamters[f"NVDM_{dataset_name}"] = [
            args.epochs, args.learning_rate, args.batch_size
        ]
        script = OFFICIAL_REPO / "topic_models" / "nvdm.py"
        sys.argv = [
            str(script),
            "--name=NVDM",
            f"--dataset={dataset_name}",
            f"--n_topic={args.topics}",
            f"--seed={args.seed}",
            "--eval_step=1",
            f"--llm_step={args.llm_steps}",
            f"--inference_bs={args.inference_batch_size}",
            f"--llm={args.llm}",
            f"--refine_weight={args.refine_weight}",
            f"--instruction={args.instruction}",
            f"--max_new_tokens={args.max_new_tokens}",
            f"--n_topic_words={args.topic_words}",
        ]
        if args.llm_itl:
            sys.argv.append("--llm_itl")
        with log_path.open("w", encoding="utf-8", newline="\n") as log_handle:
            with contextlib.redirect_stdout(Tee(sys.__stdout__, log_handle)), contextlib.redirect_stderr(
                Tee(sys.__stderr__, log_handle)
            ):
                runpy.run_path(str(script), run_name="__main__")
    finally:
        sys.argv = original_argv
        os.chdir(original_cwd)

    run_name = f"NVDM_{dataset_name}_K{args.topics}_seed{args.seed}_useLLM-{args.llm_itl}"
    return {
        "run_name": run_name,
        "topic_directory": str(OFFICIAL_REPO / "save_topics" / run_name),
        "checkpoint_directory": str(OFFICIAL_REPO / "save_models" / run_name),
        "training_log": str(log_path),
        "official_dataset": str(official_dataset),
    }


def _read_lines(path: Path) -> list[str]:
    return [line.strip() for line in path.read_text(encoding="utf-8").splitlines()]


def parse_topic_results(topic_directory: Path, epoch: int, llm_enabled: bool) -> list[dict[str, Any]]:
    tm_path = topic_directory / f"epoch{epoch}_tm_words.txt"
    if not tm_path.is_file():
        raise FileNotFoundError(f"Final NTM topic file not found: {tm_path}")
    tm_lines = _read_lines(tm_path)
    label_lines = _read_lines(topic_directory / f"epoch{epoch}_llm_topics.txt") if llm_enabled else []
    word_lines = _read_lines(topic_directory / f"epoch{epoch}_llm_words.txt") if llm_enabled else []
    rows = []
    for topic_id, words in enumerate(tm_lines):
        label = ""
        confidence: float | str = ""
        if topic_id < len(label_lines) and label_lines[topic_id] != "NA":
            label_value, separator, score_value = label_lines[topic_id].rpartition(":")
            label = label_value.strip() if separator else label_lines[topic_id]
            try:
                confidence = float(score_value.strip()) if separator else ""
            except ValueError:
                confidence = ""
        rows.append(
            {
                "topic_id": topic_id,
                "ntm_words": words,
                "llm_label": label,
                "llm_confidence": confidence,
                "llm_refined_words": word_lines[topic_id] if topic_id < len(word_lines) else "",
            }
        )
    return rows


def write_topic_report(output: Path, rows: list[dict[str, Any]], official: dict[str, str]) -> None:
    fields = ["topic_id", "ntm_words", "llm_label", "llm_confidence", "llm_refined_words"]
    with (output / "topics.csv").open("w", encoding="utf-8-sig", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=fields)
        writer.writeheader()
        writer.writerows(rows)
    table_rows = "".join(
        "<tr>"
        f"<td>{row['topic_id']}</td><td>{html.escape(str(row['ntm_words']))}</td>"
        f"<td>{html.escape(str(row['llm_label']))}</td><td>{html.escape(str(row['llm_confidence']))}</td>"
        f"<td>{html.escape(str(row['llm_refined_words']))}</td></tr>"
        for row in rows
    )
    (output / "llm_itl_report.html").write_text(
        f"""<!doctype html><html lang="en"><head><meta charset="utf-8"><title>LLM-ITL PR-risk topics</title>
<style>body{{font:14px system-ui;margin:28px;color:#172033}}table{{border-collapse:collapse;width:100%}}th,td{{border:1px solid #d7dce5;padding:8px;vertical-align:top}}th{{background:#263b68;color:white;text-align:left}}tr:nth-child(even){{background:#f6f8fb}}</style></head><body>
<h1>LLM-ITL PR-risk topics</h1><p>Official run: {html.escape(official['run_name'])}</p>
<table><thead><tr><th>ID</th><th>NTM words</th><th>LLM label</th><th>Confidence</th><th>LLM-refined words</th></tr></thead><tbody>{table_rows}</tbody></table></body></html>""",
        encoding="utf-8",
    )


def collect_official_results(args: argparse.Namespace, output: Path, official: dict[str, str]) -> list[dict[str, Any]]:
    topic_directory = Path(official["topic_directory"])
    if not topic_directory.is_dir():
        raise FileNotFoundError(f"Official topic output directory not found: {topic_directory}")
    copied = output / "official_topic_files"
    copied.mkdir(parents=True, exist_ok=True)
    for source in topic_directory.glob("*.txt"):
        shutil.copy2(source, copied / source.name)
    rows = parse_topic_results(topic_directory, args.epochs, args.llm_itl)
    write_topic_report(output, rows, official)
    return rows


def main() -> None:
    args = parse_args()
    if not 2 <= args.topics <= 100:
        raise ValueError("--topics must be between 2 and 100")
    if args.epochs < 1 or args.topic_words < 2:
        raise ValueError("--epochs must be positive and --topic-words must be at least 2")
    output = create_run_directory(args.output_root, "prepare" if args.prepare_only else "train")
    dataset_name = f"{DATASET_PREFIX}_{output.name.split('_', 1)[0]}"
    started = time.perf_counter()
    preparation = prepare_dataset(args, output, dataset_name)
    official = None
    topic_rows: list[dict[str, Any]] = []
    if not args.prepare_only:
        official = run_official(args, output, preparation)
        topic_rows = collect_official_results(args, output, official)
    write_json(
        output / "run_metadata.json",
        {
            "method": "Official NVDM with optional LLM-ITL refinement",
            "prepare_only": args.prepare_only,
            "llm_itl_enabled": args.llm_itl,
            "official_training_inputs": ["bow_train", "voc"],
            "official_trainer_uses_bow_test": False,
            "preparation": preparation,
            "topic_count": len(topic_rows) if topic_rows else args.topics,
            "topics": args.topics,
            "topic_words": args.topic_words,
            "epochs": args.epochs,
            "warmup_epochs": args.epochs - args.llm_steps if args.llm_itl else args.epochs,
            "refinement_epochs": args.llm_steps if args.llm_itl else 0,
            "batch_size": args.batch_size,
            "learning_rate": args.learning_rate,
            "refine_weight": args.refine_weight,
            "instruction": args.instruction,
            "llm": args.llm if args.llm_itl else None,
            "seed": args.seed,
            "official_outputs": official,
            "elapsed_seconds": round(time.perf_counter() - started, 3),
            "python": platform.python_version(),
        },
    )
    print(f"Finished. Results: {output}")
    if args.prepare_only:
        print("Preparation only: no neural topic model was trained.")


if __name__ == "__main__":
    main()
