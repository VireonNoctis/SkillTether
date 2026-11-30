# Optional local PyTorch/NLI analysis

## Purpose

SkillTether can optionally run a local natural-language-inference (NLI) sequence-classification model on an invariant's source excerpt and the target excerpt already located by the existing comparator. It evaluates source-to-target and target-to-source entailment and records an additional review finding when the bidirectional entailment score is below 0.75 or either direction's contradiction score reaches 0.25.

The finding code is `INVARIANT_MODEL_SEMANTIC_DIVERGENCE`. It is marked heuristic, high-uncertainty, and requires review. Critical invariants still receive `CRITICAL_INVARIANT_REVIEW_REQUIRED`, even when the model gives a strong entailment score.

## Installation

The default install does not include PyTorch or Transformers. Add the optional dependencies only when you have chosen a local NLI model:

```sh
python -m pip install -e ".[semantic-ml]"
```

The extra includes PyTorch, Transformers, safetensors, and Accelerate. Core validation, translation, comparison without `--semantic-model`, the reviewer workbench, and APSW history do not import PyTorch.

## Local model requirements

Give the CLI a model directory already present on the local machine:

```sh
skilltether compare ./source ./candidate \
  --invariants ./review/invariants.yaml \
  --semantic-model ./models/multilingual-nli \
  --out ./review/report.json
```

The directory must contain a root `config.json`, tokenizer/configuration files, and at least one `.safetensors` weight file. It is self-contained: repository IDs and URLs are not accepted. Transformers uses `local_files_only=True`, `trust_remote_code=False`, and `use_safetensors=True`; pickle-based model weights are rejected. The model must expose explicit entailment and contradiction labels in `id2label`.

The model directory is fingerprinted before and after loading. The fingerprint is written into JSON and Markdown reports. `approve` must be run with the same model content; a changed, missing, or substituted model fails the fresh-evidence check.

## Resource bounds

The directory is bounded to 256 files, 10 levels of nesting, and 2 GiB. Analysis is CPU-only, capped at 128 invariant excerpts per comparison, 2,000 characters per excerpt, and 512 tokenizer tokens per pair. This is intended for small local review workflows, not for training or large-scale batch inference.

## Privacy and limitations

No model is bundled or downloaded. NLI inputs stay local in this backend. The model sees only the source excerpt/statement and target excerpt that the comparator already located; it cannot repair a missing or incorrect alignment. Language coverage, calibration, and domain performance depend on the selected model. Softmax scores are not probabilities that a translation is correct.

The analyzer never:
- Changes manifest review status.
- Suppresses deterministic structural, token, or numeric findings.
- Approves a finding.
- Removes critical human sign-off.
- Certifies semantic equivalence or safety.

Use NLI only as another signal to prioritize human review. See [invariant guidance](invariants.md) for the deterministic/heuristic/human distinction.
