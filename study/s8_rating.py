"""
S8: the blind rating of RQ2's counterfactuals (design Section 8.5).

  make    picks 60 counterfactuals found by S6, 20 from each edit space, each from a different PR within its
          space, shuffles them, and writes one workbook per rater (study/results/S8_Rating_<rater>.xlsx). A rater
          sees the PR (link and title) and the proposed change, never which search found it or whether the flag
          was correct. The key that links each item back to S6 goes to study/outputs/s8/key.csv, which is not
          committed.
  score   reads the filled workbooks and reports Cohen's kappa per question. Disagreements go to
          study/results/S8_Disagreements.xlsx, where the raters write the answer they settle on together. The
          share of Yes per edit space uses those agreed answers, and counts an item that is still unsettled as
          Yes only when both raters said Yes.

The three questions, each answered Yes or No:

  1. Could a real pull request look like this?
  2. Could the author make this change before merging?
  3. Does it say something about what the code does?

Ratings are done before any RQ2 result is discussed, so the raters do not open the RQ2 sheet of the results
workbook until they have finished.

    python study/s8_rating.py make --raters A,B
    python study/s8_rating.py score --raters A,B
"""

from __future__ import annotations

import argparse
from pathlib import Path

import numpy as np
from openpyxl import Workbook, load_workbook
from openpyxl.styles import Alignment, Border, Font, PatternFill, Side
from openpyxl.worksheet.datavalidation import DataValidation

from common import OUTPUTS, STUDY, read_csv, write_csv

PER_SPACE = 20
QUESTIONS = ("Could a real pull request look like this?",
             "Could the author make this change before merging?",
             "Does it say something about what the code does?")
RESULTS = STUDY / "results"
KEY = OUTPUTS / "s8" / "key.csv"            # not committed, so the raters cannot see which search made an item
FONT = "Arial"
HEAD = PatternFill("solid", fgColor="F1ECFA")
EDGE = Side(style="thin", color="DDE3E8")


def rater_file(name):
    return RESULTS / f"S8_Rating_{name}.xlsx"


def make(args) -> None:
    from real_pr import mongo_db                 # needs MongoDB for the titles

    edits = read_csv(args.s6_dir / "edits.csv")
    rng = np.random.default_rng(0)
    items = []
    for space in ("E1", "E2", "E3"):
        by_pr = {}
        for e in edits:
            if e["space"] == space:
                by_pr.setdefault(int(e["pr_number"]), []).append(e)
        prs = sorted(by_pr)
        for n in sorted(rng.choice(prs, size=min(PER_SPACE, len(prs)), replace=False).tolist()):
            options = by_pr[n]
            items.append(options[int(rng.integers(len(options)))])
    rng.shuffle(items)
    docs = {d["pr_number"]: d for d in mongo_db().PRs_apache_kafka.find(
        {"pr_number": {"$in": sorted({int(e["pr_number"]) for e in items})}}, {"pr_number": 1, "title": 1, "url": 1})}

    key = []
    for i, e in enumerate(items, 1):
        key.append({"item": f"C{i:02d}", "pr_number": e["pr_number"], "space": e["space"], "search": e["search"],
                    "flag": "correct" if e["label"] == "buggy" else "wrong", "changes": e["changes"],
                    "counterfactual": e["counterfactual"], "realisable": e["realisable"],
                    "size_driven": e["size_driven"]})
    write_csv(KEY, key, list(key[0]))

    for rater in args.raters.split(","):
        wb = Workbook()
        guide = wb.active
        guide.title = "Instructions"
        text = [
            ("How to rate", True),
            (f"Each row is a change that would make the model stop flagging a pull request (PR) as risky. Rate "
             f"each of the {len(items)} changes with Yes or No for the three questions. Work alone: do not discuss "
             "the items with the other rater until both of you are done, and do not open the RQ2 results first.", False),
            ("Each change names an input of the PR and its new value, for example \"title words of the PR: 14 to 5\", "
             "or moves some files into a PR of their own. Click the PR number to see the real PR on GitHub.", False),
            ("Question 1. Could a real pull request look like this? Yes if a real PR could have these inputs after the "
             "change. No if the change creates something no real PR has, such as test files without any test churn.", False),
            ("Question 2. Could the author make this change before merging? Yes if the author could make it, such as "
             "rewording the description or splitting the PR. No if it changes the past or the person, such as the "
             "author's bug history.", False),
            ("Question 3. Does it say something about what the code does? Yes if the change points at the code "
             "itself. No if it is about size, wording, the author or the structure only.", False),
            ("Add a note when an answer was hard to give.", False),
        ]
        guide.column_dimensions["A"].width = 110
        for r, (t, bold) in enumerate(text, 1):
            c = guide.cell(row=r, column=1, value=t)
            c.font = Font(name=FONT, size=13 if bold else 10, bold=bold, color="5B3F99" if bold else "2B3440")
            c.alignment = Alignment(wrap_text=True, vertical="top")
            guide.row_dimensions[r].height = 22 if bold else 46
        ws = wb.create_sheet("Rate")
        head = ["Item", "PR", "PR title", "Proposed change", "Q1 Real PR?", "Q2 Author could make it?",
                "Q3 About the code?", "Note"]
        for j, (h, w) in enumerate(zip(head, (7, 9, 44, 64, 11, 13, 12, 30)), 1):
            c = ws.cell(row=1, column=j, value=h)
            c.font, c.fill = Font(name=FONT, size=10, bold=True, color="5B3F99"), HEAD
            c.alignment = Alignment(wrap_text=True, vertical="center")
            ws.column_dimensions[c.column_letter].width = w
        yes_no = DataValidation(type="list", formula1='"Yes,No"', allow_blank=True)
        ws.add_data_validation(yes_no)
        for i, (e, k) in enumerate(zip(items, key), 2):
            n = int(e["pr_number"])
            doc = docs.get(n, {})
            values = [k["item"], n, doc.get("title", ""), e["counterfactual"]]
            for j, v in enumerate(values, 1):
                c = ws.cell(row=i, column=j, value=v)
                c.font = Font(name=FONT, size=10)
                c.alignment = Alignment(wrap_text=True, vertical="top")
                c.border = Border(bottom=EDGE)
            link = ws.cell(row=i, column=2)
            link.hyperlink = doc.get("url") or f"https://github.com/apache/kafka/pull/{n}"
            link.font = Font(name=FONT, size=10, color="22709F", underline="single")
            for j in (5, 6, 7):
                yes_no.add(ws.cell(row=i, column=j))
                ws.cell(row=i, column=j).alignment = Alignment(horizontal="center", vertical="top")
        ws.freeze_panes = "E2"
        wb.active = 1
        RESULTS.mkdir(parents=True, exist_ok=True)
        wb.save(rater_file(rater))
        print(f"wrote {rater_file(rater)}")
    print(f"wrote {KEY} (keep it away from the raters)")


