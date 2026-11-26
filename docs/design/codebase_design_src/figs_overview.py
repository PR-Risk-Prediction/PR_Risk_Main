"""Figure 1: the fifteen components and how they connect."""
from figs_common import *


def _items_h(d, w, items):
    return max(d.measure(w, t, b, n) for t, b, n in items)


def fig_overview():
    d = Diagram()

    # ---- panel A: the collection pipeline, left to right, into MongoDB
    pa_y, top = 0, 42
    stages = [("Orchestration", "run_pipeline.py and config/", "section 4"),
              ("Data collection", "stages 1 and 2: Jira issues, GitHub PRs", "section 5"),
              ("Labels", "stages 3 and 4: SZZ, then buggy or clean", "section 6"),
              ("Feature extraction", "stages 5 and 6: 134 features, filtered", "section 7")]
    w, gap = 170, 26
    h = _items_h(d, w, stages)
    A = [d.box(16 + i * (w + gap), top, w, t, b, n, kind="amber", h=h) for i, (t, b, n) in enumerate(stages)]
    chain(d, A)
    mx = A[-1].right + gap
    mongo = d.cylinder(mx, top, 1000 - 16 - mx, h, "MongoDB", "one database per project")
    d.arrow([A[-1].r(), mongo.l()])
    pa_bottom = top + h + 18
    d.panel(0, pa_y, 1000, pa_bottom - pa_y, "amber", "Collection pipeline  ·  inherited", AMBER_D)

    # ---- panel B: the graph side
    pb_y = pa_bottom + 50
    r1 = pb_y + 42
    bw = 190
    items = [("Inherited builder", "one legacy graph per PR, four node types", "section 8"),
             ("AST pipeline", "both versions of a Java file to method and syntax nodes", "section 9")]
    hh = _items_h(d, bw, items)
    builder = d.box(170, r1, bw, *items[0], kind="blue", h=hh)
    ast = d.box(170, r1 + hh + 22, bw, *items[1], kind="green", h=hh)
    clone = d.cylinder(16, ast.y, 124, hh, "Git clone", "with PR heads")
    d.arrow([clone.r(), ast.l()])

    mid = (builder.y + ast.bottom) / 2
    v6_item = ("Version 6 graphs", "the inherited part plus method and ast nodes", "section 10")
    tr_item = ("Training and scoring", "train the GNN, reload a run, score one PR", "section 11")
    rk_item = ("Risk scoring", "calibrate, then four risk bands", "section 12")
    h2 = max(_items_h(d, 180, [v6_item]), _items_h(d, 176, [tr_item]), _items_h(d, 150, [rk_item]))
    v6 = d.box(412, mid - h2 / 2, 180, *v6_item, kind="green", h=h2)
    train = d.box(630, mid - h2 / 2, 176, *tr_item, kind="blue", h=h2)
    risk = d.box(834, mid - h2 / 2, 150, *rk_item, kind="blue", h=h2)
    fan_in(d, [builder, ast], v6, xm=388)
    d.arrow([v6.r(), train.l()])
    d.arrow([train.r(), risk.l()])
    # the legacy path: inherited graphs go straight to training, above the version 6 box
    y0 = builder.y + 13
    d.arrow([(builder.right, y0), (train.cx, y0), (train.cx, train.y)], color=BLUE)
    d.label(520, y0 - 1, "legacy graphs: models A and B", color=BLUE_D, size=LS)
    pb_bottom = ast.bottom + 18
    d.panel(0, pb_y, 1000, pb_bottom - pb_y, "blue", "Graph side", BLUE_D)

    # MongoDB feeds the graph side through the corridor between the panels
    cy = pa_bottom + 25
    d.arrow([mongo.b(), (mongo.cx, cy), (builder.cx, cy), (builder.cx, builder.y)])
    d.label(560, cy, "ML_Features_*, PRs_With_Files_* and the other PR documents", color=INK2, size=LS)

    # ---- panel C: around the pipeline (no arrows: each box says what it uses)
    pc_y = pb_bottom + 28
    r3 = pc_y + 42
    around = [("The study", "drives sections 8 to 11", "section 15", "grey"),
              ("Test suites", "lock sections 8 to 11 and 15", "section 16", "grey"),
              ("Tools and visualisation", "PR heads, CSV exports, drawings", "section 14", "grey"),
              ("Documents and tooling", "design, report kit, review skill", "section 17", "grey"),
              ("Multi-label pipeline", "risk-type labels, cannot run yet", "section 13", "red"),
              ("Recovered files", "deleted history, never run", "section 18", "red")]
    cw, cg = 150, 14
    ch = max(d.measure(cw, t, b, n) for t, b, n, _ in around)
    for i, (t, b, n, k) in enumerate(around):
        d.box(16 + i * (cw + cg), r3, cw, t, b, n, kind=k, h=ch)
    d.panel(0, pc_y, 1000, r3 + ch + 18 - pc_y, "grey", "Around the pipeline", MUTED)
    return d.svg()
