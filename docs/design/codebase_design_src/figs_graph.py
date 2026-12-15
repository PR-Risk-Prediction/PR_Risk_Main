"""Figures of sections 8 to 10: the inherited builder, the AST pipeline and version 6 graphs."""
from figs_common import *


def fig_builder():
    """Section 8: step 0 (file data), then the builder and its helpers."""
    d = Diagram()
    # ---- panel 1: step 0, the file data
    p1 = 0
    y = p1 + 42
    H = max(fmeasure(d, 250, "prepare_prs_with_files.py", "copies the PRs of ML_Features, fetches each commit's files"),
            fmeasure(d, 250, "dual_api_fetcher.py", "GraphQL batches, REST fallback, token rotation"))
    prs = fcyl(d, 16, y, 170, H, "PRs_{owner}_{repo}", "and ML_Features_*")
    prep = fbox(d, 225, y, 250, "prepare_prs_with_files.py", "copies the PRs of ML_Features, fetches each commit's files", kind="white", h=H)
    out = fcyl(d, 515, y, 210, H, "PRs_With_Files_*", "commits with their file rows")
    fetch = fbox(d, 225, y + H + 26, 250, "dual_api_fetcher.py", "GraphQL batches, REST fallback, token rotation", kind="blue", h=H)
    gh = d.box(515, y + H + 26, 210, "GitHub API", "commit files", kind="grey", h=H)
    d.arrow([prs.r(), prep.l()])
    d.arrow([prep.r(), out.l()])
    d.arrow([prep.b(), fetch.t()])
    d.label(prep.cx + 30, (prep.bottom + fetch.y) / 2, "calls", color=MUTED, size=LS)
    d.arrow([fetch.r(), gh.l()])
    p1_bottom = fetch.bottom + 18
    d.panel(0, p1, 1000, p1_bottom - p1, "blue", "Step 0: per-commit file data, once per repository", BLUE_D)

    # ---- panel 2: the builder, its inputs on the left and its helpers in a row below
    p2 = p1_bottom + 24
    top = p2 + 42
    Hb = max(fmeasure(d, 250, "build_all_graphs.py", "batch driver: workers, pickles, MongoDB"), 74)
    driver = fbox(d, 270, top, 250, "build_all_graphs.py", "batch driver: workers, pickles, MongoDB", kind="white", h=Hb)
    outs = fcyl(d, 560, top, 424, Hb, "PR_<n>.pkl and Hetero_Graphs_*", "one graph per PR")
    d.arrow([driver.r(), outs.l()])
    ins = [("ML_Features_*", "PR and author numbers"), ("PRs_With_Files_*", "commits and files"),
           ("Author_PR_Index_*", "for sibling PRs")]
    Hc = 64
    iy = top + Hb + 34
    icyl = [fcyl(d, 16, iy + i * (Hc + 10), 210, Hc, n, b) for i, (n, b) in enumerate(ins)]
    mid = (icyl[0].y + icyl[-1].bottom) / 2
    Hm = fmeasure(d, 250, "build_hetero_graph_bottom_up.py", "one PR's graph: nodes, features, edges, sibling PRs")
    builder = fbox(d, 270, mid - Hm / 2, 250, "build_hetero_graph_bottom_up.py",
                   "one PR's graph: nodes, features, edges, sibling PRs", kind="blue", h=Hm)
    d.arrow([driver.b(), builder.t()])
    d.label(driver.cx + 34, (driver.bottom + builder.y) / 2, "per PR", color=MUTED, size=LS)
    fan_in(d, icyl, builder, xm=246)
    helpers = [("node_encoders.py", "the default: 13, 10, 10 and 8 numbers"),
               ("node_encoders_with_embedding.py", "plus CodeBERT, through text_embedding/"),
               ("edge_builders.py", "ten edge types, reverses included"),
               ("author_extractor.py", "author history before the PR"),
               ("file_content_fetcher.py", "file text, for import edges"),
               ("utils.py", "pickles, file types, collection names")]
    hw, step = 152, 161
    Hh = max(fmeasure(d, hw, n, b, ts=16.5) for n, b in helpers)
    hy = icyl[-1].bottom + 48
    bus = hy - 22
    hboxes = [fbox(d, 16 + i * step, hy, hw, n, b, kind="blue", h=Hh, ts=16.5) for i, (n, b) in enumerate(helpers)]
    for hb in hboxes:
        d.arrow(vh(builder.b(), hb.t(), ym=bus))
    p2_bottom = hboxes[-1].bottom + 18
    d.panel(0, p2, 1000, p2_bottom - p2, "blue", "The builder, in graph_building/", BLUE_D)
    return d.svg()


