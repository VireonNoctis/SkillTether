"""Command-line interface for validation, translation, comparison, review, and approval."""
from __future__ import annotations

import argparse
import json
import os
import re
import shutil
import sys
from pathlib import Path

import yaml
from pydantic import ValidationError

from . import __version__
from .analysis import inspect_package, load_policy, normalize_package_root, package_fingerprint
from .compare import compare_packages, fingerprint_manifest, fingerprint_policy, load_invariant_manifest
from .discovery import discover_skill_packages
from .history import backup_history, check_history, default_history_path, record_event
from .models import (
    Invariant, InvariantManifest, ValidationBatchReport, ValidationBatchSummary,
    ValidationDiscoveryIssue, ValidationDiscoveryStatus, ValidationPackageResult, new_finding,
)
from .report import _redact_report, read_json_report, verify_report_signature, write_json_report, write_markdown_report
from .signing import create_signing_key
from .translation import HttpJsonAdapter, IdentityAdapter, translate_package
from .locale_tags import registry_file_date, validate_bcp47_tag
from .static_analysis import _typescript_module_path
from .reviewing import has_audited_approval, record_review
from .invariant_language import classify_candidate, language_profile, suggested_target_markers
from .secret_scan import scan_secret_indicators, secret_scan_is_incomplete

NUMBER_PATTERN = re.compile(
    r"(?<![A-Za-z])(?:[<>]=?\s*)?\d+(?:[.,]\d+)?(?:\s*(?:%|seconds?|minutes?|hours?|days?|files?|tokens?))?",
    re.I,
)



# Reviewer disposition fields are intentionally excluded from fresh-evidence comparison.
# Their integrity is an optional HMAC concern; all machine-produced evidence is recomputed.
_REVIEW_MUTABLE_FINDING_FIELDS = {"disposition", "reviewer", "review_note", "review_history"}


def _approval_evidence_payload(report) -> dict:
    """Return the immutable, machine-produced evidence used by the approval gate."""
    # File-map keys are redacted on disk when they resemble credentials. Apply the
    # same report sanitizer to a fresh comparison before comparing those maps.
    normalized = _redact_report(report)
    payload = {
        "report_version": report.report_version,
        "tool_version": report.tool_version,
        "source_locale": report.source_locale,
        "target_locale": report.target_locale,
        "invariant_manifest_fingerprint": report.invariant_manifest_fingerprint,
        "semantic_model_fingerprint": report.semantic_model_fingerprint,
        "protected_policy_fingerprint": report.protected_policy_fingerprint,
        "source_fingerprint": report.source_fingerprint,
        "target_fingerprint": report.target_fingerprint,
        "source_files": normalized.source_files,
        "target_files": normalized.target_files,
        "structural_status": report.structural_status,
        "semantic_status": report.semantic_status,
        "limitations": report.limitations,
    }
    findings = [
        finding.model_dump(
            mode="json",
            exclude=_REVIEW_MUTABLE_FINDING_FIELDS,
        )
        for finding in report.findings
    ]
    payload["findings"] = sorted(
        findings,
        key=lambda item: (
            item["id"],
            json.dumps(item, ensure_ascii=False, sort_keys=True, separators=(",", ":")),
        ),
    )
    return payload


def _require_fresh_approval_evidence(
    report, source: Path, target: Path, manifest: InvariantManifest | None,
    policy_path: str | None,
    semantic_analyzer=None,
    semantic_model_fingerprint: str | None = None,
) -> None:
    """Reject reports whose machine-generated evidence differs from a fresh comparison."""
    current = compare_packages(
        source,
        target,
        manifest,
        target_locale=report.target_locale,
        policy_path=policy_path,
        semantic_analyzer=semantic_analyzer,
        semantic_model_fingerprint=semantic_model_fingerprint,
    )
    if _approval_evidence_payload(report) != _approval_evidence_payload(current):
        raise ValueError(
            "Comparison report evidence does not match a fresh comparison of the current "
            "packages, invariant manifest, and protected-token policy; rerun compare and "
            "record review decisions against the regenerated report."
        )


def _load_semantic_analyzer(model_directory: str | None):
    """Load an explicitly selected local PyTorch NLI model; never download weights."""
    if not model_directory:
        return None, None
    from .semantic_torch import TorchNLIAnalyzer

    analyzer = TorchNLIAnalyzer(model_directory)
    return analyzer, analyzer.fingerprint


def cmd_history_check(args: argparse.Namespace) -> int:
    result = check_history(args.database)
    if args.json:
        print(json.dumps(result, indent=2, ensure_ascii=False, sort_keys=True))
    else:
        print(
            f"History integrity: {result['integrity']}; schema v{result['schema_version']}; "
            f"SQLite {result['sqlite_version']}; journal={result['journal_mode']}; runs={result['runs']}"
        )
    return 0


def cmd_history_backup(args: argparse.Namespace) -> int:
    path = backup_history(args.out, args.database)
    print(f"Private SQLite history backup created: {_terminal_safe(path)}")
    return 0


