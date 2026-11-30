from __future__ import annotations

from pathlib import Path

import pytest

import skilltether.analysis as analysis
from skilltether.cli import main
from skilltether.translation import IdentityAdapter, translate_package


def make_skill(root: Path) -> Path:
    root.mkdir(parents=True, exist_ok=True)
    (root / "SKILL.md").write_text(
        f"---\nname: {root.name}\ndescription: A junction-boundary fixture.\n---\n\n"
        "# Instructions\n\nKeep all resources inside this package.\n",
        encoding="utf-8",
    )
    return root


def test_package_root_junction_is_rejected_before_path_resolution(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    root = make_skill(tmp_path / "junction-root")
    monkeypatch.setattr(
        analysis,
        "_is_directory_junction",
        lambda path: Path(path) == root,
    )

    with pytest.raises(ValueError, match="directory junction"):
        analysis.normalize_package_root(root)


def test_nested_directory_junction_is_reported_and_never_walked(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys,
) -> None:
    package = make_skill(tmp_path / "sample-skill")
    junction = package / "linked-resources"
    junction.mkdir()
    external_resource = junction / "outside.md"
    external_resource.write_text(
        "This resource must not enter the package inventory.",
        encoding="utf-8",
    )
    monkeypatch.setattr(
        analysis,
        "_is_directory_junction",
        lambda path: Path(path) == junction,
    )

    inventory, findings, _texts = analysis.inspect_package(package)

    assert "SKILL.md" in inventory
    assert "linked-resources/outside.md" not in inventory
    matching = [item for item in findings if item.code == "JUNCTION_NOT_ALLOWED"]
    assert len(matching) == 1
    assert matching[0].severity == "critical"
    assert matching[0].path == "linked-resources"

    status = main(["validate", str(package), "--json"])
    import json

    payload = json.loads(capsys.readouterr().out)
    assert status == 1
    assert any(item["code"] == "JUNCTION_NOT_ALLOWED" for item in payload)
    assert external_resource.read_text(encoding="utf-8") == (
        "This resource must not enter the package inventory."
    )


def test_translation_rejects_junction_before_candidate_staging(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    source = make_skill(tmp_path / "source" / "sample-skill")
    junction = source / "linked-resources"
    junction.mkdir()
    (junction / "outside.md").write_text("outside", encoding="utf-8")
    output = tmp_path / "candidate" / "sample-skill"
    copy_attempted = False

    monkeypatch.setattr(
        analysis,
        "_is_directory_junction",
        lambda path: Path(path) == junction,
    )

    def forbidden_copy(*_args, **_kwargs):
        nonlocal copy_attempted
        copy_attempted = True
        raise AssertionError("candidate staging must not follow a junction")

    monkeypatch.setattr("skilltether.translation.shutil.copytree", forbidden_copy)

    with pytest.raises(ValueError, match="blocking validation findings.*JUNCTION_NOT_ALLOWED"):
        translate_package(source, output, IdentityAdapter(), "en", "fr")

    assert not copy_attempted
    assert not output.exists()


def test_secret_scan_marks_junction_inventory_incomplete(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys,
) -> None:
    import json

    package = make_skill(tmp_path / "sample-skill")
    junction = package / "linked-secrets"
    junction.mkdir()
    (junction / ".env").write_text(
        "API_TOKEN=ghp_" + "Z" * 36 + "\n",
        encoding="utf-8",
    )
    monkeypatch.setattr(
        analysis,
        "_is_directory_junction",
        lambda path: Path(path) == junction,
    )

    status = main(["scan-secrets", str(package), "--json"])
    findings = json.loads(capsys.readouterr().out)

    assert status == 2
    assert any(item["code"] == "SECRET_SCAN_INCOMPLETE" for item in findings)
    assert not any(item["code"] == "SECRET_PROVIDER_TOKEN" for item in findings)


def test_approval_rejects_junction_added_during_staging_before_publish(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys,
) -> None:
    import shutil

    import yaml

    from skilltether.compare import compare_packages
    from skilltether.models import InvariantManifest
    from skilltether.report import write_json_report

    source = make_skill(tmp_path / "source" / "sample-skill")
    target = make_skill(tmp_path / "candidate" / "sample-skill")
    output = tmp_path / "approved" / "sample-skill"
    manifest = InvariantManifest(
        source_locale="en",
        target_locale="fr",
        manifest_reviewed=True,
        manifest_reviewer="junction-race-reviewer",
    )
    manifest_path = tmp_path / "review" / "invariants.yaml"
    manifest_path.parent.mkdir(parents=True)
    manifest_path.write_text(
        yaml.safe_dump(
            manifest.model_dump(mode="json", exclude_none=True),
            sort_keys=False,
        ),
        encoding="utf-8",
    )
    report_path = tmp_path / "review" / "report.json"
    report = compare_packages(source, target, manifest, target_locale="fr")
    assert report.structural_status == "pass"
    write_json_report(report, report_path)

    junction_name = "late-junction"
    monkeypatch.setattr(
        analysis,
        "_is_directory_junction",
        lambda path: Path(path).name == junction_name,
    )
    real_copytree = shutil.copytree
    injected = False

    def add_junction_before_copy(src, dst, *args, **kwargs):
        nonlocal injected
        if Path(src).resolve() == target.resolve() and not injected:
            assert kwargs.get("symlinks") is True
            late_directory = target / junction_name
            late_directory.mkdir()
            (late_directory / "outside.md").write_text(
                "A late-arriving junction resource must not be published.",
                encoding="utf-8",
            )
            injected = True
        return real_copytree(src, dst, *args, **kwargs)

    monkeypatch.setattr(
        "skilltether.cli.shutil.copytree",
        add_junction_before_copy,
    )

    status = main([
        "approve", str(source), str(target),
        "--report", str(report_path),
        "--output", str(output),
        "--invariants", str(manifest_path),
    ])

    error = capsys.readouterr().err
    assert status == 2
    assert injected
    assert "Approved output fingerprint mismatch" in error
    assert "JUNCTION_NOT_ALLOWED" in error
    assert not output.exists()
    assert (target / junction_name / "outside.md").read_text(encoding="utf-8") == (
        "A late-arriving junction resource must not be published."
    )
