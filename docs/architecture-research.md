# SkillTether Architecture and Research Notes

This document records the architecture behind the current CLI implementation and separates shipped behavior from longer-term proposals. The [implementation-status page](implementation-status.md) and [readiness audit](readiness-audit.md) are the source of truth for implemented scope.

## Pipeline

Inventory package → validate metadata/resources → identify protected spans → apply the selected adapter to eligible prose → validate adapter output and Markdown structure → compare source/target packages and invariants → record human review → export to a separate directory.

## Architecture status

- **Implemented:** Python 3.13+ CLI; PyYAML and markdown-it-py parsing; Pydantic models and JSON Schema contracts; provider-neutral translation adapters; BCP 47 syntax and bundled IANA registry membership validation with explicit-only canonicalization; pytest/Hypothesis regression tests; GitHub Actions CI.
- **Implemented, optional:** SQLite run history stores metadata and package fingerprints without document-text columns.
- **Implemented, deliberately bounded:** local and recursive package inventory, bounded multi-package discovery with fail-closed traversal issues, safe I/O/output guards, Windows/case/Unicode path-portability findings, protected-token policy and explicit reviewer-approved path/category-scoped token rename mappings, GFM-like/Pandoc Markdown parsing with AST source-map line gating, fail-closed MDX unsupported-syntax detection, Markdown syntax masking, bounded parse-only Bash/sh/JavaScript/TypeScript/PowerShell checks where local tools exist, conservative partial batch delimiter scanning, Unicode decimal-digit numeric matching, human-curated target anchors, structural comparison, eleven-language heuristic invariant suggestions, positional context fallback, audit reports, optional HMAC-SHA256 sealing, local doctor diagnostics, configurable validate exit thresholds, and an offline HTML review workbench.
- **Deferred:** Svelte + TypeScript review UI, vendor-specific SDK integrations, automatic token-rename suggestion generation, and full semantic-equivalence analysis.
- **Not claimed:** live IANA registry validation or automatic locale canonicalization, online link reachability, TypeScript type checking/module resolution, complete shell/JavaScript/PowerShell parsing or runtime analysis, full Windows batch syntax validation, or full CommonMark/MDX AST transformation.

## Specification boundary

