"""Figures of the Stage 1 results report, drawn with svglib in the report kit's design system.

Every number comes from study/results/Stage1_Results.xlsx as built on 23 November 2026 (study code at git
6f0a623). The sheet each figure reads is named above it. The numbers are written out here because the run
outputs behind the workbook are not committed.

Colour carries the report's meaning: blue is the model and its explanations, grey the baselines, green a good
or realistic outcome, red an impossible one, amber the author and process side.
"""
from svglib import (Diagram, wrap, tw, BS, NS, LS, INK, INK2, MUTED, FAINT, LINE, BLUE, BLUE_D, BLUE_T, AMBER,
                    GREEN, GREEN_D, RED, GREY_T, WHITE)


def _legend(d, x, y, items):
    """One row of legend squares: (label, fill, stroke). Returns the x after the last item."""
    for label, fill, stroke in items:
        d.rect(x, y - 12, 15, 15, fill, stroke, sw=1.4, r=3)
        d.text(x + 22, y, label, size=NS, color=INK)
        x += 22 + tw(label, NS) + 26
    return x


# --------------------------------------------------------------------------- Prediction sheet
def fig_auc():
    """ROC-AUC with its 95% interval, against the size-only model and the 0.02 bar around it."""
    d = Diagram()
    d.caps(0, 14, "ROC-AUC on the 880 test PRs: mean of five seeds, with its 95% interval")
    rows = [("GNN A: the inherited model, 41 inputs", 0.7362, 0.7035, 0.7675, BLUE, BLUE_D),
            ("GNN B: with CodeBERT and a sibling PR", 0.7379, 0.7065, 0.7688, BLUE, BLUE_D),
            ("XGBoost on the same 41 inputs", 0.7482, 0.7172, 0.7786, FAINT, INK2),
            ("Logistic regression, same inputs", 0.7576, 0.7251, 0.7897, FAINT, INK2),
            ("Size only: churn, files, commits", 0.7344, 0.7013, 0.7658, INK2, INK)]
    x0, x1, v0, v1 = 390, 985, 0.68, 0.80

    def X(v):
        return x0 + (v - v0) / (v1 - v0) * (x1 - x0)

    top, step = 58, 46
    last = top + step * (len(rows) - 1)
    size = 0.7344
    d.rect(X(size - 0.02), top - 26, X(size + 0.02) - X(size - 0.02), last - top + 52, GREY_T, None, r=4,
           layer="panel")
    d.raw(f'<line x1="{X(size):.1f}" y1="{top - 26}" x2="{X(size):.1f}" y2="{last + 26}" stroke="{INK2}" '
          'stroke-width="1.3" stroke-dasharray="5 4"/>')
    for i, (label, v, lo, hi, fill, stroke) in enumerate(rows):
        y = top + step * i
        d.text(0, y + 6, label, size=BS, weight=600 if i == 0 else 400, color=INK)
        d.raw(f'<line x1="{X(lo):.1f}" y1="{y}" x2="{X(hi):.1f}" y2="{y}" stroke="{stroke}" stroke-width="2.4"/>')
        for e in (lo, hi):
            d.raw(f'<line x1="{X(e):.1f}" y1="{y - 7}" x2="{X(e):.1f}" y2="{y + 7}" stroke="{stroke}" '
                  'stroke-width="2.4"/>')
        d.circle(X(v), y, 7, fill, stroke, sw=1.6)
        d.text(X(hi) + 10, y + 5, f"{v:.3f}", size=NS, weight=600, color=INK)
    axis = last + 30
    d.raw(f'<line x1="{x0}" y1="{axis}" x2="{x1}" y2="{axis}" stroke="{FAINT}" stroke-width="1.2"/>')
    for t in (0.68, 0.70, 0.72, 0.74, 0.76, 0.78, 0.80):
        d.raw(f'<line x1="{X(t):.1f}" y1="{axis}" x2="{X(t):.1f}" y2="{axis + 6}" stroke="{FAINT}" '
              'stroke-width="1.2"/>')
        d.text(X(t), axis + 24, f"{t:.2f}", size=LS, color=MUTED, anchor="middle")
    d.text(X(size), axis + 50, "Grey band: within 0.02 of the size-only model (dashed), too small to call",
           size=NS, color=MUTED, anchor="middle")
    return d.svg()


