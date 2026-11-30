# SkillTether Research Notes

## Research question

How can an Agent Skill be localized while preserving operational constraints, identifiers, decision logic, package integrity, and safety-relevant meaning without presenting heuristic analysis as proof?

## Specification and package model

The Agent Skills format uses a directory package whose core file is `SKILL.md`, with metadata and optional scripts, references, and assets. The public specification is maintained at [agentskills.io](https://agentskills.io/specification) and [the Agent Skills repository](https://github.com/agentskills/agentskills). Current reference-differential fixtures cover Unicode identifiers and metadata limits. Unknown top-level fields are an intentional policy divergence: SkillTether emits a reviewable low-severity warning, while pinned `skills-ref@v0.0.1` rejects them. The current name grammar permits lowercase Unicode alphanumeric characters and hyphens; surrounding whitespace is trimmed and NFKC is used only for comparison, while the original identifier is preserved.

**Design implication:** localization must operate on the package, not only on a text blob. Metadata, references, relative paths, scripts, permission bits, binary resources, and resource names require integrity checks before and after translation.

## Why ordinary translation checks are insufficient

- A negation can disappear or reverse.
- “Must” can become “should”.
- A prerequisite or threshold can be moved, weakened, or lost.
- A command, tool identifier, environment variable, path, or URL can be mistranslated.
- An example may be mistaken for an instruction or vice versa.
- A translated Markdown file may be fluent but have broken structure or missing resources.
- Translation systems may invent unsupported details or normalize text in ways that change operational meaning.
- A structurally valid package may still contain a semantically unsafe translation.

## Current implementation approach

### Structural and package invariants

The CLI validates `SKILL.md` frontmatter, supported metadata types, local links/fragments and conventional resource references. It fingerprints the bounded package, includes file-mode information, validates expected text encodings, rejects symlink/special-file cases, and inspects supported data/script formats statically. It does not execute package scripts or fetch external URLs.

### Protected spans

Built-in detection and a reviewed policy protect common code, commands, flags, identifiers, environment variables, paths, URLs, and other configured literals. Detection is pattern-driven and incomplete; unrecognized operational literals can be missed.

### Human-reviewed operational invariants

Versioned YAML manifests record reviewer-maintained expectations about requirements, negation, limits, prerequisites, and decision rules. Draft cue profiles now cover eleven primary languages (English, French, Spanish, German, Portuguese, Italian, Arabic, Hindi, Russian, Japanese, and Chinese) and are measured against a small human-labelled positive/negative corpus. The 55-positive fixture includes descriptive-number/date and fenced-code negatives. Exact precision/recall on that corpus is regression evidence only, not a representative multilingual benchmark. A separate document-like corpus exercises six regional tags (en-GB, fr-CA, es-MX, de-AT, pt-BR, it-CH) with explicit descriptive and code-example negatives. Region tags select the primary-language cue profile; the fixture does not claim dialect-specific linguistic coverage. Source anchors are checked against current source content. Target comparison uses exact-token checks, Unicode-decimal normalization for numeric literals (without unit/separator conversion), marker checks, Unicode-normalized marker matching, word overlap, and a labelled line-position fallback when source and target line counts are identical. A human-reviewed target line/excerpt anchor can identify a localized passage across scripts when overlap/position is not reliable; stale anchors are deterministic blockers, but valid anchors locate context rather than prove meaning. Every non-deterministic context location remains heuristic. Critical and ambiguous instructions need qualified human review and scenario testing.

### Translation and provider boundary

The identity adapter enables a no-network pipeline exercise but does not translate. The generic JSON HTTP adapter is used only when an endpoint is configured and remote consent is explicit. Whole-package preflight and adapter-level budgets constrain requests and output. The shared parser supports CommonMark plus GFM-like tables, strikethrough, task lists, alerts, footnotes, and definition lists. Parser inline source maps now gate eligible prose lines, preserving nested list/blockquote container syntax while code and non-inline content remain opaque. Parser-visible structure comparison detects some structural drift. Common MDX-only constructs are flagged and direct translation fails closed; there is still no complete source-preserving MDX AST transformer.

### Parse-only script syntax checks

When local parser executables are already available, selected Bash/sh, JavaScript, TypeScript-family, and PowerShell resources can be checked without running the package script. Source is sent over stdin to fixed parser-only modes, with a minimal environment, an eight-second process timeout, and a 16-file per-package budget. TypeScript uses the already-installed compiler AST parser without type checking or module resolution. Windows batch files receive only a conservative delimiter scan, which is marked partial and is not syntax validation. Missing tools and incomplete checks are reported instead of silently passing. Runtime semantics, imports/dependencies, and shell portability remain unsupported; parsers are never downloaded.

### Local credential indicator scan

The optional `scan-secrets` CLI command uses only fixed local patterns over the bounded package inventory's readable UTF-8 resources. It identifies selected provider token formats, private-key headers, bearer/basic credentials, HTTP(S) URL user-info, cloud access-key identifiers, and non-placeholder values assigned to credential-like fields. Findings omit matched values and source excerpts. `validate --scan-secrets` integrates the same findings without changing default validation behavior. A scan can be incomplete when package entries are unreadable or unsafe; it returns a distinct exit status in that case.

The scanner is intentionally heuristic: it does not inspect binary or unsupported-encoding files, search for arbitrary high-entropy strings, validate credential activity, or guarantee that a package is secret-free. Run it as a local preflight before considering remote translation, not as proof that transmission is safe.

### Locale metadata and audit evidence

BCP 47 syntax and subtag membership are validated consistently across CLI/model/history surfaces using the locally bundled `iana-bcp47` registry snapshot dated 2026-09-17. Original supplied tags are retained; canonicalization is explicit-only and no live registry request occurs. Versioned report contracts, evidence locations, method/uncertainty fields, reviewer history, optional local SQLite metadata history, and optional HMAC report seals support review traceability. HMAC is a shared-key integrity check, not reviewer authentication; history itself is not cryptographically tamper-evident.

## Threats to validity

| Risk | Why it matters | Current response and remaining limit |
|---|---|---|
| Fluent mistranslation | Surface quality hides a changed instruction | Human-reviewed invariants and contextual findings; semantic equivalence is not proven |
| Lost negation or threshold | A safety condition can be reversed | Marker, token, number and heuristic checks; locale grammar and morphology can cause false positives/negatives |
| Identifier mutation | Tools and commands may stop working | Protected spans and exact-token tests; unrecognized literals may be missed |
| Broken package structure | Agent may fail to load the skill or miss resources | Bounded inventory, metadata/link/resource checks, structural comparisons; external links are not checked online |
| Hallucinated instruction | Translation may add unsupported steps | Line/content diffs, added-content findings, and review gates; new imperative classification is incomplete |
| Different client behaviours | Consumers may interpret extensions or YAML coercions differently | Normative specification boundary and pinned differential fixtures; unknown top-level fields warn/accept in SkillTether but reject in `skills-ref@v0.0.1`; numeric metadata scalars are rejected by SkillTether but stringified by the reference; neither establishes compatibility for all clients |
| Confidential skill disclosure | Provider receives private operational content | Local default/identity path, explicit remote opt-in and budget checks; provider retention remains external |
| Hostile files or model output | Inputs may trigger resource exhaustion or unsafe publication | Bounded reads, symlink/special-file checks, staging and output validation; platform/filesystem behavior remains a residual risk |

## Open research and engineering gaps

1. Expand the multilingual labelled corpus beyond the eleven current profiles. Current exact-match metrics are reported by language and rule family on 55 curated positive examples, but dialect, regional, script, naturalistic documents, and real-world package coverage remain limited.
2. Evaluate evidence-linked multilingual alignment beyond word overlap and positional fallback. Human-reviewed target excerpt anchors currently improve location evidence across scripts, but they require manual curation and do not prove meaning; expanding independently human-labelled examples and difficult negatives remains necessary.
3. Evaluate fuller MDX support only with a parser that can safely model JSX/JavaScript syntax without executing it; current behavior flags obvious constructs and refuses to localize those files.
4. Expand portability testing to additional normalization variants, network/removable filesystems, and platform-specific path semantics; the current path check covers common Windows name hazards and casefold/NFC collisions.
5. Consider a typed component-based reviewer UI if the offline HTML workbench grows beyond its intentionally small scope.
6. Define a documented differential compatibility corpus for the pinned reference validator and selected optional/unknown metadata fields.
7. Improve evidence-linked drift analysis without treating language-model confidence as ground truth or an approval guarantee.

## Limits

Natural-language meaning is context-dependent. The same phrase can be a safety constraint in one section and an illustrative example in another. Automated checks can identify suspicious differences but cannot certify complete semantic equivalence. Critical instructions require human review and scenario testing. See [implementation status](implementation-status.md), [the readiness audit](readiness-audit.md), and [the validation matrix](validation-matrix.md) for current evidence and supported scope.


## Optional model-based evidence experiment

PR #8 now contains an optional local PyTorch NLI adapter that evaluates bidirectional entailment and contradiction for human-curated invariant excerpts. It is kept separate from deterministic validation: the model sees the comparator's already-located excerpt, reports a high-uncertainty review signal, and cannot waive critical sign-off. The backend requires a local, self-contained safetensors model and stores a SHA-256 model fingerprint in report evidence. The model and its language/domain calibration remain user-selected and unvalidated by the core project; the current tests verify wiring and failure behavior, not model accuracy.

## Local database engine interface

The history subsystem uses APSW, not an external server database. APSW provides a fuller SQLite API and a bundled SQLite library while retaining the portable SQLite file format. This supports a STRICT, versioned schema, transactional migration, WAL concurrency, integrity checks, and online backups without changing the product's local-first storage model. SQLite remains single-writer and WAL is intended for local filesystems. Append-only triggers are not cryptographic tamper evidence.
