"""Figures of sections 12 to 20: risk scoring, multi-label, tools, the study, tests, issues and the S9 review."""
from figs_common import *


def fig_risk():
    """Section 12: the three risk scoring scripts and their outputs."""
    d = Diagram()
    H = max(fmeasure(d, 210, "fit_temperature_scaling.py", "one temperature on the validation logits"),
            fmeasure(d, 230, "construct_risk_bands_chimerge.py", "three cut points, checked over five folds"), 96)
    src = fcyl(d, 0, 0, 160, H, "Checkpoint and graphs", "constants at the top of the file")
    fit = fbox(d, 190, 0, 210, "fit_temperature_scaling.py", "one temperature on the validation logits", kind="white", h=H)
    cal = fcyl(d, 430, 0, 150, H, "calibrated_probabilities/", "validation and test")
    bands = fbox(d, 610, 0, 230, "construct_risk_bands_chimerge.py", "three cut points, checked over five folds", kind="white", h=H)
    out = fcyl(d, 870, 0, 130, H, "risk_bands_chimerge/", "four bands")
    chain(d, [src, fit, cal, bands, out])
    y2 = H + 64
    tests = [("top_k_risk_analysis.py", "risky share in the top K%"),
             ("point_biserial_correlation.py", "probability against label"),
             ("chi_square_risk_bands.py", "bands against label"),
             ("band_confidence_intervals.py", "do adjacent bands overlap?")]
    tw_, tg = 176, 12
    ht = max(max(fmeasure(d, tw_, n, b) for n, b in tests), fmeasure(d, 200, "run_all_experiments.py", "run from inside experiments/"))
    run = fbox(d, 0, y2, 200, "run_all_experiments.py", "run from inside experiments/", kind="white", h=ht)
    tb = [fbox(d, 240 + i * (tw_ + tg), y2, tw_, n, b, kind="blue", h=ht) for i, (n, b) in enumerate(tests)]
    cy = H + 32
    d.arrow([out.b(), (out.cx, cy), (run.cx, cy), (run.cx, run.y)])
    d.arrow([run.r(), tb[0].l()])
    d.label(520, cy, "the experiments read the bands and the calibrated test set", color=INK2, size=LS)
    return d.svg()


def fig_multilabel():
    """Section 13: the labelling loop and what blocks it."""
    d = Diagram()
    w, gap = 190, 36
    H = max(fmeasure(d, w, "uncertainty_selection/", "a committee picks 25 uncertain, diverse PRs"),
            fmeasure(d, w, "llm_oracle_labeling/", "three local LLMs, two of three must agree"), 96)
    inp = fcyl(d, 0, 0, 170, H, "ML_Label_Input_*.csv", "made by a recovered script")
    sel = fbox(d, 170 + gap, 0, w, "uncertainty_selection/", "a committee picks 25 uncertain, diverse PRs", kind="grey", h=H)
    lab = fbox(d, sel.right + gap, 0, w, "llm_oracle_labeling/", "three local LLMs, two of three must agree", kind="grey", h=H)
    ext = fbox(d, lab.right + gap, 0, 1000 - lab.right - gap, "extract_and_assign_labels.py", "accepted labels into the next round", kind="grey", h=H)
    chain(d, [inp, sel, lab, ext])
    cy = H + 40
    d.arrow([ext.b(), (ext.cx, cy), (sel.cx + 30, cy), (sel.cx + 30, sel.bottom)])
    d.label((sel.cx + ext.cx) / 2 + 40, cy, "next round, fifteen in all", color=INK2, size=LS)
    seed = d.box(sel.x - 10, cy + 40, w + 20, "loop_0_data: missing", "the hand-made seed was never committed", kind="red")
    d.arrow([seed.t(-40), (sel.cx - 40, sel.bottom)], color=RED)
    esc = d.box(lab.x, cy + 40, w, "HumanEscalation/", "write only: escalated PRs are lost", kind="red", h=seed.h)
    d.arrow(vh(lab.b(-40), esc.t(-40)), color=RED)
    return d.svg()


