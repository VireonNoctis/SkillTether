"""Versioned, strict data contracts used by the CLI and reports."""
from __future__ import annotations

import hashlib
import re
from datetime import datetime, timezone
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from .redaction import redact_sensitive_text
from .locale_tags import validate_bcp47_tag

Severity = Literal["info", "low", "medium", "high", "critical"]
Disposition = Literal["pending", "approved", "rejected", "deferred"]
AnalysisMethod = Literal["deterministic", "heuristic", "human_review", "unknown"]
Uncertainty = Literal["none", "low", "medium", "high", "unknown"]
InvariantCategory = Literal[
    "safety_constraint", "mandatory_condition", "negation", "numeric_limit",
    "precondition", "decision_rule", "other",
]
class StrictModel(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=False)

class FileFingerprint(StrictModel):
    path: str
    size_bytes: int = Field(ge=0)
    sha256: str = Field(pattern=r"^[a-f0-9]{64}$")
    encoding: str | None = None
    kind: str
    # Optional so existing in-memory callers that create fingerprints still parse.
    mode: int | None = Field(default=None, ge=0, le=0o7777)

class ProtectedToken(StrictModel):
    path: str
    category: str
    value: str
    line: int = Field(ge=1)
    # Column is additive/internal evidence for deterministic ordering of spans.
    column: int | None = Field(default=None, ge=0)

class Invariant(StrictModel):
    id: str = Field(pattern=r"^[A-Za-z0-9][A-Za-z0-9_.:-]{0,127}$")
    statement: str = Field(min_length=1)
    category: InvariantCategory = "other"
    severity: Literal["low", "medium", "high", "critical"] = "high"
    source_path: str = "SKILL.md"
    source_lines: tuple[int, int] | None = None
    source_text: str | None = None
    # Optional human-verified target anchor for multilingual context alignment.
    target_lines: tuple[int, int] | None = None
    target_text: str | None = None
    required_tokens: list[str] = Field(default_factory=list)
    forbidden_tokens: list[str] = Field(default_factory=list)
    expected_numbers: list[str] = Field(default_factory=list)
    negation_required: bool = False
    negation_markers: list[str] = Field(default_factory=list)
    mandatory_required: bool = False
    mandatory_markers: list[str] = Field(default_factory=list)
    reviewed: bool = False
    reviewer: str | None = None

    @model_validator(mode="after")
    def reviewed_invariant_has_reviewer(self) -> "Invariant":
        if self.reviewed and not (self.reviewer and self.reviewer.strip()):
            raise ValueError("reviewed=true requires a non-empty reviewer")
        if self.source_lines and (self.source_lines[0] < 1 or self.source_lines[1] < self.source_lines[0]):
            raise ValueError("source_lines must be a valid inclusive line range")
        if self.target_lines and (self.target_lines[0] < 1 or self.target_lines[1] < self.target_lines[0]):
            raise ValueError("target_lines must be a valid inclusive line range")
        if (self.target_lines is None) != (self.target_text is None):
            raise ValueError("target_lines and target_text must be supplied together")
        if self.target_text is not None and not self.target_text.strip():
            raise ValueError("target_text must not be blank")
        if self.target_lines is not None and not self.reviewed:
            raise ValueError("target context anchors require reviewed=true")
        return self

class ProtectedTokenMapping(StrictModel):
    """Explicitly reviewed one-to-one rename for a protected machine-facing token."""

    id: str = Field(pattern=r"^[A-Za-z0-9][A-Za-z0-9_.:-]{0,127}$")
    path: str = "SKILL.md"
    category: Literal[
        "code_block", "inline_code", "command_flag", "file_path", "windows_path",
        "environment_variable", "explicit_identifier", "url",
    ]
    source_token: str = Field(min_length=1, max_length=2048)
    target_token: str = Field(min_length=1, max_length=2048)
    rationale: str = Field(min_length=1, max_length=2000)
    reviewed: bool = False
    reviewer: str | None = Field(default=None, max_length=200)

    @model_validator(mode="after")
    def mapping_requires_distinct_tokens_and_review(self) -> "ProtectedTokenMapping":
        if self.source_token == self.target_token:
            raise ValueError("protected-token mappings must change the token value")
        if not self.path or self.path.startswith("/") or "\\" in self.path:
            raise ValueError("protected-token mapping path must be a package-relative POSIX path")
        if any(part in {"", ".", ".."} for part in self.path.split("/")):
            raise ValueError("protected-token mapping path must not contain empty, dot, or parent components")
        if not self.rationale.strip():
            raise ValueError("protected-token mapping rationale must not be blank")
        if self.reviewed and not (self.reviewer and self.reviewer.strip()):
            raise ValueError("reviewed protected-token mappings require a reviewer")
        if self.reviewer is not None and not self.reviewer.strip():
            raise ValueError("protected-token mapping reviewer must not be blank")
        return self


