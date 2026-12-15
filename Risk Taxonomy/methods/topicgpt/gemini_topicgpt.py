"""Small, auditable TopicGPT-style stages implemented with Google Gemini."""

from __future__ import annotations

import csv
import hashlib
import html
import json
import os
import re
import time
from collections import Counter
from pathlib import Path
from typing import Any, Callable, Iterable


GENERATION_SCHEMA = {
    "type": "object",
    "properties": {
        "action": {"type": "string", "enum": ["existing", "new", "none"]},
        "topic_label": {"type": "string"},
        "description": {"type": "string"},
        "evidence_quote": {"type": "string"},
        "rationale": {"type": "string"},
    },
    "required": ["action", "topic_label", "description", "evidence_quote", "rationale"],
}

REFINEMENT_SCHEMA = {
    "type": "object",
    "properties": {
        "merges": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {
                    "source_labels": {"type": "array", "items": {"type": "string"}},
                    "target_label": {"type": "string"},
                    "target_description": {"type": "string"},
                    "rationale": {"type": "string"},
                },
                "required": ["source_labels", "target_label", "target_description", "rationale"],
            },
        }
    },
    "required": ["merges"],
}

ASSIGNMENT_SCHEMA = {
    "type": "object",
    "properties": {
        "assignments": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {
                    "topic_label": {"type": "string"},
                    "evidence_quote": {"type": "string"},
                    "rationale": {"type": "string"},
                    "confidence": {"type": "number", "minimum": 0, "maximum": 1},
                },
                "required": ["topic_label", "evidence_quote", "rationale", "confidence"],
            },
        }
    },
    "required": ["assignments"],
}


def load_environment(method_dir: Path) -> None:
    """Load the nearest ignored .env without logging any secret."""
    from dotenv import load_dotenv

    candidates = [method_dir / ".env"] + [parent / ".env" for parent in method_dir.parents]
    for candidate in candidates:
        if candidate.is_file():
            load_dotenv(candidate, override=False)
            break


def _normalise_label(value: str) -> str:
    return re.sub(r"[^a-z0-9]+", " ", value.lower()).strip()


def _topic_lines(topics: Iterable[dict[str, Any]]) -> str:
    return "\n".join(
        f"- {topic['label']}: {topic['description']}" for topic in topics
    )


def _json_dump_line(handle: Any, value: dict[str, Any]) -> None:
    handle.write(json.dumps(value, ensure_ascii=False, default=str) + "\n")
    handle.flush()


def _safe_error(error: Exception, api_key: str) -> str:
    message = str(error)
    if api_key:
        message = message.replace(api_key, "[REDACTED]")
    return message[:1000]


def read_topics(path: Path) -> list[dict[str, Any]]:
    if not path.is_file():
        raise FileNotFoundError(f"Topic file not found: {path}")
    if path.suffix.lower() == ".json":
        value = json.loads(path.read_text(encoding="utf-8-sig"))
        topics = value.get("topics", value) if isinstance(value, dict) else value
    else:
        topics = []
        for line in path.read_text(encoding="utf-8-sig").splitlines():
            if line != line.lstrip():
                continue
            match = re.match(r"^\s*(?:\[\d+\]|[-*])\s*([^:]+):\s*(.+?)\s*$", line)
            if match:
                label = match.group(1).strip().strip("*").strip()
                topics.append(
                    {
                        "label": label,
                        "description": match.group(2).strip(),
                        "source": "starter",
                        "frequency": 0,
                    }
                )
    if not isinstance(topics, list) or not topics:
        raise ValueError(f"No parser-compatible topics found in {path}")

    cleaned = []
    seen = set()
    for item in topics:
        label = str(item.get("label", "")).strip()
        description = str(item.get("description", "")).strip()
        key = _normalise_label(label)
        if not label or not description or key in seen:
            continue
        seen.add(key)
        cleaned.append(
            {
                "label": label,
                "description": description,
                "source": str(item.get("source", "loaded")),
                "frequency": int(item.get("frequency", 0) or 0),
            }
        )
    if not cleaned:
        raise ValueError(f"Topic file has no valid unique topics: {path}")
    return cleaned


