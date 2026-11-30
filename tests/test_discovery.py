from __future__ import annotations

import json
from pathlib import Path

import pytest

from skilltether import discovery
from skilltether.cli import main
from skilltether.discovery import discover_skill_packages


def make_skill(
    path: Path,
    *,
    description: str = "A recursive-validation fixture.",
    extra_frontmatter: str = "",
) -> Path:
    path.mkdir(parents=True, exist_ok=True)
    (path / "SKILL.md").write_text(
        "---\n"
        f"name: {path.name}\n"
        f"description: {description}\n"
        f"{extra_frontmatter}"
        "---\n\n"
        "# Instructions\n\n"
        "Follow the documented workflow.\n",
        encoding="utf-8",
    )
    return path


def test_discovery_finds_packages_in_deterministic_order_and_stops_at_boundaries(
    tmp_path: Path,
) -> None:
    root = tmp_path / "workspace"
    make_skill(root / "skills" / "zeta-skill")
    make_skill(root / "skills" / "alpha-skill")
    # This nested SKILL.md is a resource of the package above, not a second root.
    make_skill(root / "skills" / "alpha-skill" / "references" / "embedded-skill")
    (root / "notes" / "nested").mkdir(parents=True)

    result = discover_skill_packages(root)

    assert [path.relative_to(root).as_posix() for path in result.packages] == [
        "skills/alpha-skill",
        "skills/zeta-skill",
    ]
    assert result.complete is True
    assert result.issues == ()


def test_package_root_is_returned_without_discovering_nested_resources(tmp_path: Path) -> None:
    root = make_skill(tmp_path / "root-skill")
    make_skill(root / "references" / "embedded-skill")

    result = discover_skill_packages(root)

    assert result.packages == (root.resolve(),)
    assert result.directories_scanned == 1
    assert result.complete is True


def test_directory_symlink_is_never_followed_and_makes_discovery_incomplete(
    tmp_path: Path,
) -> None:
    root = tmp_path / "workspace"
    outside = make_skill(tmp_path / "outside" / "hidden-skill")
    root.mkdir()
    link = root / "linked-skills"
    try:
        link.symlink_to(outside.parent, target_is_directory=True)
    except (OSError, NotImplementedError):
        pytest.skip("directory symlinks are unavailable on this platform")

    result = discover_skill_packages(root)

    assert result.packages == ()
    assert result.complete is False
    assert any(
        item.code == "DISCOVERY_SYMLINK_DIRECTORY" and item.path == "linked-skills"
        for item in result.issues
    )
    assert outside.is_dir()


