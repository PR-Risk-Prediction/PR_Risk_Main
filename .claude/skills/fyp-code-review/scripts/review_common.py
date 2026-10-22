"""
Shared pieces for the fyp-code-review scripts.

Who is reviewing (agent name and icon), the severity colours, the checks every
posted text must pass, reading draft files, and finding the GitHub CLI.

Nothing here writes to GitHub. gh_lines() only reads.
"""

import html
import json
import os
import re
import shutil
import subprocess
import sys
from pathlib import Path

SKILL_DIR = Path(__file__).resolve().parent.parent
DEFAULT_REPO = "PR-Risk-Prediction/PR_Risk_Main"

# Hidden in every body the scripts build. GitHub does not render HTML comments,
# so readers never see it, but the verify steps can find the skill's comments by
# it whatever the agent is called.
MARKER_PREFIX = "<!-- fyp-code-review"

# severity key -> (emoji, label, GitHub alert type). The alert type sets the
# colour of the box that opens each comment: red, amber, purple, blue, green.
SEVERITY = {
    "critical": ("\U0001F534", "Critical", "CAUTION"),
    "high": ("\U0001F7E0", "High", "WARNING"),
    "medium": ("\U0001F7E3", "Medium", "IMPORTANT"),
    "low": ("\U0001F535", "Low", "NOTE"),
    "suggestion": ("\U0001F7E2", "Suggestion", "TIP"),
}
EVIDENCE = {
    "reproduced": "\u2705 Reproduced",
    "read": "\U0001F50D Read in code, not run",
    "question": "\u2753 Question",
}
STATUSES = ("fixed", "partly", "differently", "deferred", "not-fixed", "question")

# The team writes without em-dashes or en-dashes. A carriage return would show
# as a stray character in some GitHub views.
FORBIDDEN = {"\u2014": "em-dash", "\u2013": "en-dash", "\r": "carriage return"}
MAX_BODY = 60000
FALLBACK_EMOJI = "\U0001F916"


def utf8_console():
    """Windows consoles default to cp1252, which cannot print the severity emoji."""
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(encoding="utf-8")
        except AttributeError:
            pass


# ---------------------------------------------------------------- identity


def resolve_identity(agent=None, icon_url=None, drafts_root=None):
    """
    The reviewer's display name and icon, as a dict.

    The name comes from --agent, else from a personal reviewer.json in
    drafts_root (git-ignored, optional). The icon comes from --icon-url, else
    the personal file, else the shared list in assets/agents.json, else the
    robot emoji. A name that matches an entry or alias in the shared list is
    shown with that entry's spelling, so "codex" and "Codex CLI" both read
    "Codex".
    """
    personal = {}
    personal_file = Path(drafts_root) / "reviewer.json" if drafts_root else None
    if personal_file and personal_file.exists():
        personal = json.loads(personal_file.read_text(encoding="utf-8"))

    name = (agent or personal.get("agent_name") or "").strip()
    if not name:
        sys.exit(
            "Say who is reviewing: pass --agent with your own product name, for "
            'example --agent "Claude Code" or --agent "Codex".'
        )

    shared = json.loads((SKILL_DIR / "assets" / "agents.json").read_text(encoding="utf-8"))
    entry = None
    for item in shared.get("agents", []):
        keys = {item["name"].lower(), *(a.lower() for a in item.get("aliases", []))}
        if name.lower() in keys:
            entry = item
            break
    display = entry["name"] if entry else name

    if icon_url:
        url, source = icon_url, "--icon-url"
    elif personal.get("icon_url"):
        url, source = personal["icon_url"], f"personal file {personal_file}"
    elif entry and entry.get("icon_url"):
        url, source = entry["icon_url"], "shared list assets/agents.json"
    else:
        url, source = None, "no icon known for this agent, using the emoji"

    alt = personal.get("icon_alt") or (entry or {}).get("icon_alt") or display
    if url:
        icon = (
            f'<img src="{html.escape(url, quote=True)}" width="16" height="16" '
            f'alt="{html.escape(alt, quote=True)}">'
        )
    else:
        icon = shared.get("fallback_emoji") or FALLBACK_EMOJI

    return {
        "name": display,
        "icon": icon,
        "icon_url": url,
        "icon_source": source,
        "known": entry is not None,
    }


