"""
Stage 1 results workbook: every number of the study so far, how it was derived, and what it means.

Reads the outputs of evaluate.py, s5_context_swap.py, s7_rq3_rankers.py and s2_tabular.py, and the S0
and S3 data files, and writes study/results/Stage1_Results.xlsx. Values copied from those outputs are
blue. Every summary that can be computed from them is an Excel formula (black), so each number in the
Interpretation sheet can be traced back to individual runs and PRs.

Run evaluate.py first. The workbook is written without cached values, so open it in Excel once (or
let export_workbook recalculate it through Excel with --recalc) before reading it elsewhere.

    python study/export_workbook.py --recalc
"""

from __future__ import annotations

import argparse
import datetime
import json
import subprocess
from pathlib import Path

import numpy as np
from openpyxl import Workbook
from openpyxl.styles import Alignment, Border, Font, PatternFill, Side
from openpyxl.utils import get_column_letter
from scipy.stats import wilcoxon
from sklearn.metrics import roc_auc_score

from common import DATA, OUTPUTS, REPO, STUDY, a12, bootstrap, holm, read_csv

OUT = STUDY / "results" / "Stage1_Results.xlsx"
FONT = "Arial"
BLUE = Font(name=FONT, size=10, color="0000FF")
BLACK = Font(name=FONT, size=10, color="000000")
BOLD = Font(name=FONT, size=10, bold=True)
TITLE = Font(name=FONT, size=14, bold=True)
NOTE = Font(name=FONT, size=9, italic=True, color="595959")
HEAD_FILL = PatternFill("solid", fgColor="D9D9D9")
THIN = Side(style="thin", color="BFBFBF")
BOX = Border(left=THIN, right=THIN, top=THIN, bottom=THIN)
WRAP = Alignment(wrap_text=True, vertical="top")
TOP = Alignment(vertical="top")
F3, SIGNED, PCT = "0.000", "+0.000;-0.000;0.000", "0.0%"

SHEETS = ["README", "Status", "Interpretation", "Prediction", "Paired", "RQ1_Groups", "RQ1_Profiles",
          "RQ1_Swap", "RQ3_Files", "Size_and_Label", "Selection_Check", "Data", "Author_History",
          "Derivations", "Runs", "S7_PerPR", "S7_Mask", "S0_PRs", "S0_AuthorRows"]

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
    """Small helper: write values (blue), formulas (black) and text with consistent styles."""

    def __init__(self, ws, widths):
        self.ws = ws
        for i, w in enumerate(widths, 1):
            ws.column_dimensions[get_column_letter(i)].width = w

    def put(self, row, col, value, kind="text", fmt=None, bold=False, wrap=False, box=True):
        c = self.ws.cell(row=row, column=col, value=value)
        c.font = BOLD if bold else (BLUE if kind == "in" else BLACK)
        if fmt:
            c.number_format = fmt
        c.alignment = WRAP if wrap else TOP
        if box:
            c.border = BOX
        return f"'{self.ws.title}'!${get_column_letter(col)}${row}"

    def header(self, row, names):
        for i, n in enumerate(names, 1):
            c = self.ws.cell(row=row, column=i, value=n)
            c.font, c.fill, c.border, c.alignment = BOLD, HEAD_FILL, BOX, WRAP

    def title(self, text, note=None):
        self.ws.cell(row=1, column=1, value=text).font = TITLE
        if note:
            c = self.ws.cell(row=2, column=1, value=note)
            c.font = NOTE

    def note(self, row, text):
        c = self.ws.cell(row=row, column=1, value=text)
        c.font = NOTE


