"""
Stage 1 results workbook: every number of the study so far, how it was derived, and what it means.

Reads the outputs of evaluate.py, s5_context_swap.py, s7_rq3_rankers.py and s2_tabular.py, and the S0,
S3 and S4 data files, and writes study/results/Stage1_Results.xlsx. Values copied from those outputs are
blue. Every summary that can be computed from them is an Excel formula (black), so each number in the
Interpretation sheet can be traced back to individual runs and PRs.

The first sheet, About, explains the study in plain words for the team: what it is, why, the research
questions, the steps and the headline results, with links to every other sheet. The look follows the team's
journal sheet: gridlines on, plain titles, tables with thin borders and a coloured header row. Each sheet
group has its own colour, verdicts and statuses are pills whose colour follows their text (conditional
formatting, so formula results recolour themselves), and data bars are solid (solid_data_bars).

Run evaluate.py first. The workbook is written without cached values, so open it in Excel once (or
let export_workbook recalculate it through Excel with --recalc) before reading it elsewhere.

    python study/export_workbook.py --recalc
"""

from __future__ import annotations

import argparse
import datetime
import json
import re
import subprocess
import warnings
import zipfile
from collections import Counter
from copy import copy
from pathlib import Path

import numpy as np
from openpyxl import Workbook
from openpyxl.formatting.rule import ColorScaleRule, DataBarRule, FormulaRule
from openpyxl.styles import Alignment, Border, Font, PatternFill, Side
from openpyxl.utils import get_column_letter
from openpyxl.worksheet.hyperlink import Hyperlink
from openpyxl.worksheet.properties import PageSetupProperties
from scipy.stats import wilcoxon
from sklearn.metrics import cohen_kappa_score, roc_auc_score

from common import DATA, OUTPUTS, REPO, STUDY, a12, bootstrap, holm, read_csv

OUT = STUDY / "results" / "Stage1_Results.xlsx"
FONT = "Arial"

# The look follows the team's journal sheet: gridlines on, a plain title, tables with thin dark borders and a
# coloured header row, statuses as tinted pills, yellow for a row to compare against. The tints come from the
# Google Sheets palette the journal uses. Numbers keep one audit convention: blue = copied from a study output,
# black = an Excel formula.
INK, MUTED, EDGE, WHITE = "2B3440", "697584", "000000", "FFFFFF"
INPUT_BLUE = "1F5FAD"
HIGHLIGHT = "FFF2CC"            # yellow: the reference row a table compares against, and the About sheet's key line
# Sheet groups: heading text, header fill, tab colour.
THEMES = {
    "overview": ("38761D", "B6D7A8", "6AA84F"),
    "rq1": ("0B5394", "9FC5E8", "3D85C6"),
    "rq2": ("5B3F99", "B4A7D6", "8E7CC3"),
    "rq3": ("1F6F6A", "A8DAD3", "2E9E94"),
    "checks": ("B45F06", "F9CB9C", "E69138"),
    "raw": ("434343", "D9D9D9", "999999"),
}
SHEET_GROUP = {"About": "overview", "Status": "overview", "Interpretation": "overview", "Derivations": "overview",
               "Prediction": "rq1", "Paired": "rq1", "RQ1_Groups": "rq1", "RQ1_Profiles": "rq1", "RQ1_Swap": "rq1",
               "RQ2_Counterfactuals": "rq2", "RQ3_Files": "rq3", "Size_and_Label": "checks", "Selection_Check": "checks",
               "Data": "checks", "Author_History": "checks", "Runs": "raw", "S6_Results": "raw", "S6_Edits": "raw",
               "S8_Ratings": "raw", "S7_PerPR": "raw", "S7_Mask": "raw", "S0_PRs": "raw", "S0_AuthorRows": "raw"}
# Pills: light fill, dark text of the same hue, as the journal's status chips.
PILLS = {"green": ("D9EAD3", "274E13"), "amber": ("FCE5CD", "B45F06"), "red": ("F4CCCC", "990000"),
         "gray": ("EFEFEF", "434343"), "blue": ("CFE2F3", "0B5394"), "purple": ("D9D2E9", "4C2F8F"),
         "teal": ("D3EEEA", "1F6F6A"), "slate": ("DDE3E8", "2A3340")}
# Which pill a text gets: the first rule whose phrase the text contains (case does not matter).
PAIRED_RULES = [("Clearly better", "green"), ("Clearly worse", "red"), ("below the 0.02 bar", "amber"),
                ("No clear", "gray")]
GROUP_RULES = [("Clear gain", "green"), ("Clear drop", "red"), ("below the 0.02 bar", "amber"), ("No clear", "gray")]
PROFILE_RULES = [("More false flags", "red"), ("Fewer false flags", "blue"), ("explained by size", "gray"),
                 ("No clear", "gray")]
STATUS_RULES = [("provisional", "amber"), ("Partly", "amber"), ("counterfactual file after", "amber"),
                ("Done", "green"), ("Code ready", "blue"), ("Ready", "blue"), ("Running", "blue"), ("Next", "purple"),
                ("After", "purple"), ("Stage 2", "gray"), ("Not started", "gray"), ("Optional", "gray")]
READING_RULES = [("Partly", "amber"), ("Supported", "green"), ("leans", "blue"), ("Open", "gray")]


def font(color=INK, size=10, bold=False, italic=False, underline=None):
    return Font(name=FONT, size=size, bold=bold, italic=italic, color=color, underline=underline)


def solid(color):
    return PatternFill("solid", fgColor=color)


BLUE, BLACK, BOLD = font(INPUT_BLUE), font(INK), font(INK, bold=True)
NOTE = font(MUTED, 9, italic=True)
LINK = font("1155CC", 9, underline="single")
THIN = Side(style="thin", color=EDGE)
BOX = Border(left=THIN, right=THIN, top=THIN, bottom=THIN)
WRAP = Alignment(wrap_text=True, vertical="top")
TOP = Alignment(vertical="top")
CENTER = Alignment(horizontal="center", vertical="center", wrap_text=True)
F3, SIGNED, PCT = "0.000", "+0.000;-0.000;0.000", "0.0%"

SHEETS = ["About", "Status", "Interpretation", "Prediction", "Paired", "RQ1_Groups", "RQ1_Profiles",
          "RQ1_Swap", "RQ2_Counterfactuals", "RQ3_Files", "Size_and_Label", "Selection_Check", "Data",
          "Author_History", "Derivations", "Runs", "S6_Results", "S6_Edits", "S8_Ratings", "S7_PerPR", "S7_Mask",
          "S0_PRs", "S0_AuthorRows"]


def kind_of(text, rules, default="gray"):
    t = str(text or "").lower()
    return next((k for phrase, k in rules if phrase.lower() in t), default)


def style_pill(cell, kind):
    """A cell drawn as a pill: tinted fill, bold text of the same hue, centred, in the table's borders."""
    fill, color = PILLS[kind]
    cell.fill, cell.font = solid(fill), font(color, 9, bold=True)
    cell.alignment, cell.border = CENTER, BOX


def pill_rules(ws, cells, rules):
    """Pills for formula cells: the colour follows the text the formula shows (conditional formatting)."""
    top_left = cells.split(":")[0].replace("$", "")
    for phrase, kind in rules:
        fill, color = PILLS[kind]
        ws.conditional_formatting.add(cells, FormulaRule(
            formula=[f'ISNUMBER(SEARCH("{phrase}",{top_left}))'], stopIfTrue=True,
            fill=PatternFill(start_color=fill, end_color=fill, fill_type="solid"), font=Font(color=color, bold=True)))


def bar_rules(ws, cells, bar=0.02):
    """Green fill for a difference of at least +bar, red for -bar or less."""
    top_left = cells.split(":")[0].replace("$", "")
    for kind, test in (("green", f">={bar}"), ("red", f"<=-{bar}")):
        fill = PILLS[kind][0]
        ws.conditional_formatting.add(cells, FormulaRule(
            formula=[f"AND(ISNUMBER({top_left}),{top_left}{test})"],
            fill=PatternFill(start_color=fill, end_color=fill, fill_type="solid")))


