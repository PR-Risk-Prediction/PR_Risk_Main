"""The report's figures, drawn with svglib in the report's design system."""
from svglib import (Diagram, hv, vh, wrap, tw, TS, BS, NS, LS, INK, INK2, MUTED, FAINT, LINE, BLUE,
                    BLUE_D, BLUE_T, BLUE_TT, AMBER, AMBER_D, AMBER_T, GREEN, GREEN_D, GREEN_T, RED,
                    RED_D, RED_T, DARK, GREY_T, WHITE)


# --------------------------------------------------------------------------- 1
def fig_concern():
    d = Diagram()
    rx, rw = 615, 385
    rq = [
        ("Stage 1", "blue", "RQ1 · Reliance",
         "How much does the current model rely on process inputs and size?"),
        ("Stage 2", "dark", "RQ4 · Code evidence",
         "Once the model sees the code, is code alone enough?"),
        ("Stage 1", "blue", "RQ2 and RQ3 · Today's explanations",
         "Are they realistic, and do they reach the damaged files?"),
        ("Stage 2", "dark", "RQ5 · Reaching the code",
         "Do the new explanations reach the damaged lines, equally across process profiles?"),
    ]
    hs = [d.measure(rw, t, b, tag=tg, tag_pos="right") for tg, k, t, b in rq]
    ys, y = [], 0
    for i, h in enumerate(hs):
        ys.append(y)
        y += h + (26 if i == 1 else 10)
    bx = [d.box(rx, ys[i], rw, rq[i][2], rq[i][3], tag=rq[i][0], tag_kind=rq[i][1], valign="top",
                tag_pos="right") for i in range(4)]
    qx, qw = 300, 245
    t1 = (bx[0].y + bx[1].bottom) / 2
    t2 = (bx[2].y + bx[3].bottom) / 2
    q1t, q1b = "Input question", "Should process signals, such as author history, be model inputs at all?"
    q2t, q2b = "Explanation question", "When a PR is flagged, does the reviewer see the damage or the process?"
    h1, h2 = d.measure(qw, q1t, q1b), d.measure(qw, q2t, q2b)
    q1 = d.box(qx, t1 - h1 / 2, qw, q1t, q1b, kind="amber")
    q2 = d.box(qx, t2 - h2 / 2, qw, q2t, q2b, kind="green")
    ct, cb = "The supervisors' concern", "Find the actual damage in the code, not that the author is new."
    hc = d.measure(215, ct, cb)
    c = d.box(0, (q1.cy + q2.cy) / 2 - hc / 2, 215, ct, cb, kind="dark")
    for q in (q1, q2):
        d.arrow(hv(c.r(), q.l(), xm=258))
    for q, targets in ((q1, bx[:2]), (q2, bx[2:])):
        for b in targets:
            d.arrow(hv(q.r(), b.l(), xm=580))
    return d.svg()


# --------------------------------------------------------------------------- 2
def fig_groundtruth():
    d = Diagram()
    w5 = 170
    gap = (1000 - 5 * w5) / 4
    items = [
        ("grey", "Bug report", "a Jira issue of type Bug"),
        ("white", "Fixing commit", "the fix changes some lines"),
        ("white", "git blame", "finds the commit that last touched them"),
        ("white", "Bug-introducing commit", "the commit SZZ blames"),
        ("blue", "Our pull request", "contains that commit, so it is labelled buggy"),
    ]
    h = max(d.measure(w5, t, b, px=12) for k, t, b in items)
    bx = [d.box(i * (w5 + gap), 0, w5, t, b, kind=k, h=h, px=12) for i, (k, t, b) in enumerate(items)]
    for i in range(4):
        d.arrow([bx[i].r(), bx[i + 1].l()])
    y2 = h + 62
    dm = d.box(690, y2, 310, "Damaged files", "the files of this PR that the fix changed again",
               note="Known for 2,300 of 2,340 buggy PRs (98.3%). Stage 2 narrows them down to lines.",
               kind="green", min_h=150)
    yc = h + 26
    d.arrow([bx[1].b(), (bx[1].cx, yc), (760, yc), (760, dm.y)], color=GREEN)
    d.arrow([bx[4].b(), (bx[4].cx, dm.y)], color=GREEN)
    d.label(470, yc + 5, "lines the fix changed", color=GREEN_D)
    d.label(bx[4].cx + 9, (bx[4].bottom + dm.y) / 2 + 5, "its files", color=GREEN_D, anchor="start")
    # a typical PR
    px, pw = 0, 640
    d.panel(px, y2, pw, dm.h, "grey", "A typical buggy PR (medians)")
    cw, ch, cg = 69, 32, 8.4
    cy = y2 + 46
    for i in range(8):
        x = px + 16 + i * (cw + cg)
        dmg = i in (1, 5)
        d.rect(x, cy, cw, ch, GREEN_T if dmg else WHITE, GREEN if dmg else FAINT, sw=1.3, r=6)
        d.text(x + cw / 2, cy + ch / 2 + 16 * 0.355, f"File{i + 1}", size=16, weight=600 if dmg else 400,
               color=GREEN_D if dmg else INK2, anchor="middle")
    d.text(px + 16, cy + ch + 30, "8 changed files, 2 of them damaged.", size=BS, weight=600, color=INK)
    d.text(px + 16, cy + ch + 54, "A file picked at random is a damaged one 33.1% of the time,", size=BS, color=INK2)
    d.text(px + 16, cy + ch + 76, "so a file-level hit is weak evidence on its own.", size=BS, color=INK2)
    return d.svg()