def _manifest_arg(path_value: str | None, source: Path) -> InvariantManifest | None:
    if path_value:
        return load_invariant_manifest(path_value)
    fallback = source / ".skilltether-invariants.yaml"
    if fallback.exists():
        return load_invariant_manifest(fallback)
    return None


def _terminal_safe(value: object) -> str:
    """Collapse control characters so untrusted paths and excerpts cannot alter the terminal."""
    return re.sub(r"[\x00-\x1f\x7f-\x9f]", " ", str(value))


def _show_findings(findings) -> None:
    if not findings:
        print("No findings.")
        return
    for finding in findings:
        location = finding.path or "(package)"
        if finding.source_line:
            location += f":{finding.source_line}"
        print(f"[{finding.severity.upper():8}] {_terminal_safe(finding.code)} {_terminal_safe(location)} — {_terminal_safe(finding.message)}")
    counts = {}
    for finding in findings:
        counts[finding.severity] = counts.get(finding.severity, 0) + 1
    print("Finding counts: " + ", ".join(f"{level}={counts[level]}" for level in sorted(counts)))


def _fingerprint_path(root: Path) -> str:
    inventory, _findings, _texts = inspect_package(root)
    return package_fingerprint(inventory)


def _fingerprint_approved_staging(root: Path) -> str:
    """Fingerprint a staged approval package only after rejecting unsafe entries."""
    inventory, findings, _texts = inspect_package(root)
    blocking = [
        item for item in findings
        if item.severity in {"high", "critical"}
    ]
    if blocking:
        codes = ", ".join(sorted({item.code for item in blocking}))
        raise RuntimeError(
            "Approved output fingerprint mismatch; staged package contains "
            f"blocking inspection findings: {codes}"
        )
    return package_fingerprint(inventory)


def _ensure_outputs_outside_packages(
    outputs: list[Path], packages: list[Path], *, label: str,
) -> list[Path]:
    """Prevent report/history outputs from overwriting or polluting skill packages."""
    raw_outputs = [Path(item).expanduser() for item in outputs]
    # Compare both normalized lexical paths and resolved paths: resolving only the
    # final component could hide an output symlink located inside a protected package.
    lexical_outputs = [Path(os.path.abspath(item)) for item in raw_outputs]
    resolved_outputs = [item.resolve() for item in raw_outputs]
    if len(set(resolved_outputs)) != len(resolved_outputs):
        raise ValueError(f"{label} output paths must be distinct")
    resolved_packages = [Path(item).expanduser().resolve() for item in packages]
    for lexical, resolved in zip(lexical_outputs, resolved_outputs, strict=True):
        for candidate in (lexical, resolved):
            for package in resolved_packages:
                if candidate == package or candidate in package.parents or package in candidate.parents:
                    raise ValueError(
                        f"{label} output must be outside source/candidate package directories: {lexical}"
                    )
    # Return the lexical path so atomic report writing replaces a final-component
    # symlink instead of following it to an unrelated external file.
    return lexical_outputs


def cmd_doctor(args: argparse.Namespace) -> int:
    """Report local runtime and optional parser availability without network access."""
    node = shutil.which("node")
    tsc = shutil.which("tsc")
    python_supported = sys.version_info >= (3, 13)
    import importlib.util
    semantic_ml_available = all(
        importlib.util.find_spec(module) is not None for module in ("torch", "transformers", "safetensors")
    )
    checks = {
        "bash_sh": bool(shutil.which("bash") or shutil.which("sh")),
        "javascript": node is not None,
        "typescript": bool(node and tsc and _typescript_module_path(tsc)),
        "powershell": bool(shutil.which("pwsh") or shutil.which("powershell")),
        "batch": "heuristic-only",
    }
    payload = {
        "skilltether_version": __version__,
        "python": {"version": sys.version.split()[0], "supported": python_supported},
        "locale_registry": {
            "provider": "iana-bcp47",
            "snapshot_date": registry_file_date(),
            "canonicalization": "explicit-only",
        },
        "script_parsers": checks,
        "semantic_analysis": {
            "pytorch_nli_available": semantic_ml_available,
            "model_loading": "explicit local directory only; downloads disabled",
        },
        "checks_are_local": True,
    }
    if args.json:
        print(json.dumps(payload, indent=2, ensure_ascii=False, sort_keys=True))
    else:
        status = "supported" if python_supported else "unsupported (requires Python 3.13+)"
        print(f"SkillTether {__version__}")
        print(f"Python {payload['python']['version']}: {status}")
        print(
            "BCP 47 registry snapshot: "
            f"{payload['locale_registry']['snapshot_date']} (validation only; no automatic canonicalization)"
        )
        print("Optional local script checks:")
        for name, available in checks.items():
            label = "heuristic delimiter scan only" if available == "heuristic-only" else (
                "available" if available else "not installed"
            )
            print(f"  {name}: {label}")
        ml_status = "available" if semantic_ml_available else "install skilltether[semantic-ml] to enable optional local NLI"
        print(f"Optional local PyTorch NLI: {ml_status}")
        print("No network requests or package scripts are used by doctor.")
    return 0 if python_supported else 1


