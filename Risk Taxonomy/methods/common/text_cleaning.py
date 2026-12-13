"""Deterministic preparation of topic-discovery text.

The canonical dataset keeps the original Jira and pull-request fields.  This
module derives a cleaner ``analysis_text`` view without changing that evidence.
It deliberately uses only the Python standard library so every taxonomy method
can apply exactly the same policy.
"""

from __future__ import annotations

import html
import re
import unicodedata
from collections import Counter
from dataclasses import dataclass
from typing import Any, Iterable


ANALYSIS_TEXT_POLICY_VERSION = "analysis-text-v2.0.0"


@dataclass(frozen=True)
class AnalysisTextResult:
    text: str
    problem_text: str
    repair_text: str
    cleaning_log: dict[str, int]


def split_analysis_text(value: str) -> tuple[str, str]:
    """Recover problem/repair sections from a persisted analysis_text value."""
    text = _text(value)
    if not text:
        return "", ""
    match = re.match(
        r"^Problem:\s*(.*?)(?:\n\s*Repair:\s*(.*))?$",
        text,
        flags=re.IGNORECASE | re.DOTALL,
    )
    if not match:
        return text, ""
    return (match.group(1) or "").strip(), (match.group(2) or "").strip()


_HTML_COMMENT = re.compile(r"<!--.*?-->", re.DOTALL)
_MARKDOWN_FENCED_BLOCK = re.compile(
    r"(?ms)^\s*```[^\n]*\n.*?^\s*```\s*$|^\s*~~~[^\n]*\n.*?^\s*~~~\s*$"
)
_JIRA_CODE_BLOCK = re.compile(r"(?is)\{code(?::[^}]*)?\}.*?\{code\}")
_JIRA_NOFORMAT_BLOCK = re.compile(r"(?is)\{noformat\}.*?\{noformat\}")
_HTML_CODE_BLOCK = re.compile(
    r"(?is)<pre(?:\s[^>]*)?>.*?</pre>|<code(?:\s[^>]*)?>.*?</code>"
)
_MARKDOWN_IMAGE = re.compile(r"!\[[^\]]*\]\([^)]*\)")
_MARKDOWN_LINK = re.compile(r"\[([^\]]+)\]\([^)]*\)")
_JIRA_LINK = re.compile(r"\[([^]|]+)\|https?://[^\]]+\]", re.IGNORECASE)
_JIRA_BLOCK_MARKER = re.compile(
    r"\{(?:noformat|code(?::[^}]+)?|panel(?::[^}]+)?|quote)\}", re.IGNORECASE
)
_URL = re.compile(r"https?://\S+|www\.\S+", re.IGNORECASE)
_EMAIL = re.compile(r"\b[A-Z0-9._%+-]+@[A-Z0-9.-]+\.[A-Z]{2,}\b", re.IGNORECASE)
_ISSUE_KEY = re.compile(r"\b[A-Z][A-Z0-9_]{1,20}-\d+\b", re.IGNORECASE)
_UUID = re.compile(
    r"\b[0-9a-f]{8}-[0-9a-f]{4}-[1-5][0-9a-f]{3}-[89ab][0-9a-f]{3}-[0-9a-f]{12}\b",
    re.IGNORECASE,
)
_HEX_HASH = re.compile(r"(?<![A-Za-z0-9])[0-9a-f]{12,64}(?![A-Za-z0-9])", re.IGNORECASE)
_ISO_TIMESTAMP = re.compile(
    r"\b(?:19|20)\d{2}[-/]\d{2}[-/]\d{2}(?:[T\s]\d{2}:\d{2}:\d{2}(?:[.,]\d+)?Z?)?\b"
)
_COMPACT_TIMESTAMP = re.compile(r"\b(?:19|20)\d{6}(?:T?\d{6,9})?\b", re.IGNORECASE)
_CLOCK_TIME = re.compile(r"(?<!\d)\d{2}:\d{2}:\d{2}(?:[.,]\d+)?(?!\d)")
_MONTH_DATE = re.compile(
    r"\b(?:jan(?:uary)?|feb(?:ruary)?|mar(?:ch)?|apr(?:il)?|may|jun(?:e)?|"
    r"jul(?:y)?|aug(?:ust)?|sep(?:tember)?|oct(?:ober)?|nov(?:ember)?|dec(?:ember)?)"
    r"\s+\d{1,2}(?:,\s*(?:19|20)\d{2})?\b",
    re.IGNORECASE,
)
_YEAR = re.compile(r"(?<!\d)(?:19|20)\d{2}(?!\d)")
_LONG_NUMBER = re.compile(r"(?<![A-Za-z0-9])\d{6,}(?![A-Za-z0-9])")
_VERSION_TOKEN = re.compile(
    r"(?<![A-Za-z0-9])v?\d+(?:\.\d+){2,}(?:[-._][A-Za-z0-9]+)*(?![A-Za-z0-9])",
    re.IGNORECASE,
)
_ARCHIVE_TOKEN = re.compile(
    r"(?<!\S)\S*(?:snapshot)?(?:\.?(?:jar|war|ear|class))(?!\S)", re.IGNORECASE
)
_ABSOLUTE_PATH = re.compile(
    r"(?<!\S)(?:[A-Za-z]:[\\/][^\s]+|/(?:home|users|usr|var|tmp|opt|private|build|workspace)/[^\s]+)",
    re.IGNORECASE,
)
_QUALIFIED_IDENTIFIER = re.compile(
    r"\b(?:[a-z_][A-Za-z0-9_$]*\.){2,}([A-Za-z_][A-Za-z0-9_$]*)\b"
)
_NUMERIC_LEADING_TOKEN = re.compile(r"(?<!\S)\d[A-Za-z0-9_.-]{6,}(?!\S)")
_COLLAPSED_PATH_TOKEN = re.compile(
    r"\b(?:fileusers|usrlocal|filevarlib|home[a-z0-9]+|workspace)[A-Za-z0-9_]{8,}\b",
    re.IGNORECASE,
)
_EXCEPTION_NAME = re.compile(
    r"\b(?:[A-Za-z_$][A-Za-z0-9_$]*\.)*([A-Z][A-Za-z0-9_$]*(?:Exception|Error|Failure))\b"
)
_SIGNATURE = re.compile(
    r"^\s*(signed-off-by|co-authored-by|reviewed-by|reported-by|tested-by|"
    r"acked-by|change-id|cc|r)\s*:",
    re.IGNORECASE,
)
_CHECKBOX = re.compile(r"^\s*(?:[-*+]\s*)?\[[ xX]\]\s*")
_SEPARATOR = re.compile(r"^\s*(?:[-=_*]\s*){3,}$")
_HTML_TAG = re.compile(r"</?[A-Za-z][^>]*>")
_MARKDOWN_DECORATION = re.compile(r"(?<!\w)[`*_]{1,3}|[`*_]{1,3}(?!\w)")
_WHITESPACE = re.compile(r"[ \t]+")
_MULTIPLE_BLANKS = re.compile(r"\n{3,}")