def fig_ast():
    """Section 9: the five steps of the AST pipeline and what passes between them."""
    d = Diagram()
    steps = [("source_provider.py", "PRClone: the real change, and file bytes", "out: base and head bytes"),
             ("parse.py", "JavaParser: syntax trees, methods", "out: two ParsedFile"),
             ("diff.py", "diff_trees: an action for every node", "out: DiffResult"),
             ("prune.py", "prune_file: the changed region per method", "out: PrunedFile"),
             ("nodes.py", "build_file_nodes: node records with features", "out: FileNodes")]
    w, gap = 176, 29
    H = max(fmeasure(d, w, *s) for s in steps)
    vtext = "lizard and tree-sitter must match requirements-graph.txt, checked before every build"
    Ht = max(92, fmeasure(d, 2 * w + gap, "versions.py", vtext))
    y = Ht + 36
    boxes = [fbox(d, i * (w + gap), y, w, *s, kind="green", h=H) for i, s in enumerate(steps)]
    chain(d, boxes)
    clone = fcyl(d, boxes[0].x, 0, w, Ht, "Git clone", "PR heads under refs/prrisk/pr")
    kinds = fcyl(d, boxes[1].x, 0, w, Ht, "java_kinds.json", "142 kinds, fixed ids")
    vers = fbox(d, boxes[3].x, 0, 2 * w + gap, "versions.py", vtext, kind="grey", h=Ht)
    d.arrow([clone.b(), boxes[0].t()])
    d.arrow([kinds.b(), boxes[1].t()])
    d.arrow([(boxes[3].cx, vers.bottom), boxes[3].t()], dashed=True, color=FAINT)
    d.arrow([(boxes[4].cx, vers.bottom), boxes[4].t()], dashed=True, color=FAINT)
    out = d.box(boxes[3].x, boxes[4].bottom + 30, 2 * w + gap, "graph_building/code_nodes.py",
                "section 10: the one caller, and the explainer's later", kind="white")
    d.arrow([boxes[4].b(), (boxes[4].cx, out.y)])
    return d.svg()


def fig_diff():
    """Section 9: the three phases of diff.py, then the actions."""
    d = Diagram()
    items = [("Two trees", "before and after, from parse.py", None, "grey", 130),
             ("1  Top-down", "identical subtrees, biggest first", "catches relocated code", "green", 182),
             ("2  Token seed", "a sequence diff of the leaves still unmatched", "catches ordinary local edits", "green", 182),
             ("3  Bottom-up", "containers whose descendants match, then their children", "skipped above 30,000 nodes", "green", 182),
             ("Actions", "inserted, deleted, updated, moved or unchanged, for every node", "from the mapping", "blue", 190)]
    gap = 24
    H = max(d.measure(w, t, b, n) for t, b, n, _, w in items)
    x = 0
    boxes = []
    for t, b, n, k, w in items:
        boxes.append(d.box(x, 0, w, t, b, n, kind=k, h=H))
        x += w + gap
    chain(d, boxes)
    return d.svg()


def fig_prune():
    """Section 9: what pruning keeps, on a small tree."""
    d = Diagram()
    W, H = 196, 80

    def node(cx, y, title, body, kind, dashed=False):
        return d.box(cx - W / 2, y, W, ftitle(title, W, 16.5), body, kind=kind, h=H, dashed=dashed, ts=16.5, bs=15)

    def edge(p, c):
        d.arrow(vh(p.b(), c.t()), head=False, color=FAINT, sw=1.3)

    rows = [0, 112, 224, 336, 448]
    cls = node(500, rows[0], "class_declaration", "outside the methods: not kept", "dashed", True)
    m1 = node(300, rows[1], "method_declaration", "process(): it changed", "blue")
    m2 = node(720, rows[1], "method_declaration", "close(): untouched, no node", "dashed", True)
    blk = node(300, rows[2], "block", "context", "blue")
    v = node(100, rows[3], "local_variable_declaration", "unchanged: dropped", "dashed", True)
    iff = node(320, rows[3], "if_statement", "inserted", "green")
    ret = node(540, rows[3], "return_statement", "unchanged: dropped", "dashed", True)
    cond = node(210, rows[4], "condition", "came with the if", "green", True)
    body = node(430, rows[4], "block", "came with the if", "green", True)
    for p, c in [(cls, m1), (cls, m2), (m1, blk), (blk, v), (blk, iff), (blk, ret), (iff, cond), (iff, body)]:
        edge(p, c)
    key = [("Changed", "green", False), ("Context, up to the method", "blue", False),
           ("Came with a changed node", "green", True), ("Dropped", "dashed", True)]
    ky = rows[3]
    for i, (label, kind, dashed) in enumerate(key):
        d.box(680, ky + i * 34, 30, None, None, kind=kind, h=22, dashed=dashed)
        d.text(722, ky + i * 34 + 16, label, size=NS, color=INK2)
    return d.svg()


