# mn-deployed — the patched mnemory tree that CI builds

Branch `mn-deployed` is an upstream release tag plus the local delta that goes into
`ghcr.io/magikfly/mnemory:latest`. It is **not** the fork's default branch. `main` exists to host
`.github/workflows/mnemory-ghcr.yml` so its `schedule:` trigger fires — GitHub only reads
schedules from the default branch — and the workflow then checks *this* branch out explicitly
with `ref: mn-deployed` and pushes its upstream-merge commits back here. So `main` always shows
many commits behind: by design, not a missed merge. **Never merge this branch into `main`.** It
carries upstream's `docker-publish.yml`, which triggers on `push: branches: [main]`. Through
v1.17.0 it hardcoded the image tag to `ghcr.io/fpytloun/mnemory`, so running it here could only
fail. From v1.17.1 the tag is `ghcr.io/${{ github.repository }}` - on this fork that resolves to
**our own** `ghcr.io/magikfly/mnemory`, so a job started from `main` would publish the unpatched
`main` tree into the package the homeserver pulls from. The thing that prevents it is the strip:
`main` carries only `mnemory-ghcr.yml`, `npm-publish.yml` and `python-publish.yml`. Keep
`docker-publish.yml` and `openclaw-test.yml` out of `main` after every workflow change here.

**Scope of this file.** Why each local patch exists, upstream-merge friction, and the build
procedure — the material that has to travel with the code. Which image, tag or digest is running
on the homeserver is **deployment state and does not belong here**: read it from the netvault
(`services.mnemory`, keys `image`, `deploy`, `source_of_truth`), which is where those claims get
stamped and corrected. The previous header carried a "Currently running" bullet that went two
releases stale while telling the reader to update it.

## Current delta

- Base: upstream tag `v1.17.1`, plus `upstream/main` @ `f85cc12` merged on 2026-12-18 (`4be75b3`)
  so the tree also carries the four commits upstream shipped *after* the tag. Bases v1.17.0 /
  v1.16.0 / v1.15.x remain ancestors of this branch.
- Delta vs `v1.17.1`, `mnemory/` only — **16 files, 3246 insertions / 134 deletions**:
  `api/fsck.py`, `api/memories.py`, `api/schemas.py`, `categories.py`, `config.py`,
  `consolidation.py`, `fsck.py`, `llm.py`, `logsink.py`, `maintenance.py`, `memory.py`,
  `output_guards.py`, `prompts.py`, `server.py`, `storage/vector.py` — plus `healthcheck.py`,
  which is upstream's (§8), not ours.
- Fork-only delta, vs `upstream/main` (`f85cc12`) — **15 files, 3201 insertions / 134 deletions**:
  the list above without `healthcheck.py`. Quote this number when the question is what *we*
  change rather than what the tree contains.
- Whole-branch delta including `deploy/`, `docs/`, `tests/` and `benchmarks/`, vs `v1.17.1`: 67
  files, ~19.0k insertions / 208 deletions. Re-measure both with
  `git diff --stat v1.17.1..mn-deployed`.
- **Authoritative diff: `deploy/deployed-vs-v1.17.1.diff`** (~4450 lines) — applies clean on a
  pristine `v1.17.1` checkout (`git apply -p1`: 9 whitespace warnings, no rejects) and the result
  is byte-identical by md5 across all 62 files under `mnemory/`. Last regenerated and re-proven
  2026-12-18 at `4be75b3`. After any delta change, regenerate with
  `git diff v1.17.1..HEAD -- mnemory/` and re-run that md5 walk before trusting it.
- `deploy/deployed-vs-v1.17.0.diff`, `deploy/deployed-vs-v1.15.1.diff`,
  `deploy/deployed-vs-v1.15.0.diff` and `deploy/local-patches.diff` are **historical** — they
  describe earlier bases and will not apply to the current one.

## What each patch does

### 1. Consolidation reliability (`llm.py`, `consolidation.py`, `storage/vector.py`, `maintenance.py`)
Root cause: consolidation ran 10 notes per batch with `max_tokens=16384` against the small local
extractor; the JSON reply was cut at the token limit, parsing raised `ValueError`, the session was
stamped `consolidation_state = "failed"` — and a failed session was never re-scanned, so notes
silently stopped consolidating.
- `llm.py:366` `salvage_json_objects(text, key)` — recovers complete fact objects from a reply
  truncated at `max_tokens`.
