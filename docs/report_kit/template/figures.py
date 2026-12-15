"""Figures for the template report. Each function returns one SVG string.

Every figure is drawn 1000 units wide and shown at full text width, so a given font size looks the
same in every figure. Measure boxes first, then place them; see the diagram guide in SKILL.md.
"""
from svglib import (Diagram, hv, TS, BS, NS, INK, INK2, MUTED, LINE, BLUE, BLUE_D, BLUE_T, GREEN,
                    GREEN_D, RED, RED_D, FAINT)


def fig_flow():
    """A left-to-right flow that branches, meets at a decision, and ends in two outcomes."""
    d = Diagram()
    top = 0
    # 1. measure the two branch boxes so they can share one height
    a = ("Apply the change", "the edit we want to test")
    b = ("Apply random edits", "same size, five times")
    h = max(d.measure(200, *a), d.measure(200, *b))
    ea = d.box(190, top, 200, *a, kind="green", h=h)
    eb = d.box(190, top + h + 24, 200, *b, kind="grey", h=h)
    # 2. centre the input on the branches
    mid = (ea.y + eb.bottom) / 2
    hp = d.measure(150, "Input", "one item from the test set")
    p = d.box(0, mid - hp / 2, 150, "Input", "one item from the test set", kind="blue")
    for e in (ea, eb):
        d.arrow(hv(p.r(), e.l(), xm=170))          # shared trunk at x=170
    # 3. a decision diamond the branches merge into
    dm = d.diamond(530, mid, 200, 160, "Clearly better?", "paired test, fixed in advance")
    for e in (ea, eb):
        d.arrow(hv(e.r(), (dm.x, mid), xm=412))
    # 4. outcomes, coloured by meaning
    go = ("Go", "the result supports the design")
    ng = ("No-go", "the design changes")
    hg = max(d.measure(220, *go), d.measure(220, *ng))
    gb = d.box(720, top, 220, *go, kind="green", h=hg)
    nb = d.box(720, eb.bottom - hg, 220, *ng, kind="red", h=hg)
    # both outcomes leave from the diamond's right point and split on a shared trunk
    trunk = dm.right + 40
    d.arrow(hv((dm.right, mid), gb.l(), xm=trunk), color=GREEN)
    d.arrow(hv((dm.right, mid), nb.l(), xm=trunk), color=RED)
    d.label(trunk + 8, gb.cy - 8, "yes", color=GREEN_D, anchor="start", weight=700)
    d.label(trunk + 8, nb.cy + 22, "no", color=RED_D, anchor="start", weight=700)
    return d.svg()


def fig_bars():
    """A bar chart with values on top and counts underneath."""
    d = Diagram()
    d.caps(0, 14, "Share of items by group")
    groups = ["Group A", "Group B", "Group C", "Group D"]
    values = [62.0, 55.5, 48.0, 51.0]
    counts = [120, 410, 395, 60]
    base, scale = 230, 2.4                       # 100% would be 240 units tall
    slot = 1000 / len(groups)
    d.raw(f'<line x1="0" y1="{base - 50 * scale}" x2="1000" y2="{base - 50 * scale}" stroke="{FAINT}" '
          f'stroke-width="1" stroke-dasharray="4 4"/>')
    d.label(998, base - 50 * scale + 5, "50%", color=MUTED, anchor="end", size=NS)
    for i, (g, v, n) in enumerate(zip(groups, values, counts)):
        x = slot * i + (slot - 90) / 2
        small = n < 100                           # light bars mark small samples
        d.rect(x, base - v * scale, 90, v * scale, BLUE_T if small else BLUE, BLUE if small else None, r=4)
        d.text(x + 45, base - v * scale - 9, f"{v:.1f}%", size=BS, weight=600, color=INK, anchor="middle")
        d.text(x + 45, base + 22, g, size=BS, weight=600, color=INK2, anchor="middle")
        d.text(x + 45, base + 42, f"{n} items", size=NS, color=MUTED, anchor="middle")
    d.raw(f'<line x1="0" y1="{base}" x2="1000" y2="{base}" stroke="{INK2}" stroke-width="1.2"/>')
    return d.svg()


# content.html places a figure with <!--FIG:name-->, using these names
FIGURES = {
    "flow": fig_flow,
    "bars": fig_bars,
}
