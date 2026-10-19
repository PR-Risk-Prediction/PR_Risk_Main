"""A small SVG diagram library in the report's design system.

Text is measured with the real Inter font files, so wrapping matches what Chrome renders.
All diagrams use a 1000-unit wide coordinate system and are shown at full text width, so
font sizes are the same in every figure.
"""
import os
from PIL import ImageFont

HERE = os.path.dirname(os.path.abspath(__file__))
FONT_DIR = os.path.join(HERE, "fonts")

INK = "#2b3440"
INK2 = "#46515f"
MUTED = "#697584"
FAINT = "#9aa5b1"
LINE = "#dde3e8"
BLUE = "#4ea7de"
BLUE_D = "#22709f"
BLUE_T = "#e7f2fa"
BLUE_TT = "#f4f9fd"
AMBER = "#df9a2d"
AMBER_D = "#93600f"
AMBER_T = "#fff5e3"
GREEN = "#3d9a6a"
GREEN_D = "#2a6e4a"
GREEN_T = "#e9f5ef"
RED = "#c8553d"
RED_D = "#9f3f2b"
RED_T = "#fcece8"
DARK = "#2a3340"
GREY_T = "#f2f5f6"
WHITE = "#ffffff"

TS = 18.5   # box title
BS = 16.5   # box body
NS = 15.0   # notes, small text
LS = 14.0   # arrow labels, pills

KINDS = {
    "white": dict(fill=WHITE, stroke=DARK, title=INK, body=INK2, note=MUTED),
    "line": dict(fill=WHITE, stroke=LINE, title=INK, body=INK2, note=MUTED),
    "blue": dict(fill=BLUE_T, stroke=BLUE, title=BLUE_D, body=INK2, note=MUTED),
    "amber": dict(fill=AMBER_T, stroke=AMBER, title=AMBER_D, body=INK2, note=MUTED),
    "green": dict(fill=GREEN_T, stroke=GREEN, title=GREEN_D, body=INK2, note=MUTED),
    "red": dict(fill=RED_T, stroke=RED, title=RED_D, body=INK2, note=MUTED),
    "grey": dict(fill=GREY_T, stroke=FAINT, title=INK, body=INK2, note=MUTED),
    "dark": dict(fill=DARK, stroke=DARK, title=WHITE, body="#d9dee4", note="#aab4bf"),
    "dashed": dict(fill=WHITE, stroke=FAINT, title=INK, body=INK2, note=MUTED),
}

PILLS = {
    "blue": (BLUE_T, BLUE_D),
    "amber": (AMBER_T, AMBER_D),
    "green": (GREEN_T, GREEN_D),
    "red": (RED_T, RED_D),
    "dark": (DARK, WHITE),
    "grey": (GREY_T, INK2),
    "white": (WHITE, INK2),
}

_FILES = {
    (400, False): "Inter-Regular.ttf",
    (500, False): "Inter-Medium.ttf",
    (600, False): "Inter-SemiBold.ttf",
    (700, False): "Inter-Bold.ttf",
    (800, False): "Inter-ExtraBold.ttf",
    (400, True): "Inter-Italic.ttf",
    (500, True): "Inter-MediumItalic.ttf",
    (600, True): "Inter-SemiBoldItalic.ttf",
}
_cache = {}


def _font(weight, italic):
    key = (weight, italic)
    if key not in _cache:
        _cache[key] = ImageFont.truetype(os.path.join(FONT_DIR, _FILES[key]), 200)
    return _cache[key]


def tw(s, size, weight=400, italic=False, spacing=0.0):
    """Width of a string in user units."""
    return _font(weight, italic).getlength(s) * size / 200.0 + spacing * max(len(s) - 1, 0)


def wrap(s, width, size, weight=400, italic=False):
    out = []
    for para in s.split("\n"):
        cur = ""
        for word in para.split():
            t = word if not cur else cur + " " + word
            if not cur or tw(t, size, weight, italic) <= width:
                cur = t
            else:
                out.append(cur)
                cur = word
        out.append(cur)
    return out


