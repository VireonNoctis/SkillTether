# SkillTether CLI workflow

## Installation and development

Install with Python 3.13+:

~~~sh
python -m pip install -e ".[dev]"
pytest
~~~

Run commands from the repository root or pass a repository-relative policy file explicitly.

## Diagnose the local environment

~~~sh
skilltether doctor
skilltether doctor --json
~~~

`doctor` reports the active Python version and support status, the date of the bundled IANA language-subtag registry snapshot, and whether optional local script parsers are available. It performs local availability checks only: it does not make network requests, install parsers, inspect private credentials, or execute package scripts. Missing optional parsers are informational; the command returns a failure only when Python is below the supported 3.13 minimum.

## Validate one package or a skill collection

~~~sh
skilltether validate ./sample-skill
skilltether validate ./sample-skill --json
skilltether validate ./sample-skill --fail-on low

# Validate every discovered skill beneath a collection root
skilltether validate ./skills --recursive
skilltether validate ./skills --recursive --json
skilltether validate ./skills --recursive --scan-secrets
~~~

A single skill directory must contain a readable UTF-8 **SKILL.md** beginning with a closed YAML frontmatter block. **--fail-on** accepts **info**, **low**, **medium**, **high**, or **critical** and returns exit status 1 when any finding meets or exceeds that severity; the default is **high**, preserving existing exit behavior. In single-package mode, **--json** continues to emit the findings array used by existing scripts.

**--recursive** accepts either one package root or a directory containing multiple skill packages. If the requested root contains **SKILL.md**, it is validated as one package and discovery does not descend into its resource directories. Otherwise, SkillTether searches descendants in deterministic lexical order and stops at the first **SKILL.md** in each branch; a package's descendants belong to that package and are not rediscovered as nested packages.

Recursive discovery is bounded to **12 directory levels, 10,000 directories, and 1,000 packages**. Directory symlinks and Windows junctions are never traversed. An unreadable or changing directory, an unresolved directory symlink, a skipped junction, or an exceeded limit marks discovery incomplete and returns exit status **2** rather than presenting a partial collection as clean. A collection with no discovered **SKILL.md** also returns **2**. Package findings meeting **--fail-on** return **1**; a complete scan with no finding at or above the selected threshold returns **0**.

In recursive mode, **--json** emits a versioned batch report rather than changing the single-package array contract. It contains package-relative paths, each package's findings and status, discovery completeness and issues, and aggregate counts. Its contract is [validation-batch-report.schema.json](../schemas/validation-batch-report.schema.json). Absolute host paths are not emitted in the report.

The base Agent Skills contract requires non-empty **name** and **description**. The name must use lowercase Unicode alphanumeric characters and single hyphen separators, be at most 64 characters, and match the package directory name. The package root itself may not be a symlink alias or Windows directory junction. Symlinked entries and Windows junctions inside a package are rejected and excluded from traversal; symlinks in parent path components are resolved normally. The implementation also checks optional compatibility and metadata types, local links, fragments, and bounded input sizes.

External HTTP(S) links are preserved but are not fetched. Scripts and other assets are never executed. Source packages are inspected without being rewritten.
## Scan for credential indicators

~~~sh
skilltether scan-secrets ./sample-skill
skilltether scan-secrets ./sample-skill --json
skilltether validate ./sample-skill --scan-secrets
~~~

The local scanner checks the package inventory's readable UTF-8 resources for selected provider token formats (GitHub, Google, OpenAI-style, Slack, Stripe, Twilio, and SendGrid patterns), private-key PEM/PGP headers, bearer/basic credentials, credentials embedded in HTTP(S) URLs, AWS-style access-key identifiers, and non-placeholder values assigned to credential-like fields. The matched value is never included in the finding, JSON output, or terminal summary; findings identify the file and line only.

`scan-secrets` returns **1** when indicators are found, **2** when package entries could not be inspected safely (for example, unreadable/oversized/symlinked/junctioned entries), and **0** when no supported pattern matched. `validate --scan-secrets` adds the same findings to normal validation and applies the configured `--fail-on` threshold; the default threshold remains `high`, so medium-severity named-field heuristics require `--fail-on medium` to fail the command. For translation, add `--scan-secrets` to run the check against the source snapshot inside the translation pipeline. Any indicator or incomplete scan stops before provider requests, candidate staging, report creation, or history writes.

