"""
S8: the blind rating of RQ2's counterfactuals (design Section 8.5).

  make    picks 60 counterfactuals found by S6, 20 from each edit space, each from a different PR within its
          space, shuffles them, and writes one workbook per rater (study/results/S8_Rating_<rater>.xlsx). A rater
          sees the PR (link and title) and the proposed change, never which search found it or whether the flag
          was correct. The key that links each item back to S6 goes to study/outputs/s8/key.csv, which is not
          committed.
  score   reads the filled workbooks and reports Cohen's kappa and the plain agreement per question. Each
          difference goes to study/results/S8_Disagreements.xlsx, with both raters' notes, where the raters write
          the answer they settle on together (written once, then only read). The share of Yes per edit space
          uses the agreed answers, as a range while differences are unsettled. Question 1 is also compared
          with S6's consistency rules. Item-level results go to study/outputs/s8/ratings.csv (read by
          export_workbook.py) and the tables to outputs/s8/summary.md.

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
EDGE = Side(style="thin", color="000000")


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
    """item -> (the three answers in lower case, the rater's note, the PR title)."""
    ws = load_workbook(path, data_only=True)["Rate"]
    out = {}
    for row in ws.iter_rows(min_row=2, values_only=True):
        if row[0]:
            out[row[0]] = ([str(v).strip().lower() if v else "" for v in row[4:7]], str(row[7] or "").strip(),
                           row[2] or "")
    return out


SETTLE = RESULTS / "S8_Disagreements.xlsx"
SETTLE_HEAD = ["Item", "PR", "PR title", "Q", "Question", "Proposed change", "Rater 1", "Rater 2", "Note, rater 1",
               "Note, rater 2", "Agreed answer", "Why"]
SETTLE_GUIDE = [
    ("How to settle the disagreements", True),
    ("Each row is an item and a question where your two answers differ. Settle them together. The agreement you "
     "reached alone (Cohen's kappa) is already recorded and does not change. The agreed answers decide the final "
     "share of Yes per edit space.", False),
    ("1. First agree how to read each question. Most differences come from two readings of a question, not from "
     "the item. Your notes show each reading. The rubric, as the raters had it:", False),
    ("Question 2. Could the author make this change before merging? Yes if the author could make it, such as "
     "rewording the description or splitting the PR. No if it changes the past or the person, such as the "
     "author's bug history.", False),
    ("Question 3. Does it say something about what the code does? Yes if the change points at the code itself. No "
     "if it is about size, wording, the author or the structure only.", False),
    ("2. Then write Yes or No in the Agreed answer column of every row, and a few words on why.", False),
    ("3. Save, and run python study/s8_rating.py score again. It reads the agreed answers from this file.", False),
]


def settled(path):
    """(item, question) -> the agreed answer, from the settle workbook once the raters have filled it in."""
    out = {}
    if path.is_file():
        for row in load_workbook(path, data_only=True)["Settle"].iter_rows(min_row=2, values_only=True):
            answer = str(row[SETTLE_HEAD.index("Agreed answer")] or "").strip().lower()
            if row[0] and answer in ("yes", "no"):
                out[(row[0], int(row[3]))] = answer
    return out


def write_settle(disagreements, a_name, b_name) -> None:
    """The settle workbook: one row per item and question where the raters differ, with both notes."""
    wb = Workbook()
    guide = wb.active
    guide.title = "How to settle"
    guide.column_dimensions["A"].width = 110
    for r, (t, bold) in enumerate(SETTLE_GUIDE, 1):
        c = guide.cell(row=r, column=1, value=t)
        c.font = Font(name=FONT, size=13 if bold else 10, bold=bold, color="5B3F99" if bold else "2B3440")
        c.alignment = Alignment(wrap_text=True, vertical="top")
        guide.row_dimensions[r].height = 22 if bold else 34
    ws = wb.create_sheet("Settle")
    head = [h.replace("rater 1", f"rater {a_name}").replace("rater 2", f"rater {b_name}")
            .replace("Rater 1", f"Rater {a_name}").replace("Rater 2", f"Rater {b_name}") for h in SETTLE_HEAD]
    for j, (h, w) in enumerate(zip(head, (7, 8, 34, 4, 30, 44, 10, 10, 50, 50, 11, 30)), 1):
        c = ws.cell(row=1, column=j, value=h)
        c.font, c.fill = Font(name=FONT, size=10, bold=True, color="2B3440"), PatternFill("solid", fgColor="B4A7D6")
        c.alignment, c.border = Alignment(wrap_text=True, vertical="center"), Border(EDGE, EDGE, EDGE, EDGE)
        ws.column_dimensions[c.column_letter].width = w
    yes_no = DataValidation(type="list", formula1='"Yes,No"', allow_blank=True)
    ws.add_data_validation(yes_no)
    for r, d in enumerate(disagreements, 2):
        values = [d["item"], int(d["pr_number"]), d["title"], d["q"], QUESTIONS[d["q"] - 1], d["counterfactual"],
                  d["a"].capitalize(), d["b"].capitalize(), d["note_a"], d["note_b"], None, None]
        for j, v in enumerate(values, 1):
            c = ws.cell(row=r, column=j, value=v)
            c.font = Font(name=FONT, size=10)
            c.alignment, c.border = Alignment(wrap_text=True, vertical="top"), Border(EDGE, EDGE, EDGE, EDGE)
        ws.cell(row=r, column=2).hyperlink = f"https://github.com/apache/kafka/pull/{int(d['pr_number'])}"
        ws.cell(row=r, column=2).font = Font(name=FONT, size=10, color="1155CC", underline="single")
        ws.cell(row=r, column=11).fill = PatternFill("solid", fgColor="FFF2CC")
        yes_no.add(ws.cell(row=r, column=11))
    ws.freeze_panes = "B2"
    ws.auto_filter.ref = f"A1:L{len(disagreements) + 1}"
    wb.active = 1
    wb.save(SETTLE)


def score(args) -> None:
    from sklearn.metrics import cohen_kappa_score

    a_name, b_name = args.raters.split(",")[:2]
    a, b = answers(rater_file(a_name)), answers(rater_file(b_name))
    key = {r["item"]: r for r in read_csv(KEY)}
    done = [i for i in key if all(a[i][0]) and all(b[i][0])]
    print(f"{len(done)} of {len(key)} items rated by both")
    agreed = settled(SETTLE)
    # S6's own verdict on each item: the consistency rules it breaks, to compare with question 1
    rules = {(e["pr_number"], e["space"], e["search"], e["counterfactual"]): e["broken_rules"]
             for e in read_csv(args.s6_dir / "edits.csv")}

    # One row per item: both raters' answers, the agreed answer ("" while a difference is unsettled), both notes.
    # Columns q*_a and q*_b hold the first and the second rater named in --raters.
    rows, disagreements = [], []
    for i in sorted(done):
        k = key[i]
        row = {c: k[c] for c in ("item", "pr_number", "space", "search", "flag", "changes", "counterfactual",
                                 "realisable", "size_driven")}
        row["broken_rules"] = rules.get((k["pr_number"], k["space"], k["search"], k["counterfactual"]), "")
        for q in range(3):
            x, y = a[i][0][q], b[i][0][q]
            row[f"q{q + 1}_a"], row[f"q{q + 1}_b"] = x, y
            row[f"q{q + 1}_agreed"] = x if x == y else agreed.get((i, q + 1), "")
            if x != y:
                disagreements.append({"item": i, "pr_number": k["pr_number"], "title": a[i][2], "q": q + 1,
                                      "counterfactual": k["counterfactual"], "a": x, "b": y, "note_a": a[i][1],
                                      "note_b": b[i][1]})
        row["note_a"], row["note_b"] = a[i][1], b[i][1]
        rows.append(row)
    out_dir = OUTPUTS / "s8"
    write_csv(out_dir / "ratings.csv", rows, list(rows[0]))

    n_settled = sum(1 for d in disagreements if (d["item"], d["q"]) in agreed)
    lines = ["# S8: blind rating of the counterfactuals", "",
             f"Generated by `study/s8_rating.py score`. {len(done)} items rated by both raters ({a_name} and "
             f"{b_name}). {len(disagreements)} answers differ, {n_settled} of them settled.", "",
             f"| Question | Cohen's kappa | Agreement | Yes, {a_name} | Yes, {b_name} | Both Yes | Differ | Settled |",
             "|---|---|---|---|---|---|---|---|"]
    for q, text in enumerate(QUESTIONS):
        x, y = [r[f"q{q + 1}_a"] for r in rows], [r[f"q{q + 1}_b"] for r in rows]
        kappa = cohen_kappa_score(x, y) if len(set(x + y)) > 1 else float("nan")
        differ = [d for d in disagreements if d["q"] == q + 1]
        lines.append(f"| {q + 1}. {text} | {kappa:.2f} | {sum(u == v for u, v in zip(x, y)) / len(x):.2f} | "
                     f"{x.count('yes')} | {y.count('yes')} | {sum(u == v == 'yes' for u, v in zip(x, y))} | "
                     f"{len(differ)} | {sum(1 for d in differ if (d['item'], d['q']) in agreed)} |")
    lines += ["", "Kappa corrects agreement for chance. When one rater gives the same answer to every item, kappa is "
              "0 however often the two agree, so read it with the agreement next to it.", "",
              "Share of Yes per edit space, from the agreed answers. While a difference is unsettled, the share is "
              "given as a range: from counting it as No to counting it as Yes.", "",
              "| Edit space | Items | " + " | ".join(f"Q{q + 1} Yes" for q in range(3)) + " |", "|---|---|---|---|---|"]
    for space in ("E1", "E2", "E3"):
        part = [r for r in rows if r["space"] == space]
        cells = []
        for q in range(3):
            yes = sum(1 for r in part if r[f"q{q + 1}_agreed"] == "yes")
            open_ = sum(1 for r in part if r[f"q{q + 1}_agreed"] == "")
            cells.append(f"{yes / len(part):.2f}" if not open_ else
                         f"{yes / len(part):.2f} to {(yes + open_) / len(part):.2f}")
        lines.append(f"| {space} | {len(part)} | " + " | ".join(cells) + " |")
    lines += ["", "Question 1 against S6's consistency rules (E1 and E2 items; agreed answers only):", "",
              "| S6's rules | Items | Raters: a real PR could look like this |", "|---|---|---|"]
    numeric = [r for r in rows if r["space"] in ("E1", "E2") and r["q1_agreed"]]
    for label, part in (("broken", [r for r in numeric if r["broken_rules"]]),
                        ("all kept", [r for r in numeric if not r["broken_rules"]])):
        lines.append(f"| {label} | {len(part)} | {sum(r['q1_agreed'] == 'yes' for r in part)} |")
    misses = [r for r in numeric if bool(r["broken_rules"]) == (r["q1_agreed"] == "yes")]
    if misses:
        lines += ["", "Where the raters and the rules differ:", ""]
        lines += [f"- {r['item']} ({r['space']}): rules {'broken' if r['broken_rules'] else 'kept'}, raters "
                  f"{r['q1_agreed']}. {r['counterfactual']}" for r in misses]
    if disagreements and not SETTLE.is_file():
        write_settle(disagreements, a_name, b_name)
        lines += ["", f"{len(disagreements)} differences written to study/results/{SETTLE.name}: settle them "
                  "together, fill in the agreed answers, and score again."]
    elif disagreements:
        missing = [d for d in disagreements if (d["item"], d["q"]) not in agreed]
        lines += ["", f"{len(missing)} differences still to settle in study/results/{SETTLE.name}."]
    out_dir.mkdir(parents=True, exist_ok=True)
    (out_dir / "summary.md").write_text("\n".join(lines) + "\n", encoding="utf-8")
    print("\n".join(lines))
    print(f"wrote {out_dir / 'ratings.csv'}")


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("step", choices=["make", "score"])
    parser.add_argument("--raters", default="A,B")
    parser.add_argument("--s6-dir", type=Path, default=OUTPUTS / "s6" / "A_full_seed42")
    args = parser.parse_args()
    make(args) if args.step == "make" else score(args)


if __name__ == "__main__":
    main()