def esc(s):
    return s.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")


class Box:
    def __init__(self, x, y, w, h):
        self.x, self.y, self.w, self.h = x, y, w, h

    @property
    def cx(self):
        return self.x + self.w / 2

    @property
    def cy(self):
        return self.y + self.h / 2

    @property
    def right(self):
        return self.x + self.w

    @property
    def bottom(self):
        return self.y + self.h

    def r(self, dy=0.0):
        return (self.right, self.cy + dy)

    def l(self, dy=0.0):
        return (self.x, self.cy + dy)

    def t(self, dx=0.0):
        return (self.cx + dx, self.y)

    def b(self, dx=0.0):
        return (self.cx + dx, self.bottom)


class Diagram:
    def __init__(self, w=1000):
        self.w = w
        self.layers = {"panel": [], "arrow": [], "box": [], "front": []}
        self.markers = {}
        self.max_y = 0.0

    # ------------------------------------------------------------------ basics
    def _ext(self, y):
        self.max_y = max(self.max_y, y)

    def text(self, x, y, s, size=BS, weight=400, color=INK, anchor="start", italic=False,
             spacing=0.0, layer="box", upper=False):
        if upper:
            s = s.upper()
        attrs = f'x="{x:.1f}" y="{y:.1f}" font-size="{size}" font-weight="{weight}" fill="{color}"'
        if anchor != "start":
            attrs += f' text-anchor="{anchor}"'
        if italic:
            attrs += ' font-style="italic"'
        if spacing:
            attrs += f' letter-spacing="{spacing}"'
        self.layers[layer].append(f"<text {attrs}>{esc(s)}</text>")
        self._ext(y + size * 0.3)

    def rect(self, x, y, w, h, fill, stroke=None, sw=1.3, r=9, dashed=False, layer="box", opacity=None):
        a = f'x="{x:.1f}" y="{y:.1f}" width="{w:.1f}" height="{h:.1f}" rx="{r}" fill="{fill}"'
        if stroke:
            a += f' stroke="{stroke}" stroke-width="{sw}"'
            if dashed:
                a += ' stroke-dasharray="6 4"'
        if opacity is not None:
            a += f' fill-opacity="{opacity}"'
        self.layers[layer].append(f"<rect {a}/>")
        self._ext(y + h)

    def circle(self, cx, cy, r, fill, stroke=None, sw=1.3, layer="box"):
        a = f'cx="{cx:.1f}" cy="{cy:.1f}" r="{r}" fill="{fill}"'
        if stroke:
            a += f' stroke="{stroke}" stroke-width="{sw}"'
        self.layers[layer].append(f"<circle {a}/>")
        self._ext(cy + r)

    def raw(self, s, layer="box"):
        self.layers[layer].append(s)

    # ------------------------------------------------------------------ pills and labels
    def pill_w(self, s, size=LS - 1.5):
        return tw(s.upper(), size, 700, spacing=1.2) + 16

    def pill(self, x, y, s, kind="blue", size=LS - 1.5, layer="box", bg=None):
        bg0, fg = PILLS[kind]
        bg = bg or bg0
        w = self.pill_w(s, size)
        h = size + 9
        self.rect(x, y, w, h, bg, r=h / 2, layer=layer)
        self.text(x + 8, y + h / 2 + size * 0.36, s, size=size, weight=700, color=fg,
                  spacing=1.2, layer=layer, upper=True)
        return w, h

    def label(self, x, y, s, color=MUTED, size=LS, weight=500, anchor="middle", bg=WHITE, italic=False):
        w = tw(s, size, weight, italic)
        if anchor == "middle":
            x0 = x - w / 2
        elif anchor == "end":
            x0 = x - w
        else:
            x0 = x
        if bg:
            self.rect(x0 - 4, y - size * 0.9, w + 8, size * 1.3, bg, r=3, layer="front")
        self.text(x, y, s, size=size, weight=weight, color=color, anchor=anchor, italic=italic, layer="front")

    def caps(self, x, y, s, color=MUTED, size=LS - 1, weight=700, anchor="start", layer="box"):
        self.text(x, y, s, size=size, weight=weight, color=color, anchor=anchor, spacing=1.4,
                  layer=layer, upper=True)

    # ------------------------------------------------------------------ boxes
    def _lines(self, w, title, body, note, ts, bs, ns, px, bullets, tweight, title_cut=0.0):
        inner = w - 2 * px
        tl = wrap(title, inner - title_cut, ts, tweight) if title else []
        bl = []
        if body:
            items = [body] if isinstance(body, str) else list(body)
            for it in items:
                if bullets:
                    ls = wrap(it, inner - 13, bs)
                    bl.append(("b", ls[0]))
                    bl += [("c", x) for x in ls[1:]]
                else:
                    bl += [("p", x) for x in wrap(it, inner, bs)]
        nl = wrap(note, inner, ns, 400, True) if note else []
        return tl, bl, nl

    def measure(self, w, title=None, body=None, note=None, ts=TS, bs=BS, ns=NS, px=14, py=12,
                bullets=False, tag=None, tweight=600, min_h=0, tag_pos="top"):
        cut = self.pill_w(tag) + 10 if (tag and tag_pos == "right") else 0.0
        tl, bl, nl = self._lines(w, title, body, note, ts, bs, ns, px, bullets, tweight, cut)
        h = self._content_h(tl, bl, nl, ts, bs, ns) + (LS + 15 if (tag and tag_pos == "top") else 0) + 2 * py
        return max(h, min_h)

    @staticmethod
    def _content_h(tl, bl, nl, ts, bs, ns):
        h = len(tl) * ts * 1.28 + len(bl) * bs * 1.38 + len(nl) * ns * 1.38
        if tl and (bl or nl):
            h += 5
        if bl and nl:
            h += 4
        return h

    def box(self, x, y, w, title=None, body=None, note=None, kind="white", h=None, align="left",
            valign="middle", dashed=False, ts=TS, bs=BS, ns=NS, px=14, py=12, r=9, bullets=False,
            tag=None, tag_kind="blue", tweight=600, sw=1.3, min_h=0, tag_pos="top"):
        k = KINDS[kind]
        cut = self.pill_w(tag) + 10 if (tag and tag_pos == "right") else 0.0
        tl, bl, nl = self._lines(w, title, body, note, ts, bs, ns, px, bullets, tweight, cut)
        ch = self._content_h(tl, bl, nl, ts, bs, ns)
        tag_h = LS + 15 if (tag and tag_pos == "top") else 0
        if h is None:
            h = max(ch + tag_h + 2 * py, min_h)
        self.rect(x, y, w, h, k["fill"], k["stroke"], sw=sw, r=r, dashed=dashed)
        if valign == "middle":
            cy = y + (h - ch - tag_h) / 2 + tag_h
        else:
            cy = y + py + tag_h
        if tag and tag_pos == "right":
            ph = LS - 1.5 + 9
            self.pill(x + w - px - self.pill_w(tag), cy + ts * 1.28 / 2 - ph / 2, tag, tag_kind,
                      bg=WHITE if (tag_kind == kind and kind != "white") else None)
        elif tag:
            if align == "center":
                tx = x + (w - self.pill_w(tag)) / 2
            else:
                tx = x + px
            ty = (y + (h - ch - tag_h) / 2) if valign == "middle" else y + py
            self.pill(tx, ty, tag, tag_kind, bg=WHITE if (tag_kind == kind and kind != "white") else None)
        if align == "center":
            ax, anchor = x + w / 2, "middle"
        else:
            ax, anchor = x + px, "start"
        for s in tl:
            lh = ts * 1.28
            self.text(ax, cy + lh / 2 + ts * 0.355, s, size=ts, weight=tweight, color=k["title"], anchor=anchor)
            cy += lh
        if tl and (bl or nl):
            cy += 5
        for kind_, s in bl:
            lh = bs * 1.38
            base = cy + lh / 2 + bs * 0.355
            if kind_ == "b":
                self.circle(ax + 3.5, base - bs * 0.33, 2.4, k["body"])
                self.text(ax + 13, base, s, size=bs, color=k["body"])
            elif kind_ == "c":
                self.text(ax + 13, base, s, size=bs, color=k["body"])
            else:
                self.text(ax, base, s, size=bs, color=k["body"], anchor=anchor)
            cy += lh
        if bl and nl:
            cy += 4
        for s in nl:
            lh = ns * 1.38
            self.text(ax, cy + lh / 2 + ns * 0.355, s, size=ns, color=k["note"], anchor=anchor, italic=True)
            cy += lh
        return Box(x, y, w, h)

    def diamond(self, cx, cy, w, h, title, body=None, kind="amber"):
        k = KINDS[kind]
        pts = f"{cx:.1f},{cy - h / 2:.1f} {cx + w / 2:.1f},{cy:.1f} {cx:.1f},{cy + h / 2:.1f} {cx - w / 2:.1f},{cy:.1f}"
        self.raw(f'<polygon points="{pts}" fill="{k["fill"]}" stroke="{k["stroke"]}" stroke-width="1.3" stroke-linejoin="round"/>')
        tl = wrap(title, w * 0.56, TS - 1, 600)
        bl = wrap(body, w * 0.6, NS) if body else []
        th = len(tl) * (TS - 1) * 1.25 + len(bl) * NS * 1.3 + (3 if bl else 0)
        y = cy - th / 2
        for s in tl:
            lh = (TS - 1) * 1.25
            self.text(cx, y + lh / 2 + (TS - 1) * 0.355, s, size=TS - 1, weight=600, color=INK, anchor="middle")
            y += lh
        y += 3 if bl else 0
        for s in bl:
            lh = NS * 1.3
            self.text(cx, y + lh / 2 + NS * 0.355, s, size=NS, color=MUTED, anchor="middle")
            y += lh
        self._ext(cy + h / 2)
        return Box(cx - w / 2, cy - h / 2, w, h)

    def cylinder(self, x, y, w, h, title, body=None, kind="grey"):
        k = KINDS[kind]
        ry = 9
        path = (f"M{x:.1f},{y + ry:.1f} A{w / 2:.1f},{ry} 0 0 1 {x + w:.1f},{y + ry:.1f} "
                f"L{x + w:.1f},{y + h - ry:.1f} A{w / 2:.1f},{ry} 0 0 1 {x:.1f},{y + h - ry:.1f} Z")
        self.raw(f'<path d="{path}" fill="{k["fill"]}" stroke="{k["stroke"]}" stroke-width="1.3"/>')
        self.raw(f'<path d="M{x:.1f},{y + ry:.1f} A{w / 2:.1f},{ry} 0 0 0 {x + w:.1f},{y + ry:.1f}" '
                 f'fill="none" stroke="{k["stroke"]}" stroke-width="1.3"/>')
        tl = wrap(title, w - 20, TS, 600)
        bl = wrap(body, w - 20, BS) if body else []
        th = len(tl) * TS * 1.28 + len(bl) * BS * 1.36 + (4 if bl else 0)
        cy = y + ry + (h - ry - th) / 2
        for s in tl:
            lh = TS * 1.28
            self.text(x + w / 2, cy + lh / 2 + TS * 0.355, s, size=TS, weight=600, color=k["title"], anchor="middle")
            cy += lh
        cy += 4 if bl else 0
        for s in bl:
            lh = BS * 1.36
            self.text(x + w / 2, cy + lh / 2 + BS * 0.355, s, size=BS, color=k["body"], anchor="middle")
            cy += lh
        self._ext(y + h)
        return Box(x, y, w, h)

    def panel(self, x, y, w, h, kind="grey", title=None, title_color=None, dashed=False, stroke=None):
        fills = {"grey": GREY_T, "blue": BLUE_TT, "amber": "#fffaf0", "green": "#f3faf6", "white": WHITE}
        self.rect(x, y, w, h, fills[kind], stroke, sw=1.1, r=12, dashed=dashed, layer="panel")
        if title:
            self.caps(x + 16, y + 26, title, color=title_color or MUTED, layer="panel")
        return Box(x, y, w, h)

    # ------------------------------------------------------------------ arrows
    def _marker(self, color):
        name = "ah" + color.strip("#")
        if name not in self.markers:
            self.markers[name] = (
                f'<marker id="{name}" viewBox="0 0 10 10" refX="9.2" refY="5" markerWidth="9" '
                f'markerHeight="9" markerUnits="userSpaceOnUse" orient="auto-start-reverse">'
                f'<path d="M0,0.6 L10,5 L0,9.4 z" fill="{color}"/></marker>')
        return name

    def arrow(self, pts, color=INK2, sw=1.5, dashed=False, head=True, r=8, start_head=False):
        d = _rounded(pts, r)
        a = f'd="{d}" fill="none" stroke="{color}" stroke-width="{sw}" stroke-linejoin="round" stroke-linecap="round"'
        if dashed:
            a += ' stroke-dasharray="5 4"'
        if head:
            a += f' marker-end="url(#{self._marker(color)})"'
        if start_head:
            a += f' marker-start="url(#{self._marker(color)})"'
        self.layers["arrow"].append(f"<path {a}/>")
        for p in pts:
            self._ext(p[1])

    # ------------------------------------------------------------------ output
    def svg(self, pad_bottom=6):
        h = self.max_y + pad_bottom
        defs = "".join(self.markers.values())
        body = "".join(self.layers["panel"] + self.layers["arrow"] + self.layers["box"] + self.layers["front"])
        return (f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="-2 -2 {self.w + 4} {h + 4:.0f}" '
                f'font-family="Inter, sans-serif" role="img"><defs>{defs}</defs>{body}</svg>')


