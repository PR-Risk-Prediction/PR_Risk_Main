"""Discover and assign PR-risk topics with a transparent Gemini TopicGPT workflow."""

from __future__ import annotations

import argparse
import json
import platform
import sys
import time
from pathlib import Path

METHOD_DIR = Path(__file__).resolve().parent
sys.path.insert(0, str(METHOD_DIR.parent))

from common.dataset import (  # noqa: E402
    create_run_directory,
    load_documents,
    sample_documents,
    write_input_manifest,
    write_json,
)
from gemini_topicgpt import (  # noqa: E402
    GeminiRunner,
    assign_documents,
    generate_topics,
    load_environment,
    read_topics,
    refine_topics,
    write_assignment_csv,
    write_html_report,
    write_topics,
)


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--input", required=True, help="Analysis-ready episodes.csv/jsonl")
    parser.add_argument("--mode", choices=("discover", "assign"), default="discover")
    parser.add_argument("--split", default="discovery")
    parser.add_argument("--generation-max-docs", type=int, default=100)
    parser.add_argument("--assignment-max-docs", type=int, default=200)
    parser.add_argument("--seed", type=int, default=42)
    parser.add_argument("--seed-topics", default=str(METHOD_DIR / "prompts" / "seed_topics.md"))
    parser.add_argument("--topic-file", help="Frozen topics .json or .md (required for assign mode)")
    parser.add_argument("--config", default=str(METHOD_DIR / "config.json"))
    parser.add_argument("--generation-model", help="Override config generation model")
    parser.add_argument("--assignment-model", help="Override config assignment model")
    parser.add_argument("--skip-refinement", action="store_true")
    parser.add_argument("--skip-correction", action="store_true")
    parser.add_argument("--output-root", default=str(METHOD_DIR / "outputs"))
    parser.add_argument("--allow-pending-review", action="store_true")
    return parser.parse_args()


def load_config(path: str) -> dict:
    config_path = Path(path).expanduser().resolve()
    if not config_path.is_file():
        raise FileNotFoundError(f"Config file not found: {config_path}")
    with config_path.open("r", encoding="utf-8") as handle:
        config = json.load(handle)
    if config.get("provider") != "gemini":
        raise ValueError("This readable implementation currently supports provider=gemini")
    return config


def main() -> None:
    args = parse_args()
    config = load_config(args.config)
    load_environment(METHOD_DIR)

    if args.mode == "discover" and args.split != "discovery":
        raise ValueError("Topic discovery must use --split discovery")
    if args.mode == "assign" and not args.topic_file:
        raise ValueError("--topic-file is required in assign mode")

    generation_model = args.generation_model or config["generation_model"]
    assignment_model = args.assignment_model or config["assignment_model"]
    runner = GeminiRunner(config)
    documents, source_metadata = load_documents(
        args.input,
        split=args.split,
        allow_pending_review=args.allow_pending_review,
    )
    output = create_run_directory(args.output_root, f"{args.mode}_{args.split}")
    started = time.perf_counter()

    generation_documents = []
    generation_summary = None
    refinement_summary = None
    if args.mode == "discover":
        topics = read_topics(Path(args.seed_topics).expanduser().resolve())
        if not 2 <= len(topics) <= 3:
            raise ValueError(
                "The starter file must contain 2 or 3 example topics. "
                "They guide scope and format; they are not the complete taxonomy."
            )
        generation_documents = sample_documents(
            documents,
            maximum=args.generation_max_docs,
            seed=args.seed,
            project_aware=True,
        )
        write_input_manifest(output / "generation_manifest.json", generation_documents)
        topics, generation_summary = generate_topics(
            runner=runner,
            model=generation_model,
            documents=generation_documents,
            topics=topics,
            output_path=output / "generation.jsonl",
            max_chars=int(config["max_chars_per_document"]),
        )
        write_topics(output / "topics_generated.json", output / "topics_generated.md", topics)

        if args.skip_refinement:
            final_topics = topics
        else:
            try:
                final_topics, refinement_summary = refine_topics(
                    runner=runner,
                    model=generation_model,
                    topics=topics,
                    output_path=output / "refinement.json",
                )
            except Exception as error:
                # Preserve all completed generation work if a single refinement call fails.
                final_topics = topics
                refinement_summary = {
                    "status": "error",
                    "fallback": "unrefined_generated_topics",
                    "error": str(error)[:1000],
                }
        write_topics(output / "topics_refined.json", output / "topics_refined.md", final_topics)
        topic_source = output / "topics_refined.json"
    else:
        topic_source = Path(args.topic_file).expanduser().resolve()
        final_topics = read_topics(topic_source)

    assignment_documents = sample_documents(
        documents,
        maximum=args.assignment_max_docs,
        seed=args.seed + 1,
        project_aware=True,
    )
    write_input_manifest(output / "assignment_manifest.json", assignment_documents)
    assignment_rows, assignment_summary = assign_documents(
        runner=runner,
        model=assignment_model,
        documents=assignment_documents,
        topics=final_topics,
        initial_path=output / "assignments_initial.jsonl",
        final_path=output / "assignments_final.jsonl",
        correct_invalid=not args.skip_correction,
        max_chars=int(config["max_chars_per_document"]),
    )
    write_assignment_csv(output / "assignments.csv", assignment_rows)
    write_html_report(output / "topicgpt_report.html", final_topics, assignment_rows)

    write_json(
        output / "run_metadata.json",
        {
            "method": "TopicGPT-style Gemini implementation",
            "mode": args.mode,
            "source": source_metadata,
            "generation_documents": len(generation_documents),
            "assignment_documents": len(assignment_documents),
            "starter_topic_count": generation_summary["starter_topic_count"] if generation_summary else None,
            "final_topic_count": len(final_topics),
            "generation_summary": generation_summary,
            "refinement_summary": refinement_summary,
            "assignment_summary": assignment_summary,
            "provider": "gemini",
            "generation_model": generation_model,
            "assignment_model": assignment_model,
            "api_usage": runner.usage,
            "seed": args.seed,
            "topic_file": str(topic_source),
            "elapsed_seconds": round(time.perf_counter() - started, 3),
            "python": platform.python_version(),
        },
    )
    print(f"Finished. Results: {output}")


if __name__ == "__main__":
    main()