def test_unreadable_directory_is_reported_instead_of_silently_omitted(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    root = tmp_path / "workspace"
    denied = root / "restricted"
    denied.mkdir(parents=True)
    real_reader = discovery._read_directory

    def fail_restricted(path: Path, expected_identity, package_root: Path):
        if path == denied:
            raise PermissionError("synthetic unreadable directory")
        return real_reader(path, expected_identity, package_root)

    monkeypatch.setattr(discovery, "_read_directory", fail_restricted)

    result = discover_skill_packages(root)

    assert result.complete is False
    assert result.packages == ()
    assert any(
        item.code == "DISCOVERY_DIRECTORY_UNREADABLE" and item.path == "restricted"
        for item in result.issues
    )


def test_depth_limit_is_explicit_and_does_not_claim_complete_discovery(tmp_path: Path) -> None:
    root = tmp_path / "workspace"
    make_skill(root / "level-one" / "level-two" / "hidden-skill")

    result = discover_skill_packages(root, max_depth=1)

    assert result.packages == ()
    assert result.complete is False
    assert any(item.code == "DISCOVERY_DEPTH_LIMIT" for item in result.issues)


def test_directory_limit_is_explicit(tmp_path: Path) -> None:
    root = tmp_path / "workspace"
    make_skill(root / "alpha-skill")
    make_skill(root / "beta-skill")

    result = discover_skill_packages(root, max_directories=1)

    assert result.packages == ()
    assert result.complete is False
    assert result.issues[0].code == "DISCOVERY_DIRECTORY_LIMIT"


def test_package_limit_keeps_stable_prefix_and_reports_truncation(tmp_path: Path) -> None:
    root = tmp_path / "workspace"
    make_skill(root / "beta-skill")
    make_skill(root / "alpha-skill")

    result = discover_skill_packages(root, max_packages=1)

    assert [path.name for path in result.packages] == ["alpha-skill"]
    assert result.complete is False
    assert result.issues[0].code == "DISCOVERY_PACKAGE_LIMIT"


@pytest.mark.parametrize(
    ("option", "value"),
    [
        ("max_depth", 0),
        ("max_directories", 0),
        ("max_packages", 0),
        ("max_depth", True),
    ],
)
def test_discovery_limits_must_be_positive_integers(
    tmp_path: Path, option: str, value: int,
) -> None:
    root = tmp_path / "workspace"
    root.mkdir()

    with pytest.raises(ValueError, match=option):
        discover_skill_packages(root, **{option: value})


def test_recursive_validate_emits_versioned_relative_path_report_and_preserves_sources(
    tmp_path: Path, capsys,
) -> None:
    root = tmp_path / "workspace"
    make_skill(root / "skills" / "alpha-skill")
    make_skill(root / "skills" / "beta-skill", description="")

    before = {
        item.relative_to(root).as_posix(): item.read_bytes()
        for item in root.rglob("*")
        if item.is_file()
    }

    status = main(["validate", str(root), "--recursive", "--json"])
    output = capsys.readouterr().out
    report = json.loads(output)

    assert status == 1
    assert report["report_version"] == "1.0"
    assert report["root"] == "."
    assert report["discovery"]["complete"] is True
    assert [item["path"] for item in report["packages"]] == [
        "skills/alpha-skill",
        "skills/beta-skill",
    ]
    assert {item["status"] for item in report["packages"]} == {"pass", "fail"}
    assert report["summary"]["packages_discovered"] == 2
    assert report["summary"]["packages_validated"] == 2
    assert report["summary"]["exit_code"] == 1
    assert str(root.resolve()) not in output
    assert {
        item.relative_to(root).as_posix(): item.read_bytes()
        for item in root.rglob("*")
        if item.is_file()
    } == before


def test_recursive_validate_returns_two_when_no_skill_package_exists(
    tmp_path: Path, capsys,
) -> None:
    root = tmp_path / "empty-workspace"
    (root / "docs").mkdir(parents=True)

    status = main(["validate", str(root), "--recursive", "--json"])
    report = json.loads(capsys.readouterr().out)

    assert status == 2
    assert report["summary"]["packages_discovered"] == 0
    assert report["summary"]["exit_code"] == 2
    assert report["discovery"]["complete"] is True
    assert report["discovery"]["issues"][0]["code"] == "DISCOVERY_NO_SKILL_PACKAGES_FOUND"


def test_recursive_validate_honors_severity_thresholds(tmp_path: Path) -> None:
    root = tmp_path / "workspace"
    make_skill(
        root / "extension-skill",
        extra_frontmatter="x-client-extension: retained\n",
    )

    assert main(["validate", str(root), "--recursive", "--fail-on", "high"]) == 0
    assert main(["validate", str(root), "--recursive", "--fail-on", "low"]) == 1


def test_recursive_secret_scan_redacts_values_in_batch_json(tmp_path: Path, capsys) -> None:
    root = tmp_path / "workspace"
    package = make_skill(root / "secret-skill")
    token = "ghp_" + "Q" * 36
    (package / ".env").write_text(f"GITHUB_TOKEN={token}\n", encoding="utf-8")

    status = main([
        "validate", str(root), "--recursive", "--scan-secrets", "--json",
    ])
    output = capsys.readouterr().out
    report = json.loads(output)

    assert status == 1
    assert "SECRET_PROVIDER_TOKEN" in {
        item["code"]
        for package_result in report["packages"]
        for item in package_result["findings"]
    }
    assert token not in output


def test_incomplete_recursive_secret_scan_returns_two_even_above_threshold(
    tmp_path: Path, capsys,
) -> None:
    root = tmp_path / "workspace"
    package = make_skill(root / "incomplete-skill")
    (package / ".env").write_bytes(b"\xff\xfe")

    status = main([
        "validate", str(root), "--recursive", "--scan-secrets",
        "--fail-on", "critical", "--json",
    ])
    report = json.loads(capsys.readouterr().out)

    assert status == 2
    assert report["summary"]["exit_code"] == 2
    assert report["packages"][0]["status"] == "error"
    assert report["packages"][0]["error"]


def test_single_package_validate_json_shape_remains_a_findings_array(
    tmp_path: Path, capsys,
) -> None:
    package = make_skill(tmp_path / "single-skill")

    status = main(["validate", str(package), "--json"])
    payload = json.loads(capsys.readouterr().out)

    assert status == 0
    assert isinstance(payload, list)


def test_recursive_validation_json_conforms_to_versioned_schema(
    tmp_path: Path, capsys,
) -> None:
    from jsonschema import Draft202012Validator
    from referencing import Registry, Resource

    root = tmp_path / "workspace"
    make_skill(root / "invalid-skill", description="")

    status = main(["validate", str(root), "--recursive", "--json"])
    report = json.loads(capsys.readouterr().out)
    repository_root = Path(__file__).resolve().parents[1]
    batch_schema = json.loads(
        (repository_root / "schemas" / "validation-batch-report.schema.json").read_text(
            encoding="utf-8",
        )
    )
    comparison_schema = json.loads(
        (repository_root / "schemas" / "comparison-report.schema.json").read_text(
            encoding="utf-8",
        )
    )
    registry = Registry().with_resource(
        comparison_schema["$id"],
        Resource.from_contents(comparison_schema),
    )

    assert status == 1
    Draft202012Validator.check_schema(batch_schema)
    Draft202012Validator(batch_schema, registry=registry).validate(report)


def test_identity_falls_back_to_device_when_inode_is_unavailable() -> None:
    from types import SimpleNamespace

    assert discovery._same_identity(
        SimpleNamespace(st_dev=7, st_ino=0),
        SimpleNamespace(st_dev=7, st_ino=23),
    )
    assert not discovery._same_identity(
        SimpleNamespace(st_dev=7, st_ino=0),
        SimpleNamespace(st_dev=8, st_ino=23),
    )


def test_relative_path_uses_safe_basename_outside_discovery_root(tmp_path: Path) -> None:
    root = tmp_path / "workspace"
    path = tmp_path / "outside" / "skill"

    assert discovery._relative_path(path, root) == "skill"


class _FakeDirectoryEntry:
    def __init__(
        self,
        name: str,
        *,
        symlink: bool = False,
        directory: bool = False,
        symlink_target_error: bool = False,
        metadata_error: bool = False,
    ) -> None:
        self.name = name
        self.symlink = symlink
        self.directory = directory
        self.junction = False
        self.symlink_target_error = symlink_target_error
        self.metadata_error = metadata_error

    def is_symlink(self) -> bool:
        if self.metadata_error:
            raise PermissionError("synthetic metadata failure")
        return self.symlink

    def is_junction(self) -> bool:
        return self.junction

    def is_dir(self, *, follow_symlinks: bool = True) -> bool:
        if self.symlink_target_error:
            raise PermissionError("synthetic unresolved target")
        return self.directory


class _FakeScandir:
    def __init__(self, entries) -> None:
        self.entries = entries

    def __enter__(self):
        return self

    def __exit__(self, *_args) -> None:
        return None

    def __iter__(self):
        return iter(self.entries)


def test_unresolved_symlink_target_is_reported_without_traversal(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    root = tmp_path / "workspace"
    root.mkdir()
    entry = _FakeDirectoryEntry(
        "unknown-link", symlink=True, symlink_target_error=True,
    )
    monkeypatch.setattr(discovery.os, "scandir", lambda _path: _FakeScandir([entry]))

    is_package, children, issues = discovery._read_directory(
        root, discovery._identity(root.stat()), root,
    )

    assert not is_package
    assert children == []
    assert [item.code for item in issues] == ["DISCOVERY_SYMLINK_UNRESOLVED"]


def test_directory_entry_changed_to_a_file_is_not_queued(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    root = tmp_path / "workspace"
    root.mkdir()
    (root / "changed").write_text("not a directory", encoding="utf-8")
    entry = _FakeDirectoryEntry("changed", directory=True)
    monkeypatch.setattr(discovery.os, "scandir", lambda _path: _FakeScandir([entry]))

    is_package, children, issues = discovery._read_directory(
        root, discovery._identity(root.stat()), root,
    )

    assert not is_package
    assert children == []
    assert [item.code for item in issues] == ["DISCOVERY_ENTRY_CHANGED"]


def test_unreadable_directory_entry_is_explicit(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    root = tmp_path / "workspace"
    root.mkdir()
    entry = _FakeDirectoryEntry("unreadable", metadata_error=True)
    monkeypatch.setattr(discovery.os, "scandir", lambda _path: _FakeScandir([entry]))

    _is_package, _children, issues = discovery._read_directory(
        root, discovery._identity(root.stat()), root,
    )

    assert [item.code for item in issues] == ["DISCOVERY_ENTRY_UNREADABLE"]


def test_descriptor_open_rejects_a_changed_directory_identity(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    import os
    from types import SimpleNamespace

    if os.name == "nt" or not hasattr(os, "O_NOFOLLOW") or not hasattr(os, "O_DIRECTORY"):
        pytest.skip("POSIX no-follow directory descriptors are unavailable")

    root = tmp_path / "workspace"
    root.mkdir()
    descriptor = os.open(root, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
    try:
        actual = os.fstat(descriptor)
    finally:
        os.close(descriptor)
    changed_values = list(actual)
    changed_values[1] = actual.st_ino + 1
    changed = os.stat_result(changed_values)
    monkeypatch.setattr(discovery.os, "fstat", lambda _descriptor: changed)

    with pytest.raises(OSError, match="identity changed"):
        discovery._read_directory(root, discovery._identity(actual), root)


def test_path_fallback_enumerates_directories_and_checks_identity(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    root = tmp_path / "workspace"
    root.mkdir()
    monkeypatch.setattr(discovery.os, "name", "nt")

    is_package, children, issues = discovery._read_directory(
        root, discovery._identity(root.stat()), root,
    )

    assert not is_package
    assert children == []
    assert issues == []


def test_path_fallback_rejects_identity_change_during_enumeration(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    from types import SimpleNamespace

    root = tmp_path / "workspace"
    root.mkdir()
    original_lstat = discovery.os.lstat
    calls = 0

    def changed_after_scan(path):
        nonlocal calls
        metadata = original_lstat(path)
        if path == root:
            calls += 1
            if calls == 2:
                return SimpleNamespace(
                    st_mode=metadata.st_mode,
                    st_dev=metadata.st_dev,
                    st_ino=metadata.st_ino + 1,
                )
        return metadata

    monkeypatch.setattr(discovery.os, "lstat", changed_after_scan)
    monkeypatch.setattr(discovery.os, "name", "nt")

    with pytest.raises(OSError, match="identity changed"):
        discovery._read_directory(root, discovery._identity(original_lstat(root)), root)


def test_path_fallback_rejects_mismatched_parent_snapshot(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    root = tmp_path / "workspace"
    root.mkdir()
    actual = discovery._identity(root.stat())
    monkeypatch.setattr(discovery.os, "name", "nt")

    with pytest.raises(OSError, match="identity changed"):
        discovery._read_directory(root, (actual[0], actual[1] + 1), root)


def test_directory_junction_is_never_followed(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    root = tmp_path / "workspace"
    root.mkdir()
    entry = _FakeDirectoryEntry("linked-workspace", directory=True)
    entry.junction = True
    monkeypatch.setattr(discovery.os, "scandir", lambda _path: _FakeScandir([entry]))

    is_package, children, issues = discovery._read_directory(
        root, discovery._identity(root.stat()), root,
    )

    assert not is_package
    assert children == []
    assert [item.code for item in issues] == ["DISCOVERY_JUNCTION_DIRECTORY"]


def _valid_batch_report_payload() -> dict:
    return {
        "report_version": "1.0",
        "root": ".",
        "discovery": {
            "complete": True,
            "directories_scanned": 1,
            "issues": [],
        },
        "packages": [
            {
                "path": "skill-a",
                "status": "pass",
                "findings": [],
                "error": None,
            }
        ],
        "summary": {
            "packages_discovered": 1,
            "packages_validated": 1,
            "passed": 1,
            "failed": 0,
            "errors": 0,
            "findings": 0,
            "exit_code": 0,
        },
    }


def test_batch_report_rejects_counts_that_do_not_match_package_statuses() -> None:
    from copy import deepcopy

    from pydantic import ValidationError

    from skilltether.models import ValidationBatchReport

    payload = _valid_batch_report_payload()
    ValidationBatchReport.model_validate(payload)

    inconsistent = deepcopy(payload)
    inconsistent["packages"][0]["status"] = "fail"
    inconsistent["summary"]["passed"] = 0
    inconsistent["summary"]["failed"] = 1
    inconsistent["summary"]["exit_code"] = 1

    with pytest.raises(ValidationError, match="failed count must match package statuses"):
        ValidationBatchReport.model_validate(inconsistent)


def test_batch_report_rejects_success_exit_when_discovery_is_incomplete() -> None:
    from copy import deepcopy

    from pydantic import ValidationError

    from skilltether.models import ValidationBatchReport

    inconsistent = deepcopy(_valid_batch_report_payload())
    inconsistent["discovery"] = {
        "complete": False,
        "directories_scanned": 1,
        "issues": [
            {
                "code": "DISCOVERY_DIRECTORY_UNREADABLE",
                "path": "nested",
                "message": "A directory could not be inspected.",
            }
        ],
    }

    with pytest.raises(ValidationError, match="exit code must match package results"):
        ValidationBatchReport.model_validate(inconsistent)


def test_batch_report_requires_exit_two_when_no_packages_were_discovered() -> None:
    from pydantic import ValidationError

    from skilltether.models import ValidationBatchReport

    payload = _valid_batch_report_payload()
    payload["packages"] = []
    payload["summary"] = {
        "packages_discovered": 0,
        "packages_validated": 0,
        "passed": 0,
        "failed": 0,
        "errors": 0,
        "findings": 0,
        "exit_code": 0,
    }

    with pytest.raises(ValidationError, match="exit code must match package results"):
        ValidationBatchReport.model_validate(payload)