def _rounded(pts, r):
    """Path through points with rounded corners."""
    if len(pts) == 2:
        (x1, y1), (x2, y2) = pts
        return f"M{x1:.1f},{y1:.1f} L{x2:.1f},{y2:.1f}"
    out = [f"M{pts[0][0]:.1f},{pts[0][1]:.1f}"]
    for i in range(1, len(pts) - 1):
        (x0, y0), (x1, y1), (x2, y2) = pts[i - 1], pts[i], pts[i + 1]
        d1 = ((x1 - x0) ** 2 + (y1 - y0) ** 2) ** 0.5
        d2 = ((x2 - x1) ** 2 + (y2 - y1) ** 2) ** 0.5
        rr = min(r, d1 / 2, d2 / 2)
        if rr < 0.5:
            out.append(f"L{x1:.1f},{y1:.1f}")
            continue
        ax, ay = x1 - (x1 - x0) / d1 * rr, y1 - (y1 - y0) / d1 * rr
        bx, by = x1 + (x2 - x1) / d2 * rr, y1 + (y2 - y1) / d2 * rr
        out.append(f"L{ax:.1f},{ay:.1f} Q{x1:.1f},{y1:.1f} {bx:.1f},{by:.1f}")
    out.append(f"L{pts[-1][0]:.1f},{pts[-1][1]:.1f}")
    return " ".join(out)


def hv(a, b, xm=None):
    """Horizontal, then vertical, then horizontal."""
    (x1, y1), (x2, y2) = a, b
    if abs(y1 - y2) < 0.5:
        return [a, b]
    xm = (x1 + x2) / 2 if xm is None else xm
    return [a, (xm, y1), (xm, y2), b]


def vh(a, b, ym=None):
    """Vertical, then horizontal, then vertical."""
    (x1, y1), (x2, y2) = a, b
    if abs(x1 - x2) < 0.5:
        return [a, b]
    ym = (y1 + y2) / 2 if ym is None else ym
    return [a, (x1, ym), (x2, ym), b]