_STACK_TRACE_LINES = tuple(
    re.compile(pattern, re.IGNORECASE)
    for pattern in (
        r"^\s*at\s+[A-Za-z_$][\w.$<>]*(?:\([^)]*\))?\s*$",
        r"^\s*(?:caused by|suppressed):\s+.*$",
        r"^\s*\.\.\.\s+\d+\s+more\s*$",
        r'^\s*file\s+"[^"]+",\s+line\s+\d+(?:,\s+in\s+.*)?$',
        r"^\s*traceback \(most recent call last\):\s*$",
        r"^\s*goroutine\s+\d+\s+\[.*\]:\s*$",
        r"^\s*#\d+\s+0x[0-9a-f]+\s+in\s+.*$",
    )
)

_LOG_LINES = tuple(
    re.compile(pattern, re.IGNORECASE)
    for pattern in (
        r"^\s*(?:19|20)\d{2}[-/]\d{2}[-/]\d{2}[T\s].*$",
        r"^\s*\d{2}:\d{2}:\d{2}(?:[.,]\d+)?\s+.*$",
        r"^\s*\d{6,}\s+(?:trace|debug|info|warn|error|fatal)\b.*$",
        r"^\s*\[(?:trace|debug|info|warn|error|fatal)\]\s+.*$",
        r"^\s*(?:trace|debug|info|warn|error|fatal)\s+(?:[\w.$/-]+\s+){1,}.*$",
        r"^\s*(?:mon|tue|wed|thu|fri|sat|sun)\s+[a-z]{3}\s+\d{1,2}\s+\d{2}:\d{2}:\d{2}.*$",
    )
)

