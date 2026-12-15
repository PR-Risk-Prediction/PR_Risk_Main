# LLM-ITL for PR-risk topic discovery

This adapter runs the authors' official NVDM implementation from the [ACL 2025 LLM-ITL paper](https://aclanthology.org/2025.acl-long.70/) and [official repository](https://github.com/Xiaohao-Yang/LLM-ITL).

LLM-ITL is a training method, not an API prompt:

1. Convert discovery episodes to a Bag-of-Words matrix.
2. Warm up an NVDM neural topic model with reconstruction and KL-divergence losses.
3. Extract the highest-weight NTM words for each topic.
4. Ask a local instruction LLM for a short topic label and refined words.
5. Weight the LLM feedback by its confidence.
6. Use Optimal Transport to align NTM words with LLM-refined words.
7. Continue training with NTM loss plus refinement loss.

The runner defaults to **five topics**, matching the intended 4–6-label prediction taxonomy. It preserves the official training code but adds reproducible dataset conversion, manifests, logs, final-topic parsing, CSV and HTML reports.

## Requirements

- Linux CUDA server for training
- Python 3.9, Git and sufficient disk space
- CUDA-enabled PyTorch compatible with the server driver
- GPU memory for the instruction model; Llama 3 8B is the default
- Internet access for the model, GloVe and Python dependencies
- Hugging Face access/token if the selected model is gated
- No OpenAI or Gemini API key

CPU preparation works without CUDA. The authors' NVDM code calls `.cuda()` directly, so both the NVDM baseline and LLM-ITL training require CUDA.

## 1. Put the dataset on the server

From the server:

```bash
mkdir -p ~/taxonomy_data
```

From local PowerShell, using your configured SSH alias:

```powershell
scp "C:\My_Works\FYP\Taxonomy Dataset\data\prrt-20261125-v0.2.0-analysis-v2\episodes.csv" "uom-server:~/taxonomy_data/episodes.csv"
```

## 2. Set up on the CUDA server

```bash
cd ~/FYP_PR_Risk/PR_Risk_Main/'Risk Taxonomy'/methods/llm_itl
bash setup.sh
DATASET="$HOME/taxonomy_data/episodes.csv"
.venv/bin/python -c 'import torch; print("CUDA:", torch.cuda.is_available()); print(torch.cuda.get_device_name(0) if torch.cuda.is_available() else "No CUDA GPU")'
```

The command must show `CUDA: True`. If PyTorch cannot see the GPU, install the CUDA build recommended by the official PyTorch selector for that server before continuing.

For gated Llama access:

```bash
.venv/bin/hf auth login
```

Accept the model licence in the same Hugging Face account first.

## 3. Validate the data preparation

This step does not train a model and can run on CPU:

```bash
bash run.sh --input "$DATASET" --prepare-only --max-train-docs 500 --max-test-docs 100 --topics 5 --vocabulary-size 3000 --allow-pending-review
```

Inspect the latest preparation folder:

```bash
RUN=$(find outputs -maxdepth 1 -type d -name '*_prepare' | sort | tail -1)
echo "$RUN"
ls -lh "$RUN"
python -m json.tool "$RUN/run_metadata.json" | less
```

The preparation result contains `prepared/*.mat`, `vocabulary.json`, train/test manifests and metadata. The adapter fits the vocabulary only on discovery episodes and transforms development episodes with that frozen vocabulary. The authors' released NVDM trainer reads `bow_train` and `voc`; it does **not** consume `bow_test`. The transformed evaluation split is retained for a separate, declared validation procedure and is not presented as an official LLM-ITL test score.

## 4. Test the NVDM baseline first

This verifies CUDA, official training, checkpoints and topic export without loading the instruction LLM:

```bash
bash run.sh --input "$DATASET" --max-train-docs 500 --max-test-docs 100 --topics 5 --epochs 5 --batch-size 100 --allow-pending-review
```

## 5. Run a small real LLM-ITL test

Run inside `tmux` so closing VS Code does not terminate training:

```bash
tmux new -s llm_itl
```

Then run:

```bash
bash run.sh --input "$DATASET" --max-train-docs 500 --max-test-docs 100 --topics 5 --epochs 10 --llm-steps 3 --batch-size 100 --inference-batch-size 2 --llm "meta-llama/Meta-Llama-3-8B-Instruct" --llm-itl --allow-pending-review
```

Detach without stopping the run using `Ctrl+B`, then `D`. Reconnect later with:

```bash
tmux attach -t llm_itl
```

The first seven epochs are NTM warm-up and the final three include LLM refinement. The training log should show nonzero `refine Loss` during those final epochs. If GPU memory is insufficient, reduce `--inference-batch-size` to `1` and then reduce `--batch-size`.

## 6. Inspect the latest training result

```bash
RUN=$(find outputs -maxdepth 1 -type d -name '*_train' | sort | tail -1)
echo "$RUN"
ls -lh "$RUN"
sed -n '1,20p' "$RUN/topics.csv"
tail -n 30 "$RUN/training.log"
```

Open through the VS Code server explorer:

```text
Risk Taxonomy/methods/llm_itl/outputs/<timestamp>_train/llm_itl_report.html
```

Result files:

| File | Meaning |
|---|---|
| `topics.csv` | Final NTM words, LLM label, confidence and LLM-refined words |
| `llm_itl_report.html` | Human-readable final topic comparison |
| `training.log` | Epoch loss, reconstruction loss, KL loss and refinement loss |
| `official_topic_files/` | Unmodified per-epoch files produced by the authors' code |
| `prepared/*.mat` | Exact Bag-of-Words dataset passed to the official implementation |
| `train_manifest.json` | Exact discovery episodes used for training |
| `test_manifest.json` | Exact development/held-out episodes prepared for separate validation; the official trainer does not consume them |
| `vocabulary.json` | Frozen discovery vocabulary |
| `run_metadata.json` | Settings, dataset checksums, warm-up/refinement epochs and official paths |

Model checkpoints remain in the ignored `official_repo/save_models/<run-name>/` directory because they can be large. Their exact location is recorded in `run_metadata.json`.

## 7. Full discovery experiment

Only after the small test is stable:

```bash
bash run.sh --input "$DATASET" --max-train-docs 0 --max-test-docs 0 --test-split development --topics 5 --epochs 50 --llm-steps 10 --batch-size 200 --inference-batch-size 2 --llm-itl --allow-pending-review
```

`--max-train-docs 0` means all discovery episodes. Compare declared topic-count and training configurations using topic quality, stability and independent human review. Do not describe the prepared development matrix as an official model score because the released trainer does not read it.

## 8. Prepare the frozen held-out validation corpus

After all choices are frozen:

```bash
bash run.sh --input "$DATASET" --prepare-only --max-train-docs 0 --max-test-docs 0 --test-split held_out_evaluation --topics 5 --allow-pending-review
```

This freezes the held-out episode list and Bag-of-Words representation for your separately documented validation. Do not retrain or tune the topic model after examining held-out evidence. The final discovered taxonomy remains the `topics.csv` from Section 7.

## Research limitations

Bag-of-Words loses word order, the number of topics is fixed in advance, LLM suggestions can introduce terms absent from the evidence, and the official implementation has strong CUDA/model-version assumptions. Run several declared seeds, preserve original and refined words, and validate topic meaning and evidence with independent human reviewers. The placeholder zero labels in the generated `.mat` file are not ground truth; evaluate against your separately reviewed taxonomy sample.
