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