_BUILD_OUTPUT_LINES = tuple(
    re.compile(pattern, re.IGNORECASE)
    for pattern in (
        r"^\s*(?:test-info|test-start|test-end|build id|user agent)\s*:.*$",
        r"^\s*\[?(?:info|debug|warn|error)\]?\s+-{3,}.*$",
        r"^\s*(?:build success|build failure)\b.*$",
        r"^\s*tests run\s*:.*$",
        r"^\s*(?:downloading|downloaded) from\s+.*$",
        r"^\s*>\s*task\s+:[^\s]+.*$",
        r"^\s*(?:post-commit|pre-commit|github actions) tests status.*$",
    )
)

_CODE_OR_CONFIG_LINES = tuple(
    re.compile(pattern, re.IGNORECASE)
    for pattern in (
        r"^\s*(?:package|import)\s+[A-Za-z_$][\w.$*]*\s*;?\s*$",
        r"^\s*(?:public|private|protected|static|final|class|interface|enum)\s+.*[;{}]\s*$",
        r"^\s*(?:if|for|while|switch|catch|try)\s*\([^)]*\)\s*\{?\s*$",
        r"^\s*[{}();]+\s*$",
        r"^\s*</?[A-Za-z][^>]*>\s*$",
        r"^\s*[\w.-]+\s*[:=]\s*(?:true|false|null|\d+|\[[^]]*\]|\{[^}]*\})\s*,?\s*$",
        r"^\s*\|?(?:\s*:?-{3,}:?\s*\|)+\s*$",
    )
)

_TRAILING_PR_TEMPLATE_MARKERS = tuple(
    re.compile(pattern, re.IGNORECASE)
    for pattern in (
        r"^choose reviewer\(s\) and mention them in a comment",
        r"^committer checklist \(excluded from commit message\)",
        r"^post-commit tests status",
        r"^github actions tests status",
        r"^ai-assisted contributions\s*:?.*$",
        r"^be sure to do all of the following to help us incorporate your contribution",
    )
)


# These expressions target instructions and empty questions from common PR
# templates. They do not target domain words, exception names, APIs, or code.
_BOILERPLATE_LINES = tuple(
    re.compile(pattern, re.IGNORECASE)
    for pattern in (
        r"^(?:thank you|thanks) for (?:your )?contribut(?:ing|ion).*$",
        r"^please (?:follow|complete|fill|make sure|ensure|check|select|tick).*$",
        r"^before (?:submitting|creating|opening) (?:this|a) (?:pull request|pr).*$",
        r"^does this (?:pull request|pr|change).*(?:\?|:)?$",
        r"^is there (?:a|an) (?:jira|issue|ticket).*(?:\?|:)?$",
        r"^what is the purpose of (?:this|the) (?:change|pull request|pr).*$",
        r"^what changes were proposed in this pull request.*$",
        r"^how was this (?:patch|change|pull request|pr) tested.*$",
        r"^how has this been tested.*$",
        r"^verifying (?:this|the) change.*$",
        r"^brief change log\s*:?.*$",
        r"^change log\s*:?.*$",
        r"^description\s*:?.*$",
        r"^description of (?:the )?(?:change|pr|pull request)\s*:?.*$",
        r"^tracking\s*:?.*$",
        r"^checklist\s*:?.*$",
        r"^contribution checklist\s*:?.*$",
        r"^pull request checklist\s*:?.*$",
        r"^type of change\s*:?.*$",
        r"^documentation\s*:?\s*$",
        r"^test(?:ing|s)?\s*:?\s*$",
        r"^screenshots?\s*:?.*$",
        r"^additional (?:context|information)\s*:?.*$",
        r"^breaking change\s*:?.*$",
        r"^related (?:issue|jira|ticket)s?\s*:?.*$",
        r"^fixes?\s+#?\s*$",
        r"^generated (?:with|by) (?:claude|an? ai).*$",
        r"^(?:filed|prepared|generated) with claude code.*$",
        r"^claude code on behalf of .*$",
        r"^🤖.*(?:claude|generated).*$",
        r"^follow this checklist to help us incorporate your contribution.*$",
        r"^format the pull request title .*$",
        r"^update changes\.md with noteworthy changes.*$",
        r"^if this contribution is large, please file .*$",
        r"^if this is a large change, bug fix, or code improvement, i checked .*$",
        r"^see (?:the )?contributor guide .*$",
        r"^see \.test-infra/jenkins/readme .*$",
        r"^see ci\.md for more information .*$",
        r"^apache coding standards and style\s*:?.*$",
        r"^i (?:have )?checked that .*$",
        r"^i have run mvn .*$",
        r"^if this pr includes ai-generated code.*$",
        r"^was generative ai tooling used .*$",
        r"^yes \(please specify the tool below\).*$",
        r"^the s3 file system connector\s*:.*$",
        r"^the serializers\s*:.*$",
        r"^the public api,.*$",
        r"^the runtime per-record code paths.*$",
        r"^dependencies \(does it add or upgrade a dependency\)\s*:.*$",
        r"^anything that affects deployment or recovery\s*:.*$",
        r"^if yes, how is the feature documented\s*\?.*$",
        r"^this change added tests and can be verified as follows\s*:?.*$",
        r"^this change is a trivial rework / code cleanup.*$",
        r"^please add a meaningful description for your change here.*$",
        r"^for code changes\s*:?.*$",
        r"^it will help us expedite review of your pull request .*$",
        r"^make sure there is a jira issue filed for the change .*$",
        r"^each commit in the pull request should have a meaningful .*$",
        r"^does the title or this pr start.*$",
        r"^if applicable, have you updated the license.*$",
        r"^object storage: have the integration tests been executed .*$",
        r"^if adding new dependencies to the code, are these dependencies licensed .*$",
        r"^i formatted the code using .*$",
        r"^summary of testing strategy .*$",
        r"^run mvn clean verify to make sure basic checks pass.*$",
        r"^quickly and easily\s*:?.*$",
        r"^make sure the pr title is formatted like\s*:?.*$",
        r"^\[?\s*-<jira issue #>\]? description of pull request.*$",
        r"^individual contributor license agreement\.?$",
        r"^write a pull request description that is detailed enough .*$",
        r"^replace <jira issue #> in the title with the actual jira issue.*$",
        r"^number, if there is one\.?$",
        r"^for the feature or bug fix\. unit and/or integration.*$",
        r"^system tests should be considered for larger changes\.?$",
        r"^docs and generated files\s*:?.*$",
        r"^more detailed description of your change,?.*$",
        r"^if necessary\. the pr title and pr message become.*$",
        r"^the squashed commit message, so use a separate.*$",
        r"^comment to ping reviewers\.?$",
        r"^n/?a\.?$",
        r"^none\.?$",
        r"^not applicable\.?$",
        r"^<!--.*$",
    )
)