_SECRET_SCAN_BLOCKER_CODES = {
    "FILE_STAT_ERROR", "FILE_READ_ERROR", "FILE_TOO_LARGE", "PACKAGE_TOO_LARGE",
    "FILE_IDENTITY_CHANGED", "SYMLINK_NOT_ALLOWED", "JUNCTION_NOT_ALLOWED", "SPECIAL_FILE_NOT_ALLOWED",
    "SCRIPT_NOT_UTF8", "TEXT_RESOURCE_NOT_UTF8",
}


def _secret_scan_incomplete_findings(package_findings: list) -> list:
    """Convert unsafe or unreadable inventory entries into redacted scan blockers."""
    return [
        new_finding(
            "SECRET_SCAN_INCOMPLETE", "high", "secret_scan",
            "A package entry could not be scanned as readable UTF-8 text.",
            "Unreadable, oversized, unstable, symlink, or special-file entries were excluded from the secret scan.",
            path=item.path,
            source_line=item.source_line,
            proposed_change="Resolve the package-inspection issue and rerun the local secret scan.",
            requires_review=True,
            analysis_method="deterministic",
            uncertainty="high",
        )
        for item in package_findings if item.code in _SECRET_SCAN_BLOCKER_CODES
    ]


def cmd_scan_secrets(args: argparse.Namespace) -> int:
    """Scan bounded readable UTF-8 package resources for common credential indicators."""
    _inventory, package_findings, texts = inspect_package(args.package)
    findings = scan_secret_indicators(texts)
    incomplete = _secret_scan_incomplete_findings(package_findings)
    findings.extend(incomplete)
    if args.json:
        print(json.dumps([item.model_dump(mode="json") for item in findings], indent=2, ensure_ascii=False))
    else:
        _show_findings(findings)
        print("Scope: readable UTF-8 package resources only; binary and unsupported encodings are not searched.")
        print("A clean result is not proof that the package contains no secrets.")
    if incomplete or secret_scan_is_incomplete(findings):
        return 2
    return 1 if findings else 0


_VALIDATION_SEVERITY_RANK = {
    "info": 0, "low": 1, "medium": 2, "high": 3, "critical": 4,
}


def _collect_validation_findings(package: str | Path, scan_secrets: bool) -> tuple[list, bool]:
    """Collect one package's structural findings and optional local secret indicators."""
    _inventory, package_findings, texts = inspect_package(package)
    findings = list(package_findings)
    secret_scan_incomplete = False
    if scan_secrets:
        secret_findings = scan_secret_indicators(texts)
        incomplete_findings = _secret_scan_incomplete_findings(package_findings)
        findings.extend(secret_findings)
        findings.extend(incomplete_findings)
        secret_scan_incomplete = (
            bool(incomplete_findings) or secret_scan_is_incomplete(secret_findings)
        )
    return findings, secret_scan_incomplete


def _validation_threshold(args: argparse.Namespace) -> int:
    return _VALIDATION_SEVERITY_RANK[getattr(args, "fail_on", "high")]


def _validate_recursive(args: argparse.Namespace) -> int:
    root = normalize_package_root(args.package)
    discovery = discover_skill_packages(root)
    threshold = _validation_threshold(args)
    package_results: list[ValidationPackageResult] = []
    passed = failed = errors = finding_count = 0

    for package in discovery.packages:
        relative = package.relative_to(root).as_posix() or "."
        try:
            findings, secret_scan_incomplete = _collect_validation_findings(
                package, getattr(args, "scan_secrets", False),
            )
        except (OSError, ValueError, ValidationError, yaml.YAMLError, RuntimeError):
            package_results.append(ValidationPackageResult(
                path=relative,
                status="error",
                findings=[],
                error="The package could not be inspected after discovery; rerun validation after checking filesystem access.",
            ))
            errors += 1
            continue

        finding_count += len(findings)
        if secret_scan_incomplete:
            package_results.append(ValidationPackageResult(
                path=relative,
                status="error",
                findings=findings,
                error="The credential-indicator scan was incomplete; this package was not considered fully audited.",
            ))
            errors += 1
            continue

        meets_threshold = any(
            _VALIDATION_SEVERITY_RANK[item.severity] >= threshold
            for item in findings
        )
        if meets_threshold:
            package_results.append(ValidationPackageResult(
                path=relative, status="fail", findings=findings,
            ))
            failed += 1
        else:
            package_results.append(ValidationPackageResult(
                path=relative, status="pass", findings=findings,
            ))
            passed += 1

    discovery_issues = [
        ValidationDiscoveryIssue(
            code=item.code, path=item.path, message=item.message,
        )
        for item in discovery.issues
    ]
    if not package_results:
        discovery_issues.append(ValidationDiscoveryIssue(
            code="DISCOVERY_NO_SKILL_PACKAGES_FOUND",
            path=".",
            message="No SKILL.md package was found beneath the requested directory.",
        ))

    exit_code = (
        2 if not discovery.complete or errors or not package_results
        else 1 if failed
        else 0
    )
    report = ValidationBatchReport(
        discovery=ValidationDiscoveryStatus(
            complete=discovery.complete,
            directories_scanned=discovery.directories_scanned,
            issues=discovery_issues,
        ),
        packages=package_results,
        summary=ValidationBatchSummary(
            packages_discovered=len(package_results),
            packages_validated=passed + failed,
            passed=passed,
            failed=failed,
            errors=errors,
            findings=finding_count,
            exit_code=exit_code,
        ),
    )

    if args.json:
        print(json.dumps(report.model_dump(mode="json"), indent=2, ensure_ascii=False))
    else:
        summary = report.summary
        print(
            f"Discovered {summary.packages_discovered} package(s): "
            f"{summary.passed} passed, {summary.failed} failed, {summary.errors} incomplete."
        )
        for item in report.packages:
            print(
                f"[{item.status.upper():5}] {_terminal_safe(item.path)} "
                f"— {len(item.findings)} finding(s)"
            )
            if item.findings:
                _show_findings(item.findings)
            if item.error:
                print(f"  Error: {_terminal_safe(item.error)}")
        for issue in report.discovery.issues:
            print(
                f"[DISCOVERY] {_terminal_safe(issue.code)} "
                f"{_terminal_safe(issue.path)} — {_terminal_safe(issue.message)}"
            )
        print(
            "Discovery: "
            f"{'complete' if report.discovery.complete else 'incomplete'} "
            f"({report.discovery.directories_scanned} directories scanned)."
        )
        print(f"Exit status: {exit_code}")
    return exit_code