# --------------------------------------------------------------------------- RQ1_Profiles sheet
def fig_profiles():
    """How much more often each model falsely flags a process profile than the size-only model does."""
    d = Diagram()
    models = [("GNN A", BLUE), ("GNN B", BLUE_D), ("XGBoost", FAINT), ("Logistic regression", INK2)]
    x = _legend(d, 0, 18, [(m, c, c) for m, c in models])
    _legend(d, x, 18, [("outline: no clear gap", WHITE, INK2)])
    # (profile, test PRs in the profile, of how many, [(gap beyond size only, clear?) for the four models])
    profiles = [
        ("Author's prior bug rate is 0.5 or more", 238, 804,
         [(0.197, True), (0.193, True), (0.141, True), (0.226, True)]),
        ("Not a core contributor", 222, 880, [(0.117, True), (0.170, True), (0.048, False), (0.165, True)]),
        ("First-time author", 66, 880, [(0.121, False), (0.292, True), (0.046, False), (0.370, True)]),
        ("Marked as a bug fix", 440, 880, [(0.034, False), (0.050, False), (-0.016, False), (0.018, False)]),
        ("Description of 34 words or fewer", 193, 880,
         [(-0.106, True), (-0.071, True), (-0.090, True), (-0.122, True)]),
        ("6 or more commits", 236, 880, [(-0.141, False), (-0.157, False), (-0.128, False), (-0.137, False)]),
    ]
    zero, k = 600, 880           # x of zero, units per 1.0 of gap
    bar, gap, group = 12, 3, 4 * 15 + 22
    y0 = 46
    for i, (name, n, of, vals) in enumerate(profiles):
        gy = y0 + i * group
        lines = wrap(name, 360, BS, 600)
        for j, line in enumerate(lines):
            d.text(0, gy + 15 + 19 * j, line, size=BS, weight=600, color=INK)
        d.text(0, gy + 15 + 19 * len(lines), f"{n} of {of} test PRs", size=NS, color=MUTED)
        for j, ((v, clear), (_, col)) in enumerate(zip(vals, models)):
            by = gy + j * 15
            w = max(abs(v) * k, 1.5)
            bx = zero if v >= 0 else zero - w
            d.rect(bx, by, w, bar, col if clear else WHITE, col, sw=1.3, r=2)
            text = f"{v:+.2f}"
            if v >= 0:
                d.text(zero + w + 6, by + 11, text, size=LS, color=INK2)
            else:
                d.text(zero - w - 6, by + 11, text, size=LS, color=INK2, anchor="end")
    bottom = y0 + len(profiles) * group - 14
    d.raw(f'<line x1="{zero}" y1="{y0 - 8}" x2="{zero}" y2="{bottom}" stroke="{INK2}" stroke-width="1.3"/>')
    d.text(zero - 12, bottom + 22, "fewer false flags than size explains", size=NS, color=MUTED, anchor="end")
    d.text(zero + 12, bottom + 22, "more false flags than size explains", size=NS, color=MUTED)
    return d.svg()


# --------------------------------------------------------------------------- RQ2_Counterfactuals sheet
def fig_rq2():
    """What the greedy search finds for the 200 flagged PRs, per edit space."""
    d = Diagram()
    kinds = [("Realisable", GREEN, GREEN, WHITE),
             ("Breaks no rule, but changes the author's history or a link", BLUE_T, BLUE, INK),
             ("Impossible: breaks a rule every real PR obeys", RED, RED, WHITE),
             ("None found within 2,000 model calls", GREY_T, FAINT, INK2)]
    x = _legend(d, 0, 18, [(k[0], k[1], k[2]) for k in kinds[:2]])
    _legend(d, 0, 46, [(k[0], k[1], k[2]) for k in kinds[2:]])
    rows = [("E1 Anything", [23, 1, 131, 45]), ("E2 Changeable numbers", [45, 0, 112, 43]),
            ("E3 Real smaller PRs", [128, 0, 0, 72])]
    bx0, bw, bh = 250, 740, 44
    y0 = 78
    for i, (name, counts) in enumerate(rows):
        y = y0 + i * (bh + 22)
        d.text(0, y + 28, name, size=BS, weight=600, color=INK)
        x = bx0
        for n, (_, fill, stroke, textcol) in zip(counts, kinds):
            if not n:
                continue
            w = bw * n / 200
            d.rect(x, y, w, bh, fill, stroke, sw=1.2, r=3)
            if w > 70:
                d.text(x + w / 2, y + 28, f"{n}  ({n / 2:.0f}%)", size=NS, weight=600, color=textcol,
                       anchor="middle")
            x += w
    axis = y0 + len(rows) * (bh + 22) - 8
    for t in (0, 50, 100, 150, 200):
        tx = bx0 + bw * t / 200
        d.raw(f'<line x1="{tx:.1f}" y1="{axis}" x2="{tx:.1f}" y2="{axis + 6}" stroke="{FAINT}" stroke-width="1.2"/>')
        d.text(tx, axis + 24, f"{t} PRs", size=LS, color=MUTED, anchor="end" if t == 200 else "middle")
    d.raw(f'<line x1="{bx0}" y1="{axis}" x2="{bx0 + bw}" y2="{axis}" stroke="{FAINT}" stroke-width="1.2"/>')
    return d.svg()