def _text(value: Any) -> str:
    if value is None:
        return ""
    return str(value).strip()


def _increment(log: Counter[str], name: str, count: int = 1) -> None:
    if count:
        log[name] += count


def _project_terms(row: dict[str, Any]) -> tuple[str, ...]:
    candidates: set[str] = set()
    for field in ("project", "repository", "repo"):
        value = _text(row.get(field)).lower()
        if not value:
            continue
        candidates.add(value)
        candidates.update(part for part in re.split(r"[/\\._-]+", value) if part)

    # Owner/hosting words are already generic noise. Very short terms are not
    # removed because they are more likely to occur in normal technical prose.
    ignored = {"apache", "github", "repo", "repository", "project", "org", "com"}
    return tuple(sorted((term for term in candidates if len(term) >= 4 and term not in ignored), key=len, reverse=True))


def _remove_project_terms(value: str, terms: Iterable[str], log: Counter[str]) -> str:
    result = value
    removed = 0
    for term in terms:
        pattern = re.compile(rf"(?<![A-Za-z0-9_]){re.escape(term)}(?![A-Za-z0-9_])", re.IGNORECASE)
        result, count = pattern.subn(" ", result)
        removed += count
    _increment(log, "project_identifiers_removed", removed)
    return result


def _is_boilerplate(line: str) -> bool:
    candidate = line.strip().strip("#>*_` ")
    return any(pattern.match(candidate) for pattern in _BOILERPLATE_LINES)


def _collect_exception_names(value: str, target: set[str]) -> None:
    for match in _EXCEPTION_NAME.finditer(value):
        target.add(match.group(1))


def _strip_marked_artifact_blocks(
    value: str,
    *,
    log: Counter[str],
    exception_names: set[str],
) -> str:
    result = value
    for pattern in (
        _MARKDOWN_FENCED_BLOCK,
        _JIRA_CODE_BLOCK,
        _JIRA_NOFORMAT_BLOCK,
        _HTML_CODE_BLOCK,
    ):
        matches = list(pattern.finditer(result))
        for match in matches:
            _collect_exception_names(match.group(0), exception_names)
        if matches:
            result = pattern.sub("\n", result)
            _increment(log, "marked_artifact_blocks_removed", len(matches))
    return result