def fig_tools():
    """Section 14: each tool with what it reads and writes."""
    d = Diagram()
    rows = [("GitHub refs/pull/N/head", "fetch_pr_refs.py", "the clone: refs/prrisk/pr/<n>"),
            ("any collection", "export_collection_to_csv.py", "a CSV file"),
            ("ML_Label_Input_*", "export_collection_to_csv_flatten.py", "the CSV of section 13"),
            ("the clone, PRs_With_Files", "measure_ast_corpus.py", "the first AST corpus report"),
            ("a graph: a pickle, a MongoDB row or built now", "visualize_graph.py", "PNG drawings and a text summary")]
    w1, w2, w3 = 260, 330, 300
    H = max(max(d.measure(w1, a), fmeasure(d, w2, b), d.measure(w3, c)) for a, b, c in rows)
    H = max(H, 48)
    y = 0
    for a, b, c in rows:
        s = d.box(0, y, w1, a, kind="grey", h=H)
        t = fbox(d, w1 + 55, y, w2, b, kind="white", h=H)
        o = d.box(w1 + w2 + 110, y, w3 - 10, c, kind="grey", h=H)
        d.arrow([s.r(), t.l()])
        d.arrow([t.r(), o.l()])
        y += H + 12
    return d.svg()


def fig_study():
    """Section 15: the study's scripts by stage, left to right."""
    d = Diagram()
    cols = [("Data", "S0, S3", [("s0_freeze_split.py", "the frozen split"),
                                 ("s0_check_author_history.py", "author history check"),
                                 ("s3_damaged_files.py", "damaged files, stricter label")]),
            ("Train", "S1, S2, S9", [("run_gnn.py", "every setting and seed"),
                                     ("s2_tabular.py", "tabular baselines")]),
            ("Real PRs", "S4, S9, S10", [("real_pr.py", "smaller real PRs"),
                                    ("s4_reproduce.py", "reproduce every PR"),
                                    ("s9_checks.py", "version 6 build checks"),
                                    ("s10_damaged_lines.py", "later-fixed PR lines")]),
            ("Explain", "S5 to S8, S11", [("s5_context_swap.py", "RQ1 and RQ4 swaps"),
                                     ("s6_rq2_search.py", "RQ2 searches"),
                                     ("s7_rq3_rankers.py", "RQ3 rankings"),
                                     ("s7_counterfactual_file.py", "RQ3 file"),
                                     ("s8_rating.py", "blind rating")]),
            ("Report", "all", [("evaluate.py", "Stage 1 evaluation"),
                               ("s11_evaluate.py", "paired RQ4 evaluation"),
                               ("s11_architecture.py", "validation-only selection"),
                               ("s11_context.py", "context-swap intervals"),
                               ("export_workbook.py", "the results workbook")])]
    cw, cg = 182, 22
    bh = max(fmeasure(d, cw - 24, n, b, ts=16.5) for _, _, items in cols for n, b in items)
    tallest = max(len(items) for _, _, items in cols)
    ph = 44 + tallest * (bh + 10) + 8
    panels = []
    for i, (title, steps, items) in enumerate(cols):
        x = i * (cw + cg)
        for j, (n, b) in enumerate(items):
            fbox(d, x + 12, 44 + j * (bh + 10), cw - 24, n, b, kind="white" if j == 0 else "line", h=bh, ts=16.5)
        d.panel(x, 0, cw, ph, "grey", f"{title}  ·  {steps}", MUTED)
        panels.append((x, x + cw))
    for (a0, a1), (b0, b1) in zip(panels, panels[1:]):
        d.arrow([(a1 + 2, ph / 2), (b0 - 2, ph / 2)])
    sh = d.measure(1000, "Shared by most scripts", "common.py: paths, split, metrics   ·   trained.py: finding and loading runs   ·   real_pr.py: smaller real PRs")
    d.box(0, ph + 18, 1000, "Shared by most scripts",
          "common.py: paths, split, metrics   ·   trained.py: finding and loading runs   ·   real_pr.py: smaller real PRs",
          kind="grey", h=sh)
    return d.svg()