- `consolidation.py` — queue-based batches, halve-and-retry on unparseable output, re-queue of raw
  memories no fact references (max 2 attempts, `attempt_count`), plus a normalized-text dedup guard
  before write (small models re-emit the same fact on each re-queued pass).
- `storage/vector.py` — `claim_consolidation` accepts `"failed"`, **and** the maintenance scan must
  *offer* failed rows. See §5: upstream v1.15.1 moved that scan and dropped the state again.
- `maintenance.py` — a failed session is due work, not a dead end.

### 2. fsck reliability (`fsck.py`, `prompts.py`, `memory.py`, `api/*`)
- `fsck.py` `_FSCK_MAX_TOKENS` / batch ceilings + per-pass ceilings, `_parse_llm_json()` salvages
  complete issues from a truncated dedup/quality reply and never raises (a bad batch is skipped, the
  scan continues). Truncation recovery is wired at all three salvage call sites.
- fsck quality/dedup detection: no-op findings (the model proposes the metadata it was just shown)
  and stale targets (deleted/changed since the scan snapshot) are suppressed, which is what stopped
  the permanent ~59-row "misclassified" pile.
- `prompts.py` fsck schemas: `memory_id` gets `"pattern": "^[0-9]+$"` + `maxLength`, id arrays get
  `minItems`/`maxItems`. llama.cpp structured output accepts `pattern`. Prevents unresolvable-ID
  drops that silently discarded ~10 fixes per auto run.
- `memory.py` — `remember` dedup candidate pool `limit=10` (was 5).
- `prompts.py` dedup decisions — SKIP bias, content-hygiene rules, empty/missing-text backfill from
  the Stage-1 fact (marked `LOCAL-PATCH`).

### 3. Auto-fsck coverage (`maintenance.py`)
`include_raw=True` so the periodic fsck sees raw memories, not only consolidated ones. Since
v1.15.1 the **incremental auto path runs inside upstream's `_run_fsck_worker`**, so the flag lives
there (one site), and the manual run-now site keeps `include_raw=True, incremental=False`. Both
sites now also log `skipped=` / `superseded=` — `apply_check` returns them and the old log line
swallowed them, which is how 71 stuck rows stayed invisible.