def _artifact_line_kind(line: str) -> str | None:
    for pattern in _STACK_TRACE_LINES:
        if pattern.match(line):
            return "stack_trace_lines_removed"
    for pattern in _LOG_LINES:
        if pattern.match(line):
            return "log_lines_removed"
    for pattern in _BUILD_OUTPUT_LINES:
        if pattern.match(line):
            return "build_output_lines_removed"
    for pattern in _CODE_OR_CONFIG_LINES:
        if pattern.match(line):
            return "code_or_config_lines_removed"

    stripped = line.strip()
    if _ABSOLUTE_PATH.fullmatch(stripped):
        return "path_only_lines_removed"
    # Preserve prose that happens to mention an identifier. Only classify a
    # long symbol-heavy line as an artifact when it contains little language.
    words = re.findall(r"[A-Za-z]{2,}", stripped)
    symbol_count = sum(not char.isalnum() and not char.isspace() for char in stripped)
    if len(stripped) >= 120 and len(words) < 5 and symbol_count / len(stripped) >= 0.12:
        return "code_or_config_lines_removed"
    return None


def _normalize_inline_artifacts(line: str, log: Counter[str]) -> str:
    result = line
    substitutions = (
        (_UUID, "identifiers_removed"),
        (_HEX_HASH, "identifiers_removed"),
        (_ISO_TIMESTAMP, "timestamps_removed"),
        (_COMPACT_TIMESTAMP, "timestamps_removed"),
        (_CLOCK_TIME, "timestamps_removed"),
        (_MONTH_DATE, "timestamps_removed"),
        (_YEAR, "timestamps_removed"),
        (_VERSION_TOKEN, "version_tokens_removed"),
        (_ARCHIVE_TOKEN, "archive_tokens_removed"),
        (_ABSOLUTE_PATH, "path_tokens_removed"),
        (_NUMERIC_LEADING_TOKEN, "numeric_artifact_tokens_removed"),
        (_COLLAPSED_PATH_TOKEN, "path_tokens_removed"),
        (_LONG_NUMBER, "numeric_artifact_tokens_removed"),
    )
    for pattern, log_name in substitutions:
        result, count = pattern.subn(" ", result)
        _increment(log, log_name, count)

    result, count = _QUALIFIED_IDENTIFIER.subn(r"\1", result)
    _increment(log, "qualified_identifiers_shortened", count)
    return result


def _clean_fragment(
    value: Any,
    *,
    project_terms: Iterable[str],
    log: Counter[str],
    remove_trailing_pr_template: bool = False,
) -> str:
    text = _text(value)
    if not text:
        return ""

    text = unicodedata.normalize("NFKC", html.unescape(text)).replace("\r\n", "\n").replace("\r", "\n")
    exception_names: set[str] = set()
    text = _strip_marked_artifact_blocks(
        text,
        log=log,
        exception_names=exception_names,
    )
    text, count = _HTML_COMMENT.subn("\n", text)
    _increment(log, "html_comments_removed", count)
    text, count = _MARKDOWN_IMAGE.subn(" ", text)
    _increment(log, "markdown_images_removed", count)
    text = _JIRA_LINK.sub(r"\1", text)
    text = _MARKDOWN_LINK.sub(r"\1", text)
    text, count = _JIRA_BLOCK_MARKER.subn("\n", text)
    _increment(log, "jira_formatting_markers_removed", count)
    text, count = _URL.subn(" ", text)
    _increment(log, "urls_removed", count)
    text, count = _EMAIL.subn(" ", text)
    _increment(log, "email_addresses_removed", count)
    text, count = _ISSUE_KEY.subn(" ", text)
    _increment(log, "issue_identifiers_removed", count)

    cleaned_lines: list[str] = []
    seen_lines: set[str] = set()
    for raw_line in text.split("\n"):
        line = raw_line.strip()
        if not line:
            if cleaned_lines and cleaned_lines[-1] != "":
                cleaned_lines.append("")
            continue
        if remove_trailing_pr_template and any(
            pattern.match(line.strip().strip("#>*_` "))
            for pattern in _TRAILING_PR_TEMPLATE_MARKERS
        ):
            _increment(log, "trailing_pr_template_blocks_removed")
            break
        if _SIGNATURE.match(line):
            _increment(log, "signature_lines_removed")
            continue
        if _CHECKBOX.match(line):
            _increment(log, "checklist_lines_removed")
            continue
        if _SEPARATOR.match(line) or line in {"```", "~~~", "[", "]", "{", "}"}:
            _increment(log, "formatting_lines_removed")
            continue
        if _is_boilerplate(line):
            _increment(log, "boilerplate_lines_removed")
            continue

        artifact_kind = _artifact_line_kind(line)
        if artifact_kind:
            _collect_exception_names(line, exception_names)
            _increment(log, artifact_kind)
            continue

        line = re.sub(r"^\s*>+\s?", "", line)
        line = re.sub(r"^\s{0,3}#{1,6}\s+", "", line)
        line = re.sub(r"^h[1-6]\.\s+", "", line, flags=re.IGNORECASE)
        line = _HTML_TAG.sub(" ", line)
        line = _normalize_inline_artifacts(line, log)
        line = _remove_project_terms(line, project_terms, log)
        line = _MARKDOWN_DECORATION.sub("", line)
        line = _WHITESPACE.sub(" ", line).strip(" -|\t")
        # Token removal can leave isolated punctuation (for example,
        # ``version 2.1.0. Next sentence`` -> ``version . Next sentence``).
        # Remove only punctuation that has become a standalone token; keep
        # punctuation within technical identifiers and normal prose.
        line = re.sub(r"(^|\s)[,.;:](?=\s|$)", r"\1", line)
        line = _WHITESPACE.sub(" ", line).strip(" -|\t")
        if not line or _is_boilerplate(line):
            _increment(log, "empty_or_boilerplate_lines_removed")
            continue
        normalized = line.casefold()
        if normalized in seen_lines:
            _increment(log, "duplicate_lines_removed")
            continue
        cleaned_lines.append(line)
        seen_lines.add(normalized)

    result = "\n".join(cleaned_lines).strip()
    result = _MULTIPLE_BLANKS.sub("\n\n", result)
    preserved = sorted(
        name for name in exception_names if name.casefold() not in result.casefold()
    )
    if preserved:
        result = (result + "\n\nObserved exception types: " + ", ".join(preserved)).strip()
        _increment(log, "exception_types_preserved", len(preserved))
    return result


