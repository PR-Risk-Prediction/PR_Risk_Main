"""Shared drawing helpers for the codebase design figures (svglib, the report kit's diagram library)."""
from svglib import (Diagram, hv, vh, wrap, tw, TS, BS, NS, LS, INK, INK2, MUTED, FAINT, LINE, BLUE, BLUE_D,
                    BLUE_T, AMBER, AMBER_D, AMBER_T, GREEN, GREEN_D, GREEN_T, RED, RED_D, RED_T, DARK, GREY_T,
                    WHITE)

__all__ = ["Diagram", "hv", "vh", "wrap", "tw", "TS", "BS", "NS", "LS", "INK", "INK2", "MUTED", "FAINT", "LINE",
           "BLUE", "BLUE_D", "BLUE_T", "AMBER", "AMBER_D", "AMBER_T", "GREEN", "GREEN_D", "GREEN_T", "RED", "RED_D",
           "RED_T", "DARK", "GREY_T", "WHITE", "row_height", "row", "chain", "fan_in", "fan_out", "ftitle", "fbox",
           "fmeasure", "fcyl"]


def ftitle(name, w, ts=TS, pad=28, weight=600):
    """A file name as a box title. The library wraps only at spaces, so a name too long for one line gets
    a space after the underscore or slash that splits it best, and wraps there."""
    room = w - pad
    if " " in name or tw(name, ts, weight) <= room:
        return name
    cuts = [i + 1 for i, ch in enumerate(name[:-1]) if ch in "_/" and 3 <= i + 1 <= len(name) - 3]
    best = None
    for c in cuts:
        a, b = name[:c], name[c:]
        if tw(a, ts, weight) <= room:
            best = c                        # the latest cut whose first part still fits
    if best is None:
        return name
    rest = ftitle(name[best:], w, ts, pad, weight)
    return name[:best] + " " + rest


def fbox(d, x, y, w, name, body=None, note=None, kind="white", h=None, ts=TS, **kw):
    """A box whose title is a file name."""
    return d.box(x, y, w, ftitle(name, w, ts), body, note, kind=kind, h=h, ts=ts, **kw)


def fmeasure(d, w, name, body=None, note=None, ts=TS):
    return d.measure(w, ftitle(name, w, ts), body, note, ts=ts)


def fcyl(d, x, y, w, h, name, body=None, kind="grey"):
    """A cylinder whose title is a file or collection name (cylinders pad 10 on each side)."""
    return d.cylinder(x, y, w, h, ftitle(name, w, TS, pad=20), body, kind=kind)


def row_height(d, w, items, **kw):
    """The height every box of a row needs: the tallest of them."""
    return max(d.measure(w, *item[:3], **kw) for item in items)


def row(d, x0, y, w, gap, items, kinds, h=None, **kw):
    """A row of equal boxes, left to right. items: (title, body, note) tuples; kinds: one kind or a list."""
    h = h or row_height(d, w, items, **kw)
    kinds = kinds if isinstance(kinds, list) else [kinds] * len(items)
    return [d.box(x0 + i * (w + gap), y, w, *item[:3], kind=k, h=h, **kw) for i, (item, k) in enumerate(zip(items, kinds))]


def chain(d, boxes, color=INK2):
    """Arrows from each box to the next, left to right."""
    for a, b in zip(boxes, boxes[1:]):
        d.arrow([a.r(), b.l()], color=color)


def fan_in(d, sources, dest, xm, color=INK2):
    """Arrows from several boxes into one, merging on a shared trunk at x = xm."""
    for s in sources:
        d.arrow(hv(s.r(), dest.l(), xm=xm), color=color)


def fan_out(d, source, dests, xm, color=INK2):
    """Arrows from one box into several, splitting on a shared trunk at x = xm."""
    for t in dests:
        d.arrow(hv(source.r(), t.l(), xm=xm), color=color)
