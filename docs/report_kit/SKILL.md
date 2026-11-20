---
name: pdf-report
description: "Build a polished A4 PDF report in the PR risk project's house style (Inter type, blue accent, coloured callouts, rounded tables, native vector diagrams) with docs/report_kit. Use this skill whenever a document has to reach supervisors, examiners or the team as a PDF: a study design, a discussion paper answering feedback, a status or progress report, a methodology write-up, or a PDF edition of any markdown in docs/. Also use it when the user asks for a report in the same style as Process_Features_Two_Head_Design.pdf or Empirical_Study_Design.pdf, wants readable diagrams in a report, or wants one of those PDFs revised, restyled or rebuilt, even if they only say make a pdf or write this up for my supervisors. Prefer it over generic PDF tooling for any report in this project. Do not use it for slide decks, Word documents, or reading and extracting text from existing PDFs."
---

# Making a PDF report with the report kit

The kit turns one HTML file of content and one Python file of figures into an A4 PDF in the house
style: Inter type, a blue accent, coloured callouts, rounded tables, and diagrams drawn as vector
graphics in the same font and palette as the text.

Claude Code loads this guide as the `pdf-report` skill. The skill's entry point is
`.claude/skills/pdf-report/SKILL.md`, which sends Claude here, so this file stays the only copy of the
guide. If the trigger description changes, change it in both files.

Two reports define the style:

- `docs/studies/Process_Features_Two_Head_Design.pdf` set it.
- `docs/studies/Empirical_Study_Design.pdf` was built with this kit. Its sources in
  `docs/studies/report_src/` are the worked example: twelve figures in `figures.py` cover most
  layouts you will need.

## When to use it

Use it when a document goes to supervisors, examiners or the whole team as a PDF: a study design, a
discussion paper answering feedback, or a status or progress report.

The markdown in `docs/` stays the working source of truth. The PDF is a readable edition of it, not a
copy. Do not use the kit for slide decks, or for documents that only ever live in the repository.

## What is in the kit

| File | Role |
|---|---|
| `build.py` | builds a report folder into a PDF; `--pages` renders every page and a contact sheet, `--figures` renders each figure alone |
| `style.css` | the design system: page size, type scale, colours, every component |
| `svglib.py` | the diagram library. Measures text with the real Inter fonts, so wrapping matches the PDF |
| `template/` | a starter report that uses every component once, with two example figures |
| `fonts/` | Inter, downloaded on the first build and not committed |

A report folder holds three files: `report.json` (title, footer, authors, output path),
`content.html` (the text) and `figures.py` (the figures). Its `build/` folder holds working files and
is not committed.

## Workflow

1. **Write for one reader.** Name the audience and the one question the report answers before writing
   anything. Supervisors want the answer, the evidence and what changes. Skip how the work was
   organised.
2. **Copy `template/`** next to where the PDF will live, for example `docs/studies/<name>_src/`.
3. **Fill `report.json`.** `output` is relative to the report folder; put the PDF next to its
   markdown, for example `"../My_Report.pdf"`.
4. **Write `content.html`** from the markdown, following "From markdown to report" below.
5. **Draw the figures** in `figures.py`, following the diagram guide.
6. **Build and look:** `python docs/report_kit/build.py <report_folder> --pages`, then open
   `build/pages/contact.png` and every page image.
7. **Fix and rebuild** until no page has a stranded heading, a half-empty page that could be
   avoided, clipped text or a figure split from its caption. See "Pagination".
8. **Deliver.** Commit the report folder (without `build/`) and the PDF. Name the audience in one line
   when you hand it over.

## From markdown to report

A report is the markdown's argument made easy to read, not the markdown typeset.

- **Keep every fact and number. Change the presentation.**
- **Answer first.** The cover's "At a glance" panel holds why the report exists, the question, the
  answer or plan, and what keeps it honest. A reader who stops there should know the answer.
- **Numbers become figures.** A list of percentages becomes a bar chart, a set of rules with counts
  becomes bars, a set of options against criteria becomes a matrix.
- **Comparisons become tables or cards.** Two or three options of the same kind are cards; more, or
  with several attributes, a table.
- **Give each question a card** (`.rq`): the question, what we expect, how we measure it, and what it
  decides.
- **Close each analytic section with a green "How we will read the result" callout**, and the whole
  report with a decision table and a one-paragraph dark panel.
- **Put a glossary early** when readers come from different backgrounds.
- **Do not cite private notes, chats or drafts.** A report cites documents the reader can open.

## Writing rules

- Plain sentences, one idea each. Explain a technical term the first time it appears.
- **No em dashes or en dashes anywhere**, including figure text. Use commas, colons, or "to" for
  ranges. Check before delivering (see the checklist).
- Absolute dates ("19 October 2026"), never "last week".
- Mark measured numbers as measured and say where they came from: the query date, the file.
- Every figure has a numbered caption that says what it shows. Add "How to read it" when it has more
  than one path.
