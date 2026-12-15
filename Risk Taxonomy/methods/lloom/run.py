"""Run paper-aligned LLooM concept induction and scoring for PR-risk episodes."""

from __future__ import annotations

import argparse
import asyncio
import csv
import html
import os
import pickle
import platform
import re
import sys
import time
from collections import Counter
from pathlib import Path
from typing import Any


METHOD_DIR = Path(__file__).resolve().parent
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
    parser.add_argument("--mode", choices=("discover", "score"), default="discover")
    parser.add_argument("--split", default="discovery")
    parser.add_argument("--generation-max-docs", type=int, default=100)
    parser.add_argument("--score-max-docs", type=int, default=200)
    parser.add_argument("--max-concepts", type=int, default=5)
    parser.add_argument("--seed", type=int, default=42)
    parser.add_argument("--seed-term", default="pull request software risks and failure mechanisms")
    parser.add_argument("--n-synth", type=int, default=1)
    parser.add_argument("--batch-size", type=int, default=5)
    parser.add_argument("--match-threshold", type=float, default=1.0)
    parser.add_argument("--provider", choices=("auto", "gemini", "openai"), default="auto")
    parser.add_argument("--gemini-requests-per-minute", type=int, default=10)
    parser.add_argument("--distill-model")
    parser.add_argument("--embedding-model")
    parser.add_argument("--synthesis-model")
    parser.add_argument("--score-model")
    parser.add_argument("--instance", help="Trusted lloom_instance.pkl from a discovery run")
    parser.add_argument("--output-root", default=str(METHOD_DIR / "outputs"))
    parser.add_argument("--allow-pending-review", action="store_true")
    return parser.parse_args()


def load_environment(args: argparse.Namespace) -> None:
    from dotenv import load_dotenv

    for candidate in [METHOD_DIR / ".env", *[parent / ".env" for parent in METHOD_DIR.parents]]:
        if candidate.is_file():
            load_dotenv(candidate, override=False)
            break
    if args.provider == "auto":
        if os.getenv("GEMINI_API_KEY"):
            args.provider = "gemini"
        elif os.getenv("OPENAI_API_KEY"):
            args.provider = "openai"
        else:
            raise EnvironmentError(
                "Neither GEMINI_API_KEY nor OPENAI_API_KEY was found in the repository .env file."
            )

    key_name = "GEMINI_API_KEY" if args.provider == "gemini" else "OPENAI_API_KEY"
    if not os.getenv(key_name):
        raise EnvironmentError(
            f"{key_name} is missing. Put it in the ignored repository .env file; "
            "do not put a real key in .env.example."
        )

    defaults = {
        "gemini": {
            "distill_model": "gemini-3.5-flash-lite",
            "embedding_model": "gemini-embedding-001",
            "synthesis_model": "gemini-3.8-flash",
            "score_model": "gemini-3.5-flash-lite",
        },
        "openai": {
            "distill_model": "gpt-4o-mini",
            "embedding_model": "text-embedding-3-large",
            "synthesis_model": "gpt-4o",
            "score_model": "gpt-4o-mini",
        },
    }[args.provider]
    for argument, value in defaults.items():
        if getattr(args, argument) is None:
            setattr(args, argument, value)


def to_frame(documents: list[Any]):
    import pandas as pd

    return pd.DataFrame(
        {
            "episode_id": [item.episode_id for item in documents],
            "text": [item.text for item in documents],
            "project": [item.project for item in documents],
            "jira_key": [item.jira_key for item in documents],
        }
    )


GEMINI_OPENAI_BASE_URL = "https://generativelanguage.googleapis.com/v1beta/openai/"


def setup_gemini_async_client(api_key: str):
    from openai import AsyncOpenAI

    return AsyncOpenAI(api_key=api_key, base_url=GEMINI_OPENAI_BASE_URL)


def setup_gemini_embedding_client(api_key: str):
    from openai import OpenAI

    return OpenAI(api_key=api_key, base_url=GEMINI_OPENAI_BASE_URL)