def ev(*parts):
    """Evidence formula: strings stay literal, (ref, format) pairs become TEXT(ref, format)."""
    out = []
    for p in parts:
        if isinstance(p, tuple):
            out.append(f'TEXT({p[0]},"{p[1]}")')
        else:
            out.append('"' + p.replace('"', '""') + '"')
    return "=" + "&".join(out)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--recalc", action="store_true", help="recalculate and save through Excel (Windows)")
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
    ws["Prediction"].freeze_panes = "B5"

    # ------------------------------------------------------------------ Paired comparisons
    Q = Sheet(ws["Paired"], [34, 34, 14, 10, 10, 30])
    Q.title("Paired comparisons of ROC-AUC",
            "Same test PRs for both models. Difference: formula over the Prediction sheet. Blue interval: paired 95% "
            "bootstrap from summary.json.")
    Q.header(4, ["Model", "Against", "Difference in ROC-AUC", "95% low", "95% high", "Verdict"])
    for i, c in enumerate(summary["paired"]):
        r = 5 + i
        Q.put(r, 1, c["model"], bold=True)
        Q.put(r, 2, c["against"])
        d = Q.put(r, 3, (f"=INDEX(Prediction!$E${first_pred}:$E${last_pred},MATCH(A{r},Prediction!$A${first_pred}:$A${last_pred},0))"
                         f"-INDEX(Prediction!$E${first_pred}:$E${last_pred},MATCH(B{r},Prediction!$A${first_pred}:$A${last_pred},0))"),
                  "f", SIGNED)
        lo = Q.put(r, 4, c["ci"][0], "in", SIGNED)
        hi = Q.put(r, 5, c["ci"][1], "in", SIGNED)
        Q.put(r, 6, (f'=IF(AND(D{r}>0,E{r}>0),IF(C{r}>=0.02,"Clearly better","Better, but below the 0.02 bar"),'
                     f'IF(AND(D{r}<0,E{r}<0),IF(C{r}<=-0.02,"Clearly worse","Worse, but below the 0.02 bar"),'
                     f'"No clear difference"))'), "f")
        ref[("paired", c["model"], c["against"])] = {"d": d, "lo": lo, "hi": hi}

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
                     f'IF(AND(G{r}<0,H{r}<0),IF(F{r}<=-0.02,"Clear drop","Drop below the 0.02 bar"),"No clear change"))'), "f")
        G.put(r, 10, mean_f("recall_at_20_effort", fam, model, setting), "f", F3)
        G.put(r, 11, f'=J{r}-{mean_f("recall_at_20_effort", fam, model, "full")[1:]}', "f", SIGNED)
        G.put(r, 12, a["change_ci"]["recall_at_20_effort"][0], "in", SIGNED)
        G.put(r, 13, a["change_ci"]["recall_at_20_effort"][1], "in", SIGNED)
        ref[("group", model, setting)] = {"auc": auc, "chg": chg, "lo": lo, "hi": hi}
    ws["RQ1_Groups"].freeze_panes = "C5"
    gains = {row["group"]: float(row["share_of_gain"]) for row in read_csv(OUTPUTS / "tabular" / "xgb_group_gain.csv")}
    r0 = 6 + len(summary["ablation"])
    G.note(r0, "XGBoost share of total gain by group (full model, all seeds), from study/outputs/tabular/xgb_group_gain.csv:")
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
                          f'"No clear false-flag gap"))'), "f", wrap=True)
            ref[("pp", pid, m)] = {"fg": fg, "flo": flo, "fhi": fhi, "ex": ex, "fl_g": fl_g, "fl_o": fl_o,
                                   "bs_g": bs_g, "bs_o": bs_o, "tg": tg}
            r += 1
        r += 1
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
            S.ws.cell(row=r, column=1, value=f"Model {config}, {block}").font = BOLD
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

    # ------------------------------------------------------------------ RQ3 (S7)
    per_pr = read_csv(OUTPUTS / "s7" / "A_full" / "per_pr.csv")
    s7cols = ["seed", "pr_number", "n_files", "n_damaged", "prob", "gnnexplainer_hit1", "gnnexplainer_hit3",
              "gnnexplainer_rr", "largest_hit1", "largest_hit3", "largest_rr", "random_hit1", "random_hit3", "random_rr"]
    W = Sheet(ws["S7_PerPR"], [7, 10, 8, 10, 9] + [12] * 9)
    W.header(1, s7cols)
    for i, row in enumerate(per_pr, 2):
        for j, c in enumerate(s7cols, 1):
            W.put(i, j, num(row[c]), "in", box=False)
    ws["S7_PerPR"].freeze_panes = "A2"
    plast = len(per_pr) + 1
    PL = {c: get_column_letter(i) for i, c in enumerate(s7cols, 1)}

    def prng(c):
        return f"S7_PerPR!${PL[c]}$2:${PL[c]}${plast}"

    F = Sheet(ws["RQ3_Files"], [14, 8, 8, 11, 11, 11, 11, 11, 11, 11, 11, 11, 11, 11])
    F.title("RQ3: do the current model's explanations reach the damaged files? (model A)",
            "Flagged buggy test PRs with damaged files and at least two changed files, five seeds. Means over (PR, seed) "
            "pairs: formulas over S7_PerPR. Random: exact expectation. Lift = hit@1 divided by random hit@1.")
    F.header(4, ["Changed files", "From", "To", "(PR, seed) pairs", "hit@1 GNNExplainer", "hit@1 largest file",
                 "hit@1 random", "hit@3 GNNExplainer", "hit@3 largest file", "hit@3 random", "MRR GNNExplainer",
                 "MRR largest file", "MRR random", "Lift GNNExplainer", "Lift largest file"])
    bins = [("all", 2, 100000), ("2 to 3", 2, 3), ("4 to 8", 4, 8), ("9 to 20", 9, 20), ("21 or more", 21, 100000)]
    for i, (label, lo_, hi_) in enumerate(bins):
        r = 5 + i
        F.put(r, 1, label, bold=True)
        F.put(r, 2, lo_, "in", "0")
        F.put(r, 3, hi_, "in", "0")
        cond = f'{prng("n_files")},">="&B{r},{prng("n_files")},"<="&C{r}'
        F.put(r, 4, f"=COUNTIFS({cond})", "f", "0")
        for j, c in enumerate(["gnnexplainer_hit1", "largest_hit1", "random_hit1", "gnnexplainer_hit3", "largest_hit3",
                               "random_hit3", "gnnexplainer_rr", "largest_rr", "random_rr"], 5):
            cell = F.put(r, j, f"=AVERAGEIFS({prng(c)},{cond})", "f", F3)
            ref[("s7", label, c)] = cell
        F.put(r, 14, f"=E{r}/G{r}", "f", "0.00")
        F.put(r, 15, f"=F{r}/G{r}", "f", "0.00")
        ref[("s7", label, "lift_g")] = f"'RQ3_Files'!$N${r}"
        ref[("s7", label, "lift_l")] = f"'RQ3_Files'!$O${r}"
    gx = np.array([float(p["gnnexplainer_hit1"]) for p in per_pr])
    lg = np.array([float(p["largest_hit1"]) for p in per_pr])
    r = 12
    F.note(r - 1, "Blue: computed in export_workbook.py from S7_PerPR (1,000 bootstrap resamples, seed 0).")
    F.header(r, ["Ranker", "hit@1 95% low", "hit@1 95% high"])
    for i, (label, v) in enumerate((("GNNExplainer", gx), ("Largest file", lg))):
        lo_, hi_ = bootstrap(lambda idx, v=v: float(v[idx].mean()), len(v))
        F.put(r + 1 + i, 1, label, bold=True)
        F.put(r + 1 + i, 2, lo_, "in", F3)
        F.put(r + 1 + i, 3, hi_, "in", F3)
    rr_g = np.array([float(p["gnnexplainer_rr"]) for p in per_pr])
    rr_l = np.array([float(p["largest_rr"]) for p in per_pr])
    rr_r = np.array([float(p["random_rr"]) for p in per_pr])
    tests = {"GNNExplainer vs largest file": (rr_g, rr_l), "GNNExplainer vs random": (rr_g, rr_r),
             "Largest file vs random": (rr_l, rr_r)}
    pvals = {k: wilcoxon(x, y).pvalue for k, (x, y) in tests.items()}
    adj = holm(pvals)
    r = 17
    F.header(r, ["Comparison of reciprocal ranks", "Wilcoxon p (Holm)", "A12"])
    for i, (k, (x, y)) in enumerate(tests.items()):
        F.put(r + 1 + i, 1, k, bold=True)
        F.put(r + 1 + i, 2, adj[k], "in", "0.0E+00")
        F.put(r + 1 + i, 3, a12(x, y), "in", "0.00")
    F.ws.column_dimensions["A"].width = 30

    mask = read_csv(OUTPUTS / "s7" / "A_full" / "mask_share.csv")
    mcols = ["seed", "pr_number"] + [f"share_{t}" for t in ("pr", "author", "commit", "file")] + \
            [f"per_node_{t}" for t in ("pr", "author", "commit", "file")]
    M = Sheet(ws["S7_Mask"], [7, 10] + [13] * 8)
    M.header(1, mcols)
    for i, row in enumerate(mask, 2):
        for j, c in enumerate(mcols, 1):
            M.put(i, j, num(row.get(c)), "in", box=False)
    mlast = len(mask) + 1
    r = 23
    F.header(r, ["Node type", "Share of all mask weight", "Mean mask per node"])
    for i, t in enumerate(("pr", "author", "commit", "file")):
        F.put(r + 1 + i, 1, t, bold=True)
        sc = get_column_letter(mcols.index(f"share_{t}") + 1)
        pc = get_column_letter(mcols.index(f"per_node_{t}") + 1)
        F.put(r + 1 + i, 2, f"=AVERAGE(S7_Mask!${sc}$2:${sc}${mlast})", "f", F3)
        ref[("mask", t)] = F.put(r + 1 + i, 3, f"=AVERAGE(S7_Mask!${pc}$2:${pc}${mlast})", "f", F3)
    F.note(r + 6, "The share grows with the number of nodes of a type. The mean per node compares one author node with one "
                  "file node. File occlusion and the counterfactual file need S4 and are not run yet.")

    # ------------------------------------------------------------------ Size bins and stricter label
    Z = Sheet(ws["Size_and_Label"], [34, 10, 10, 10, 10, 4, 34, 10, 10, 12, 14])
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

    D = Sheet(ws["Data"], [34, 12, 12, 12, 12, 40])
    D.title("Data: the frozen Kafka split, damaged files and the stricter label",
            "Formulas over S0_PRs (one row per PR, from study/data/kafka_prs.csv and kafka_strict_label.csv).")
    D.header(4, ["", "Train", "Validation", "Test", "All"])
    for j, split in enumerate(("train", "val", "test"), 2):
        col = get_column_letter(j)
        D.put(5, j, f'=COUNTIF({xr("split")},"{split}")', "f", "0")
        D.put(6, j, f'=COUNTIFS({xr("split")},"{split}",{xr("label")},1)/{col}5', "f", PCT)
        D.put(7, j, f'=COUNTIFS({xr("split")},"{split}",{xr("first_time")},1)/{col}5', "f", PCT)
        D.put(8, j, min(p["created_at"][:10] for p in prs if p["split"] == split), "in")
        D.put(9, j, max(p["created_at"][:10] for p in prs if p["split"] == split), "in")
    D.put(5, 5, "=SUM(B5:D5)", "f", "0")
    D.put(6, 5, f'=COUNTIF({xr("label")},1)/E5', "f", PCT)
    D.put(7, 5, f'=COUNTIF({xr("first_time")},1)/E5', "f", PCT)
    for r, label in ((5, "PRs"), (6, "Buggy share"), (7, "First-time authors"), (8, "First PR created"),
                     (9, "Last PR created")):
        D.put(r, 1, label, bold=True)
    D.put(11, 1, "Buggy PRs", bold=True)
    D.put(11, 2, f'=COUNTIF({xr("label")},1)', "f", "0")
    D.put(12, 1, "Buggy PRs with damaged-file ground truth", bold=True)
    D.put(12, 2, f'=COUNTIFS({xr("label")},1,{xr("has_damaged_files")},1)', "f", "0")
    ref["coverage"] = D.put(12, 3, "=B12/B11", "f", PCT)
    D.put(13, 1, "Buggy PRs kept by the stricter label", bold=True)
    D.put(13, 2, f'=COUNTIFS({xr("label")},1,{xr("strict_keep")},1)', "f", "0")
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
            "Evidence cells are live formulas over the other sheets. RQ2 (counterfactuals) has not been run yet, so these "
            "findings cover RQ1 and the first part of RQ3.")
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
    if has(("group", "A", "no_process"), ("group", "xgb", "no_process"), ("group", "lr", "no_process")):
        process_parts += [" All process inputs removed at once: "] + gpart("A", "no_process", "GNN A ") + \
                         gpart("xgb", "no_process", ", XGBoost ") + gpart("lr", "no_process", ", logistic regression ") + ["."]
        process_caveat = "Process inputs are tested one group at a time and all together."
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
         "One project (Kafka). SZZ labels favour large changes, but the stricter label gives the same picture (F12)."),
        ("F2", "RQ1 (a, b)",
         "Keeping only the size inputs costs the GNN nothing, and removing them costs little.",
         ev("GNN A, only size kept: ", (grp("A", "size_only")["chg"], SIGNED), " [", (grp("A", "size_only")["lo"], SIGNED), ", ",
            (grp("A", "size_only")["hi"], SIGNED), "]. Size removed: ", (grp("A", "no_size")["chg"], SIGNED), " [",
            (grp("A", "no_size")["lo"], SIGNED), ", ", (grp("A", "no_size")["hi"], SIGNED), "]."),
         "Size is also carried by the test and change-shape inputs, so removing the size group does not remove size.",
         "Size must be controlled in every comparison: the size-only floor and results within size bins.",
         "The graph's shape (one node per file) also carries size."),
        ("F3", "RQ1 (a, b)",
         "No process input is needed for ranking PRs: removing any process group leaves ROC-AUC about the same.",
         ev(*process_parts),
         "Who wrote a change, how it was put together and how it is described add little to ranking beyond size. "
         "The label leak in the author inputs (F14) therefore does not inflate these results.",
         "Weakens the case for process inputs in the model (decision M2 and the two-head review).",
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
        ("F13", "RQ3",
         "GNNExplainer's file ranking barely beats random and is far below simply picking the largest file.",
         ev("hit@1: GNNExplainer ", (ref[("s7", "all", "gnnexplainer_hit1")], F3), ", largest file ",
            (ref[("s7", "all", "largest_hit1")], F3), ", random ", (ref[("s7", "all", "random_hit1")], F3), " (lift ",
            (ref[("s7", "all", "lift_g")], "0.00"), " vs ", (ref[("s7", "all", "lift_l")], "0.00"), "). Mean mask per node: file ",
            (ref[("mask", "file")], F3), ", author ", (ref[("mask", "author")], F3), "."),
         "The explanation cannot point at the damaged files, because the model does not use files (F8). Its mask is "
         "almost flat across node types.",
         "Supports M1 and M4: the model must see inside files, and the damaged files work as an answer key. "
         "File occlusion and the counterfactual file still need S4.",
         ev("In PRs with 9 to 20 files GNNExplainer is below random: ", (ref[("s7", "9 to 20", "gnnexplainer_hit1")], F3),
            " vs ", (ref[("s7", "9 to 20", "random_hit1")], F3), ".")),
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
    for i, row in enumerate(findings):
        r = 5 + i
        for j, v in enumerate(row, 1):
            I.put(r, j, v, "f" if isinstance(v, str) and v.startswith("=") else "text", bold=(j == 1), wrap=True)
    r = 6 + len(findings)
    ws["Interpretation"].cell(row=r, column=1, value="What Stage 1 says so far about each methodology decision").font = BOLD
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
         "Not tested yet. RQ2 (S4, S6, S8) has not been run.", "Open"),
        ("M4", "Judge explanations against the damage a later fix changed",
         ev("The answer key covers ", (ref["coverage"], "0.0%"), " of buggy PRs and separates the rankers clearly (F13)."),
         "Supported"),
    ]
    for i, (code, decision, evidence, reading) in enumerate(decisions):
        rr = r + 2 + i
        I.put(rr, 1, code, bold=True)
        I.put(rr, 3, decision, wrap=True)
        I.put(rr, 4, evidence, "f" if evidence.startswith("=") else "text", wrap=True)
        I.put(rr, 5, reading, wrap=True)
    ws["Interpretation"].freeze_panes = "C5"

    # ------------------------------------------------------------------ Status
    T = Sheet(ws["Status"], [9, 46, 16, 34, 52])
    T.title("Stage 1 status against the study plan", "Order of work: docs/studies/EMPIRICAL_STUDY_DESIGN.md, Section 13.")
    T.header(4, ["Step", "What", "Status", "Output", "Note"])
    steps = [
        ("S0", "Freeze the Kafka split, check author-history timing", "Done", "study/splits, study/data", "Run 19 October 2026"),
        ("S1", "Build graphs and retrain the inherited model, A and B, 5 seeds", "Done", "study/outputs/gnn",
         "A on 20 October, B on 23 October 2026 (first B attempt failed on a full disk)"),
        ("S2", "Tabular baselines and group ablations, Kafka", "Done", "study/outputs/tabular", ""),
        ("S2", "Tabular baselines, Camel (PR and author numbers)", "Not started", "", "Camel has no file data yet"),
        ("S3", "Damaged files and the stricter label", "Done", "study/data", ""),
        ("S4", "Recompute the inputs of real smaller PRs, plus the reproduce-the-original test", "Not started", "",
         "Needed for RQ2 (edit space E3) and RQ3 file occlusion"),
        ("S5", "Context swap and node-type occlusion", "Done for A and B", "study/outputs/s5", ""),
        ("S6", "RQ2 searches in three edit spaces", "Not started", "", "Needs S4"),
        ("S7", "RQ3 file rankings", "Partly done", "study/outputs/s7",
         "GNNExplainer, largest file and random done. File occlusion and the counterfactual file need S4"),
        ("S8", "Blind rating of counterfactuals", "Not started", "", "Needs S6"),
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
        ("Extra", "Rerun with checkpoints chosen by validation ROC-AUC", "Optional", "", "F13 found no epoch effect"),
        ("Report", "Stage 1 report", "After S6, S7 and S8", "", "Needs RQ2 and the rest of RQ3"),
    ]
    for i, row in enumerate(steps):
        for j, v in enumerate(row, 1):
            T.put(5 + i, j, v, bold=(j == 1), wrap=True)

    # ------------------------------------------------------------------ Derivations
    V = Sheet(ws["Derivations"], [30, 90, 34])
    V.title("How every number is derived")
    V.header(3, ["Item", "Definition and procedure", "Code"])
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
        ("File rankers", "GNNExplainer: learned node mask on file nodes (200 steps, explaining the buggy class). Largest "
                         "file: churn. Random: exact expectation. Ties broken at random (20 draws) and averaged. PRs "
                         "with one changed file left out.", "s7_rq3_rankers.py"),
        ("hit@1, hit@3, MRR", "Whether the top file, or one of the top three, is damaged. MRR: mean of 1 / rank of the "
                              "first damaged file.", "s7_rq3_rankers.py"),
        ("Random expectation", "With d damaged files among n: hit@1 = d/n, hit@3 = 1 - C(n-d,3)/C(n,3), "
                               "MRR = sum over k of C(n-k,d-1)/C(n,d)/k.", "s7_rq3_rankers.random_expectation"),
        ("Lift", "hit@1 divided by the random hit@1 of the same PRs.", "RQ3_Files sheet"),
        ("Wilcoxon, Holm, A12", "Paired Wilcoxon signed-rank test on reciprocal ranks, Holm correction over the three "
                                "comparisons, Vargha and Delaney's A12 effect size.", "common.holm, common.a12"),
        ("Author-history leak", "For each PR, the author's earlier PRs counted as buggy whose first fix came after the PR "
                                "was created, and earlier PRs counted as clean less than two years after their merge.",
         "s0_check_author_history.py"),
    ]
    for i, (item, text, code) in enumerate(derivations):
        V.put(4 + i, 1, item, bold=True, wrap=True)
        V.put(4 + i, 2, text, wrap=True)
        V.put(4 + i, 3, code, wrap=True)

    # ------------------------------------------------------------------ README
    U = Sheet(ws["README"], [26, 100])
    U.title("Stage 1 results workbook (empirical study)")
    rows = [
        ("Generated", datetime.date.today().isoformat()),
        ("Code version", f"git {sha} (study code may include uncommitted changes)"),
        ("Rebuild", "python study/evaluate.py, then python study/export_workbook.py --recalc"),
        ("Colour", "Blue: values copied from the study outputs (each sheet names its source). Black: Excel formulas."),
        ("Scope", "Stage 1 so far: RQ1 for models A and B and the tabular baselines, with process inputs covered as a "
                  "whole once the no_process settings and the process swap have run (see Status). RQ3 partly. RQ2 not run."),
        ("Status", "Where each step of the plan stands."),
        ("Interpretation", "Findings with live evidence, what they mean, and what they mean for the methodology."),
        ("Prediction", "Every model on the test split."),
        ("Paired", "Differences between models on the same PRs."),
        ("RQ1_Groups", "Removing or keeping feature groups (GNN A, GNN B, XGBoost, logistic regression)."),
        ("RQ1_Profiles", "Error rates by process profile: first-time author, prior bug rate, core contributor, commits, "
                         "description length, bug-fix flag."),
        ("RQ1_Swap", "Context swap and node-type occlusion (models A and B)."),
        ("RQ3_Files", "File rankings against the damaged files (model A)."),
        ("Size_and_Label", "Results within size quartiles and under the stricter label."),
        ("Selection_Check", "Whether the epoch kept by early stopping matters."),
        ("Data", "The split, damaged-file coverage and the stricter label."),
        ("Author_History", "The S0 check of the author-history inputs."),
        ("Derivations", "Definitions and procedures behind every number."),
        ("Runs, S7_PerPR, S7_Mask, S0_PRs, S0_AuthorRows", "Raw rows the formulas read."),
    ]
    for i, (k, v) in enumerate(rows):
        U.put(3 + i, 1, k, bold=True, box=False)
        U.put(3 + i, 2, v, wrap=True, box=False)

    OUT.parent.mkdir(parents=True, exist_ok=True)
    wb.save(OUT)
    print(f"wrote {OUT}")

    if args.recalc:
        recalc_with_excel(OUT)


def recalc_with_excel(path: Path) -> None:
    """Open the workbook in Excel, recalculate every formula, save, and report any error values."""
    # Excel through PowerShell's COM bridge, so no extra Python package is needed.
    script = (
        "$xl = New-Object -ComObject Excel.Application; $xl.Visible = $false; $xl.DisplayAlerts = $false; "
        f"try {{ $wb = $xl.Workbooks.Open('{path.resolve()}'); $xl.CalculateFull(); "
        "foreach ($ws in $wb.Worksheets) { $null = $ws.UsedRange.Rows.AutoFit() }; $wb.Save(); $wb.Close($false) } "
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
    for ws in load_workbook(path, data_only=True).worksheets:
        for row in ws.iter_rows():
            for c in row:
                if isinstance(c.value, str) and c.value.startswith("#"):
                    errors.append(f"{ws.title}!{c.coordinate} {c.value}")
    print(f"recalculated in Excel, error cells: {len(errors)}")
    for e in errors[:20]:
        print("  ", e)


if __name__ == "__main__":
    main()