- Bold one phrase per paragraph at most: the one a skimming reader must see.

## Components

Every component below appears in `template/content.html`; copy from there.

| Component | Markup | Use it for |
|---|---|---|
| Cover | `section.cover` with `.cover-bar`, `.kicker`, `h1`, `.subtitle`, `.meta`, `.glance`, `.toc` | page 1; the footer is suppressed there |
| Section | `section.sec` (new page) or `section.sec.flow` (continues), `h2` with `span.n` and an `id`, then `p.lead` | every numbered section |
| Subsection | `h3` with `span.n` | |
| Small caps label | `div.label` | a heading over a table or list |
| Lists | `ul.plain`; `ol.steps` (dark numbers) | parallel points; ordered steps |
| Callout | `div.callout` plus `grey`, `amber`, `green` or `red`, with a `div.cl` label | quote; note or rule (blue); caution; how we read it; failure |
| Cards | `div.cards` (two) or `div.cards.three`, each `div.card` with a `span.pill` | options side by side |
| Numbered cards | `div.fcards` of `div.fc` with `span.i` | three to five findings or measurements |
| Stats strip | `div.stats` of `div.stat` (`.blue`, `.amber`, `.green`) | four headline numbers |
| Table | `table.t`; rows `.amber`, `.green`, `.blue`; first cell `td.k`; `table.t.compact` | anything with rows and columns |
| Question card | `div.rq` with `.rq-head` and a three-column `.rq-grid` | one research question |
| Figure | `figure` with `div.frame` holding the FIG marker, then `figcaption` (`b` number, `span.how`) | every diagram and chart |
| Dark panel | `div.darkpanel` | the whole argument in one paragraph |
| References | `div.refs` of `div.r` | numbered references |
| Keep together | `div.keep` | bind a heading to what follows it |

Pills (`span.pill`, plus `amber`, `green`, `red`, `dark`, `grey`) label cards, stages and outcomes.

## Colour carries meaning

Pick the meaning once per report and keep it in every figure, callout and pill.

| Colour | Hex (fill, line, text) | Meaning in this project |
|---|---|---|
| Blue | `#e7f2fa`, `#4ea7de`, `#22709f` | the model and its parts; notes and fixed rules; Stage 1 |
| Amber | `#fff5e3`, `#df9a2d`, `#93600f` | process and the author; cautions; decision diamonds |
| Green | `#e9f5ef`, `#3d9a6a`, `#2a6e4a` | code and the damage; good outcomes; "how we read it" |
| Red | `#fcece8`, `#c8553d`, `#9f3f2b` | impossible, failed, no-go |
| Grey | `#f2f5f6`, `#9aa5b1`, `#46515f` | baselines; neutral data; panels |
| Dark | `#2a3340` | decisions, summaries, Stage 2 |

Body text is `#2b3440`, muted text `#697584`, lines `#dde3e8`.

## Diagram guide

### Rules that keep diagrams readable

- **Draw every figure 1000 units wide.** Figures are shown at full text width, so a font size means the
  same in every figure. Titles are 18.5 units (about 8.6 pt), body 16.5 (7.7 pt), notes 15, labels 14.
  Never go below 14.
- **One idea per figure, three to twelve boxes.** If it needs more, split it into panels or two
  figures.
- **Boxes hold a title and at most three short lines.** Put detail in the caption or the text.
- **Flow runs left to right or top to bottom,** never both in one panel.
- **Colour by meaning** (table above), never for decoration.
- **Nothing may cross the right edge at 1000.** Labels near the edge anchor to the left of their line.
- **Arrows do not cross boxes or each other.** Re-route on a shared trunk, move a box, or replace the
  arrow with a matching colour tag.

### The library

```python
from svglib import Diagram, hv, vh, wrap, tw, TS, BS, NS, LS, BLUE, GREEN, GREEN_D, RED, RED_D, INK2

def fig_example():
    d = Diagram()                                   # 1000 units wide; height grows to fit
    h = max(d.measure(200, "Title", "body"), d.measure(200, "Other", "body"))
    a = d.box(0, 0, 200, "Title", "body", kind="blue", h=h)
    b = d.box(260, 0, 200, "Other", "body", note="an italic note", kind="white", h=h)
    d.arrow([a.r(), b.l()])
    return d.svg()

FIGURES = {"example": fig_example}                  # placed by <!--FIG:example--> in content.html
```