def marker(kind, identity):
    """The hidden marker that ends every body, for example kind='review'."""
    agent = identity["name"].replace('"', "'")
    return f'{MARKER_PREFIX} kind="{kind}" agent="{agent}" -->'


def describe_identity(identity):
    lines = [f"Reviewer: {identity['name']}", f"Icon: {identity['icon_source']}"]
    if not identity["known"]:
        lines.append(
            "Note: this agent is not in assets/agents.json. Check the spelling, "
            "or add it so everyone spells it the same way."
        )
    return "\n".join(lines)


# ---------------------------------------------------------------- drafts


def parse_draft(file):
    """
    A draft file is a few 'key: value' lines, a line with three dashes, then
    the markdown body. Windows line endings are accepted and removed.
    """
    text = Path(file).read_text(encoding="utf-8").replace("\r\n", "\n")
    if "\n---\n" not in text:
        raise ValueError(f"{Path(file).name}: missing the '---' line after the header")
    header, body = text.split("\n---\n", 1)
    meta = {}
    for row in header.splitlines():
        if row.strip():
            key, _, value = row.partition(":")
            meta[key.strip()] = value.strip()
    meta["body"] = body.strip("\n")
    meta["file"] = Path(file).name
    return meta


def opens_with_alert(body, alert):
    first = next((r for r in body.splitlines() if r.strip()), "")
    return first.strip() == f"> [!{alert}]"


def summary_line(body):
    """The bold sentence inside the opening alert, for the summary tables."""
    for row in body.splitlines()[1:]:
        if row.strip():
            return row.strip().lstrip(">").strip().strip("*").strip()
    return ""


def check_text(name, text, errors):
    for char, label in FORBIDDEN.items():
        if char in text:
            errors.append(f"{name}: contains an {label}")
    if len(text) > MAX_BODY:
        errors.append(f"{name}: {len(text)} characters, over {MAX_BODY}")


def read_text_file(path):
    return Path(path).read_text(encoding="utf-8").replace("\r\n", "\n")


def write_json(path, data):
    Path(path).write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")


def report_errors(errors):
    if errors:
        print("\nPROBLEMS (fix all before posting):")
        for e in errors:
            print(f"  - {e}")
        sys.exit(1)
    print("All checks passed.")


# ---------------------------------------------------------------- GitHub CLI


def gh_path():
    """gh on PATH, else the usual install locations, else stop with advice."""
    override = os.environ.get("GH_PATH")
    if override and Path(override).exists():
        return override
    found = shutil.which("gh")
    if found:
        return found
    for candidate in (
        r"C:\Program Files\GitHub CLI\gh.exe",
        r"C:\Program Files (x86)\GitHub CLI\gh.exe",
        "/opt/homebrew/bin/gh",
        "/usr/local/bin/gh",
        "/usr/bin/gh",
    ):
        if Path(candidate).exists():
            return candidate
    sys.exit(
        "gh (the GitHub CLI) was not found. Install it from https://cli.github.com, "
        "run `gh auth login` with repo scope, or set GH_PATH to the gh executable."
    )


def gh_run(args, input_file=None):
    """Run gh and return stdout. Raises RuntimeError with gh's message on failure."""
    cmd = [gh_path(), *args]
    if input_file:
        cmd += ["--input", str(input_file)]
    result = subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8")
    if result.returncode != 0:
        raise RuntimeError(result.stderr.strip() or result.stdout.strip())
    return result.stdout


def gh_lines(args):
    """
    Run a read-only gh command whose --jq prints one value per line.

    gh prints objects and numbers as JSON but strings bare, without quotes, so a
    line that is not JSON is returned as the plain string.
    """
    values = []
    for line in gh_run(args).splitlines():
        if not line.strip():
            continue
        try:
            values.append(json.loads(line))
        except json.JSONDecodeError:
            values.append(line.strip())
    return values


def is_full_sha(value):
    return bool(re.fullmatch(r"[0-9a-f]{40}", value or ""))


def is_short_sha(value):
    return bool(re.fullmatch(r"[0-9a-f]{7,40}", value or ""))