def write_topics(json_path: Path, markdown_path: Path, topics: list[dict[str, Any]]) -> None:
    json_path.write_text(
        json.dumps({"topics": topics}, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )
    lines = ["# TopicGPT risk taxonomy", ""]
    for topic in topics:
        lines.append(f"- **{topic['label']}**: {topic['description']}")
        lines.append(f"  - Source: {topic.get('source', 'unknown')}; generation frequency: {topic.get('frequency', 0)}")
    markdown_path.write_text("\n".join(lines) + "\n", encoding="utf-8")


class GeminiRunner:
    def __init__(
        self,
        config: dict[str, Any],
        *,
        client: Any | None = None,
        sleep: Callable[[float], None] = time.sleep,
    ) -> None:
        api_key_env = str(config.get("api_key_env", "GEMINI_API_KEY"))
        self.api_key = os.getenv(api_key_env, "")
        if client is None and not self.api_key:
            raise EnvironmentError(
                f"{api_key_env} is missing. Put it in the ignored repository .env file, not .env.example."
            )
        if client is None:
            from google import genai

            client = genai.Client(api_key=self.api_key)
        self.client = client
        self.sleep = sleep
        self.temperature = float(config.get("temperature", 0.0))
        self.request_delay = max(0.0, float(config.get("request_delay_seconds", 1.0)))
        self.retry_delay = max(0.0, float(config.get("retry_delay_seconds", 2.0)))
        self.max_retries = max(1, int(config.get("max_retries", 4)))
        self.usage = {
            "requests": 0,
            "prompt_tokens": 0,
            "output_tokens": 0,
            "thinking_tokens": 0,
            "total_tokens": 0,
        }

    def call(self, *, model: str, stage: str, prompt: str, schema: dict[str, Any]) -> tuple[dict, dict]:
        last_error: Exception | None = None
        for attempt in range(1, self.max_retries + 1):
            try:
                response = self.client.models.generate_content(
                    model=model,
                    contents=prompt,
                    config={
                        "temperature": self.temperature,
                        "response_mime_type": "application/json",
                        "response_json_schema": schema,
                    },
                )
                payload = getattr(response, "parsed", None)
                if not isinstance(payload, dict):
                    payload = json.loads(response.text)
                usage_object = getattr(response, "usage_metadata", None)
                usage = {
                    "prompt_tokens": int(getattr(usage_object, "prompt_token_count", 0) or 0),
                    "output_tokens": int(getattr(usage_object, "candidates_token_count", 0) or 0),
                    "thinking_tokens": int(getattr(usage_object, "thoughts_token_count", 0) or 0),
                    "total_tokens": int(getattr(usage_object, "total_token_count", 0) or 0),
                }
                self.usage["requests"] += 1
                for name, value in usage.items():
                    self.usage[name] += value
                metadata = {
                    "stage": stage,
                    "model": model,
                    "model_version": getattr(response, "model_version", None),
                    "prompt_sha256": hashlib.sha256(prompt.encode("utf-8")).hexdigest(),
                    "usage": usage,
                    "attempt": attempt,
                }
                if self.request_delay:
                    self.sleep(self.request_delay)
                return payload, metadata
            except Exception as error:
                last_error = error
                if attempt < self.max_retries:
                    self.sleep(self.retry_delay * (2 ** (attempt - 1)))
        raise RuntimeError(f"Gemini {stage} failed: {_safe_error(last_error or Exception('unknown'), self.api_key)}")


def _generation_prompt(document_text: str, topics: list[dict[str, Any]]) -> str:
    return f"""You are performing TopicGPT-style software-risk topic generation.

Goal: discover specific, recurring PR risk/failure mechanisms from Jira issue + fixing-PR episodes.
The topic list below began with only a few examples and is NOT exhaustive.

CURRENT TOPICS
{_topic_lines(topics)}

DOCUMENT
{document_text}

Decide whether the document provides clear evidence for one current topic, a genuinely new
specific risk topic, or no usable risk. Reuse a current label whenever it fits. Create a new
topic only when no current topic captures the main failure mechanism. Do not create project,
component, Jira, PR, or generic "bug/fix" topics. The evidence_quote must be copied verbatim
from DOCUMENT. If action is none, return empty strings for topic fields and evidence_quote.
"""


def _validate_generation(payload: dict[str, Any], text: str, topics: list[dict[str, Any]]) -> list[str]:
    errors: list[str] = []
    action = str(payload.get("action", ""))
    label = str(payload.get("topic_label", "")).strip()
    quote = str(payload.get("evidence_quote", "")).strip()
    known = {_normalise_label(topic["label"]) for topic in topics}
    if action not in {"existing", "new", "none"}:
        errors.append("invalid action")
    if action == "existing" and _normalise_label(label) not in known:
        errors.append("existing label is not in current topic list")
    if action == "new" and (not label or not str(payload.get("description", "")).strip()):
        errors.append("new topic needs label and description")
    if action != "none" and (not quote or quote not in text):
        errors.append("evidence quote is not an exact document substring")
    return errors


def generate_topics(
    *,
    runner: GeminiRunner,
    model: str,
    documents: Iterable[Any],
    topics: list[dict[str, Any]],
    output_path: Path,
    max_chars: int,
) -> tuple[list[dict[str, Any]], dict[str, Any]]:
    """Incrementally update a topic list in document order, as TopicGPT does."""
    current = [dict(topic) for topic in topics]
    starter_count = len(current)
    new_topics = 0
    invalid = 0
    reused = 0
    none_count = 0
    with output_path.open("w", encoding="utf-8", newline="\n") as handle:
        document_list = list(documents)
        for index, document in enumerate(document_list, start=1):
            print(f"Topic generation {index}/{len(document_list)}: {document.episode_id}")
            visible_text = document.text[:max_chars]
            prompt = _generation_prompt(visible_text, current)
            try:
                payload, api = runner.call(
                    model=model,
                    stage="generation",
                    prompt=prompt,
                    schema=GENERATION_SCHEMA,
                )
                errors = _validate_generation(payload, visible_text, current)
            except Exception as error:
                payload, api, errors = {}, {}, [_safe_error(error, runner.api_key)]

            record = {
                "episode_id": document.episode_id,
                "project": document.project,
                "position": index,
                "response": payload,
                "validation_errors": errors,
                "api": api,
            }
            if errors:
                invalid += 1
                record["applied"] = False
            else:
                action = payload["action"]
                record["applied"] = True
                if action == "none":
                    none_count += 1
                else:
                    key = _normalise_label(payload["topic_label"])
                    match = next((topic for topic in current if _normalise_label(topic["label"]) == key), None)
                    if match is not None:
                        match["frequency"] = int(match.get("frequency", 0)) + 1
                        reused += 1
                    elif action == "new":
                        current.append(
                            {
                                "label": str(payload["topic_label"]).strip(),
                                "description": str(payload["description"]).strip(),
                                "source": "discovered",
                                "frequency": 1,
                            }
                        )
                        new_topics += 1
                    else:
                        record["applied"] = False
                        record["validation_errors"] = ["normalised existing label could not be resolved"]
                        invalid += 1
            _json_dump_line(handle, record)

    return current, {
        "starter_topic_count": starter_count,
        "new_topic_count": new_topics,
        "final_topic_count_before_refinement": len(current),
        "existing_topic_decisions": reused,
        "no_topic_decisions": none_count,
        "invalid_or_failed_decisions": invalid,
    }


def refine_topics(
    *,
    runner: GeminiRunner,
    model: str,
    topics: list[dict[str, Any]],
    output_path: Path,
) -> tuple[list[dict[str, Any]], dict[str, Any]]:
    """Merge only semantic near-duplicates; never silently remove a distinct risk."""
    prompt = f"""You are refining a discovered PR-risk taxonomy.

TOPICS
{_topic_lines(topics)}

Return merge proposals only for clear semantic duplicates or near-duplicates. Do not merge
topics merely because they are related, share words, or occur in the same subsystem. Every
source label must exactly match a provided label. Each proposal needs at least two sources.
Return an empty merges array when no safe merge exists.
"""
    payload, api = runner.call(
        model=model,
        stage="refinement",
        prompt=prompt,
        schema=REFINEMENT_SCHEMA,
    )
    current = [dict(topic) for topic in topics]
    applied: list[dict[str, Any]] = []
    rejected: list[dict[str, Any]] = []
    for proposal in payload.get("merges", []):
        sources = [str(label).strip() for label in proposal.get("source_labels", [])]
        source_keys = {_normalise_label(label) for label in sources if label}
        available = {_normalise_label(topic["label"]): topic for topic in current}
        target_label = str(proposal.get("target_label", "")).strip()
        target_description = str(proposal.get("target_description", "")).strip()
        target_key = _normalise_label(target_label)
        reason = None
        if len(source_keys) < 2 or not source_keys.issubset(available):
            reason = "sources must contain at least two exact available labels"
        elif not target_label or not target_description:
            reason = "target label and description are required"
        elif target_key in available and target_key not in source_keys:
            reason = "target collides with a topic outside the proposed merge"
        if reason:
            rejected.append({"proposal": proposal, "reason": reason})
            continue

        merged_frequency = sum(int(available[key].get("frequency", 0)) for key in source_keys)
        current = [topic for topic in current if _normalise_label(topic["label"]) not in source_keys]
        current.append(
            {
                "label": target_label,
                "description": target_description,
                "source": "refined_merge",
                "frequency": merged_frequency,
            }
        )
        applied.append(proposal)

    output = {"api": api, "proposed": payload.get("merges", []), "applied": applied, "rejected": rejected}
    output_path.write_text(json.dumps(output, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    return current, {
        "status": "success",
        "proposals": len(payload.get("merges", [])),
        "merges_applied": len(applied),
        "proposals_rejected_by_validation": len(rejected),
        "final_topic_count": len(current),
    }


def _assignment_prompt(document_text: str, topics: list[dict[str, Any]], correction: str = "") -> str:
    return f"""You are assigning a frozen PR-risk taxonomy to one Jira + fixing-PR episode.

FROZEN TOPICS
{_topic_lines(topics)}

DOCUMENT
{document_text}

Assign zero, one, or several topics only when the document contains direct evidence. Each
topic_label must exactly match a frozen label. Each evidence_quote must be copied verbatim
from DOCUMENT and should be the shortest sufficient span. Do not infer a risk only from a
project/component name. Use an empty assignments array if evidence is insufficient.
{correction}
"""


def _validate_assignments(
    payload: dict[str, Any], text: str, topics: list[dict[str, Any]]
) -> tuple[list[dict[str, Any]], list[str]]:
    known = {_normalise_label(topic["label"]): topic["label"] for topic in topics}
    valid: list[dict[str, Any]] = []
    errors: list[str] = []
    assignments = payload.get("assignments", [])
    if not isinstance(assignments, list):
        return [], ["assignments is not a list"]
    seen = set()
    for number, assignment in enumerate(assignments, start=1):
        label = str(assignment.get("topic_label", "")).strip()
        quote = str(assignment.get("evidence_quote", "")).strip()
        key = _normalise_label(label)
        if key not in known:
            errors.append(f"assignment {number}: label is not in frozen taxonomy")
            continue
        if not quote or quote not in text:
            errors.append(f"assignment {number}: quote is not an exact document substring")
            continue
        if key in seen:
            errors.append(f"assignment {number}: duplicate topic label")
            continue
        seen.add(key)
        valid.append(
            {
                "topic_label": known[key],
                "evidence_quote": quote,
                "rationale": str(assignment.get("rationale", "")).strip(),
                "confidence": max(0.0, min(1.0, float(assignment.get("confidence", 0.0)))),
            }
        )
    return valid, errors


def assign_documents(
    *,
    runner: GeminiRunner,
    model: str,
    documents: Iterable[Any],
    topics: list[dict[str, Any]],
    initial_path: Path,
    final_path: Path,
    correct_invalid: bool,
    max_chars: int,
) -> tuple[list[dict[str, Any]], dict[str, Any]]:
    """Assign frozen topics and optionally make one grounded correction call."""
    rows: list[dict[str, Any]] = []
    corrected_count = 0
    invalid_count = 0
    no_topic_count = 0
    document_list = list(documents)
    with initial_path.open("w", encoding="utf-8", newline="\n") as initial_handle, final_path.open(
        "w", encoding="utf-8", newline="\n"
    ) as final_handle:
        for index, document in enumerate(document_list, start=1):
            print(f"Topic assignment {index}/{len(document_list)}: {document.episode_id}")
            visible_text = document.text[:max_chars]
            prompt = _assignment_prompt(visible_text, topics)
            try:
                payload, api = runner.call(
                    model=model,
                    stage="assignment",
                    prompt=prompt,
                    schema=ASSIGNMENT_SCHEMA,
                )
                valid, errors = _validate_assignments(payload, visible_text, topics)
            except Exception as error:
                payload, api, valid, errors = {}, {}, [], [_safe_error(error, runner.api_key)]

            initial_record = {
                "episode_id": document.episode_id,
                "project": document.project,
                "response": payload,
                "valid_assignments": valid,
                "validation_errors": errors,
                "api": api,
            }
            _json_dump_line(initial_handle, initial_record)
            corrected = False
            if errors and correct_invalid:
                correction_note = "\nThe earlier response failed validation:\n- " + "\n- ".join(errors)
                correction_note += "\nReturn a fully corrected response; do not repeat invalid entries."
                try:
                    payload, correction_api = runner.call(
                        model=model,
                        stage="correction",
                        prompt=_assignment_prompt(visible_text, topics, correction_note),
                        schema=ASSIGNMENT_SCHEMA,
                    )
                    valid, errors = _validate_assignments(payload, visible_text, topics)
                    api = {"initial": api, "correction": correction_api}
                    corrected = not errors
                    corrected_count += int(corrected)
                except Exception as error:
                    errors.append(_safe_error(error, runner.api_key))

            if errors:
                invalid_count += 1
            if not valid:
                no_topic_count += 1
                rows.append(
                    {
                        "episode_id": document.episode_id,
                        "project": document.project,
                        "jira_key": document.jira_key,
                        "topic_label": "",
                        "confidence": "",
                        "evidence_quote": "",
                        "rationale": "",
                        "status": "invalid" if errors else "no_topic",
                        "corrected": corrected,
                    }
                )
            else:
                for assignment in valid:
                    rows.append(
                        {
                            "episode_id": document.episode_id,
                            "project": document.project,
                            "jira_key": document.jira_key,
                            **assignment,
                            "status": "valid" if not errors else "partially_valid",
                            "corrected": corrected,
                        }
                    )
            _json_dump_line(
                final_handle,
                {
                    "episode_id": document.episode_id,
                    "project": document.project,
                    "assignments": valid,
                    "validation_errors": errors,
                    "corrected": corrected,
                    "api": api,
                },
            )

    return rows, {
        "documents": len(document_list),
        "assignment_rows": sum(bool(row["topic_label"]) for row in rows),
        "documents_without_topic": no_topic_count,
        "documents_invalid_after_correction": invalid_count,
        "documents_corrected": corrected_count,
    }


def write_assignment_csv(path: Path, rows: list[dict[str, Any]]) -> None:
    fields = [
        "episode_id",
        "project",
        "jira_key",
        "topic_label",
        "confidence",
        "evidence_quote",
        "rationale",
        "status",
        "corrected",
    ]
    with path.open("w", encoding="utf-8-sig", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=fields)
        writer.writeheader()
        writer.writerows(rows)


def write_html_report(path: Path, topics: list[dict[str, Any]], rows: list[dict[str, Any]]) -> None:
    counts = Counter(row["topic_label"] for row in rows if row["topic_label"])
    topic_rows = "".join(
        "<tr>"
        f"<td>{html.escape(topic['label'])}</td>"
        f"<td>{html.escape(topic['description'])}</td>"
        f"<td>{counts.get(topic['label'], 0)}</td>"
        f"<td>{html.escape(str(topic.get('source', '')))}</td>"
        "</tr>"
        for topic in topics
    )
    evidence_rows = "".join(
        "<tr>"
        f"<td>{html.escape(str(row['episode_id']))}</td>"
        f"<td>{html.escape(str(row['project']))}</td>"
        f"<td>{html.escape(str(row['topic_label']))}</td>"
        f"<td>{html.escape(str(row['confidence']))}</td>"
        f"<td>{html.escape(str(row['evidence_quote']))}</td>"
        f"<td>{html.escape(str(row['status']))}</td>"
        "</tr>"
        for row in rows
    )
    document = f"""<!doctype html>
<html lang="en"><head><meta charset="utf-8"><title>TopicGPT risk taxonomy</title>
<style>
body{{font:14px system-ui;margin:28px;color:#172033}} table{{border-collapse:collapse;width:100%;margin:16px 0 32px}}
th,td{{border:1px solid #d7dce5;padding:8px;vertical-align:top}} th{{background:#263b68;color:white;text-align:left}}
tr:nth-child(even){{background:#f6f8fb}} h1,h2{{color:#263b68}}
</style></head><body>
<h1>TopicGPT PR-risk results</h1>
<h2>Frozen taxonomy</h2><table><thead><tr><th>Topic</th><th>Description</th><th>Assigned episodes</th><th>Source</th></tr></thead><tbody>{topic_rows}</tbody></table>
<h2>Grounded assignments</h2><table><thead><tr><th>Episode</th><th>Project</th><th>Topic</th><th>Confidence</th><th>Evidence quote</th><th>Status</th></tr></thead><tbody>{evidence_rows}</tbody></table>
</body></html>"""
    path.write_text(document, encoding="utf-8")