class InvariantManifest(StrictModel):
    manifest_version: Literal["1.0"] = "1.0"
    source_locale: str
    target_locale: str | None = None
    invariants: list[Invariant] = Field(default_factory=list)
    protected_token_mappings: list[ProtectedTokenMapping] = Field(default_factory=list)
    manifest_reviewer: str | None = None
    manifest_reviewed: bool = False

    @field_validator("source_locale", "target_locale")
    @classmethod
    def valid_bcp47_structure(cls, value: str | None) -> str | None:
        if value is not None:
            try:
                validate_bcp47_tag(value)
            except ValueError as exc:
                raise ValueError(f"{value!r} is not a well-formed BCP 47 language tag: {exc}") from None
        return value

    @model_validator(mode="after")
    def reviewed_manifest_has_reviewer(self) -> "InvariantManifest":
        if self.manifest_reviewed and not (self.manifest_reviewer and self.manifest_reviewer.strip()):
            raise ValueError("manifest_reviewed=true requires manifest_reviewer")
        duplicate_ids = [item.id for item in self.invariants]
        if len(duplicate_ids) != len(set(duplicate_ids)):
            raise ValueError("invariant IDs must be unique")
        mapping_ids = [item.id for item in self.protected_token_mappings]
        if len(mapping_ids) != len(set(mapping_ids)):
            raise ValueError("protected-token mapping IDs must be unique")
        mapping_keys = [
            (item.path, item.category, item.source_token)
            for item in self.protected_token_mappings
        ]
        if len(mapping_keys) != len(set(mapping_keys)):
            raise ValueError("protected-token source mappings must be unique per path and category")
        return self

class ReviewEvent(StrictModel):
    """One attributable review action; history is auditable but not cryptographically signed."""

    recorded_at: str
    previous_disposition: Disposition
    disposition: Disposition
    reviewer: str = Field(min_length=1, max_length=200)
    note: str = Field(min_length=1, max_length=4000)

    @field_validator("recorded_at")
    @classmethod
    def timestamp_is_timezone_aware(cls, value: str) -> str:
        try:
            parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
        except ValueError as exc:
            raise ValueError("recorded_at must be an ISO-8601 timestamp") from exc
        if parsed.tzinfo is None or parsed.utcoffset() is None:
            raise ValueError("recorded_at must include a timezone")
        return value

    @field_validator("reviewer", "note")
    @classmethod
    def required_review_text_is_not_blank(cls, value: str) -> str:
        normalized = value.strip()
        if not normalized:
            raise ValueError("reviewer and review note must not be blank")
        return normalized

class Finding(StrictModel):
    id: str
    code: str
    severity: Severity
    category: str
    message: str
    rationale: str
    path: str | None = None
    source_line: int | None = Field(default=None, ge=1)
    target_line: int | None = Field(default=None, ge=1)
    original_context: str | None = None
    target_context: str | None = None
    proposed_change: str | None = None
    requires_review: bool = False
    disposition: Disposition = "pending"
    reviewer: str | None = None
    review_note: str | None = None
    # Optional additive fields keep earlier 1.0 JSON reports readable.
    rule_id: str | None = None
    analysis_method: AnalysisMethod = "unknown"
    uncertainty: Uncertainty = "unknown"
    severity_rationale: str = ""
    review_history: list[ReviewEvent] = Field(default_factory=list)