def cmd_validate(args: argparse.Namespace) -> int:
    if getattr(args, "recursive", False):
        return _validate_recursive(args)

    findings, secret_scan_incomplete = _collect_validation_findings(
        args.package, getattr(args, "scan_secrets", False),
    )
    if args.json:
        print(json.dumps([item.model_dump(mode="json") for item in findings], indent=2, ensure_ascii=False))
    else:
        _show_findings(findings)
    threshold = _validation_threshold(args)
    if secret_scan_incomplete:
        return 2
    return 1 if any(
        _VALIDATION_SEVERITY_RANK[item.severity] >= threshold
        for item in findings
    ) else 0

def _suggest_invariants(source_root: Path, source_locale: str, target_locale: str | None) -> InvariantManifest:
    _inventory, package_findings, texts = inspect_package(source_root)
    if "SKILL.md" not in texts:
        raise ValueError("Cannot suggest invariants without a readable SKILL.md")
    if any(
        finding.path == "SKILL.md" and finding.code == "FRONTMATTER_INVALID"
        for finding in package_findings
    ):
        raise ValueError("Cannot suggest invariants from malformed SKILL.md frontmatter")
    source_profile = language_profile(source_locale)
    suggestions: list[Invariant] = []
    fence_character: str | None = None
    fence_length = 0
    html_code_tag: str | None = None
    skill_lines = texts["SKILL.md"].splitlines()
    first_line = skill_lines[0].removeprefix("\ufeff") if skill_lines else ""
    frontmatter_open = bool(first_line.strip() == "---")
    frontmatter_closed = not frontmatter_open
    for line_no, line in enumerate(skill_lines, start=1):
        if not frontmatter_closed:
            if line_no > 1 and line.strip() == "---":
                frontmatter_closed = True
            continue
        fence_match = re.match(r"^\s{0,3}(\x60{3,}|~{3,})", line)
        if fence_character is not None:
            if (
                fence_match
                and fence_match.group(1)[0] == fence_character
                and len(fence_match.group(1)) >= fence_length
                and not line[fence_match.end():].strip()
            ):
                fence_character = None
                fence_length = 0
            continue
        if fence_match:
            marker = fence_match.group(1)
            fence_character = marker[0]
            fence_length = len(marker)
            continue
        if html_code_tag is not None:
            if re.search(rf"</{html_code_tag}\s*>", line, re.I):
                html_code_tag = None
            continue
        html_open = re.match(r"^\s{0,3}<(pre|code)\b", line, re.I)
        if html_open:
            tag = html_open.group(1).lower()
            if not re.search(rf"</{tag}\s*>", line, re.I):
                html_code_tag = tag
            continue
        # Indented code and obvious blockquotes are excluded conservatively.
        if line.startswith("    ") or line.startswith("\t"):
            continue

        stripped = line.strip()
        if (
            not stripped or stripped.startswith("#") or stripped.startswith("|")
            or stripped.startswith(">")
            or len(stripped) > 1200
            or source_profile is None
            or not source_profile.cue.search(stripped)
        ):
            continue
        category = classify_candidate(stripped, source_profile)
        if category is None:
            continue
        severity = "critical" if category in {"negation", "numeric_limit"} else "high"
        numbers = NUMBER_PATTERN.findall(stripped)
        target_negation, target_mandatory = suggested_target_markers(target_locale, category)
        # Suggestions and suggested locale markers are untrusted draft material.
        # The manifest remains unreviewed until a person checks every candidate.
        suggestions.append(Invariant(
            id=f"INV-{len(suggestions)+1:04d}",
            statement=stripped.lstrip("-*0123456789. "),
            category=category,
            severity=severity,
            source_path="SKILL.md",
            source_lines=(line_no, line_no),
            source_text=stripped,
            expected_numbers=sorted(set(value.strip() for value in numbers if value.strip())),
            negation_required=category == "negation",
            negation_markers=target_negation,
            mandatory_required=category == "mandatory_condition",
            mandatory_markers=target_mandatory,
            reviewed=False,
        ))
    return InvariantManifest(
        source_locale=source_locale,
        target_locale=target_locale,
        invariants=suggestions,
        manifest_reviewed=False,
    )