# --------------------------------------------------------------------------- RQ2_Counterfactuals sheet, S8
def fig_rating():
    """Share of Yes per edit space and question, from the answers the two raters agreed on."""
    d = Diagram()
    qs = [("1. Could a real pull request look like this?", BLUE, BLUE_D),
          ("2. Could the author make this change before merging?", AMBER, AMBER),
          ("3. Does it say something about what the code does?", GREEN, GREEN_D)]
    for i, (label, fill, stroke) in enumerate(qs):
        _legend(d, 0, 18 + 26 * i, [(label, fill, stroke)])
    spaces = [("E1 Anything", [5, 10, 0]), ("E2 Changeable numbers", [35, 35, 0]),
              ("E3 Real smaller PRs", [100, 75, 0])]
    base, scale = 110 + 220, 2.2
    gw, bw, bg = 1000 / 3, 74, 14
    d.raw(f'<line x1="0" y1="{base - 50 * scale}" x2="1000" y2="{base - 50 * scale}" stroke="{LINE}" '
          'stroke-width="1" stroke-dasharray="4 4"/>')
    d.label(998, base - 50 * scale + 5, "50%", color=MUTED, anchor="end", size=LS)
    for g, (name, vals) in enumerate(spaces):
        gx = g * gw + (gw - (3 * bw + 2 * bg)) / 2
        for j, (v, (_, fill, stroke)) in enumerate(zip(vals, qs)):
            x = gx + j * (bw + bg)
            h = v * scale
            if v:
                d.rect(x, base - h, bw, h, fill, stroke, sw=1.2, r=4)
            d.text(x + bw / 2, base - h - 9, f"{v}%", size=BS, weight=600, color=INK, anchor="middle")
        d.text(g * gw + gw / 2, base + 26, name, size=BS, weight=600, color=INK2, anchor="middle")
        d.text(g * gw + gw / 2, base + 46, "20 items", size=NS, color=MUTED, anchor="middle")
    d.raw(f'<line x1="0" y1="{base}" x2="1000" y2="{base}" stroke="{INK2}" stroke-width="1.2"/>')
    return d.svg()


# --------------------------------------------------------------------------- RQ3_Files sheet
def fig_rq3():
    """hit@1 of each ranker by the number of files the PR changed."""
    d = Diagram()
    methods = [("GNNExplainer", BLUE, BLUE), ("File occlusion", BLUE_D, BLUE_D), ("Largest file", INK2, INK2),
               ("Random (exact)", GREY_T, FAINT)]
    _legend(d, 0, 18, methods)
    bins = [("All", "305 PRs", [0.310, 0.374, 0.598, 0.291]),
            ("2 to 3 files", "68 PRs", [0.582, 0.760, 0.816, 0.520]),
            ("4 to 8 files", "90 PRs", [0.386, 0.422, 0.599, 0.331]),
            ("9 to 20 files", "87 PRs", [0.222, 0.287, 0.587, 0.230]),
            ("21 or more", "60 PRs", [0.164, 0.181, 0.467, 0.176])]
    base, scale = 60 + 250, 250
    gw, bw, bg = 200, 38, 6
    for t in (0.25, 0.5, 0.75):
        d.raw(f'<line x1="0" y1="{base - t * scale}" x2="1000" y2="{base - t * scale}" stroke="{LINE}" '
              'stroke-width="1" stroke-dasharray="4 4"/>')
    for g, (name, n, vals) in enumerate(bins):
        gx = g * gw + (gw - (4 * bw + 3 * bg)) / 2
        for j, (v, (_, fill, stroke)) in enumerate(zip(vals, methods)):
            x = gx + j * (bw + bg)
            h = v * scale
            d.rect(x, base - h, bw, h, fill, stroke, sw=1.2, r=3)
            d.text(x + bw / 2, base - h - 7, f"{v:.2f}", size=LS, weight=600, color=INK, anchor="middle")
        d.text(g * gw + gw / 2, base + 24, name, size=BS, weight=600, color=INK2, anchor="middle")
        d.text(g * gw + gw / 2, base + 44, n, size=NS, color=MUTED, anchor="middle")
    d.raw(f'<line x1="0" y1="{base}" x2="1000" y2="{base}" stroke="{INK2}" stroke-width="1.2"/>')
    d.label(998, base - 0.5 * scale + 5, "0.50", color=MUTED, anchor="end", size=LS)
    return d.svg()


FIGURES = {"auc": fig_auc, "profiles": fig_profiles, "rq2": fig_rq2, "rating": fig_rating, "rq3": fig_rq3}