class ComparisonReport(StrictModel):
    report_version: Literal["1.0"] = "1.0"
    tool_version: str
    generated_at: str
    source_locale: str | None = None
    target_locale: str | None = None
    translation_provider: str | None = None
    invariant_manifest_fingerprint: str | None = Field(default=None, pattern=r"^[a-f0-9]{64}$")
    semantic_model_fingerprint: str | None = Field(default=None, pattern=r"^[a-f0-9]{64}$")
    protected_policy_fingerprint: str = Field(pattern=r"^[a-f0-9]{64}$")
    source_fingerprint: str = Field(pattern=r"^[a-f0-9]{64}$")
    target_fingerprint: str = Field(pattern=r"^[a-f0-9]{64}$")
    source_files: dict[str, str]
    target_files: dict[str, str]
    structural_status: Literal["pass", "fail", "unsupported", "error"]
    semantic_status: Literal["no_issue_detected", "review_recommended", "unknown"]
    limitations: list[str] = Field(default_factory=list)
    findings: list[Finding] = Field(default_factory=list)
    integrity_algorithm: Literal["hmac-sha256"] | None = None
    integrity_signature: str | None = Field(default=None, pattern=r"^[a-f0-9]{64}$")

    @model_validator(mode="after")
    def integrity_fields_are_paired(self) -> "ComparisonReport":
        if (self.integrity_algorithm is None) != (self.integrity_signature is None):
            raise ValueError("integrity_algorithm and integrity_signature must be supplied together")
        return self

    @field_validator("generated_at")
    @classmethod
    def generated_timestamp_is_timezone_aware(cls, value: str) -> str:
        try:
            parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
        except ValueError as exc:
            raise ValueError("generated_at must be an ISO-8601 timestamp") from exc
        if parsed.tzinfo is None or parsed.utcoffset() is None:
            raise ValueError("generated_at must include a timezone")
        return value

    @field_validator("source_locale", "target_locale")
    @classmethod
    def report_locale_has_bcp47_structure(cls, value: str | None) -> str | None:
        if value is not None:
            try:
                validate_bcp47_tag(value)
            except ValueError as exc:
                raise ValueError(f"{value!r} is not a well-formed BCP 47 language tag: {exc}") from None
        return value

    @field_validator("source_files", "target_files")
    @classmethod
    def report_file_hashes_are_sha256(cls, value: dict[str, str]) -> dict[str, str]:
        for path, digest in value.items():
            if not path or not re.fullmatch(r"[a-f0-9]{64}", digest):
                raise ValueError("file map entries require a non-empty path and a lowercase SHA-256 digest")
        return value

    @classmethod
    def create(cls, **kwargs) -> "ComparisonReport":
        kwargs.setdefault("generated_at", datetime.now(timezone.utc).isoformat())
        return cls(**kwargs)


class ValidationDiscoveryIssue(StrictModel):
    """Location-only diagnostic from bounded multi-package discovery."""

    code: str = Field(min_length=1, max_length=100)
    path: str = Field(min_length=1, max_length=1024)
    message: str = Field(min_length=1, max_length=1000)


class ValidationDiscoveryStatus(StrictModel):
    complete: bool
    directories_scanned: int = Field(ge=0)
    issues: list[ValidationDiscoveryIssue] = Field(default_factory=list)


class ValidationPackageResult(StrictModel):
    path: str = Field(min_length=1, max_length=1024)
    status: Literal["pass", "fail", "error"]
    findings: list[Finding] = Field(default_factory=list)
    error: str | None = Field(default=None, max_length=1000)

    @model_validator(mode="after")
    def error_state_is_explicit(self) -> "ValidationPackageResult":
        if self.status == "error" and not (self.error and self.error.strip()):
            raise ValueError("an error package result requires a non-empty error description")
        if self.status != "error" and self.error is not None:
            raise ValueError("only an error package result may include an error description")
        return self


class ValidationBatchSummary(StrictModel):
    packages_discovered: int = Field(ge=0)
    packages_validated: int = Field(ge=0)
    passed: int = Field(ge=0)
    failed: int = Field(ge=0)
    errors: int = Field(ge=0)
    findings: int = Field(ge=0)
    exit_code: Literal[0, 1, 2]

    @model_validator(mode="after")
    def package_counts_are_consistent(self) -> "ValidationBatchSummary":
        if self.packages_validated != self.passed + self.failed:
            raise ValueError("packages_validated must equal passed plus failed")
        if self.packages_discovered != self.packages_validated + self.errors:
            raise ValueError("packages_discovered must equal validated plus errors")
        if self.errors and self.exit_code != 2:
            raise ValueError("package errors require exit_code 2")
        if self.exit_code == 0 and self.failed:
            raise ValueError("failed packages require a non-zero exit code")
        if self.exit_code == 1 and (self.errors or not self.failed):
            raise ValueError("exit_code 1 requires failed packages and no package errors")
        return self


