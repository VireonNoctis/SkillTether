"""Optional local PyTorch/NLI evidence for reviewed invariant comparison.

The model is loaded exclusively from a user-supplied local directory. This module
never downloads models, executes repository code, or determines approval.
"""
from __future__ import annotations

import hashlib
import os
import re
import stat
from pathlib import Path
from typing import Any

MAX_MODEL_FILES = 256
MAX_MODEL_BYTES = 2 * 1024 * 1024 * 1024
MAX_MODEL_DEPTH = 10
MAX_PAIR_CHARS = 2_000
MAX_INVARIANTS_PER_COMPARISON = 128
MIN_BIDIRECTIONAL_ENTAILMENT = 0.75
MAX_CONTRADICTION_PROBABILITY = 0.25


def fingerprint_model_directory(model_directory: str | Path) -> tuple[Path, str]:
    """Hash a bounded, self-contained local model directory without following links."""
    root = Path(model_directory).expanduser()
    try:
        root_info = root.lstat()
    except OSError as exc:
        raise ValueError(f"Unable to inspect local semantic model ({exc.__class__.__name__})") from None
    if (
        stat.S_ISLNK(root_info.st_mode)
        or (hasattr(os.path, "isjunction") and os.path.isjunction(root))
        or not stat.S_ISDIR(root_info.st_mode)
    ):
        raise ValueError("Semantic model must be a real local directory, not a symlink or file")

    entries: list[tuple[str, Path, os.stat_result]] = []
    pending: list[tuple[Path, int]] = [(root, 0)]
    total_bytes = 0
    while pending:
        directory, depth = pending.pop()
        try:
            with os.scandir(directory) as scan:
                children = sorted(list(scan), key=lambda item: item.name)
        except OSError as exc:
            raise ValueError(f"Unable to enumerate semantic model directory ({exc.__class__.__name__})") from None
        child_directories = []
        for child in children:
            path = Path(child.path)
            try:
                info = child.stat(follow_symlinks=False)
            except OSError as exc:
                raise ValueError(f"Unable to inspect semantic model entry ({exc.__class__.__name__})") from None
            if stat.S_ISLNK(info.st_mode) or (
                hasattr(os.path, "isjunction") and os.path.isjunction(path)
            ):
                raise ValueError("Semantic model directory must not contain symlinks or junctions")
            if stat.S_ISDIR(info.st_mode):
                if depth + 1 > MAX_MODEL_DEPTH:
                    raise ValueError("Semantic model directory exceeds the depth limit")
                child_directories.append((path, depth + 1))
            elif stat.S_ISREG(info.st_mode):
                entries.append((path.relative_to(root).as_posix(), path, info))
                total_bytes += info.st_size
                if len(entries) > MAX_MODEL_FILES:
                    raise ValueError(f"Semantic model exceeds the {MAX_MODEL_FILES}-file limit")
                if total_bytes > MAX_MODEL_BYTES:
                    raise ValueError("Semantic model exceeds the 2 GiB size limit")
            else:
                raise ValueError("Semantic model contains a special filesystem entry")
        pending.extend(reversed(child_directories))

    names = {relative for relative, _path, _info in entries}
    if "config.json" not in names:
        raise ValueError("Semantic model directory must contain config.json at its root")
    if not any(name.endswith(".safetensors") for name in names):
        raise ValueError("Semantic model must include safe .safetensors weights; pickle-based weights are not loaded")

    digest = hashlib.sha256()
    for relative, path, observed in sorted(entries, key=lambda item: item[0]):
        digest.update(relative.encode("utf-8"))
        digest.update(b"\0")
        digest.update(str(observed.st_size).encode("ascii"))
        digest.update(b"\0")
        flags = os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0)
        try:
            descriptor = os.open(path, flags)
        except OSError as exc:
            raise ValueError(f"Unable to safely open semantic model file ({exc.__class__.__name__})") from None
        try:
            actual = os.fstat(descriptor)
            try:
                current_path = os.stat(path, follow_symlinks=False)
            except OSError as exc:
                raise ValueError(
                    f"Unable to recheck semantic model file ({exc.__class__.__name__})"
                ) from None
            if os.name == "nt":
                # Windows directory-entry, path-stat, and handle inode values are
                # not consistently comparable on all supported filesystems. Use
                # no-follow type/size/timestamps to detect a changed path there.
                path_identity_changed = (
                    not stat.S_ISREG(current_path.st_mode)
                    or current_path.st_size != observed.st_size
                    or current_path.st_mtime_ns != observed.st_mtime_ns
                    or current_path.st_ctime_ns != observed.st_ctime_ns
                )
                descriptor_identity_changed = False
            else:
                path_identity_changed = (
                    not stat.S_ISREG(current_path.st_mode)
                    or current_path.st_dev != observed.st_dev
                    or current_path.st_ino != observed.st_ino
                )
                descriptor_identity_changed = (
                    actual.st_dev != observed.st_dev or actual.st_ino != observed.st_ino
                )
            if (
                path_identity_changed
                or not stat.S_ISREG(actual.st_mode)
                or actual.st_size != observed.st_size
                or descriptor_identity_changed
            ):
                raise ValueError("Semantic model file changed during fingerprinting")
            with os.fdopen(descriptor, "rb", closefd=False) as stream:
                while chunk := stream.read(1024 * 1024):
                    digest.update(chunk)
        finally:
            os.close(descriptor)
    return root, digest.hexdigest()


