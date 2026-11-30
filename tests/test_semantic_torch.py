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


class _FakeNLI:
    def __init__(self, *, entailment: float, contradiction: float) -> None:
        self.entailment = entailment
        self.contradiction = contradiction
        self.calls: list[tuple[str, str]] = []

    def assess(self, source_excerpt: str, target_excerpt: str) -> dict[str, float]:
        self.calls.append((source_excerpt, target_excerpt))
        return {
            "source_entails_target": self.entailment,
            "target_entails_source": self.entailment,
            "contradiction": self.contradiction,
            "bidirectional_entailment": self.entailment,
        }


def _compare_with_fake_nli(tmp_path: Path, analyzer: _FakeNLI):
    from skilltether.compare import compare_packages
    from skilltether.models import Invariant, InvariantManifest

    source_sentence = "Do not exceed 3 retries."
    target_sentence = "Ne dépassez pas 3 tentatives."
    source = tmp_path / "source" / "sample-skill"
    target = tmp_path / "target" / "sample-skill"
    for package, sentence in ((source, source_sentence), (target, target_sentence)):
        package.mkdir(parents=True)
        (package / "SKILL.md").write_text(
            f"---\\nname: sample-skill\\ndescription: NLI test skill.\\n---\\n\\n"
            f"# Instructions\\n\\n{sentence}\\n",
            encoding="utf-8",
        )
    invariant = Invariant(
        id="INV-NLI-CRITICAL",
        statement=source_sentence,
        category="safety_constraint",
        severity="critical",
        source_path="SKILL.md",
        source_lines=(8, 8),
        source_text=source_sentence,
        target_lines=(8, 8),
        target_text=target_sentence,
        expected_numbers=["3"],
        negation_required=True,
        negation_markers=["ne dépassez pas"],
        reviewed=True,
        reviewer="reviewer",
    )
    manifest = InvariantManifest(
        source_locale="en",
        target_locale="fr",
        manifest_reviewed=True,
        manifest_reviewer="reviewer",
        invariants=[invariant],
    )
    report = compare_packages(
        source,
        target,
        manifest,
        target_locale="fr",
        semantic_analyzer=analyzer,
        semantic_model_fingerprint="c" * 64,
    )
    return report, source_sentence, target_sentence


def test_nli_divergence_adds_review_finding_without_waiving_critical_signoff(tmp_path: Path) -> None:
    analyzer = _FakeNLI(entailment=0.12, contradiction=0.81)
    report, source_sentence, target_sentence = _compare_with_fake_nli(tmp_path, analyzer)

    finding = next(
        item for item in report.findings
        if item.code == "INVARIANT_MODEL_SEMANTIC_DIVERGENCE"
    )
    assert finding.analysis_method == "heuristic"
    assert finding.uncertainty == "high"
    assert finding.requires_review is True
    assert finding.severity == "critical"
    assert report.semantic_model_fingerprint == "c" * 64
    assert analyzer.calls == [(source_sentence, target_sentence)]
    assert any(item.code == "CRITICAL_INVARIANT_REVIEW_REQUIRED" for item in report.findings)


def test_positive_nli_signal_does_not_remove_critical_human_review(tmp_path: Path) -> None:
    analyzer = _FakeNLI(entailment=0.99, contradiction=0.001)
    report, _source_sentence, _target_sentence = _compare_with_fake_nli(tmp_path, analyzer)

    assert not any(
        item.code == "INVARIANT_MODEL_SEMANTIC_DIVERGENCE"
        for item in report.findings
    )
    critical = next(
        item for item in report.findings
        if item.code == "CRITICAL_INVARIANT_REVIEW_REQUIRED"
    )
    assert critical.requires_review is True
    assert critical.severity == "critical"


def test_compare_requires_semantic_analyzer_and_fingerprint_as_a_pair(tmp_path: Path) -> None:
    from skilltether.compare import compare_packages

    source = tmp_path / "source" / "sample-skill"
    target = tmp_path / "target" / "sample-skill"
    for package in (source, target):
        package.mkdir(parents=True)
        (package / "SKILL.md").write_text(
            "---\\nname: sample-skill\\ndescription: Pair validation.\\n---\\n\\nInstructions.\\n",
            encoding="utf-8",
        )
    with pytest.raises(ValueError, match="must be supplied together"):
        compare_packages(source, target, semantic_model_fingerprint="c" * 64)