def cmd_init_signing_key(args: argparse.Namespace) -> int:
    path = create_signing_key(args.out)
    print(f"Created private report signing key: {_terminal_safe(path)}")
    print("Keep this key private and backed up; losing it prevents verification or updates to signed reports.")
    return 0


def cmd_init_manifest(args: argparse.Namespace) -> int:
    source = normalize_package_root(args.source)
    manifest = _suggest_invariants(source, args.source_locale, args.target_locale)
    if language_profile(args.source_locale) is None:
        print(
            f"No built-in invariant suggestion profile for {args.source_locale!r}; "
            "the draft will not contain automatically suggested rules."
        )
    output = Path(os.path.abspath(Path(args.out).expanduser()))
    _ensure_outputs_outside_packages([output], [source], label="Invariant manifest")
    if output.exists() or output.is_symlink():
        raise FileExistsError(
            f"Manifest output already exists: {output}; choose a new path so reviewed rules are not overwritten"
        )
    output.parent.mkdir(parents=True, exist_ok=True)
    payload = yaml.safe_dump(
        manifest.model_dump(mode="json", exclude_none=True),
        allow_unicode=True,
        sort_keys=False,
    )
    # Stage beside the destination and publish with an atomic hard link:
    # create-if-absent semantics refuse a file or symlink introduced after preflight.
    import tempfile

    descriptor, temporary_name = tempfile.mkstemp(
        prefix=f".{output.name}.manifest-", suffix=".tmp", dir=output.parent,
    )
    temporary = Path(temporary_name)
    try:
        with os.fdopen(descriptor, "w", encoding="utf-8", newline="\n") as stream:
            stream.write(payload)
            stream.flush()
            os.fsync(stream.fileno())
        if output.exists() or output.is_symlink():
            raise FileExistsError(
                f"Manifest output appeared during generation: {output}; choose a new path"
            )
        os.link(temporary, output)
        temporary.unlink()
    finally:
        try:
            temporary.unlink()
        except FileNotFoundError:
            pass
    print(f"Wrote {len(manifest.invariants)} draft invariant candidates to {_terminal_safe(output)}")
    print("Review every candidate and its locale-specific markers before setting manifest_reviewed=true.")
    return 0


def cmd_compare(args: argparse.Namespace) -> int:
    if args.target_locale:
        _validate_locale_tag(args.target_locale)
    source = normalize_package_root(args.source)
    target = normalize_package_root(args.target)
    requested_outputs = [Path(args.out).expanduser()]
    if args.markdown:
        requested_outputs.append(Path(args.markdown).expanduser())
    guarded_paths = list(requested_outputs)
    if args.signing_key:
        guarded_paths.append(Path(args.signing_key).expanduser())
    checked_paths = _ensure_outputs_outside_packages(
        guarded_paths, [source, target], label="Report/signing-key",
    )
    report_outputs = checked_paths[:len(requested_outputs)]
    manifest = _manifest_arg(args.invariants, source)
    semantic_analyzer, semantic_model_fingerprint = _load_semantic_analyzer(args.semantic_model)
    report = compare_packages(
        source, target, manifest, target_locale=args.target_locale,
        policy_path=args.policy, semantic_analyzer=semantic_analyzer,
        semantic_model_fingerprint=semantic_model_fingerprint,
    )
    write_json_report(report, report_outputs[0], signing_key=args.signing_key)
    if args.markdown:
        write_markdown_report(report, report_outputs[1])
    _show_findings(report.findings)
    print(f"Report: {args.out}")
    print(f"Structural status: {report.structural_status}; semantic status: {report.semantic_status}")
    review_gate = args.fail_on_review and report.semantic_status in ("review_recommended", "unknown")
    return 1 if report.structural_status in ("fail", "error") or review_gate else 0


def _validate_locale_tag(value: str) -> str:
    try:
        return validate_bcp47_tag(value)
    except ValueError as exc:
        raise ValueError(
            f"Locale {value!r} is not a well-formed BCP 47 language tag: {exc}. "
            "IANA registry membership and canonicalization are not checked."
        ) from None


def _secret_scan_translation_preflight(texts: dict[str, str], package_findings: list) -> None:
    """Block translation when an opt-in local credential scan finds indicators or is incomplete."""
    findings = scan_secret_indicators(texts)
    findings.extend(_secret_scan_incomplete_findings(package_findings))
    if findings:
        _show_findings(findings)
        if secret_scan_is_incomplete(findings):
            raise ValueError(
                "Secret scan was incomplete; translation stopped before provider requests or candidate/report/history publication."
            )
        raise ValueError(
            "Credential indicators found; translation stopped before provider requests or candidate/report/history publication."
        )


