"""Figures of sections 4 to 7: the inherited collection pipeline."""
from figs_common import *


def fig_config():
    """Section 4: what reads the configuration files, and what runs the stages."""
    d = Diagram()
    cw, mw, sw = 200, 210, 250
    H = max(fmeasure(d, mw, "config_loader.py", "cached YAML, dot-path get(), collection names"),
            fmeasure(d, mw, "run_pipeline.py", "runs stages 1 to 6 as child processes, in order"), 96)
    yml = fcyl(d, 0, 0, cw, H, "pipeline_config.yml", "jira, szz, mapping, naming")
    loader = fbox(d, 250, 0, mw, "config_loader.py", "cached YAML, dot-path get(), collection names", kind="amber", h=H)
    env = fcyl(d, 0, H + 30, cw, H, ".env", "GitHub and Jira credentials")
    runner = fbox(d, 250, H + 30, mw, "run_pipeline.py", "runs stages 1 to 6 as child processes, in order", kind="white", h=H)
    mid = (loader.y + runner.bottom) / 2
    hs = d.measure(sw, "Stages 1 to 6", "one script per stage, sections 5 to 7")
    stages = d.box(560, mid - hs / 2, sw, "Stages 1 to 6", "one script per stage, sections 5 to 7", kind="amber", h=hs)
    d.arrow([yml.r(), loader.l()])
    d.arrow([env.r(), runner.l()])
    fan_in(d, [loader, runner], stages, xm=520)
    db = fcyl(d, 0, 2 * (H + 30), cw, H, "db_name.json", "owner/repo to database")
    graph = d.box(560, 2 * (H + 30), sw, "Graph side", "time-split date lookup, risk scoring", kind="blue", h=H)
    d.arrow([db.r(), graph.l()])
    d.label(400, db.cy, "read directly, not through the loader", color=MUTED, size=LS)
    return d.svg()


def fig_collect():
    """Section 5: the two collectors and what they write."""
    d = Diagram()
    w1, w2, w3 = 210, 290, 240
    rows = [(("Jira", "CSV bulk export first, REST as the fallback"),
             ("jira_issue_collector.py", "every issue of the project, all types"),
             ("Issues_{KEY}", "raw_data: the export row")),
            (("GitHub GraphQL", "three tokens, rotated on rate limits"),
             ("github_pr_collector.py", "merged PRs with their commits, incremental"),
             ("PRs_{owner}_{repo}", "one document per PR"))]
    H = max(max(d.measure(w1, *a), fmeasure(d, w2, *b)) for a, b, _ in rows)
    y = 0
    for (a, b, c) in rows:
        src = d.box(0, y, w1, *a, kind="grey", h=H)
        script = fbox(d, w1 + 50, y, w2, *b, kind="white", h=H)
        store = fcyl(d, w1 + w2 + 100, y, w3, H, *c)
        d.arrow([src.r(), script.l()])
        d.arrow([script.r(), store.l()])
        y += H + 26
    return d.svg()


def fig_labels():
    """Section 6: SZZ, then the mapping of commits to PRs."""
    d = Diagram()
    H = max(fmeasure(d, 220, "szz_pydriller_native_enhanced.py", "fixing commits, then blame"),
            fmeasure(d, 180, "pr_commit_mapper.py", "buggy if traced, clean after two years"), 96)
    issues = fcyl(d, 0, 0, 150, H, "Issues_{KEY}", "the bug corpus")
    clone = fcyl(d, 0, H + 26, 150, H, "Git clone", "for blame")
    orch = fbox(d, 180, 0, 220, "szz_orchestrator.py", "selects closed bugs, upserts the links", kind="white", h=H)
    anal = fbox(d, 180, H + 26, 220, "szz_pydriller_native_enhanced.py", "fixing commits, then blame", kind="amber", h=H)
    d.arrow([issues.r(), orch.l()])
    d.arrow([clone.r(), anal.l()])
    d.arrow([orch.b(), anal.t()])
    d.label(orch.cx + 28, (orch.bottom + anal.y) / 2, "calls", color=MUTED, size=LS)
    szz = fcyl(d, 430, 0, 150, H, "SZZ_{KEY}", "introducing to fixing commit", kind="grey")
    diag = fcyl(d, 430, H + 26, 150, H, "SZZ_{KEY}_enhanced", "and the JSON dump: no readers", kind="grey")
    d.arrow([orch.r(), szz.l()])
    d.arrow([anal.r(), diag.l()])
    mapper = fbox(d, 615, 0, 180, "pr_commit_mapper.py", "buggy if traced, clean after two years", kind="white", h=H)
    prs = fcyl(d, 615, H + 26, 180, H, "PRs_{owner}_{repo}", "commits and merge SHAs")
    d.arrow([szz.r(), mapper.l()])
    d.arrow([prs.t(), mapper.b()])
    labels = fcyl(d, 830, 0, 170, H, "Buggy_PRs_*", "and NonBuggy_PRs_*")
    d.arrow([mapper.r(), labels.l()])
    return d.svg()


def fig_features():
    """Section 7: features, then the filtered table the graph side reads."""
    d = Diagram()
    H = max(fmeasure(d, 200, "comprehensive_feature_extractor.py", "134 features in seven groups"),
            fmeasure(d, 170, "ml_data_filter.py", "drops trivial PRs, hashes authors"), 96)
    src = fcyl(d, 0, 0, 150, H, "Labelled PRs", "Buggy and NonBuggy, PRs_*, Issues")
    ext = fbox(d, 180, 0, 200, "comprehensive_feature_extractor.py", "134 features in seven groups", kind="white", h=H)
    api = d.box(180, H + 26, 200, "GitHub GraphQL", "author history", kind="grey")
    feats = fcyl(d, 410, 0, 140, H, "Features_*", "one row per PR")
    filt = fbox(d, 580, 0, 180, "ml_data_filter.py", "drops trivial PRs, hashes authors", kind="white", h=H)
    ml = fcyl(d, 790, 0, 210, H, "ML_Features_*", "the handover to the graph side")
    d.arrow([src.r(), ext.l()])
    d.arrow([api.t(), ext.b()])
    d.arrow([ext.r(), feats.l()])
    d.arrow([feats.r(), filt.l()])
    d.arrow([filt.r(), ml.l()])
    return d.svg()
