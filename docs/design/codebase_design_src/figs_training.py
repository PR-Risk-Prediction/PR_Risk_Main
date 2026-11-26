"""Figures of sections 11 and 12: training, the model, and risk scoring."""
from figs_common import *


def fig_training():
    """Section 11: a training run, and what uses its results."""
    d = Diagram()
    w, gap = 180, 25
    row1 = [("Graph folder", "pickles of one version, one build", None, "cyl"),
            ("Load", "data_utils.py, code_graph_data.py", "PRGraphDataset", "blue"),
            ("Split", "time order, fixed CSVs, folders or random", "data_utils.py", "blue"),
            ("Fit on training", "feature_groups.py, token_vocabulary.py", "normalise, ids, mask", "blue"),
            ("Batches", "batching.py: 16 graphs, 100,000 nodes", "legacy: the plain loader", "blue")]
    row2 = [("HeteroGNN", "model_definition.py", "model_config.py defaults", "blue"),
            ("Train and evaluate", "train_gnn.py, model_train.py, model_util.py", "threshold on validation", "white"),
            ("Run folder", "model, run.json, normalisation, vocabulary, predictions", None, "cyl"),
            ("Reload", "trained_run.py, run_files.py", "the same inputs as training", "blue"),
            ("Users", "score_pr.py, the study, risk scoring", None, "grey")]
    H = max(d.measure(w, t, b, n, bs=15.5) for t, b, n, _ in row1 + row2)

    def place(items, y):
        out = []
        for i, (t, b, n, k) in enumerate(items):
            x = i * (w + gap)
            if k == "cyl":
                out.append(d.cylinder(x, y, w, H, t, b))
            else:
                out.append(d.box(x, y, w, t, b, n, kind=k, h=H, bs=15.5))
        return out

    r1 = place(row1, 0)
    chain(d, r1)
    y2 = H + 70
    r2 = place(row2, y2)
    chain(d, r2)
    cy = H + 35
    d.arrow([r1[-1].b(), (r1[-1].cx, cy), (r2[0].cx, cy), (r2[0].cx, y2)])
    d.label(500, cy, "each epoch: batches through the model", color=INK2, size=LS)
    return d.svg()


def fig_model():
    """Section 11: HeteroGNN on a version 6 graph."""
    d = Diagram()
    ins = [("pr", "13", "blue"), ("commit", "10", "blue"), ("file", "10", "blue"), ("author", "8", "blue"),
           ("method", "39 + token bag", "green"), ("ast", "10 + kind + token bag", "green")]
    iw, ih, ig = 200, 46, 10
    boxes = []
    for i, (t, b, k) in enumerate(ins):
        boxes.append(d.box(0, i * (ih + ig), iw, t, b, kind=k, h=ih, ts=16.5, bs=15, py=6))
    top, bottom = boxes[0].y, boxes[-1].bottom
    tall = bottom - top
    stages = [("Projections", "one small network per node type, to 128 (ast: 32)", "blue"),
              ("Message passing", "num_layers rounds of one SAGE convolution per relation, summed, with max over in_method", "blue"),
              ("Readout", "per_type pools each node type, pr_only reads the main PR node", "blue"),
              ("Classifier", "a small network to two classes: buggy or clean", "dark")]
    sw, sg = 160, 22
    x = iw + 50
    S = []
    for t, b, k in stages:
        S.append(d.box(x, top, sw, t, b, kind=k, h=tall, align="center", valign="middle"))
        x += sw + sg
    for b_ in boxes:
        d.arrow([b_.r(), (S[0].x, b_.cy)])
    chain(d, S)
    return d.svg()