def cmd_translate(args: argparse.Namespace) -> int:
    _validate_locale_tag(args.source_locale)
    _validate_locale_tag(args.target_locale)
    source = normalize_package_root(args.source)
    output = Path(os.path.abspath(Path(args.output).expanduser()))
    if output.is_symlink():
        raise ValueError("Candidate output must not be a symbolic link")
    report_requested = Path(args.report).expanduser() if args.report else output.with_name(output.name + ".report.json")
    history_requested = Path(args.history_db).expanduser() if args.history_db else default_history_path()
    guarded_paths = [report_requested, history_requested]
    if args.signing_key:
        guarded_paths.append(Path(args.signing_key).expanduser())
    output_paths = _ensure_outputs_outside_packages(
        guarded_paths, [source, output], label="Report/history/signing-key",
    )
    report_path, history_path = output_paths[:2]
    if args.adapter == "identity":
        adapter = IdentityAdapter()
        print("Using the identity adapter: no prose will be translated; this exercises the safe pipeline only.")
    else:
        if not args.allow_remote:
            raise ValueError("Remote translation requires --allow-remote after reviewing the endpoint's data handling.")
        if not args.endpoint:
            raise ValueError("--endpoint is required with --adapter http-json")
        adapter = HttpJsonAdapter(args.endpoint)

    # Load only after adapter consent/endpoint checks, but before any provider request or output.
    semantic_analyzer, semantic_model_fingerprint = _load_semantic_analyzer(args.semantic_model)
    protected_patterns, explicit_tokens = load_policy(args.policy)
    source_inventory, target_inventory, changed = translate_package(
        source, output, adapter, args.source_locale, args.target_locale,
        protected_patterns=protected_patterns, explicit_tokens=explicit_tokens,
        preflight=_secret_scan_translation_preflight if args.scan_secrets else None,
    )
    manifest = _manifest_arg(args.invariants, source)
    report = compare_packages(
        source, output, manifest, target_locale=args.target_locale, policy_path=args.policy,
        semantic_analyzer=semantic_analyzer,
        semantic_model_fingerprint=semantic_model_fingerprint,
    )
    report.translation_provider = adapter.name
    write_json_report(report, report_path, signing_key=args.signing_key)
    history_path = record_event(
        source_fingerprint=package_fingerprint(source_inventory),
        target_fingerprint=package_fingerprint(target_inventory),
        source_locale=args.source_locale, target_locale=args.target_locale,
        provider=adapter.name, status="candidate_written",
        database=history_path,
    )
    print(f"Candidate package: {output}")
    print(f"Translated text files changed: {changed}")
    print(f"Comparison report: {report_path}")
    print(f"Local run metadata: {history_path}")
    print("This is an unapproved candidate. Run review decisions and skilltether approve before distributing it.")
    review_gate = args.fail_on_review and report.semantic_status in ("review_recommended", "unknown")
    return 1 if report.structural_status in ("fail", "error") or review_gate else 0


def cmd_verify_report(args: argparse.Namespace) -> int:
    report = read_json_report(args.report)
    verify_report_signature(report, args.signing_key, require_signature=True)
    print("Report integrity verified (HMAC-SHA256).")
    print(f"Structural status: {report.structural_status}; semantic status: {report.semantic_status}")
    print(f"Findings: {len(report.findings)}")
    return 0


def cmd_review(args: argparse.Namespace) -> int:
    report = read_json_report(args.report)
    verify_report_signature(report, args.signing_key)
    matched = [finding for finding in report.findings if finding.id == args.finding_id]
    if len(matched) != 1:
        raise ValueError(f"Finding ID not found or not unique: {args.finding_id}")
    finding = matched[0]
    record_review(
        finding, disposition=args.disposition, reviewer=args.reviewer, note=args.note,
    )
    write_json_report(report, args.report, signing_key=args.signing_key)
    print(f"Recorded {args.disposition} disposition for {_terminal_safe(finding.id)} by {_terminal_safe(finding.reviewer)}; prior decisions were retained.")
    return 0