# --------------------------------------------------------------------------- 3
def fig_glance():
    d = Diagram()
    px, pw = 232, 580
    mx, mw = 252, 178
    rqx, rqw = 478, 296
    s1 = [("RQ1 · Reliance", "group ablation, context swap, process profiles"),
          ("RQ2 · Counterfactuals", "three edit spaces, blind rating"),
          ("RQ3 · Reaching the damage", "file rankings against the damaged files")]
    s2 = [("RQ4 · Code evidence", "four arms, with size controlled"),
          ("RQ5 · Reaching the code", "fix replay, line-level localisation, process profiles")]
    s3 = [("RQ6 · Candidate generators", "eight ways of proposing edits, scored against the real fix")]

    def stage(y0, items, title, kind, tcolor, mt, mb, mkind, stroke):
        hs = [d.measure(rqw, t, b) for t, b in items]
        hm = d.measure(mw, mt, mb)
        top = y0 + 44
        tot = max(sum(hs) + 12 * (len(hs) - 1), hm)
        ph = 44 + tot + 18
        d.panel(px, y0, pw, ph, kind, title, tcolor, stroke=stroke)
        boxes, y = [], top + (tot - sum(hs) - 12 * (len(hs) - 1)) / 2
        for (t, b), hh in zip(items, hs):
            boxes.append(d.box(rqx, y, rqw, t, b, kind="white"))
            y += hh + 12
        m = d.box(mx, top + tot / 2 - hm / 2, mw, mt, mb, kind=mkind)
        for b in boxes:
            d.arrow(hv(m.r(), b.l(), xm=455))
        return m, boxes, (y0, y0 + ph)

    m1, b1, (p1t, p1b) = stage(0, s1, "Stage 1 · the current model · done", "blue", BLUE_D,
                               "Current model", "41 numbers, no code. Retrained with 5 seeds.", "blue",
                               "#b9dbf0")
    m2, b2, (p2t, p2b) = stage(p1b + 22, s2, "Stage 2 · the extended model · in progress",
                               "grey", INK2, "Extended model",
                               "plus method and AST nodes, built from the real change", "white", "#ccd4db")
    m3, b3, (p3t, p3b) = stage(p2b + 22, s3, "Stage 3 · how the engine proposes edits", "green", GREEN_D,
                               "Explanation engine", "one search, eight sources of edits", "green", "#bfe0cc")
    # shared basis on the left
    mid = (m1.cy + m3.cy) / 2
    k = d.cylinder(0, mid - 140, 190, 96, "Kafka PRs", "4,399 with file data", "grey")
    hs_ = d.measure(190, "Time-ordered split", "frozen PR lists, shared by all three stages")
    sp = d.box(0, mid - 4, 190, "Time-ordered split", "frozen PR lists, shared by all three stages", h=hs_)
    d.arrow([k.b(), sp.t()])
    for m in (m1, m2, m3):
        d.arrow(hv(sp.r(), m.l(), xm=212))
    # answer key below stage 3, joined on a trunk to the right of the questions
    gx = rqx + rqw / 2
    g = d.cylinder(gx - 140, p3b + 26, 280, 84, "Damaged files and lines",
                   "the answer key for RQ3, RQ5 and RQ6", "green")
    tx = rqx + rqw + 16
    for target in (b3[0], b2[1], b1[2]):
        d.arrow([(g.right, g.cy), (tx, g.cy), (tx, target.cy), (target.right, target.cy)],
                color=GREEN, dashed=True)
    # decision table
    hd = d.measure(160, "Decision table", "which parts of the methodology the evidence supports")
    dc = d.box(840, (p1t + p3b) / 2 - hd / 2, 160, "Decision table",
               "which parts of the methodology the evidence supports", kind="dark")
    for (a, b) in ((p1t, p1b), (p2t, p2b), (p3t, p3b)):
        d.arrow(hv((px + pw, (a + b) / 2), dc.l(), xm=826))
    return d.svg()


