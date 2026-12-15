"""Regenerate Appendix A of the codebase design document: every file of the repository with its component.

    python docs/design/codebase_design_src/inventory.py                  # rewrite the appendix in content.html
    python docs/design/codebase_design_src/inventory.py --mark-since REF # also mark files changed since REF (a review)

Run it from anywhere inside the repository, after adding, moving or removing a file. It lists the tracked
files and the untracked ones git does not ignore, puts each in its component by the rules below, and finds
its origin in git: added by one of the three import commits of 6 September 2026 means inherited (changed if a
later commit touched it), added by any other commit means ours. It exits with status 1, and writes nothing,
when a file matches no rule: add a rule, and describe the file in its component's section.
"""
import argparse
import html
import re
import subprocess
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
CONTENT = HERE / "content.html"
START, END = "<!-- INVENTORY:START -->", "<!-- INVENTORY:END -->"

IMPORTS = {"461efc1": "inherited", "df3cc76": "inherited", "4e7a1d9": "recovered"}

# (section, title) in document order, and the rules that place a file: the first match wins
COMPONENTS = {
    "config": (4, "Configuration and orchestration"), "collect": (5, "Data collection"),
    "labels": (6, "Labels: SZZ and mapping"), "features": (7, "Feature extraction"),
    "builder": (8, "Graph building: the inherited builder"), "ast": (9, "The AST pipeline"),
    "v6": (10, "Version 6 graphs: code nodes"), "training": (11, "Graph training and scoring"),
    "risk": (12, "Risk scoring"), "multilabel": (13, "Multi-label pipeline"),
    "tools": (14, "Tools and visualisation"), "study": (15, "The empirical study"),
    "tests": (16, "Test suites"), "docs": (17, "Documents, report kit and review tooling"),
    "recovered": (18, "Recovered files"),
}
RULES = [
    (r"^(run_pipeline\.py|db_name\.json|requirements(-graph)?\.txt|\.env\.example|\.gitignore|config/)", "config"),
    (r"^DataCollection/", "collect"),
    (r"^(SZZAnalysis|Mapping)/", "labels"),
    (r"^FeatureExtraction/", "features"),
    (r"^HeterogeneousGraphBuilding/run_tests\.py$", "tests"),
    (r"^HeterogeneousGraphBuilding/(ast_pipeline|graph_building|graph_training|graph_visualization)/tests/", "tests"),
    (r"^study/tests/", "tests"),
    (r"^HeterogeneousGraphBuilding/ast_pipeline/", "ast"),
    (r"^HeterogeneousGraphBuilding/graph_schema\.py$", "v6"),
    (r"^HeterogeneousGraphBuilding/graph_building/(code_nodes|real_change|pr_documents|pr_graph|build_code_graphs)\.py$", "v6"),
    (r"^HeterogeneousGraphBuilding/(prepare_prs_with_files|dual_api_fetcher|utils)\.py$", "builder"),
    (r"^HeterogeneousGraphBuilding/README\.md$", "builder"),
    (r"^HeterogeneousGraphBuilding/graph_building/", "builder"),
    (r"^HeterogeneousGraphBuilding/graph_training/", "training"),
    (r"^HeterogeneousGraphBuilding/RiskScoring/", "risk"),
    (r"^HeterogeneousGraphBuilding/graph_visualization/", "tools"),
    (r"^Multi-Label-pipeline/", "multilabel"),
    (r"^tools/", "tools"),
    (r"^study/", "study"),
    (r"^(HANDOVER_STAGE2\.md|2026-11-27-115735-this-session-is-being-continued-from-a-previous-c\.txt)$", "docs"),
    (r"^(docs/|\.claude/|PR_REVIEW_GUIDE\.md|AGENTS\.md|CLAUDE\.md|README\.md|ATTRIBUTION\.md|KNOWN_ISSUES\.md|LICENSE)", "docs"),
    (r"^recovered/", "recovered"),
]
# Folders of many similar files, listed as one row each
GROUPS = [r"^recovered/experimental_data_V2/"]
BINARY = (".xlsx", ".png", ".pdf", ".pkl", ".gz", ".jpg", ".ttf")


def git(root, *args):
    return subprocess.run(["git", "-C", str(root), *args], capture_output=True, text=True, encoding="utf-8",
                          errors="replace").stdout


