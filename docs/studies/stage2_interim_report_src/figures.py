"""Figures for the Stage 2 interim supervisor report.

Numbers are fixed outputs produced by S11 and the corrected S12 baseline run on 30 November 2026.
Blue identifies model arms, grey identifies baselines, green marks complete evidence, and amber marks
work that is ready but waiting for the shared GPU.
"""

from svglib import (Diagram, BS, NS, LS, INK, INK2, MUTED, FAINT, LINE, BLUE, BLUE_D,
                    BLUE_T, AMBER, AMBER_T, GREEN, GREEN_D, GREEN_T, GREY_T, WHITE)


def fig_auc():
    """Key Stage 2 and reference ROC-AUC values with paired-bootstrap intervals."""
    d = Diagram()
    d.caps(0, 14, "KAFKA TEST ROC-AUC: 879 SHARED PRS")
    rows = [
        ("A  size graph", 0.735, 0.702, 0.768, GREY_T, INK2),
        ("B  process and size", 0.719, 0.685, 0.751, GREY_T, INK2),
        ("C  code and size, no process", 0.757, 0.727, 0.787, BLUE, BLUE_D),
        ("D  code, process and size", 0.747, 0.714, 0.777, BLUE_T, BLUE),
        ("D  without AST nodes", 0.748, 0.715, 0.779, BLUE_T, BLUE),
        ("Stage 1, no process", 0.758, 0.727, 0.790, GREEN_T, GREEN_D),
        ("Size-only logistic floor", 0.734, 0.700, 0.765, GREY_T, INK2),
        ("Logistic regression", 0.757, 0.728, 0.788, GREY_T, INK2),
    ]
    x0, x1, v0, v1 = 330, 975, 0.67, 0.81

    def xval(value):
        return x0 + (value - v0) / (v1 - v0) * (x1 - x0)

    top, step = 58, 41
    for index, (label, value, low, high, fill, stroke) in enumerate(rows):
        y = top + index * step
        d.text(0, y + 5, label, size=BS, weight=600 if label.startswith("C ") else 400, color=INK)
        d.raw(f'<line x1="{xval(low):.1f}" y1="{y}" x2="{xval(high):.1f}" y2="{y}" '
              f'stroke="{stroke}" stroke-width="2.4"/>')
        for edge in (low, high):
            d.raw(f'<line x1="{xval(edge):.1f}" y1="{y - 6}" x2="{xval(edge):.1f}" y2="{y + 6}" '
                  f'stroke="{stroke}" stroke-width="2.2"/>')
        d.circle(xval(value), y, 7, fill, stroke, sw=1.5)
        d.text(xval(high) + 10, y + 5, f"{value:.3f}", size=NS, weight=600, color=INK)
    axis = top + len(rows) * step - 5
    d.raw(f'<line x1="{x0}" y1="{axis}" x2="{x1}" y2="{axis}" stroke="{FAINT}" stroke-width="1.2"/>')
    for tick in (0.68, 0.71, 0.74, 0.77, 0.80):
        x = xval(tick)
        d.raw(f'<line x1="{x:.1f}" y1="{axis}" x2="{x:.1f}" y2="{axis + 6}" stroke="{FAINT}" stroke-width="1.2"/>')
        d.text(x, axis + 23, f"{tick:.2f}", size=LS, color=MUTED, anchor="middle")
    return d.svg()


def fig_localisation():
    """Method and line MRR for the three completed descriptive rankers."""
    d = Diagram()
    d.caps(0, 14, "DESCRIPTIVE LOCALISATION MRR: 238 PRS")
    rankers = [
        ("GNNExplainer", BLUE, BLUE_D, (0.415, 0.129)),
        ("Largest location", GREEN, GREEN_D, (0.471, 0.200)),
        ("Deterministic random", GREY_T, INK2, (0.347, 0.092)),
    ]
    base, scale = 285, 470
    group_width, bar_width, bar_gap = 320, 78, 30
    for tick in (0.1, 0.2, 0.3, 0.4, 0.5):
        y = base - tick * scale
        d.raw(f'<line x1="0" y1="{y:.1f}" x2="1000" y2="{y:.1f}" stroke="{LINE}" '
              'stroke-width="1" stroke-dasharray="4 4"/>')
        d.text(997, y - 4, f"{tick:.1f}", size=LS, color=MUTED, anchor="end")
    for index, (name, fill, stroke, values) in enumerate(rankers):
        start = index * group_width + 65
        for level, value in enumerate(values):
            x = start + level * (bar_width + bar_gap)
            height = value * scale
            d.rect(x, base - height, bar_width, height, fill, stroke, sw=1.2, r=5)
            d.text(x + bar_width / 2, base - height - 9, f"{value:.3f}", size=BS,
                   weight=600, color=INK, anchor="middle")
            d.text(x + bar_width / 2, base + 22, "Method" if level == 0 else "Line",
                   size=NS, color=INK2, anchor="middle")
        d.text(start + (2 * bar_width + bar_gap) / 2, base + 49, name, size=BS,
               weight=600, color=INK, anchor="middle")
    d.raw(f'<line x1="0" y1="{base}" x2="1000" y2="{base}" stroke="{INK2}" stroke-width="1.2"/>')
    d.text(500, base + 78, "The fixed paired tests wait for the counterfactual ranker.",
           size=NS, color=MUTED, anchor="middle")
    return d.svg()


def fig_status():
    """Evidence flow from completed analyses to the remaining Stage 2 gate."""
    d = Diagram()
    d.caps(0, 14, "STAGE 2 DELIVERY PATH")
    widths = [174, 174, 174, 174, 174]
    xs = [0, 205, 410, 615, 820]
    titles = ["S11 prediction", "S12 fix replay", "Three baselines", "Fourth ranker", "Final package"]
    bodies = [
        "RQ4 complete\n879 test PRs",
        "No-go complete\n77 eligible PRs",
        "Descriptive only\n238 PRs",
        "Engine pending\nGPU access needed",
        "Six tests, cost,\nattrition and report",
    ]
    kinds = ["green", "green", "green", "amber", "grey"]
    boxes = []
    for x, width, title, body, kind in zip(xs, widths, titles, bodies, kinds):
        boxes.append(d.box(x, 55, width, title, body, kind=kind, h=112, align="center", valign="center"))
    for left, right in zip(boxes, boxes[1:]):
        d.arrow([left.r(), right.l()], color=GREEN if right is not boxes[3] else AMBER)
    d.text(500, 205, "Stage 3 and S13 are outside this report and remain deferred.",
           size=BS, weight=600, color=INK2, anchor="middle")
    return d.svg()


FIGURES = {
    "auc": fig_auc,
    "localisation": fig_localisation,
    "status": fig_status,
}