### 4. Write-time noise guards (`output_guards.py`, `categories.py`, `api/`)
`output_guards.py` (new, 896 lines) refuses junk at extraction: meta-observations ("user was
reminded to…"), greeting narration, meta-indexicals, date echoes, quote fragments, speech-act
laundering across roles, and ASCII/typographic punctuation blind spots. `categories.py` tolerates
invented categories the small model emits instead of dropping the whole fact. Log-only by default;
gated so it can be flipped to enforcing per deployment.

### 5. Merge notes — upstream v1.15.1 (2026-10-19, commit `38211f1`)
Upstream "improve memory lifecycle cleanup and maintenance reliability". Merged 2026-10-20; the
nightly CI had correctly refused (run 39372920022, conflict, old image kept serving).

**Conflict** — `maintenance.py`: upstream routed the auto fsck through a new `_run_fsck_worker`
(lifecycle telemetry even if the await is cancelled). Resolution keeps their wrapper and carries our
`include_raw=True` into it.

**Regression caught** — upstream replaced `scan_consolidation_candidates()` with the paged
`SessionSummaryStore.maintenance_page()`, whose due-work filter selects **only `"idle"`**. Failed
sessions are still stamped by `consolidation.py` (5 sites); `update_consolidation_state` neither
re-arms them nor stamps `maintenance_next_at`, and `diagnose_maintenance` "never changes lifecycle
state". Under the new scan a failed session is permanently invisible — i.e. §1's bug returns,
silently. Fix: `"failed"` added to the due + diagnostic filters and to `_run_consolidation`'s
post-hydration gate. `scan_consolidation_candidates` still exists but is now **dead code in the
product path** (only tests call it) — do not "clean it up", it documents the old contract.
Guard: `tests/test_fork_failed_session_eligibility.py`.

**Independent same-bug fixes, now from both sides** (keep ours; upstream's is also merged):
- Upstream fictionalised the few-shot examples that were real user data (Malibu/Stephen
  King/Kurilian Bobtail cat, the "2.5 fields" exchange, the 2015 Skoda Octavia, and the
  `project:domecek/…` category example). Same class as our `fix(prompts): stop few-shot examples
  leaking as user facts` and the metadata-leak fix.
- Upstream now skips fsck operations already `committed/skipped/superseded` at apply time and
  narrowed `allowed_statuses` to `("planned",)`. Ours suppresses the same pile at detection time.
  Complementary.
- Upstream added `include_vectors=False` on the fsck scroll, batched `get_dense_vectors` in 256-id
  chunks, and a `1e-7` float32 tie margin on duplicate search (both call sites take
  `search_by_vector_ids`, which is the overload that accepts `score_threshold`).

**Qualification** (deployed image, Python 3.13, embedded Qdrant, non-E2E):
`1735 passed, 20 skipped, 80 deselected, 4 failed`. All four failures pre-date the merge on a
parent — none were introduced here:
- `test_fsck::test_duplicate_prompt_includes_metadata_tags` (fork) — upstream test asserting the
  pre-patch prompt shape. Fork commit `5fe0193` intentionally stopped emitting `type: fact` tags in
  the duplicate prompt because that metadata leaked into stored memory text. Stale expectation, not
  a live bug; either update the test or re-add the tags without the leak.
- `test_fsck::test_apply_delete_skips_not_found` (fork) — failing pre-merge too, untriaged.
- `test_prompts::test_add_action` (fork) — `pinned=True` comes back `False` from
  `parse_extraction_response`; failing pre-merge too, untriaged.
- `test_resource_audit::test_threshold_keeps_all_ties` (**fails on pristine v1.15.1 here**) —
  embedded-vs-server Qdrant float32 threshold semantics; upstream qualified against server Qdrant.
Zero merge-induced regressions.

### 6. Merge notes — upstream v1.16.0 + v1.17.0 (merged 2026-12-07, commit `4fc2b99`)

Upstream shipped v1.16.0 and v1.17.0 while this branch sat on v1.15.3; CI merged
v1.16.0 on 2026-11-22 (`9410138`) and then refused v1.17.0 twice a day since. The nightly merge step refused both runs (47723059687, 47732639593)
and kept serving the last good image — the designed behaviour, not an outage.

What upstream brought: **v1.16.0** opt-in verbatim assistant memories, and `find_memories` no
longer hides memories behind an unparseable generated date range (issue #21 follow-up).
**v1.17.0** first-class support for self-hosted open-weight servers (vLLM / Ollama / llama.cpp /
LM Studio / TEI): a `LLM_MAX_TOKENS` config knob, `extra_body` pass-through, and adaptive retries
that drop or rename a parameter the provider rejects (issue #24 is the dedup half).

**Conflict 1 — `llm.py generate(max_tokens=...)`.** Upstream replaced the hard-coded `16384`
default with `int | None = None`, resolved to `config.max_tokens` (`LLM_MAX_TOKENS`, default
16384), and routed the generic call sites through that value. The merge first moved the fork's
2026-10-07 ceiling into the `config.py` default; §7 corrected that split — `config.py` keeps
upstream's `16384` and the image carries `ENV LLM_MAX_TOKENS=12288` in `deploy/Dockerfile.image`,
because 12288 is a property of one llama.cpp profile rather than of this codebase. Same KV-pool
arithmetic as §1.

**Conflict 2 — `prompts.py parse_dedup_response()`.** Upstream forgives a stray `target_id` on
SKIP and backfills empty SKIP text from the Stage-1 fact, but still returns `[], set()` for an
**ADD that carries `target_id`**. The justification written here at merge time — that
`DEDUP_SCHEMA` requires the field on every decision, so nearly every ADD carries one — was
**wrong and is retracted**: the schema types `target_id` as `[string, null]` and prescribes
`null` for ADD, so conforming output never trips upstream's reject. What does hold is empirical:
the 4B extractor disobeys often enough to have logged 291 fail-closed hits in a week, and
upstream's reject discards the entire reply. The resolution committed at `4fc2b99` kept the
fork's lenient branch; §7 replaces it.

**Diverging test contract.** Upstream added `test_dedup_parser_rejects_add_with_target`,
asserting the reject this fork does not implement. It was renamed on the merge; §7 renamed it
again to `test_dedup_sole_stray_add_falls_back_rather_than_failing_closed`, with
`test_dedup_stray_target_does_not_cost_the_batch` beside it. If either fails after a future
upstream merge, upstream has re-tightened this path — re-read §6 and §7 before adopting theirs.
`test_llm.py::test_fixes_parameter_named_in_reasoning_model_error` asserted a literal `16384`; it
now asserts `LLMConfig().max_tokens`, which is upstream's value again.

**Qualification** (OpenTerminal container, Python 3.12, embedded Qdrant, non-E2E):
`5 failed, 2018 passed, 20 skipped, 80 deselected`. Pre-merge `mn-deployed` in the same container:
`5 failed, 1929 passed` with an **identical FAILED list** — the 89 new upstream tests all pass and
nothing regressed. The five are the four listed under §5 plus
`test_trusted_semantic::test_two_instances_serialize_distinct_paraphrases`, which also fails on
pre-merge `mn-deployed` here: it needs the sparse-embedding model the deployed image carries and
this container does not (`Sparse embedding failed` in the captured log). Environment, not code.

### 7. Post-merge review — 2026-12-07 (commit `a373eeb`)

An independent review of `4fc2b99` by Claude Code 2.1.337 (`claude -p`, Claude Pro account, run
against a throwaway worktree containing only this repo; the brief told it to distrust §6 and the
commit messages and judge the code). Verdict: merge mechanics sound, nothing lost from either
side. It then turned up four real problems, all in how this fork wires or explains its own choices.

- **fsck pass ceilings ignored `LLM_MAX_TOKENS`.** `_FSCK_MAX_TOKENS`,
  `_FSCK_DEDUP_MAX_TOKENS` and `_FSCK_METADATA_MAX_TOKENS` were passed verbatim, so the knob
  upstream added in v1.17.0 for exactly this purpose never reached them. `fsck._clamped(hard_cap,
  configured)` now lets an operator shrink a pass ceiling and never inflate it. Values are
  unchanged at the default, so this is behaviour-neutral today. The `test_fsck` fixture had to
  carry a real `config.llm.max_tokens` rather than a bare `MagicMock` — 33 tests failed on the
  comparison before that was fixed.
- **A stray-target ADD is no longer silently accepted, and it is not simply rejected either.**
  Straight rejection would leave a reply with nothing decided when that ADD is the only decision,
  and `memory.py` fails the whole remember call closed in that case — the 2026-10-30 outage this
  parser was loosened for. `tests/test_dedup_budget.py::TestStrayTargetTolerance` is what caught
  that; it is a guard worth keeping. The parser now *defers* the decision (keeps the fact out of
  `decided_indices` so `config.memory.dedup_undecided` handles the ambiguity, default `add`) and
  falls back to storing plain ADDs only when every decision in the reply was malformed this way.
  Strictly between upstream and the previous fork behaviour, and it cannot lose a batch on this
  one field.
- **The 12288 ceiling moved from code to image** — `config.py` restored to upstream's `16384`,
  `deploy/Dockerfile.image` sets `ENV LLM_MAX_TOKENS=12288`. See Conflict 1 in §6.
- **`salvage_json_objects()` could anchor inside reasoning.** `_clean_response` strips only a
  *leading* DeepSeek-style reasoning block, so a reply that puts prose before its reasoning leaves
  a key named inside that reasoning visible to the array search. Salvage now works on the tail
  after the last block, matching what the non-salvage parse path already did. Regression guard:
  `tests/test_llm.py::TestSalvageReasoningBlocks`.
- **Three claims the code contradicts were removed** from comments: that every `generate()` caller
  passes the ceiling explicitly (fsck does not), that consolidation carries an 8192 ceiling (it has
  no explicit ceiling and that number appears nowhere in the tree), and the `DEDUP_SCHEMA` claim
  retracted in §6.

Reviewer limits, so this section is read correctly: it could not run the suite — `pytest` required
approval that `-p` mode cannot grant — so its runtime claims were code-only, and it was pointed at
`4fc2b99`, which predates the docs commit, so its "DEPLOYED.md is stale" finding was an artifact of
my setup rather than a defect. Everything above was re-verified locally.

**Qualification** (same container, non-E2E): `5 failed, 2021 passed, 20 skipped, 80 deselected` —
the same FAILED list as §6 plus three new tests. `deploy/deployed-vs-v1.17.0.diff` regenerated and
re-proven byte-identical across all 61 files under `mnemory/`. `ruff check` on the touched files
reports the same four findings as its own baseline; no new lint debt.

### 8. Upstream merge — 2026-12-18 (commit `4be75b3`)

Upstream shipped four commits after the `v1.17.1` tag: `5516978` (image health check now probes
`MGMT_PORT`/`MCP_PORT` through a new `mnemory/healthcheck.py`, issue #27), `33724a1` (docs point
at the public Cognis images), `bc48ee5` (npm plugin patch bumps) and the PR #28 merge `f85cc12`.
Merged as an ordinary `git merge --no-ff upstream/main`: no conflicts, only an auto-merge of
`docs/configuration.md`, and nothing under `.github/workflows` — so the strip-before-push step
described below did not apply. Qualification in the OpenTerminal container: `6 failed, 2025
passed, 20 skipped, 80 deselected`; the pre-merge tree in the same container gave the same FAILED
list, and the five new `tests/test_healthcheck.py` cases all pass. `deploy/Dockerfile.image` still
ships no `HEALTHCHECK` on purpose, so `healthcheck.py` is inert here until that changes — it is
upstream's file, do not "clean it up".

This merge surfaced two things, both fixed in later commits on this branch.

- **A sixth red test appeared, then was resolved.** `test_ghcr_workflow_contract` went red because
  the merge brought upstream's copy of that test (which asserts the dynamic
  `ghcr.io/${{ github.repository }}` tag) but the strip left this branch's older `docker-publish.yml`
  (which pins `ghcr.io/fpytloun/mnemory`). That is the strip working as designed, not a code
  conflict — the workflow is inert here (fires on push to `main`, and `main` carries no
  `docker-publish.yml`). Fixed forward by pointing the one assertion at the branch's own kept copy
  with a `FORK DIVERGENCE` note, so a future merge that lands `github.repository` in *this* branch's
  workflow fails the test loudly instead of silently. The suite is back to the five known failures.
- **The publish gate was version-tag-only.** It keyed on `docker manifest inspect $IMAGE:$VERSION`
  succeeding, so `4be75b3` initially needed a `rebuild=true -f tag=v1.17.1` dispatch. Replaced (see
  the gate section under Build + deploy) with a revision comparison, which is the general fix for the
  case that dispatch was a one-off workaround for.

## Build + deploy

`deploy/Dockerfile` is the deployed overlay (`FROM mnemory:base`, `COPY mnemory/`,
`pip install --no-deps .`). The GHCR image is built by `.github/workflows/mnemory-ghcr.yml` on
branch `mn-deployed`: it merges the newest upstream tag if it is not already an ancestor, then
builds and publishes `latest` + the version tag **unless** the published image for that version was
already built from the current branch tip (the gate reads
`org.opencontainers.image.revision` off the published manifest's config blob and compares it to
`git rev-parse HEAD`; `rebuild=true` overrides it). Watchtower recreates the container on a newer
`latest` digest. Scheduled at 18:30 and 20:30 UTC (two slots because GitHub delivers `schedule`
events to this account up to ~5h late — measured 2026-10-21..27 and written into the workflow
comments); both land before the 04:00 Europe/Amsterdam Watchtower poll, which reads `:latest` at
03:00 UTC.

**Both workflow copies carry the gate.** A `schedule` run executes the step logic from the default
branch's copy (`main`), *then* checks out `mn-deployed`; a `workflow_dispatch --ref mn-deployed`
runs this branch's copy directly. So `main`'s and `mn-deployed`'s `mnemory-ghcr.yml` must stay
byte-identical or the nightly and the manual path evaluate different rules. They are identical as
of this commit; re-check with `git diff fork/main:…ghcr.yml fork/mn-deployed:…ghcr.yml`.

To reproduce production from this branch:
```
git checkout v1.17.1 && git apply deploy/deployed-vs-v1.17.1.diff   # reproduces the deployed tree
# or simply: git checkout mn-deployed   (the branch *is* the current base + delta)
```

Manual build/publish when the schedule must not wait:
```
gh workflow run mnemory-ghcr.yml --repo magikfly/mnemory --ref mn-deployed \
  -f rebuild=true -f tag=v1.17.1
```

### The publish gate, and why it reads the revision (2026-12-18)

The gate used to skip on `docker manifest inspect $IMAGE:$VERSION` succeeding — i.e. keyed on the
upstream **version tag** alone. That was correct for the case it was written for (a new upstream
release always brings a new tag name, so releases were never actually missed — run `48499153856`
merged and published v1.17.1 on 2026-12-10 with no manual dispatch). But it silently swallowed the
other case: a **fork-side** commit between two upstream releases leaves `pyproject.toml` at the same
version, the tag still "exists", and every nightly exited without building. That is exactly how the
2026-12-15 commits sat unpublished for three days behind an image built from `eb2c7ed`.

Now it skips only when the published image for `$VERSION` was built from the current branch tip.
`rebuild=true` still forces a build. The probe is two anonymous registry GETs (token exchange +
manifest + config blob), not a pull — the image is ~600 MB and nothing here needs its contents.
Two failure modes cost you nothing but a wasted build and are worth knowing:
- **`curl -L` is mandatory.** GHCR answers a blob GET with a 307 to a CDN; without `-L` the body is
  empty and the revision reads as missing. Caught here 2026-12-18 — the first cut of this gate
  rebuilt every nightly until `-L` was added.
- The probe **fails open**: any inconclusive read (token fails, no manifest, no config digest, no
  revision label) sets `skip=false` and emits a `::warning`. A redundant build is cheap; a silently
  stale deploy is not. If it ever rebuilds every night with a warning, the probe — not the code — is
  the thing to fix.

Upstream CI files never enter a pushed merge: the merge step resets `.github/workflows` to this
branch's own state before committing (since 2026-11-16). Why, measured: GitHub rejects a push whose
ref update creates or updates a workflow file unless the pushing token holds `workflows` permission,
and `MERGE_PUSH_PAT` does not. Upstream v1.15.3 added `openclaw-test.yml`; the merge was clean and two
nightly runs still died on the push (43772815541 / 43779062886). The gate reads the ref diff, not every
introduced commit - verified the same day by pushing a stripped merge with a workflows-less GITHUB_TOKEN
(run 43866468651, 5 commits introduced, accepted). Consequence: upstream edits to their own workflow
files never land here, so copy one in by hand if it is ever wanted. Patch the copy on `main` in the same
breath - schedules and dispatches read the workflow from the default branch, the build reads this one.

Rollback point for the v1.15.1 merge: tag `backup/pre-v1.15.1-merge` (= `b710b98`).

## Not deployed

Branch `mn-fork` (commit `3bb9753`) carries the Open WebUI **filter** provenance patch (`deployed/`
dir: baseline + mn-fork filter, patch, test, deploy script, `PATCHES.md`, `build_fork.py`). It
changes how recalled memories are labelled in the chat prompt — staged, tested locally, **not
applied to the OWUI function DB** and not in the image.

## 2026-10-27 - retrieval seam + TTL reaper (commit 2493941)

Patched files touched by this change, for upstream-merge conflict resolution:

- `mnemory/memory.py`
  - `find_memories(score_threshold=None)` - a caller threshold now wins over
    `SEARCH_SCORE_THRESHOLD`; that constant is vector-calibrated and was being
    applied to rerank rubric scores after the score field was overwritten.
  - the rerank stage keeps candidates the LLM omitted (score set to the floor,
    ranked last) and logs the omission, instead of deleting those memories.
  - `list_categories` scan cap 1000 -> 20000, with a warning if it ever clips.
  - `_get_available_categories` scan cap 1000 -> 20000, same warning.
  - `delete_all_memories` artifact-cleanup enumeration 1000 -> 20000, same.
- `mnemory/fsck.py` - new `_phase_ttl_reap()` (deterministic, consumes no LLM
  budget) called from `run_check` after the quality phase. It holds pinned
  rows, rows cited as evidence by a live memory, and fact/preference types.
- `mnemory/api/schemas.py` - `FindMemoriesRequest.score_threshold` and
  `SearchMemoriesResponse.stats`.
- `mnemory/api/memories.py` - the `/find` route forwards the threshold and
  returns the stats block.
- `tests/test_fork_rerank_seam.py` - new guard suite (10 tests).

If upstream rework touches `find_memories`, the rerank scoring loop, or the
fsck phase sequence, re-read this section first: those three behaviours
regressed silently and were only caught by instrumentation.
