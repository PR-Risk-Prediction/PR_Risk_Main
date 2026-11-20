---
name: pdf-report
description: "Build a polished A4 PDF report in the PR risk project's house style (Inter type, blue accent, coloured callouts, rounded tables, native vector diagrams) with docs/report_kit. Use this skill whenever a document has to reach supervisors, examiners or the team as a PDF: a study design, a discussion paper answering feedback, a status or progress report, a methodology write-up, or a PDF edition of any markdown in docs/. Also use it when the user asks for a report in the same style as Process_Features_Two_Head_Design.pdf or Empirical_Study_Design.pdf, wants readable diagrams in a report, or wants one of those PDFs revised, restyled or rebuilt, even if they only say make a pdf or write this up for my supervisors. Prefer it over generic PDF tooling for any report in this project. Do not use it for slide decks, Word documents, or reading and extracting text from existing PDFs."
---

# PDF reports in the house style

The full guide lives next to the kit it drives, in `docs/report_kit/SKILL.md`, so the two cannot
drift apart. Paths here are relative to the `PR_Risk_Main` repository root.

**Read `docs/report_kit/SKILL.md` in full before planning or writing anything, then follow it.** It
covers when to use the kit, the workflow, turning a markdown into a report, the writing rules, every
component, what each colour means, the diagram library with recipes and known mistakes, how to fix
page breaks, and the checklist before delivering.

So you know where you are heading, the workflow in short:

1. Copy `docs/report_kit/template/` next to where the PDF will live, for example
   `docs/studies/<name>_src/`, and fill in its `report.json`.
2. Write `content.html` from the source markdown, and draw the figures in `figures.py`.
3. Build, then look at every page:
   `python docs/report_kit/build.py <report_folder> --pages`, then open
   `<report_folder>/build/pages/contact.png` and each page image.
4. Fix the layout and rebuild until every page is clean, then deliver the PDF next to its markdown.

The worked example is `docs/studies/report_src/`, which builds `docs/studies/Empirical_Study_Design.pdf`.
The house style comes from `docs/studies/Process_Features_Two_Head_Design.pdf`.