def fig_schema():
    """Section 10: the node types of a version 6 graph and their relations."""
    d = Diagram()
    w, gap = 140, 75
    y = 150
    specs = [("ast", "10 numbers, a kind id, sub-tokens", "green"),
             ("method", "39 numbers, sub-tokens", "green"),
             ("file", "10 numbers", "blue"),
             ("commit", "10 numbers", "blue"),
             ("pr", "13 numbers", "blue")]
    H = max(d.measure(w, t, b) for t, b, _ in specs)
    B = [d.box(i * (w + gap), y, w, t, b, kind=k, h=H, align="center") for i, (t, b, k) in enumerate(specs)]
    labels = ["in_method", "part_of", "modified_by", "belongs_to"]
    for (a, b_), lab in zip(zip(B, B[1:]), labels):
        color = GREEN if lab in ("in_method", "part_of") else INK2
        d.arrow([a.r(), b_.l()], color=color)
        d.label((a.right + b_.x) / 2, a.cy - 16, lab, color=GREEN_D if color == GREEN else INK2, size=LS)
    # the two self relations, as loops under their boxes
    for box, lab, color in ((B[0], "child_of", GREEN), (B[2], "relates_to", INK2)):
        x1, x2, yb = box.cx - 34, box.cx + 34, box.bottom
        d.arrow([(x1, yb), (x1, yb + 30), (x2, yb + 30), (x2, yb)], color=color)
        d.label(box.cx, yb + 46, lab, color=GREEN_D if color == GREEN else INK2, size=LS)
    # author, above commit and pr
    ah = d.measure(w, "author", "8 numbers")
    author = d.box((B[3].cx + B[4].cx) / 2 - w / 2, 0, w, "author", "8 numbers", kind="blue", h=ah, align="center")
    d.arrow(vh(author.b(-30), B[3].t(), ym=y - 40))
    d.arrow(vh(author.b(30), B[4].t(), ym=y - 40))
    d.label(B[3].cx - 8, y - 56, "authored", size=LS, anchor="end")
    d.label(B[4].cx + 8, y - 56, "created", size=LS, anchor="start")
    d.label(B[1].cx, 40, "version 6 adds the green part", color=GREEN_D, size=NS, weight=600)
    return d.svg()


def fig_v6():
    """Section 10: build_pr_graph, step by step, with its inputs and its callers."""
    d = Diagram()
    cx0, cw = 300, 380
    steps = [("1  Documents", "pr_documents.py reads the PR's ML_Features and PRs_With_Files documents"),
             ("2  Real change", "PRClone.resolve: base, head and changed files, or skip with a reason"),
             ("3  Clean the documents", "real_change.py: file rows from the real change, merge commits trimmed"),
             ("4  The inherited part", "the inherited builder with model A's settings and the rename aliases"),
             ("5  Code nodes", "each Java file's two versions through code_nodes_for_file"),
             ("6  Assemble and attach", "method and ast stores, six code edge stores, the build record")]
    hs = max(d.measure(cw, t, b) for t, b in steps)
    top = 44
    S = [d.box(cx0, top + i * (hs + 20), cw, t, b, kind="green", h=hs) for i, (t, b) in enumerate(steps)]
    for a, b in zip(S, S[1:]):
        d.arrow([a.b(), b.t()])
    out = d.box(cx0, S[-1].bottom + 28, cw, "PRBuild", "the graph, a status, a reason, a summary row", kind="blue")
    d.arrow([S[-1].b(), out.t()])
    d.panel(cx0 - 18, 0, cw + 36, S[-1].bottom + 14, "green", "pr_graph.build_pr_graph", GREEN_D)
    # inputs on the left
    mongo = fcyl(d, 0, S[0].y, 230, hs, "MongoDB", "PR documents, in batches of 200")
    d.arrow([mongo.r(), S[0].l()])
    clone = fcyl(d, 0, (S[1].y + S[4].bottom) / 2 - hs / 2, 230, hs, "Git clone", "base and head of every changed file")
    for s in (S[1], S[4]):
        d.arrow(hv(clone.r(), s.l(), xm=262))
    # callers on the right
    callers = [("build_code_graphs.py", "the batch build, section 10", "white", False),
               ("score_pr.py", "scores one PR, section 11", "white", False),
               ("The explainer", "not built yet: each candidate edit", "dashed", True)]
    cwid = 250
    hc = max(fmeasure(d, cwid, n, b) for n, b, _, _ in callers)
    for i, (n, b, k, dash) in enumerate(callers):
        c = fbox(d, 750, S[1].y + i * (hc + 22), cwid, n, b, kind=k, h=hc, dashed=dash)
        d.arrow([c.l(), (cx0 + cw + 18, c.cy)], dashed=dash, color=FAINT if dash else INK2)
    schema = fbox(d, 750, S[5].y, cwid, "graph_schema.py", "the layout, widths and digests", kind="grey", h=hs)
    d.arrow([schema.l(), (cx0 + cw + 18, schema.cy)], dashed=True, color=FAINT)
    return d.svg()