def _remove_description_copy(body: str, description: str, log: Counter[str]) -> str:
    if len(description) < 80:
        return body
    index = body.casefold().find(description.casefold())
    if index < 0:
        return body
    _increment(log, "exact_issue_description_copies_removed")
    return (body[:index] + "\n" + body[index + len(description) :]).strip()


def _deduplicate_parts(parts: Iterable[str], log: Counter[str]) -> list[str]:
    result: list[str] = []
    seen: set[str] = set()
    for part in parts:
        normalized = re.sub(r"\s+", " ", part).strip().casefold()
        if not normalized:
            continue
        if normalized in seen:
            _increment(log, "duplicate_sections_removed")
            continue
        seen.add(normalized)
        result.append(part.strip())
    return result


def build_analysis_text(row: dict[str, Any]) -> AnalysisTextResult:
    """Create cleaned problem-and-repair text from one episode row."""
    log: Counter[str] = Counter()
    terms = _project_terms(row)

    jira_title = _clean_fragment(row.get("jira_title"), project_terms=terms, log=log)
    jira_description = _clean_fragment(row.get("jira_description"), project_terms=terms, log=log)
    problem_parts = _deduplicate_parts((jira_title, jira_description), log)
    problem_text = "\n\n".join(problem_parts)

    repair_parts: list[str] = []
    fixing_prs = row.get("fixing_prs")
    if isinstance(fixing_prs, list):
        for pr in fixing_prs:
            if not isinstance(pr, dict):
                continue
            title = _clean_fragment(pr.get("title"), project_terms=terms, log=log)
            body = _clean_fragment(
                pr.get("body"),
                project_terms=terms,
                log=log,
                remove_trailing_pr_template=True,
            )
            body = _remove_description_copy(body, jira_description, log)
            pr_parts = _deduplicate_parts((title, body), log)
            if pr_parts:
                repair_parts.append("\n\n".join(pr_parts))

    repair_text = "\n\n".join(_deduplicate_parts(repair_parts, log))

    sections: list[str] = []
    if problem_text:
        sections.append(f"Problem:\n{problem_text}")
    if repair_text:
        sections.append(f"Repair:\n{repair_text}")

    if not sections:
        fallback = _clean_fragment(
            row.get("model_text") or row.get("text"),
            project_terms=terms,
            log=log,
        )
        if fallback:
            sections.append(fallback)
            _increment(log, "model_text_fallbacks")

    return AnalysisTextResult(
        text="\n\n".join(sections).strip(),
        problem_text=problem_text,
        repair_text=repair_text,
        cleaning_log=dict(sorted(log.items())),
    )