# --------------------------------------------------------------------------- 4
def fig_split():
    d = Diagram()
    d.caps(0, 14, "Time-ordered split of the 4,399 Kafka PRs")
    y0, bh = 30, 96
    segs = [
        (0, 700, BLUE_T, BLUE, BLUE_D, ["Train", "3,079 PRs", "56.2% buggy"]),
        (700, 100, GREY_T, FAINT, INK, ["Validation", "440 PRs", "45.9%"]),
        (800, 200, DARK, DARK, WHITE, ["Test", "880 PRs", "46.4% buggy"]),
    ]
    for x, w, fill, stroke, col, lines in segs:
        d.rect(x + 1.5, y0, w - 3, bh, fill, stroke, sw=1.3, r=8)
        size0 = TS if w > 120 else 16
        size1 = BS if w > 120 else 15
        yy = y0 + bh / 2 - 22
        d.text(x + w / 2, yy, lines[0], size=size0, weight=600, color=col, anchor="middle")
        d.text(x + w / 2, yy + 24, lines[1], size=size1, color=col if col == WHITE else INK2, anchor="middle")
        d.text(x + w / 2, yy + 46, lines[2], size=size1, weight=600, color=col if col == WHITE else INK2,
               anchor="middle")
    ty = y0 + bh
    for x, s, anc in ((1.5, "December 2015", "start"), (700, "May 2021", "middle"), (800, "December 2021", "middle"),
                      (998.5, "February 2023", "end")):
        d.raw(f'<line x1="{x}" y1="{ty}" x2="{x}" y2="{ty + 8}" stroke="{FAINT}" stroke-width="1.2"/>')
        d.text(x, ty + 26, s, size=NS, color=MUTED, anchor=anc)
    # buggy share by year
    cy0 = ty + 78
    d.caps(0, cy0, "Buggy share by the year the PR was created")
    years = [2017, 2018, 2019, 2020, 2021, 2022, 2023]
    vals = [65.2, 61.1, 57.7, 52.7, 48.6, 45.8, 50.0]
    ns = [46, 771, 847, 987, 891, 745, 108]
    base = cy0 + 30 + 70 * 2.4
    slot = 1000 / 7
    d.raw(f'<line x1="0" y1="{base - 50 * 2.4:.1f}" x2="1000" y2="{base - 50 * 2.4:.1f}" stroke="{FAINT}" '
          f'stroke-width="1" stroke-dasharray="4 4"/>')
    d.label(998, base - 50 * 2.4 + 5, "50%", color=MUTED, anchor="end", size=NS)
    for i, (yv, v, n) in enumerate(zip(years, vals, ns)):
        bw = 70
        x = slot * i + (slot - bw) / 2
        hgt = v * 2.4
        small = n < 200
        d.rect(x, base - hgt, bw, hgt, BLUE_T if small else BLUE, BLUE if small else None, sw=1.2, r=4)
        d.text(x + bw / 2, base - hgt - 9, f"{v:.1f}%", size=BS, weight=600, color=INK, anchor="middle")
        d.text(x + bw / 2, base + 22, str(yv), size=BS, weight=600, color=INK2, anchor="middle")
        d.text(x + bw / 2, base + 42, f"{n:,} PRs", size=NS, color=MUTED, anchor="middle")
    d.raw(f'<line x1="0" y1="{base}" x2="1000" y2="{base}" stroke="{INK2}" stroke-width="1.2"/>')
    return d.svg()


# --------------------------------------------------------------------------- 5
def fig_strict():
    d = Diagram()
    rows = [
        ("All usable buggy PRs", 2340, 100.0, "grey"),
        ("Small fix: at most 10 files", 1927, 82.4, "blue"),
        ("Introduced before the bug report", 2147, 91.8, "blue"),
        ("Fixed within two years of the merge", 1927, 82.4, "blue"),
        ("All three rules, on the same link", 1432, 61.2, "green"),
    ]
    lx, bx0, bmax = 0, 330, 520
    y = 0
    for i, (lab, n, pct, kind) in enumerate(rows):
        last = kind == "green"
        if last:
            y += 12
            d.raw(f'<line x1="0" y1="{y - 9}" x2="1000" y2="{y - 9}" stroke="{LINE}" stroke-width="1.2"/>')
        fill = {"grey": GREY_T, "blue": BLUE_T, "green": GREEN}[kind]
        stroke = {"grey": FAINT, "blue": BLUE, "green": GREEN}[kind]
        d.text(lx, y + 22, lab, size=BS + 0.5, weight=600 if last else 400, color=GREEN_D if last else INK)
        d.rect(bx0, y + 4, bmax * pct / 100, 28, fill, stroke, sw=1.2, r=5)
        d.text(bx0 + bmax * pct / 100 + 12, y + 23, f"{n:,}  ({pct:.1f}%)", size=BS + 0.5,
               weight=700 if last else 500, color=GREEN_D if last else INK2)
        y += 48
    return d.svg()


# --------------------------------------------------------------------------- 6
def fig_inputs():
    d = Diagram()
    gap = 14
    cw = (1000 - 3 * gap) / 4
    rows = [
        ("Process · 16 inputs", AMBER_D, "amber", [
            ("Author history", 7, "prior PRs, prior buggy and clean PRs, prior bug rate, average size, core contributor, first PR"),
            ("Assembly and timing", 4, "commits, the author's commits here, commit position, time since the PR opened"),
            ("Text", 4, "title and description words, readability, technical keywords"),
            ("Intent", 1, "marked as a bug fix"),
        ]),
        ("Outside view of the change · 25 inputs", BLUE_D, "blue", [
            ("Tests", 4, "tests included, test churn, test files, test-to-source ratio"),
            ("Size", 8, "lines added and deleted for the PR, each commit and each file; source files"),
            ("Change shape", 9, "files added, deleted, modified and renamed, per commit and per file"),
            ("File type", 4, "test, config or source file; file extension"),
        ]),
    ]
    y = 0
    for title, tcol, kind, cards in rows:
        d.caps(0, y + 14, title, color=tcol)
        y += 26
        hs = []
        for name, n, desc in cards:
            lines = wrap(desc, cw - 28, NS + 0.5)
            hs.append(14 + 24 + 22 + len(lines) * (NS + 0.5) * 1.38 + 12)
        hh = max(hs)
        for i, (name, n, desc) in enumerate(cards):
            x = i * (cw + gap)
            fill = AMBER_T if kind == "amber" else BLUE_T
            stroke = AMBER if kind == "amber" else BLUE
            col = AMBER_D if kind == "amber" else BLUE_D
            d.rect(x, y, cw, hh, fill, stroke, sw=1.2, r=9)
            d.text(x + 14, y + 30, name, size=TS, weight=600, color=col)
            d.text(x + cw - 14, y + 30, str(n), size=TS + 2, weight=700, color=col, anchor="end")
            for j in range(n):
                d.rect(x + 14 + j * 16.5, y + 44, 12, 12, stroke, None, r=2.5)
            ly = y + 76
            for s in wrap(desc, cw - 28, NS + 0.5):
                d.text(x + 14, ly, s, size=NS + 0.5, color=INK2)
                ly += (NS + 0.5) * 1.38
        y += hh + 22
    d.caps(0, y + 14, "What the code does · 0 inputs", color=GREEN_D)
    y += 26
    d.rect(0, y, 1000, 62, "#f6fbf8", GREEN, sw=1.3, r=9, dashed=True)
    d.text(18, y + 27, "Nothing here says which methods or statements changed, or what the change does to them.",
           size=BS, weight=600, color=GREEN_D)
    d.text(18, y + 49, "Stage 2 adds this: method nodes and syntax-tree (AST) nodes for each changed method.",
           size=BS, color=INK2)
    return d.svg()