async def call_gemini_llm(model: Any, prompt: str) -> tuple[str | None, tuple[int, int]]:
    response = None
    for attempt in range(6):
        try:
            response = await model.client.chat.completions.create(
                model=model.name,
                temperature=model.args.get("temperature", 0),
                messages=[
                    {
                        "role": "system",
                        "content": "Identify and describe recurring patterns in the supplied text evidence.",
                    },
                    {"role": "user", "content": prompt},
                ],
            )
            break
        except Exception as error:
            status = getattr(error, "status_code", None)
            if status != 429 or attempt == 5:
                raise
            match = re.search(r"retry in\s+([0-9.]+)s", str(error), flags=re.IGNORECASE)
            delay = float(match.group(1)) + 2 if match else min(60, 10 * (attempt + 1))
            print(f"Gemini rate limit reached; retrying in {delay:.1f}s.")
            await asyncio.sleep(delay)

    usage = getattr(response, "usage", None)
    input_tokens = int(getattr(usage, "prompt_tokens", 0) or 0)
    output_tokens = int(getattr(usage, "completion_tokens", 0) or 0)
    content = response.choices[0].message.content if response and response.choices else None
    return content, (input_tokens, output_tokens)


def call_gemini_embeddings(model: Any, texts: Any) -> tuple[list[list[float]], int]:
    values = [str(value) for value in texts]
    response = None
    for attempt in range(6):
        try:
            response = model.client.embeddings.create(model=model.name, input=values)
            break
        except Exception as error:
            status = getattr(error, "status_code", None)
            if status != 429 or attempt == 5:
                raise
            match = re.search(r"retry in\s+([0-9.]+)s", str(error), flags=re.IGNORECASE)
            delay = float(match.group(1)) + 2 if match else min(60, 10 * (attempt + 1))
            print(f"Gemini embedding rate limit reached; retrying in {delay:.1f}s.")
            time.sleep(delay)

    usage = getattr(response, "usage", None)
    tokens = int(
        getattr(usage, "prompt_tokens", getattr(usage, "total_tokens", 0)) or 0
    )
    return [item.embedding for item in response.data], tokens


def create_workbench(args: argparse.Namespace, documents: list[Any]):
    import nltk

    try:
        nltk.data.find("tokenizers/punkt_tab")
    except LookupError as error:
        raise RuntimeError("NLTK punkt_tab is missing. Rerun setup.ps1.") from error

    # text_lloom 0.8.2.1 calls nltk.download() on every import even when the
    # resource is already installed. Avoid that unnecessary network request.
    original_nltk_download = nltk.download
    nltk.download = lambda package, *a, **kw: True if package == "punkt_tab" else original_nltk_download(package, *a, **kw)
    try:
        import text_lloom.workbench as wb
    finally:
        nltk.download = original_nltk_download
    from text_lloom.llm import EmbedModel, Model, OpenAIEmbedModel, OpenAIModel

    if args.provider == "gemini":
        api_key = os.environ["GEMINI_API_KEY"]
        rate_limit = (1, 60 / args.gemini_requests_per_minute)
        distill_model = Model(
            args.distill_model, setup_gemini_async_client, call_gemini_llm,
            api_key=api_key, rate_limit=rate_limit, temperature=0,
        )
        cluster_model = EmbedModel(
            args.embedding_model, setup_gemini_embedding_client, call_gemini_embeddings,
            api_key=api_key, batch_size=100,
        )
        synth_model = Model(
            args.synthesis_model, setup_gemini_async_client, call_gemini_llm,
            api_key=api_key, rate_limit=rate_limit, temperature=0,
        )
        score_model = Model(
            args.score_model, setup_gemini_async_client, call_gemini_llm,
            api_key=api_key, rate_limit=rate_limit, temperature=0,
        )
    else:
        api_key = os.environ["OPENAI_API_KEY"]
        distill_model = OpenAIModel(name=args.distill_model, api_key=api_key)
        cluster_model = OpenAIEmbedModel(name=args.embedding_model, api_key=api_key)
        synth_model = OpenAIModel(name=args.synthesis_model, api_key=api_key)
        score_model = OpenAIModel(name=args.score_model, api_key=api_key)

    return wb.lloom(
        df=to_frame(documents),
        text_col="text",
        id_col="episode_id",
        distill_model=distill_model,
        cluster_model=cluster_model,
        synth_model=synth_model,
        score_model=score_model,
    )


def concept_records(instance: Any) -> list[dict[str, Any]]:
    records = []
    for concept_id, concept in instance.concepts.items():
        value = concept.to_dict()
        value["id"] = str(value.get("id") or concept_id)
        value["active"] = bool(value.get("active", getattr(concept, "active", False)))
        records.append(value)
    return records