This is a fixed-pattern heuristic, not a comprehensive secret scanner. It does not inspect binary files or unsupported encodings, infer arbitrary high-entropy strings, verify whether a credential is active, or guarantee that a package contains no secrets. A clean result must not be used as evidence that sending the package to a provider is safe. Run it locally before remote translation, then make the separate provider-consent decision.

## Create a manifest for human review

~~~sh
skilltether init-manifest ./sample-skill --out ./review/sample-skill.invariants.yaml --source-locale en --target-locale fr
~~~

The generator looks for lines that may express negation, a requirement, a prerequisite, a number, or a limit. It skips fenced and indented code examples, recognized HTML `<pre>`/`<code>` examples, headings, table rows, descriptive numeric facts without operational cues, and candidate lines longer than 1,200 characters to reduce common false positives. These filters are heuristic, not a Markdown AST guarantee: they can miss real rules and misclassify prose. The command intentionally creates an unreviewed manifest. Keep the output outside the source package; the CLI refuses manifest destinations inside that package and refuses to overwrite an existing destination. A reviewer must:
1. Confirm each suggestion is a real requirement, and add invariants the heuristic missed.
2. Correct its category/severity, source lines, and supporting text. When source_lines or source_text are supplied, they must still match the current source package; comparison rejects stale source evidence, and approval remains blocked until the manifest is corrected and comparison is rerun.
3. Set reviewed=true and reviewer to an accountable reviewer identifier on each approved invariant.
4. Set manifest_reviewed=true and manifest_reviewer on the manifest.
5. Configure target-locale negation_markers and mandatory_markers where marker checks are appropriate.

Do not mark a manifest reviewed merely to bypass a gate.

## Translation adapter contract

The core depends on the TranslationAdapter protocol, not on a particular vendor. A custom adapter implements:

~~~python
class TranslationAdapter(Protocol):
    name: str
    remote: bool

    def translate(self, text: str, source_locale: str, target_locale: str) -> str:
        ...
~~~

The built-in identity adapter sends nothing and leaves prose unchanged. The generic HTTP adapter sends POST JSON with source text and locale tags and accepts a JSON object containing a string field named text. Remote use requires both an endpoint and explicit --allow-remote consent; production endpoints must use HTTPS. The payload does not include file paths, invariant manifests, scripts, or binary assets, but eligible prose may contain sensitive information. Use only an approved endpoint. Outbound JSON requests and responses are each capped at 2 MiB per translated line. Before the first provider request, SkillTether preflights the whole package locally and refuses workloads exceeding 10,000 translation requests or 10 MiB of aggregate request bodies; this prevents partial transmission before a workload cap is discovered. The HTTP adapter independently enforces the same request-count and outbound-byte budgets and caps aggregate response bytes at 10 MiB, in addition to the per-response limit. The timeout must be positive and no more than five minutes, and URLs with userinfo, query parameters, or fragments are rejected. These bounds do not replace review of the provider's data-handling practices.

## Translate and compare