# --------------------------------------------------------------------------- 7
def fig_rq1():
    d = Diagram()
    # retrain panel
    top = 44
    g = ("8 feature groups", "from the 41 inputs")
    a = ("(a) Leave one group out", "retrain without it, for each group")
    b = ("(b) One group only", "retrain with just that group")
    ra = ("Drop in ROC-AUC and Recall@20%Effort", "a big drop means the model needs the group")
    rb = ("How far each group gets alone", "size only, history only, text only")
    ha = max(d.measure(230, *a), d.measure(230, *b))
    hr = max(d.measure(260, *ra), d.measure(260, *rb))
    hh = max(ha, hr)
    ba = d.box(240, top, 230, *a, h=hh)
    bb = d.box(240, top + hh + 14, 230, *b, h=hh)
    hg = d.measure(180, *g)
    bg_ = d.box(16, (ba.y + bb.bottom) / 2 - hg / 2, 180, *g)
    rA = d.box(520, top, 260, *ra, kind="blue", h=hh)
    rB = d.box(520, top + hh + 14, 260, *rb, kind="blue", h=hh)
    note = d.box(810, top, 174, "Runs", ["tabular models: every group, both ways",
                                          "GNN A: 7 settings, 5 seeds each, 35 runs",
                                          "GNN B: 3 settings, 15 runs"],
                 kind="line", bullets=True, h=bb.bottom - top, valign="top", ts=TS - 1, bs=NS + 0.5)
    p1b = bb.bottom + 18
    d.panel(0, 0, 1000, p1b, "grey", "Retrain · what can the model learn from?", INK2)
    for t in (ba, bb):
        d.arrow(hv(bg_.r(), t.l(), xm=218))
    d.arrow([ba.r(), rA.l()])
    d.arrow([bb.r(), rB.l()])
    # context swap panel
    y0 = p1b + 24
    rowsA = [("Test PR", None, "white"),
             ("Swap process inputs", "the author's history, or every process input, from 5 donors", "amber"),
             ("Score again", "with the trained model", "white"),
             ("Flip rate", "and error rates by process profile", "blue")]
    rowsB = [("Unflagged test PR", None, "white"),
             ("Give it a first-time author's history", "no earlier PRs", "amber"),
             ("Score again", "with the trained model", "white"),
             ("Newly flagged rate", "the newcomer effect", "blue")]
    ws = [180, 270, 190, 226]
    xs = [16]
    for w in ws[:-1]:
        xs.append(xs[-1] + w + (968 - sum(ws)) / 3)
    y = y0 + 44
    for rows in (rowsA, rowsB):
        hrow = max(d.measure(w, t, b) for (t, b, k), w in zip(rows, ws))
        bs_ = [d.box(x, y, w, t, b, kind=k, h=hrow) for (t, b, k), x, w in zip(rows, xs, ws)]
        for i in range(3):
            d.arrow([bs_[i].r(), bs_[i + 1].l()])
        y += hrow + 14
    d.panel(0, y0, 1000, y - y0 + 4, "amber", "Context swap · what does the trained model rely on?", AMBER_D)
    return d.svg()


# --------------------------------------------------------------------------- 8
def fig_rq2():
    d = Diagram()
    ex = [
        ("red", "Often impossible", "E1 · Anything",
         "any input number, to values seen in training; any edge removed",
         "Example: the author's prior bug rate becomes 0.05"),
        ("amber", "No real PR behind it", "E2 · Changeable numbers",
         "size, tests and PR text only; author history and timing frozen",
         "Example: a description of 120 words"),
        ("green", "Real by construction", "E3 · Real smaller PRs",
         "move up to 3 files' changes into a separate PR, then recompute every number",
         "Example: File3.java sent as its own PR"),
    ]
    ew, exx = 300, 200
    hs = [d.measure(ew, t, b, note=n, tag=tg) for k, tg, t, b, n in ex]
    y, eb = 0, []
    for (k, tg, t, b, n), h in zip(ex, hs):
        eb.append(d.box(exx, y, ew, t, b, note=n, tag=tg, tag_kind=k, kind=k, valign="top"))
        y += h + 14
    mid = (eb[0].y + eb[2].bottom) / 2
    hp = d.measure(160, "Flagged PR", "score above the threshold")
    p = d.box(0, mid - hp / 2, 160, "Flagged PR", "score above the threshold", kind="blue")
    for e in eb:
        d.arrow(hv(p.r(), e.l(), xm=182))
    st, sb = "Same search", ["greedy, up to 3 changes", "random, as a baseline", "at most 2,000 model calls per PR",
                             "the frozen current model scores every candidate"]
    hs_ = d.measure(245, st, sb, bullets=True)
    s = d.box(545, mid - hs_ / 2, 245, st, sb, bullets=True)
    for e in eb:
        d.arrow(hv(e.r(), s.l(), xm=523))
    ot, ob = "What we record", ["found within the budget?", "what changed?", "consistent with a real PR?",
                                "rated realistic and actionable?"]
    ho = d.measure(178, ot, ob, bullets=True)
    o = d.box(822, mid - ho / 2, 178, ot, ob, bullets=True, kind="line")
    d.arrow([s.r(), o.l()])
    return d.svg()