TEST_ROWS = [
    ("ast_pipeline", [("test_diff.py", 8, "ast", ""), ("test_nodes.py", 6, "ast", ""), ("test_parse.py", 6, "ast", ""),
                      ("test_pr_clone.py", 5, "ast", ""), ("test_prune.py", 5, "ast", ""),
                      ("test_s9_fixes.py", 51, "ast", ""), ("test_source_provider.py", 6, "ast", "")]),
    ("graph_building", [("test_code_nodes.py", 16, "v6", "ast"), ("test_legacy_builder.py", 2, "builder", "golden"),
                        ("test_pr_graph.py", 19, "v6", "builder,ast"), ("test_real_change.py", 9, "v6", "")]),
    ("graph_training", [("test_batching.py", 6, "training", ""), ("test_code_feature_groups.py", 11, "training", ""),
                        ("test_code_graph_data.py", 25, "training", "v6"), ("test_code_model.py", 17, "training", ""),
                        ("test_legacy_golden.py", 7, "training", "golden"), ("test_score_pr.py", 10, "training", "v6"),
                        ("test_token_vocabulary.py", 13, "training", ""), ("test_train_code_run.py", 11, "training", ""),
                        ("test_train_gnn_cache.py", 2, "training", ""), ("test_trained_run.py", 4, "training", "")]),
    ("graph_visualization", [("test_graph_view.py", 26, "tools", "v6,builder"),
                             ("test_visualize_graph.py", 12, "tools", "")]),
    ("study", [("test_s9.py", 27, "study", "v6"), ("test_s9_context_swap.py", 12, "study", "training,v6"),
               ("test_s10.py", 6, "study", ""),
               ("test_s11.py", 12, "study", ""), ("test_s11_context.py", 9, "study", ""),
               ("test_s11_architecture.py", 6, "study", "training"),
               ("test_s12_replay.py", 8, "study", "v6"),
               ("test_s12_localisation.py", 9, "study", "training,v6"),
               ("test_s12_candidates.py", 5, "study", "ast,v6"),
               ("test_stage1_runner.py", 2, "study", "golden")]),
]


def fig_tests():
    """Section 16: which component each test file covers."""
    d = Diagram()
    comps = [("builder", "Builder 8"), ("ast", "AST 9"), ("v6", "Version 6 10"), ("training", "Training 11"),
             ("tools", "Tools 14"), ("study", "Study 15")]
    x0, cwid = 340, 96
    xs = {c: x0 + i * cwid + cwid / 2 for i, (c, _) in enumerate(comps)}
    for c, label in comps:
        d.text(xs[c], 16, label, size=LS, weight=700, color=INK2, anchor="middle")
    d.text(950, 16, "tests", size=LS, weight=700, color=INK2, anchor="middle")
    y = 36
    rh = 25
    for suite, rows in TEST_ROWS:
        d.caps(0, y + 16, f"{suite} suite", color=MUTED)
        y += 24
        for name, n, main, also in rows:
            golden = "golden" in also
            if golden:
                d.rect(0, y - 2, 1000, rh - 2, GREY_T, None, r=4)
            d.text(12, y + 15, name, size=NS, weight=600 if golden else 400, color=INK)
            for c, _ in comps:
                cx = xs[c]
                if c == main:
                    d.circle(cx, y + 10, 6.5, GREEN if not golden else DARK)
                elif c in also.split(","):
                    d.circle(cx, y + 10, 6.5, WHITE, GREEN)
            d.text(950, y + 15, str(n), size=NS, color=INK2, anchor="middle")
            y += rh
        y += 6
    d.raw(f'<line x1="0" y1="{y}" x2="1000" y2="{y}" stroke="{LINE}" stroke-width="1"/>')
    d.text(12, y + 22, "All five suites", size=NS, weight=700, color=INK)
    d.text(950, y + 22, str(sum(n for _, rows in TEST_ROWS for _, n, _, _ in rows)), size=NS, weight=700,
           color=INK, anchor="middle")
    return d.svg()