The normative format reference is the [official Agent Skills specification](https://agentskills.io/specification). Keep required frontmatter and optional-field rules aligned with that source. See [specification boundary and additional safeguards](spec-compatibility.md) for the distinction between base-format requirements and SkillTether operational checks.

## Package inventory

The package scanner now reports common Windows-reserved file names/characters, trailing spaces/periods, and collisions after Unicode NFC normalization plus case-folding. These deterministic portability findings improve cross-platform review, but do not model every filesystem's comparison rules or eliminate concurrent mutation races.

The validator inspects a bounded package snapshot including file paths, file types, sizes, hashes, filesystem modes, expected text encodings, frontmatter metadata, local link targets, and conventional resource references. Package roots that are Windows directory junctions are rejected before resolution; nested junctions receive a critical `JUNCTION_NOT_ALLOWED` finding and are removed from the `os.walk` directory list before descent. Parser-supported .cjs, .mjs, .psm1, and .psd1 resources are included in the readable script inventory. The local-link validator parses links in table cells, decodes percent-encoded fragments, and reports malformed URL syntax instead of crashing. Fragment validation reuses the bounded inventory where possible; fallback reads are bounded and refuse a final-component symlink. External URLs are not fetched and referenced scripts are never executed.

## Recursive validation boundary

`skilltether validate --recursive` accepts a collection directory or a single package root. If the root contains `SKILL.md`, it is validated as one package; otherwise discovery walks descendants in deterministic lexical order and stops when it finds the first `SKILL.md` in a branch. This makes resource directories part of their owning package instead of accidentally treating nested documentation as additional skills.

Discovery has independent caps of 12 directory levels, 10,000 directories, and 1,000 packages. POSIX traversal opens directories with no-follow flags and checks the observed directory identity; the Windows fallback checks directory type and identity before and after enumeration. No directory symlink or Windows junction is traversed. Unreadable/changing directories, unresolved symlink targets, skipped junctions, and exceeded caps are explicit discovery issues, not silent omissions. The report's `complete` flag is false when traversal is incomplete; the CLI returns 2 in that case, even if the packages already visited produced no findings.

Each discovered package is then passed through the existing read-only `inspect_package` path and optional local secret scan. `inspect_package` independently refuses Windows junctions in single-package mode too; the heuristic secret scanner marks any uninspected junction subtree incomplete rather than treating it as clean. Approval staging uses a separate strict fingerprint helper that rejects newly introduced high/critical findings before the final atomic directory replace. The batch JSON contract is versioned independently from comparison reports and stores only paths relative to the collection root. Single-package `validate --json` remains the existing findings array. The batch result is an operational inventory and exit-status summary, not an aggregate semantic-safety score.

## Protected-span model

Protected spans cover categories such as tool names, commands, file paths, environment variables, URLs, code, safety constraints, numeric limits, and identifiers. Sources include built-in patterns and the reviewed `config/protected-tokens.yaml` policy. The patterns are bounded and screened for common catastrophic-backtracking shapes; that screening is conservative and does not prove safe complexity or detect every operational literal.

## Invariant model

The suggestion layer has explicit cue profiles for English, French, Spanish, German, Portuguese, Italian, Arabic, Hindi, Russian, Japanese, and Chinese. Its 55-positive labelled corpus computes exact precision/recall by primary language and four rule families; it is not representative of naturalistic text or language varieties. Target context uses NFC/casefold, stopword-filtered overlap, and then a preserved-line-position fallback when line counts match; positional mapping is explicitly high-uncertainty. A human-reviewed target_lines/target_text anchor can identify an exact localized excerpt across scripts when automatic matching cannot; a stale anchor blocks approval, while a valid anchor only locates evidence and never establishes equivalent meaning. Expected numeric literals normalize Unicode decimal digits with exact numeric boundaries but do not infer number words, units, or separator equivalence. Neither cue profiles nor any automated context location establish semantic equivalence.

Each invariant can carry a stable ID, statement, category, source file and line range, source excerpt, tokens/numbers, criticality/severity, reviewer, and review status. Source anchors are checked against the current source text. Manifest suggestion generation is heuristic: it avoids several common code/example regions and unactionable numeric facts, but it is neither complete nor authoritative. Findings preserve locations and evidence where available.

## Translation adapters and Markdown boundaries

The parser profile covers CommonMark plus GFM-like tables, strikethrough, task lists and alerts, and Pandoc-style footnotes and definition lists. Obvious MDX module, JSX, and embedded-expression syntax is reported as unsupported and is not executed or translated by the pipeline. This is a bounded supported subset, not full Markdown/MDX compatibility.

The core uses a narrow `TranslationAdapter` interface. The identity adapter is local and does not translate. The generic JSON HTTP adapter requires an explicit endpoint and `--allow-remote`; the CLI performs a whole-package preflight before the first request and enforces request/response budgets. Provider failures, malformed results, control characters, placeholder violations, and detected Markdown structure changes must not publish a partial candidate.

The Markdown transformer uses parser inline source maps to select prose lines, then lexical masks and placeholders to preserve supported syntax and selected opaque regions. Nested list/blockquote prefixes remain in the untranslated source wrapper. A parser-visible structure signature detects many inserted or removed links, emphasis, lists, headings, code blocks, and tables. It intentionally ignores ordinary prose text. This is AST-informed eligibility gating, not a complete source-preserving CommonMark/MDX AST transformation and not a semantic-equivalence score. Obvious MDX-only constructs are rejected by the direct translator rather than translated as Markdown.

## Parse-only script syntax checks

Selected Bash/sh and JavaScript suffixes are checked only when corresponding local executables are available; PowerShell uses its local parser. TypeScript-family files use an already-installed TypeScript compiler module through its source-file AST parser, without type checking, compilation, module resolution, or execution. Windows batch files receive a conservative delimiter scan and the result is explicitly partial. Source is passed through stdin to fixed parser-only arguments, with `shell=False`, a minimal environment, an eight-second timeout, and a 16-file package budget. No script is executed and no parser is downloaded. This is not a sandbox and does not model imports, runtime behavior, language dialects, or dependencies. Missing/timeout/budget findings are surfaced for reviewer action rather than counted as successful syntax validation.

## Trust boundaries

The static reviewer workbench loads user-selected JSON locally, does not make network requests or use browser storage, and renders report content as text. It may append decisions to unsigned reports; signed reports are read-only and must be reviewed through the CLI with the HMAC key. Browser review does not authenticate identity or replace model/schema validation and CLI approval gates.

Source packages, scripts, link targets, imported manifests, configured regular expressions, and provider outputs are untrusted. Reads and traversal are bounded; special files and symlink cases are guarded; scripts are inspected statically and never executed; outputs are staged separately. Reports escape/fence untrusted content before rendering. Credential redaction recognizes selected common patterns only and is not a complete secret scanner.

Remote services can receive eligible prose only after the user explicitly configures and consents to the remote adapter. The user's provider agreement, retention choices, and access controls remain outside SkillTether's control.

## Status semantics

Structural check outcomes and semantic-review outcomes are kept distinct. Deterministic findings report a specific detected mismatch; heuristic findings can be false positives or misses; the absence of a finding is not proof of equivalence. Human review and scenario testing remain necessary for critical or ambiguous instructions. Never collapse these signals into a single “safe translation” bit.


## APSW-backed local history

The metadata history subsystem now uses APSW and the SQLite library bundled in its package wheel. The schema is a versioned STRICT table, with transactional migration from the earlier unversioned table, application/version IDs, append-only update/delete triggers, WAL, a five-second busy timeout, full synchronous durability, and private local file modes. `history-check` runs integrity/schema checks; `history-backup` uses SQLite's online backup API. The history table still contains fingerprints and bounded run metadata only. It is not a cryptographically tamper-evident audit log and should live on a local filesystem.

## Optional local semantic-analysis backend

The optional `semantic_torch.py` backend loads a user-supplied multilingual NLI model from a local directory only. It fingerprints the directory, requires safe safetensors weights, disables remote code and downloads, and bounds model files, excerpt length, token count, and invariant count. It runs bidirectional entailment/contradiction against already-located invariant excerpts. Its findings are heuristic and high-uncertainty; deterministic checks and critical human sign-off remain authoritative. The model fingerprint is included in reports and rechecked during approval.