# --------------------------------------------------------------------------- 9
def fig_rq3():
    d = Diagram()
    rk = [("GNNExplainer", "factual mask", "white"), ("File occlusion", "move each file out, re-score", "white"),
          ("Counterfactual file", "from the E3 search", "white"), ("Largest file", "baseline", "grey"),
          ("Random order", "baseline", "grey")]
    rw, rxx = 190, 178
    h = max(d.measure(rw, t, note=n, ts=TS - 0.5) for t, n, k in rk)
    y, bs_ = 0, []
    for t, n, k in rk:
        bs_.append(d.box(rxx, y, rw, t, note=n, kind=k, h=h, ts=TS - 0.5, py=8))
        y += h + 10
    mid = (bs_[0].y + bs_[-1].bottom) / 2
    hp = d.measure(140, "Flagged buggy PR", "median 8 changed files")
    p = d.box(0, mid - hp / 2, 140, "Flagged buggy PR", "median 8 changed files", kind="blue")
    for b in bs_:
        d.arrow(hv(p.r(), b.l(), xm=159))
    st, sb = "Score each ranking", "hit@1, hit@3, MRR and lift over random"
    hs_ = d.measure(185, st, sb)
    s = d.box(410, mid - hs_ / 2 - 46, 185, st, sb, kind="green")
    for b in bs_:
        d.arrow(hv(b.r(), s.l(), xm=390))
    g = d.cylinder(410, s.bottom + 36, 185, 84, "Damaged files", "median 2 per PR", "green")
    d.arrow([g.t(), s.b()], color=GREEN)
    # worked example
    ex0, ew = 625, 375
    top = 0
    hgt = bs_[-1].bottom
    d.panel(ex0, top, ew, hgt, "white", "Worked example", BLUE_D, stroke=LINE)
    d.text(ex0 + 16, top + 58, "Damaged:", size=BS, weight=600, color=INK)
    for i, f in enumerate(("File2", "File6")):
        x = ex0 + 112 + i * 80
        d.rect(x, top + 39, 70, 28, GREEN_T, GREEN, sw=1.2, r=6)
        d.text(x + 35, top + 58, f, size=NS + 0.5, weight=600, color=GREEN_D, anchor="middle")
    d.text(ex0 + 16, top + 100, "One ranker's order, top first:", size=BS, weight=600, color=INK)
    order = ["File5", "File2", "File7", "File6"]
    for i, f in enumerate(order):
        x = ex0 + 16 + i * 82
        dmg = f in ("File2", "File6")
        d.text(x + 35, top + 124, f"rank {i + 1}", size=NS - 1.5, weight=600, color=MUTED, anchor="middle")
        d.rect(x, top + 131, 70, 28, GREEN_T if dmg else WHITE, GREEN if dmg else FAINT, sw=1.2, r=6)
        d.text(x + 35, top + 150, f, size=NS + 0.5, weight=600 if dmg else 400, color=GREEN_D if dmg else INK2,
               anchor="middle")
    res = [("hit@1 = 0", "the top file is not damaged"), ("hit@3 = 1", "File2 is in the top three"),
           ("1/rank = 1/2", "the first damaged file is at rank 2")]
    yy = top + 196
    for a, b in res:
        d.text(ex0 + 16, yy, a, size=BS, weight=700, color=BLUE_D)
        d.text(ex0 + 128, yy, b, size=NS + 0.5, color=INK2)
        yy += 27
    d.text(ex0 + 16, yy + 6, "MRR is the average of 1/rank over all PRs.", size=NS, italic=True, color=MUTED)
    return d.svg()


# --------------------------------------------------------------------------- 10
def fig_rq4():
    d = Diagram()
    cols = ["Size", "Author history", "Commits, timing", "PR text", "Files", "Methods", "AST nodes"]
    group = ["size", "proc", "proc", "proc", "code", "code", "code"]
    gcol = {"size": BLUE, "proc": AMBER, "code": GREEN}
    gdark = {"size": BLUE_D, "proc": AMBER_D, "code": GREEN_D}
    x0, cw = 250, 77
    cx = [x0 + cw / 2 + i * cw for i in range(7)]
    # group headers
    for name, i0, i1, key in (("Size", 0, 0, "size"), ("Process", 1, 3, "proc"), ("Code", 4, 6, "code")):
        a, b = x0 + i0 * cw + 6, x0 + (i1 + 1) * cw - 6
        d.caps((a + b) / 2, 14, name, color=gdark[key], anchor="middle")
        d.rect(a, 22, b - a, 3, gcol[key], r=1.5)
    for i, c in enumerate(cols):
        lines = wrap(c, cw - 8, NS)
        for j, s in enumerate(lines):
            d.text(cx[i], 48 + j * 18, s, size=NS, weight=600, color=INK2, anchor="middle")
    d.text(812, 48, "Role", size=NS, weight=600, color=INK2)
    arms = [("A", "Size only", [1, 0, 0, 0, 0, 0, 0], "the floor any model must beat"),
            ("B", "Process only", [1, 1, 1, 1, 0, 0, 0], "how far history and size get alone"),
            ("C", "Code only", [1, 0, 0, 0, 1, 1, 1], "the supervisors' hypothesis"),
            ("D", "Code and process", [1, 1, 1, 1, 1, 1, 1], "our current design")]
    y = 86
    rh = 58
    for k, (letter, name, inc, role) in enumerate(arms):
        fill = BLUE_TT if letter == "D" else (GREY_T if k % 2 == 0 else WHITE)
        d.rect(0, y, 1000, rh, fill, LINE if letter == "D" else None, sw=1, r=8)
        d.circle(26, y + rh / 2, 14, DARK)
        d.text(26, y + rh / 2 + 6, letter, size=16, weight=700, color=WHITE, anchor="middle")
        d.text(52, y + rh / 2 + 6, name, size=TS, weight=600, color=INK)
        for i, v in enumerate(inc):
            if v:
                d.circle(cx[i], y + rh / 2, 10, gcol[group[i]])
            else:
                d.circle(cx[i], y + rh / 2, 9, WHITE, LINE, sw=1.6)
        rl = wrap(role, 176, NS)
        ry = y + rh / 2 - (len(rl) - 1) * 9 + 5
        for s in rl:
            d.text(812, ry, s, size=NS, color=INK2)
            ry += 18
        y += rh + 6
    y += 14
    for i, (t, b) in enumerate((("Readout", "main PR node only, against the per-type readout"),
                                ("Granularity", "method nodes only, against method and AST nodes"))):
        d.box(i * 507, y, 493, t, b, kind="line", tag="Inside arm D", tag_kind="grey", valign="top")
    return d.svg()