def component_of(path):
    for pattern, cid in RULES:
        if re.search(pattern, path):
            return cid
    return None


def size_of(root, path):
    if path.endswith(BINARY):
        return "binary"
    try:
        lines = (root / path).read_bytes().count(b"\n") + 1
    except OSError:
        return ""
    return f"{lines:,}"


def origin_of(root, path, untracked, modified):
    if path in untracked:
        return "ours", False
    log = git(root, "log", "--follow", "--format=%h", "--", path).split()
    origin = IMPORTS.get(log[-1] if log else "", "ours")
    changed = origin != "ours" and (len(log) > 1 or path in modified)
    return origin, changed


def pills(origin, changed, marked):
    out = {"inherited": '<span class="pill grey">inherited</span>', "recovered": '<span class="pill red">recovered</span>',
           "ours": '<span class="pill">ours</span>'}[origin]
    if changed:
        out = '<span class="pill amber">changed</span>'
    if marked:
        out += ' <span class="pill dark">S9</span>'
    return out


def short(path):
    return path.replace("HeterogeneousGraphBuilding/", "HGB/")


def main():
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--mark-since", default="fb80e521d0e07daa9cd2853b4ce180a9ac40c0ed",
                    help="mark files changed since this ref (default: the base of the S9 branch); 'none' to mark nothing")
    args = ap.parse_args()
    root = Path(git(HERE, "rev-parse", "--show-toplevel").strip())
    tracked = [l for l in git(root, "ls-files").splitlines() if l]
    untracked = {l for l in git(root, "ls-files", "--others", "--exclude-standard").splitlines() if l}
    files = sorted(set(tracked) | untracked)
    modified = {l[3:] for l in git(root, "status", "--short").splitlines() if l[:2].strip() == "M"}
    marked = set()
    if args.mark_since != "none":
        marked = set(git(root, "diff", "--name-only", args.mark_since).splitlines()) | untracked

    unplaced = [f for f in files if component_of(f) is None]
    if unplaced:
        print("These files match no component rule; add a rule and describe them:", *unplaced, sep="\n  ")
        return 1

    entries = []                                           # (component, path shown, pill, file to measure)
    grouped = {}
    for f in files:
        cid = component_of(f)
        group = next((g for g in GROUPS if re.search(g, f)), None)
        if group:
            grouped.setdefault((cid, group), []).append(f)
            continue
        origin, changed = origin_of(root, f, untracked, modified)
        entries.append((cid, short(f), pills(origin, changed, f in marked), f))
    for (cid, group), members in grouped.items():
        origin, changed = origin_of(root, members[0], untracked, modified)
        folder = short(members[0].rsplit("/", 1)[0]) + "/"
        entries.append((cid, f"{folder} ({len(members)} files)", pills(origin, changed, False), None))

    # Two passes: the appendix lists content.html too, and writing the appendix changes its length.
    for _ in range(2):
        rows = {cid: [] for cid in COMPONENTS}
        for cid, path, pill, f in entries:
            rows[cid].append((path, pill, size_of(root, f) if f else "data"))
        out = [START, '<table class="t compact inv">',
               '<thead><tr><th>File</th><th style="width:19%">Origin</th><th class="num" style="width:10%">Lines</th></tr></thead>',
               "<tbody>"]
        for cid, (n, title) in COMPONENTS.items():
            out.append(f'<tr class="grey"><td class="k" colspan="3">{n}&nbsp;&nbsp;{html.escape(title)} '
                       f'({len(rows[cid])})</td></tr>')
            for path, pill, size in sorted(rows[cid]):
                out.append(f'<tr><td><code>{html.escape(path)}</code></td><td>{pill}</td><td class="num">{size}</td></tr>')
        out += ["</tbody>", "</table>", END]

        text = CONTENT.read_text(encoding="utf-8")
        if START not in text or END not in text:
            print(f"{CONTENT} has no {START} ... {END} markers")
            return 1
        before, rest = text.split(START, 1)
        after = rest.split(END, 1)[1]
        CONTENT.write_text(before + "\n".join(out) + after, encoding="utf-8")
    print(f"Appendix A: {len(files)} files in {len(COMPONENTS)} components, written to {CONTENT.name}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
