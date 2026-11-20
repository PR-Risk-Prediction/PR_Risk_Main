# Report kit

Builds A4 PDF reports in the project's house style, with diagrams drawn as vector graphics in the same
font and colours as the text. [SKILL.md](SKILL.md) is the full guide: workflow, writing rules,
components, colours, diagrams and pagination.

Claude Code loads the guide as the `pdf-report` skill, through
[.claude/skills/pdf-report/SKILL.md](../../.claude/skills/pdf-report/SKILL.md). Asking Claude for a
report or a PDF for the supervisors is enough for it to follow the guide.

## Quick start

```
cp -r docs/report_kit/template docs/studies/my_report_src
# edit report.json, content.html and figures.py
python docs/report_kit/build.py docs/studies/my_report_src --pages
```

The PDF goes where `report.json` says. `build/pages/contact.png` shows every page at once for
checking.

| Command | Does |
|---|---|
| `python build.py <folder>` | builds the PDF |
| `python build.py <folder> --pages` | also renders each page and a contact sheet |
| `python build.py <folder> --figures` | renders each figure alone |

Needs Python with Pillow, and Google Chrome or Microsoft Edge. PyMuPDF (`pip install pymupdf`) adds
bookmarks, metadata and the previews. The Inter font is downloaded into `fonts/` on the first build.

## Reports built with it

- [Empirical_Study_Design.pdf](../studies/Empirical_Study_Design.pdf), sources in
  [studies/report_src/](../studies/report_src/)