# --------------------------------------------------------------------------- 11
def fig_rq5():
    d = Diagram()
    top = 44
    b1 = ("Apply the real later fix", "to the PR's own methods")
    b2 = ("Apply random edits", "same size, same methods, 5 times")
    r1 = ("Rebuild and re-score", "score drop from the fix")
    r2 = ("Rebuild and re-score", "average drop from random edits")
    hh = max(d.measure(190, *b1), d.measure(190, *b2), d.measure(170, *r1), d.measure(170, *r2))
    e1 = d.box(186, top, 190, *b1, kind="green", h=hh)
    e2 = d.box(186, top + hh + 26, 190, *b2, kind="grey", h=hh)
    s1 = d.box(406, top, 170, *r1, h=hh)
    s2 = d.box(406, top + hh + 26, 170, *r2, h=hh)
    mid = (e1.y + e2.bottom) / 2
    hp = d.measure(140, "Buggy test PR", "whose fix applies cleanly")
    p = d.box(16, mid - hp / 2, 140, "Buggy test PR", "whose fix applies cleanly", kind="blue")
    for e in (e1, e2):
        d.arrow(hv(p.r(), e.l(), xm=171))
    d.arrow([e1.r(), s1.l()])
    d.arrow([e2.r(), s2.l()])
    dm = d.diamond(697, mid, 206, 168, "Fix clearly better?", "paired test, A12 at least 0.56")
    for s in (s1, s2):
        d.arrow(hv(s.r(), (dm.x, mid), xm=588))
    go = ("Go", "explanations may say what to change")
    ng = ("No-go", "explanations only say where the concern sits")
    hg = max(d.measure(158, *go), d.measure(158, *ng))
    gb = d.box(826, top, 158, *go, kind="green", h=hg)
    nb = d.box(826, e2.bottom - hg, 158, *ng, kind="red", h=hg)
    d.arrow([(dm.cx, dm.y), (dm.cx, gb.cy), gb.l()], color=GREEN)
    d.arrow([(dm.cx, dm.bottom), (dm.cx, nb.cy), nb.l()], color=RED)
    d.label(dm.cx + 22, dm.y - 6, "yes", color=GREEN_D, anchor="start", weight=700)
    d.label(dm.cx + 22, dm.bottom + 20, "no", color=RED_D, anchor="start", weight=700)
    p1b = e2.bottom + 18
    d.panel(0, 0, 1000, p1b, "grey", "Fix replay · go or no-go", INK2)
    # localisation
    y0 = p1b + 24
    ms = [("Our counterfactual engine", "edits that clear the flag", "blue"),
          ("GNNExplainer", "factual baseline", "white"),
          ("Largest changed method", "baseline", "grey"),
          ("Random", "baseline", "grey")]
    hm = max(d.measure(230, t, note=n, ts=TS - 0.5) for t, n, k in ms)
    y = y0 + 44
    mb = []
    for t, n, k in ms:
        mb.append(d.box(16, y, 230, t, note=n, kind=k, h=hm, ts=TS - 0.5, py=8))
        y += hm + 10
    lm = (mb[0].y + mb[-1].bottom) / 2
    sc = ("Score against the damaged lines", "hit@1, hit@3 and MRR, plus coverage: the share of PRs that get any answer")
    hs_ = d.measure(280, *sc)
    sb = d.box(330, lm - hs_ / 2, 280, *sc, kind="green")
    for b in mb:
        d.arrow(hv(b.r(), sb.l(), xm=290))
    sp = ("Split by process profile", "six profiles from RQ1, such as first-time authors, plus the context share on replayed PRs")
    hs2 = d.measure(300, *sp)
    sp_b = d.box(684, lm - hs2 / 2, 300, *sp, kind="amber")
    d.arrow([sb.r(), sp_b.l()])
    d.panel(0, y0, 1000, y - y0 + 8, "white", "Localisation · do the explanations point at the damage?", BLUE_D,
            stroke=LINE)
    return d.svg()


