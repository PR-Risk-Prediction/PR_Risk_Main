"""The figures of the codebase design document, drawn with svglib in the report kit's design system.

Each figure function returns one SVG string, and content.html places it with <!--FIG:name-->.
Every figure is drawn 1000 units wide and shown at full text width. The functions live in the
figs_*.py modules beside this file, grouped by the part of the document they belong to.
"""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from figs_overview import fig_overview  # noqa: E402
from figs_collection import fig_config, fig_collect, fig_labels, fig_features  # noqa: E402
from figs_graph import fig_builder, fig_ast, fig_diff, fig_prune, fig_schema, fig_v6  # noqa: E402
from figs_training import fig_training, fig_model  # noqa: E402
from figs_rest import (fig_risk, fig_multilabel, fig_tools, fig_study, fig_tests, fig_docs, fig_issues,  # noqa: E402
                       fig_s9review)

FIGURES = {
    "overview": fig_overview,
    "config": fig_config,
    "collect": fig_collect,
    "labels": fig_labels,
    "features": fig_features,
    "builder": fig_builder,
    "ast": fig_ast,
    "diff": fig_diff,
    "prune": fig_prune,
    "schema": fig_schema,
    "v6": fig_v6,
    "training": fig_training,
    "model": fig_model,
    "risk": fig_risk,
    "multilabel": fig_multilabel,
    "tools": fig_tools,
    "study": fig_study,
    "tests": fig_tests,
    "docs": fig_docs,
    "issues": fig_issues,
    "s9review": fig_s9review,
}