| Call | What it does |
|---|---|
| `d.measure(w, title, body, note, bullets=, tag=, tag_pos=)` | the height a box needs. Measure first, then place |
| `d.box(x, y, w, title, body, note, kind=, h=, align=, valign=, bullets=, tag=, tag_kind=, tag_pos=, dashed=)` | a rounded box. Returns a `Box` with `x y w h cx cy right bottom` and anchors `l() r() t() b()` |
| kinds | `white` (dark outline), `line` (light outline), `blue`, `amber`, `green`, `red`, `grey`, `dark`, `dashed` |
| `tag="Stage 1", tag_pos="right"` | a pill beside the title; `tag_pos="top"` puts it above and costs height |
| `d.diamond(cx, cy, w, h, title, body)` | a decision. Keep the text to a short title and one short line |
| `d.cylinder(x, y, w, h, title, body, kind)` | a data store |
| `d.panel(x, y, w, h, kind, title, title_color, stroke=)` | a tinted background area with a small-caps title; drawn behind everything |
| `d.arrow(points, color=, dashed=)` | a polyline with rounded corners and an arrowhead |
| `hv(a, b, xm=)`, `vh(a, b, ym=)` | orthogonal routes: across then down, or down then across |
| `d.label(x, y, text, color=, anchor=)` | a small label on a white background, for arrows |
| `d.caps(x, y, text, color=)`, `d.pill(...)`, `d.text(...)`, `d.rect(...)`, `d.circle(...)`, `d.raw(svg)` | lower-level drawing for charts and matrices |

### Recipes

- **Branch and merge.** Fan out from one box with `hv(src.r(), dst.l(), xm=trunk)` for each
  destination, using the same `xm`, so the arrows share one trunk. Merge the same way.
- **Decision.** Arrows go into the diamond's left point. Both outcomes leave from its right point on a
  shared trunk, with `yes` and `no` labels in the outcome colours (`template/figures.py`).
- **Rows of equal boxes.** Measure all of them, take the maximum height, and pass `h=` to each.
- **Centre a box on a group.** `y = (first.y + last.bottom) / 2 - height / 2`.
- **Panels and lanes.** Draw the content first, then the `d.panel` behind it, sized from the content.
- **Charts.** Bars with the value on top and the count underneath; a dashed reference line; light
  bars for small samples. See `fig_split` and `fig_strict` in `docs/studies/report_src/figures.py`.
- **Matrix.** Columns grouped under coloured caps headers, filled dots for "included" and hollow
  dots for "not"; see `fig_rq4` there.

### Mistakes we made, so you do not

| Symptom | Fix |
|---|---|
| A label is cut off at the right | anchor it `end`, or move it left of its line |
| Text spills out of a diamond | widen it to about 200 by 160, shorten the text to a title and one line |
| A pill is invisible on a box of the same colour | the library gives it a white background; keep `tag_kind` meaningful |
| Stage tags make boxes tall | use `tag_pos="right"` |
| An arrow runs through a diamond | leave from the right point, not the top |
| Dashed source arrows cross other arrows | route them around the outside, or drop them and use a colour tag |
| Text overlaps a line | move the label, or give it the white background `d.label` draws |

Check a figure alone with `python docs/report_kit/build.py <report_folder> --figures`.

## Pagination

Chrome lays out the pages, and it does not always keep a heading with the block that follows it.

- **Bind a heading to what follows it** with `<div class="keep">` around the heading, its intro
  sentence and the table, figure or cards it introduces. Chrome does not reliably honour
  `break-after: avoid` on headings.
- **Do not keep giant blocks together.** A block taller than the space left jumps to the next page and
  leaves a gap. Let long tables split (their header repeats), and split card grids into rows.
- **Start a section on a new page** (`section.sec`) only when it begins a new part. Otherwise use
  `section.sec.flow`.
- **Read the contact sheet.** For a half-empty page, see what jumped: move a smaller block before it,
  split it, or tighten text. Do not shrink fonts to make something fit.
- **Check wrapper nesting** after moving markup: a `keep` div closed in the wrong place silently
  swallows the rest of the section.

## Checklist before delivering

- [ ] `python docs/report_kit/build.py <folder> --pages` ran without warnings
- [ ] Every page image read: no stranded heading, no clipped text, no figure apart from its caption
- [ ] No em or en dashes: `python -c "import sys; print([f for f in sys.argv[1:] if any(chr(c) in open(f, encoding='utf-8').read() for c in (0x2013, 0x2014))])" content.html figures.py` prints `[]`
- [ ] Every number matches its source, and measured numbers say so
- [ ] Inter is embedded (the build warns if not); bookmarks and contents links work
- [ ] The PDF is next to its markdown, the report folder is committed, `build/` is not
- [ ] Nothing private is cited

## Troubleshooting

| Problem | Cause and fix |
|---|---|
| "No Chrome or Edge found" | set `REPORT_BROWSER` to the browser's executable |
| Fonts fall back to Arial | the PDF cannot reach the font files; build with `build.py`, which passes `--allow-file-access-from-files` |
| No bookmarks or metadata | install PyMuPDF: `pip install pymupdf` |
| "content.html asks for figure 'x'" | add `x` to `FIGURES` in `figures.py`, or fix the marker |
| The footer shows on the cover | keep `"cover": true` in `report.json` |
