"""
Model and training hyperparameter defaults.
"""

# Model
HIDDEN_DIM = 128
NUM_LAYERS = 2
DROPOUT = 0.3
CONV_TYPE = "sage"
SAGE_AGGR = "mean"
# "pr_only" is the inherited readout and the B0a reproduction arm.
# "per_type" pools every node type separately and is required before
# `method` or `ast` nodes can contribute anything. See
# docs/design/EXTENDING_THE_GNN.md section 5.5.
READOUT = "pr_only"
# Graphs with method and ast nodes default to the readout that can see them.
CODE_READOUT = "per_type"

# Code nodes (graph version 6, docs/studies/S9_BUILD_PLAN.md D4, D6 and D8). The ast type has thousands of
# nodes where the others have a few, so it gets a narrower layer. in_method uses max so that one damaged
# node is not averaged away, checked against mean on validation (D6).
AST_HIDDEN_DIM = 32
RELATION_AGGR = {"in_method": "max"}
MAX_BATCH_NODES = 100_000
TOKEN_VOCAB_SIZE = 5000
TOKEN_DIM = 32
KIND_DIM = 32

# Data split
TRAIN_RATIO = 0.7
VAL_RATIO = 0.15
TEST_RATIO = 0.15

# Training
EPOCHS = 100
BATCH_SIZE = 16
LR = 0.0002
WEIGHT_DECAY = 5e-4
PATIENCE = 15
CLASS_WEIGHT = True
WEIGHT_VALUE = None
USE_FOCAL_LOSS = True
FOCAL_GAMMA = 2.0
NUM_SEEDS = 1
SEED = 42
