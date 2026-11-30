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
