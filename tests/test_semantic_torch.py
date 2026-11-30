from __future__ import annotations

import os
from pathlib import Path

import pytest

from skilltether.semantic_torch import fingerprint_model_directory


def test_local_model_fingerprint_is_stable_and_content_sensitive(tmp_path: Path) -> None:
    model = tmp_path / "model"
    model.mkdir()
    (model / "config.json").write_text('{"id2label":{"0":"contradiction","1":"entailment"}}', encoding="utf-8")
    (model / "model.safetensors").write_bytes(b"safe-test-weights")

    root, first = fingerprint_model_directory(model)
    assert root == model
    assert len(first) == 64
    assert fingerprint_model_directory(model)[1] == first

    (model / "model.safetensors").write_bytes(b"changed-weights")
    assert fingerprint_model_directory(model)[1] != first


def test_model_fingerprint_requires_self_contained_safetensors_directory(tmp_path: Path) -> None:
    model = tmp_path / "model"
    model.mkdir()
    (model / "config.json").write_text("{}", encoding="utf-8")
    (model / "pytorch_model.bin").write_bytes(b"unsafe-pickle")
    with pytest.raises(ValueError, match="safetensors"):
        fingerprint_model_directory(model)


def test_model_fingerprint_rejects_symlink_entries(tmp_path: Path) -> None:
    model = tmp_path / "model"
    model.mkdir()
    (model / "config.json").write_text("{}", encoding="utf-8")
    (model / "model.safetensors").write_bytes(b"weights")
    target = tmp_path / "target.bin"
    target.write_bytes(b"external")
    try:
        (model / "weights-link").symlink_to(target)
    except OSError:
        pytest.skip("symlink creation is not permitted")
    with pytest.raises(ValueError, match="symlinks"):
        fingerprint_model_directory(model)