def text_lines(text, width, size=10, bold=False) -> int:
    """Lines a wrapped text needs in a column `width` units wide (Arial; Excel cannot autofit merged cells)."""
    per_line = max(4, int(width * (1.05 if bold else 1.15) * 10 / size))
    return sum(max(1, -(-len(part) // per_line)) for part in str(text or "").split("\n"))


def line_height(lines, size=10) -> float:
    return round(lines * size * 1.35 + 6, 1)

GROUP_NAMES = {
    "author_history": "author history", "assembly_timing": "assembly and timing", "text": "PR text",
    "intent": "bug-fix intent", "tests": "tests", "size": "size", "change_shape": "change shape",
    "file_type": "file type",
}


def num(value):
    if value in (None, "", "nan", "None"):
        return None
    try:
        return float(value)
    except ValueError:
        return value


def setting_text(setting: str) -> str:
    if setting == "no_embeddings":
        return "CodeBERT vectors removed"
    if setting == "no_siblings":
        return "sibling PR removed"
    if setting.startswith("no_"):
        return f"group removed: {GROUP_NAMES.get(setting[3:], setting[3:])}"
    if setting.endswith("_only"):
        return f"only this group kept: {GROUP_NAMES.get(setting[:-5], setting[:-5])}"
    return setting


class Sheet:
    """
    Writes values (blue), formulas (black) and text in the workbook's style. The sheet's group (SHEET_GROUP)
    sets its colours. finish() writes the subtitle and draws the borders of every table once all is written.
    """

    made: list = []

    def __init__(self, ws, widths):
        self.ws = ws
        self.widths = list(widths)
        self.group = SHEET_GROUP.get(ws.title, "overview")
        self.accent, self.head_fill, tab = THEMES[self.group]
        self.tables, self.titled, self.note_text = [], False, None
        self.stops = set()                      # note and section rows: a table never runs into them
        ws.sheet_properties.tabColor = tab
        for i, w in enumerate(widths, 1):
            ws.column_dimensions[get_column_letter(i)].width = w
        ws.page_setup.orientation = "landscape"
        ws.page_setup.fitToWidth, ws.page_setup.fitToHeight = 1, 0
        ws.sheet_properties.pageSetUpPr = PageSetupProperties(fitToPage=True)
        Sheet.made.append(self)

    def put(self, row, col, value, kind="text", fmt=None, bold=False, wrap=False, box=True, pill=None):
        """pill: a fixed pill colour, or "rules" for a formula whose pill colour comes from pill_rules()."""
        c = self.ws.cell(row=row, column=col, value=value)
        c.font = BOLD if bold else (BLUE if kind == "in" else BLACK)
        if fmt:
            c.number_format = fmt
        c.alignment = WRAP if wrap else TOP
        if box:
            c.border = BOX
        if pill:
            style_pill(c, "gray" if pill == "rules" else pill)
        return f"'{self.ws.title}'!${get_column_letter(col)}${row}"

    def header(self, row, names):
        for i, n in enumerate(names, 1):
            c = self.ws.cell(row=row, column=i, value=n or None)
            c.font, c.fill, c.border = font(INK, bold=True), solid(self.head_fill), BOX
            c.alignment = CENTER
            if self.group == "raw":             # raw rows: column names on one line, clear of the filter button
                c.alignment = Alignment(vertical="center")
                dim = self.ws.column_dimensions[get_column_letter(i)]
                dim.width = max(dim.width or 9, round(len(n or "") * 1.1) + 4)
        self.tables.append((row, len(names)))

    def title(self, text, note=None):
        self.titled, self.note_text = True, note
        c = self.ws.cell(row=1, column=1, value=text)
        c.font, c.alignment = font(INK, 14, bold=True), Alignment(vertical="center")
        self.ws.row_dimensions[1].height = 24

    def note(self, row, text):
        c = self.ws.cell(row=row, column=1, value=text)
        c.font = NOTE
        self.stops.add(row)

    def section(self, row, text):
        """A heading above a sub-table, in the sheet's colour."""
        c = self.ws.cell(row=row, column=1, value=text)
        c.font = font(self.accent, 11, bold=True)
        self.stops.add(row)

    def highlight(self, row, last_col):
        """The reference row of a table, such as the size-only model: yellow, except cells drawn as pills."""
        for col in range(1, last_col + 1):
            cell = self.ws.cell(row=row, column=col)
            if cell.fill is None or cell.fill.fill_type is None:
                cell.fill = solid(HIGHLIGHT)

    def finish(self):
        ws = self.ws
        span = max(len(self.widths), ws.max_column if self.group != "raw" else 0)
        if self.titled:
            if self.note_text:
                ws.merge_cells(start_row=2, start_column=1, end_row=2, end_column=span)
                c = ws.cell(row=2, column=1, value=self.note_text)
                c.font = NOTE
                c.alignment = Alignment(wrap_text=True, vertical="top")
                width = sum(ws.column_dimensions[get_column_letter(i)].width or 9 for i in range(1, span + 1))
                ws.row_dimensions[2].height = line_height(text_lines(self.note_text, width - 2, 9), 9)
            if ws.title != "About" and ws.cell(row=3, column=1).value is None:
                c = ws.cell(row=3, column=1, value="Back to About")
                c.hyperlink = Hyperlink(ref="A3", location="'About'!A1")
                c.font = LINK
        if self.group == "raw":                 # raw rows: a filter on every column
            if self.tables and self.tables[0][0] == 1:
                ws.auto_filter.ref = f"A1:{get_column_letter(self.tables[0][1])}{max(ws.max_row, 2)}"
            return
        for head, n in self.tables:
            self.grid(head, n)

    def grid(self, head, n):
        """
        Thin borders on every cell of a table, blank ones too, down to its first empty row. A column whose header is
        blank continues the column to its left: no line between them, and a pill or header spans both.
        """
        ws = self.ws
        lead = {1: 1}                           # column -> the column it continues (itself if its header has a name)
        for j in range(2, n + 1):
            lead[j] = lead[j - 1] if ws.cell(row=head, column=j).value is None else j
        joined = {}                             # lead column -> width of it and the columns that continue it
        for j in range(1, n + 1):
            joined[lead[j]] = joined.get(lead[j], 0) + (ws.column_dimensions[get_column_letter(j)].width or 9)
        last = head
        while last + 1 not in self.stops and any(ws.cell(row=last + 1, column=j).value is not None
                                                 for j in range(1, n + 1)):
            last += 1
        for r in range(head, last + 1):
            for j in range(1, n + 1):
                cell = ws.cell(row=r, column=j)
                joined_left = lead[j] != j
                joined_right = j < n and lead[j + 1] != j + 1
                cell.border = Border(left=None if joined_left else THIN, right=None if joined_right else THIN,
                                     top=THIN, bottom=THIN)
                text = cell.value if isinstance(cell.value, str) and not cell.value.startswith("=") else None
                if joined_right and r > head and text and cell.alignment is not None and cell.alignment.wrap_text and \
                        text_lines(text, joined[j] - 1, 10, bool(cell.font and cell.font.b)) == 1:
                    # A label that fits on one line across the joined cells runs over them instead of wrapping.
                    cell.alignment = Alignment(vertical=cell.alignment.vertical)
                if not joined_left:
                    continue
                first = ws.cell(row=r, column=lead[j])
                if first.fill is not None and first.fill.fill_type == "solid" and \
                        (cell.fill is None or cell.fill.fill_type is None):
                    cell.fill = copy(first.fill)
                if first.alignment is not None and first.alignment.horizontal in ("center", "centerContinuous"):
                    # Centre the text across the joined cells, without merging them.
                    across = Alignment(horizontal="centerContinuous", vertical="center")
                    first.alignment, cell.alignment = across, across


def rq2_details(edits):
    """
    What the greedy counterfactuals of S6 do, beyond the group shares: how many switch off "includes tests",
    and for E3 how many move test files out (by the feature extractor's test-file rule) or start with the PR's
    largest file. Returns (key, label, value, number format) rows, or [] without S6 output.
    """
    greedy = [e for e in edits if e["search"] == "greedy"]
    if not greedy:
        return []
    from real_pr import is_test_file  # noqa: PLC0415  (heavy import, only needed here)

    out = []
    for space in ("E1", "E2"):
        part = [e for e in greedy if e["space"] == space]
        if part:
            flag = [e for e in part if "includes tests of the PR: 1 to 0" in e["counterfactual"]]
            alone = [e for e in flag if e["counterfactual"] == "includes tests of the PR: 1 to 0"]
            out += [(f"{space}_tests_flag", f"{space}: share that switch off \"includes tests\" while the PR keeps its "
                                            "test files", len(flag) / len(part), F3),
                    (f"{space}_tests_flag_alone", f"{space}: share that change nothing else", len(alone) / len(part), F3)]
    part = [e for e in greedy if e["space"] == "E3"]
    if part:
        real = read_csv(DATA / "kafka_real_change.csv.gz")
        by_pr = {}
        for x in real:
            by_pr.setdefault(x["pr_number"], []).append(x)
        any_test = only_test = largest = 0
        all_files = [x for e in part for x in by_pr.get(e["pr_number"], [])]
        for e in part:
            moved = e["counterfactual"].split(": ", 1)[1].split(", ")
            files = by_pr.get(e["pr_number"], [])
            flags = [is_test_file(x["path"]) for x in files if x["path"].rsplit("/", 1)[-1] in moved]
            any_test += any(flags)
            only_test += bool(flags) and all(flags)
            top = max(files, key=lambda x: (int(x["additions"]) + int(x["deletions"]), x["path"]))
            largest += top["path"].rsplit("/", 1)[-1] == moved[0]
        out += [("E3_any_test", "E3: share that move at least one test file out", any_test / len(part), F3),
                ("E3_only_test", "E3: share that move only test files out", only_test / len(part), F3),
                ("E3_test_base", "E3: share of test files among all files of these PRs",
                 sum(is_test_file(x["path"]) for x in all_files) / max(len(all_files), 1), F3),
                ("E3_largest", "E3: share whose first moved file is the PR's largest", largest / len(part), F3)]
    return out


S8_QUESTIONS = ("Could a real pull request look like this?", "Could the author make this change before merging?",
                "Does it say something about what the code does?")
# Inputs that may hold a fraction: rates, ratios, averages, times and a commit's relative position. Every other
# input S6 changes is a count.
NOT_COUNTS = ("rate", "ratio", "average", "days", "hours", "position")


def fractional_count(counterfactual: str) -> bool:
    """
    Does an E1 or E2 counterfactual set a count to a fraction, such as "description words of the PR: 77 to 21.8"?
    S6 takes new values from training percentiles, which can fall between whole numbers, and its consistency rules
    do not check that a count is whole. The blind rating (S8) caught it.
    """
    for part in counterfactual.split("; "):
        m = re.match(r"^(.*?): (-?[\d.]+) to (-?[\d.]+)$", part)
        if m and not any(w in m.group(1) for w in NOT_COUNTS) and float(m.group(3)) != int(float(m.group(3))):
            return True
    return False


def area_pill(area: str) -> str:
    """Pill colour of a finding's area: its research question, or amber for data, baselines and checks."""
    return next((k for prefix, k in (("RQ1", "blue"), ("RQ2", "purple"), ("RQ3", "teal")) if area.startswith(prefix)),
                "amber")


def shown_length(value) -> int:
    """About how many characters a cell shows: an ev() formula shows its literals and about 6 per number."""
    text = str(value or "")
    if not text.startswith("="):
        return len(text)
    literals = re.findall(r'"((?:[^"]|"")*)"', text)
    numbers = text.count("TEXT(")
    return sum(len(s) for s in literals) - sum(len(s) for s in re.findall(r'TEXT\([^,]+,"([^"]*)"\)', text)) + 6 * numbers


class Raw(str):
    """A ready formula fragment for ev(), such as span() below."""


def span(cells, fmt="0%"):
    """A share shown as one value, or as "low to high" while the two differ (S8, before the raters settle)."""
    lo, hi = cells
    return Raw(f'IF(ROUND({lo},4)=ROUND({hi},4),TEXT({lo},"{fmt}"),TEXT({lo},"{fmt}")&" to "&TEXT({hi},"{fmt}"))')


def ev(*parts):
    """Evidence formula: strings stay literal, (ref, format) pairs become TEXT(ref, format), Raw parts stay as they are."""
    out = []
    for p in parts:
        if isinstance(p, Raw):
            out.append(str(p))
        elif isinstance(p, tuple):
            out.append(f'TEXT({p[0]},"{p[1]}")')
        else:
            out.append('"' + p.replace('"', '""') + '"')
    return "=" + "&".join(out)


# ---------------------------------------------------------------------- The About sheet (plain words, first tab)

ABOUT_WIDTHS = (2, 18, 34, 36, 34, 18, 18)          # columns A to G

ABOUT_INTRO = ("Stage 1 tests what the model we took over from the previous team really learns, before we build on "
               "it. Our supervisors asked whether a model like this judges the change itself, or the people and "
               "process behind it: who wrote it, how it was put together and how it is described. A warning such as "
               "\"the author is new\" helps nobody. A useful warning points at the code that is actually broken.")
ABOUT_QUESTION = ("The question underneath the whole study: does the model rely on who wrote a change, or on what "
                  "the change does? And can its explanation point at the code that was actually broken?")
ABOUT_STAGES = ("Stage 1, in this workbook, tests the inherited model. Stage 2 will run the key tests again on our "
                "extended model, which also sees the changed code.")
ABOUT_WHY = [
    "Our design makes four decisions, M1 to M4 below. So far they rest on arguments. The study gives them evidence, "
    "or shows where they are wrong.",
    "Every result is compared with a model that only knows how big the change is. Bigger changes contain more bugs, "
    "so a model must beat size to show that it learned anything else.",
    "Each question says in advance which result would change our plans. A negative result is still a result, as long "
    "as the test was fair.",
]
ABOUT_RQS = [   # name, pill, question, why we ask it, decisions, status step (or fixed text), sheet
    ("RQ1 Reliance", "blue", "What does the current model rely on: the author's history, the size of the change, or "
     "the change itself?", "If it relies on size or on the author, its warnings say little about the code.",
     "M1, M2", "Done", "RQ1_Groups"),
    ("RQ2 Counterfactuals", "purple", "What is the smallest change that would clear a warning, and could a developer "
     "actually make it?", "Our explanations will be suggested edits, so they must be edits a developer can make.",
     "M3", ("S6",), "RQ2_Counterfactuals"),
    ("RQ3 Reaching the damage", "teal", "Do the model's explanations point at the files that the later bug fix "
     "changed?", "A warning helps only if it points at the code that was broken.", "M1, M4", ("S7",), "RQ3_Files"),
    ("RQ4 Code evidence", "gray", "Once the model can see the changed code, does that add anything beyond size and "
     "author history?", "It tells us whether adding the code to the graph is worth it.", "M1, M2", "Stage 2", None),
    ("RQ5 Explanations that reach the code", "gray", "Does the extended model react to real fixes, and do its "
     "suggested edits point at the lines the fix changed, for every kind of author?", "It tells us whether our "
     "explanations may say what to change, and whether they treat all authors alike.", "M3, M4", "Stage 2", None),
]
ABOUT_DECISIONS = {
    "M1": "Show the model the changed code: the methods and syntax trees of every changed file.",
    "M2": "Keep process inputs, such as the author's history, in the risk score, but never give them as the "
          "explanation.",
    "Two-head": "Under review: one score for concern that may use process inputs, and one for the type of risk that "
                "uses the code only.",
    "M3": "Explain a warning with a realistic edit to the code that would clear it. Never \"if the author were "
          "different\".",
    "M4": "Judge every explanation against the code that a later bug fix changed.",
}
ABOUT_STEPS = [   # step, what, in plain words
    ("S0", "Freeze the data", "We fix which PRs are used to train, tune and test the model. The test PRs are the "
     "newest ones, as in real use."),
    ("S1", "Retrain the inherited model", "We retrain the previous team's model in two versions, A and B, five times "
     "each with different random seeds."),
    ("S2", "Simple baselines", "We train simple models on the same inputs, including one that only knows the size of "
     "the change, and remove groups of inputs one at a time."),
    ("S3", "Find the damaged files", "For every buggy PR we find the files that the later bug fix changed. This is "
     "our answer key."),
    ("S4", "Rebuild smaller real PRs", "We rebuild a PR as if some of its files had been sent as a separate PR. First "
     "we check that rebuilding an unchanged PR gives exactly the same inputs and score."),
    ("S5", "Swap the author", "We give a PR another author's history and see whether the warning changes. We also cut "
     "parts of the graph away."),
    ("S6", "Search for counterfactuals", "We search for the smallest change that clears a warning, under three sets "
     "of rules (RQ2)."),
    ("S7", "Rank the files", "Each explanation method ranks a PR's files. We check whether the damaged files come "
     "first (RQ3)."),
    ("S8", "Blind rating", "Two team members rate the counterfactuals without knowing which method made them (RQ2)."),
    ("Report", "Stage 1 report", "The written report of Stage 1, once S6 to S8 are done."),
    ("S9 to S12", "Stage 2", "We build the extended model that sees the code, find the damaged lines, then answer RQ4 "
     "and RQ5."),
]
ABOUT_HEADLINES = {
    "F1": "The inherited model predicts bugs about as well as a model that only knows how big the change is.",
    "F3": "The model does not need process inputs to rank PRs. Without them, every model beats size alone, by a small "
          "margin.",
    "F4": "Process inputs move false warnings onto particular authors, without making the model more accurate.",
    "F8": "The model ignores the changed files. Cutting them out of the graph barely moves its score.",
    "F13": "The model's explanations do not point at the files a later fix changed. GNNExplainer is no better than a "
           "random guess, and no explanation beats simply picking the largest file.",
    "F14": "The inherited author-history inputs count bug labels that were not yet known when the PR was made.",
    "F16": "Counterfactuals made the usual way, by changing any input, almost never describe a pull request that "
           "could exist.",
    "F18": "When a real smaller PR clears the warning, it is mostly by moving the tests into a PR of their own: a real "
           "change that says nothing about the code.",
    "F19": "Two raters, blind to which search made each change, agree that changing any input almost never gives a pull "
           "request that could exist, while moving files always does. No change was judged by both to say what the "
           "code does.",
}
ABOUT_WORDS = [
    ("Pull request (PR)", "A proposed change to a project: one or more commits that touch one or more files."),
    ("Buggy PR", "A PR that a later bug fix was traced back to, with the standard SZZ method. A clean PR has no bug "
                 "traced to it within two years."),
    ("Damaged file", "A file of a buggy PR that the later fix changed again. It is our answer key for \"the actual "
                     "damage\"."),
    ("Process inputs", "Facts about who made a change and how: the author's history, the number of commits, timing, "
                       "and the PR's title and description."),
    ("Code inputs", "Facts about what the change does to the code. The inherited model has almost none beyond size."),
    ("Size", "How big the change is: lines added and deleted (churn), files and commits."),
    ("Size-only model", "A simple model that knows only the size of the change. Every other model must beat it."),
    ("Flag (warning)", "The model's verdict that a PR is risky. The cut-off is chosen on the validation PRs, never on "
                       "the test PRs."),
    ("Explanation", "What the model points at to justify a warning. Here: the files GNNExplainer highlights, file "
                    "occlusion (move one file out of the PR and score again), and after RQ2 the counterfactual file."),
    ("Counterfactual", "The smallest change after which the model no longer flags the PR. It answers \"what would have "
                       "to be different?\""),
    ("ROC-AUC", "How well a model ranks buggy PRs above clean ones. 0.5 is a coin toss and 1.0 is perfect."),
    ("hit@1", "Is the file that an explanation ranks first a damaged one? It is compared with picking a file at "
              "random."),
    ("95% interval", "The range a result would likely fall in on other, similar PRs. When it includes 0, a difference "
                     "is not clear."),
    ("The 0.02 bar", "With about 880 test PRs, differences in ROC-AUC below 0.02 are too small to call."),
    ("Seeds", "Every model is trained five times with different random seeds. Tables show the average."),
]
ABOUT_KEY = [   # sample, its style, meaning
    ("0.736", "in", "Blue number: copied from a study output file. Each sheet names the file."),
    ("0.736", "f", "Black number: an Excel formula over the raw rows. Click it to see how it is computed."),
    ("Clearly better", "green", "Green pill: a clear result, a supported decision, or a finished step."),
    ("Below the 0.02 bar", "amber", "Orange pill: a real but small difference, a partly supported decision, or a step "
                                    "that is partly done."),
    ("Clearly worse", "red", "Red pill: clearly worse, or more false warnings than size explains."),
    ("No clear difference", "gray", "Gray pill: no difference we can call, an open question, or a step not started."),
    ("Next", "purple", "Purple pill: the next step, or a step that waits for another one."),
    ("Code ready", "blue", "Blue pill: information, such as code that is ready to run, or a lean in the evidence."),
    ("+0.023", "highlight", "Green or red background on a difference: at least 0.02 better or worse."),
    ("0.640", "bar", "Bar: the value against its range, such as a share from 0 to 1, or ROC-AUC from 0.5 (a coin "
                     "toss) to 0.8."),
    ("Size only", "yellow", "Yellow row: the row the rest of the table is compared with, such as the size-only "
                            "model."),
    ("Tabs", "tabs", "Sheet tabs: green for overview sheets, blue for RQ1, purple for RQ2, teal for RQ3, orange for "
                     "checks and robustness, gray for the raw rows the formulas read."),
]
ABOUT_SHEETS = [
    ("Status", "Where each step of the plan stands."),
    ("Interpretation", "Every finding with its live evidence, what it means, and what it means for our design."),
    ("Prediction", "How well every model predicts buggy PRs on the test split."),
    ("Paired", "Differences between two models on the same test PRs, with a verdict."),
    ("RQ1_Groups", "Retraining with groups of inputs removed, or kept alone."),
    ("RQ1_Profiles", "Who gets false warnings: error rates by process profile, such as first-time authors."),
    ("RQ1_Swap", "Giving a PR another author's history, and cutting parts of the graph away."),
    ("RQ2_Counterfactuals", "The smallest changes that clear a warning, under three sets of rules, and whether a "
                            "developer could make them."),
    ("RQ3_Files", "Do explanations point at the damaged files? Rankings against simple baselines."),
    ("Size_and_Label", "The results again within size bins, and under a stricter bug label."),
    ("Selection_Check", "Whether the training epoch kept by early stopping changes the results."),
    ("Data", "The frozen data split, the damaged-file answer key and the stricter label."),
    ("Author_History", "The check that found a leak in the inherited author-history inputs."),
    ("Derivations", "How every number is defined and computed, and by which script."),
    ("Runs", "One row per trained model, seed and subset. The formulas read these rows."),
    ("S6_Results", "One row per searched PR, edit space and search (RQ2)."),
    ("S6_Edits", "Every counterfactual found, in words (RQ2, and the input to the blind rating)."),
    ("S8_Ratings", "Both raters' answers and notes for the 60 rated counterfactuals, with the agreed answers (RQ2)."),
    ("S7_PerPR", "One row per explained PR and seed (RQ3)."),
    ("S7_Mask", "Where GNNExplainer puts its weight, per PR and seed (RQ3)."),
    ("S0_PRs", "One row per PR of the study."),
    ("S0_AuthorRows", "One row per PR for the author-history check."),
]
GROUP_PILL = {"overview": ("Overview", "green"), "rq1": ("RQ1", "blue"), "rq2": ("RQ2", "purple"),
              "rq3": ("RQ3", "teal"), "checks": ("Checks", "amber"), "raw": ("Raw rows", "gray")}


def build_about(ws, ctx) -> None:
    """The first sheet: what the study is, why, its questions, steps and headline results, in plain words."""
    W = ABOUT_WIDTHS
    last = len(W)
    accent, head_fill, tab = THEMES["overview"]
    for i, w in enumerate(W, 1):
        ws.column_dimensions[get_column_letter(i)].width = w
    ws.sheet_properties.tabColor = tab
    ws.page_setup.orientation = "portrait"
    ws.page_setup.fitToWidth, ws.page_setup.fitToHeight = 1, 0
    ws.sheet_properties.pageSetUpPr = PageSetupProperties(fitToPage=True)
    middle = Alignment(wrap_text=True, vertical="center")

    def width(c1, c2):
        return sum(W[c - 1] for c in range(c1, c2 + 1))

    def put(row, c1, c2, value, fnt=BLACK, fill=None, align=None, box=False, fmt=None):
        """One cell, merged over columns c1 to c2. box: a table cell, with borders on every side."""
        if c2 > c1:
            ws.merge_cells(start_row=row, start_column=c1, end_row=row, end_column=c2)
        c = ws.cell(row=row, column=c1, value=value)
        c.font, c.alignment = fnt, align or middle
        if fmt:
            c.number_format = fmt
        for col in range(c1, c2 + 1):
            x = ws.cell(row=row, column=col)
            if fill:
                x.fill = solid(fill)
            if box:
                x.border = BOX
        return c

    def fit(row, fields, minimum=18):
        """fields: (text or length, width, size, bold). Excel cannot autofit merged cells, so estimate."""
        lines = max(text_lines("x" * t if isinstance(t, int) else t, w, s, b) for t, w, s, b in fields)
        ws.row_dimensions[row].height = max(minimum, line_height(lines, max(f[2] for f in fields)))

    def link(row, c1, c2, sheet, cell="A1", text=None):
        c = put(row, c1, c2, text or sheet, LINK, box=True)
        c.hyperlink = Hyperlink(ref=c.coordinate, location=f"'{sheet}'!{cell}")

    def pill(row, c1, c2, value, kind):
        c = put(row, c1, c2, value, fill=PILLS[kind][0], box=True)
        style_pill(c, kind)
        return c

    def heading(row, text):
        put(row, 2, last, text, font(accent, 12, bold=True), align=Alignment(vertical="bottom"))
        ws.row_dimensions[row].height = 26
        return row + 1

    def paragraph(row, text, size=10):
        put(row, 2, last, text, font(INK, size))
        fit(row, [(text, width(2, last) - 2, size, False)])
        return row + 1

    def table_header(row, cols):
        for c1, c2, text in cols:
            put(row, c1, c2, text, font(INK, 10, bold=True), fill=head_fill, align=CENTER, box=True)
        ws.row_dimensions[row].height = 20
        return row + 1

    # Title
    put(1, 2, last, "PR risk prediction: Stage 1 empirical study", font(INK, 16, bold=True))
    ws.row_dimensions[1].height = 30
    put(2, 2, last, "Start here: this sheet explains the study in plain words and links to every other sheet.",
        font(MUTED, 10, italic=True))
    put(3, 2, last, f"Generated {datetime.date.today().isoformat()} from the study code (git {ctx['sha']}). "
                    f"Apache Kafka pull requests from {ctx['period']}.", font(MUTED, 9))

    r = heading(5, "What this study is about")
    r = paragraph(r, ABOUT_INTRO)
    put(r, 2, last, ABOUT_QUESTION, font(INK, 11, bold=True), fill=HIGHLIGHT,
        align=Alignment(wrap_text=True, vertical="center", indent=1))
    fit(r, [(ABOUT_QUESTION, width(2, last) - 4, 11, True)], minimum=34)
    r = paragraph(r + 1, ABOUT_STAGES)

    r = heading(r + 1, "Key numbers")
    r = table_header(r, [(2, 2, "Number"), (3, 4, "What it counts")])
    for value, fmt, label, kind in ctx["kpis"]:
        put(r, 2, 2, value, font(INPUT_BLUE if kind == "in" else INK, 11, bold=True), align=CENTER, box=True, fmt=fmt)
        put(r, 3, 4, label, box=True)
        ws.row_dimensions[r].height = 20
        r += 1

    r = heading(r + 1, "Why we test the inherited model first")
    for text in ABOUT_WHY:
        r = paragraph(r, "•  " + text)

    # The research questions
    r = heading(r + 1, "The five research questions")
    r = table_header(r, [(2, 2, "Question"), (3, 4, "In plain words"), (5, 5, "Why we ask it"), (6, 6, "Status"),
                         (7, 7, "Where to look")])
    first = r
    for name, kind, question, why, decisions, status, sheet in ABOUT_RQS:
        label = f"{name}\nTests {decisions}"
        pill(r, 2, 2, label, kind)
        put(r, 3, 4, question, font(INK, 10, bold=True), box=True)
        put(r, 5, 5, why, box=True)
        if isinstance(status, tuple):
            step = status[0]
            shown = ctx["status_text"][step]
            pill(r, 6, 6, f"='Status'!$C${ctx['status_row'][step]}", kind_of(shown, STATUS_RULES))
        else:
            shown = status
            pill(r, 6, 6, status, kind_of(shown, STATUS_RULES))
        if sheet:
            link(r, 7, 7, sheet)
        else:
            put(r, 7, 7, None, box=True)
        fit(r, [(label, W[1], 9, True), (question, width(3, 4) - 1, 10, True), (why, W[4] - 1, 10, False),
                (shown, W[5], 9, True)], minimum=34)
        r += 1
    pill_rules(ws, f"F{first}:F{r - 1}", STATUS_RULES)

    # The design decisions
    r = heading(r + 1, "The four design decisions this study tests")
    r = table_header(r, [(2, 2, "Decision"), (3, 3, "What we plan to do"), (4, 5, "What Stage 1 says so far"),
                         (6, 6, "Reading"), (7, 7, "Details")])
    first = r
    for code, plan in ABOUT_DECISIONS.items():
        row, evidence = ctx["decision_row"][code]
        reading = ctx["decision_reading"][code]
        pill(r, 2, 2, code, "slate")
        put(r, 3, 3, plan, font(INK, 10, bold=True), box=True)
        put(r, 4, 5, f"='Interpretation'!$D${row}", box=True)
        pill(r, 6, 6, f"='Interpretation'!$E${row}", kind_of(reading, READING_RULES))
        link(r, 7, 7, "Interpretation", f"A{row}", f"{code} on Interpretation")
        fit(r, [(plan, W[2] - 1, 10, True), (shown_length(evidence), width(4, 5) - 1, 10, False),
                (reading, W[5], 9, True)], minimum=34)
        r += 1
    pill_rules(ws, f"F{first}:F{r - 1}", READING_RULES)

    # The steps
    r = heading(r + 1, "How the study runs, step by step")
    r = table_header(r, [(2, 2, "Step"), (3, 3, "What we do"), (4, 5, "In plain words"), (6, 6, "Status"),
                         (7, 7, "Details")])
    first = r
    step_kind = {"S5": "blue", "S6": "purple", "S7": "teal", "S8": "purple", "S9 to S12": "gray"}
    for step, what, plain in ABOUT_STEPS:
        pill(r, 2, 2, step, step_kind.get(step, "slate"))
        put(r, 3, 3, what, font(INK, 10, bold=True), box=True)
        put(r, 4, 5, plain, box=True)
        if step in ctx["status_row"]:
            shown = ctx["status_text"][step]
            pill(r, 6, 6, f"='Status'!$C${ctx['status_row'][step]}", kind_of(shown, STATUS_RULES))
            link(r, 7, 7, "Status", f"A{ctx['status_row'][step]}", "Status")
        else:
            shown = "Stage 2"
            pill(r, 6, 6, shown, kind_of(shown, STATUS_RULES))
            put(r, 7, 7, None, box=True)
        fit(r, [(what, W[2] - 1, 10, True), (plain, width(4, 5) - 1, 10, False), (shown, W[5], 9, True)], minimum=30)
        r += 1
    pill_rules(ws, f"F{first}:F{r - 1}", STATUS_RULES)

    # Headline results
    r = heading(r + 1, "Headline results so far")
    r = table_header(r, [(2, 2, "Finding"), (3, 4, "In plain words"), (5, 6, "The numbers (live from the sheets)"),
                         (7, 7, "Details")])
    for fid, plain in ABOUT_HEADLINES.items():
        if fid not in ctx["finding_row"]:
            continue
        row = ctx["finding_row"][fid]
        _, area, finding, evidence = ctx["finding_text"][fid][:4]
        pill(r, 2, 2, f"{fid}\n{area}", area_pill(area))
        if (fid == "F3" and not ctx["no_process_done"]) or (fid == "F13" and not ctx["rq3_real"]):
            plain = None
        put(r, 3, 4, plain or f"='Interpretation'!$C${row}", font(INK, 10, bold=True), box=True)
        put(r, 5, 6, f"='Interpretation'!$D${row}", font(INK, 9), box=True)
        link(r, 7, 7, "Interpretation", f"A{row}", f"{fid} on Interpretation")
        fit(r, [(plain or finding, width(3, 4) - 1, 10, True), (shown_length(evidence), width(5, 6) - 1, 9, False)],
            minimum=34)
        r += 1

    # Words
    r = heading(r + 1, "Words you will see")
    r = table_header(r, [(2, 2, "Word"), (3, last, "What it means")])
    for term, meaning in ABOUT_WORDS:
        put(r, 2, 2, term, font(INK, 10, bold=True), box=True)
        put(r, 3, last, meaning, box=True)
        fit(r, [(term, W[1], 10, True), (meaning, width(3, last) - 1, 10, False)])
        r += 1

    # Colour key
    r = heading(r + 1, "How to read this workbook")
    r = table_header(r, [(2, 2, "Looks like"), (3, last, "What it means")])
    for sample, style, meaning in ABOUT_KEY:
        numeric = style in ("in", "f", "highlight", "bar")
        c = put(r, 2, 2, float(sample) if numeric else sample, box=True)
        if style in ("in", "f"):
            c.font, c.number_format, c.alignment = BLUE if style == "in" else BLACK, F3, CENTER
        elif style == "highlight":
            c.number_format, c.alignment, c.fill = SIGNED, CENTER, solid(PILLS["green"][0])
        elif style == "bar":
            c.number_format, c.alignment = F3, CENTER
            ws.conditional_formatting.add(c.coordinate, DataBarRule(
                start_type="num", start_value=0, end_type="num", end_value=1, color=THEMES["rq1"][1], showValue=True))
        elif style == "yellow":
            c.font, c.alignment, c.fill = BOLD, CENTER, solid(HIGHLIGHT)
        elif style == "tabs":
            c.font, c.alignment, c.fill = font(WHITE, 9, bold=True), CENTER, solid(THEMES["rq1"][2])
        else:
            style_pill(c, style)
        put(r, 3, last, meaning, box=True)
        fit(r, [(meaning, width(3, last) - 1, 10, False)], minimum=22)
        r += 1

    # The sheets
    r = heading(r + 1, "The sheets in this workbook")
    r = table_header(r, [(2, 2, "Sheet"), (3, 5, "What it shows"), (6, 7, "Group")])
    for sheet, what in ABOUT_SHEETS:
        link(r, 2, 2, sheet)
        put(r, 3, 5, what, box=True)
        label, kind = GROUP_PILL[SHEET_GROUP[sheet]]
        pill(r, 6, 7, label, kind)
        fit(r, [(what, width(3, 5) - 1, 10, False)], minimum=22)
        r += 1

    # Sources
    r = heading(r + 1, "Sources and how to rebuild")
    r = table_header(r, [(2, 2, "Item"), (3, last, "Where")])
    for label, value in (
            ("Generated", datetime.date.today().isoformat()),
            ("Code version", f"git {ctx['sha']} (the study code may include uncommitted changes)"),
            ("Rebuild", "python study/evaluate.py, then python study/export_workbook.py --recalc"),
            ("Study design", "docs/studies/EMPIRICAL_STUDY_DESIGN.md, with a PDF edition in "
                             "docs/studies/Empirical_Study_Design.pdf"),
            ("Runbook", "study/README.md: every command, in order"),
            ("Data issues", "KNOWN_ISSUES.md: problems found in the inherited data and code")):
        put(r, 2, 2, label, font(INK, 10, bold=True), box=True)
        put(r, 3, last, value, box=True)
        fit(r, [(value, width(3, last) - 1, 10, False)])
        r += 1


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--recalc", action="store_true", help="recalculate and save through Excel (Windows)")
    parser.add_argument("--out", type=Path, default=OUT, help="where to write the workbook")
    parser.add_argument("--s7-dir", type=Path, default=OUTPUTS / "s7" / "A_full", help="S7 outputs to read")
    parser.add_argument("--s6-dir", type=Path, default=OUTPUTS / "s6" / "A_full_seed42", help="S6 outputs to read")
    args = parser.parse_args()

    summary = json.loads((OUTPUTS / "summary.json").read_text())
    runs = read_csv(OUTPUTS / "runs.csv")
    sha = subprocess.run(["git", "rev-parse", "--short", "HEAD"], cwd=REPO, capture_output=True, text=True).stdout.strip()

    wb = Workbook()
    wb.remove(wb.active)
    ws = {name: wb.create_sheet(name) for name in SHEETS}
    ref = {}

    # ------------------------------------------------------------------ Runs (raw, one row per run and subset)
    cols = ["family", "model", "setting", "seed", "subset", "threshold", "best_epoch", "roc_auc", "pr_auc", "mcc",
            "recall_at_20_effort", "flag_rate", "precision", "recall", "n", "buggy_share"]
    R = Sheet(ws["Runs"], [9, 12, 22, 7, 8, 10, 10] + [11] * 9)
    R.header(1, cols)
    for i, row in enumerate(runs, 2):
        for j, c in enumerate(cols, 1):
            v = row.get(c)
            R.put(i, j, num(v) if j > 3 and c != "subset" else v, "in", box=False)
    last = len(runs) + 1
    L = {c: get_column_letter(i) for i, c in enumerate(cols, 1)}
    ws["Runs"].freeze_panes = "A2"

    def rng(col):
        return f"Runs!${L[col]}$2:${L[col]}${last}"

    def crit(fam, model, setting, subset):
        return (f'{rng("family")},"{fam}",{rng("model")},"{model}",{rng("setting")},"{setting}",'
                f'{rng("subset")},"{subset}"')

    def mean_f(metric, fam, model, setting, subset="all"):
        return f"=AVERAGEIFS({rng(metric)},{crit(fam, model, setting, subset)})"

    def count_f(fam, model, setting, subset="all"):
        return f"=COUNTIFS({crit(fam, model, setting, subset)})"

    def sd_f(metric, fam, model, setting, mean_ref, subset="all"):
        mask = (f'({rng("family")}="{fam}")*({rng("model")}="{model}")*({rng("setting")}="{setting}")*'
                f'({rng("subset")}="{subset}")')
        return (f"=SQRT(SUMPRODUCT({mask}*({rng(metric)}-{mean_ref})^2)/"
                f"COUNTIFS({crit(fam, model, setting, subset)}))")

    # ------------------------------------------------------------------ Prediction
    P = Sheet(ws["Prediction"], [34, 9, 12, 7, 10, 8, 9, 9, 9, 9, 12, 9, 9, 10, 14, 44])
    P.title("Prediction on the test split",
            f"{summary['test']['n']} test PRs, {summary['test']['buggy_share']:.1%} buggy. Mean over seeds (formulas over the "
            "Runs sheet). Blue intervals: 95% bootstrap over test PRs, from study/outputs/summary.json.")
    P.header(4, ["Model", "Run family", "Run model", "Seeds", "ROC-AUC", "SD", "95% low", "95% high", "PR-AUC", "MCC",
                 "Recall@20% effort", "95% low", "95% high", "Flag rate", "ROC-AUC minus size only", "Note"])
    notes = {
        "A": "The inherited GNN as the builder makes it by default: 41 numbers, no embeddings, no sibling PR.",
        "B": "As the previous team reported it: CodeBERT vectors on PR, commit and file, plus one sibling PR.",
        "xgb": "Gradient-boosted trees on the 41 numbers flattened to one row per PR.",
        "lr": "Logistic regression on the same flattened numbers (log-scaled, standardised). Deterministic.",
        "size_floor": "Logistic regression on churn, files and commits only. The floor every model must beat.",
        "smallest_first": "Ranking rule, no model. ROC-AUC is below 0.5 because larger PRs are buggier. "
                          "Used only for Recall@20% effort.",
    }
    pred_rows = {}
    size_row = None
    for i, p in enumerate(summary["prediction"]):
        r = 5 + i
        fam, model, setting = p["key"]
        pred_rows[p["label"]] = r
        if model == "size_floor":
            size_row = r
    for p in summary["prediction"]:
        r = pred_rows[p["label"]]
        fam, model, setting = p["key"]
        P.put(r, 1, p["label"], bold=True)
        P.put(r, 2, fam)
        P.put(r, 3, model)
        P.put(r, 4, count_f(fam, model, setting), "f", "0")
        auc = P.put(r, 5, mean_f("roc_auc", fam, model, setting), "f", F3)
        P.put(r, 6, sd_f("roc_auc", fam, model, setting, f"$E${r}"), "f", F3)
        lo = P.put(r, 7, p["ci"]["roc_auc"][0], "in", F3)
        hi = P.put(r, 8, p["ci"]["roc_auc"][1], "in", F3)
        prauc = P.put(r, 9, mean_f("pr_auc", fam, model, setting), "f", F3)
        P.put(r, 10, mean_f("mcc", fam, model, setting), "f", F3)
        r20 = P.put(r, 11, mean_f("recall_at_20_effort", fam, model, setting), "f", F3)
        P.put(r, 12, p["ci"]["recall_at_20_effort"][0], "in", F3)
        P.put(r, 13, p["ci"]["recall_at_20_effort"][1], "in", F3)
        P.put(r, 14, mean_f("flag_rate", fam, model, setting), "f", F3)
        P.put(r, 15, f"=E{r}-$E${size_row}", "f", SIGNED)
        P.put(r, 16, notes.get(model, ""), wrap=True)
        ref[("pred", model)] = {"auc": auc, "lo": lo, "hi": hi, "prauc": prauc, "r20": r20}
    first_pred, last_pred = 5, 4 + len(summary["prediction"])
    P.note(last_pred + 2, "Smallest first flags nothing at its validation threshold, so its MCC and flag rate are 0. "
           "Differences in ROC-AUC below 0.02 are too small to call (design Section 6.4).")
    P.note(last_pred + 3, "Yellow row: the size-only model, the floor every model must beat. Bars: ROC-AUC from 0.5 "
           "(guessing) to 0.8. Green or red background: at least 0.02 above or below size only.")
    P.highlight(size_row, 16)
    ws["Prediction"].conditional_formatting.add(
        f"E{first_pred}:E{last_pred}", DataBarRule(start_type="num", start_value=0.5, end_type="num", end_value=0.8,
                                                   color=THEMES["rq1"][1], showValue=True))
    bar_rules(ws["Prediction"], f"O{first_pred}:O{last_pred}")
    ws["Prediction"].freeze_panes = "B5"

    # ------------------------------------------------------------------ Paired comparisons
    Q = Sheet(ws["Paired"], [46, 32, 14, 10, 10, 24])
    Q.title("Paired comparisons of ROC-AUC",
            "Same test PRs for both models. Difference: formula over the Prediction sheet. Blue interval: paired 95% "
            "bootstrap from summary.json.")
    Q.header(4, ["Model", "Against", "Difference in ROC-AUC", "95% low", "95% high", "Verdict"])
    on_prediction_sheet = {p["label"] for p in summary["prediction"]}
    for i, c in enumerate(summary["paired"]):
        r = 5 + i
        Q.put(r, 1, c["model"], bold=True)
        Q.put(r, 2, c["against"])
        if c["model"] in on_prediction_sheet and c["against"] in on_prediction_sheet:
            d = Q.put(r, 3, (f"=INDEX(Prediction!$E${first_pred}:$E${last_pred},MATCH(A{r},Prediction!$A${first_pred}:$A${last_pred},0))"
                             f"-INDEX(Prediction!$E${first_pred}:$E${last_pred},MATCH(B{r},Prediction!$A${first_pred}:$A${last_pred},0))"),
                      "f", SIGNED)
        else:   # a setting other than full is not on the Prediction sheet: the value from summary.json
            d = Q.put(r, 3, c["difference"], "in", SIGNED)
        lo = Q.put(r, 4, c["ci"][0], "in", SIGNED)
        hi = Q.put(r, 5, c["ci"][1], "in", SIGNED)
        Q.put(r, 6, (f'=IF(AND(D{r}>0,E{r}>0),IF(C{r}>=0.02,"Clearly better","Better, but below the 0.02 bar"),'
                     f'IF(AND(D{r}<0,E{r}<0),IF(C{r}<=-0.02,"Clearly worse","Worse, but below the 0.02 bar"),'
                     f'"No clear difference"))'), "f", pill="rules")
        ref[("paired", c["model"], c["against"])] = {"d": d, "lo": lo, "hi": hi}
    last_pair = 4 + len(summary["paired"])
    pill_rules(ws["Paired"], f"F5:F{last_pair}", PAIRED_RULES)
    bar_rules(ws["Paired"], f"C5:C{last_pair}")
    ws["Paired"].freeze_panes = "C5"

    # ------------------------------------------------------------------ RQ1 groups
    G = Sheet(ws["RQ1_Groups"], [30, 24, 38, 10, 12, 10, 9, 9, 24, 12, 11, 9, 9])
    G.title("RQ1 (a, b): removing or keeping feature groups",
            "Each setting retrains the model with groups removed or kept. Change = setting minus the same model with all "
            "inputs (formulas). Blue intervals: paired 95% bootstrap from summary.json.")
    G.header(4, ["Model", "Setting", "What changed", "ROC-AUC", "Full model ROC-AUC", "Change", "95% low", "95% high",
                 "Verdict", "Recall@20% effort", "Change", "95% low", "95% high"])
    for i, a in enumerate(summary["ablation"]):
        r = 5 + i
        fam, model, setting = a["key"]
        G.put(r, 1, a["label"], bold=True)
        G.put(r, 2, setting)
        G.put(r, 3, setting_text(setting), wrap=True)
        auc = G.put(r, 4, mean_f("roc_auc", fam, model, setting), "f", F3)
        G.put(r, 5, mean_f("roc_auc", fam, model, "full"), "f", F3)
        chg = G.put(r, 6, f"=D{r}-E{r}", "f", SIGNED)
        lo = G.put(r, 7, a["change_ci"]["roc_auc"][0], "in", SIGNED)
        hi = G.put(r, 8, a["change_ci"]["roc_auc"][1], "in", SIGNED)
        G.put(r, 9, (f'=IF(AND(G{r}>0,H{r}>0),IF(F{r}>=0.02,"Clear gain","Gain below the 0.02 bar"),'
                     f'IF(AND(G{r}<0,H{r}<0),IF(F{r}<=-0.02,"Clear drop","Drop below the 0.02 bar"),"No clear change"))'),
              "f", pill="rules")
        G.put(r, 10, mean_f("recall_at_20_effort", fam, model, setting), "f", F3)
        G.put(r, 11, f'=J{r}-{mean_f("recall_at_20_effort", fam, model, "full")[1:]}', "f", SIGNED)
        G.put(r, 12, a["change_ci"]["recall_at_20_effort"][0], "in", SIGNED)
        G.put(r, 13, a["change_ci"]["recall_at_20_effort"][1], "in", SIGNED)
        ref[("group", model, setting)] = {"auc": auc, "chg": chg, "lo": lo, "hi": hi}
    ws["RQ1_Groups"].freeze_panes = "C5"
    last_group = 4 + len(summary["ablation"])
    pill_rules(ws["RQ1_Groups"], f"I5:I{last_group}", GROUP_RULES)
    bar_rules(ws["RQ1_Groups"], f"F5:F{last_group}")
    bar_rules(ws["RQ1_Groups"], f"K5:K{last_group}")
    gains = {row["group"]: float(row["share_of_gain"]) for row in read_csv(OUTPUTS / "tabular" / "xgb_group_gain.csv")}
    r0 = 6 + len(summary["ablation"])
    G.section(r0, "XGBoost share of total gain by group (full model, all seeds), from study/outputs/tabular/xgb_group_gain.csv")
    G.header(r0 + 1, ["Group", "Share of gain"])
    for i, (g, v) in enumerate(sorted(gains.items(), key=lambda kv: -kv[1])):
        G.put(r0 + 2 + i, 1, GROUP_NAMES.get(g, g))
        cell = G.put(r0 + 2 + i, 2, v, "in", PCT)
        ref[("gain", g)] = cell

    # ------------------------------------------------------------------ RQ1 process profiles (all models)
    A = Sheet(ws["RQ1_Profiles"], [36, 30, 8, 8, 9, 9, 9, 9, 9, 9, 10, 9, 9, 11, 9, 9, 10, 9, 9, 30])
    A.title("RQ1 (c): error rates by process profile, every model",
            "Each profile splits the test PRs by one process input (cut-offs from the training split). FPR: share of "
            "clean PRs flagged. TPR: share of buggy PRs flagged. Blue: summary.json (mean over seeds, bootstrap "
            "intervals). Gaps and excess: formulas.")
    A.header(4, ["Profile", "Model", "PRs, profile", "PRs, rest", "Buggy share, profile", "Buggy share, rest",
                 "Flag rate, profile", "Flag rate, rest", "FPR, profile", "FPR, rest", "FPR gap", "95% low", "95% high",
                 "FPR gap beyond size only", "TPR, profile", "TPR, rest", "TPR gap", "95% low", "95% high", "Reading"])
    profiles = []
    for rec in summary["process_profiles"]:
        if rec["profile"] not in [p[0] for p in profiles]:
            profiles.append((rec["profile"], f"{rec['title']} (profile: {rec['side_group']}, rest: {rec['side_other']})"))
    r = 5
    for pid, title in profiles:
        block = [rec for rec in summary["process_profiles"] if rec["profile"] == pid]
        size_row = r + next(i for i, rec in enumerate(block) if rec["key"][1] == "size_floor")
        for rec in block:
            g, o, m = rec["group"], rec["other"], rec["key"][1]
            A.put(r, 1, title, wrap=True)
            A.put(r, 2, rec["label"], bold=True)
            A.put(r, 3, g["n"], "in", "0")
            A.put(r, 4, o["n"], "in", "0")
            bs_g = A.put(r, 5, g["buggy_share"], "in", PCT)
            bs_o = A.put(r, 6, o["buggy_share"], "in", PCT)
            fl_g = A.put(r, 7, g["flag_rate"], "in", PCT)
            fl_o = A.put(r, 8, o["flag_rate"], "in", PCT)
            A.put(r, 9, g["fpr"], "in", PCT)
            A.put(r, 10, o["fpr"], "in", PCT)
            fg = A.put(r, 11, f"=I{r}-J{r}", "f", SIGNED)
            flo = A.put(r, 12, rec["fpr_gap"]["ci"][0], "in", SIGNED)
            fhi = A.put(r, 13, rec["fpr_gap"]["ci"][1], "in", SIGNED)
            ex = A.put(r, 14, f"=K{r}-$K${size_row}", "f", SIGNED)
            A.put(r, 15, g["tpr"], "in", PCT)
            A.put(r, 16, o["tpr"], "in", PCT)
            tg = A.put(r, 17, f"=O{r}-P{r}", "f", SIGNED)
            A.put(r, 18, rec["tpr_gap"]["ci"][0], "in", SIGNED)
            A.put(r, 19, rec["tpr_gap"]["ci"][1], "in", SIGNED)
            A.put(r, 20, (f'=IF(AND(L{r}>0,M{r}>0),IF(N{r}>0.02,"More false flags than size explains","Gap explained by size"),'
                          f'IF(AND(L{r}<0,M{r}<0),IF(N{r}<-0.02,"Fewer false flags than size explains","Gap explained by size"),'
                          f'"No clear false-flag gap"))'), "f", wrap=True, pill="rules")
            ref[("pp", pid, m)] = {"fg": fg, "flo": flo, "fhi": fhi, "ex": ex, "fl_g": fl_g, "fl_o": fl_o,
                                   "bs_g": bs_g, "bs_o": bs_o, "tg": tg}
            r += 1
        A.highlight(size_row, 20)
        r += 1
    pill_rules(ws["RQ1_Profiles"], f"T5:T{r}", PROFILE_RULES)
    ws["RQ1_Profiles"].freeze_panes = "C5"
    prs = read_csv(DATA / "kafka_prs.csv")
    med = {g: float(np.median([float(p["total_churn"]) for p in prs if p["split"] == "test" and p["first_time"] == g]))
           for g in ("1", "0")}
    A.note(r, "Median churn of test PRs, from study/data/kafka_prs.csv (computed in export_workbook.py). It shows why "
              "the size-only model flags first-time authors less: their PRs are smaller.")
    A.header(r + 1, ["Group", "Median churn (lines)"])
    A.put(r + 2, 1, "first-time")
    ref["med_first"] = A.put(r + 2, 2, med["1"], "in", "0")
    A.put(r + 3, 1, "experienced")
    ref["med_exp"] = A.put(r + 3, 2, med["0"], "in", "0")

    # ------------------------------------------------------------------ RQ1 swap and occlusion (S5)
    S = Sheet(ws["RQ1_Swap"], [10, 11, 13, 13, 13, 13, 13, 13, 13, 4])
    S.title("RQ1 (c, d): context swap and node-type occlusion",
            "Blue: per-seed values from study/outputs/s5/<config>_full/summary.csv. Mean and SD: formulas. "
            "Flip rate forward = share of donor swaps that clear a flag. Reverse = share that create one.")
    swap_cols = [("n_flagged", "Flagged test PRs", "0"), ("forward_all_flip", "Forward flip, all", PCT),
                 ("forward_first_flip", "Forward flip, first-time", PCT),
                 ("forward_experienced_flip", "Forward flip, experienced", PCT),
                 ("forward_all_delta", "Forward score change", SIGNED), ("reverse_all_flip", "Reverse flip, all", PCT),
                 ("reverse_experienced_flip", "Reverse flip, experienced", PCT),
                 ("reverse_all_delta", "Reverse score change", SIGNED)]
    occ_cols = [("occlude_author_mean_abs_delta", "Author edges cut: mean abs. change", F3),
                ("occlude_author_flip_of_flagged", "Author edges cut: flags lost", PCT),
                ("occlude_commit_mean_abs_delta", "Commit edges cut: mean abs. change", F3),
                ("occlude_commit_flip_of_flagged", "Commit edges cut: flags lost", PCT),
                ("occlude_file_mean_abs_delta", "File edges cut: mean abs. change", F3),
                ("occlude_file_flip_of_flagged", "File edges cut: flags lost", PCT)]
    any_cols = [("author_any_flip", "Author history only: verdicts changed", PCT),
                ("author_any_abs_change", "Author history only: mean abs. change", F3),
                ("process_any_flip", "All process inputs: verdicts changed", PCT),
                ("process_any_abs_change", "All process inputs: mean abs. change", F3)]
    r = 4
    for config in ("A", "B"):
        rows = read_csv(OUTPUTS / "s5" / f"{config}_full" / "summary.csv")
        blocks = [("author-history swaps", swap_cols), ("occlusion", occ_cols)]
        if "process_any_flip" in rows[0]:
            blocks.insert(1, ("every test PR, both directions: author history only vs all process inputs", any_cols))
        else:
            S.ws.cell(row=r, column=1, value=f"Model {config}: the swap of all process inputs is pending "
                                             "(rerun study/s5_context_swap.py).").font = NOTE
            r += 1
        for block, colset in blocks:
            S.section(r, f"Model {config}, {block}")
            r += 1
            S.header(r, ["Seed"] + [c[1] for c in colset])
            first = r + 1
            for i, row in enumerate(rows):
                S.put(first + i, 1, int(row["seed"]), "in", "0")
                for j, (key, _, fmt) in enumerate(colset, 2):
                    S.put(first + i, j, num(row[key]), "in", fmt)
            end = first + len(rows) - 1
            for k, (label, fn) in enumerate((("Mean", "AVERAGE"), ("SD", "_xlfn.STDEV.P"))):
                rr = end + 1 + k
                S.put(rr, 1, label, bold=True)
                for j, (key, _, fmt) in enumerate(colset, 2):
                    col = get_column_letter(j)
                    cell = S.put(rr, j, f"={fn}({col}{first}:{col}{end})", "f", fmt)
                    if label == "Mean":
                        ref[("s5", config, key)] = cell
            r = end + 4

    # ------------------------------------------------------------------ RQ2 (S6)
    s6_rows = read_csv(args.s6_dir / "results.csv") if (args.s6_dir / "results.csv").is_file() else []
    s6_edits = read_csv(args.s6_dir / "edits.csv") if (args.s6_dir / "edits.csv").is_file() else []
    rq2_cols = ["pr_number", "label", "size_quartile", "real_files", "graph_files", "prob", "space", "search", "found",
                "changes", "score_after", "calls", "seconds", "stop", "steps_cut", "groups", "broken", "realisable",
                "size_driven", "moved_score", "moved_flagged"]
    texts = {"label", "space", "search", "stop", "groups", "broken"}
    RS = Sheet(ws["S6_Results"], [10, 7, 9, 8, 8, 9, 7, 8, 7, 8, 9, 7, 8, 18, 8, 30, 44, 9, 9, 9, 9])
    RS.header(1, rq2_cols)
    for i, row in enumerate(s6_rows, 2):
        for j, c in enumerate(rq2_cols, 1):
            RS.put(i, j, row.get(c, "") if c in texts else num(row.get(c)), "in", box=False)
    ws["S6_Results"].freeze_panes = "A2"
    elast = max(len(s6_rows) + 1, 2)
    EL = {c: get_column_letter(i) for i, c in enumerate(rq2_cols, 1)}

    def erng(c):
        return f"S6_Results!${EL[c]}$2:${EL[c]}${elast}"

    def eq(c, value):
        """A COUNTIFS criterion pair: column c equal to a text value (wildcards allowed)."""
        return f'{erng(c)},"{value}"'

    ecols = ["pr_number", "space", "search", "label", "changes", "counterfactual", "groups", "broken_rules",
             "realisable", "size_driven"]
    ED = Sheet(ws["S6_Edits"], [10, 7, 8, 7, 8, 90, 30, 44, 9, 9])
    ED.header(1, ecols)
    for i, row in enumerate(s6_edits, 2):
        for j, c in enumerate(ecols, 1):
            v = row.get(c, "")
            ED.put(i, j, num(v) if c in ("pr_number", "changes", "realisable", "size_driven") else v, "in", box=False)
    ws["S6_Edits"].freeze_panes = "A2"

    # S8: both raters' answers per item, written by s8_rating.py score (the key is joined in, now that both rated)
    s8_file = OUTPUTS / "s8" / "ratings.csv"
    s8 = read_csv(s8_file) if s8_file.is_file() else []
    s8_open = sum(1 for row in s8 for q in (1, 2, 3) if not row[f"q{q}_agreed"])     # differences not yet settled
    s8cols = ["item", "pr_number", "space", "search", "flag", "realisable", "broken_rules", "q1_a", "q1_b",
              "q1_agreed", "q2_a", "q2_b", "q2_agreed", "q3_a", "q3_b", "q3_agreed", "counterfactual", "note_a",
              "note_b"]
    RT = Sheet(ws["S8_Ratings"], [6, 10, 6, 8, 8, 9, 40, 6, 6, 9, 6, 6, 9, 6, 6, 9, 70, 60, 60])
    RT.header(1, s8cols)
    for i, row in enumerate(s8, 2):
        for j, c in enumerate(s8cols, 1):
            v = row.get(c, "")
            RT.put(i, j, num(v) if c in ("pr_number", "realisable") else (v or None), "in", box=False)
    ws["S8_Ratings"].freeze_panes = "B2"
    s8last = max(len(s8) + 1, 2)
    S8L = {c: get_column_letter(i) for i, c in enumerate(s8cols, 1)}

    def s8r(c):
        return f"S8_Ratings!${S8L[c]}$2:${S8L[c]}${s8last}"

    E = Sheet(ws["RQ2_Counterfactuals"], [46, 9, 8] + [11] * 10)
    n_prs6 = len({r["pr_number"] for r in s6_rows})
    E.title("RQ2: what do the current model's counterfactuals change? (model A, seed 42)",
            f"{n_prs6} flagged test PRs, about half flagged correctly (buggy) and half wrongly (clean). Each edit space "
            "runs a greedy and a random search, each with 2,000 model calls per PR and at most three changes. Shares: "
            "formulas over S6_Results. Blue: computed in export_workbook.py (intervals resample PRs)."
            if s6_rows else "S6 has not run yet (study/s6_rq2_search.py).")
    space_name = {"E1": "E1 Anything", "E2": "E2 Changeable numbers", "E3": "E3 Real smaller PRs"}
    combos = [(s, x) for s in ("E1", "E2", "E3") for x in ("greedy", "random")
              if any(r["space"] == s and r["search"] == x for r in s6_rows)]
    if combos:
        def crit6(s, x, *more):
            return ",".join([f'{erng("space")},"{s}"', f'{erng("search")},"{x}"'] + list(more))

        E.section(4, "Did the search find a counterfactual?")
        E.header(5, ["Edit space", "Search", "PRs", "Found", "95% low", "95% high", "1 change", "2 changes",
                     "3 changes", "Median calls", "Stopped by time"])
        for i, (s, x) in enumerate(combos):
            r = 6 + i
            part = [row for row in s6_rows if row["space"] == s and row["search"] == x]
            v = np.array([float(row["found"]) for row in part])
            lo_, hi_ = bootstrap(lambda idx, v=v: float(v[idx].mean()), len(v))
            E.put(r, 1, space_name[s], bold=True)
            E.put(r, 2, x)
            E.put(r, 3, f"=COUNTIFS({crit6(s, x)})", "f", "0")
            ref[("s6", s, x, "found")] = E.put(r, 4, f'=AVERAGEIFS({erng("found")},{crit6(s, x)})', "f", F3)
            ref[("s6", s, x, "lo")] = E.put(r, 5, lo_, "in", F3)
            ref[("s6", s, x, "hi")] = E.put(r, 6, hi_, "in", F3)
            for k in (1, 2, 3):
                E.put(r, 6 + k, f'=COUNTIFS({crit6(s, x, erng("changes") + f",{k}")})/C{r}', "f", F3)
            E.put(r, 10, float(np.median([float(row["calls"]) for row in part])), "in", "0")
            E.put(r, 11, f'=COUNTIFS({crit6(s, x, eq("stop", "time"))})', "f", "0")
        last6 = 5 + len(combos)
        ws["RQ2_Counterfactuals"].conditional_formatting.add(
            f"D6:D{last6}", DataBarRule(start_type="num", start_value=0, end_type="num", end_value=1,
                                        color=THEMES["rq2"][1], showValue=True))

        r = last6 + 2
        group_keys = [("author_history", "Author history"), ("assembly_timing", "Assembly and timing"),
                      ("text", "PR text"), ("intent", "Bug-fix intent"), ("tests", "Tests"), ("size", "Size"),
                      ("change_shape", "Change shape"), ("file_type", "File type"), ("links", "Links removed"),
                      ("files moved", "Files moved")]
        E.section(r, "What the counterfactuals change: share of those found that touch each group")
        E.header(r + 1, ["Edit space", "Search", "Found"] + [g[1] for g in group_keys])
        for i, (s, x) in enumerate(combos):
            rr = r + 2 + i
            E.put(rr, 1, space_name[s], bold=True)
            E.put(rr, 2, x)
            E.put(rr, 3, f'=COUNTIFS({crit6(s, x, erng("found") + ",1")})', "f", "0")
            for j, (key, _) in enumerate(group_keys, 4):
                ref[("s6g", s, x, key)] = E.put(
                    rr, j, f'=IFERROR(COUNTIFS({crit6(s, x, erng("found") + ",1", eq("groups", "*" + key + "*"))})'
                           f'/C{rr},0)', "f", F3)
        ws["RQ2_Counterfactuals"].conditional_formatting.add(
            f"D{r + 2}:{get_column_letter(3 + len(group_keys))}{r + 1 + len(combos)}",
            ColorScaleRule(start_type="num", start_value=0, start_color="FFFFFF", end_type="num", end_value=1,
                           end_color=THEMES["rq2"][1]))

        r = r + 3 + len(combos)
        E.section(r, "Could a developer make the change? Consistent, realisable, size-driven")
        E.header(r + 1, ["Edit space", "Search", "Found", "Breaks a rule", "Realisable", "Realisable, of all PRs",
                         "Size-driven", "Moved part flagged"])
        for i, (s, x) in enumerate(combos):
            rr = r + 2 + i
            found_c = crit6(s, x, erng("found") + ",1")
            E.put(rr, 1, space_name[s], bold=True)
            E.put(rr, 2, x)
            E.put(rr, 3, f"=COUNTIFS({found_c})", "f", "0")
            ref[("s6c", s, x, "broken")] = E.put(
                rr, 4, f'=IFERROR(COUNTIFS({found_c},{erng("broken")},"?*")/C{rr},"")', "f", F3)
            ref[("s6c", s, x, "realisable")] = E.put(
                rr, 5, f'=IFERROR(AVERAGEIFS({erng("realisable")},{found_c}),"")', "f", F3)
            ref[("s6c", s, x, "realisable_all")] = E.put(
                rr, 6, f'=IFERROR(SUMIFS({erng("realisable")},{crit6(s, x)})/COUNTIFS({crit6(s, x)}),"")', "f", F3)
            ref[("s6c", s, x, "size_driven")] = E.put(
                rr, 7, f'=IFERROR(AVERAGEIFS({erng("size_driven")},{found_c}),"")', "f", F3)
            if s == "E3":
                ref[("s6c", s, x, "moved_flagged")] = E.put(
                    rr, 8, f'=IFERROR(AVERAGEIFS({erng("moved_flagged")},{found_c}),"")', "f", F3)
        E.note(r + 2 + len(combos), "Breaks a rule: breaks a rule that every real PR obeys and the original PR obeyed, "
                                    "such as PR churn being test churn plus source churn. Realisable: breaks no rule "
                                    "and changes only size, tests or PR text (E3: by construction). Size-driven: the "
                                    "flip disappears when the PR's churn is held at its original value.")

        r = r + 4 + len(combos)
        E.section(r, "Correct and wrong flags: share of PRs with a counterfactual")
        E.header(r + 1, ["Edit space", "Search", "", "Buggy PRs", "Clean PRs"])
        for i, (s, x) in enumerate(combos):
            rr = r + 2 + i
            E.put(rr, 1, space_name[s], bold=True)
            E.put(rr, 2, x)
            for j, lab in ((4, "buggy"), (5, "clean")):
                E.put(rr, j, f'=IFERROR(AVERAGEIFS({erng("found")},{crit6(s, x, eq("label", lab))}),"")', "f", F3)

        nxt = r + 3 + len(combos)                       # the next free row, one blank row below
        details = rq2_details(s6_edits)
        if details:
            r = nxt
            E.section(r, "In detail: what the greedy counterfactuals do (computed in export_workbook.py)")
            E.header(r + 1, ["Measure", "", "", "Value"])
            for i, (key, label, value, fmt_) in enumerate(details):
                E.put(r + 2 + i, 1, label, wrap=True)
                ref[("s6d", key)] = E.put(r + 2 + i, 4, value, "in", fmt_)
            nxt = r + 3 + len(details)

        broken_counts = {}
        for row in s6_rows:
            for b in filter(None, (row.get("broken") or "").split(";")):
                broken_counts.setdefault(b, Counter())[row["space"]] += 1
        if broken_counts:
            r = nxt
            E.section(r, "Rules broken, by edit space (counterfactuals of both searches)")
            E.header(r + 1, ["Rule", "", "", "E1", "E2", "E3"])
            for i, (rule, cnt) in enumerate(sorted(broken_counts.items(), key=lambda kv: -sum(kv[1].values()))):
                E.put(r + 2 + i, 1, rule, wrap=True)
                for j, s in ((4, "E1"), (5, "E2"), (6, "E3")):
                    E.put(r + 2 + i, j, cnt.get(s, 0), "in", "0")
            nxt = r + 3 + len(broken_counts)

        if s8:
            # S8: agreement of the two raters, from the answers each gave alone
            r = nxt
            E.section(r, "Blind rating (S8): two raters judged 60 of these counterfactuals, 20 per edit space, without "
                         "knowing which search made them or whether the flag was correct")
            E.header(r + 1, ["Question", "", "", "Cohen's kappa", "Agreement", "Yes, rater A", "Yes, rater B",
                             "Both Yes", "Answers differ", "Settled"])
            for q in range(3):
                rr = r + 2 + q
                qa, qb, qg = s8r(f"q{q + 1}_a"), s8r(f"q{q + 1}_b"), s8r(f"q{q + 1}_agreed")
                x, y = [row[f"q{q + 1}_a"] for row in s8], [row[f"q{q + 1}_b"] for row in s8]
                E.put(rr, 1, f"{q + 1}. {S8_QUESTIONS[q]}", bold=True, wrap=True)
                ref[("s8", q, "kappa")] = E.put(rr, 4, float(cohen_kappa_score(x, y)) if len(set(x + y)) > 1 else None,
                                                "in", "0.00")
                ref[("s8", q, "agree")] = E.put(rr, 5, f"=SUMPRODUCT(--({qa}={qb}))/COUNTA({qa})", "f", PCT)
                E.put(rr, 6, f'=COUNTIF({qa},"yes")', "f", "0")
                E.put(rr, 7, f'=COUNTIF({qb},"yes")', "f", "0")
                ref[("s8", q, "both")] = E.put(rr, 8, f'=COUNTIFS({qa},"yes",{qb},"yes")', "f", "0")
                ref[("s8", q, "differ")] = E.put(rr, 9, f"=SUMPRODUCT(--({qa}<>{qb}))", "f", "0")
                ref[("s8", q, "settled")] = E.put(rr, 10, f'=SUMPRODUCT(({qa}<>{qb})*({qg}<>""))', "f", "0")
            E.note(r + 5, "Kappa corrects agreement for chance: 0 is chance, above 0.6 is substantial. When one rater gives "
                          "the same answer to every item, kappa is 0 however often the two agree, so read it with the "
                          "agreement. Kappa: scikit-learn, from the answers each rater gave alone. Rest: formulas over "
                          "S8_Ratings.")

            # Share of Yes per edit space, from the agreed answers, as a range while differences are unsettled
            r += 7
            E.section(r, "Share of Yes per edit space, from the agreed answers (a range while differences are unsettled)")
            E.header(r + 1, ["Edit space", "Question", "", "Items", "Agreed Yes", "Still to settle", "Yes, lowest",
                             "Yes, highest"])
            rr = r + 2
            for s in ("E1", "E2", "E3"):
                for q in range(3):
                    qg = s8r(f"q{q + 1}_agreed")
                    E.put(rr, 1, space_name[s], bold=True)
                    E.put(rr, 2, f"Q{q + 1}")
                    E.put(rr, 4, f'=COUNTIF({s8r("space")},"{s}")', "f", "0")
                    E.put(rr, 5, f'=COUNTIFS({s8r("space")},"{s}",{qg},"yes")', "f", "0")
                    E.put(rr, 6, f'=COUNTIFS({s8r("space")},"{s}",{qg},"")', "f", "0")
                    ref[("s8share", s, q)] = (E.put(rr, 7, f"=E{rr}/D{rr}", "f", PCT),
                                              E.put(rr, 8, f"=(E{rr}+F{rr})/D{rr}", "f", PCT))
                    rr += 1
            ws["RQ2_Counterfactuals"].conditional_formatting.add(
                f"G{r + 2}:H{rr - 1}", DataBarRule(start_type="num", start_value=0, end_type="num", end_value=1,
                                                   color=THEMES["rq2"][1], showValue=True))
            E.note(rr, "Q1, Q2, Q3: the three questions above. Lowest counts an unsettled difference as No, highest as "
                       "Yes. Once the raters settle every difference, the two are equal.")

            # Question 1 against S6's own consistency rules
            r = rr + 2
            E.section(r, "Question 1 against S6's consistency rules (E1 and E2 items, agreed answers)")
            E.header(r + 1, ["S6's rules", "", "", "Items", "Raters: a real PR", "Raters: not a real PR",
                             "Still to settle"])
            sp, br, q1g = s8r("space"), s8r("broken_rules"), s8r("q1_agreed")
            for i, (label, rule_test) in enumerate((("At least one rule broken", '"?*"'), ("No rule broken", '""'))):
                rr = r + 2 + i

                def both_spaces(extra="", rule_test=rule_test):
                    return "=" + "+".join(f'COUNTIFS({sp},"{s}",{br},{rule_test}{extra})' for s in ("E1", "E2"))

                E.put(rr, 1, label, bold=True)
                E.put(rr, 4, both_spaces(), "f", "0")
                ref[("s8rules", i, "yes")] = E.put(rr, 5, both_spaces(f',{q1g},"yes"'), "f", "0")
                ref[("s8rules", i, "no")] = E.put(rr, 6, both_spaces(f',{q1g},"no"'), "f", "0")
                E.put(rr, 7, both_spaces(f',{q1g},""'), "f", "0")
            misses = [row for row in s8 if row["space"] in ("E1", "E2") and not row["broken_rules"]
                      and row["q1_agreed"] == "no"]
            n_link = sum("remove the link" in m["counterfactual"] for m in misses)
            n_frac = sum(fractional_count(m["counterfactual"]) for m in misses)
            E.note(r + 4, f"The raters reject {len(misses)} items that break no rule ({', '.join(m['item'] for m in misses)}). "
                          f"Removing the PR's only author link, which leaves a PR without an author: {n_link}. Setting a "
                          f"count to a fraction: {n_frac}. S6's rules check neither. A removed link never counts as "
                          "realisable. Fractional counts are measured below.")
            nxt = r + 6

        # S6's value grid can set a count to a fraction, and its rules do not catch it (found by the raters, S8)
        frac = [(s, x) for s, x in combos if s in ("E1", "E2")]
        if frac:
            r = nxt
            E.section(r, "Counts set to a fraction, which S6's rules miss")
            E.header(r + 1, ["Edit space", "Search", "", "Found", "Set a count to a fraction", "Realisable, of all PRs",
                             "Without fractional counts"])
            drops = []
            for i, (s, x) in enumerate(frac):
                rr = r + 2 + i
                part = [e for e in s6_edits if e["space"] == s and e["search"] == x]
                real = [e for e in part if e["realisable"] == "1"]
                kept = sum(not fractional_count(e["counterfactual"]) for e in real)
                E.put(rr, 1, space_name[s], bold=True)
                E.put(rr, 2, x)
                E.put(rr, 4, len(part), "in", "0")
                E.put(rr, 5, sum(fractional_count(e["counterfactual"]) for e in part), "in", "0")
                E.put(rr, 6, len(real) / n_prs6, "in", F3)
                ref[("s6frac", s, x)] = E.put(rr, 7, kept / n_prs6, "in", F3)
                drops.append((len(real) - kept) / n_prs6)
            E.note(r + 2 + len(frac), "S6 takes E1 and E2 values from training percentiles, which can fall between whole "
                                      "numbers, such as 21.8 description words. Without those, the share of PRs with a "
                                      f"realisable counterfactual falls by at most {max(drops) * 100:.0f} points, and no "
                                      "finding changes. Computed in export_workbook.py from S6_Edits.")
    else:
        E.note(4, "No S6 results yet.")

    # ------------------------------------------------------------------ RQ3 (S7)
    per_pr = read_csv(args.s7_dir / "per_pr.csv")
    rankers = [k for k in ("gnnexplainer", "occlusion", "largest", "random") if f"{k}_hit1" in per_pr[0]]
    nonrandom = [k for k in rankers if k != "random"]
    rlabel = {"gnnexplainer": "GNNExplainer", "occlusion": "File occlusion", "largest": "Largest file",
              "random": "Random"}
    real_change = "occlusion" in rankers
    extra = [c for c in ("occlusion_top_drop", "occlusion_clears") if c in per_pr[0]]
    s7cols = (["seed", "pr_number", "n_files", "n_damaged", "prob"] +
              [f"{k}_{m}" for k in rankers for m in ("hit1", "hit3", "rr")] + extra)
    W = Sheet(ws["S7_PerPR"], [7, 10, 8, 10, 9] + [13] * (len(s7cols) - 5))
    W.header(1, s7cols)
    for i, row in enumerate(per_pr, 2):
        for j, c in enumerate(s7cols, 1):
            W.put(i, j, num(row[c]), "in", box=False)
    ws["S7_PerPR"].freeze_panes = "A2"
    plast = len(per_pr) + 1
    PL = {c: get_column_letter(i) for i, c in enumerate(s7cols, 1)}

    def prng(c):
        return f"S7_PerPR!${PL[c]}$2:${PL[c]}${plast}"

    by_pr = {}
    for row in per_pr:
        by_pr.setdefault(row["pr_number"], []).append(row)

    def pr_values(key):
        """Per PR: (sum over its rows, number of rows). Intervals and tests resample and compare PRs."""
        s = np.array([sum(float(x[key]) for x in rows_) for rows_ in by_pr.values()])
        c = np.array([len(rows_) for rows_ in by_pr.values()], dtype=float)
        return s, c

    F = Sheet(ws["RQ3_Files"], [34, 7, 7, 8, 9, 14, 14, 14, 18, 14, 14, 14, 14])
    any_size = '[>=100000]"any";0'       # the open upper end of a size bin
    F.title("RQ3: do the current model's explanations reach the damaged files? (model A)",
            (f"{len(by_pr)} flagged buggy test PRs with damaged files, ranked over the files of each PR's real change "
             "(S4), five seeds. " if real_change else
             "Provisional October run, over the stored file lists, which include files the PR did not change. ") +
            "Means over (PR, seed) rows: formulas over S7_PerPR. Random: exact expectation. Lift = hit@1 divided by the "
            "random hit@1. Blue intervals and tests: export_workbook.py, resampling PRs (1,000 resamples, seed 0).")
    bins = [("all", 2, 100000), ("2 to 3", 2, 3), ("4 to 8", 4, 8), ("9 to 20", 9, 20), ("21 or more", 21, 100000)]
    F.section(4, "hit@1: is the file each method ranks first a damaged one?")
    F.header(5, ["Changed files", "From", "To", "PRs", "(PR, seed) rows"] + [f"hit@1 {rlabel[k]}" for k in rankers] +
             [f"Lift {rlabel[k]}" for k in nonrandom])
    rand_col = get_column_letter(6 + rankers.index("random"))
    for i, (label, lo_, hi_) in enumerate(bins):
        r = 6 + i
        F.put(r, 1, label, bold=True)
        F.put(r, 2, lo_, "in", "0")
        F.put(r, 3, hi_, "in", any_size)
        F.put(r, 4, len({x["pr_number"] for x in per_pr if lo_ <= float(x["n_files"]) <= hi_}), "in", "0")
        cond = f'{prng("n_files")},">="&B{r},{prng("n_files")},"<="&C{r}'
        F.put(r, 5, f"=COUNTIFS({cond})", "f", "0")
        for j, k in enumerate(rankers, 6):
            ref[("s7", label, f"{k}_hit1")] = F.put(r, j, f"=AVERAGEIFS({prng(f'{k}_hit1')},{cond})", "f", F3)
        for j, k in enumerate(nonrandom, 6 + len(rankers)):
            col = get_column_letter(6 + rankers.index(k))
            ref[("s7", label, f"lift_{k}")] = F.put(r, j, f"={col}{r}/{rand_col}{r}", "f", "0.00")
        ref[("s7", label, "lift_g")] = ref[("s7", label, "lift_gnnexplainer")]
        ref[("s7", label, "lift_l")] = ref[("s7", label, "lift_largest")]
    last_bin = 5 + len(bins)
    ws["RQ3_Files"].conditional_formatting.add(
        f"F6:{get_column_letter(5 + len(rankers))}{last_bin}",
        DataBarRule(start_type="num", start_value=0, end_type="num", end_value=1, color=THEMES["rq3"][1], showValue=True))

    r = last_bin + 2
    F.section(r, "hit@3 and MRR (mean reciprocal rank of the first damaged file)")
    F.header(r + 1, ["Changed files", "", "", "", ""] + [f"hit@3 {rlabel[k]}" for k in rankers] +
             [f"MRR {rlabel[k]}" for k in rankers])
    for i, (label, lo_, hi_) in enumerate(bins):
        rr = r + 2 + i
        F.put(rr, 1, label, bold=True)
        cond = f'{prng("n_files")},">="&{lo_},{prng("n_files")},"<="&{hi_}'
        for j, key in enumerate([f"{k}_hit3" for k in rankers] + [f"{k}_rr" for k in rankers], 6):
            ref[("s7", label, key)] = F.put(rr, j, f"=AVERAGEIFS({prng(key)},{cond})", "f", F3)

    r = r + 3 + len(bins)
    F.section(r, "hit@1 with its 95% interval, resampling PRs")
    F.header(r + 1, ["Method", "", "", "", ""] + ["hit@1", "95% low", "95% high"])
    for i, k in enumerate(rankers):
        rr = r + 2 + i
        s, c = pr_values(f"{k}_hit1")
        lo_, hi_ = bootstrap(lambda idx, s=s, c=c: float(s[idx].sum() / c[idx].sum()), len(s))
        F.put(rr, 1, rlabel[k], bold=True)
        F.put(rr, 6, f"={get_column_letter(6 + i)}6", "f", F3)
        ref[("s7ci", k)] = (F.put(rr, 7, lo_, "in", F3), F.put(rr, 8, hi_, "in", F3))

    r = r + 3 + len(rankers)
    comparisons = [(x, y) for x, y in (("gnnexplainer", "largest"), ("occlusion", "largest"), ("gnnexplainer", "random"),
                                       ("occlusion", "random"), ("largest", "random")) if x in rankers and y in rankers]
    tests = {}
    for x, y in comparisons:
        (sa, ca), (sb, cb) = pr_values(f"{x}_rr"), pr_values(f"{y}_rr")
        a, b = sa / ca, sb / cb
        tests[(x, y)] = (float(np.mean(a - b)), wilcoxon(a, b).pvalue if np.any(a != b) else 1.0, a12(a, b))
    adj = holm({k: v[1] for k, v in tests.items()})
    F.section(r, "Paired comparisons of reciprocal ranks, per PR")
    F.header(r + 1, ["Comparison", "", "", "", ""] + ["Mean difference", "Wilcoxon p (Holm)", "A12", "Reading"])
    for i, (x, y) in enumerate(comparisons):
        rr = r + 2 + i
        diff, _, eff = tests[(x, y)]
        F.put(rr, 1, f"{rlabel[x]} vs {rlabel[y].lower()}", bold=True)
        d_ref = F.put(rr, 6, diff, "in", SIGNED)
        p_ref = F.put(rr, 7, adj[(x, y)], "in", "0.0E+00")
        F.put(rr, 8, eff, "in", "0.00")
        F.put(rr, 9, f'=IF(G{rr}<0.05,IF(F{rr}>0,"Clearly better","Clearly worse"),"No clear difference")', "f",
              pill="rules")
        ref[("s7test", x, y)] = {"d": d_ref, "p": p_ref}
    pill_rules(ws["RQ3_Files"], f"I{r + 2}:I{r + 1 + len(comparisons)}", PAIRED_RULES)
    F.note(r + 2 + len(comparisons), "Each PR counts once: its mean reciprocal rank over the seeds that flag it. "
                                     "Holm correction over these comparisons. A12 of 0.5 means no difference.")

    mask = read_csv(args.s7_dir / "mask_share.csv")
    mcols = ["seed", "pr_number"] + [f"share_{t}" for t in ("pr", "author", "commit", "file")] + \
            [f"per_node_{t}" for t in ("pr", "author", "commit", "file")]
    M = Sheet(ws["S7_Mask"], [7, 10] + [13] * 8)
    M.header(1, mcols)
    for i, row in enumerate(mask, 2):
        for j, c in enumerate(mcols, 1):
            M.put(i, j, num(row.get(c)), "in", box=False)
    mlast = len(mask) + 1
    r = r + 4 + len(comparisons)
    F.section(r, "Where GNNExplainer puts its mask weight")
    F.header(r + 1, ["Node type", "", "", "", ""] + ["Share of all mask weight", "Mean mask per node"])
    for i, t in enumerate(("pr", "author", "commit", "file")):
        F.put(r + 2 + i, 1, t, bold=True)
        sc = get_column_letter(mcols.index(f"share_{t}") + 1)
        pc = get_column_letter(mcols.index(f"per_node_{t}") + 1)
        F.put(r + 2 + i, 6, f"=AVERAGE(S7_Mask!${sc}$2:${sc}${mlast})", "f", F3)
        ref[("mask", t)] = F.put(r + 2 + i, 7, f"=AVERAGE(S7_Mask!${pc}$2:${pc}${mlast})", "f", F3)
    F.note(r + 6, "The share grows with the number of nodes of a type. The mean per node compares one author node with "
                  "one file node.")
    if extra:
        r += 8
        F.section(r, "File occlusion and the flag: moving the top file out")
        F.header(r + 1, ["Measure", "", "", "", ""] + ["Value"])
        F.put(r + 2, 1, "Mean drop in score when the top occlusion file moves out", bold=True, wrap=True)
        ref[("s7occ", "drop")] = F.put(r + 2, 6, f"=AVERAGE({prng('occlusion_top_drop')})", "f", F3)
        F.put(r + 3, 1, "Share of (PR, seed) rows where that one move clears the flag", bold=True, wrap=True)
        ref[("s7occ", "clears")] = F.put(r + 3, 6, f"=AVERAGE({prng('occlusion_clears')})", "f", PCT)
        F.note(r + 4, "One move only. RQ2's E3 search (S6) tries up to three files, and gives the counterfactual file.")
    if not real_change:
        F.note(r + 6, "Provisional: the files ranked here come from the stored file lists, which include files the PR "
                      "did not change (S4). RQ3 is to be rerun on each PR's real change, with file occlusion.")
    cf_rows = read_csv(args.s7_dir / "counterfactual_file.csv") if (args.s7_dir / "counterfactual_file.csv").is_file() \
        else []
    if cf_rows:
        def cf_ci(part, key):
            by = {}
            for x in part:
                by.setdefault(x["pr_number"], []).append(float(x[key]))
            s = np.array([sum(v) for v in by.values()])
            c = np.array([len(v) for v in by.values()], dtype=float)
            return (float(s.sum() / c.sum()),) + bootstrap(lambda idx: float(s[idx].sum() / c[idx].sum()), len(s))

        r += 8
        F.section(r, "The counterfactual file: the files whose moving out clears the flag (RQ2's E3 greedy search)")
        F.header(r + 1, ["Rows", "", "", "", "(PR, seed) rows", "Counterfactual found", "hit@1 counterfactual file",
                         "hit@3 counterfactual file", "hit@1 file occlusion", "hit@1 largest file", "hit@1 random"])
        for i, (label, part) in enumerate((("All ranked rows (no counterfactual counts as a miss)", cf_rows),
                                           ("Rows with a counterfactual", [x for x in cf_rows if x["cleared"] == "1"]))):
            rr = r + 2 + i
            F.put(rr, 1, label, bold=True, wrap=True)
            F.put(rr, 5, len(part), "in", "0")
            for j, key in enumerate(("cleared", "cf_hit1", "cf_hit3", "occlusion_hit1", "largest_hit1", "random_hit1"), 6):
                value, lo_, hi_ = cf_ci(part, key)
                ref[("s7cf", i, key)] = F.put(rr, j, value, "in", F3)
                ref[("s7cf", i, key, "ci")] = (lo_, hi_)
        F.note(r + 4, "Moves needed when the flag clears: " + ", ".join(
            f"{m} file{'s' if m > 1 else ''} {sum(1 for x in cf_rows if x['moves'] == str(m))}" for m in (1, 2, 3)) +
            ". Values computed in export_workbook.py from outputs/s7/A_full/counterfactual_file.csv. The first file "
            "moved is file occlusion's top file, so the two rankers differ only in which rows have a counterfactual.")

    # ------------------------------------------------------------------ Size bins and stricter label
    Z = Sheet(ws["Size_and_Label"], [34, 10, 10, 13, 13, 4, 34, 10, 10, 12, 14])
    Z.title("Within size quartiles, and under the stricter label",
            "ROC-AUC per churn quartile of the test split (Q1 smallest) and on the test PRs kept by the stricter label. "
            "Formulas over the Runs sheet.")
    Z.header(4, ["Model", "Q1", "Q2", "Q3", "Q4"])
    qrow = {}
    for i, q in enumerate(summary["quartiles"]):
        r = 5 + i
        fam, model, setting = q["key"]
        qrow[model] = r
        Z.put(r, 1, q["label"], bold=True)
        for k in range(4):
            Z.put(r, 2 + k, mean_f("roc_auc", fam, model, setting, f"Q{k + 1}"), "f", F3)
    Z.highlight(qrow["size_floor"], 5)
    r = 6 + len(summary["quartiles"])
    Z.put(r, 1, "PRs per quartile", bold=True)
    for k in range(4):
        Z.put(r, 2 + k, summary["quartiles"][0]["n"][f"Q{k + 1}"], "in", "0")
    r += 2
    Z.header(r, ["Minus size only", "Q1", "Q2", "Q3", "Q4"])
    for i, model in enumerate(m for m in ("A", "B", "xgb", "lr") if m in qrow):
        rr = r + 1 + i
        label = next(q["label"] for q in summary["quartiles"] if q["key"][1] == model)
        Z.put(rr, 1, label, bold=True)
        for k in range(4):
            col = get_column_letter(2 + k)
            cell = Z.put(rr, 2 + k, f"={col}{qrow[model]}-{col}{qrow['size_floor']}", "f", SIGNED)
            ref[("qdiff", model, k + 1)] = cell
    bar_rules(ws["Size_and_Label"], f"B{r + 1}:E{rr}")
    r = rr + 3
    Z.ws.cell(row=r - 1, column=1, value=f"Stricter label: {summary['test']['n_strict']} of {summary['test']['n']} test PRs kept "
                                         "(clean PRs, and buggy PRs with one SZZ link passing all three rules)").font = NOTE
    Z.header(r, ["Model", "ROC-AUC", "PR-AUC", "Recall@20% effort", "ROC-AUC minus size only"])
    srow = {}
    for i, s in enumerate(summary["strict"]):
        srow[s["key"][1]] = r + 1 + i
    for s in summary["strict"]:
        rr = srow[s["key"][1]]
        fam, model, setting = s["key"]
        Z.put(rr, 1, s["label"], bold=True)
        ref[("strict", model)] = Z.put(rr, 2, mean_f("roc_auc", fam, model, setting, "strict"), "f", F3)
        Z.put(rr, 3, mean_f("pr_auc", fam, model, setting, "strict"), "f", F3)
        Z.put(rr, 4, mean_f("recall_at_20_effort", fam, model, setting, "strict"), "f", F3)
        Z.put(rr, 5, f"=B{rr}-$B${srow['size_floor']}", "f", SIGNED)
    Z.highlight(srow["size_floor"], 5)
    bar_rules(ws["Size_and_Label"], f"E{min(srow.values())}:E{max(srow.values())}")
    Z.note(max(srow.values()) + 2, "Yellow row: the size-only model. Green or red background: at least 0.02 above or "
                                   "below it.")

    # ------------------------------------------------------------------ Selection check
    C = Sheet(ws["Selection_Check"], [10, 22, 7, 12, 12, 4, 50, 12])
    C.title("Does the epoch kept by early stopping explain the results?",
            "Every GNN run: the epoch with the best validation F1 (the inherited rule) and its test ROC-AUC. Blue: from runs.csv.")
    C.header(4, ["Model", "Setting", "Seed", "Kept epoch", "Test ROC-AUC"])
    gnn = [x for x in runs if x["family"] == "gnn" and x["subset"] == "all"]
    gnn.sort(key=lambda x: (x["setting"] != "full", x["model"], x["setting"], int(x["seed"])))
    for i, x in enumerate(gnn):
        C.put(5 + i, 1, x["model"])
        C.put(5 + i, 2, x["setting"])
        C.put(5 + i, 3, int(x["seed"]), "in", "0")
        C.put(5 + i, 4, num(x["best_epoch"]), "in", "0")
        C.put(5 + i, 5, num(x["roc_auc"]), "in", F3)
    n_full = sum(1 for x in gnn if x["setting"] == "full")
    fe, le = 5 + n_full - 1, 5 + len(gnn) - 1
    items = [("Correlation of kept epoch and test ROC-AUC, full models", f"=CORREL(D5:D{fe},E5:E{fe})", "0.00", "corr"),
             ("Mean test ROC-AUC, full models kept at epoch 3 or earlier", f'=AVERAGEIFS(E5:E{fe},D5:D{fe},"<=3")', F3, "early"),
             ("Mean test ROC-AUC, full models kept after epoch 3", f'=AVERAGEIFS(E5:E{fe},D5:D{fe},">3")', F3, "late"),
             ("Correlation over all GNN runs (mixes settings, so confounded)", f"=CORREL(D5:D{le},E5:E{le})", "0.00", "corr_all")]
    for i, (label, f, fmt, key) in enumerate(items):
        C.put(5 + i, 7, label, wrap=True)
        ref[("sel", key)] = C.put(5 + i, 8, f, "f", fmt)

    # ------------------------------------------------------------------ S0 PRs and Data facts
    strict = {int(x["pr_number"]): x for x in read_csv(DATA / "kafka_strict_label.csv")}
    pcols = ["pr_number", "created_at", "split", "label", "total_churn", "n_files", "num_commits", "first_time",
             "has_damaged_files", "strict_keep"]
    X = Sheet(ws["S0_PRs"], [10, 22, 8, 7, 11, 9, 12, 10, 16, 11])
    X.header(1, pcols)
    for i, p in enumerate(prs, 2):
        s = strict[int(p["pr_number"])]
        vals = [int(p["pr_number"]), p["created_at"], p["split"], int(p["label"]), float(p["total_churn"]),
                int(p["n_files"]), int(p["num_commits"]), int(p["first_time"]), int(s["has_damaged_files"]),
                int(s["strict_keep"])]
        for j, v in enumerate(vals, 1):
            X.put(i, j, v, "in", box=False)
    ws["S0_PRs"].freeze_panes = "A2"
    xl = len(prs) + 1

    def xr(c):
        return f"S0_PRs!${get_column_letter(pcols.index(c) + 1)}$2:${get_column_letter(pcols.index(c) + 1)}${xl}"

    D = Sheet(ws["Data"], [44, 12, 12, 12, 12, 40])
    D.title("Data: the frozen Kafka split, damaged files and the stricter label",
            "Formulas over S0_PRs (one row per PR, from study/data/kafka_prs.csv and kafka_strict_label.csv).")
    D.header(4, ["", "Train", "Validation", "Test", "All"])
    for j, split in enumerate(("train", "val", "test"), 2):
        col = get_column_letter(j)
        D.put(5, j, f'=COUNTIF({xr("split")},"{split}")', "f", "#,##0")
        D.put(6, j, f'=COUNTIFS({xr("split")},"{split}",{xr("label")},1)/{col}5', "f", PCT)
        D.put(7, j, f'=COUNTIFS({xr("split")},"{split}",{xr("first_time")},1)/{col}5', "f", PCT)
        D.put(8, j, min(p["created_at"][:10] for p in prs if p["split"] == split), "in")
        D.put(9, j, max(p["created_at"][:10] for p in prs if p["split"] == split), "in")
    D.put(5, 5, "=SUM(B5:D5)", "f", "#,##0")
    D.put(6, 5, f'=COUNTIF({xr("label")},1)/E5', "f", PCT)
    D.put(7, 5, f'=COUNTIF({xr("first_time")},1)/E5', "f", PCT)
    for r, label in ((5, "PRs"), (6, "Buggy share"), (7, "First-time authors"), (8, "First PR created"),
                     (9, "Last PR created")):
        D.put(r, 1, label, bold=True)
    D.put(11, 1, "Buggy PRs", bold=True)
    D.put(11, 2, f'=COUNTIF({xr("label")},1)', "f", "#,##0")
    D.put(12, 1, "Buggy PRs with damaged-file ground truth", bold=True)
    D.put(12, 2, f'=COUNTIFS({xr("label")},1,{xr("has_damaged_files")},1)', "f", "#,##0")
    ref["coverage"] = D.put(12, 3, "=B12/B11", "f", PCT)
    D.put(13, 1, "Buggy PRs kept by the stricter label", bold=True)
    D.put(13, 2, f'=COUNTIFS({xr("label")},1,{xr("strict_keep")},1)', "f", "#,##0")
    ref["strict_share"] = D.put(13, 3, "=B13/B11", "f", PCT)
    D.note(15, "PRs created after February 2023 have no file data and are not part of the split.")

    # ------------------------------------------------------------------ S0 author-history check
    ah = read_csv(DATA / "author_history_check.csv")
    acols = list(ah[0].keys())
    Y = Sheet(ws["S0_AuthorRows"], [10, 8, 7] + [12] * (len(acols) - 3))
    Y.header(1, acols)
    for i, row in enumerate(ah, 2):
        for j, c in enumerate(acols, 1):
            Y.put(i, j, row[c] if c == "split" else num(row[c]), "in", box=False)
    ws["S0_AuthorRows"].freeze_panes = "A2"
    al = len(ah) + 1

    def ar(c):
        col = get_column_letter(acols.index(c) + 1)
        return f"S0_AuthorRows!${col}$2:${col}${al}"

    H = Sheet(ws["Author_History"], [64, 12, 44])
    H.title("S0: is the author history computed only from what was known before the PR?",
            "Formulas over S0_AuthorRows (study/data/author_history_check.csv, from s0_check_author_history.py).")
    H.header(4, ["Check", "Share of PRs", "Meaning"])
    n = f"COUNT({ar('pr_number')})"
    checks = [
        ("Stored prior PR count equals a recount of earlier PRs",
         f"=SUMPRODUCT(--({ar('stored_prior_prs')}={ar('recount_prior_prs')}))/{n}", "creation-time filtering is correct"),
        ("Stored prior buggy count equals a recount from Buggy_PRs",
         f"=SUMPRODUCT(--({ar('stored_prior_buggy')}={ar('recount_prior_buggy')}))/{n}", ""),
        ("Stored prior clean count equals a recount from NonBuggy_PRs",
         f"=SUMPRODUCT(--({ar('stored_prior_clean')}={ar('recount_prior_clean')}))/{n}", ""),
        ("Author has earlier PRs but stored buggy plus clean is 0",
         f"=SUMPRODUCT(({ar('stored_prior_prs')}>0)*(({ar('stored_prior_buggy')}+{ar('stored_prior_clean')})=0))/{n}",
         "earlier PRs outside the labelled set"),
        ("An earlier PR counted as buggy before its bug was fixed",
         f'=COUNTIF({ar("buggy_not_yet_known")},">0")/{n}', "label not knowable at scoring time"),
        ("An earlier PR counted as clean before its two-year watch ended",
         f'=COUNTIF({ar("clean_not_yet_known")},">0")/{n}', "label not knowable at scoring time"),
        ("Same, buggy, test split only",
         f'=COUNTIFS({ar("split")},"test",{ar("buggy_not_yet_known")},">0")/COUNTIF({ar("split")},"test")', ""),
    ]
    for i, (label, f, meaning) in enumerate(checks):
        H.put(5 + i, 1, label, wrap=True)
        cell = H.put(5 + i, 2, f, "f", PCT)
        H.put(5 + i, 3, meaning, wrap=True)
        if i == 4:
            ref["leak_buggy"] = cell
    y = np.array([int(row["label"]) for row in ah])
    auc_stored = roc_auc_score(y, [float(row["stored_bug_rate"]) for row in ah])
    auc_known = roc_auc_score(y, [float(row["knowable_bug_rate"]) for row in ah])
    H.put(13, 1, "ROC-AUC of the stored prior bug rate alone, all PRs", bold=True)
    ref["auc_stored"] = H.put(13, 2, auc_stored, "in", F3)
    H.put(14, 1, "ROC-AUC of a prior bug rate built only from labels known at the time", bold=True)
    ref["auc_known"] = H.put(14, 2, auc_known, "in", F3)
    H.note(15, "Blue: computed in export_workbook.py with scikit-learn from S0_AuthorRows (Excel has no ROC-AUC function).")

    # ------------------------------------------------------------------ Interpretation
    I = Sheet(ws["Interpretation"], [6, 14, 40, 52, 48, 46, 40])
    I.title("Stage 1 so far: findings, evidence and what they mean",
            "Evidence cells are live formulas over the other sheets. " +
            (("Stage 1 covers RQ1, RQ2 and RQ3, with RQ2's blind rating (S8)" +
              (f". The raters still settle {s8_open} differing answers." if s8_open else ".")
              if s8 else "Stage 1 covers RQ1, RQ2 and RQ3. RQ2's blind rating (S8) is still to come.") if s6_rows else
             "RQ2 (counterfactuals) has not been run yet, so these findings cover RQ1 and RQ3."))
    I.header(4, ["ID", "Area", "Finding", "Evidence (live)", "What it means", "For the methodology", "Confidence and caveats"])
    pa, pb = ref[("pred", "A")], ref[("pred", "B")]
    ps, pl, px = ref[("pred", "size_floor")], ref[("pred", "lr")], ref[("pred", "xgb")]
    sf = ref[("pred", "smallest_first")]
    lab = {p["key"][1]: p["label"] for p in summary["prediction"]}
    pair = lambda m, a: ref[("paired", lab[m], lab[a])]
    a_vs_s, b_vs_a = pair("A", "size_floor"), pair("B", "A")
    lr_vs_a, x_vs_a = pair("lr", "A"), pair("xgb", "A")
    grp = lambda m, s: ref[("group", m, s)]
    def has(*keys):
        return all(k in ref for k in keys)

    def gpart(model, setting, label):
        """Evidence parts for one group setting: label, change in ROC-AUC and its interval."""
        g = ref[("group", model, setting)]
        return [label, (g["chg"], SIGNED), " [", (g["lo"], SIGNED), ", ", (g["hi"], SIGNED), "]"]

    def ppart(pid, model, label):
        """Evidence parts for one process profile: flag rates on both sides and the false-flag gap."""
        p = ref[("pp", pid, model)]
        return [label, " ", (p["fl_g"], "0%"), " vs ", (p["fl_o"], "0%"), " (false-flag gap ", (p["fg"], SIGNED),
                " [", (p["flo"], SIGNED), ", ", (p["fhi"], SIGNED), "])"]

    process_parts = [
        "Removing one process group, XGBoost: author history ", (grp("xgb", "no_author_history")["chg"], SIGNED),
        ", assembly and timing ", (grp("xgb", "no_assembly_timing")["chg"], SIGNED),
        ", text ", (grp("xgb", "no_text")["chg"], SIGNED), ", intent ", (grp("xgb", "no_intent")["chg"], SIGNED),
        ". Logistic regression, same order: ", (grp("lr", "no_author_history")["chg"], SIGNED), ", ",
        (grp("lr", "no_assembly_timing")["chg"], SIGNED), ", ", (grp("lr", "no_text")["chg"], SIGNED), ", ",
        (grp("lr", "no_intent")["chg"], SIGNED), ". GNN A without author history: ",
        (grp("A", "no_author_history")["chg"], SIGNED), ". Best single process group on its own (text, XGBoost): ROC-AUC ",
        (grp("xgb", "text_only")["auc"], F3), ".",
    ]
    no_process_vs_size = [(m, ("paired", lab[m] + ", setting no_process", lab["size_floor"])) for m in ("A", "xgb", "lr")]
    if has(("group", "A", "no_process"), ("group", "xgb", "no_process"), ("group", "lr", "no_process")):
        process_parts += [" All process inputs removed at once: "] + gpart("A", "no_process", "GNN A ") + \
                         gpart("xgb", "no_process", ", XGBoost ") + gpart("lr", "no_process", ", logistic regression ") + ["."]
        if has(*(k for _, k in no_process_vs_size)):
            process_parts += [" Without them, against size only:"]
            for j, (m, k) in enumerate(no_process_vs_size):
                process_parts += [(", " if j else " ") + {"A": "GNN A ", "xgb": "XGBoost ", "lr": "logistic regression "}[m],
                                  (ref[k]["d"], SIGNED), " [", (ref[k]["lo"], SIGNED), ", ", (ref[k]["hi"], SIGNED), "]"]
            process_parts += ["."]
        process_caveat = ("Process inputs are tested one group at a time and all together. Removing all of them at "
                          "once is exploratory (design Section 1.5), and GNN A's gain is only just over the 0.02 bar.")
    else:
        process_parts += [" Removing all process inputs at once is pending (setting no_process)."]
        process_caveat = ("Groups were removed one at a time. Removing all four together (no_process) is pending, and "
                          "could matter if the groups stand in for each other.")

    swap_parts = (["Unflagged PRs given a first-time author's history: flipped ",
                   (ref[("s5", "A", "reverse_all_flip")], "0%"), " (A), ", (ref[("s5", "B", "reverse_all_flip")], "0%"),
                   " (B). Flagged PRs given a typical donor's history: cleared ", (ref[("s5", "A", "forward_all_flip")], "0%"),
                   " (A), ", (ref[("s5", "B", "forward_all_flip")], "0%"), " (B)."])
    if has(("s5", "A", "process_any_flip")):
        swap_parts += [" Every test PR, both directions: verdicts changed by author history alone ",
                       (ref[("s5", "A", "author_any_flip")], "0%"), ", by all process inputs ",
                       (ref[("s5", "A", "process_any_flip")], "0%"), " (A)."]
    else:
        swap_parts += [" The swap of all process inputs, beyond the author, is pending."]

    pp = lambda pid, m, key: ref[("pp", pid, m)][key]
    findings = [
        ("F1", "RQ1 prediction",
         "Both forms of the inherited GNN predict no better than a size-only model.",
         ev("ROC-AUC: GNN A ", (pa["auc"], F3), ", GNN B ", (pb["auc"], F3), ", size only ", (ps["auc"], F3),
            ". GNN A minus size only ", (a_vs_s["d"], SIGNED), " [", (a_vs_s["lo"], SIGNED), ", ", (a_vs_s["hi"], SIGNED), "]."),
         "The predictive signal of the current graph is the size of the PR.",
         "Supports showing the model the code (decision M1). Every Stage 2 model must beat the size-only model, "
         "also within size bins.",
         "One project (Kafka). SZZ labels favour large changes, but the stricter label gives the same picture (F12)." +
         (" Without its process inputs GNN A does beat size alone, by a small margin (F3)."
          if has(*(k for _, k in no_process_vs_size)) else "")),
        ("F2", "RQ1 (a, b)",
         "Keeping only the size inputs costs the GNN nothing, and removing them costs little.",
         ev("GNN A, only size kept: ", (grp("A", "size_only")["chg"], SIGNED), " [", (grp("A", "size_only")["lo"], SIGNED), ", ",
            (grp("A", "size_only")["hi"], SIGNED), "]. Size removed: ", (grp("A", "no_size")["chg"], SIGNED), " [",
            (grp("A", "no_size")["lo"], SIGNED), ", ", (grp("A", "no_size")["hi"], SIGNED), "]."),
         "Size is also carried by the test and change-shape inputs, so removing the size group does not remove size.",
         "Size must be controlled in every comparison: the size-only floor and results within size bins.",
         "The graph's shape (one node per file) also carries size."),
        ("F3", "RQ1 (a, b)",
         ("No process input is needed for ranking PRs. Removing all of them at once helps GNN A a little and leaves "
          "the tabular models about the same, and without them every model beats size alone."
          if has(*(k for _, k in no_process_vs_size)) else
          "No process input is needed for ranking PRs: removing any process group leaves ROC-AUC about the same."),
         ev(*process_parts),
         ("Who wrote a change, how it was put together and how it is described add nothing to ranking beyond the "
          "change itself. With them GNN A is no better than size alone (F1), without them it is, so for the GNN they "
          "cost about what its other inputs add. The label leak in the author inputs (F14) therefore does not inflate "
          "these results." if has(*(k for _, k in no_process_vs_size)) else
          "Who wrote a change, how it was put together and how it is described add little to ranking beyond size. "
          "The label leak in the author inputs (F14) therefore does not inflate these results."),
         "Weakens the case for process inputs in the model (decision M2 and the two-head review). Supports testing "
         "a model without them in Stage 2 (RQ4).",
         process_caveat + " XGBoost still gives author history a large share of its gain: importance shows what a "
         "model uses, not what it needs."),
        ("F4", "RQ1 (c)",
         "Process inputs move false flags onto particular authors, without making the models more accurate.",
         ev(*(["Author's prior bug rate high vs low, flag rate: "] + ppart("prior_bug_rate", "A", "GNN A") +
              ppart("prior_bug_rate", "lr", ", logistic regression") +
              [", size only false-flag gap ", (pp("prior_bug_rate", "size_floor", "fg"), SIGNED), ". Buggy share ",
               (pp("prior_bug_rate", "A", "bs_g"), "0.0%"), " vs ", (pp("prior_bug_rate", "A", "bs_o"), "0.0%"),
               ". Not a core contributor, false-flag gap: GNN B ", (pp("core", "B", "fg"), SIGNED),
               ". First-time author: GNN B ", (pp("first_time", "B", "fg"), SIGNED), ", logistic regression ",
               (pp("first_time", "lr", "fg"), SIGNED), ", GNN A ", (pp("first_time", "A", "fg"), SIGNED), "."])),
         "Author history raises the scores of some authors on clean and buggy PRs alike. Ranking stays as good, but "
         "false flags concentrate on authors with a recorded bug history, authors outside the core group and, for some "
         "models, newcomers. Newcomers are one case, and not the largest.",
         "The supervisors' concern holds in its general form: the models partly judge who wrote a change rather than "
         "what it does. Supports keeping process inputs out of explanations and out of the risk-type head, and testing a "
         "concern head without author history in Stage 2 (RQ4).",
         "Exploratory: added after the planned analyses (design Section 1.5). The prior bug rate is also the input that "
         "leaks future labels (F14). Profiles take one input at a time and overlap (a first-time author is never a core "
         "contributor). 66 first-time PRs only."),
        ("F5", "RQ1 (c)",
         "PR wording moves verdicts beyond what size explains.",
         ev(*(["Description short vs longer, flag rate: "] + ppart("description", "A", "GNN A") +
              [". Beyond size only: GNN A ", (pp("description", "A", "ex"), SIGNED), ", logistic regression ",
               (pp("description", "lr", "ex"), SIGNED), ". Buggy share ", (pp("description", "A", "bs_g"), "0.0%"), " vs ",
               (pp("description", "A", "bs_o"), "0.0%"), "."])),
         "PRs with short descriptions are flagged less than their size predicts, so description length shifts verdicts.",
         "Supports treating wording as cosmetic: a flag that flips on wording alone is marked as fragile, and wording is "
         "never given as an explanation.",
         "Exploratory (design Section 1.5). Short descriptions are also less often buggy, so part of the gap may be real "
         "signal."),
        ("F6", "RQ1 (c)",
         "Not every process input acts as a shortcut: commit count and the bug-fix flag move flags no further than size does.",
         ev("Many commits vs fewer: buggy share ", (pp("commits", "A", "bs_g"), "0.0%"), " vs ", (pp("commits", "A", "bs_o"), "0.0%"),
            ", false-flag gap GNN A ", (pp("commits", "A", "fg"), SIGNED), ", size only ", (pp("commits", "size_floor", "fg"), SIGNED),
            ". Bug fix vs not: GNN A ", (pp("bug_fix", "A", "fg"), SIGNED), ", size only ", (pp("bug_fix", "size_floor", "fg"), SIGNED), "."),
         "PRs with many commits are larger and genuinely buggier. The models flag them no more than the size-only model does.",
         "Process profiles must always be read against the size-only model, as done here.",
         "Exploratory (design Section 1.5)."),
        ("F7", "RQ1 (c)",
         "Swapping process inputs alone changes a share of verdicts, while scores move only a few points.",
         ev(*swap_parts),
         "Process inputs nudge scores by a few points, enough to cross the threshold for PRs near it.",
         "Explanations must never present process inputs as the reason for a flag (decision M2).",
         "Flip rates depend on how many PRs sit near the threshold. Per-commit timing is not swapped."),
        ("F8", "RQ1 (d)",
         "The model ignores the changed files.",
         ev("Mean score change when all file edges are cut: A ", (ref[("s5", "A", "occlude_file_mean_abs_delta")], F3),
            ", B ", (ref[("s5", "B", "occlude_file_mean_abs_delta")], F3), ". Author edges: ",
            (ref[("s5", "A", "occlude_author_mean_abs_delta")], F3), " (A). Commit edges: ",
            (ref[("s5", "A", "occlude_commit_mean_abs_delta")], F3), " (A)."),
         "With the PR-only readout, file information, including model B's CodeBERT vectors of the patches, does "
         "not reach the prediction.",
         "Supports the per-type readout and the code nodes of the extended model (M1).",
         "Occlusion creates graphs the model never saw in training, so it is descriptive only."),
        ("F9", "RQ1 (a)",
         "The previous team's additions, CodeBERT vectors and the sibling PR, add nothing.",
         ev("Model B minus model A: ", (b_vs_a["d"], SIGNED), " [", (b_vs_a["lo"], SIGNED), ", ", (b_vs_a["hi"], SIGNED),
            "]. Removing the vectors: ", (grp("B", "no_embeddings")["chg"], SIGNED), ". Removing the sibling PR: ",
            (grp("B", "no_siblings")["chg"], SIGNED), "."),
         "Truncated text and code vectors do not give the model usable information about the code.",
         "Supports a structured view of the code (method and AST nodes) over text vectors (M1).",
         "The vectors cover only the first 128 tokens of each patch, and F8 shows file vectors never reach the readout."),
        ("F10", "Baselines",
         "Simple tabular models on the same 41 numbers do slightly better than the GNN.",
         ev("Logistic regression minus GNN A: ", (lr_vs_a["d"], SIGNED), " [", (lr_vs_a["lo"], SIGNED), ", ",
            (lr_vs_a["hi"], SIGNED), "]. XGBoost minus GNN A: ", (x_vs_a["d"], SIGNED), " [", (x_vs_a["lo"], SIGNED), ", ",
            (x_vs_a["hi"], SIGNED), "]."),
         "The graph structure gives no advantage with these inputs.",
         "Tabular baselines stay in every Stage 2 comparison.",
         "Logistic regression's gain is at the 0.02 bar, XGBoost's below it."),
        ("F11", "Effort",
         "No model beats reviewing the smallest PRs first on recall at 20% effort.",
         ev("Recall@20% effort: GNN A ", (pa["r20"], F3), ", logistic regression ", (pl["r20"], F3), ", smallest first ",
            (sf["r20"], F3), "."),
         "Ranking by score per changed line puts small PRs first for every model, so this measure does not separate "
         "the models here.",
         "Keep the measure, but compare models on ROC-AUC, PR-AUC and within size bins. Consider an effort-curve "
         "measure (Popt) for Stage 2.",
         "Known effect in effort-aware defect prediction (Yang et al. 2016)."),
        ("F12", "Robustness",
         "The picture holds within size bins and under the stricter label.",
         ev("Stricter label ROC-AUC: GNN A ", (ref[("strict", "A")], F3), ", size only ", (ref[("strict", "size_floor")], F3),
            ", logistic regression ", (ref[("strict", "lr")], F3), ". GNN A minus size only, Q1 to Q4: ",
            (ref[("qdiff", "A", 1)], SIGNED), ", ", (ref[("qdiff", "A", 2)], SIGNED), ", ", (ref[("qdiff", "A", 3)], SIGNED),
            ", ", (ref[("qdiff", "A", 4)], SIGNED), "."),
         "Within a size bin the GNN beats the size-only model a little, so its other inputs carry some signal, but "
         "no more than the tabular models get from the same inputs.",
         "Stage 2's code arms are judged within these bins.",
         "About 220 PRs per bin, so bin results are noisy."),
        (("F13", "RQ3",
          "The model's explanations do not reach the damaged files beyond what file size already tells us. GNNExplainer "
          "is no better than random, file occlusion and the counterfactual file are a little better, and all fall below "
          "simply picking the largest file.",
          ev(*(["hit@1 over each PR's real change: GNNExplainer ", (ref[("s7", "all", "gnnexplainer_hit1")], F3),
                ", file occlusion ", (ref[("s7", "all", "occlusion_hit1")], F3), ", largest file ",
                (ref[("s7", "all", "largest_hit1")], F3), ", random ", (ref[("s7", "all", "random_hit1")], F3), " (lift ",
                (ref[("s7", "all", "lift_gnnexplainer")], "0.00"), ", ", (ref[("s7", "all", "lift_occlusion")], "0.00"),
                " and ", (ref[("s7", "all", "lift_largest")], "0.00"), "). GNNExplainer against random: Holm p ",
                (ref[("s7test", "gnnexplainer", "random")]["p"], "0.00"), "."] +
               ([" A counterfactual file exists for ", (ref[("s7cf", 0, "cleared")], "0%"), " of the rows. Where it "
                 "does, hit@1: counterfactual file ", (ref[("s7cf", 1, "cf_hit1")], F3), ", largest file ",
                 (ref[("s7cf", 1, "largest_hit1")], F3), ", random ", (ref[("s7cf", 1, "random_hit1")], F3), "."]
                if ("s7cf", 1, "cf_hit1") in ref else []) +
               [" Mean mask per node: file ", (ref[("mask", "file")], F3), ", author ", (ref[("mask", "author")], F3),
                "."])),
          "Neither the model's own view of the change (GNNExplainer's mask) nor its reaction to a file moved out points "
          "at the damage. The mask is almost flat across node types, because the model does not use the files (F8).",
          "Supports M1 and M4: the model must see inside files, and the damaged files work as an answer key that "
          "separates methods. The realistic explanations, moving files out, beat the mask, which fits M3, but on this "
          "model they mostly point at tests and big files (F18).",
          ev("Ranked over each PR's real change (S4). The October run over the stored file lists gave the same order. "
             "In PRs with 9 to 20 files GNNExplainer is below random: ", (ref[("s7", "9 to 20", "gnnexplainer_hit1")], F3),
             " vs ", (ref[("s7", "9 to 20", "random_hit1")], F3), ". One project, model A only."))
         if ("s7", "all", "occlusion_hit1") in ref else
         ("F13", "RQ3",
          "GNNExplainer's file ranking barely beats random and is far below simply picking the largest file. "
          "Provisional: the files ranked include files the PR did not change (S4), so RQ3 is to be rerun on each PR's "
          "real change.",
          ev("hit@1: GNNExplainer ", (ref[("s7", "all", "gnnexplainer_hit1")], F3), ", largest file ",
             (ref[("s7", "all", "largest_hit1")], F3), ", random ", (ref[("s7", "all", "random_hit1")], F3), " (lift ",
             (ref[("s7", "all", "lift_g")], "0.00"), " vs ", (ref[("s7", "all", "lift_l")], "0.00"), "). Mean mask per "
             "node: file ", (ref[("mask", "file")], F3), ", author ", (ref[("mask", "author")], F3), "."),
          "The explanation cannot point at the damaged files, because the model does not use files (F8). Its mask is "
          "almost flat across node types.",
          "Supports M1 and M4: the model must see inside files, and the damaged files work as an answer key. File "
          "occlusion is to be added in the rerun, and the counterfactual file needs S6.",
          ev("In PRs with 9 to 20 files GNNExplainer is below random: ", (ref[("s7", "9 to 20", "gnnexplainer_hit1")], F3),
             " vs ", (ref[("s7", "9 to 20", "random_hit1")], F3), "."))),
        ("F14", "S0 data",
         "The inherited author-history inputs count labels that were not known yet.",
         ev("PRs with an earlier PR counted as buggy before its bug was fixed: ", (ref["leak_buggy"], "0.0%"),
            ". Stored prior bug rate alone: ROC-AUC ", (ref["auc_stored"], F3), ". Built from known labels: ",
            (ref["auc_known"], F3), "."),
         "The input leaks future information. It gives no accuracy (F3), yet it is the input that moves false flags most (F4).",
         "Fix the author-history computation before any model uses it as an input.",
         "Measured on all 4,399 PRs."),
        ("F15", "Checks",
         "The epoch kept by early stopping does not explain the results.",
         ev("Full models: correlation of kept epoch with test ROC-AUC ", (ref[("sel", "corr")], "0.00"),
            ". Mean ROC-AUC kept at epoch 3 or earlier ", (ref[("sel", "early")], F3), ", later ", (ref[("sel", "late")], F3), "."),
         "Runs kept after one epoch score as well as runs kept after 15, so the size-model finding is not an artifact "
         "of under-trained checkpoints.",
         "Optional: one rerun with selection by validation ROC-AUC.",
         "Training logs record only improving epochs, so later epochs cannot be inspected."),
    ]
    rq2_done = has(("s6", "E1", "greedy", "found"), ("s6", "E2", "greedy", "found"), ("s6", "E3", "greedy", "found"),
                   ("s6d", "E3_any_test"))
    if rq2_done:
        f6 = lambda s, x, k: ref[("s6", s, x, k)]  # noqa: E731
        c6 = lambda s, x, k: ref[("s6c", s, x, k)]  # noqa: E731
        findings += [
            ("F16", "RQ2",
             "Counterfactuals made the published way, by changing any input, are easy to find but almost never "
             "describe a pull request that could exist.",
             ev("E1 greedy finds one for ", (f6("E1", "greedy", "found"), "0%"), " of the flagged PRs [",
                (f6("E1", "greedy", "lo"), "0%"), ", ", (f6("E1", "greedy", "hi"), "0%"), "], and ",
                (c6("E1", "greedy", "broken"), "0%"), " of them break a rule every real PR obeys. Realisable for ",
                (c6("E1", "greedy", "realisable_all"), "0%"), " of the PRs. Switching off \"includes tests\" while the "
                "PR keeps its test files: ", (ref[("s6d", "E1_tests_flag")], "0%"), " of them. Changing the author's "
                "history: ", (ref[("s6g", "E1", "greedy", "author_history")], "0%"), "."),
             "The cheapest way to clear a flag is to make the inputs contradict each other, mostly by saying a PR with "
             "test files has no tests, or to change the author's history. A developer can do neither.",
             "Supports M3: counterfactuals must be made by editing the PR and rebuilding every input, never by setting "
             "single numbers or removing links.",
             ev("Model A, one seed (42), 200 PRs. Where a greedy step had more changes than the budget left, it tried "
                "a random part of them (28% of PRs in E1). Greedy finds more than random search in E1 and E2. Counts "
                "set to a fraction pass S6's rules: without them, realisable for ", (ref[("s6frac", "E1", "greedy")], "0%"),
                " of the PRs.") if ("s6frac", "E1", "greedy") in ref else
             "Model A, one seed (42), 200 PRs. Where a greedy step had more changes than the budget left, it tried a "
             "random part of them (28% of PRs in E1). Greedy finds more than random search in E1 and E2."),
            ("F17", "RQ2",
             "Limiting the search to numbers a developer could change does not make the counterfactuals realistic: "
             "most still break a rule, and the rest mostly reword the PR.",
             ev("E2 greedy finds one for ", (f6("E2", "greedy", "found"), "0%"), " of the PRs, and ",
                (c6("E2", "greedy", "broken"), "0%"), " of them break a rule. Realisable for ",
                (c6("E2", "greedy", "realisable_all"), "0%"), " of the PRs (random search ",
                (c6("E2", "random", "realisable_all"), "0%"), "). They change the PR text in ",
                (ref[("s6g", "E2", "greedy", "text")], "0%"), " and the tests in ",
                (ref[("s6g", "E2", "greedy", "tests")], "0%"), "."),
             "A real PR's churn, test and file counts move together, so single numbers cannot change alone. What stays "
             "consistent is mostly wording, such as fewer technical keywords, which moves the score but not the risk.",
             "Supports M3, and treating wording as cosmetic (F5): a flag that clears on wording alone is fragile, and "
             "wording is never an explanation.",
             ev("Counts set to a fraction, such as 21.8 description words, pass S6's rules: without them, realisable "
                "for ", (ref[("s6frac", "E2", "greedy")], "0%"), " of the PRs (random search ",
                (ref[("s6frac", "E2", "random")], "0%"), "). " +
                ("The blind rating agrees with the rule check on realism (F19)." if s8 else
                 "The blind rating (S8) judges realism and actionability by hand."))
             if ("s6frac", "E2", "greedy") in ref and ("s6frac", "E2", "random") in ref else
             "The blind rating (S8) judges realism and actionability by hand."),
            ("F18", "RQ2",
             "Real smaller PRs clear the flag for most PRs, but mostly by moving the tests into a PR of their own. That "
             "is a real change, but it says nothing about the code.",
             ev("E3 greedy finds one for ", (f6("E3", "greedy", "found"), "0%"), " of the PRs. ",
                (ref[("s6d", "E3_any_test")], "0%"), " move a test file out and ", (ref[("s6d", "E3_only_test")], "0%"),
                " only test files, while test files are ", (ref[("s6d", "E3_test_base")], "0%"), " of the files. The "
                "first file moved is the PR's largest in ", (ref[("s6d", "E3_largest")], "0%"), ". Size-driven: ",
                (c6("E3", "greedy", "size_driven"), "0%"), ". The moved part is flagged in turn in ",
                (c6("E3", "greedy", "moved_flagged"), "0%"), "."),
             "The flag rests on the presence of tests and on size, not on what the code does: taking the tests away is "
             "the most effective real change. RQ3 shows the same from the other side (F13).",
             "Supports M1: counterfactuals can say something about the code only once the model sees the code. Supports "
             "judging explanations against the damage (M4) rather than taking a flip as proof.",
             "Model A, one seed. The flip is size-driven in a minority only, so the test inputs matter beyond churn."),
        ]
    s8_done = rq2_done and bool(s8) and ("s8", 0, "kappa") in ref
    if s8_done:
        share = lambda s, q: ref[("s8share", s, q)]  # noqa: E731
        q3 = {"A": sum(row["q3_a"] == "yes" for row in s8), "B": sum(row["q3_b"] == "yes" for row in s8)}
        hi_r, lo_r = sorted(q3, key=lambda k: -q3[k])
        k2 = cohen_kappa_score([row["q2_a"] for row in s8], [row["q2_b"] for row in s8])
        never = [k for k in q3 if q3[k] == 0]
        differ = [(row, q) for row in s8 for q in (1, 2, 3) if row[f"q{q}_a"] != row[f"q{q}_b"]]
        e3 = [row for row in s8 if row["space"] == "E3"]
        e3_n, e3_no = len(e3), sum(row["q2_agreed"] == "no" for row in e3)
        findings.append(
            ("F19", "RQ2",
             "Two raters agree almost perfectly on which counterfactuals could be real pull requests: almost none in "
             "E1, about a third in E2 and all in E3, as S6's rule check said. No counterfactual was judged by both "
             "raters to say something about the code.",
             ev("Question 1, could a real PR look like this: Cohen's kappa ", (ref[("s8", 0, "kappa")], "0.00"),
                ", agreement ", (ref[("s8", 0, "agree")], "0%"), ". Yes in E1 ", span(share("E1", 0)), ", E2 ",
                span(share("E2", 0)), ", E3 ", span(share("E3", 0)), ". Items that break an S6 rule judged a real "
                "PR: ", (ref[("s8rules", 0, "yes")], "0"), ". Question 3, about the code, Yes by both raters: ",
                (ref[("s8", 2, "both")], "0"), " of 60. Question 2, could the author make it: kappa ",
                (ref[("s8", 1, "kappa")], "0.00"), ", Yes in E1 ", span(share("E1", 1)), ", E2 ",
                span(share("E2", 1)), ", E3 ", span(share("E3", 1)), "."),
             "Human judgement confirms the rule check behind F16 and F17, and finds two gaps in it: a count set to a "
             "fraction, and a PR left without an author. " +
             (f"Even real smaller PRs do not explain the code: after discussion the raters agreed that moving a file "
              f"says nothing about what the code does. And {e3_no} of the {e3_n} real smaller PRs could not be made "
              "after all, because one part would not build or pass its tests on its own." if not s8_open else
              f"Even real smaller PRs do not explain the code: rater {hi_r} said Yes for {q3[hi_r]} that move a "
              f"production file, rater {lo_r} for {q3[lo_r] or 'none'}. Whether the author could make a change "
              "depends on how that question is read, so its shares stay wide until the raters settle their "
              "differences."),
             "Supports M3: realism has to come from the edit space, as in E3, and S6's rule check stands in well for "
             "a human judge of realism. Supports M1: a counterfactual can explain the code only if the model sees "
             "the code.",
             "60 items, two raters from the team. Each item was blind to the search and to whether the flag was "
             "correct, but rater A had seen the S6 summary before rating, which the design ruled out. Question 2 was "
             f"read in two ways (kappa {k2:.2f})" +
             (f", and the raters settled their {len(differ)} differing answers together, "
              f"{sum(row[f'q{q}_agreed'] == 'no' for row, q in differ)} of them as No." if not s8_open else ".") +
             (f" Question 3's kappa is 0 only because rater {never[0]} never said Yes." if never else ""))
        )

    finding_row, finding_text = {}, {}
    for i, row in enumerate(findings):
        r = 5 + i
        finding_row[row[0]], finding_text[row[0]] = r, row
        kind = area_pill(row[1])
        for j, v in enumerate(row, 1):
            I.put(r, j, v, "f" if isinstance(v, str) and v.startswith("=") else "text", bold=(j == 3), wrap=True,
                  pill=kind if j <= 2 else None)
    r = 6 + len(findings)
    I.section(r, "What Stage 1 says so far about each methodology decision")
    I.header(r + 1, ["", "", "Decision", "Stage 1 evidence so far", "Reading"])
    decisions = [
        ("M1", "Show the model the code (method and AST nodes, per-type readout)",
         "The current model is a size model (F1, F2), ignores files (F8), and text vectors add nothing (F9). Its "
         "explanations cannot reach the damage (F13).", "Supported"),
        ("M2", "Process inputs stay in the concern score but are never the explanation",
         "By the rule fixed in advance (author history matters little, so the concern is weaker for this model), Stage 1 "
         "reads as weaker for accuracy (F3). The analysis added afterwards (F4, F5, exploratory) shows process inputs "
         "still move false flags onto authors with a recorded bug history, authors outside the core group and newcomers. "
         "So the concern stands for whose PRs get flagged, if not for accuracy. Keeping process inputs out of explanations "
         "is supported. Their role as inputs is in doubt.", "Partly supported, input role in doubt"),
        ("Two-head", "Concern head with process signals, risk-type head with code only (under review)",
         "Stage 1 suggests the risk-type head should not see process inputs, and that a concern head without author "
         "history may lose nothing. The no_process setting gives a first answer for the current model, and RQ4 in "
         "Stage 2 decides.", "Open, evidence leans toward removing author history"),
        ("M3", "Counterfactuals made by editing the source, within actionable rules",
         "Unrestricted counterfactuals mostly break rules every real PR obeys (F16), consistent changes to single "
         "numbers mostly reword the PR (F17), and real smaller PRs clear flags mostly by moving the tests out (F18). "
         + ("Two blind raters agree that almost no E1 or E2 counterfactual could be a real PR, and that none says "
            "what the code does (F19)." if s8_done else "The blind rating (S8) is still to come.") if rq2_done else
         "Not tested yet. RQ2 needs S6 and S8. S4, which rebuilds the smaller real PRs that edit space E3 tries, is "
         "done.",
         ("Supported" if s8_done else "Supported, blind rating to come") if rq2_done else "Open"),
        ("M4", "Judge explanations against the damage a later fix changed",
         ev("The answer key covers ", (ref["coverage"], "0.0%"), " of buggy PRs and separates the rankers clearly (F13)."),
         "Supported"),
    ]
    decision_row = {}
    for i, (code, decision, evidence, reading) in enumerate(decisions):
        rr = r + 2 + i
        decision_row[code] = (rr, evidence)
        I.put(rr, 1, code, bold=True, pill="slate")
        I.put(rr, 3, decision, wrap=True)
        I.put(rr, 4, evidence, "f" if evidence.startswith("=") else "text", wrap=True)
        I.put(rr, 5, reading, wrap=True, pill=kind_of(reading, READING_RULES))
    ws["Interpretation"].freeze_panes = "C5"

    # ------------------------------------------------------------------ Status
    T = Sheet(ws["Status"], [9, 46, 20, 40, 60])
    T.title("Stage 1 status against the study plan", "Order of work: docs/studies/EMPIRICAL_STUDY_DESIGN.md, Section 13.")
    T.header(4, ["Step", "What", "Status", "Output", "Note"])
    s4_file = DATA / "kafka_reproduce.csv"
    s4_eligible = None
    if s4_file.is_file():
        s4 = read_csv(s4_file)
        s4_eligible = sum(int(r["eligible"] or 0) for r in s4)
        s4_status, s4_out = "Done", "study/data/kafka_reproduce.csv, reproduce_check.md"
        s4_note = (f"{sum(int(r['reproduced'] or 0) for r in s4):,} of {len(s4):,} PRs reproduce their stored inputs, "
                   f"graphs and scores. {s4_eligible:,} can be split for E3 and file occlusion. Inputs come from each "
                   "PR's real change in the local clone, because the stored file lists include files the PR did not "
                   "change and lack the files of commits the collector dropped")
    else:
        s4_status, s4_out = "Code ready, not run", "study/real_pr.py, s4_reproduce.py"
        s4_note = "Needed for RQ2 (edit space E3) and RQ3 file occlusion"
    s6_status = "Next" if s4_eligible is not None else "Not started"
    s6_note = "Edit space E3 uses S4's smaller real PRs" if s4_eligible is not None else "Needs S4"
    if (OUTPUTS / "s6" / "A_full_seed42" / "results.csv").is_file():
        s6_status, s6_note = "Done", "Model A, seed 42, 200 flagged test PRs, three edit spaces, greedy and random"
    elif (OUTPUTS / "s6_dry" / "A_full_seed42" / "results.csv").is_file():
        s6_status, s6_note = "Code ready, not run", ("study/s6_rq2_search.py. Its dry run on 20 PRs works end to end. "
                                                     "The full run on 200 PRs is next")
    if per_pr and "occlusion_hit1" in per_pr[0] and (args.s7_dir / "counterfactual_file.csv").is_file():
        s7_status = "Done"
        s7_note = ("GNNExplainer, file occlusion, the counterfactual file (from E3's greedy search), largest file and "
                   "random, over the files of each PR's real change (S4)")
    elif per_pr and "occlusion_hit1" in per_pr[0]:
        s7_status = "Done, counterfactual file after S6"
        s7_note = ("GNNExplainer, file occlusion, largest file and random, over the files of each PR's real change "
                   "(S4). The counterfactual file needs S6")
    else:
        s7_status = "Partly done, provisional"
        s7_note = ("GNNExplainer, largest file and random done, but over the stored file lists, which include files the "
                   "PR did not change (41% of the 319 PRs). To be rerun on each PR's real change, with file occlusion. "
                   "The counterfactual file needs S6")
    if s8:
        kap = []
        for q in (1, 2, 3):
            x, y = [row[f"q{q}_a"] for row in s8], [row[f"q{q}_b"] for row in s8]
            kap.append(f"{cohen_kappa_score(x, y):.2f}" if len(set(x + y)) > 1 else "n/a")
        s8_status = "Partly done: rated, differences to settle" if s8_open else "Done"
        s8_out = "study/results/S8_Rating_A.xlsx, S8_Rating_B.xlsx, S8_Disagreements.xlsx"
        s8_note = (f"Rated by both raters. Cohen's kappa: question 1 {kap[0]}, question 2 {kap[1]}, question 3 "
                   f"{kap[2]}. " + (f"{s8_open} differing answers to settle together in S8_Disagreements.xlsx, then "
                                    "python study/s8_rating.py score" if s8_open else "Every difference settled"))
    elif (OUTPUTS / "s8" / "key.csv").is_file():
        s8_status, s8_out = "Ready to rate", "study/results/S8_Rating_A.xlsx, S8_Rating_B.xlsx"
        s8_note = "Two raters, each alone, before they look at the RQ2 results. Then python study/s8_rating.py score"
    else:
        s8_status, s8_out, s8_note = "Not started", "", "Needs S6"
    steps = [
        ("S0", "Freeze the Kafka split, check author-history timing", "Done", "study/splits, study/data", "Run 19 October 2026"),
        ("S1", "Build graphs and retrain the inherited model, A and B, 5 seeds", "Done", "study/outputs/gnn",
         "A on 20 October, B on 23 October 2026 (first B attempt failed on a full disk)"),
        ("S2", "Tabular baselines and group ablations, Kafka", "Done", "study/outputs/tabular", ""),
        ("S2", "Tabular baselines, Camel (PR and author numbers)", "Not started", "", "Camel has no file data yet"),
        ("S3", "Damaged files and the stricter label", "Done", "study/data", ""),
        ("S4", "Recompute the inputs of real smaller PRs, plus the reproduce-the-original test", s4_status, s4_out,
         s4_note),
        ("S5", "Context swap and node-type occlusion", "Done for A and B", "study/outputs/s5", ""),
        ("S6", "RQ2 searches in three edit spaces", s6_status, "study/outputs/s6", s6_note),
        ("S7", "RQ3 file rankings", s7_status, "study/outputs/s7", s7_note),
        ("S8", "Blind rating of counterfactuals", s8_status, s8_out, s8_note),
        ("RQ1", "Process as a whole: settings no_process and process_only (GNN A, XGBoost, logistic regression)",
         "Done (exploratory)" if has(("group", "A", "no_process")) else "Code ready, not run", "study/outputs/gnn/A, tabular",
         "Tests whether the models need any process input, not only the author's"),
        ("RQ1", "Swap of every process input, against the author-history swap",
         "Done (exploratory)" if has(("s5", "A", "process_any_flip")) else "Code ready, not run", "study/outputs/s5", ""),
        ("RQ1", "Error rates by six process profiles", "Done (exploratory)", "study/outputs/summary.json",
         "First-time author, prior bug rate, core contributor, commits, description, bug-fix flag. Added 23 October 2026"),
        ("Design", "Replace the newcomer-only splits in RQ1 (c) and RQ5 with process profiles", "Done",
         "docs/studies/EMPIRICAL_STUDY_DESIGN.md", "Amendment of 23 October 2026 (Section 1.5). The PDF edition is not updated yet"),
        ("Extra", "Library baselines: TreeSHAP, Explainable Boosting Machine, Captum", "Not started", "",
         "Committed in the methodology overview"),
        ("Extra", "Author history built from labels known at the time", "Not started", "",
         "Lower priority: F3 shows the models gain nothing from author history"),
        ("Extra", "Rerun with checkpoints chosen by validation ROC-AUC", "Optional", "", "F15 found no epoch effect"),
        ("Report", "Stage 1 report",
         "Next" if s6_status == s7_status == s8_status == "Done" else
         "After S8" if s6_status == s7_status == "Done" else "After S6, S7 and S8", "",
         "Every step it needs is done (S0 to S8)" if s6_status == s7_status == s8_status == "Done" else
         "Needs the blind rating of RQ2's counterfactuals (S8)" if s6_status == s7_status == "Done" else
         "Needs RQ2 (S6, S8) and RQ3's counterfactual file"),
    ]
    step_pill = {"S5": "blue", "RQ1": "blue", "S6": "purple", "S8": "purple", "S7": "teal"}
    status_row = {}
    for i, row in enumerate(steps):
        status_row.setdefault(row[0], 5 + i)
        for j, v in enumerate(row, 1):
            pill = step_pill.get(row[0], "slate") if j == 1 else (kind_of(v, STATUS_RULES) if j == 3 else None)
            T.put(5 + i, j, v, bold=(j == 2), wrap=True, pill=pill)
    ws["Status"].freeze_panes = "A5"

    # ------------------------------------------------------------------ Derivations
    V = Sheet(ws["Derivations"], [30, 90, 34])
    V.title("How every number is derived", "Definitions and procedures behind every number, and the code that computes "
            "each one.")
    V.header(4, ["Item", "Definition and procedure", "Code"])
    derivations = [
        ("Split", "Kafka PRs with file data and a label, ordered by creation time (ties by PR number), cut 70/10/20 "
                  "into train, validation and test. Frozen in files.", "s0_freeze_split.py"),
        ("Concern label", "Buggy: SZZ traced a later bug fix back to a commit in the PR. Clean: no bug traced within two "
                          "years of the merge.", "inherited (PRismBench)"),
        ("Stricter label", "A buggy PR is kept if one SZZ link passes all three rules: the fix traces into at most 10 files, "
                           "the PR's commit is older than the bug report, and the fix came within two years of the merge. "
                           "Clean PRs are kept.", "s3_damaged_files.py"),
        ("Damaged files", "Files of the PR that a later fix, traced back to the PR by SZZ, changed again.",
         "s3_damaged_files.py"),
        ("Seeds", "Every model trained with seeds 42 to 46. Tables show the mean over seeds and the population "
                  "standard deviation. Logistic regression, size only and smallest first are deterministic (one run).",
         "run_gnn.py, s2_tabular.py"),
        ("Threshold", "For each run, the decision threshold with the best MCC on the validation split. Never chosen on "
                      "the test split.", "common.choose_threshold"),
        ("ROC-AUC, PR-AUC", "Area under the ROC curve, and average precision, on the test split.", "common.metric_set"),
        ("MCC, flag rate, precision, recall", "At the validation threshold. Flag rate = share of PRs flagged.",
         "common.metric_set"),
        ("Recall@20% effort", "PRs ranked by score per changed line (ties by PR number). Review in that order until 20% "
                              "of all changed lines are used. Share of buggy PRs found.", "common.recall_at_effort"),
        ("95% interval", "1,000 bootstrap resamples of the test PRs. Each resample is scored for every seed, and the "
                         "seed average is kept. Percentile interval. Differences are paired: both models use the same "
                         "resample.", "evaluate.py"),
        ("0.02 bar", "ROC-AUC differences below 0.02 are too small to call with about 880 test PRs (design Section 6.4).",
         ""),
        ("Size quartiles", "Test PRs split into four equal bins by total churn. Metrics recomputed within each bin.",
         "common.size_quartiles"),
        ("Feature groups", "The 41 inputs sorted into eight groups (author history, assembly and timing, text, intent, tests, "
                           "size, change shape, file type). Removing a group sets its columns to the training mean after "
                           "normalisation, then the model is retrained.", "graph_training/feature_groups.py"),
        ("Normalisation", "Z-score of each numeric column with statistics from the training split only.",
         "feature_groups.fit_normalisation"),
        ("Context swap", "Flagged test PRs: the seven author-history numbers of the PR's author replaced with those of "
                         "five training PRs closest in log churn, by a different author. Flip = the flag clears. Reverse: "
                         "unflagged PRs get a first-time author's history (five donors), flip = a flag appears.",
         "s5_context_swap.py"),
        ("Occlusion", "All edges touching author, commit or file nodes removed at prediction time. Descriptive only.",
         "s5_context_swap.py"),
        ("Process profiles", "Six splits of the test PRs, each by one process input: first-time author, the author's "
                             "prior bug rate at or above the training median (authors with labelled history only), not a "
                             "core contributor, commit count at or above the training 75th percentile, description at or "
                             "below the training 25th percentile in words, marked as a bug fix. For each model: flag rate, "
                             "FPR (clean PRs flagged) and TPR (buggy PRs flagged) on both sides, gaps as profile minus "
                             "rest, bootstrap intervals over test PRs.", "evaluate.py"),
        ("Beyond size only", "A model's FPR gap minus the size-only model's FPR gap on the same profile. Above +0.02 "
                             "reads as more false flags than size explains. A reading aid without its own interval.",
         "RQ1_Profiles sheet"),
        ("Process composite", "The four process groups (author history, assembly and timing, PR text, bug-fix intent) "
                              "removed or kept together: settings no_process and process_only.",
         "feature_groups.COMPOSITES"),
        ("Any-PR swaps", "Every test PR, five churn-matched donors by a different author. Once only the author's seven "
                         "history numbers are swapped, once every PR-level process input (author history and commit count, "
                         "the PR's commit count, title and description measures and bug-fix flag, and in model B the PR "
                         "text vector). A flip is any change of verdict.", "s5_context_swap.py"),
        ("Real change", "A PR's changed files as GitHub shows them: the diff from its base to its head in the local "
                        "clone. The stored file lists also hold files that merge commits brought in, and lack the files "
                        "of commits the collector dropped.", "real_pr.py, s4_reproduce.py"),
        ("Smaller real PR", "The PR with the whole change to some of its files moved into a PR of its own. Both parts' "
                            "inputs are rebuilt the way the inherited pipeline builds every PR. Used only for PRs whose "
                            "unedited rebuild reproduces the stored inputs, graph and score exactly (S4 eligible).",
         "real_pr.split"),
        ("File rankers", "Over the files of each PR's real change. GNNExplainer: learned node mask on the file nodes "
                         "(200 steps, explaining the buggy class), each node counted for the real file it belongs to. "
                         "File occlusion: the drop in score when the file's whole change moves out of the PR and every "
                         "input of the remaining PR is rebuilt. Largest file: churn. Random: exact expectation. Ties "
                         "broken at random (20 draws) and averaged. PRs with one changed file left out.",
         "s7_rq3_rankers.py"),
        ("RQ3 intervals", "Each seed flags its own PRs, so a PR gives up to five (PR, seed) rows. Means are over the "
                          "rows. Intervals resample PRs, each with all its rows, so a PR is never counted as five "
                          "independent PRs.", "s7_rq3_rankers.mean_ci, export_workbook.py"),
        ("hit@1, hit@3, MRR", "Whether the top file, or one of the top three, is damaged. MRR: mean of 1 / rank of the "
                              "first damaged file.", "s7_rq3_rankers.py"),
        ("Counterfactual file", "The files moved when E3's greedy search clears the flag, in the order moved (at most "
                                "three). Its first file is file occlusion's top file. A row where three moves do not "
                                "clear the flag has none and counts as a miss.", "s7_counterfactual_file.py"),
        ("RQ2 PRs", "Test PRs flagged by model A (seed 42): 100 buggy (flagged correctly) and 100 clean (flagged "
                    "wrongly), 25 of each per size quartile, the rest from the other quartiles where one has too few. "
                    "Only S4-eligible PRs, so the same PRs go through all three edit spaces.", "s6_rq2_search.py"),
        ("Edit spaces", "E1: any input number of the PR's nodes, set to its 10th, 30th, 50th, 70th or 90th training "
                        "percentile (a yes-or-no number flipped), or any link between two nodes removed. E2: only the "
                        "size, tests and PR-text numbers. E3: the whole change to up to three files moved into a PR of "
                        "its own, with every input of both parts rebuilt.", "s6_rq2_search.py"),
        ("Greedy and random search", "Greedy: try every single allowed change, keep the one that lowers the score most, "
                                     "repeat up to three changes, stop at the first flip. Random: random sets of one to "
                                     "three changes until the budget is spent, keeping the smallest set that flips. "
                                     "Both get 2,000 model calls per PR and edit space.", "s6_rq2_search.py"),
        ("Consistency rules", "Rules every real PR obeys, such as PR churn being test churn plus source churn, the "
                              "test and source file counts matching the PR's files, and the prior bug rate being prior "
                              "buggy PRs over prior labelled PRs. A counterfactual breaks a rule only if the original PR "
                              "obeyed it.", "s6_rq2_search._rules"),
        ("Realisable, size-driven", "Realisable: breaks no rule and changes only size, tests or PR text (E3: by "
                                    "construction). Size-driven: the flip disappears when the PR's churn, and in E1 and "
                                    "E2 also the commits' and files' line counts, are held at their original values.",
         "s6_rq2_search.judge"),
        ("Blind rating (S8)", "Two team members answered three yes-or-no questions for 60 counterfactuals, 20 per edit "
                              "space, each from a different PR, drawn at random from S6 and shuffled. They did not see "
                              "which search made an item or whether the flag was correct. Agreement: Cohen's kappa per "
                              "question, from the answers each gave alone, and the plain share of equal answers. The "
                              "raters settle differences together, and the shares per edit space use the agreed answers.",
         "s8_rating.py"),
        ("Counts set to a fraction", "An E1 or E2 counterfactual that gives a count, such as description words or a "
                                     "commit's lines changed, a value between whole numbers. S6's rules do not check it. "
                                     "The blind rating found it.", "export_workbook.fractional_count"),
        ("Random expectation", "With d damaged files among n: hit@1 = d/n, hit@3 = 1 - C(n-d,3)/C(n,3), "
                               "MRR = sum over k of C(n-k,d-1)/C(n,d)/k.", "s7_rq3_rankers.random_expectation"),
        ("Lift", "hit@1 divided by the random hit@1 of the same PRs.", "RQ3_Files sheet"),
        ("Wilcoxon, Holm, A12", "Paired Wilcoxon signed-rank test on each PR's mean reciprocal rank (over the seeds that "
                                "flag it), Holm correction over the five comparisons, Vargha and Delaney's A12 effect "
                                "size.", "common.holm, common.a12"),
        ("Author-history leak", "For each PR, the author's earlier PRs counted as buggy whose first fix came after the PR "
                                "was created, and earlier PRs counted as clean less than two years after their merge.",
         "s0_check_author_history.py"),
    ]
    for i, (item, text, code) in enumerate(derivations):
        V.put(5 + i, 1, item, bold=True, wrap=True)
        V.put(5 + i, 2, text, wrap=True)
        V.put(5 + i, 3, code, wrap=True)
    ws["Derivations"].freeze_panes = "A5"

    # ------------------------------------------------------------------ About (the first sheet, in plain words)
    n_status = 4 + len(steps)
    steps_done = (f"=COUNTIFS('Status'!$A$5:$A${n_status},\"S*\",'Status'!$C$5:$C${n_status},\"Done*\")&\" of \"&"
                  f"COUNTIF('Status'!$A$5:$A${n_status},\"S*\")")
    kpis = [   # value, number format, what it counts, blue (copied) or black (formula)
        ("='Data'!$E$5", "#,##0", "PRs in the study, all from Apache Kafka", "f"),
        ("='Data'!$D$5", "#,##0", "test PRs, the newest 20%", "f"),
        ("='Data'!$E$6", "0%", "of the PRs are buggy", "f"),
        (f"=COUNTA('Prediction'!$A${first_pred}:$A${last_pred})", "0", "models and baselines compared", "f"),
        (f"=COUNTA('Interpretation'!$A$5:$A${4 + len(findings)})", "0", "findings so far", "f"),
        (steps_done, "@", "Stage 1 steps done", "f"),
        (f"={ref['coverage']}", "0%", "of buggy PRs have a damaged-file answer key", "f"),
        (s4_eligible if s4_eligible is not None else "not run", "#,##0",
         "PRs that can be split into smaller real PRs (S4)", "in"),
    ]
    months = sorted(p["created_at"][:7] for p in prs)
    period = " to ".join(f"{datetime.date(int(m[:4]), int(m[5:7]), 1):%B %Y}" for m in (months[0], months[-1]))
    build_about(ws["About"], {
        "sha": sha, "kpis": kpis, "status_row": status_row, "period": period,
        "status_text": {s[0]: s[2] for s in reversed(steps)},
        "decision_row": decision_row, "decision_reading": {d[0]: d[3] for d in decisions},
        "finding_row": finding_row, "finding_text": finding_text,
        "no_process_done": has(*(k for _, k in no_process_vs_size)),
        "rq3_real": ("s7", "all", "occlusion_hit1") in ref,
    })

    for sheet in Sheet.made:
        sheet.finish()
    wb.active = 0
    args.out.parent.mkdir(parents=True, exist_ok=True)
    wb.save(args.out)
    solid_data_bars(args.out)
    print(f"wrote {args.out}")

    if args.recalc:
        recalc_with_excel(args.out)


X14 = "http://schemas.microsoft.com/office/spreadsheetml/2009/9/main"
XM = "http://schemas.microsoft.com/office/excel/2006/main"


def solid_data_bars(path: Path) -> None:
    """
    Draw every data bar as a solid bar that starts at zero length. openpyxl writes Excel 2007 data bars, which Excel
    draws as a gradient that fades out. Excel 2010 added an extension to the sheet XML for solid bars: add it to
    every data bar rule of the saved file.
    """
    tmp = path.with_name(path.stem + "_tmp" + path.suffix)
    count = 0
    with zipfile.ZipFile(path) as zin, zipfile.ZipFile(tmp, "w", zipfile.ZIP_DEFLATED) as zout:
        for item in zin.infolist():
            data = zin.read(item.filename)
            if item.filename.startswith("xl/worksheets/") and b'type="dataBar"' in data:
                xml, rules = data.decode("utf-8"), []

                def block(m):
                    sqref = m.group(1)

                    def rule(mr):
                        nonlocal count
                        count += 1
                        gid = "{00DA7ABA-0000-4000-8000-%012X}" % count
                        rules.append((gid, sqref, re.findall(r'<cfvo type="(\w+)"(?: val="([^"]*)")?\s*/>', mr.group(0))))
                        return mr.group(0).replace(
                            "</cfRule>", f'<extLst><ext uri="{{B025F937-C7B1-47D3-B67F-A62EFF666E3E}}" '
                                         f'xmlns:x14="{X14}"><x14:id>{gid}</x14:id></ext></extLst></cfRule>')

                    body = re.sub(r'<cfRule type="dataBar".*?</cfRule>', rule, m.group(2), flags=re.S)
                    return f'<conditionalFormatting sqref="{sqref}">{body}</conditionalFormatting>'

                xml = re.sub(r'<conditionalFormatting sqref="([^"]+)">(.*?)</conditionalFormatting>', block, xml,
                             flags=re.S)
                parts = []
                for gid, sqref, cfvos in rules:
                    ends = "".join(f'<x14:cfvo type="{t}"><xm:f>{v}</xm:f></x14:cfvo>' if v else f'<x14:cfvo type="{t}"/>'
                                   for t, v in cfvos)
                    parts.append(f'<x14:conditionalFormatting xmlns:xm="{XM}"><x14:cfRule type="dataBar" id="{gid}">'
                                 f'<x14:dataBar minLength="0" maxLength="100" gradient="0">{ends}'
                                 '<x14:negativeFillColor rgb="FFFF0000"/><x14:axisColor rgb="FF000000"/>'
                                 f'</x14:dataBar></x14:cfRule><xm:sqref>{sqref}</xm:sqref></x14:conditionalFormatting>')
                xml = xml.replace("</worksheet>", f'<extLst><ext uri="{{78C0D931-6437-407d-A8EE-F0AAD7539E65}}" '
                                                  f'xmlns:x14="{X14}"><x14:conditionalFormattings>{"".join(parts)}'
                                                  '</x14:conditionalFormattings></ext></extLst></worksheet>')
                data = xml.encode("utf-8")
            zout.writestr(item, data)
    tmp.replace(path)


def recalc_with_excel(path: Path) -> None:
    """Open the workbook in Excel, recalculate every formula, save, and report any error values."""
    # Excel through PowerShell's COM bridge, so no extra Python package is needed.
    script = (
        "$xl = New-Object -ComObject Excel.Application; $xl.Visible = $false; $xl.DisplayAlerts = $false; "
        f"try {{ $wb = $xl.Workbooks.Open('{path.resolve()}'); $xl.CalculateFull(); "
        # Row heights: rows 1 to 3 (title and subtitle) and the About sheet are sized by export_workbook, because Excel
        # cannot autofit merged cells.
        "foreach ($ws in $wb.Worksheets) { if ($ws.Name -ne 'About') { "
        "$end = $ws.UsedRange.Row + $ws.UsedRange.Rows.Count - 1; "
        "if ($end -ge 4) { $null = $ws.Range('A4:A' + $end).EntireRow.AutoFit() } } }; "
        "$wb.Worksheets.Item(1).Activate(); $wb.Save(); $wb.Close($false) } "
        "finally { $xl.Quit(); [System.Runtime.Interopservices.Marshal]::ReleaseComObject($xl) | Out-Null }"
    )
    # One retry: a previous Excel process can still hold the file for a moment after it quits.
    for attempt in (1, 2):
        if subprocess.run(["powershell", "-NoProfile", "-Command", script]).returncode == 0:
            break
        if attempt == 2:
            raise SystemExit("Excel could not recalculate the workbook. Open it in Excel once and save it.")
    from openpyxl import load_workbook  # noqa: PLC0415

    errors = []
    with warnings.catch_warnings():         # openpyxl warns that it cannot read the solid-bar extension: fine here
        warnings.simplefilter("ignore")
        book = load_workbook(path, data_only=True)
    for ws in book.worksheets:
        for row in ws.iter_rows():
            for c in row:
                if isinstance(c.value, str) and c.value.startswith("#"):
                    errors.append(f"{ws.title}!{c.coordinate} {c.value}")
    print(f"recalculated in Excel, error cells: {len(errors)}")
    for e in errors[:20]:
        print("  ", e)


if __name__ == "__main__":
    main()