def answers(path):
    ws = load_workbook(path, data_only=True)["Rate"]
    out = {}
    for row in ws.iter_rows(min_row=2, values_only=True):
        if row[0]:
            out[row[0]] = [str(v).strip().lower() if v else "" for v in row[4:7]]
    return out


def score(args) -> None:
    from sklearn.metrics import cohen_kappa_score

    a_name, b_name = args.raters.split(",")[:2]
    a, b = answers(rater_file(a_name)), answers(rater_file(b_name))
    key = {r["item"]: r for r in read_csv(KEY)}
    done = [i for i in key if all(a[i]) and all(b[i])]
    print(f"{len(done)} of {len(key)} items rated by both")
    agreed_file = RESULTS / "S8_Disagreements.xlsx"
    agreed = {}
    if agreed_file.is_file():
        for row in load_workbook(agreed_file, data_only=True).active.iter_rows(min_row=2, values_only=True):
            if row[0]:
                agreed[(row[0], int(row[1]))] = str(row[5]).strip().lower() if row[5] else ""
    lines = ["# S8: blind rating of the counterfactuals", "", f"{len(done)} items rated by both raters.", "",
             "| Question | Cohen's kappa | Both Yes | Both No | Disagree |", "|---|---|---|---|---|"]
    disagreements = []
    for q, text in enumerate(QUESTIONS):
        x = [a[i][q] for i in done]
        y = [b[i][q] for i in done]
        kappa = cohen_kappa_score(x, y) if len(set(x + y)) > 1 else float("nan")
        lines.append(f"| {q + 1}. {text} | {kappa:.2f} | {sum(1 for u, v in zip(x, y) if u == v == 'yes')} | "
                     f"{sum(1 for u, v in zip(x, y) if u == v == 'no')} | {sum(1 for u, v in zip(x, y) if u != v)} |")
        disagreements += [(i, q + 1, a[i][q], b[i][q]) for i in done if a[i][q] != b[i][q]]
    lines += ["", "| Edit space | Items | " + " | ".join(f"Q{q + 1} Yes" for q in range(3)) + " |", "|---|---|---|---|---|"]
    for space in ("E1", "E2", "E3"):
        part = [i for i in done if key[i]["space"] == space]
        cells = []
        for q in range(3):
            yes = sum(1 for i in part if (agreed.get((i, q + 1)) or ("yes" if a[i][q] == b[i][q] == "yes" else "no")) == "yes")
            cells.append(f"{yes / len(part):.2f}" if part else "n/a")
        lines.append(f"| {space} | {len(part)} | " + " | ".join(cells) + " |")
    if disagreements and not agreed_file.is_file():
        wb = Workbook()
        ws = wb.active
        ws.title = "Settle"
        ws.append(["Item", "Question", f"Rater {a_name}", f"Rater {b_name}", "Change", "Agreed answer (Yes or No)"])
        for i, q, x, y in disagreements:
            ws.append([i, q, x, y, key[i]["counterfactual"], ""])
        wb.save(agreed_file)
        lines += ["", f"{len(disagreements)} disagreements written to {agreed_file.name}: settle them together, fill "
                  "in the agreed answers, and score again."]
    out = OUTPUTS / "s8" / "summary.md"
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text("\n".join(lines) + "\n", encoding="utf-8")
    print("\n".join(lines))


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("step", choices=["make", "score"])
    parser.add_argument("--raters", default="A,B")
    parser.add_argument("--s6-dir", type=Path, default=OUTPUTS / "s6" / "A_full_seed42")
    args = parser.parse_args()
    make(args) if args.step == "make" else score(args)


if __name__ == "__main__":
    main()
