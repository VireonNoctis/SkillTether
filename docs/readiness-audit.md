# Requirements-to-code readiness audit

**Original audit date:** 2026-10-30  
**Original scope:** implementation and regression fixtures on `feat/multilingual-reviewer-and-markdown-hardening` at code/test head `bf2698d72d70e311b95d5fb948b64ed9ddc73464` (2026-10-30).
**Latest scope update (2026-11-27):** this audit now covers PR #7 branch `fix/frontmatter-edge-cases-20261103`, current code/test head `7208dc6079972fa3636cc9f35468b97d2024fe36`, including the repaired locale/token-mapping/manifest compatibility regressions, local `doctor` diagnostics, configurable validation exit thresholds, registry-backed locale validation, reviewed token mappings, and updated documentation. The documentation-only branch head is `22775ff214b92e07ee65a4b434d2e51f644a3752`.  
**Current continuation (2026-11-30):** recursive discovery and the versioned batch-report work formerly tracked in PR #9 have been fast-forwarded into PR #8 on `feat/local-secret-audit-20261127`; PR #9 is closed and its commits are in this branch. The current PR #8 head `1e89f776d6d7423441321bd9808f144c0836b8a4` passed all seven CI jobs in [run #1037](https://github.com/VireonNoctis/SkillTether/actions/runs/46392566108), including Python 3.13/3.14 on Ubuntu, macOS, and Windows plus pinned reference conformance. The run includes Windows junction-root/resource handling, fail-closed secret scanning, and the late-junction approval-staging regression.  
**Normative reference:** [official Agent Skills specification](https://agentskills.io/specification), checked on the audit date; [RFC 5646 / BCP 47](https://www.rfc-editor.org/rfc/rfc5646).

This is a traceability audit, not a semantic-safety certification. “Implemented” means the behavior exists and has regression coverage; it does not mean all possible inputs or operating systems are proven safe. “Partial” identifies heuristic, client-dependent, or deliberately bounded support.

## Status key

- **Implemented / tested:** behavior is present with focused regression evidence.
- **Partial:** supported only for a defined subset, or dependent on heuristics/human review.
- **Deferred / not claimed:** intentionally absent or not supported by evidence yet.
- **Fixed in this audit:** concrete reliability issue corrected here; current-head CI must pass before treating the correction as release-verified.

## Requirements traceability

| Requirement | Implementation evidence | Test/evaluation evidence | Status and remaining limit |
|---|---|---|---|
| Treat a skill as a directory/package, not a single string | `src/skilltether/analysis.py:inspect_package`, `_is_directory_junction`, `normalize_package_root`; `translation.py:translate_package`, `cli.py:cmd_approve` | `tests/test_copy_race.py`, `tests/test_root_symlink.py`, `tests/test_safeio.py`, `tests/test_junction_safety.py`, package fingerprint tests in `tests/test_core.py` | **Implemented / tested; PR #8 head CI verified.** Inventory is bounded, source/candidate/output are kept separate, and Windows junction roots/descendants are rejected rather than traversed. Approval staging re-inspects copied content and rejects late high/critical findings before publication. OS/filesystem race behavior remains platform-dependent. |
| Reject Windows directory junctions as package roots/resources | `analysis.py:_is_directory_junction`, `normalize_package_root`, `inspect_package`; CLI secret-scan blocker | `tests/test_junction_safety.py`: package-root rejection, nested subtree omission, translation preflight, secret-scan incompleteness, and late approval-stage injection | **Implemented / tested; CI verified on PR #8 head.** Root junctions are rejected before resolution; nested junctions produce critical `JUNCTION_NOT_ALLOWED` findings and are removed from traversal. Secret scans return incomplete status 2. Staged approval export rejects a junction introduced after freshness checks. |
| Reject late unsafe package changes during approval staging | `cli.py:_fingerprint_approved_staging`, `cmd_approve` | `tests/test_junction_safety.py:test_approval_rejects_junction_added_during_staging_before_publish`; existing copy-race and approval fingerprint tests | **Implemented / tested; CI verified on PR #8 head.** The staged package is re-inspected and any high/critical finding blocks `os.replace`; the late-junction regression proves the approved destination remains absent. |
| Discover and validate a collection of skills | `discovery.py:discover_skill_packages`, `cli.py:_validate_recursive`, `models.py:ValidationBatchReport` | `tests/test_discovery.py`: stable order, root/package boundary, symlink/junction refusal, unreadable and changing entries, depth/package/directory limits, no-package path, source immutability, JSON schema, severity gates, and secret-scan behavior | **Implemented / tested; consolidated into PR #8.** Discovery is capped at 12 levels / 10,000 directories / 1,000 packages, never follows directory symlinks or Windows junctions, and emits package-relative batch results. Incomplete traversal returns exit 2. Batch report invariants ensure that status counts and exit codes agree with package results and discovery completeness. The pre-junction code passed the full cross-platform matrix. |
| Validate expected text encodings | `analysis.py:inspect_package` | `test_non_utf8_expected_text_resources_are_reported`; `test_binary_asset_is_not_misclassified_as_invalid_text` | **Implemented / tested.** Known text/script suffixes that are not UTF-8 produce findings; other binary assets remain fingerprinted as binary. Suffix classification is conventional rather than content-type proof. |
| Validate required `SKILL.md` frontmatter and Agent Skills name rules | `analysis.py:_frontmatter`, `validate_skill_markdown`; `docs/spec-compatibility.md` | `tests/test_core.py`: malformed/duplicate YAML, missing fields, wrong types, optional fields and unknown fields | **Implemented / tested** for documented fields and name/directory identity. Compare periodically with the normative spec and reference validator. |
| Preserve optional-field compatibility and unknown extensions | `analysis.py:validate_skill_markdown` | valid optional-field and unknown-field tests in `tests/test_core.py`; `tests/fixtures/valid-optional-skill/SKILL.md` | **Implemented / tested.** Unknown fields warn rather than block; client-specific meanings are not inferred. The optional metadata fixture is checked against both SkillTether and the pinned reference CLI in CI. |
| Check local links, fragments, images, and conventional resource references | `analysis.py:validate_local_links`, `validate_referenced_resources` | broken-link and missing-resource tests in `tests/test_core.py` | **Partial.** External URLs are not fetched; Markdown heading slug recognition is heuristic. This audit adds table parsing, percent-decoded fragments, malformed-URL findings, and bounded snapshot reuse. |
| Parse Markdown while preserving content structure | `markdown_support.py:create_markdown_parser`, `translation.py:translate_markdown`, `_markdown_structure_signature`; `compare.py` line diff | `tests/test_markdown_support.py`, `tests/test_core.py`: GFM alerts, tables, task lists, strikethrough, footnotes, definition lists, placeholders, HTML blocks and injected-structure regressions | **Partial but expanded.** Shared parser covers CommonMark plus a GFM-like/Pandoc subset (tables, strikethrough, task lists, alerts, footnotes and definition lists); lexical masking plus parser-visible structure comparison is not a complete CommonMark/MDX AST transformer. Extension-specific syntax still needs review. |
| Detect common cross-platform package path hazards | `analysis.py:path_portability_issue`, `path_portability_key`, `inspect_package` | `tests/test_path_portability.py` on Windows/macOS/Linux | **Implemented for the documented subset.** Detects Windows-invalid component characters/device names/trailing dot or space, and collisions under Unicode NFC plus case-folding. Filesystems have additional and configuration-dependent rules; this check is not a full filesystem emulator. |
| Detect unsupported MDX constructs rather than translate as prose | `markdown_support.py:mdx_syntax_locations`, `analysis.py:inspect_package` | `tests/test_markdown_support.py`: module imports, JSX, embedded expressions, and fenced-code negative cases | **Partial / fail-closed for obvious forms.** Common MDX imports/exports, uppercase JSX tags, and embedded JavaScript expressions outside fenced/indented examples create high-severity findings. This is a conservative detector, not a full MDX parser; it does not execute JavaScript. |
| Preserve scripts, assets, relative paths, and permissions | `analysis.py:inspect_package`, `compare.py` | `tests/test_copy_race.py`, asset/mode tests in `tests/test_core.py` | **Implemented / tested** for inventory, hashes, modes, path integrity, and non-execution. Static parser coverage is limited to selected formats; shell/JS/PowerShell semantics are not fully parsed. |
| Protect commands, identifiers, paths, URLs, environment variables, and code | `analysis.py:extract_protected_tokens`, `translation.py:_mask_protected_spans`, `config/protected-tokens.yaml`, `compare.py` | token mutation, overlap, placeholder collision, token order and mapping tests | **Partial.** Detection depends on built-in/configured patterns; unrecognized operational literals may be missed. Explicit reviewer-approved one-to-one token mappings are supported by path/category and exact occurrence counts; they do not generate or approve renames automatically. Stale or incomplete mappings fail closed.
| Compare text, omitted/added sections, and protected token differences | `compare.py:compare_packages` | `tests/test_core.py`, `tests/test_token_order.py` | **Implemented / tested** for line-level/token-level changes under resource budgets. “Added/omitted” findings are textual alignment evidence, not reliable classification of newly introduced imperatives. |
| Draft invariant suggestions | `cli.py:_suggest_invariants`, `invariant_language.py:PROFILES` | `tests/fixtures/invariant-suggestion-corpus.json`, `tests/fixtures/invariant-suggestion-multilingual.json`, `tests/test_multilingual_invariants.py`, existing English corpus test | **Partial.** Conservative explicit cue profiles cover English, French, Spanish, German, Portuguese, Italian, Arabic, Hindi, Russian, Japanese, and Chinese. The curated multilingual corpus has 55 labelled positive candidates and asserts TP=55, FP=0, FN=0, with exact-match precision/recall measured by each language and by four rule families (negation, numeric limit, precondition, mandatory condition). Each group is perfect on these authored examples only; this is not a representative benchmark across dialects, scripts, or production documents. The English and multilingual corpora also include descriptive-number/date/code-example exclusions. Unknown source languages receive no guessed suggestions. Drafts remain unreviewed. |
| Maintain human-reviewed invariants for negation, modality, thresholds, prerequisites, and decision rules | `models.py:Invariant`, `compare.py` invariant checks, `reviewing.py`, `invariant_language.py` | `tests/test_multilingual_invariants.py`, `tests/test_multilingual_context.py`, `tests/test_invariant_source_refs.py`, `tests/test_core.py`, `tests/test_review_audit.py` | **Partial by design.** Source-language candidate cues are heuristic and locale profiles are deliberately finite. Target context uses Unicode-normalized, stopword-filtered word overlap and a preserved-line-position fallback; optional reviewed target_lines/target_text anchors support exact cross-script evidence location, but do not establish semantic alignment. Numeric decimal digits are normalized across scripts with exact literal boundaries; number words, unit conversion, and locale separators are not inferred. Marker checks remain lexical; locale grammar and manifest quality require human review. None of these checks establish semantic equivalence. |
| Keep structural status separate from semantic-review status | `models.py:ComparisonReport`, `compare.py`, CLI output and approval gate | comparison/review audit tests | **Implemented / tested.** The semantic status is a workflow signal, not a confidence-calibrated semantic score. |
| Provider adapters behind a narrow interface; no provider enabled by default | `translation.py:TranslationAdapter`, `IdentityAdapter`, `HttpJsonAdapter`; `cli.py:cmd_translate` | HTTP adapter, no-network preflight, timeout, redirect and budget tests | **Implemented / tested** for the identity adapter and generic JSON bridge. There is no bundled vendor SDK or automatic provider discovery. |
| Do not send private package text without explicit opt-in; bound provider I/O | `cli.py`, `translation.py:HttpJsonAdapter`, whole-package preflight and shared adapter output validation | `tests/test_translation_budget.py`, provider failure and injection tests | **Implemented / tested** for configured adapters and declared budgets. Provider retention/data handling remains the user's responsibility; transport-level timeouts do not guarantee remote deletion. |
| Reject malformed/injected provider output and avoid partial candidates | `translation.py:translate_markdown`, parser signature, response validator, staging and final replace | line injection, structure injection, control characters, size caps, provider failure tests | **Implemented / tested** for covered checks. Parsing and output checks reduce structural drift but cannot detect every meaningful rewrite. |
| Validate source/target locale tags consistently | `locale_tags.py`, CLI, Pydantic validators, and SQLite history | `tests/test_locale_tags.py`, `tests/test_history.py` | **Implemented / tested against a pinned snapshot.** BCP 47 syntax and subtag membership are checked against the bundled `iana-bcp47` registry data dated 2026-09-17. Validation preserves supplied spelling; canonicalization is an explicit helper, not automatic. The bundled snapshot is not live IANA validation.
| Produce versioned reports, require auditable approval, protect reports optionally with HMAC | `models.py`, `report.py`, `reviewing.py`, `signing.py`, `cli.py` | `tests/test_review_audit.py`, `tests/test_signing.py` | **Implemented / tested.** HMAC is a symmetric integrity seal, not reviewer identity or non-repudiation. |
| Redact reports and surface credential indicators before remote use | `redaction.py`, `secret_scan.py`, `cli.py`, `analysis.py`, `history.py` | `tests/test_secret_scan.py`, `tests/test_cli_boundaries.py`, redaction/history/safe-I/O tests | **Partial / heuristic.** Local `scan-secrets` detects selected provider tokens, key headers, auth headers, URL credentials, cloud key IDs, and suspicious named assignments in readable UTF-8 resources. Findings omit matched values. Unknown formats, high-entropy values, binary/unsupported encodings, and active-status validation remain unsupported. |
| Exercise deterministic and heuristic checks with negative cases | `tests/fixtures/invariant-suggestion-corpus.json`, `tests/`, Hypothesis and JSON Schema dependencies, `.github/workflows/ci.yml` | A human-labeled English corpus asserts expected invariant candidates and difficult exclusions; CI also runs schema/policy checks and bundled fixture validation | **Partial.** The curated corpus is small and is an exact-match regression fixture, not a representative benchmark. Precision/recall by rule family and multilingual evaluation remain future work. CI enforces an 80% aggregate coverage floor on Linux; per-module floors are not enforced. |
| Compare base-format metadata with the official reference CLI | Separate Ubuntu CI job installs pinned `skills-ref@v0.0.1` | Valid and deliberately invalid fixture exit-status checks | **Compatibility smoke test only.** Upstream documents `skills-ref` as a demonstration/reference tool, not production software; the result is version-pinned evidence, not a runtime dependency or sole authority. |
| Offline reviewer workbench | `reviewer/index.html`, `docs/reviewer-workbench.md` | `tests/test_reviewer_workbench.py`, `tests/test_review_audit.py` | **Implemented as a minimal local-only workbench.** Unsigned JSON reports can be inspected, filtered, reviewed with append-only timestamped events, and exported. Untrusted content is rendered as text; there are no network or browser-storage calls. Signed reports remain read-only. This is not a Svelte application, does not verify HMAC, does not authenticate reviewer identity, and does not replace CLI schema/fingerprint/approval checks. |
| Protected-token rename mapping | `models.py:ProtectedTokenMapping`, `compare.py`, reviewed manifest workflow | protected-token mapping and approval regressions in `tests/test_core.py` and `tests/test_review_audit.py` | **Implemented / tested for explicit mappings.** A reviewer can approve a one-to-one source/target token mapping scoped to package path and token category; stale, incomplete, unreviewed, and conflicting mappings fail closed. Automatic mapping suggestions and automatic approval remain deferred. |

## Findings fixed during the audit

1. **Unbounded link-target reopen:** fragment validation uses the bounded inventory snapshot or a bounded, non-following fallback.
2. **Malformed URL exception:** malformed URL syntax yields a `LOCAL_LINK_URL_INVALID` finding instead of crashing inspection.
3. **Markdown table links:** local-link validation enables table parsing so links in table cells are checked.
4. **Percent-encoded fragments:** URL fragments are decoded before comparison with detected IDs/headings.
5. **Invariant manifest output path:** `init-manifest` refuses destinations inside the source package and existing destinations; it stages YAML beside the output before atomic create-only publication.
6. **Approval/translation output paths:** final-component symlinks are rejected for approval and translation candidate destinations, including broken symlinks.
7. **Coverage visibility and gate:** CI prints line/branch coverage on three operating systems and fails below the 80% aggregate floor on Linux only.
8. **Invariant suggestion scope:** suggestions skip fenced, indented, and recognized HTML `<pre>/<code>` examples; headings, table rows, descriptive numeric facts without action/limit cues, and candidate lines over 1,200 characters are excluded. Suggestions are still unreviewed heuristics.
9. **Invalid text encoding:** expected text/script resources with invalid UTF-8 produce findings; arbitrary binary assets are not misclassified as malformed text.
10. **Windows byte preservation:** raw package/file reads and signing-key reads use binary mode so CRLF and Ctrl-Z bytes do not corrupt hashes, aggregate-budget accounting, or HMAC key length.
11. **History locale parity:** SQLite history uses the same bundled-registry BCP 47 validator as CLI/manifests/reports rather than a looser shape regex.
12. **Reference-validator check:** CI runs a separately pinned `skills-ref` valid/invalid fixture smoke test without adding it to SkillTether's runtime dependencies.
13. **Optional-field reference comparison:** CI checks a valid fixture with `license`, `compatibility`, `metadata`, and experimental `allowed-tools` against both SkillTether and the pinned reference CLI.
14. **Frontmatter key and compatibility edge cases:** explicit `compatibility: null` is rejected while omission remains valid; non-string top-level YAML keys receive a dedicated finding and cannot crash extension-field sorting.
15. **Invalid decoded Markdown link paths:** filesystem path resolution errors, including percent-decoded NUL characters, yield a deterministic `LOCAL_LINK_PATH_INVALID` finding rather than terminating inspection.
16. **Incomplete directory walk:** package inventory now supplies an `os.walk` error handler and aborts when a directory cannot be enumerated, preventing silent omission of unreadable subtrees from fingerprints and candidate staging.
17. **Collision-free Markdown heading anchors:** generated duplicate suffixes are checked against all anchors already allocated, including literal headings whose slug equals a generated suffix.
18. **Regional multilingual regression corpus:** a second document-like fixture covers six regional BCP 47 tags with separate per-region metrics and explicit negative examples; it is not presented as a dialect benchmark.
19. **Unicode skill-name conformance:** the ASCII-only pattern is replaced with the current specification's lowercase Unicode alphanumeric grammar; surrounding whitespace is trimmed and NFKC is used only for comparison, including a full-width compatibility-form fixture; source identifiers are not rewritten, and the fixture is checked against SkillTether and pinned `skills-ref`.
20. **Reference differential fixtures:** the CI corpus now checks maximum valid metadata boundaries, invalid name/compatibility boundaries, and an unknown-field fixture. Unknown fields are an intentional divergence: SkillTether warns and accepts while pinned `skills-ref@v0.0.1` rejects.
21. **Filesystem boundary regressions:** regular-file roots are rejected, in-package symlink directories are reported and not traversed, and package file-count limits fail closed.
22. **CLI privacy and locale boundaries:** registered but unsupported suggestion languages produce empty unreviewed manifests without guessing; unregistered BCP 47 subtags fail before output creation; HTTP translation without `--allow-remote` exits before requests or candidate/report/history publication.
23. **Unknown-extension differential:** a dedicated extension fixture asserts SkillTether's low-severity warning/accept policy and the pinned reference validator's rejection.
27. **Metadata scalar strictness differential:** the specification requires string metadata keys and values; SkillTether rejects numeric YAML scalars while the pinned reference checks only scalar-node shape and stringifies the scalar text. A dedicated fixture and CI assertion document the intentionally stricter behavior.
28. **UTF-8 BOM frontmatter:** validation accepts a BOM before the opening delimiter without mutating package bytes; translation and MDX detection preserve the header as opaque, manifest suggestions skip metadata, and malformed headers block suggestion generation. A companion CRLF fixture verifies newline bytes also remain intact.
29. **Regex policy scanner edge coverage:** direct tests exercise non-string, too-long, malformed, escaped, character-class, bounded-repeat, unbounded-repeat, nested-repeat, and repeated-alternation paths without claiming the heuristic proves arbitrary-regex safety.
30. **Signing-key failure cleanup:** CSPRNG errors occur before output creation; `fdopen` errors close the raw descriptor and remove the partial key path, with regression tests for both. Exclusive-create checks retain precedence for existing paths, even when randomness is unavailable.
24. **Approval report symlink boundary:** `approve` no longer resolves the report input before the bounded reader; a symlink alias is rejected instead of being followed.
25. **Absolute local Markdown targets:** `file://`, Windows drive-absolute/drive-relative, rooted, and UNC link targets are classified as review-required local filesystem references; regular HTTPS and mailto links retain their external-link behavior.
26. **CI queue hygiene:** the full matrix now runs on `main` pushes and pull requests, not on both events for every feature-branch commit; a per-PR concurrency group cancels superseded runs when a head advances.

Each item has or is receiving a regression fixture in the same pull request. These fixes count as release-verified only when CI passes on the resulting head.

## Additional approval-integrity fixes (2026-11-06)

- **Fresh evidence on export:** `cli.py:_require_fresh_approval_evidence` reruns `compare_packages` using the current source, target, manifest, and policy. It requires machine-generated report fields and findings to match the fresh comparison while retaining legitimate reviewer disposition/history changes. Regression cases cover an unsigned report with a deleted finding and a correctly reviewed addition.
- **Filesystem identity race:** `analysis.py:inspect_package` reports `FILE_IDENTITY_CHANGED` if a package entry is replaced between enumeration and opening; `compare.py` treats the finding as structural failure. The regression swaps the opened descriptor to a distinct file identity and skips only on filesystems without stable distinct identifiers.
- **Structural status completeness:** `compare.py:FATAL_STRUCTURE_CODES` now treats non-string frontmatter keys, invalid optional license types, empty descriptions, invalid decoded local-link paths, and expected UTF-8 text-resource failures as structural blockers. A focused parameterized fixture verifies these cases produce `structural_status=fail`.
- **Trust boundary retained:** fresh comparison does not authenticate reviewers or make unsigned history tamper-evident. HMAC remains optional integrity protection; the workbench remains non-authoritative and CLI approval remains the final gate.

These additions are implemented on PR #7 and require a successful current-head CI run before being considered release-verified.

- **Human-curated target anchors:** invariant manifests can now pair `target_lines` with `target_text` to identify the exact localized excerpt. The comparator checks the excerpt against the candidate, reports stale anchors as deterministic critical findings, and approval blocks them even after a disposition is recorded. This improves reviewer evidence in cross-script translations; it does not perform semantic alignment or replace human review.

## Current PR #7 continuation (2026-11-06)

The following incremental capabilities now have implementation and focused regression coverage on the active hardening branch. They remain deliberately bounded and do not establish semantic equivalence.

- **AST-informed Markdown translation eligibility:** markdown_support.py:markdown_inline_line_numbers uses the shared Markdown parser's inline token source maps to identify body lines eligible for translation. The translator preserves frontmatter, non-inline blocks, code, and nested list/blockquote prefixes. Detected MDX-only syntax fails closed for Markdown resources. This is line-level AST gating plus lexical placeholder restoration, not a complete source-preserving CommonMark/MDX AST transform.
- **Optional parse-only script syntax checks:** `static_analysis.py:check_script_syntax` uses already-installed Bash/sh, Node.js JavaScript, TypeScript compiler AST parsing, or PowerShell parsers. Source is sent on stdin to fixed parser-only calls; `shell=False`, a minimal environment, an eight-second timeout, and a 16-file per-package budget bound the work. Windows batch files receive a conservative delimiter scan only and always remain partial. Missing parsers, syntax errors, timeouts, and exceeded budgets produce explicit findings. No package script is executed and no parser is downloaded.
- **Unicode decimal limits:** expected numeric literals normalize Unicode decimal digits (Nd) to ASCII before exact boundary matching. This recognizes decimal digits across several scripts while rejecting partial values such as 13, 3.5, 3,5, 3rd, and -3 when the expected token is the positive literal 3. Number words, unit conversions, and locale-specific punctuation equivalence are not inferred.
- **Cross-script anchored examples:** parameterized human-reviewed target excerpts cover Arabic, Hindi, Japanese, Chinese, and Russian text/digits. These fixtures validate evidence location and numeric literal matching; they do not rate translation fluency or semantic equivalence.

The current PR #7 continuation adds Arabic, Hindi, Russian, Japanese, and Chinese cue profiles with descriptive-number/date and fenced-code hard negatives. The resulting 55-example corpus is still deliberately small and hand-labelled; it is not a production benchmark.

These checks require the current PR-head matrix to pass before being treated as verified release evidence.

## Highest-priority remaining work

### P1 — Release correctness
- Keep the Linux/macOS/Windows suite and pinned reference-validator smoke job green; continue expanding branch coverage around filesystem error handling, CLI approval gates, and Markdown/parser edge cases.
- Expand the multilingual labelled corpus beyond the eleven current primary-language profiles. The 55-positive fixture reports exact-match metrics by language and rule family, but additional dialect, regional, script, and naturalistic skill examples are needed before estimating production precision/recall.
- Review approval/export behavior against adversarial source/target/manifest/report path changes; retain the existing symlink-race and fingerprint gates.

### P2 — Stronger evidence
- Add a representative real-world collection fixture and continue measuring recursive discovery cost on larger skill workspaces. Current bounds and synthetic tests establish behavior at the configured edges, not a benchmark of every filesystem or directory layout.
- Extend the pinned skills-ref v0.0.1 differential corpus as new normative edge cases appear. The current CI covers optional fields, Unicode and maximum-length name cases, description/compatibility limits, and the explicit unknown-extension policy divergence. Keep the reference tool CI-only and non-mandatory at runtime.
- Continue targeted branch coverage in the CLI and package analysis modules using the new root, symlink-directory, file-count, unknown-locale, and provider-consent cases. Re-check per-module branch coverage from the latest CI logs; an aggregate floor does not guarantee that every risky branch is exercised.
- CI now runs the suite on Ubuntu, macOS, and Windows with Python 3.13 and 3.14. Add future supported Python minor versions and test additional filesystem configurations before claiming broad platform coverage.
- Continue Markdown reference/link/slug edge cases and document supported dialects. The translator uses AST source maps to gate prose lines and refuses detected MDX-only syntax, but a complete source-preserving CommonMark/MDX AST transform remains unsupported.

### P3 — Deliberately not a release promise
- Full semantic-equivalence detection, automatic approval, complete shell/JavaScript/PowerShell/TypeScript semantic or runtime analysis, full Windows batch parsing, full MDX AST transformation, live IANA registry refresh, online URL reachability, automatic protected-token rename suggestions, and comprehensive secret scanning remain unsupported. The local credential-indicator scan is heuristic and can miss unrecognized formats, binary/unsupported-encoding content, and arbitrary high-entropy values. The bundled IANA snapshot and opt-in canonicalizer do not rewrite user-supplied locale tags. Explicit reviewer-approved token mappings are supported, but stale or incomplete mappings fail closed. Script checks remain parse-only or heuristic; package scripts are never executed.

## Historical baseline before the current PR #7 extension

- Verified code/test head: `bf2698d72d70e311b95d5fb948b64ed9ddc73464` (docs updated after this code/test head; no implementation changes are included in the documentation refresh).
- GitHub Actions matrix and reference-conformance run: [41030648870](https://github.com/VireonNoctis/SkillTether/actions/runs/41030648870), completed successfully on 2026-10-30.
- This baseline predates the current PR #7 changes, including its added regional corpus, Unicode boundaries, local-path checks, approval-report symlink guard, CLI tests, and CI concurrency changes. Those additions require a successful check on the final PR head before merge.
- Regression/property-based suite: **244 passed** on Ubuntu and macOS for Python 3.13 and 3.14; **239 passed, 5 skipped** on Windows for both Python versions. The five Windows skips are platform-specific filesystem/permission cases unavailable on that host.
- Measured aggregate coverage: **86% on Linux and Windows**; the matrix reports coverage for all OS/Python jobs.
- The pre-PR multilingual fixture asserted **30 true positives, zero false positives, and zero false negatives** across six languages, with exact-match metrics also asserted separately for four rule categories. This historical baseline describes the curated fixture available at that time only.
- JSON Schema syntax checks, protected-token policy loading, bundled valid-skill fixtures, and the pinned `skills-ref@v0.0.1` valid/optional/invalid reference-conformance smoke job all passed.
- CI enforces an 80% aggregate coverage floor on Linux only. Other jobs report coverage without a per-OS threshold; no per-module floors are enforced. Coverage is evidence of exercised code, not proof of correctness.

This snapshot records the passing code/test head; documentation-only commits after it require their own CI run before merge.
## Earlier PR #7 verification (2026-11-06; historical)

- **Verified code/test head:** `c3881bd9e27315e0fb5c8951714dac1414cc2ef4`.
- **CI:** [run 42180192914](https://github.com/VireonNoctis/SkillTether/actions/runs/42180192914) passed all seven jobs: Ubuntu/macOS/Windows with Python 3.13 and 3.14, plus pinned `skills-ref@v0.0.1` reference conformance.
- **Tests:** 375 passed on each Ubuntu combination; 374 passed and one filesystem-dependent skip on each macOS combination; 370 passed and five platform-specific skips on each Windows combination.
- **Coverage:** 89% on Ubuntu; 88% on macOS and Windows. Linux's aggregate 80% floor passed. No per-module minimum is claimed.
- **Repository health:** [run 42180192854](https://github.com/VireonNoctis/SkillTether/actions/runs/42180192854) passed.
- The curated multilingual source-cue corpus now has 55 positive examples across eleven primary-language profiles; its perfect fixture metrics are not production accuracy estimates.
- These results validate this PR head only; PR #7 remains open and must still be reviewed/merged before the default branch includes the changes.


## Latest PR #7 verification (2026-11-27)

- **Verified code/test head:** `7208dc6079972fa3636cc9f35468b97d2024fe36`; documentation/schema-description head `22775ff214b92e07ee65a4b434d2e51f644a3752`.
- **CI:** [run 45995090335](https://github.com/VireonNoctis/SkillTether/actions/runs/45995090335) passed all six Python 3.13/3.14 × Ubuntu/macOS/Windows jobs and pinned `skills-ref@v0.0.1` reference conformance. The later docs/schema-description head also passed [run 45995954987](https://github.com/VireonNoctis/SkillTether/actions/runs/45995954987).
- **Tests:** 396 passed on each Ubuntu job; 395 passed and one filesystem-dependent skip on each macOS job; 391 passed and five platform-specific skips on each Windows job.
- **Coverage:** 87% on Ubuntu and macOS; 86% on Windows. The Linux aggregate 80% floor passed. No per-module minimum is claimed.
- **Repository health:** [run 45995955018](https://github.com/VireonNoctis/SkillTether/actions/runs/45995955018) passed.
- The CI head includes the CLI diagnostics and threshold tests. These results validate structural and regression behavior only; they do not establish translation semantic equivalence.

## Acceptance gate

A release candidate should pass the current CI suite; include traceable tests for each newly implemented rule plus a hard negative; preserve source-package fingerprints; validate schemas and bundled fixtures; document coverage and cross-platform limits; and leave critical or ambiguous semantic changes for explicit human review. No single score should be presented as a “safe translation” certificate.

## Additional offline reviewer hardening (2026-11-07)

- **Validate review-history entries before rendering:** the browser workbench now checks each event's object shape, previous/current disposition, reviewer and note fields, bounded text lengths, and timezone-bearing parseable timestamp. It also verifies disposition-chain continuity, monotonic timestamps, and consistency between the final event and the finding's current reviewer/disposition before rendering.
- **Prevent ambiguous finding selection:** duplicate or blank finding IDs are rejected; optional text, line-number, and review-required fields receive type checks.
- **Bound browser rendering work:** the workbench rejects reports over 20 MiB, more than 5,000 findings, or more than 500 history events on a single finding. These are UI resource limits only; larger reports remain available to the CLI.
- **Preserve the trust boundary:** untrusted evidence remains inserted through DOM text nodes; no HTML interpretation, network request, or browser storage was introduced. Signed reports remain read-only and CLI verification/approval remains authoritative.
- Regression coverage: `tests/test_reviewer_workbench.py` checks the no-network/plain-text boundary, signed-report read-only behavior, event-shape validation, unique IDs, browser bounds, and an optional Node.js parse-only check with a malformed-script negative case. The browser script is not executed by this check; runtime browser testing remains separate.


## Recursive package discovery continuation (2026-11-30; consolidated into PR #8)

The feature branch feat/recursive-package-validation-20261130 adds the CLI command validate COLLECTION --recursive on top of the local credential-indicator scan branch.

- **Package-root rule:** if the requested root contains SKILL.md, validate only that package. Otherwise, search descendants in lexical order and stop descending at the first SKILL.md in each branch. A package's descendants remain resources of that package.
- **Deterministic bounds:** at most 12 directory levels, 10,000 directories, and 1,000 discovered packages. Directory symlinks and Windows junctions are not traversed. POSIX enumeration uses O_DIRECTORY | O_NOFOLLOW and an opened-directory identity check; the Windows fallback checks directory type and identity before and after enumeration.
- **Fail-closed discovery:** unreadable/changing directories, unresolved symlink targets, skipped directory junctions, and exhausted limits produce explicit relative-path issues. The report's discovery state is incomplete and the CLI returns 2. A completed scan with no package also returns 2. Finding-threshold failure returns 1; success returns 0.
- **Compatibility:** the original one-package validate --json findings array is unchanged. Recursive JSON emits a separate versioned batch report defined in schemas/validation-batch-report.schema.json; paths are relative to the requested root.
- **Regression evidence:** tests cover stable order, package boundaries, directory symlinks and junctions, filesystem errors and identity changes, depth/package/directory caps, empty collections, threshold behavior, optional secret-scan redaction/incompleteness, package-byte immutability, schema validation, fallback traversal, the original single-package JSON shape, and rejection of inconsistent batch status counts and exit codes.
- **Verified results:** latest code head `600db32075fce8b13cc135e96fefd6e89e023666` passed all seven jobs in run #1018, and final docs-inclusive PR head `8fda7a3c183b7b14b6a77020b8632c09ba24abc9` passed all seven jobs in [run #1019](https://github.com/VireonNoctis/SkillTether/actions/runs/46389670485). Ubuntu/macOS: 438 passed / 1 skipped per job; Windows: 433 passed / 6 skipped per job. Aggregate coverage was 88% on Ubuntu/macOS and 87% on Windows; discovery-module coverage was 96% on POSIX and 89% on Windows.
- **Trust limits:** discovery is a bounded inventory, not a hostile-host sandbox. It does not claim that a collection outside its depth/count boundary was fully inspected; incomplete status must be resolved and rerun. Structural test success does not establish semantic equivalence of translated instructions.


## Final documentation-inclusive verification (2026-11-30)

The final PR #9 head `8fda7a3c183b7b14b6a77020b8632c09ba24abc9` passed [GitHub Actions run #1019](https://github.com/VireonNoctis/SkillTether/actions/runs/46389670485): all six Python 3.13/3.14 × Ubuntu/macOS/Windows jobs and the pinned Agent Skills reference-conformance job passed. The report-integrity code head immediately before this documentation-only refresh passed the same complete matrix in [run #1018](https://github.com/VireonNoctis/SkillTether/actions/runs/46389219478).

- **Tests:** 438 passed / 1 skipped per Ubuntu and macOS job; 433 passed / 6 skipped per Windows job. The additional Windows skip is the POSIX-only no-follow directory-descriptor test.
- **Aggregate coverage:** 88% on Ubuntu/macOS and 87% on Windows; the configured Linux 80% floor passed.
- **Discovery module:** 96% line coverage on Linux/macOS and 89% on Windows.
- **Schema and fixtures:** JSON Schema, protected-token policy, bundled valid/invalid skill fixtures, and pinned reference conformance passed.

These are branch-level regression and structural checks. They do not establish translation semantic equivalence. PR #9 was closed after its changes were incorporated into PR #8; PR #8 remains open.


## Windows junction and approval-staging containment (2026-11-30; CI verified)

The consolidated PR #8 branch now independently rejects Windows directory junctions in single-package inspection, not only recursive collection discovery.

- Package roots are checked for directory-junction identity before path resolution.
- Nested junctions produce a critical `JUNCTION_NOT_ALLOWED` finding and are removed from the `os.walk` directory list before descendant enumeration.
- Translation stops during source preflight, before candidate staging or adapter calls.
- The local credential scanner classifies a junction subtree as incomplete via `SECRET_SCAN_INCOMPLETE` and returns exit status 2 rather than claiming the subtree is clean.
- Approval export re-inspects the staged package for high/critical findings before publication. A junction injected after freshness checks is rejected with no approved output published.
- Approval staging re-inspects the copied package with a strict fingerprint helper and rejects any high/critical finding before `os.replace`; a regression injects a junction after freshness checks and verifies that no approved output is published.
- Cross-platform tests simulate junctions on all runners, so the control flow is exercised even where native Windows junction creation is unavailable. The actual Windows API behavior still receives CI coverage on Windows.
- **Verification:** [CI run #1037](https://github.com/VireonNoctis/SkillTether/actions/runs/46392566108) passed all seven jobs on the current PR #8 head. Aggregate coverage was 88% on Ubuntu/macOS and 87% on Windows; `discovery.py` line coverage was 96% on POSIX and 89% on Windows.


## Consolidated PR #8 verification (2026-11-30)

The current PR #8 head `1e89f776d6d7423441321bd9808f144c0836b8a4` passed [GitHub Actions run #1037](https://github.com/VireonNoctis/SkillTether/actions/runs/46392566108): all six Python 3.13/3.14 × Ubuntu/macOS/Windows test jobs and pinned `skills-ref@v0.0.1` reference conformance passed. [Repository health run #284](https://github.com/VireonNoctis/SkillTether/actions/runs/46392566070) also passed.

- **Test counts:** 443 passed / 1 skipped on each macOS job; 438 passed / 6 skipped on each Windows job. Windows-specific skips include POSIX-only no-follow directory-descriptor coverage. Both Ubuntu jobs passed with their test and coverage steps green.
- **Aggregate coverage:** 88% on Ubuntu/macOS and 87% on Windows; the configured Linux 80% floor passed.
- **Module coverage:** recursive discovery is 96% on Linux/macOS and 89% on Windows; `analysis.py` is 87% on POSIX and 86% on Windows; `cli.py` is 87% across the matrix.
- **Added regression coverage:** root/nested junction rejection, translation preflight, secret-scan incompleteness, late junction injection during approval staging, and no-publication on staged high/critical findings.
- **Consolidation:** PR #9 is closed and its commits are included in PR #8. PR #8 remains open; these results apply to the PR branch, not the default branch.

These checks establish structural, filesystem-boundary, and regression behavior; they do not establish semantic equivalence of translated instructions.


## PR #8 continuation: APSW history and optional local NLI

- **History storage:** `history.py` now uses APSW and its bundled SQLite library. It has a versioned STRICT schema, transactional migration from the previous unversioned table, rollback for invalid legacy rows, append-only update/delete triggers, WAL, bounded lock waits, full synchronous durability, and integrity/online-backup operations. Focused tests cover migration preservation, rollback, private file modes, metadata-only columns, append-only behavior, and backups.
- **Optional NLI layer:** `semantic_torch.py` is imported only when `--semantic-model` is supplied. It requires a local self-contained model directory with safetensors, disables remote downloads/custom code, fingerprints model files, bounds the input and analysis count, and contributes only high-uncertainty review findings. It cannot remove deterministic findings or the critical human-review gate.
- **Approval integrity:** the semantic-model fingerprint is part of immutable report evidence. Approval verifies a signed report before loading optional model weights and reruns the same model analysis; model content changes invalidate the report evidence.
- **Regression coverage:** APSW tests exercise legacy migration/rollback, strict schema, append-only triggers, integrity and online backups. Semantic tests exercise safe model-directory fingerprinting, NLI finding creation, positive-score hard negatives, and analyzer/fingerprint pairing. These are integration tests, not evidence that a selected model achieves translation accuracy.
- **Remaining validation:** the current PR head must pass all six Python 3.13/3.14 × Ubuntu/macOS/Windows jobs, pinned Agent Skills reference conformance, and repository health. Report those results against the final documentation-inclusive commit before merging.


## Final PR #8 continuation verification (2026-11-30)

Documentation-inclusive PR head: `fb16ec233250e84cd99c0ff0bc721b71e91659f9`.

- **SkillTether CI:** [run #1046](https://github.com/VireonNoctis/SkillTether/actions/runs/46429505483) completed successfully. All six Python 3.13/3.14 × Ubuntu/macOS/Windows test jobs passed, as did the pinned `skills-ref@v0.0.1` reference-conformance job.
- **Repository health:** [run #293](https://github.com/VireonNoctis/SkillTether/actions/runs/46429505456) completed successfully.
- **APSW history coverage:** regression tests cover migration preservation, invalid-row rollback, STRICT schema/application IDs, append-only triggers, privacy boundaries, integrity checks, online backup, and non-overwrite behavior.
- **Optional NLI coverage:** regression tests cover local model directory constraints/fingerprinting, Windows/POSIX file identity handling, analyzer/fingerprint pairing, divergence findings, and the negative case that a high model score cannot remove critical human review. CI does not download the optional PyTorch stack or make claims about any chosen model's multilingual accuracy.
- These checks apply to the PR #8 branch, not the default branch. The semantic analyzer remains optional and advisory; deterministic validation and explicit human approval remain authoritative.