def fig_docs():
    """Section 17: the documents by kind, and the two pieces of tooling."""
    d = Diagram()
    kinds = [("inherited/", "our reading of the inherited code"), ("design/", "what we build and why"),
             ("impl/", "research and status"), ("studies/", "studies, reports, PDFs"),
             ("presentations/", "slide material")]
    w, step = 168, 197
    H = max(fmeasure(d, w, n, b) for n, b in kinds)
    for i, (n, b) in enumerate(kinds):
        fbox(d, 16 + i * step, 42, w, n, b, kind="grey", h=H)
    d.panel(0, 0, 1000, 42 + H + 18, "grey", "docs/, indexed by docs/README.md", MUTED)
    y = 42 + H + 18 + 26
    rk = [("content.html, figures.py, report.json", "a report folder"), ("build.py", "headless Chrome, Inter, svglib.py"),
          ("A4 PDF", "beside its markdown")]
    rv = [("draft comments", "one file per comment"), ("build_review.py", "checks anchors, colours, wording"),
          ("approval, then post_review.py", "one review, verified on GitHub")]
    w2, g2 = 300, 50
    h2 = max(max(d.measure(w2, a, b) for a, b in rk), max(d.measure(w2, a, b) for a, b in rv))
    top = y + 42
    rkb = [d.box(16 + i * (w2 + g2) - i * 12, top, w2 - 20, a, b, kind="white" if i == 1 else "line", h=h2) for i, (a, b) in enumerate(rk)]
    chain(d, rkb)
    d.panel(0, y, 1000, 42 + h2 + 18, "blue", "Report kit: docs/report_kit/", BLUE_D)
    y2 = y + 42 + h2 + 18 + 26
    top2 = y2 + 42
    rvb = [d.box(16 + i * (w2 + g2) - i * 12, top2, w2 - 20, a, b, kind="white" if i == 1 else "line", h=h2) for i, (a, b) in enumerate(rv)]
    chain(d, rvb)
    d.panel(0, y2, 1000, 42 + h2 + 18, "blue", "Review skill: .claude/skills/fyp-code-review/", BLUE_D)
    return d.svg()


def fig_issues():
    """Section 19: known issues per component, open and fixed."""
    d = Diagram()
    rows = [("4  Configuration", 3, 0), ("5  Data collection", 4, 0), ("6  Labels", 8, 0), ("7  Feature extraction", 1, 0),
            ("8  Inherited builder", 4, 4), ("9  AST pipeline", 0, 13), ("10  Version 6 graphs", 0, 1),
            ("11  Training", 0, 1), ("13  Multi-label", 8, 0)]
    x0, scale, bh, gap = 250, 40, 24, 12
    d.caps(x0, 14, "open", color=RED_D)
    d.caps(x0 + 60, 14, "fixed", color=GREEN_D)
    y = 30
    for name, opened, fixed in rows:
        d.text(0, y + 17, name, size=BS, color=INK)
        if opened:
            d.rect(x0, y, opened * scale, bh, RED, None, r=4)
            d.text(x0 + opened * scale - 8, y + 17, str(opened), size=NS, weight=700, color=WHITE, anchor="end")
        if fixed:
            d.rect(x0 + opened * scale + (4 if opened else 0), y, fixed * scale, bh, GREEN, None, r=4)
            d.text(x0 + opened * scale + (4 if opened else 0) + fixed * scale - 8, y + 17, str(fixed), size=NS, weight=700,
                   color=WHITE, anchor="end")
        y += bh + gap
    d.text(0, y + 22, "28 open, 19 fixed, of 47", size=BS, weight=700, color=INK)
    return d.svg()


def fig_s9review():
    """Section 20: the S9 commits in reading order."""
    d = Diagram()
    made = [("6d70541", "Lock Stage 1", "16 files"), ("74c2a42", "AST fixes", "5 files"), ("ebecc41", "Real change", "7 files"),
            ("480a797", "Code nodes", "2 files"), ("ffcc089", "Version 6 build", "5 files")]
    planned = [("3e72e5a", "Fixes 43 to 47", "7 files"), ("241e7f5", "Loader, vocabulary", "6 files"),
               ("aaab133", "Model, training", "17 files"), ("405da60", "Study, checks", "4 files"),
               ("ebde3db", "Score one PR", "2 files"), ("377c970", "Documents", "13 files"), ("def3dd1", "Check report", "1 file")]
    w1, g1 = 176, 24
    h = max(d.measure(w1, a, b, c) for a, b, c in made)
    top = 42
    mb = [d.box(16 + i * (w1 + g1), top, w1 - 10, b, c, a, kind="blue", h=h) for i, (a, b, c) in enumerate(made)]
    chain(d, mb)
    d.panel(0, 0, 1000, top + h + 18, "blue", "25 November 2026: the first five", BLUE_D)
    y = top + h + 18 + 30
    w2, g2 = 132, 9
    h2 = max(d.measure(w2, b, c, a) for a, b, c in planned)
    pb = [d.box(16 + i * (w2 + g2), y + 42, w2, b, c, a, kind="green", h=h2) for i, (a, b, c) in enumerate(planned)]
    chain(d, pb)
    d.panel(0, y, 1000, 42 + h2 + 18, "green", "26 November 2026: the work this document reviews", GREEN_D)
    return d.svg()