Source and target locale arguments are checked against BCP 47 syntax and subtag membership using the bundled `iana-bcp47` snapshot dated 2026-09-17. Unregistered subtags fail validation; private-use and recognized grandfathered forms are handled by the bundled validator. Supplied spelling and casing are preserved, and the CLI never automatically canonicalizes locale values. The package does not contact IANA at runtime; refresh the dependency deliberately when updating registry data. See [RFC 5646](https://www.rfc-editor.org/rfc/rfc5646) and the [IANA Language Subtag Registry](https://www.iana.org/assignments/language-subtag-registry/language-subtag-registry).

~~~sh
skilltether translate ./sample-skill /tmp/candidate/sample-skill \
  --source-locale en --target-locale fr --adapter identity \
  --invariants ./review/sample-skill.invariants.yaml
~~~

The identity adapter is for testing the pipeline, not for producing a real translation. For a configured HTTP bridge, set --adapter http-json --endpoint URL --allow-remote. Add `--scan-secrets` to run a local credential-indicator check against the same source snapshot used by translation; it stops before the provider, candidate staging, report, or history writes if matches are found or the scan is incomplete.

Inline Markdown delimiters, link/image destinations, reference-link identifiers, checkbox tokens, escaped punctuation, table pipes, and hard line breaks are masked as exact-once placeholders. The provider can translate link labels and table-cell prose, while SkillTether rejects missing, duplicated, or reordered Markdown syntax markers before it writes translated text. Fenced code, frontmatter, indented code, reference-definition lines, multiline HTML comments, and code-bearing HTML blocks (`script`, `style`, `pre`, `code`, `textarea`) remain unchanged. Provider output containing a line break or unsupported control character is rejected because this adapter contract translates one Markdown line at a time. Every adapter—including custom local adapters—also observes a 2 MiB per-line response cap and a 10 MiB aggregate response cap. After restoration, SkillTether also compares parser-visible Markdown structure (including links, emphasis, lists, headings, code, and tables) while ignoring ordinary prose text; newly introduced or removed structure aborts candidate creation. These are structural safeguards, not a full Markdown/MDX AST transformation or semantic-equivalence proof; unusual nested constructs still require comparison and human review.

A candidate directory must not exist and must have the same leaf directory name as the source package. Source and output may not overlap. Candidate construction uses a temporary sibling, preserves rather than follows symlinks during staging, and revalidates the staged bytes and permission metadata before writing translated text. It publishes only when all translation calls finish and structural validation passes. Approval export preserves late-arriving symlinks during staging and rejects any blocking staged-package finding, including a newly introduced directory junction, before publishing.

For CI workflows, add `--fail-on-review` to `compare` or `translate` to return exit status 1 when the report recommends human review or leaves semantic status unknown. Without this opt-in flag, commands retain their existing structural-failure exit semantics while still recording review findings. `validate --fail-on` separately configures the finding-severity threshold for the validation command.

To rerun comparison after manifest edits or reviewer changes:

~~~sh
skilltether compare ./sample-skill /tmp/candidate/sample-skill \
  --invariants ./review/sample-skill.invariants.yaml \
  --target-locale fr --policy config/protected-tokens.yaml \
  --out ./review/report.json --markdown ./review/report.md
~~~

## Review and approve

Open the report and review all critical/uncertain entries in their full context. Each finding includes evidence, rationale, suggested change, and a disposition. Use:

~~~sh
skilltether review ./review/report.json FINDING_ID --disposition approved --reviewer reviewer-id --note "Reasoned review"
~~~

Run the command separately for each finding and provide a meaningful, non-empty `--note`. The note should explain the decision without copying skill content or credentials. Obvious credential-like note values are rejected. Each invocation appends a timestamped decision, retaining prior approvals, rejections, and deferrals. To change a disposition, run it again with approved, rejected, or deferred. If the source/candidate changes after the report is created, the fingerprint check fails and comparison must be rerun.

~~~sh
skilltether approve ./sample-skill /tmp/candidate/sample-skill \
  --report ./review/report.json --output ./approved/sample-skill \
  --invariants ./review/sample-skill.invariants.yaml \
  --policy config/protected-tokens.yaml
~~~

Export requires a passing structural report, current source/candidate/manifest/policy fingerprints, a human-reviewed manifest, and approved dispositions for all review-required or critical findings. Pass the same --invariants and --policy inputs used for comparison. Output must be a new, separate directory.

## Optional signed report workflow

Create a local HMAC key once, keep it private, back it up securely, and never commit it:

~~~sh
skilltether init-signing-key --out ~/.skilltether/report-signing.key
~~~

Seal a comparison report and verify that seal before export:

~~~sh
skilltether compare ./source/sample-skill ./candidate/sample-skill \
  --invariants ./invariants.yaml --out ./review/report.json \
  --signing-key ~/.skilltether/report-signing.key

skilltether review ./review/report.json FINDING_ID \
  --disposition approved --reviewer qa-reviewer --note "Reviewed the matched source and target context" \
  --signing-key ~/.skilltether/report-signing.key

skilltether approve ./source/sample-skill ./candidate/sample-skill \
  --report ./review/report.json --output ./approved/sample-skill \
  --invariants ./invariants.yaml --signing-key ~/.skilltether/report-signing.key
~~~

You can verify a sealed report without changing it or exporting a package with `skilltether verify-report ./review/report.json --signing-key ~/.skilltether/report-signing.key`. A signed report must be verified before it can be edited through the `review` command, and the updated report is re-signed. When `approve --signing-key` is supplied, unsigned reports are rejected. Signed reports cannot be rewritten without the matching key. Key files must be regular, non-symlink files with at least 32 bytes; on POSIX systems their permissions must not grant group/other access.

HMAC provides integrity detection while the key stays private, not reviewer identity or non-repudiation. Anyone who obtains the key can alter and re-sign a report. Unsigned reports remain supported for existing workflows unless signing is required explicitly.

## Reports and local history

JSON reports are intended for tooling; Markdown reports fence untrusted context and review notes before presenting them. Reports and translation-history database outputs must live outside the source and candidate package roots; the CLI rejects overlapping paths, including symlink aliases. Report files are replaced atomically and use mode 0600 on POSIX systems. New findings include a rule ID, detection method, explicit uncertainty state, and severity rationale. Review history is preserved within one report; rerunning comparison creates a new report and requires new review decisions. A generated timestamp and provider output may differ between runs.

SQLite history defaults to ~/.skilltether/history.sqlite3. It contains run timestamps, provider name, locales, status, and package fingerprints—not translated prose, source content, API credentials, or authorization headers. Input metadata is validated, symlink/special-file database paths are rejected, and new/existing database files use mode 0600 on POSIX systems. Pass --history-db to select another local database.

Reports carry source/target fingerprints (including file permission bits), a canonical manifest fingerprint (when supplied), a protected-policy fingerprint, locale information, tool version, and the adapter name for translation runs. Configuration and report readers use bounded, regular-file-only reads; symlink inputs are rejected. Finding IDs are deterministic for the same evidence and fields; the generated timestamp changes from run to run.


## Offline reviewer workbench

Open reviewer/index.html in a browser from a local checkout. Choose a JSON report to filter findings and inspect source/target contexts, analysis method, uncertainty, severity rationale, and prior review events. For unsigned reports, enter a reviewer identifier, disposition, and rationale; the workbench appends a timestamped event in memory and exports a new JSON file without overwriting the original.

The browser workbench makes no network requests and uses no browser storage. It renders untrusted report fields as plain text. It does not run the complete report schema validator and does not verify HMAC signatures. Signed reports are read-only in the UI; use the CLI with the matching key to verify and re-sign them. See the [reviewer workbench guide](reviewer-workbench.md).

After exporting, use the CLI approval gate with the same source, target, manifest, and policy to validate fingerprints, review-history integrity, and structural status before exporting an approved package.


## Optional local semantic analysis

Install the heavyweight extra only when a local model has been selected:

```sh
python -m pip install -e ".[semantic-ml]"
```

Then use a self-contained model directory:

```sh
skilltether compare ./source ./candidate \
  --invariants ./review/invariants.yaml \
  --semantic-model ./models/multilingual-nli \
  --out ./review/report.json

skilltether approve ./source ./candidate \
  --invariants ./review/invariants.yaml \
  --semantic-model ./models/multilingual-nli \
  --report ./review/report.json \
  --output ./approved/skill
```

The model remains local. The analyzer uses bidirectional NLI signals only on target excerpts already located by the comparator. The report records the model-directory fingerprint, and approval requires matching model content. Model signals are heuristic and cannot remove deterministic findings or critical human sign-off. See [semantic-analysis.md](semantic-analysis.md).

## Local history maintenance

The default `~/.skilltether/history.sqlite3` store is APSW-backed and migrated to a versioned STRICT SQLite schema on first write. Check the store and create a consistent backup with:

```sh
skilltether history-check
skilltether history-backup --out ~/.skilltether/backups/history-backup.sqlite3
```

The backup destination must not already exist. See [local-history.md](local-history.md) for the schema, migration, WAL, privacy, and integrity boundaries.
