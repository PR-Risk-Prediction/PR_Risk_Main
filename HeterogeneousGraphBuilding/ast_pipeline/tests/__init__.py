"""
Tests for the AST pipeline.

Standard library `unittest` only, so they run in the project environment as is.
From `HeterogeneousGraphBuilding/`:

    python -m unittest discover -s ast_pipeline/tests -t .

Most cases are the small Java fixtures from the review of PR #3. Each one is a
realistic edit the pipeline previously got wrong.
"""