def score_rows(score_df: Any, threshold: float) -> list[dict[str, Any]]:
    rows: list[dict[str, Any]] = []
    for raw in score_df.to_dict(orient="records"):
        score = float(raw.get("score", raw.get("concept_score", 0.0)) or 0.0)
        text = str(raw.get("text", "") or "")
        quote = str(raw.get("highlight", raw.get("quote", "")) or "").strip()
        matched = score >= threshold
        rows.append(
            {
                "episode_id": str(raw.get("doc_id", raw.get("episode_id", ""))),
                "concept_id": str(raw.get("concept_id", "")),
                "concept_name": str(raw.get("concept_name", "")),
                "concept_criteria": str(raw.get("concept_prompt", "")),
                "score": score,
                "matched": matched,
                "rationale": str(raw.get("rationale", "") or ""),
                "evidence_quote": quote,
                "evidence_valid": bool(not quote or quote in text),
            }
        )
    return rows


def write_assignments(path: Path, rows: list[dict[str, Any]]) -> None:
    fields = [
        "episode_id", "concept_id", "concept_name", "concept_criteria", "score",
        "matched", "rationale", "evidence_quote", "evidence_valid",
    ]
    with path.open("w", encoding="utf-8-sig", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=fields)
        writer.writeheader()
        writer.writerows(rows)


def write_report(path: Path, concepts: list[dict[str, Any]], rows: list[dict[str, Any]]) -> None:
    counts = Counter(row["concept_name"] for row in rows if row["matched"])
    concept_html = "".join(
        "<tr>"
        f"<td>{html.escape(str(item.get('name', '')))}</td>"
        f"<td>{html.escape(str(item.get('prompt', '')))}</td>"
        f"<td>{counts.get(str(item.get('name', '')), 0)}</td>"
        f"<td>{html.escape(', '.join(map(str, item.get('example_ids', []) or [])))}</td>"
        "</tr>"
        for item in concepts if item.get("active", True)
    )
    assignment_html = "".join(
        "<tr>"
        f"<td>{html.escape(row['episode_id'])}</td>"
        f"<td>{html.escape(row['concept_name'])}</td>"
        f"<td>{row['score']:.2f}</td>"
        f"<td>{html.escape(row['evidence_quote'])}</td>"
        f"<td>{'yes' if row['evidence_valid'] else 'NO'}</td>"
        "</tr>"
        for row in rows if row["matched"]
    )
    path.write_text(
        f"""<!doctype html><html lang="en"><head><meta charset="utf-8"><title>LLooM PR-risk concepts</title>
<style>body{{font:14px system-ui;margin:28px;color:#172033}}table{{border-collapse:collapse;width:100%;margin:15px 0 30px}}th,td{{border:1px solid #d7dce5;padding:8px;vertical-align:top}}th{{background:#263b68;color:white;text-align:left}}tr:nth-child(even){{background:#f6f8fb}}</style></head><body>
<h1>LLooM PR-risk concepts</h1><h2>Selected concepts</h2><table><thead><tr><th>Concept</th><th>Inclusion criteria</th><th>Matches</th><th>Examples</th></tr></thead><tbody>{concept_html}</tbody></table>
<h2>Matched episodes</h2><table><thead><tr><th>Episode</th><th>Concept</th><th>Score</th><th>Evidence</th><th>Valid quote</th></tr></thead><tbody>{assignment_html}</tbody></table></body></html>""",
        encoding="utf-8",
    )


def persist_results(output: Path, instance: Any, score_df: Any, threshold: float) -> dict[str, Any]:
    concepts = concept_records(instance)
    active = [item for item in concepts if item.get("active")]
    write_json(output / "concepts.json", {"concepts": concepts, "selected_concepts": active})
    score_df.to_csv(output / "concept_scores.csv", index=False, encoding="utf-8-sig")
    rows = score_rows(score_df, threshold)
    write_assignments(output / "concept_assignments.csv", rows)
    try:
        instance.export_df().to_csv(output / "concept_summary.csv", index=False, encoding="utf-8-sig")
    except Exception as error:
        write_json(output / "concept_summary_error.json", {"error": str(error)[:1000]})
    write_report(output / "lloom_report.html", active or concepts, rows)
    instance.save(folder=str(output), file_name="lloom_instance")
    return {
        "generated_concepts": len(concepts),
        "selected_concepts": len(active),
        "matched_assignments": sum(row["matched"] for row in rows),
        "invalid_evidence_quotes": sum(row["matched"] and not row["evidence_valid"] for row in rows),
    }