# --------------------------------------------------------------------------- 12
def fig_plan():
    d = Diagram()
    lane_w = 92
    cw, gap = 212, 10
    cx = [lane_w + 8 + i * (cw + gap) for i in range(4)]
    heads = ["1 · Data", "2 · Build", "3 · Run", "4 · Report"]
    subs = ["database only", "models, tools, answer keys", "experiments", "write up"]
    now = 2  # the current step is validation-only architecture selection
    for i, (h, s) in enumerate(zip(heads, subs)):
        x = cx[i]
        d.rect(x, 0, cw, 46, DARK if i == now else BLUE_T, None, r=8)
        d.text(x + 14, 21, h, size=TS - 0.5, weight=700, color=WHITE if i == now else BLUE_D)
        d.text(x + 14, 39, s, size=NS - 0.5, color="#c9d0d8" if i == now else MUTED)
        if i < 3:
            ax = x + cw + gap / 2
            d.raw(f'<path d="M{ax - 3:.1f},15 L{ax + 3:.1f},23 L{ax - 3:.1f},31" fill="none" stroke="{FAINT}" '
                  f'stroke-width="2" stroke-linecap="round" stroke-linejoin="round"/>')
    lanes = [
        ("Shared", [
            [("S0 · Freeze the split", "check author-history timing first", "white"),
             ("S3 · Damaged files", "for every buggy PR", "green")],
            [("S10 · Damaged lines", "complete: 47,395 PR-head lines", "green")],
            [], []]),
        ("Stage 1", [
            [("S2 · Tabular baselines", "and group ablations: first RQ1 numbers", "blue")],
            [("S1 · Retrain the current model", "rebuild graphs, 5 seeds", "white"),
             ("S4 · Recompute features", "for smaller PRs, with the reproduce test", "white")],
            [("S5 · RQ1 context swap", "and node occlusion", "white"),
             ("S6 · RQ2 searches", "three edit spaces, after a 20-PR dry run", "white"),
             ("S7 · RQ3 file rankings", "five rankers", "white"),
             ("S8 · Blind rating", "two raters, Cohen's kappa", "white")],
            [("Stage 1 report", "RQ1 to RQ3", "dark")]]),
        ("Stage 2", [
            [],
            [("S9 · Extended model", "complete: 4,395 graphs and the RQ4 training runs", "green")],
            [("S11 · RQ4 four arms", "Kafka evaluation complete", "green"),
             ("Architecture revisit", "complete: C is the S12 fallback", "green"),
             ("S12 · RQ5", "fix replay no-go; localisation remains", "amber")],
            [("Stage 2 results package", "report, PDF, workbook and artifact index", "dark")]]),
        ("Stage 3", [
            [],
            [("S13 · How big real fixes are", "deferred until Stage 2 is delivered", "white")],
            [("S14 · Generators G0 to G7", "and the rename control", "white"),
             ("S15 · LLM pilot, then the LLM arm", "hosted, with a local 7B check", "white"),
             ("S16 · Closeness to the fix", "and the blind rating", "white")],
            [("Stage 3 report", "RQ6", "dark")]]),
    ]
    tint = {"Stage 1": BLUE_TT, "Stage 3": "#f3faf6"}
    caps_color = {"Stage 1": BLUE_D, "Stage 3": GREEN_D}
    y = 60
    for lname, cells in lanes:
        heights = []
        for cell in cells:
            hh = sum(d.measure(cw - 16, t, note=n, ts=TS - 1.5, ns=NS - 0.5, py=8, px=11) for t, n, k in cell)
            heights.append(hh + 8 * max(len(cell) - 1, 0))
        lh = max(heights) + 24
        d.rect(0, y, 1000, lh, tint.get(lname, GREY_T), None, r=10, layer="panel")
        d.caps(14, y + 26, lname, color=caps_color.get(lname, INK2), layer="panel")
        if lname == "Stage 1":
            d.pill(14, y + 38, "done", "green", layer="panel")
        for i, cell in enumerate(cells):
            yy = y + 12
            for t, n, k in cell:
                dashed = k == "line-dashed"
                kind = "dashed" if dashed else k
                b = d.box(cx[i] + 8, yy, cw - 16, t, note=n, kind=kind, ts=TS - 1.5, ns=NS - 0.5, py=8, px=11,
                          dashed=dashed, sw=1.2)
                yy = b.bottom + 8
        y += lh + 10
    return d.svg()


# --------------------------------------------------------------------------- 12
def _partly(d, cx, cy, r, color):
    """A ring with its right half filled: the technique meets the need in part."""
    d.circle(cx, cy, r, WHITE, color, sw=1.6)
    d.raw(f'<path d="M{cx:.1f},{cy - r + 0.8:.1f} A{r - 0.8:.1f},{r - 0.8:.1f} 0 0,1 {cx:.1f},{cy + r - 0.8:.1f} Z" '
          f'fill="{color}"/>')


def _mark(d, v, cx, cy, color=GREEN):
    if v == 2:
        d.circle(cx, cy, 10, color)
    elif v == 1:
        _partly(d, cx, cy, 10, color)
    else:
        d.circle(cx, cy, 9, WHITE, LINE, sw=1.6)