class ValidationBatchReport(StrictModel):
    """Versioned JSON result for recursive package validation."""

    report_version: Literal["1.0"] = "1.0"
    root: Literal["."] = "."
    discovery: ValidationDiscoveryStatus
    packages: list[ValidationPackageResult] = Field(default_factory=list)
    summary: ValidationBatchSummary

    @model_validator(mode="after")
    def report_counts_match_packages(self) -> "ValidationBatchReport":
        if self.summary.packages_discovered != len(self.packages):
            raise ValueError("summary package count must match the package result list")
        if self.summary.findings != sum(len(item.findings) for item in self.packages):
            raise ValueError("summary finding count must match package findings")

        package_counts = {
            status: sum(item.status == status for item in self.packages)
            for status in ("pass", "fail", "error")
        }
        if self.summary.passed != package_counts["pass"]:
            raise ValueError("summary passed count must match package statuses")
        if self.summary.failed != package_counts["fail"]:
            raise ValueError("summary failed count must match package statuses")
        if self.summary.errors != package_counts["error"]:
            raise ValueError("summary error count must match package statuses")

        expected_exit_code = (
            2
            if not self.discovery.complete or self.summary.errors or not self.packages
            else 1
            if self.summary.failed
            else 0
        )
        if self.summary.exit_code != expected_exit_code:
            raise ValueError("summary exit code must match package results and discovery completeness")
        return self

_HEURISTIC_CODES = {
    "CONTENT_OMITTED", "CONTENT_ADDED", "LINE_CHANGED",
    "INVARIANT_TARGET_CONTEXT_UNCERTAIN", "INVARIANT_NEGATION_UNCERTAIN",
    "INVARIANT_MODALITY_UNCERTAIN", "INVARIANT_FORBIDDEN_TOKEN_CONTEXT_UNCERTAIN",
    "INVARIANT_TARGET_CONTEXT_POSITIONAL",
}
_HUMAN_REVIEW_CODES = {
    "CRITICAL_INVARIANT_REVIEW_REQUIRED", "INVARIANT_MANIFEST_MISSING",
    "INVARIANT_MANIFEST_UNREVIEWED", "INVARIANT_NOT_HUMAN_REVIEWED",
}
_SEVERITY_RATIONALE = {
    "critical": "Could alter a safety constraint, machine-facing behavior, or an approval prerequisite; fail closed pending explicit review.",
    "high": "May break package integrity or change required operational content; focused review is warranted.",
    "medium": "May introduce unintended operational detail or compatibility risk; confirm the change is intentional.",
    "low": "Indicates a possible format or client-compatibility issue without evidence of direct breakage.",
    "info": "Records a difference as evidence; the rule does not by itself establish semantic harm.",
}

def new_finding(
    code: str, severity: Severity, category: str, message: str, rationale: str,
    *, path: str | None = None, source_line: int | None = None,
    target_line: int | None = None, original_context: str | None = None,
    target_context: str | None = None, proposed_change: str | None = None,
    requires_review: bool = False, rule_id: str | None = None,
    analysis_method: AnalysisMethod | None = None, uncertainty: Uncertainty | None = None,
    severity_rationale: str | None = None,
) -> Finding:
    """Create a stable finding with explicit rule provenance and redacted evidence."""
    # Redact before deriving the stable ID as well as before exposing evidence in a
    # report. The patterns are high-confidence guardrails, not a complete secret scan.
    path = redact_sensitive_text(path) if path is not None else None
    message = redact_sensitive_text(message)
    rationale = redact_sensitive_text(rationale)
    original_context = redact_sensitive_text(original_context) if original_context is not None else None
    target_context = redact_sensitive_text(target_context) if target_context is not None else None
    proposed_change = redact_sensitive_text(proposed_change) if proposed_change is not None else None
    severity_rationale = redact_sensitive_text(severity_rationale) if severity_rationale is not None else None
    rule_id = redact_sensitive_text(rule_id) if rule_id is not None else None
    identity = "\\0".join(
        [code, path or "", str(source_line or ""), str(target_line or ""),
         message, original_context or "", target_context or ""]
    )
    suffix = hashlib.sha256(identity.encode("utf-8")).hexdigest()[:12]
    if analysis_method is None:
        analysis_method = (
            "human_review" if code in _HUMAN_REVIEW_CODES
            else "heuristic" if code in _HEURISTIC_CODES
            else "deterministic"
        )
    if uncertainty is None:
        uncertainty = {
            "deterministic": "none",
            "heuristic": "high",
            "human_review": "unknown",
            "unknown": "unknown",
        }[analysis_method]
    return Finding(
        id=f"{code.lower()}-{suffix}", code=code, severity=severity,
        category=category, message=message, rationale=rationale,
        path=path, source_line=source_line, target_line=target_line,
        original_context=original_context, target_context=target_context,
        proposed_change=proposed_change, requires_review=requires_review,
        rule_id=rule_id or code, analysis_method=analysis_method,
        uncertainty=uncertainty,
        severity_rationale=severity_rationale or _SEVERITY_RATIONALE[severity],
    )