async def discover(args: argparse.Namespace, documents: list[Any], output: Path) -> tuple[int, int, dict]:
    generation_documents = sample_documents(
        documents, maximum=args.generation_max_docs, seed=args.seed, project_aware=True
    )
    scoring_documents = sample_documents(
        documents, maximum=args.score_max_docs, seed=args.seed + 1, project_aware=True
    )
    write_input_manifest(output / "generation_manifest.json", generation_documents)
    write_input_manifest(output / "scoring_manifest.json", scoring_documents)

    instance = create_workbench(args, generation_documents)
    await instance.gen(seed=args.seed_term, n_synth=args.n_synth, debug=False)
    await instance.select_auto(max_concepts=args.max_concepts)
    score_df = await instance.score(
        df=to_frame(scoring_documents),
        batch_size=args.batch_size,
        get_highlights=True,
        debug=False,
    )
    summary = persist_results(output, instance, score_df, args.match_threshold)
    instance.summary(verbose=True)
    return len(generation_documents), len(scoring_documents), summary


async def score_existing(args: argparse.Namespace, documents: list[Any], output: Path) -> tuple[int, int, dict]:
    if not args.instance:
        raise ValueError("--instance is required in score mode")
    instance_path = Path(args.instance).expanduser().resolve()
    if not instance_path.is_file():
        raise FileNotFoundError(f"LLooM instance not found: {instance_path}")
    with instance_path.open("rb") as handle:
        instance = pickle.load(handle)  # Only load a trusted instance created by this project.
    scoring_documents = sample_documents(
        documents, maximum=args.score_max_docs, seed=args.seed, project_aware=True
    )
    # LLooM deliberately removes unpickleable model clients when saving a session.
    # Recreate those clients before applying the frozen concepts to a new split.
    model_source = create_workbench(args, scoring_documents)
    instance.distill_model = model_source.distill_model
    instance.cluster_model = model_source.cluster_model
    instance.synth_model = model_source.synth_model
    instance.score_model = model_source.score_model
    write_input_manifest(output / "scoring_manifest.json", scoring_documents)
    score_df = await instance.score(
        df=to_frame(scoring_documents),
        batch_size=args.batch_size,
        get_highlights=True,
        debug=False,
    )
    summary = persist_results(output, instance, score_df, args.match_threshold)
    return 0, len(scoring_documents), summary


async def main_async(args: argparse.Namespace) -> None:
    if args.max_concepts < 2 or args.max_concepts > 20:
        raise ValueError("--max-concepts must be between 2 and 20")
    if not 0 <= args.match_threshold <= 1:
        raise ValueError("--match-threshold must be between 0 and 1")
    if args.gemini_requests_per_minute < 1:
        raise ValueError("--gemini-requests-per-minute must be at least 1")
    if args.mode == "discover" and args.split != "discovery":
        raise ValueError("Concept discovery must use --split discovery")
    load_environment(args)
    documents, source_metadata = load_documents(
        args.input, split=args.split, allow_pending_review=args.allow_pending_review
    )
    output = create_run_directory(args.output_root, f"{args.mode}_{args.split}")
    started = time.perf_counter()
    if args.mode == "discover":
        generation_count, scoring_count, result_summary = await discover(args, documents, output)
    else:
        generation_count, scoring_count, result_summary = await score_existing(args, documents, output)
    write_json(
        output / "run_metadata.json",
        {
            "method": "LLooM official concept-induction pipeline",
            "mode": args.mode,
            "source": source_metadata,
            "generation_documents": generation_count,
            "scored_documents": scoring_count,
            "max_concepts": args.max_concepts,
            "result_summary": result_summary,
            "seed": args.seed,
            "seed_term": args.seed_term,
            "n_synth": args.n_synth,
            "batch_size": args.batch_size,
            "match_threshold": args.match_threshold,
            "gemini_requests_per_minute": (
                args.gemini_requests_per_minute if args.provider == "gemini" else None
            ),
            "models": {
                "provider": args.provider,
                "distill": args.distill_model,
                "embedding": args.embedding_model,
                "synthesis": args.synthesis_model,
                "score": args.score_model,
            },
            "instance_source": args.instance,
            "elapsed_seconds": round(time.perf_counter() - started, 3),
            "python": platform.python_version(),
        },
    )
    print(f"Finished. Results: {output}")


if __name__ == "__main__":
    asyncio.run(main_async(parse_args()))