def fig_lit():
    d = Diagram()
    cols = ["Edits code", "Repeatable", "Small edits", "Adds new code", "Needs no GPU"]
    x0, cw = 318, 94
    cx = [x0 + cw / 2 + i * cw for i in range(len(cols))]
    a, b = x0 + 6, x0 + len(cols) * cw - 6
    d.caps((a + b) / 2, 14, "What our case needs", color=GREEN_D, anchor="middle")
    d.rect(a, 22, b - a, 3, GREEN, r=1.5)
    for i, c in enumerate(cols):
        for j, s in enumerate(wrap(c, cw - 8, NS)):
            d.text(cx[i], 48 + j * 18, s, size=NS, weight=600, color=INK2, anchor="middle")
    rx = x0 + len(cols) * cw + 18
    d.text(rx, 48, "In RQ6", size=NS, weight=600, color=INK2)
    rows = [
        ("Undo part of the change", [2, 2, 2, 0, 2], "G1"),
        ("Mutation operators", [2, 2, 2, 0, 2], "G2"),
        ("Fix templates", [2, 2, 2, 2, 2], "G7, new"),
        ("Masked language model", [2, 2, 2, 1, 1], "G4, and the rename control"),
        ("Fill in the middle", [2, 2, 2, 2, 0], "G3"),
        ("Edits learned from fixes", [2, 2, 2, 1, 0], "not adopted"),
        ("Instruction-following LLM", [2, 1, 0, 2, 1], "G5"),
        ("LLM-written counterfactuals", [1, 1, 0, 2, 1], "evidence for H6"),
        ("Graph-space counterfactuals", [0, 1, 2, 0, 2], "baselines only"),
        ("Plans on metrics", [0, 1, 2, 0, 2], "how closeness is measured"),
    ]
    y, rh = 84, 40
    for k, (name, marks, use) in enumerate(rows):
        new = name == "Fix templates"
        fill = "#f3faf6" if new else (GREY_T if k % 2 == 0 else WHITE)
        d.rect(0, y, 1000, rh, fill, GREEN if new else None, sw=1, r=8)
        d.text(16, y + rh / 2 + 6, name, size=TS - 1, weight=600, color=INK)
        for i, v in enumerate(marks):
            _mark(d, v, cx[i], y + rh / 2)
        ul = wrap(use, 1000 - rx - 8, NS)
        uy = y + rh / 2 - (len(ul) - 1) * 9 + 5
        for s in ul:
            d.text(rx, uy, s, size=NS, color=GREEN_D if new else INK2, weight=700 if new else 400)
            uy += 18
        y += rh + 5
    # legend
    y += 14
    lx = 16
    for v, t in ((2, "yes"), (1, "in part"), (0, "no")):
        _mark(d, v, lx + 10, y + 8)
        d.text(lx + 28, y + 14, t, size=NS, color=INK2)
        lx += 28 + tw(t, NS) + 30
    d.text(lx + 6, y + 14, "Repeatable: the same PR always gives the same candidates (rule R8).",
           size=NS, color=MUTED, italic=True)
    return d.svg()


# --------------------------------------------------------------------------- 13
def fig_rq6():
    d = Diagram()
    gens = [
        ("G0 Random", "baseline", "grey"),
        ("G1 Undo", "part of the PR's change", "white"),
        ("G2 Mutate", "operators and literals", "white"),
        ("G3 Fill in the middle", "a small code model", "white"),
        ("G4 Masked model", "single tokens", "white"),
        ("G5 LLM with context", "and a factual explanation", "white"),
        ("G6 The engine", "G1 to G3, as in RQ5", "blue"),
        ("G7 Fix templates", "from program repair, new", "green"),
    ]
    gx0, gw, gcol = 170, 184, 14
    hs = [d.measure(gw, t, note=n, ts=TS - 1, ns=NS, py=8, px=12) for t, n, k in gens]
    h = max(hs)
    top = 44
    boxes = []
    for i, (t, n, k) in enumerate(gens):
        col, row = i // 4, i % 4
        x = gx0 + 16 + col * (gw + gcol)
        yy = top + row * (h + 10)
        boxes.append(d.box(x, yy, gw, t, note=n, kind=k, h=h, ts=TS - 1, py=8, px=12))
    pb = boxes[3].bottom + 16
    pw = 2 * gw + gcol + 32
    panel = d.panel(gx0, 0, pw, pb, "white", "Candidate generators", INK2, stroke=LINE)
    mid = pb / 2 + 12
    pr_t, pr_b = "Flagged PR", "from the test split"
    hp = d.measure(140, pr_t, pr_b)
    pr = d.box(0, mid - hp / 2, 140, pr_t, pr_b, kind="blue")
    d.arrow([pr.r(), (gx0, pr.cy)])
    st, sb = "Same search, same checks", "rebuild every edit, score with the frozen model"
    sx = gx0 + pw + 30
    sw_ = 166
    hs_ = d.measure(sw_, st, sb)
    s = d.box(sx, mid - hs_ / 2, sw_, st, sb)
    d.arrow([(gx0 + pw, s.cy), s.l()])
    ot = "Measures"
    ob = "success, edit size, closeness to the real fix, rename control, rating, cost"
    ox = sx + sw_ + 28
    ow = 1000 - ox
    ho = d.measure(ow, ot, ob)
    o = d.box(ox, mid - ho / 2, ow, ot, ob, kind="green")
    d.arrow([s.r(), o.l()])
    return d.svg()


FIGURES = {
    "concern": fig_concern,
    "groundtruth": fig_groundtruth,
    "glance": fig_glance,
    "split": fig_split,
    "strict": fig_strict,
    "inputs": fig_inputs,
    "rq1": fig_rq1,
    "rq2": fig_rq2,
    "rq3": fig_rq3,
    "rq4": fig_rq4,
    "rq5": fig_rq5,
    "lit": fig_lit,
    "rq6": fig_rq6,
    "plan": fig_plan,
}


def build_all():
    return {k: f() for k, f in FIGURES.items()}