def cmd_approve(args: argparse.Namespace) -> int:
    source = normalize_package_root(args.source)
    target = normalize_package_root(args.target)
    output = Path(os.path.abspath(Path(args.output).expanduser()))
    if output.is_symlink():
        raise ValueError("Approved output must not be a symbolic link")
    _ensure_outputs_outside_packages(
        [output], [source, target], label="Approved output",
    )
    report_path = Path(args.report).expanduser()
    if args.signing_key:
        _ensure_outputs_outside_packages(
            [Path(args.signing_key).expanduser()], [source, target, output],
            label="Signing key",
        )
    report = read_json_report(report_path)
    # Verify the report before loading any optional (potentially large) model weights.
    verify_report_signature(
        report, args.signing_key, require_signature=bool(args.signing_key),
    )
    semantic_analyzer, semantic_model_fingerprint = _load_semantic_analyzer(args.semantic_model)
    if semantic_model_fingerprint != report.semantic_model_fingerprint:
        raise ValueError("Approval must use the exact same local semantic model as the comparison report")
    current_manifest = _manifest_arg(args.invariants, source)
    if fingerprint_manifest(current_manifest) != report.invariant_manifest_fingerprint:
        raise ValueError("Invariant manifest fingerprint differs from the reviewed report; rerun compare")
    if fingerprint_policy(args.policy) != report.protected_policy_fingerprint:
        raise ValueError("Protected-token policy fingerprint differs from the reviewed report; rerun compare with the same policy")
    if output.exists():
        raise FileExistsError(f"Approved output already exists: {output}")
    if output.name != target.name:
        raise ValueError("Approved output directory basename must match the skill package directory name")
    if source == target or source in target.parents or target in source.parents:
        raise ValueError("Source and candidate directories must be separate and non-overlapping")
    if output == source or output == target or source in output.parents or target in output.parents or output in source.parents or output in target.parents:
        raise ValueError("Approved output must be a separate, non-overlapping directory")

    if _fingerprint_path(source) != report.source_fingerprint:
        raise ValueError("Source package changed after comparison; rerun compare before approval")
    if _fingerprint_path(target) != report.target_fingerprint:
        raise ValueError("Candidate package changed after comparison; rerun compare before approval")
    _require_fresh_approval_evidence(
        report, source, target, current_manifest, args.policy,
        semantic_analyzer=semantic_analyzer,
        semantic_model_fingerprint=semantic_model_fingerprint,
    )
    if report.structural_status != "pass":
        raise ValueError("Structural validation failed. Fix the package and rerun comparison before approval.")
    permanently_blocked = {
        "INVARIANT_MANIFEST_MISSING", "INVARIANT_MANIFEST_UNREVIEWED", "INVARIANT_NOT_HUMAN_REVIEWED",
        "INVARIANT_SOURCE_REFERENCE_INVALID", "INVARIANT_TARGET_REFERENCE_INVALID",
    }
    blocked = [finding for finding in report.findings if finding.code in permanently_blocked]
    if blocked:
        raise ValueError("The invariant manifest is missing, unreviewed, or contains invalid source/target references; correct it and rerun comparison before approval.")
    unresolved = [
        finding for finding in report.findings
        if (finding.requires_review or finding.severity == "critical")
        and not has_audited_approval(finding)
    ]
    if unresolved:
        preview = ", ".join(f.id for f in unresolved[:8])
        raise ValueError(
            f"{len(unresolved)} review-required finding(s) lack a current, audited approval "
            f"with a reviewer and non-empty rationale: {preview}"
        )

    output.parent.mkdir(parents=True, exist_ok=True)
    import tempfile

    temp_parent = Path(tempfile.mkdtemp(prefix=f".{output.name}.approved-", dir=output.parent))
    temp_package = temp_parent / output.name
    try:
        # Preserve a late-arriving symlink in the private staging tree. The
        # post-copy fingerprint check then rejects it without reading through it.
        shutil.copytree(target, temp_package, symlinks=True)
        if _fingerprint_approved_staging(temp_package) != report.target_fingerprint:
            raise RuntimeError("Approved output fingerprint mismatch; nothing was published")
        os.replace(temp_package, output)
    finally:
        shutil.rmtree(temp_parent, ignore_errors=True)
    print(f"Approved package written to: {output}")
    print(f"Approval evidence: {report_path}")
    return 0


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="skilltether",
        description="Local-first localization integrity checks for Agent Skill packages.",
    )
    parser.add_argument("--version", action="version", version=f"%(prog)s {__version__}")
    sub = parser.add_subparsers(dest="command", required=True)

    init_key = sub.add_parser("init-signing-key", help="create a private local key for signed report integrity")
    init_key.add_argument("--out", required=True, help="new key file path; existing files are never overwritten")
    init_key.set_defaults(func=cmd_init_signing_key)

    doctor = sub.add_parser("doctor", help="show local runtime, locale registry, and parser availability")
    doctor.add_argument("--json", action="store_true", help="print diagnostics as JSON")
    doctor.set_defaults(func=cmd_doctor)

    validate = sub.add_parser("validate", help="validate a skill package or recursively discover nested Agent Skills")
    validate.add_argument("package")
    validate.add_argument("--recursive", action="store_true", help="discover nested SKILL.md packages beneath PACKAGE (bounded; does not follow directory symlinks or junctions)")
    validate.add_argument("--json", action="store_true", help="print findings as JSON; recursive mode emits a versioned batch report")
    validate.add_argument(
        "--fail-on", choices=["info", "low", "medium", "high", "critical"], default="high",
        help="minimum finding severity that returns exit status 1 (default: high)",
    )
    validate.add_argument(
        "--scan-secrets", action="store_true",
        help="also report common credential indicators from readable UTF-8 resources (heuristic; values omitted)",
    )
    validate.set_defaults(func=cmd_validate)

    history_check = sub.add_parser("history-check", help="check the local APSW history database integrity")
    history_check.add_argument("--database", help="SQLite history path (default: ~/.skilltether/history.sqlite3)")
    history_check.add_argument("--json", action="store_true", help="print machine-readable diagnostics")
    history_check.set_defaults(func=cmd_history_check)

    history_backup = sub.add_parser("history-backup", help="create a private, consistent SQLite history backup")
    history_backup.add_argument("--database", help="source history path (default: ~/.skilltether/history.sqlite3)")
    history_backup.add_argument("--out", required=True, help="new backup file; existing files are never overwritten")
    history_backup.set_defaults(func=cmd_history_backup)

    scan_secrets = sub.add_parser(
        "scan-secrets", help="scan readable UTF-8 package resources for common credential indicators",
    )
    scan_secrets.add_argument("package")
    scan_secrets.add_argument("--json", action="store_true", help="print redacted findings as JSON")
    scan_secrets.set_defaults(func=cmd_scan_secrets)

    init_manifest = sub.add_parser("init-manifest", help="suggest invariant candidates for human review")
    init_manifest.add_argument("source")
    init_manifest.add_argument("--out", required=True)
    init_manifest.add_argument("--source-locale", required=True)
    init_manifest.add_argument("--target-locale")
    init_manifest.set_defaults(func=cmd_init_manifest)

    compare = sub.add_parser("compare", help="compare source and localized package")
    compare.add_argument("source")
    compare.add_argument("target")
    compare.add_argument("--invariants", help="human-reviewed YAML invariant manifest")
    compare.add_argument("--target-locale")
    compare.add_argument("--policy", help="protected-token policy YAML")
    compare.add_argument("--out", required=True, help="JSON report path")
    compare.add_argument("--markdown", help="optional Markdown report path")
    compare.add_argument("--signing-key", help="optional private HMAC key; seals the JSON report")
    compare.add_argument("--semantic-model", help="optional local multilingual NLI model directory; requires skilltether[semantic-ml]")
    compare.add_argument(
        "--fail-on-review", action="store_true",
        help="return exit code 1 when semantic findings require human review or meaning is unknown",
    )
    compare.set_defaults(func=cmd_compare)

    translate = sub.add_parser("translate", help="create a separate candidate package and comparison report")
    translate.add_argument("source")
    translate.add_argument("output", help="new candidate directory, with the same basename as the skill root")
    translate.add_argument("--source-locale", required=True)
    translate.add_argument("--target-locale", required=True)
    translate.add_argument("--adapter", choices=["identity", "http-json"], default="identity")
    translate.add_argument("--endpoint", help="provider-neutral JSON translation endpoint")
    translate.add_argument("--allow-remote", action="store_true", help="explicit consent to transmit eligible prose")
    translate.add_argument(
        "--scan-secrets", action="store_true",
        help="scan the source locally and stop before translation if credential indicators are found or the scan is incomplete",
    )
    translate.add_argument("--invariants")
    translate.add_argument("--policy")
    translate.add_argument("--report")
    translate.add_argument("--signing-key", help="optional private HMAC key; seals the JSON report")
    translate.add_argument("--history-db", help="optional local SQLite path (default: ~/.skilltether/history.sqlite3)")
    translate.add_argument("--semantic-model", help="optional local multilingual NLI model directory; requires skilltether[semantic-ml]")
    translate.add_argument(
        "--fail-on-review", action="store_true",
        help="return exit code 1 when the generated report requires human review or meaning is unknown",
    )
    translate.set_defaults(func=cmd_translate)

    verify_report = sub.add_parser(
        "verify-report", help="verify the HMAC integrity seal on a signed JSON report",
    )
    verify_report.add_argument("report")
    verify_report.add_argument("--signing-key", required=True, help="private HMAC key used to seal the report")
    verify_report.set_defaults(func=cmd_verify_report)

    review = sub.add_parser("review", help="record a human disposition for a report finding")
    review.add_argument("report")
    review.add_argument("finding_id")
    review.add_argument("--disposition", choices=["approved", "rejected", "deferred"], required=True)
    review.add_argument("--reviewer", required=True)
    review.add_argument("--note", required=True, help="non-empty rationale; obvious credential material is rejected")
    review.add_argument("--signing-key", help="key required to verify/re-sign a sealed report")
    review.set_defaults(func=cmd_review)

    approve = sub.add_parser("approve", help="copy a reviewed candidate to a new approved output directory")
    approve.add_argument("source")
    approve.add_argument("target")
    approve.add_argument("--report", required=True)
    approve.add_argument("--output", required=True)
    approve.add_argument("--invariants", help="same invariant manifest used for comparison")
    approve.add_argument("--policy", help="same protected-token policy used for comparison")
    approve.add_argument("--signing-key", help="verify HMAC-sealed approval evidence; requires a signed report")
    approve.add_argument("--semantic-model", help="same local NLI model directory used when creating the report")
    approve.set_defaults(func=cmd_approve)
    return parser


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    try:
        return args.func(args)
    except (OSError, ValueError, ValidationError, yaml.YAMLError, RuntimeError) as exc:
        print(f"skilltether: error: {_terminal_safe(exc)}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