class TorchNLIAnalyzer:
    """Bidirectional NLI scorer backed by a local PyTorch sequence-classifier model."""

    def __init__(self, model_directory: str | Path) -> None:
        self.model_directory, self.fingerprint = fingerprint_model_directory(model_directory)
        try:
            import torch
            from transformers import AutoModelForSequenceClassification, AutoTokenizer
        except ImportError:
            raise RuntimeError(
                "Optional semantic analysis requires the extra: pip install 'skilltether[semantic-ml]'"
            ) from None

        try:
            self._torch = torch
            self._tokenizer = AutoTokenizer.from_pretrained(
                str(self.model_directory),
                local_files_only=True,
                trust_remote_code=False,
            )
            self._model = AutoModelForSequenceClassification.from_pretrained(
                str(self.model_directory),
                local_files_only=True,
                trust_remote_code=False,
                use_safetensors=True,
                low_cpu_mem_usage=True,
            )
            labels = self._model.config.id2label
            self._entailment_index = self._label_index(labels, "entail")
            self._contradiction_index = self._label_index(labels, "contradict")
            if self._entailment_index == self._contradiction_index:
                raise ValueError("NLI model must expose distinct entailment and contradiction labels")
            self._model.to("cpu")
            self._model.eval()
            # Detect replacement or mutation while Transformers reads the local files.
            _model_root, loaded_fingerprint = fingerprint_model_directory(self.model_directory)
            if loaded_fingerprint != self.fingerprint:
                raise ValueError("Semantic model files changed while the model was loading")
        except Exception as exc:
            raise RuntimeError(
                f"Unable to load the local NLI model ({exc.__class__.__name__}); "
                "verify that it is a supported multilingual sequence-classification model."
            ) from None

    @staticmethod
    def _label_index(labels: Any, marker: str) -> int:
        if not isinstance(labels, dict):
            raise ValueError("NLI model config must define id2label")
        matches = []
        for raw_index, label in labels.items():
            normalized = re.sub(r"[^a-z]", "", str(label).casefold())
            if marker in normalized:
                matches.append(int(raw_index))
        if len(matches) != 1:
            raise ValueError(f"NLI model must define exactly one {marker} label")
        return matches[0]

    def _score_pair(self, premise: str, hypothesis: str) -> tuple[float, float]:
        if not premise.strip() or not hypothesis.strip():
            raise ValueError("NLI analysis requires non-empty source and target excerpts")
        if len(premise) > MAX_PAIR_CHARS or len(hypothesis) > MAX_PAIR_CHARS:
            raise ValueError("NLI input exceeds the 2,000-character per-excerpt limit")
        tokens = self._tokenizer(
            premise,
            hypothesis,
            return_tensors="pt",
            truncation=True,
            max_length=512,
        )
        inputs = {key: value.to("cpu") for key, value in tokens.items()}
        with self._torch.inference_mode():
            output = self._model(**inputs)
            probabilities = self._torch.softmax(output.logits, dim=-1)[0].detach().cpu().tolist()
        return (
            float(probabilities[self._entailment_index]),
            float(probabilities[self._contradiction_index]),
        )

    def assess(self, source_excerpt: str, target_excerpt: str) -> dict[str, float]:
        """Return bidirectional entailment and worst-direction contradiction signals."""
        forward_entailment, forward_contradiction = self._score_pair(source_excerpt, target_excerpt)
        reverse_entailment, reverse_contradiction = self._score_pair(target_excerpt, source_excerpt)
        return {
            "source_entails_target": forward_entailment,
            "target_entails_source": reverse_entailment,
            "contradiction": max(forward_contradiction, reverse_contradiction),
            "bidirectional_entailment": min(forward_entailment, reverse_entailment),
        }
