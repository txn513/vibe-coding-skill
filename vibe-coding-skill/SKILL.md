---
name: vibe-coding
description: Vibe Coding project-governance skill covering discovery through retirement. Every git commit must use vibe commit (Rule 53 — mandatory review + verify gate). Use when the user describes an idea, change, defect, refactor, delivery problem, or project status question and Codex should translate it into the appropriate workflow; initialize or onboard projects; create and validate intents, designs, specs, plans, prompts, reviews, evidence, releases, changelogs, and retros; enforce risk-, role-, dependency-, Git-, and version-aware gates; migrate workflow schemas; diagnose integrity; summarize multiple projects; or evolve project-local guidance without adding project-specific knowledge to the skill.
---

# Vibe Coding

Guide delivery with a small project-local governance layer. Keep business,
architecture, security, and technology decisions in the project, never here.

## Interaction Contract

Accept natural-language ideas, defects, changes, or status questions. The user
does not need to know commands, statuses, templates, or task decomposition.

1. Inspect the repository and `.agents/` state.
2. Infer the current stage and risk.
3. Ask only for decisions that materially affect intent, scope, ownership, or
   risk.
4. Execute the next allowed step internally.
5. Report the artifact created, blockers, evidence, and next action.
6. **Stop before deepening (Agent self-check)**: before proposing another
   round on a topic whose last round was accepted, the Agent asks itself four
   questions: would the next output change an already-verified conclusion?
   is it driven by an observed failure or a concrete user need (not "might be
   useful later")? can the user already act on what exists? is there a
   specific beneficiary for the extra cost (runtime, rules, review time)?
   If all four are no, deliver now and record the rest as Out of Scope /
   follow-up (Rule 26). Run this unprompted — do not wait for the user to
   call a halt. Stopping means *done*, never *unverified*: an unmet
   Acceptance Criterion is unfinished work, not over-engineering. This is a
   self-check, not a gate; do not build a blocking rule or probe for it.

<!-- ENFORCE: id=IC6, hook=before_agent_start, action=inject_prompt, message=提出下一轮深化前自查四问：会改变已验证结论吗 / 有真实失败或具体需求吗 / 现有产物已可交付吗 / 增量成本有具体受益方吗 全否则立即交付 余项记 Out of Scope 或 follow-up；停即 done 非未验证；AC 未验证完不适用（详见 SKILL.md Interaction Contract #6） -->

7. **Close your own debts in the same round (Agent self-check)**: when you
   find a debt that *you* created — a follow-up tag you wrote, a TODO you
   left, a record file you were supposed to create, a regression you
   introduced, evidence you recorded wrong — close it in this round. Do not
   repackage it as a `should I do A, or also B?` menu and hand the decision
   back to the user. Report what you did, how to recompute it, and what
   remains.
   This item is the ownership clause of item 3 made concrete. The test: can
   the **owner field be filled with the Agent itself**? If yes, do not ask —
   finish and report. If no (someone else's debt, or genuinely new work),
   asking is correct.
   **Boundary against item 6**: a *debt* is a commitment already written down
   (a follow-up tag, a TODO you left, a record you owe, a wrong claim you
   made). *Deepening* is a new possibility nobody asked for. Close the first
   now; record the second as Out of Scope / follow-up and deliver (Rule 26).
   Closing a debt never authorizes touching another owner's code or widening
   scope.
   Self-check only — do not build a blocking rule or a probe for it: "did it
   ask?" is not mechanically observable, and a keyword gate over `要不要 /
   建议` would fire on every review and retro. Anti-pattern (measured
   2026-12-06): found 7 follow-up tags with no spec file, wrote "leaving these
   will mislead the next person", then asked "minimal close-out, or open a
   backlog spec too?" — the owner answered "if I had not asked, would you
   simply not do it?".

If intent is unclear, use discovery before creating a spec. If the project is
not initialized, initialize a new project or onboard an existing repository.
After onboarding or resuming a project, diagnose workflow integrity and provide
one prioritized next action with its reason and blockers. Do not dump a generic
checklist when one governed action is sufficient.

When the user says `Vibe 复盘这个问题` or an equivalent phrase, treat it as a
project retrospective trigger. Reconstruct the issue from the current project's
specs, evidence, reviews, retros, rules, and relevant docs; then produce two
outputs:

1. project-local updates for the current repository
2. Skill upgrade candidates, but only after classifying each finding as
   `project`, `governance`, or `external`

Project-local learnings should be written back in the current project first.
Only generalized governance findings may be promoted into the Skill after a
boundary check.
When such candidates exist, the Agent may proactively ask a short confirmation
question such as `发现 2 条可能的 Skill 治理升级候选，是否应用？`, but it must
not modify the Skill core until the user explicitly confirms.
When the current issue can be mapped to a concrete spec, prefer executing the
project retrospective action for that spec. The canonical action is:
`python3 scripts/vibe.py retrospective <project_root> <spec_name>`.
If the target spec is ambiguous, ask only for the missing spec or bug identity.

During a retrospective, classify the primary failure mode before proposing a
fix. Prefer a small, reusable taxonomy:

- single-point verified, composed path missing
- steady-state verified, time-state missing
- happy-path verified, degradation-path missing
- component capability exists, routing or selection wrong
- rule exists, but is not bound to a gate or command
- evidence exists, but does not prove the claimed behavior

If none fit, state the mismatch explicitly instead of forcing a category.

## Minimal Workflow

```text
Discover → Spec → Plan? → Execute → Verify → Review? → Release? → Observe? → Done
```

Question marks are controlled by the risk profile:

- `low`: localized, reversible, and no durable contract or sensitive-state
  change.
- `medium`: normal user-visible or multi-module work.
- `high`: irreversible change, durable data/contract migration, privileged
  access, production infrastructure, or project-defined critical risk.

Default to `medium` when evidence is insufficient. Keep the low-risk path
short; do not manufacture artifacts for skipped gates.

Use design documents only when boundaries, contracts, data flow, migration, or
multiple implementation approaches need a durable decision. Do not create
artifacts merely because a template exists.

## CLI Entry (the bare `vibe` command)

Governance gates (R66 et al.) require the bare `vibe resume|status|next`
command form. The canonical invocation is `python3 <skill>/scripts/vibe.py`,
but when a bare `vibe` command is needed (gate compliance, batch scripts,
shell rc), install the official wrapper — **never hand-write one**:

```bash
python3 <skill>/scripts/vibe.py install-wrapper   # 或（wrapper 就绪后）: vibe install-wrapper
```

Hand-written wrappers are forbidden at any shared path (`~/.local/bin`,
`/usr/local/bin`, ...): whitelist `case` shims silently drop subcommands
(2026-11-01 incident: a 3-line shim overwrote the wrapper and broke
`advance`/`evidence`/`commit` for every other project on the host), and
unbacked overwrites are unrecoverable. The official wrapper forwards ALL
arguments, resolves the skill copy at runtime, and backs up before
overwriting. If you find an existing wrapper that whitelists subcommands,
reinstall via `install-wrapper --force` instead of hand-editing.

## Probing whether a spec was already implemented

`vibe status` / `vibe next` surface implementation traces automatically
(「做完没关」section, 2026-11-03). For manual probing (writing project rules,
investigating a single spec), use this exact form:

```bash
git log --grep="spec: <name>$" --grep="spec:<name>$" --oneline
```

Three non-negotiable details, each measured against real history:

1. **Both trailer forms must be matched** — `spec: name` and `spec:name`
   coexist (192 no-space commits measured in one project). Matching only
   one yields a false "0 hits" conclusion.
2. **Anchor at end-of-line (`$`)** — unanchored `spec: fix-twitter`
   matches `fix-twitter-image-download-and-cover` too (prefix collision).
3. **Multiple `--grep` flags are OR** — that is why one command covers
   both forms.

A hit means the spec owes a **closing pass** (re-verify, evidence, advance
the state machine) — never re-implementation. `vibe commit` additionally
warns when a business-code commit lacks the trailer, or when the trailer's
spec never entered in-progress.

### Brief output for per-turn agent loops (--brief, 2026-11-04)

On large projects the full render can be hundreds of lines. When you
only need the per-turn essentials (current spec / stuck gate / next
command), use `vibe status <root> --brief` or `vibe next <root>
--brief`: done/draft specs fold to counts, the hint tail collapses to
a top-5 warning digest + total, and all `<!-- vibe:* -->` machine
markers survive. Default output is unchanged; use it whenever you
would otherwise re-read the full render every turn (audit A1:
572 → 70 lines, 28,652-char single line eliminated on the reference
project).

## Core Rules

<!-- ENFORCE: id=R1, hook=agent_end, action=check_gates, message=确保所有 gate 通过后才确认完成 -->
1. Treat Agent output as a proposal until required gates pass.
2. Bind plans, prompts, evidence, and reviews to the requirement version,
   durable project policy, and relevant source snapshot.
3. Ignore mutable workflow status and role assignments when computing
   requirement/policy freshness; they must not cause false invalidation.
<!-- ENFORCE: id=R4, hook=tool_call, tool=bash, match=vibe(?:\.py)?\s+(verify|evidence), action=verify_commands, message=必须运行 workflow.json 配置的 verify 命令，没跑不能 record evidence -->
4. Execute configured project commands for mechanical checks. A written claim
   cannot replace configured command evidence.
<!-- ENFORCE: id=R5, hook=tool_call, tool=bash, match=vibe(?:\.py)?\s+next.*review, action=check_identity, message=review 必须与 builder 不同身份，禁止 self-review -->

<!-- ENFORCE: id=R5d, hook=tool_call, tool=bash, match=vibe(?:\.py)?\s+(advance.*review|commit.*--reviewed), action=block_same_session_review, message=review 必须用独立 session，推荐独立 subagent/session（Pi 主 Agent 用 reviewer subagent，其他 Agent 用自身 subagent）或 codex exec 启动 reviewer，禁止同一 session self-review -->

    5b. **Review session separation (hard gate)**: When advancing
    to review, the reviewer MUST be a different session or
    sub-agent from the builder. In Pi, the current session ID
    is detected from `PI_SESSION_FILE` / `PI_SESSION_ID`. If
    the last builder actor equals the current session, the
    advance is blocked. Non-Pi agents without session context
    are skipped with a warning (not blocked). To bypass in
    solo-session emergencies, use `--actor <identity>
    --role override_approver --reason "<why>"` (R67). There is
    no --future-session flag — it was documented here until
    2026-12-04 but never existed on any subcommand, so the
    documented escape hatch failed with "unrecognized
    arguments" exactly when someone needed it.

    5d. **Review must use independent session (hard gate)**:
    When executing `vibe advance review` or `vibe commit
    --reviewed`, the current session is checked against the
    builder session. If they match, the operation is blocked
    with the message: "Review 必须用独立 session。推荐用
    当前 Agent 是 Pi 时 `用 reviewer 评审 …` 委托独立 reviewer subagent；
    其他 Agent 优先用自身 subagent，或 `codex exec`
    启动独立 reviewer session。" This gate
    enforces the principle that
    the implementer cannot review their own code. Projects
    may configure `workflow.json.review.independent_session:
    false` to downgrade to advisory (warning only).

5. Validate actor and declared role. Separated roles (reviewer, releaser,
   observer) must use a different identity from the builder, and the spec's
   risk level determines which transitions enforce this. The set of risk
   levels that require identity separation is configurable per project via
   `workflow.json.review_separation.required_for` and defaults to `["high"]`
   so existing projects keep their current behaviour. New projects and
   projects that opt in can add `medium` (and, less commonly, `low`) to that
   list to require an independent reviewer on every review transition. The
   reviewer does not have to be a separate human; an independent sub-agent
   or a separate session of the same Agent qualifies, as long as the
   reviewer identity recorded in the review document differs from the
   builder identity recorded in the activity log. The Skill never assumes
   a specific sub-agent mechanism (Task tool, helper Skill, fresh session)
   — the project / Agent runtime picks whatever works in its environment;
   what matters is that the recorded identities are different. The advance
   gate refuses a transition when separation is required and not present.

   **Single-actor escape hatch (`--role override_approver --reason "..."`)**
   applies only when the project genuinely has no second human identity
   available. All three conditions must hold: (a) the role is exactly
   `override_approver` (explicit intent, not a typo for builder/reviewer);
   (b) the supplied `--reason` is non-empty so the audit trail survives;
   (c) the supplied actor equals `workflow.roles.override_approver` so the
   override cannot be forged by any identity that is not the configured
   approver. The other review-quality checks (verify evidence, snapshot,
   clean worktree, plan digest) still run — this is a narrower escape than
   `--force`, which skips every gate.

   **Discovery surfaces** so users do not have to read this rule first:
   (i) `vibe advance --help` epilog prints the bypass template with all
   three conditions; (ii) when the advance gate rejects a transition for
   same-identity separation, the error block lists the escape-hatch
   command with copy-paste-ready `--actor` / `--role` / `--reason`
   placeholders and the three preconditions. This mirrors the e6d40ed
   "discovery-by-help-epilog" pattern so the upgrade is visible without a
   rule lookup. Prefer the helper Skills (`vibe-coding-reviewer` /
   `vibe-coding-debugger` in a fresh session) whenever a second identity
   is reachable; reserve the override for solo work where no second
   session is feasible. `--force` remains the last resort for emergencies
   and is logged with `actor` + `role = override_approver` + `--reason`.
6. Require actor, `override_approver` role, and reason for every forced
   transition.
7. Archive replaced or superseded evidence and downstream artifacts. Stale
    `.agents/` artifacts that no longer participate in any active spec are
    surfaced by `doctor` and `next` but are only moved by an explicit
    `vibe archive-stale` invocation; the Skill never archives files silently.
8. Redact common credential-shaped values before persisting command output.
9. Keep retrospective learning project-local. Add only evidence-backed rules,
   mark them proposed until adopted, and prune stale guidance.
<!-- ENFORCE: id=R10, hook=tool_call, tool=bash, match=vibe(?:\.py)?\s+evidence[\s\S]*\bverify\b[\s\S]*\bpassed\b, action=check_bug_evidence, message=bug fix 必须有 reproduction + fix-regression 双向证据，缺一不可 -->
10. For bug fixes: require evidence that the bug reproduced before the fix and
    no longer reproduces after. When a bug is a regression from a prior change,
    mark the regression source; review the original spec's retro for root causes.
11. When a change can affect existing behavior, require regression coverage or
    an explicit equivalent verification path. Prefer adding the test with the
    fix rather than deferring validation to a later cleanup.
12. **Composed-path verification for fallback and cross-component flows**: When a
    flow contains multi-step fallback or degradation paths, or when validation
    spans multiple components or boundaries, per-function or per-level checks
    are necessary but not sufficient. The Agent must additionally verify a
    composed path:

    - For each fallback or degradation level: confirm it works independently,
      then confirm that failure of an upstream level actually routes execution
      to the intended downstream level, and that the terminal fallback remains
      usable when every higher level fails.
    - For each cross-component handoff (user choice, frontend branch, backend
      endpoint, adapter, fallback target): confirm the end-to-end path
      resolves the same request through every component involved, and that
      each critical handoff preserves the intended semantics, ordering, and
      authorization state.
    - For each multi-process link in the architecture (a reverse proxy, ingress,
      sidecar, message broker, or any role whose job is to forward traffic to an
      upstream process): plan the degradation path at spec-ready, not at verify
      time. The forwarder must surface a structured error (an HTTP 5xx with a
      JSON body whose `error` field carries a code and a message is the
      recommended shape) when the upstream is unreachable, instead of the
      forwarder tool's default 5xx + text/plain. Front-end error handling must
      distinguish "network / process unreachable" from "HTTP business error" so
      the user sees a domain-specific message, not the raw status code or the
      forwarder tool's default text. After the upstream recovers, the retry
      path must succeed immediately, without being blocked by stale
      front-end caches, CDN caches, or service workers. The Skill never
      assumes a specific forwarder implementation (dev-server proxy, ingress
      controller, service mesh, cloud load balancer), a specific error-code
      vocabulary, or a specific process-isolation mechanism (container, PID
      namespace, sidecar pattern); the project decides all three. The three
      states to verify follow the Rule 13 pattern: valid (upstream reachable
      and returning the expected response), degraded (upstream unreachable
      and the forwarder returning a structured error the front-end can
      render), and recovered (upstream back online and retry succeeding).
13. **Time-sensitive state requires three-state verification**: When behavior
    depends on time-sensitive or freshness-sensitive state such as cache TTL,
    token expiry, propagation delay, or refresh windows, verify at least three
    states: valid, expired or stale, and recovered after refresh or
    re-resolution.
14. *(Intentionally removed — merged into Rule 13 during re-organisation;
    the three-state verification pattern covers the prior guidance.)*
15. When a spec touches topics covered by Rule 12 (composed-path verification for
    fallback or cross-component flows) or Rule 13 (time-sensitive or
    freshness-sensitive state), the Agent must check whether the project's
    testing rules already define the verification method for those scenarios.
    The check fires at the draft → spec-ready transition, not at verify time,
    so missing testing rules are surfaced when the spec is cheapest to revise.
    If the relevant testing rule is still unspecified at either gate, the
    Agent must pause and either record the project-local rule or explicitly
    surface the missing rule as a blocker. The verify gate re-checks the same
    condition as a second-line defence, not as the first discovery point. In
    addition, when the project's `workflow.json` declares
    `risk_required_rules[<risk>]` (a list of rule stems that the project
    requires for specs of that risk), the spec-ready gate refuses the
    transition unless each declared stem exists as an adopted project rule
    under `.agents/rules/`. The Skill never assumes a specific rule filename
    such as `security.md`; the project's declared stems are the source of
    truth, so a project can require `["security"]`, `["auth", "pii"]`, or
    any other stem that matches its governance model.
16. During a retrospective triggered inside a project, the Agent must first
    attempt to update the project's own rules, docs, retros, or testing policy
    before proposing a Skill-core change. A Skill update is allowed only for
    the generalized governance remainder after project-specific detail has been
    stripped away.
17. `self_analyze` and project retrospectives may discover Skill-upgrade
    candidates automatically, but discovery is not authorization. They may
    surface candidates proactively, yet they must not change Skill-core files
    without an explicit user confirmation to apply them.
18. Treat generated project rules as `proposed` until explicitly adopted.
    Only adopted rules participate in prompts and context freshness.
19. Reset risk confirmation after every requirement amendment. Do not return
    to `spec-ready` until the risk level and reason are explicitly confirmed.
20. Classify every improvement as `governance`, `project`, or `external`
    before placing it. Only governance mechanisms may enter the Skill;
    project facts stay under the project's `.agents/`; external capabilities
    stay in project configuration or integrations. Never promote knowledge
    from one project into the Skill automatically; generic governance
    candidates require explicit human review and a boundary audit.
21. Do not silently expand into deployment orchestration, monitoring, issue
    tracking, or business-domain knowledge. Integrate external systems instead.
22. **Stage-transition gate**: Before advancing any spec's status, the Agent must
    run `vibe next` (or equivalent check) to confirm all gates for the target
    status are satisfied. After advancing, the Agent must run `vibe status` (or
    equivalent) to report the updated state. No status transition may happen
    silently without a preceding gate check and a following status report. When
    `vibe evidence <spec> verify passed` records a passing verification, the
    CLI prints a compact next-action hint summarising the spec's risk profile
    and remaining gates (review / release / observe). The hint is read-only
    guidance, never an implicit advance — review and observation gates must
    still be triggered explicitly. Before `vibe advance` runs the hard gate
    for the target status, the CLI prints a soft action checklist
    (missing evidence, high-risk reviewer-separation, dirty worktree, stale
    plan digest) and emits a `<!-- vibe:advance_checklist: ... -->` marker.
    The checklist is advisory only — the hard gate is the source of truth.
    Use `vibe advance --no-checklist` to suppress the checklist for
    emergencies; this is the same escape-hatch family as `--no-verify` and
    `--quick`.
23. **One active writer per spec**: Use one active writer per spec.
    Parallelize through separate specs or worktrees instead of adding
    distributed locking to this Skill.
24. **Inventory policy sources before proposing changes**: On existing
    projects, inventory policy sources before proposing changes. Existing
    project rules outrank Skill defaults. Do not infer semantic conflicts
    from keywords; record conflicts explicitly with sources, scope, severity,
    and resolution. Unresolved high-risk conflicts block affected specs from
    becoming `spec-ready`.
25. **Retrospectives must name the dominant failure mode**: Retrospective
    writeups should name the dominant failure mode in a compact, reusable way
    before listing fixes. Prefer the shared failure taxonomy when it fits so
    that later `self_analyze` runs can aggregate patterns across multiple
    retros.
<!-- ENFORCE: id=R25, hook=tool_call, tool=bash, match=vibe(?:\.py)?\s+retro, action=check_failure_labels, message=retro 必须引用 failure mode label，不能只写现象 -->
    25.1 **Failure mode labels are advisory triggers, not recovery playbooks**:
        When a retro names a shared-failure-mode label from the taxonomy
        (single-point verified / composed-path missing, steady-state
        verified / time-state missing, happy-path verified / degradation-
        path missing, component capability exists / routing wrong, rule
        exists but not bound to a gate, evidence exists but does not
        prove the claimed behavior), `vibe doctor` and `vibe next` may
        surface a corresponding recovery hint — but only when the project
        has explicitly adopted a project-local rule that addresses the
        label (Rule 18). The Skill never invents recovery playbooks from
        labels alone: that would cross the project/governance boundary
        (Rule 20) and would also leak project-specific knowledge across
        projects (Rule 9). Unlabeled failure modes are fine: state the
        mismatch explicitly instead of forcing a category, per the
        existing Rule 25 guidance.
26. **Out of Scope must be tracked**: Every entry in a spec's Out of Scope
    section must be tagged before the spec reaches `done` with one of:
    (a) included in this spec, (b) handed off to a follow-up spec with that
    spec's ID recorded, or (c) explicitly abandoned with no planned follow-up.
    Items tagged as follow-up that remain without a corresponding spec beyond
    one iteration cycle must be explained in the retro.
    **Storage-cleanup sub-rule**: When a spec introduces a new storage location,
    data path, database file, or serialization format, the Out of Scope section
    must also include cleanup, disposal, or deprecation of the previous storage
    location. The verify evidence must confirm the old location is no longer
    referenced by production code and, when applicable, that its data is
    migrated or the file is removed.
27. **User guide must stay current**: Whenever a new command, trigger, capability,
    or rule is added to the Skill, [references/user-guide.md](references/user-guide.md)
    must be updated to reflect it. The user guide is the user-facing reference
    for all natural-language triggers.
28. **Verify must include user-perceivable evidence**: For any feature spec
    advancing to `done`, the verify evidence must include at least one
    user-perceivable artifact in the real environment — a UI screenshot, live
    output against the running service, a recorded interaction, or an
    equivalent. Pure unit-test passes alone are not sufficient; the spec must
    prove the feature is reachable from the user-facing surface. Configurable
    behavior introduced by the spec (e.g. new env vars, feature flags, default
    values) must be exercised under a realistic configuration, not just the
    safe default that disables the feature. For acceptance criteria whose
    verb is "show", "display", "render", "include", "list", "expose", "呈现",
    "展示", "显示", "包含", "看到", "暴露", "可见", "字样", "字段值",
    "重新", "重置", "恢复", "变化", "卡在", "进度", "弹出", "关闭",
    "更新", "不再" or similar UI-presentation or state-change verbs, the user-perceivable
    evidence must be a UI-layer artifact — a real screenshot of the rendered
    surface, a Live HTTP response carrying the actual rendered HTML/DOM, a
    frontend component test that asserts what is visible, or an equivalent
    recording of the user-facing surface. A passing backend API test alone is
    never sufficient evidence for a UI-presentation AC, even when the API
    happens to return the data being shown; the AC promises what the user
    sees, not what the database contains. Specs that mix a presentation AC
    with an action AC in the same criterion must split them at spec-ready or
    verification time so each side carries its own evidence. This rule governs
    evidence *format* (what counts as proof) and applies independently of
    evidence *structure* requirements below.
    28.3 **Evidence must be re-runnable**: Beyond the per-AC reference and the
    fix-state anchor (Rule 25 advisory), the evidence artifact should include
    a command the reviewer can re-execute to reproduce the result. "Ran
    pytest" without the actual command, working directory, fixture, and expected
    output format is not re-runnable; the harness, not the agent, owns the
    verification loop (Voyager, SWE-bench Verified: external deterministic
    verification, not agent self-claim). When `record_evidence` accepts a
    `--command` argument the command is already captured automatically; for
    hand-written evidence that names a test or run without capturing the
    command, surface a non-blocking advisory reminding the author to attach
    the actual command line so a reviewer can reproduce the result. The
    advisory follows Rule 39 (default behaviour, opt-out).
    28.3b **Cited evidence artifacts must be persisted**: A command being
    re-runnable is not sufficient when the proof is a *runtime artifact* — a
    probe dump, a trace log, a generated report, a snapshot. If the evidence
    text cites an output (a `PASS`/`FAIL` verdict line, a count, a snapshot)
    that a script or probe produced, that output MUST be persisted verbatim
    under `.agents/evidence/<spec>/` (as a file or inside a fenced block in
    the evidence artifact). A verdict that exists only in a commit message or
    in prose is not independently reviewable: the reviewer cannot tell whether
    it was produced by the current code. Runtime artifacts MAY stay
    gitignored, but the specific copy used for this round's verification MUST
    be committed, annotated with the producing command and the time it was
    captured. Self-check: every filename mentioned in the evidence must exist
    in the evidence directory, and grepping the cited verdict token must find
    it there.
    28.3c **Counts and thresholds must be reproducible by the counting command**:
    Every number cited in evidence — a violation count, a row count, "N runs
    passed", a ratio — MUST be accompanied by the exact counting command and
    the raw line it parsed. Beware counting by keyword without anchoring to the
    record boundary: `grep -c "<word>"` also matches summary or header lines
    that contain the word, producing a systematic +1 (or worse). Prefer reading
    the tool's own reported figure (for example, its `N violations` line) over
    re-counting its output by grep. Corollary: an AC threshold must be derived
    from the measured value with margin, never rounded up to a neat integer — a
    guessed integer can be unsatisfiable once the real value is measured
    (measured 9, but written as "at least 10"). Self-check: for each number in
    the evidence, name the command that produced it and show its raw output. If
    the number came from memory or arithmetic on memory, it is not evidence.
28b. **Mock tests do not prove real network behavior**: When a spec
    modifies network request code (httpx, requests, aiohttp, urllib, fetch,
    or any HTTP client), the corresponding test files MUST include at least
    one test that exercises the REAL network behavior, not just mocks. Mock
    tests verify that the mock returns what you expect — they do NOT verify
    that the real API behaves the same way. Observed failure: a security fix
    for `_safe_request` had 1687 mock tests passing, but the real network
    call triggered TooManyRedirects because the mock never exercised the
    redirect chain. Enforcement: advisory only. `vibe commit` prints a
    Rule 28b advisory when the diff modifies network code and the test files
    only contain mock patterns (patch/Mock/MonkeyMock) without any
    real-network markers (@pytest.mark.integration, live_test, skipif
    network). Complements Rule 28: Rule 28 says "unit tests aren't enough",
    Rule 28b says "mock tests specifically don't prove network behavior".

29. **Sub-spec Intent reconciliation gate**: When a spec is decomposed into
    multiple sub-specs, the final sub-spec advancing to `done` must complete
    a reconciliation of the parent spec's Intent and Acceptance Criteria.
    Each parent-spec promise must be mapped to one of: (a) fully implemented
    with evidence reference, (b) explicitly out of scope with reason, (c)
    deferred to a named follow-up spec. The parent spec cannot be marked
    `done` until all promises are accounted for.
<!-- ENFORCE: id=R30, hook=tool_call, tool=bash, match=vibe(?:\.py)?\s+evidence[\s\S]*\bverify\b[\s\S]*\bpassed\b, action=check_per_ac, message=verify evidence 必须包含 per-AC 映射，不能只写总结 -->
30. **Verify evidence must reference spec clauses**: For any spec advancing
    to `done`, the verify evidence must indicate which acceptance criteria
    it satisfies. For low-risk specs, a brief note in the evidence description
    is sufficient. For medium and high-risk specs, evidence must include a
    clause-by-clause mapping of each acceptance criterion to the evidence
    artifact that proves it. Evidence that does not reference a specific
    criterion must not be counted as acceptance evidence. This rule governs
    evidence *structure* (how evidence maps to criteria) and applies
    independently of the evidence format requirement in Rule 28. New specs
    should use explicit `AC1`, `AC2`, ... labels so the gate can report missing
    coverage precisely.
31. **Context freshness before major actions**: Before creating a new spec,
    generating a plan, or advancing a spec past `spec-ready`, the Agent must
    check whether the project context is stale. If context freshness is
    uncertain, the Agent must run `vibe context-refresh` or equivalent before
    proceeding. Stale context must not be used to make governance decisions.
32. **Dependencies must be satisfied before implementation**: A spec with
    declared dependencies cannot advance to `in-progress` until all
    dependency specs have reached at least `released` status. If a
    dependency is blocked or stalled, the Agent must surface it as a
    blocker rather than skipping or softening the dependency. Exception
    (SKILL-PROPOSAL-20261026): a dependency written as `spec@<commit>`
    is an ARTIFACT dependency — satisfied mechanically when the commit
    exists, is reachable from HEAD (merged), and its message carries a
    `spec: <spec>` trailer. Use it only when the child consumes the
    parent's already-merged artifacts and shares no other state with
    the parent; NEVER declare a real dependency as `依赖: 无` to route
    around the gate.
33. **Auto-record progress before context switch**: When the Agent detects
    that the user is switching from an `in-progress` spec to a different
    task (e.g. a new bug, a new requirement, or a different spec), the
    Agent must first record a progress evidence entry on the current spec
    summarizing what has been completed and what remains, before proceeding
    with the new task. The user does not need to explicitly request this.
34. **Git must be initialized**: When the Agent detects that the project
    directory is not a git repository, it must prompt the user and offer
    to initialize git before proceeding with any spec creation, advance,
    or evidence recording. Many governance features (clean worktree checks,
    commit-based evidence, changelog generation) depend on git being present.
35. **Bind the current project before project actions**: Before answering
    `next`, `status`, `acceptance`, `retrospective`, `advance`, or any action
    that reads or writes `.agents/`, the Agent must identify the current
    project root from the active repository or an explicit user path. It must
    not reuse a prior project's context merely because the same Skill or Agent
    session was used earlier. If the active root differs from the previous
    session context, switch silently and report the bound project; ask only
    when multiple candidate roots are plausible or no project root can be
    determined.
36. **Evidence command semantics must be unambiguous**: When recording evidence
    with a captured command, Vibe-owned options that change evidence semantics,
    such as `--purpose` and `--configured`, must appear before `--command`.
    If one is captured after `--command`, fail fast and explain the ordering
    instead of executing the project command and recording misleading failed
    evidence.
37. **Retrospective claims need evidence discipline**: A retrospective may
    discuss process, planning, or collaboration without reproduction proof.
    But any claim that a bug, failed behavior, or regression existed must cite
    evidence such as an evidence path, command output, log, screenshot, or
    recorded interaction; otherwise it must be clearly marked as an unverified
    historical note before it is used to seed new bug work.
38. **Spec creation must surface project guidance early**: Creating a spec must
    show the bound project guidance sources, including AGENTS.md presence and
    adopted project rules, then run an initial draft validation report. This
    gives the Agent immediate feedback in draft instead of waiting for a later
    status gate.
39. **Model effort is advisory and vendor-neutral**: `next` recommendations
    may include a suggested model effort tier (`lite`, `standard`, `strong`,
    or `review`) with a reason and upgrade condition. The Skill must not hard
    code vendor model names. Concrete model mappings belong in project-local
    or user-local configuration and must remain advisory; they are cost and
    workflow guidance, not status gates.
48. *(Intentionally removed — merged into Rule 39 during re-organisation.)*
49. *(Intentionally removed — merged into Rule 39 during re-organisation.)*
40. **External UI design tools are adapters, not acceptance sources**: When a
    UI spec uses output from a design tool, screenshot, generated prototype,
    or manual visual brief, the Agent must convert that source into a
    project-local UI Design Contract or UI Redesign Contract before treating
    it as implementation guidance. Screenshots, generated HTML, and tool
    exports may be references or evidence, but they are not sufficient as the
    only requirement or acceptance source. The contract must record source
    artifacts, model capability, layout, component mapping, states,
    accessibility expectations, numbered `UI-AC` clauses, and an evidence
    plan. For redesign work, it must also declare preserve/replace boundaries
    and behavior regression risks. Tool-specific setup and credentials remain
    project-local or user-local; the Skill core only governs contracts, gates,
    and evidence mapping. A design adapter name must not be inferred as a
    visual style, component system, animation model, icon strategy, or design
    system. Project-local rules and AGENTS.md constraints outrank adapter
    defaults or model assumptions; if the project forbids a visual pattern,
    the contract must record that constraint and the design source must be
    interpreted within it.
41. **New UI projects should be design-guided before first implementation**:
    When initializing or creating the first implementation spec for a new
    project that has a user-visible UI, the Agent must surface a design-first
    path before coding: clarify product intent, primary user flows, screen or
    route structure, key UI states, and whether a UI Design Contract should be
    created. If the user names a design adapter such as Open Design, Penpot,
    Figma, screenshot, or manual brief, follow Rule 40 and convert that source
    into the project-local contract. This is an early workflow prompt, not a
    universal hard gate: if the user explicitly chooses a code-first spike or
    the project is non-UI, proceed with the normal workflow and record the
    tradeoff in the spec or intent.
42. **UI design iteration must be versioned, not overwritten**: Any request to
    iterate, refine, adjust, redesign, or continue from an existing UI design
    must be treated as a versioned design revision even if the user does not
    explicitly say "do not overwrite." When a UI Design Contract, UI Redesign
    Contract, design source, or visual direction is revised after an earlier
    version exists, the Agent must preserve the prior version or archive it
    before writing the new one. Each version must have a stable version ID
    such as `v1`, `v2`, or a project-defined equivalent, and the project must
    retain enough prior contract/source artifact history to roll back to a
    previous design version. The revised contract or amendment must record the
    baseline version, changed items, preserved items, abandoned items,
    rollback target, affected `UI-AC` or behavior acceptance criteria,
    implementation/spec impact, and updated evidence needs. If the design
    change affects a spec that is already planned, in progress, under review,
    or released, the Agent must use the normal requirement amendment or
    follow-up spec flow rather than silently changing design guidance.

    Implementation: `scripts/create_design.py` lays down a two-track layout
    for every design. The current pointer lives at
    `.agents/designs/<name>.md` and carries frontmatter
    `当前版本: vN | 历史版本: v1,v2,...,v{N-1}` plus a
    `<!-- vibe:design_version_pointer: current=vN history=... -->` marker.
    Each iteration writes a new `.agents/designs/<name>.versions/v{N+1}.md`,
    archives the prior pointer content as `vN`, and refreshes the pointer
    frontmatter. Rollback copies `<name>.versions/vN.md` over the pointer
    and rewrites the version fields; archives are kept. Legacy flat
    `<name>.md` files (no `当前版本:` line) are auto-migrated to v1 on the
    first iteration. The Agent must never `git rm` or overwrite a version
    file without writing a follow-up retro; the same Rule 53 commit-review
    discipline applies to design-version commits.
43. **Plan checkbox sync is advisory on spec advance**: When a spec reaches
    `review`, `released`, or `done` while its linked plan checkbox progress
    appears stale, the Agent must surface a warning and prompt to sync the plan
    or record moved/deferred tasks. Plan progress is advisory visibility, not a
    hard acceptance gate.
44. **Write specs must surface read-path impact**: When a spec introduces a write
    operation, a state mutation, a schema change, a new storage location, or any
    change that can be observed by an existing read path, the spec's scope
    section must list every read path that may be affected, or explicitly mark
    "no read path affected" with a one-line reason. The Agent must not leave
    this section empty or skip it. The list exists to make the cross-component
    handoff visible at spec-ready time so Rule 12's composed-path verification
    can be planned for, not discovered at verify. Whether a read path is
    actually affected is a project-specific decision; this rule only requires
    the spec to surface the consideration explicitly rather than rely on later
    verification to catch an implicit impact.
45. **Stale artifact archive is explicit, not automatic**: `doctor` and `next`
    surface stale `.agents/` artifacts (evidence for `released`/`done` specs,
    unreferenced rules, untouched `cancelled`/`superseded` specs) but never
    move them. The threshold for each kind is configurable in the project's
    `workflow.json` under `archive.thresholds_days`; the Skill default is
    conservative (evidence 90 days, rule unreferenced 180 days, spec untouched
    365 days). The Agent runs `vibe archive-stale <project_root>` to preview
    and `vibe archive-stale <project_root> --apply` to execute. The script
    never recurses into `.agents/archive/` and never deletes anything; archived
    artifacts land in `.agents/archive/<UTC-timestamp>/<original-relative-path>`
    with a `manifest.json` describing each move. This rule keeps archive a
    visible, reversible action: no implicit project-state mutation.
    46a. **Archive self-GC is explicit and reversible (A3)**: when
    `.agents/archive/` itself bloats (thousands of per-spec dirs), the Agent
    may propose `vibe gc-archive <project_root>` (dry-run preview) then
    `--apply`. It keeps the 50 most-recently-touched spec archive dirs and
    packs the rest into ONE `archive/gc/<stamp>-gc.tar.{zst|xz}` plus a
    manifest (spec → tar members). Functional dirs (`prune/`,
    `skill-upgrade-candidates/`, `changelogs/`, `migration/`, `reports/`,
    `discovery/`) and archive-stale timestamp dirs are NEVER packed; the
    tarball is verified member-by-member BEFORE any original is removed;
    `--restore <spec>` unpacks one spec dir back. Nothing is destroyed —
    packing is not deletion.
    46b. **Evidence is replayable, not just archived (B3)**: `vibe
    evidence-replay <project> <spec> [name]` re-runs the commands recorded
    in an evidence file (recovered from `$ ` lines whose digest reconciles
    with the `Command-Digests:` header — output noise cannot fake a match)
    and compares exit codes with the recorded `| Exit:` values. Verdict
    REPLAY_OK / REPLAY_DRIFT (rc 0/1; 2 = file missing). Output diffs are
    REPORTED but never affect the verdict — output normalization is
    project-specific. A `passed` evidence whose commands now fail is drift:
    the proof no longer holds. Sibling subcommand (not `vibe evidence
    --replay`) because the evidence recorder has four required positionals.
    46b-1. **Re-review carries memory and a narrower mandate**: `vibe review
    <project> <spec>` is DELTA BY DEFAULT when a decided prior round exists
    (2026-12-04: it used to require `--since-last`, so whether a re-review got
    the prior findings depended on the agent remembering a flag — a mechanism
    implemented as a language constraint). A delta round reprints that round's
    blocking findings, lists every
    「已修复/已删除/已刷新」claim made since then as a checkbox that must map to a
    hunk (an unmappable claim IS blocking — 8 of 13 rounds in one measured
    incident were exactly that), and narrows the mandate to「核验上一轮的每条
    blocking + 审查本次 diff」, explicitly telling the reviewer not to reopen
    design trade-offs the plan review already settled. `--full` forces a full
    round and MUST be used when the change outgrew local patching (rewritten
    implementation, scope moved): a delta chain cannot self-correct, because
    each round only looks at what came after the previous one. First round (no
    prior record) is full and silent. Explicit `--since-last` without a usable
    prior record still says so out loud — never silently.
    The prior findings are lifted from the material by parsing `BLK-<n>` lines;
    a blocking written as free prose is NOT recognised, and a material whose
    `- Blocking: N` count disagrees with what was parsed says so explicitly
    instead of reporting zero (2026-12-04: 8/8 decided materials on a real
    project had zero `BLK-` lines, so every re-review printed「上一轮没有记录
    blocking 条目」while the round had actually raised 3).
    46b-2. **A criterion that cannot go red proves nothing (B 类)**: `vibe
    probe <project> <spec> [--base <sha>]` reverts each changed runtime file in
    a throwaway `git worktree` (the working tree is never touched, uncommitted
    work included via a content sync), runs the project's verify command, and
    expects RED. Green after a revert = that change is covered by nothing —
    the fixture-that-always-passes shape. Verdicts: PROBE_BITE (rc 0) /
    PROBE_TOOTHLESS (rc 2) / PROBE_WEAK (all failures structural: ImportError,
    SyntaxError — code is referenced, behaviour is not asserted) /
    PROBE_NA_REFACTOR (rc 0: the spec declares `> 类型: refactor`, so
    behaviour is unchanged BY DEFINITION and staying green after a revert is
    the expected result, not a missing assertion — only the baseline runs) /
    rc 4 when it refuses to judge (red baseline, no runtime delta, or a
    baseline so old that "reverting" means reverting months of work). The
    exemption is keyed on the DECLARED type, never on the diff shape: a real
    behaviour change mislabeled as refactor is a false declaration (same class
    as 「已修复」with no matching hunk) and is the review's job; every skip
    leaves a `verdict=PROBE_NA_REFACTOR` marker, so the bypass is countable.
    `--record` writes the verdict
    into the pending review material; `record_review` re-checks that verdict
    against the current diff before accepting `approved`, so a probe cannot be
    run once and silently outlive the code it measured. The review material
    itself asks for the verdict and makes "回滚后 verify 是否仍绿" the first
    blocking item when it is missing.
    46b-3. **Rework is the only mechanical trace of a wrong approach (D 类)**:
    `vibe churn <project> <spec> [--base]` walks `git log -U0 -p --reverse` over
    runtime files and counts lines that were added INSIDE this spec and deleted
    later. CHURN_HIGH (rc 2) when rework ≥20 lines and ≥30% of additions, or when
    a single commit deletes ≥40 lines it had written earlier, or when one file
    is repaired by ≥3 fix-ish commits inside the same spec (the "add one more
    rule" shape, which leaves rework at 0 — measured: "为修 r1/r2 的『猜哪行算
    接线』不断加规则"). 16% of one
    measured incident was exactly that — a wrong approach patched three times,
    then deleted — and choosing "change the approach" one round earlier would
    have saved 2-4 rounds. The number is not a grade: legitimate refactors
    delete their own scaffolding. It exists to be attached to the decision
    question (「这轮是不是在给错的做法打补丁？」) in the review material, where
    the answer is still cheap.
    46c. **Digest cascade kills the re-record ceremony (C3)**: `vibe
    digest-cascade <root> <spec>` refreshes stale `规格摘要:` values in
    downstream plan/evidence/review to the current spec digest, appending
    a `vibe:digest-cascade` marker to every touched file. Dry-run default.
    ONLY for metadata/typo changes — if acceptance criteria actually
    changed, re-record evidence instead; the cascade marker makes every
    touched file reviewable. **Nothing calls this automatically** (2026-12-04
    correction): `spec_amend` archives evidence/reviews/plans on EVERY amend,
    so cascading first would be wasted work — the old sentence claiming
    "non-destructive amends cascade automatically" was a false promise and
    is here corrected. For a hand-edited spec, run `vibe digest-cascade ...
    --apply` explicitly; if acceptance criteria actually changed, re-record
    evidence instead.
    46d. **Governance latency is observable (D2)**: vibe records wall
    time of budgeted ops (next/status/commit/...) into
    `.agents/.cache/latency.json`; `vibe status` ends with a
    `⏱ 治理耗时:` line, with ⚠️ when an op exceeds budget (next > 5s).
    46e. **Rules triage separates gate fuel from experience (C4)**: `vibe
    rules-triage <root>` classifies `.agents/rules/*.md` — gate-bindable
    (skill scripts reference its R-D ids / ENFORCE hook / skill template)
    vs experience hints (nothing references them → `--apply` moves to
    `rules/references/` + INDEX.md). File-level granularity; mixed files
    are reported for manual splitting. Dry-run default.
    46f. **Gate honesty ratchet (D1)**: `vibe check-gate-honesty` runs
    registered probes — each constructs a deliberate violation and
    asserts its gate goes RED. `GATE_PROBES` in
    `scripts/gate_probe_ratchet.py` is the manifest: every NEW gate must
    register a probe (a gate absent from the registry is not probed).
    A probe failing means the gate rotted or its signature drifted.
    46g. **Permanently-red advisory gates are zero-signal cost (S1)**:
    `vibe gate-triage <root>` scans git hooks (`.git/hooks/`,
    `.githooks/`) for ADVISORY checks (`if ! cmd; then` bodies with no
    `exit`, or `cmd || true` / `cmd || echo`) and runs each
    project-local script once. rc != 0 ⇒ 常态红候选: a check that never
    blocks carries no information (P(red|problem) = P(red|clean) = 1)
    while still paying wall time on every commit. The tool is
    read-only — it NEVER edits hooks; `--print-patch` emits a
    ready-to-apply unified diff commenting the block out, and the
    PROJECT decides (demote out of commit stage, move to a
    once-per-spec review-stage run, and triage the finding backlog).
    Scripts resolving outside the project root are reported as skipped,
    never executed. rc 0/1/2 = clean / candidates found / usage error.
    46h. **Governance perf has a one-command baseline (S2)**: `vibe
    latency-audit <root>` encodes the cost-audit measurement protocol —
    per-command wall time as a min~max RANGE over `--runs` (never a
    single best run), output lines/bytes/longest-line, `.agents` tree
    composition per top-level dir, and a pure-I/O read baseline that
    separates disk cost from Python-layer cost. `--save` persists the
    baseline to `.agents/.cache/latency-baseline.json` (fingerprint-
    excluded, like all cache writes); `--compare` diffs against it and
    flags REGRESSIONS (>25% slower + 250ms grace, or >10% more output).
    Re-measurement discipline: audit before a change (`--save`), apply,
    audit again (`--compare`) — and per audit §6, faster alone is not a
    pass: pair it with `check-gate-honesty` to prove nothing went blind.
    Measure on an idle machine; the report says so too.
    46i. **Long runs must be observable, and green needs proof (S4)**:
    any test run expected to outlive ~5 minutes (or the tool timeout)
    must not be a single fire-and-forget command — a run killed at 16%
    leaves no summary, no failure list, and 30 wasted minutes. Either
    run it in a pollable background task or split it with `vibe
    long-run`: `split` cuts an explicit file list (never globs) into
    bounded manifests; `run` executes batches SERIALLY (local batches
    share DB/ports/tmp — parallelism is CI's privilege) persisting each
    batch's triple (log + exit file + file list); `validate` is the
    fake-green judge — a batch is evidence ONLY if its exit file is
    numeric AND its summary line matches AND no invalid marker (`no
    tests ran` / `INTERNALERROR` / `Traceback`) appears. `grep FAILED
    → 0` is NOT a pass; a missing exit file means killed, never green.
    `aggregate` is an alias — two names, ONE judge, so no second
    drifting judge gets written (the B2/B4 single-parser rule). Batch
    results are for reading failure lists only; characterizing a
    failure requires a single-file rerun. The judge is registered in
    `GATE_PROBES` (`s4_long_run_fake_green`): a killed-at-16% output
    must judge invalid and a genuine run must stay valid. Full
    protocol (split criteria, worktree baselines, metered-resource
    dispatch): `references/long-test-batch-protocol.md`.
    46j. **AGENTS.md is an entry point, not a rulebook (D3)**:
    governance prose that is identical in every project (阶段级约束 /
    测试有效性 / 逃逸路径 / 三道防线 / 项目级建议) lives in
    `references/agents-governance.md` and is read ON DEMAND via `vibe
    governance [keyword]`. The templates keep only: identity, how to
    run, where the rules live, three non-mechanizable judgements — plus
    the managed iron-law block. Reason: no gate can prove the agent read
    a 3,000-line file; inlining the same text that `SKILL.md` and the
    checks already carry buys nothing and buries the rule that mattered.
    Existing projects do NOT change automatically (`upgrade-agents` only
    adds missing sections, never deletes) — `vibe agents-diet <root>`
    reports which sections are verbatim boilerplate; `--apply` removes
    ONLY those (every line must be findable in the governance file) and
    backs up first. Any section with one edited line is reported as
    customized and left untouched: deleting a partially-customized
    section needs a human merge, not a flag. Measured on a mature
    project: 6.8% of its AGENTS.md sits under moved headings, 0.1%
    qualifies as verbatim — the remaining 93% is the project's own
    R-D rules, which this tool must not guess about. Two guards:
    template size is asserted in `tests/test_agents_diet.py`, and
    `doctor` now flags the OLD shape (still inlining 阶段级约束) instead
    of the new one.
46. **Stage-stall is observable, not blocking**: When a spec stays in the same
    stage longer than its risk SLA (default: low 72h, medium 24h, high 8h),
    `status` and `next` print a low-priority advisory listing the spec, current
    stage, and elapsed hours. The Skill reads the entered-at timestamp from
    `.agents/activity.md` (auto-written by `set_status` whenever status changes);
    specs without an activity entry are skipped because the Skill cannot reason
    about duration without a timestamp. The per-risk threshold is configurable
    in `workflow.json` under `stage_stall_sla`. The advisory never blocks
    advancement — `vibe advance` still runs as long as its own gates pass; the
    hint exists so the Agent notices a spec that has been stuck and can decide
    whether to advance, amend, or cancel it.

<!-- ENFORCE: id=R47, hook=tool_call, tool=bash, match=vibe(?:\.py)?\s+amend, action=check_prompt_version, message=amend 后必须 bump Prompt version，旧版本不能 commit -->
47. **Spec frontmatter must declare a Prompt version**: Every spec carries a
    `> Prompt version: N` line in its frontmatter (alongside `> 状态:`, `> 风险:`,
    etc.). `create_spec.py` writes `1` at creation; `spec_amend.py` bumps to
    `N+1` whenever the spec is amended. The version tracks the agent-facing
    prompt and plan context: when the underlying requirement changes, the
    version tracks that the agent's instructions are now anchored to a new
    requirement version. `doctor` emits a non-blocking advisory when a spec
    file is missing the line, and a second advisory when a spec has been
    amended in git history but the version did not bump — both are advisory
    only (Rule 39); the rule prevents silent prompt drift across amendments
    (12-Factor #1: own your prompts).

50. **Vibe output carries machine-readable markers for key decisions**: The
    terminal output of `vibe status`, `vibe next`, `vibe doctor`, and
    `vibe advance` wraps each material decision in an HTML comment marker of
    the form `<!-- vibe:<key>: <value> -->`. Recognized keys: `next_action`
    (the recommendation emitted by `next`/`status`), `next_target` (the
    spec the recommendation targets, when applicable), `status_summary`
    (spec count and recommendation summary at the end of `status`),
    `doctor_health` (`clean` or `issues` plus counts at the end of `doctor`),
    and `gate_verdict` (`pass`, `forced`, or `fail` plus the spec name and
    transition at the end of `advance`). Markers are backwards compatible
    because they are HTML comments — humans ignore them, and any consumer
    that does not know about Rule 50 sees the same natural-language output
    as before. Agents that want to parse vibe output should grep the markers
    before falling back to natural-language parsing (12-Factor #11:
    structured outputs, applied at the harness boundary rather than the
    agent-internal boundary).

51. **Bug fix scope declaration**: Any spec with `> 类型: bug` must carry
    a `## 修复范围 (Fix Scope)` section. The section is structured into
    three sub-parts and exists to defeat the recurring "fix only covered
    one of N instances" failure mode (12-Factor #4: small steps with
    external memory; the section is the memory, the spec is the step).

    1. **已修复位置** — every location the fix actually touches, with
       `path:line` and a one-line description of what changed. The list
       is positive: things the agent did, with evidence.
    2. **故意不改的相邻位置** — every adjacent location that looks like
       the same bug but was deliberately left alone, with a one-line
       reason. The list is negative-space: the agent must walk the
       candidate set, not just the chosen set, and must justify each
       non-fix. This is the half that catches "found but misjudged"
       failures like adding `require_login` to an OAuth entry point
       (the agent saw the endpoint but classified it as "needs auth"
       instead of "is the auth mechanism").
    3. **判断依据** — the standard the agent used to decide which
       locations belong to this bug (shared root cause / shared API /
       shared branch / shared auth context / etc.). Recording the
       standard lets the next agent or reviewer see whether the
       standard was applied consistently.

    `create_spec.py` renders the section as a placeholder for type=bug
    specs only (other spec types do not get the section, so the rule
    is non-intrusive). `doctor` emits a non-blocking advisory when a
    type=bug spec is missing the section. Verify must reference the
    section: for each location listed under 已修复位置, the evidence
    must show the bug behavior is gone; missing-evidence locations
    block `advance` to `done` only at the rule-binding point
    configured in `workflow.json.fix_blast_radius.required_for`
    (default advisory, opt up to `["high"]` or `["medium", "high"]`).
    When the rule fires retroactively — a fix shipped, then a
    regression appears in an unlisted adjacent location — the failure
    is logged as `single-fix verified, blast-radius missing` so
    `self_analyze` and Rule 25.1 surface it next cycle.

52. **Skill version drift is observable, not silently tolerated**: The
    Skill ships a `VERSION` file containing the git short hash of the
    installed commit. `init_project.py` (and `onboard_project.py`)
    write that value to `.agents/.skill-version` when a project is
    initialised or onboarded. `vibe doctor` reads both files on every
    run; when the project-recorded value differs from the installed
    value, doctor emits a single non-blocking warning of the form
    `Skill version drift: project records '<old>', installed Skill is
    '<new>' (Rule 52). Reload the Skill in the active session or open a
    new one to pick up the new rules.`

    The rule is purely advisory. The project itself is unaffected by
    Skill version drift; only the agent's loaded rule set may be
    behind, which means the agent may follow older governance and
    miss new advisories (e.g. a project whose agent has not picked up
    Rule 51 will not declare Fix Scope sections on new bug specs).
    The advisory exists so this gap is visible without the user
    having to remember which project agents were active when the
    last Skill update shipped. Pre-Rule-52 projects (no
    `.skill-version` file) are silently treated as 'unknown' and do
    not back-warn; they get a version recorded on the next init or
    onboard. Missing `VERSION` in the installed Skill (dev checkout,
    broken symlink) is also treated as 'unknown' and does not
    false-positive. The Skill deliberately does not attempt to force
    a client-side Skill reload: that capability is owned by the agent
    runtime (Codex / Trae / Claude Code) and is not exposed today;
    Rule 52 narrows the gap from "blind" to "visible" within the
    Skill's authority.

    **Rule 52.1 — Maintainer-side VERSION drift check**: `vibe
    doctor` and `vibe upgrade` MUST also detect the inverse
    failure mode: the Skill maintainer forgot to bump `VERSION` in
    the latest commit, leaving downstream projects' version-drift
    checks blind to the new rules. The check compares the
    working-tree `VERSION` string against the Skill's git `HEAD`
    short hash (VERSION convention: starts with `<7-char-hash>-`).
    If they do not match, a warning is emitted. This was added
    after observing the maintainer ship 9 commits without bumping
    `VERSION`, causing every downstream `vibe doctor` to falsely
    report "version is up to date".

"version is up to date".

    **Rule 52.2 — `vibe version-bump` Skill self-maintenance command**:
    Maintainers MUST run `python3 scripts/vibe.py version-bump` (or
    `vibe version-bump` from the Skill repo root) instead of hand-typing
    `chore(skill): bump VERSION to <hash>-<slug>` commits. The command
    computes `<7-char-head-hash>` from `git rev-parse --short HEAD` and
    the slug from the most recent non-bump commit's subject, eliminating
    the recurring failure mode where maintainers wrote the **previous**
    feat commit's hash into VERSION. The command is idempotent: it
    no-ops when HEAD is already a `chore(skill): bump VERSION` commit
    and the tree is clean (the "ran bump twice in a row" case). It
    always lands a single commit with subject `chore(skill): bump VERSION`
    (no hash in the subject — subject ↔ SHA is a chicken-and-egg loop
    better left unsolved; VERSION content is the drift source of truth).

    53. **Pre-commit verification gate**: Every `git commit` must be wrapped
    in the `vibe commit` wrapper, not invoked as raw `git commit`.
    The wrapper enforces three discipline steps that agents otherwise
    skip:

    1. **Review** — show the full `git diff` (not just `--stat`) so
       the Agent can inspect actual code changes. The Agent must
       review the diff content for unintended modifications, scope
       creep, or regressions. If issues are found, the Agent must
       fix them before committing — the review is not a passive
       display, it is an active inspection gate. The diff must also
       be checked against the spec's `## 涉及范围` (Rule 44 spirit:
       scope discipline). A `--stat` summary is shown alongside the
       full diff for quick orientation, but the stat alone is
       insufficient — file names and line counts cannot reveal
       logic errors, accidental deletions, or wrong variable names.
       The commit process enforces a mandatory two-step review:
       (1) `vibe commit` shows the full diff and then stops (exit 5),
       forcing the Agent to read the diff before proceeding. As a
       side effect, step 1 writes a marker to
       `.agents/.vibe-review-pending` (auto-added to `.gitignore`).
       (2) `vibe commit --reviewed` runs verify and commits, but only
       when the step-1 marker exists in the target project. If the
       marker is missing (because the Agent skipped step 1, or ran
       step 1 in a different project), `--reviewed` is rejected with
       exit 6. The marker is removed after a successful commit, so
       the next commit must repeat step 1.

       The Agent must not combine these into a single step —
       `vibe commit --reviewed` without a prior review step is a
       policy violation. This enforced two-step design prevents the
       observed failure mode where the Agent adds `--reviewed`
       upfront and never actually reads the diff. Note: `--quick`
       skips the gate entirely (no marker required) for docs-only /
       low-risk commits; `--no-verify` skips both gates for
       emergencies.

       **Run `vibe commit --preflight` before step 1.** It is
       read-only (no staging, no verify, no marker) and reports EVERY
       skill-side blocker at once — the no-spec gate, bare
       `--no-verify` on runtime code, `--trivial-kind` vs executable
       files — plus the exact review-summary skeleton with per-file
       line ranges, and which project hooks will run next. It shares
       the gate's own judgement functions rather than a copy, so
       "preflight clean" means the gate passes. Rationale (measured
       2026-12-04): six commit-time refusals in one task cost 35% of
       a 9.5-hour run, and not one of them needed information that
       was unavailable before the attempt. Two related facts this
       command makes explicit: a hook refusal does NOT consume the
       step-1 marker (only a successful commit, a 30-minute TTL, or
       a different project directory invalidates it — so retry step 2
       directly after fixing, and re-run step 1 only when it truly
       expired); and project-side hooks cannot be predicted from
       here, so their raw output is the thing to read first, not the
       skill's gate message.
       
       Before the review gate, the wrapper runs an advisory
       evidence-grep pass that highlights sensitive patterns in the
       diff (emit/write/INSERT/UPDATE/DELETE/fetch POST/json.dumps).
       These patterns commonly hide "test passes but data semantics
       are wrong" bugs. The grep is non-blocking — it just prints
       a risk summary so the Agent knows where to focus attention
       during review.
    2. **Verify** — run every command listed in
       `workflow.json.commands.verify`. If any command exits non-zero,
       the commit is aborted before a single byte reaches the project
       history. The verify phase is the same one `vibe verify` and
       the spec-verify gate already use (Rule 22, Rule 28, Rule 30);
       the wrapper re-runs it at the commit moment because between
       spec-verify and commit, the agent may have touched other
       files, and the verify evidence the gate relied on may no
       longer match the worktree.

       **Fail-open protection**: If the verify phase itself crashes
       (e.g. regex bug in a verify command, misconfigured command),
       the wrapper catches the exception, prints a warning, and
       allows the commit to proceed with a `Verify-Crash: <ErrorType>`
       trailer. This prevents a broken verify configuration from
       blocking all commits — the commit still happens, but doctor
       can detect that the verify gate was bypassed due to an
       internal error.
    3. **Commit** — only if both pass, hand off to `git commit` with
       the user's argv unchanged.

    `--quick` escape hatch: for docs-only or low-risk chore commits,
    `vibe commit --quick` skips the review gate but still runs verify.
    The commit trailer becomes `Vibe-Commit: quick` so doctor can
    distinguish quick commits from normal ones. This is the honest
    escape hatch — it does not hide that the gate was skipped.

    **Rule 53b — `--quick` / `--no-verify` are for docs-only, not runtime code**:
    The `--quick` and `--no-verify` escape hatches must NOT be used for
    changes that affect runtime behavior (source code in `src/`, `app/`,
    or any file with a runtime extension: `.py`, `.js`, `.ts`, `.go`,
    `.rs`, `.java`, `.rb`, `.php`, `.c`, `.cpp`, `.swift`, `.kt`,
    `.sql`, etc.). These flags bypass the review gate and/or verify gate,
    which means regressions go undetected. Observed failure: 20/81 quick
    commits were business code (fix/feat), not docs — the flag was used as
    a general "gate is annoying" bypass rather than its intended docs-only
    purpose. A specific regression: `_safe_request` DNS pinning broke
    redirect chains for 4 days because the fix used `--quick` and the
    reviewer never inspected the diff.

    Enforcement: advisory only (no hard gate). When `--quick` or
    `--no-verify` is used with staged runtime files, the wrapper prints
    a `⚠️ Rule 53b advisory` reminding the agent to use the full
    two-step review flow. The agent MAY still proceed (for genuine
    emergencies), but MUST record the bypass reason in the retro (Rule 54).
    Test files (`tests/`, `test/`, `__tests__/`, `spec/`) are NOT
    runtime code — `--quick` is allowed for test-only changes since they
    don't change production behavior.
<!-- ENFORCE: id=R53b, hook=tool_call, tool=bash, match=vibe(?:\.py)?\s+commit.*(--quick|--no-verify), action=block_runtime_bypass, message=--quick/--no-verify forbidden on runtime code -->

    **Rule 53c — `--quick` disables both review lines of defense**:
    The vibe coding review architecture has two lines of defense:
    (1) agent self-review (`vibe commit` step 1 → step 2, same agent
    reads diff and writes review-summary), and (2) independent review
    (`vibe review`, sub-agent with separate identity). When `--quick`
    is used, defense (1) is skipped. Defense (2) is NOT auto-triggered
    — `vibe review` requires explicit invocation. The result: both
    defenses are down simultaneously, and the commit lands with zero
    review. After a `--quick` commit succeeds, the wrapper prints a
    `⚠️ Rule 53c advisory` reminding the agent to run `vibe review`
    for business code changes. This complements Rule 53b: 53b reduces
    misuse (only docs-only), 53c catches the leaks (remind to add
    independent review).

    **Rule 53d — gate bypass tracking with pending review marker**:
    When `--quick` or `--no-verify` commits succeed, the wrapper writes
    a `.agents/.vibe-pending-reviews.json` marker file (gitignored)
    recording the commit hash, bypass type, and files changed. The
    marker creates a persistent reminder chain:
    - `vibe next` and `vibe status` check the marker and display
      pending reviews at high priority, listing each bypassed commit.
    - `vibe doctor` also checks the marker as a routine inspection item.
    - `vibe review-decision` clears matching entries from the marker
      after a review is recorded, and deletes the file when empty.
    This creates a closed loop: bypass → marker → persistent reminder
    → review → clear. Complements 53b (reduce misuse) and 53c
    (immediate reminder): 53b reduces the entry, 53c fires once, 53d
    persists until the review is actually done.

    **Rule 53e — context-sensitive advisories triggered by staged file paths**:
    Soft constraints become effective when they meet the agent on the
    path the agent must walk (the commit gate). `vibe commit` step 1
    scans staged file paths and triggers context-sensitive advisories:
    - **Runtime code** (app/src/lib/backend + .py/.js/.ts/.go/etc.):
      reminds to restart the service and run a smoke test before commit.
    - **Security code** (safe/auth/security/middleware/ssl/tls):
      reminds to add at least 1 non-mock test (complements Rule 28b).
    Projects can extend these by adding markers in `.agents/rules/`
    files: `<!-- vibe:commit-advisory: pattern="regex" message="text" -->`.
    The Skill provides the framework and defaults; projects provide
    domain-specific rules. Advisory only, never blocks commit.

    Per-file-summary line-ref hard gate (2026-07-08, scheme B): after
    the per-file mention gate passes, `vibe commit --reviewed` runs a
    second scan that rejects the commit (exit 9) if any per-file
    conclusion in the summary lacks a line-number reference
    (`L25` / `line 25` / `:25`) or a backtick-wrapped code fragment.
    The gate defeats the failure mode where an Agent writes
    "file A: +12 lines added helper" from memory without ever
    re-reading the actual diff — the format passed the per-file
    mention check but the review substance is hollow. Failure marker:
    `<!-- vibe:commit_review_gate: missing_line_refs -->`. Bypass:
    `--quick` (skips the entire review gate, still runs verify) or
    `--no-verify` (skips review + verify). Acceptable signals:

    - `L25`, `L25-L30` — explicit line number
    - `line 25`, `line 25-30` — line-range reference
    - `:25` — diff-style position (matches what `git diff` shows)
    - `` `helper_name` `` — backtick-wrapped identifier or code fragment

    Suggested format: `<file>: L<line> <observation>; <file>: L<line> <observation>`

    Help-text template: the worked template (per-file + L<n> + backtick
    code fragment) lives in `commit.REVIEW_SUMMARY_TEMPLATE` and is
    surfaced via the commit subparser epilog, so `vibe commit --help`
    prints it at the end of the usage block (argparse
    RawDescriptionHelpFormatter). Doctor and project_status output the
    recovery steps when a commit is missing Vibe-Commit trailer:
    `git reset --soft HEAD~N` then redo the two-step `vibe commit`.
    Amending the message to add a trailer is forbidden — the SHA changes,
    invalidating the trailer hash.

    Failure modes the gate is designed to catch (all observed in
    real projects):

    - "Spec is `done`, tests pass, but I edited something else after
      the verify run and committed it without re-running tests."
    - "Diff is way larger than the spec's scope — the agent did
      drive-by edits that nobody reviewed."
    - "I added a regression test that I never actually ran."

    `vibe commit --no-verify` is provided as a documented escape
    hatch (e.g. for docs-only commits where the verify phase would
    be wasteful). Emergency is not a reason to skip review — if
    speed matters, the review should be faster (parallel prep), not
    absent. Every `--no-verify` usage must carry a reason via the
    `--no-verify "<reason>"` form and that reason must be
    acknowledged in the spec's retro. Since 2026-12-04 this has teeth:
    a bare `--no-verify` on RUNTIME code is rejected (exit 13) before
    git runs — measured 9/40 bypass commits carried no reason at all
    while this sentence only produced an advisory. Docs / config / test
    changes stay backward-compatible. The escape hatch is
    intentionally an explicit flag, not a default behaviour, so
    casual use of `vibe commit` does not silently skip the gate. A
    user who wants strict enforcement can install a git pre-commit
    hook that runs `vibe verify <project_root>` (install it with
    `vibe install-precommit-hook <project_root>`); the hook then
    blocks raw `git commit` for everyone working in the project.

    **`--no-spec-reason "<reason>"` is the documented escape hatch for the
    no-spec commit gate** (business code committed with no in-progress spec).
    Like `--no-verify`, it writes an auditable `No-Spec-Reason:` trailer, and
    since 2026-12-04 it has teeth: on RUNTIME code the reason must be
    substantive (≥8 characters and containing at least one letter/digit/CJK
    character), otherwise the commit is rejected with exit 16. Measured
    2026-12-04: `--no-spec-reason "x"` let a "spec already done + edit business
    code" commit through and left `No-Spec-Reason: x` in the trailer — the
    trailer existed but carried no information, so a later `git log | grep
    No-Spec-Reason` audit could not tell why the gate was bypassed. Docs /
    config changes are unaffected (they never trigger the no-spec gate).
    This flag was undocumented in SKILL.md until the same date — an escape
    hatch nobody can read about is one that gets used blindly.

    A project that has not configured `workflow.json.commands.verify`
    cannot use `vibe commit` at all — the wrapper refuses with a
    clear message and the exact `workflow.json` snippet to add.
    This forces every Vibe Coding project to declare its verify
    command up front (Rule 4 spirit: configured commands over
    written claims), and means Rule 53 cannot accidentally regress
    to "trust the agent" mode.

    `--review-summary` (mandatory when using `--reviewed`): the second
    step of the two-step gate MUST include a short text describing
    what the Agent actually found while reading the diff. The wrapper
    rejects an empty summary with exit 7 and the marker
    `<!-- vibe:commit_review_gate: missing_summary -->`. A non-empty
    summary is written to the commit as a `Review-Summary: <text>`
    trailer and the success marker
    `<!-- vibe:commit_review_summary: <first 60 chars>... -->` is
    emitted. This makes "did the Agent actually read the diff?"
    observable in the git log — `git log --grep='^Review-Summary:'`
    shows the summaries and the absence of a trailer on a commit
    tells the reviewer that the gate was skipped (`--quick` /
    `--no-verify`) or that the summary was empty (which is now
    impossible). Failure to provide a summary is treated as
    equivalent to skipping the review.

54. **Doctor warnings must be acted on, not just displayed**: When
    `vibe doctor` or `vibe next`/`vibe status` surface warnings
    (stale context, missing rules, Skill version drift, stage-stall,
    missing retros, missing changelogs, proposed rules unreviewed),
    the Agent must not silently continue as if nothing was wrong.
    Each warning must be either resolved (by running the suggested
    command) or explicitly deferred with a reason recorded in the
    project. Ignoring a warning without acknowledgment is the same
    failure mode as Rule 53's original "show stat but don't review
    content" — the output exists but has no effect on behavior.
    The `vibe next` recommendation must account for unresolved
    warnings: if context is stale, recommend context-refresh first;
    if Skill has drifted, recommend upgrade first; if rules are
    unreviewed, recommend rule-status decision first.

55. **Review must inspect content, not just confirm existence**: When
    a review is performed (whether via `generate_review.py` or
    inline during `vibe commit`), the reviewer must inspect the
    actual code changes and reason about correctness, not just
    confirm that files exist or tests pass. A review that says
    "looks good" without referencing specific diff hunks, spec
    clauses, or acceptance criteria is not a valid review — it is
    the same failure mode as Rule 53's original "show stat but
    don't review content". The review conclusion must reference at
    least one specific observation from the diff or the spec.

56. **Adjacent-location protection is advisory**: When a bug spec's
    Fix Scope (Rule 51) lists "故意不改的相邻位置", the Agent should
    verify those locations were not accidentally affected — either by
    writing a protection test, or by explicitly declaring "no automated
    test protection, risk acknowledged" with a one-line reason.
    `vibe doctor` surfaces an advisory for adjacent locations that have
    neither a protection test nor an explicit risk acknowledgment. The
    advisory is not blocking; it exists because the "deliberately
    unchanged" declaration is hollow without evidence that it stayed
    unchanged, and this is the same "exists but unverified" failure
    mode that Rule 53 originally had with `--stat`.

57. **Read-path impact type must be annotated**: When a spec's scope
    section (Rule 44) lists read paths that may be affected, each path
    must be annotated with an impact type: `新增` (new field/endpoint/
    return value, no existing behavior changed), `修改` (changed
    semantics, format, or contract of an existing path), or `删除`
    (removed field/endpoint/return value). Paths annotated as `修改`
    or `删除` represent behavior changes — their verify evidence must
    include a before-vs-after comparison showing the actual behavior
    change. `vibe doctor` surfaces an advisory for read paths listed
    without an impact-type annotation. Unannotated paths default to
    `新增` only when the spec is `type=feature` and the path did not
    exist before; otherwise they require explicit annotation.

58. **Retro must record behavior changes and rollback plan**: When a
    spec changes existing behavior (read paths annotated as `修改` or
    `删除` per Rule 57), the retro must include: (1) a description of
    the behavior change (before vs after), (2) an assessment of who or
    what is affected, (3) the business decision for accepting the
    change, and (4) a rollback plan describing how to restore the
    previous behavior. `vibe doctor` surfaces an advisory for specs
    with `修改`/`删除` impact annotations whose retro is missing any
    of these four items. The assessment of impact (item 2) should use
    whatever evidence is available in the project — logs, queries,
    test data, or manual testing — but the rule does not mandate a
    specific tool or data source, as that is project-specific.

59. **Behavior-invisible constructor / dependency changes require call-site grep**: When a spec modifies an existing class `__init__` or dependency wiring in a way that is INVISIBLE to type checkers and IDEs (e.g. a previously-dormant parameter now flows through to a superclass; a default value flips behavior; a third-party client switches transport), the spec §涉及范围 MUST list every call site of the affected symbol in the project (file:line + status: `adapted` / `needs-adaptation` / `n/a` + reason). The review MUST run the same grep independently — a builder's claim of "I checked all call sites" is not acceptable evidence; the reviewer must show the grep command and its raw output. Any call site marked `needs-adaptation` that is outside the spec's Fix Scope → reject approve. Pure signature changes (add/remove/rename parameter, default value visible in signature) are NOT covered — type checkers catch those.

<!-- ENFORCE: id=R60, hook=agent_end, action=check_retro_items, message=retro action items 必须达到终端状态（active/deferred/superseded），不能留空 -->
60. **Retro action items must reach a terminal state**: When a retro identifies a gap and writes an action item, the item MUST progress to a terminal state before the next retro cycle closes: `[active: <rule-id>]` (promoted into `.agents/rules/` or a Skill-level rule with explicit cross-reference), `[deferred: <reason>]` (parked with explicit rationale, no spec-id dependency), or `[superseded: <other-id>]` (replaced by later work). Items persisting as `[ ]` across multiple retro cycles signal forgotten work; `python scripts/retro_gap_scan.py <project> --audit-stale` lists them and `vibe next` surfaces them as advisory before any new work. Wall-clock deadlines are intentionally not used — project cadence varies (some ship 5 specs/day, some 1/week); counting retro cycles keeps the rule applicable at any pace while still surfacing true stagnation. "I'll handle it later" without an explicit `[deferred: ...]` state is forbidden.

61. **Multi-call-site gaps: grep is the source of truth for follow-up scope**: When a retro, spec, or review identifies a class / function / module referenced from more than one place in the project, the complete call-site list MUST be generated by grep at retro time — not inherited from any prior numbering scheme. Each call site gets one of four states: `active` (working correctly), `pending` (needs the fix), `latent` (currently passes but depends on behavior that the gap calls into question), or `n/a` (with reason). Follow-up scope = all `pending` + `latent` entries, NOT the originally-numbered subset. The `latent` state exists because "passes tests today" is not proof of safety when the underlying behavior is being changed. Forbid: following up only the originally-numbered entries without re-grepping; closing a multi-call-site gap based on partial coverage; treating "done" call sites as safe when their underlying behavior is being modified.

<!-- ENFORCE: id=R62, hook=tool_call, tool=bash, match=vibe(?:\.py)?\s+commit.*reviewed, action=block_unverified_call_sites, message=commit 前必须 grep 所有受影响调用点，没查不能 commit -->
62. **Call-site grep gate (Rule 59/61 enforcement)**: Rules 59 and 61 are advisory without enforcement — this rule binds them to hard gates. (a) **Spec-ready gate**: a spec with a `## 调用点 (Call Sites)` section that has no concrete call-site entries and no explicit N/A sentinel cannot advance to `spec-ready` (enforced via validate_spec Rule 59 warning blocking the transition). (b) **Commit verify gate**: projects MAY configure `commands.call_site_check` in `workflow.json` — if configured, `vibe commit` runs these commands after verify and rejects the commit on failure (exit 8). This is optional; projects that don't configure it are not affected. Example configuration: `{"commands": {"call_site_check": [["bash", "-c", "grep -rn 'parse_link(' backend/ | wc -l | grep -q 6"]]}}`. (c) **Retro gate**: `python scripts/retro_gap_scan.py <project> --check-call-site-coverage` scans retros that mention call-site keywords and flags those missing a grep-generated call-site list with 4-state classification (active / pending / latent / n/a). This is advisory, not a hard gate — retros are reflective documents, not commit blockers. The commit review gate (reviewer independent grep) remains a text-level MUST under Rule 59; this rule does not add a mechanical enforcement for it because reliably parsing review content is unreliable.

63. **AGENTS.md phase-gates template is versioned and merge-safe**: The Skill ships a `templates/agents-phase-gates.md` template containing the `## 阶段强制规范（Phase Gates）` section with 9-phase hard gates (Discover → Done), per-phase mandatory checkpoints, allowed-skip conditions, and prohibited-skip conditions. When a project is initialised (`vibe init`) or onboarded (`python scripts/onboard_project.py <project_root>`), the project's AGENTS.md is generated from this template. When the Skill updates the template, `vibe update-agents <project_root>` replaces the phase-gates section in the project's AGENTS.md while preserving all project-specific content (tech stack, architecture constraints, etc.). The section is versioned with a `<!-- vibe:phase-gates-version: <hash> -->` marker; `vibe context-refresh` checks this marker and auto-updates when drift is detected. Projects MAY declare overrides in a `## 阶段覆盖声明（Phase Gates Override）` section; during merge, project overrides take precedence over Skill defaults and the merged section annotates the override. The template must never contain project-specific knowledge; it is a governance skeleton only.

64. **`asyncio.create_task` MUST NOT call `.commit()` on a shared AsyncSession**:
    When a spec, plan, or fix introduces a `db.commit()` / `session.commit()` /
    `AsyncSession.commit()` call inside the body of `asyncio.create_task(<callable>)`,
    and the parent coroutine shares the same session / `AsyncSessionLocal` /
    `session_factory` instance, the commit races with the parent and crashes
    with `IllegalStateChangeError: Method 'commit()' can't be called here;
    method 'commit()' is already in progress`. The fire-and-forget task's
    exception handler silently swallows the error, so the parent transaction
    rolls back without the agent noticing. `vibe commit` runs an advisory AST
    scan over the staged `.py` files (Rule 64-style — see
    `scripts/code_pattern_gate.py`) and emits warnings before commit. The
    scan is **advisory, not blocking**: the fix is `asyncio.Lock`, a fresh
    `AsyncSession` inside the task, or moving the commit to the parent
    coroutine. Escape hatch: `vibe commit --no-async-gate` for actor-model
    projects with independent session factories, one-shot background writes
    via `async_sessionmaker()`, or any other pattern that has already been
    audited. The scan uses `ast` (not regex) so docstrings, comments, and
    string literals are not falsely matched; it walks every
    `asyncio.create_task(...)` call whose first positional argument is a
    Lambda / FunctionDef / AsyncFunctionDef and whose body references
    `session` / `db` / `AsyncSession` / `Session` / `_session` / `_db` /
    `conn` / `connection`. Pure signature changes (renaming, parameter
    ordering, return-type widening) are NOT covered — type checkers catch
    those.

64b. **`$var` immediately followed by a non-ASCII character corrupts shell
    output (G-14)**: bash parses the multibyte character's first byte into the
    variable name, so `echo "$x（说明）"` reads variable `x\xef` — with `set -u`
    it aborts with `unbound variable`, without it the script emits **invalid
    UTF-8** (`${x}（说明）` is correct). Measured on bash 3.2.57 (macOS system
    bash): output bytes `274 210 说` — undecodable. The damage is indirect and
    therefore expensive to trace: the invalid bytes travel downstream until
    something decodes them, e.g. evidence recording raises
    `UnicodeDecodeError`, `verify` is recorded as failed, and review calls the
    evidence "false green" — a whole round is lost at a place far from the typo
    (measured 2026-12-04, phase-4 retro). `vibe commit` blocks this as a
    **ratchet**: only lines added/modified in the current commit are checked
    (`scripts/check_shell_var_brace.py`), because one real project already had
    72 pre-existing instances across 32 files — a full-blocking gate would force
    rewriting whole files to touch one comment. Safe forms that are NOT flagged:
    positional/special parameters (`$1`, `$?`, `$@`, `$$` — single character, no
    byte absorption), single-quoted strings, `\$x`, and whole-line comments.

64c. **A declared `ENFORCE:` action must exist in the enforcer, or it silently
    does nothing**: `pi-extension/ENFORCE-SCHEMA.md` promises "change the rule in
    one place (SKILL.md), the Extension syncs at startup", but the real dispatch
    is a hand-written `if (id === "X" && rule.action === "Y")` chain — a
    declaration whose `action` string has no matching branch **never runs**, and
    there is no warning. Measured 2026-12-04: R62 declared
    `action=block_unverified_call_sites` ("must grep call sites before commit")
    while the extension implemented `check_call_sites` (warning only) — name
    mismatch, so not even the warning fired; the rule reads as a hard block and
    does nothing. 19 of 42 declarations were in this state.
    `scripts/check_enforce_declarations.py` compares declarations against
    implemented branches (including action-only generic handlers such as
    `inject_prompt`, which must NOT be reported as dead); its baseline lists the
    19 known-dead entries and any **new** drift fails the test suite. Do not add
    new entries to that baseline — it is a debt list, not an exemption channel.

65. **Bug inbox is an opt-in append-only ledger**: Projects MAY enable a `.agents/bug-inbox.md` ledger by setting `workflow.json.bugs.inbox = true` (default: `false`). When enabled, `vibe init` generates `.agents/bug-inbox.md` from `templates/bug-inbox.md` with a fresh append-only scaffold (header + risk-level matrix aligned with R10 + verification note format + closure rules + sync rules + speed-lookup commands). The inbox is the entry point for bugs that originate from scans, retro discoveries, or external reports; hotfixes (user-reported mid-session) MAY bypass the ledger but must reference the bug description in the commit message. Every inbox bug line MUST follow the format `- [ ] <risk>: <description> — <path:line> (<date>)` with at least one indented verification note (`- 验证 (date, actor): ✅/❌/⚠️ + concrete conclusion`). Closure flips `[ ]` to `[x]` and appends a `关闭 (date, actor): ✅/❌ <reason> — <commit-sha> (<spec-name> done)` line; rows are never deleted (append-only preserves audit trail). Two drift-detection surfaces enforce sync discipline without hard-blocking: (a) `vibe commit` emits an advisory when the commit message references `fix-<name>` (matches both `fix-name` and conventional-commits `fix(name)`) but the inbox still has an open `- [ ]` row for the same name — soft warning (仿 R53 soft_claim pattern, 不阻塞 commit); (b) `vibe doctor` emits a warning when any spec with status `done` or `released` has an open inbox row referencing its name — surfaces drift retroactively across past commits. Both run only when `workflow.json.bugs.inbox = true` so projects without inbox pay no cost. Projects that already have a `.agents/bug-inbox.md` (e.g. ones that adopted the pattern before this rule) are NOT overwritten by `vibe init`; their content is preserved verbatim so the ledger keeps continuity.
<!-- ENFORCE: id=R66, hook=before_agent_start, action=inject_prompt, message=会话恢复后必须先运行 vibe resume（只读恢复简报）；需要权威门禁结论时再运行 vibe status + vibe next（status 与 next 两步都必须执行，不能只跑 status 跳过 next） -->

<!-- ENFORCE: id=R67, hook=tool_call, tool=bash, match=vibe(?:\.py)?\s+advance.*override_approver, action=check_override_session, message=override_approver 必须指定非当前 session 的 actor，self-override 禁止 -->

    67. **Override-approver session separation**: When using
    `--role override_approver` to bypass the review_separation gate,
    the `--actor` value MUST differ from the current session ID.
    Self-override (same session as builder) defeats the purpose of
    review independence. In Pi sessions, the current session ID is
    detected from `PI_SESSION_FILE` or `PI_SESSION_ID` environment
    variables. If no session context is available, the gate is
    skipped with a warning (not blocked). Other agents (Codex,
    Claude, Cursor) that lack session IDs are unaffected - the gate
    only enforces when session context is available.

<!-- ENFORCE: id=R28b, hook=tool_call, tool=bash, match=vibe(?:\.py)?\s+advance.*done, action=block_no_user_evidence, message=advance to done 需要用户感知证据，不能只有 pytest -->

    28b. **User-perceivable evidence gate (scope corrected 2026-12-04)**:
    UI/front-end acceptance criteria need user-visible evidence, not
    backend-only output. The enforceable form of this rule is narrower than
    "every done spec needs a screenshot": `record_evidence.py`
    `_check_ui_evidence_mismatch()` fires only when the spec's AC section
    mentions UI/页面/前端/渲染/etc. AND the evidence text shows no UI signal
    (截图/playwright/浏览器/DOM/…). It is ADVISORY, not blocking.

    Why not a hard gate: "user-perceivable" cannot be decided mechanically.
    A backend API shape change, a CLI output tweak, or a scheduled-job fix
    have no screenshot to take — a keyword gate over them would block
    legitimate completions while a lenient one would have no teeth. The
    earlier wording ("must contain at least one non-pytest artifact") was
    never implemented as written and would have misfired on those cases.

<!-- ENFORCE: id=R29b, hook=tool_call, tool=bash, match=vibe(?:\.py)?\s+advance.*review, action=block_no_review_doc, message=advance to review 需要先写 review 文档 -->

    29b. **Review document gate (direction corrected 2026-12-04)**:
    A review document is the OUTPUT of the review stage, not its
    precondition — advancing `in-progress -> review` cannot require one
    (the reviewer has not written it yet). The enforced gate is the
    opposite direction and lives in `vibe advance`: `review -> done`
    requires an `approved` review record for the current spec version.
    An earlier version of this rule stated the impossible direction; the
    extension never implemented it because it contradicts the flow.

<!-- ENFORCE: id=R30b, hook=tool_call, tool=bash, match=vibe(?:\.py)?\s+advance.*released, action=block_no_changelog, message=advance to released 需要 changelog -->

<!-- ENFORCE: id=R69, hook=tool_call, tool=bash, match=vibe(?:\.py)?\s+commit, action=check_ignored_agents, message=.agents/ 文件被 gitignore 时 commit 必须 force-add，否则 ledger sync 假阳性 -->

    69. **.agents/ force-add gate**: When committing, if any
    `.agents/` file is modified but blocked by `.gitignore`, the
    commit wrapper must automatically `git add -f` those files.
    Agent must NOT assume "I edited the file, so it's staged".
    Physical file changes and git index are two different layers.
    If `.gitignore` shields `.agents/archive/` or similar, changes
    to those files are invisible to normal `git add -A`.

    30b. **Changelog gate (behaviour updated 2026-12-04)**:
    `vibe advance <spec> released` AUTO-GENERATES the changelog entry as
    part of the transition; it does not require one to pre-exist.
    `--skip-changelog` turns that auto-generation OFF (it is not a
    "bypass the gate" flag). An earlier version of this rule described a
    "must already exist" gate that the CLI never implemented — the
    declaration and the code had drifted apart in opposite directions.

    68. **Write-gate: spec state precondition**: Before writing business
    code (files under `src/`, `backend/`, `frontend/`, `lib/`, `app/`,
    or any path listed in `workflow.json.code_paths`), the project
    MUST have at least one spec in `in-progress` status. This gate
    prevents the observed failure mode where an agent skips the
    entire spec/plan/verify workflow and writes code directly from a
    user prompt. The gate only blocks `write`/`edit` tool calls that
    target business code — documentation, tests, config, and
    `.agents/` files are exempt. If no in-progress spec exists, the
    gate blocks with a message directing the agent to create a spec
    first. Projects without `.agents/` (non-vibe projects) are
    automatically skipped. Emergency fixes can bypass via
    `--force` on the `vibe advance` command 

    **Spec-state gates must not conflate "no spec" with "spec not
    currently in progress"** (2026-10-21, project R-D-63 ⇄ R-D-154
    conflict). A *write* gate may legitimately require an actively
    worked spec, but a *commit* gate (typically a project `pre-commit`
    hook) MUST accept a matching `blocked` spec. Refusing to commit
    business code that is already written does not un-write it: it only
    forces the agent to flip `blocked` back to `in-progress` purely to
    satisfy the gate, which corrupts the status signal and strands
    finished work in the worktree. Match on "a spec for this work
    exists and was not abandoned" (`cancelled` / `superseded` are the
    only hard exclusions), not on a single happy-path status. The
    `templates/agents.md` 三道防线 table carries the same rule for
    projects that build their own hook.
<!-- ENFORCE: id=R53b, hook=tool_call, tool=bash, match=vibe(?:\.py)?\s+commit.*--reviewed, action=block_without_review, message=必须先跑 vibe commit (step 1) 看 diff，才能加 --reviewed -->

<!-- ENFORCE: id=R53c, hook=tool_call, tool=bash, match=vibe(?:\.py)?\s+commit(?!.*--quick), action=block_governance_batch, message=governance文件超过5个时必须分commit或用--quick -->
<!-- ENFORCE: id=R53d, hook=tool_call, tool=bash, match=git\s+commit[\s\S]*/tmp/, action=block_tmp_bypass, message=禁止用 /tmp 脚本绕过 vibe commit，必须用 vibe commit 两步流程 -->

<!-- ENFORCE: id=R8.43, hook=tool_call, tool=bash, match=VIBE_SKIP_COMMIT_MSG_HOOK, action=block_skip_hook, message=禁止跳过 commit-msg hook (VIBE_SKIP_COMMIT_MSG_HOOK)，hook 是门禁不是可选步骤 -->

70. **Bug fix sibling-bug scan (hard gate for bug fixes only)**: When a commit fixes a bug (commit subject starts with `fix(...)` / `fix:` / `fix-<name>` / `bug(...)`, or the final message references an in-progress bug-fix spec by exact name / `spec: <name>` trailer), the review-summary MUST include sibling-bug scan evidence such as `Sibling-Bug-Scan: grep -rn '<pattern>' ... → N 处，已排查/无同类`. This prevents the recurring pattern of fixing one location while the same root cause exists elsewhere. Features, docs, and unrelated commits while a bug-fix spec is in progress are NOT affected. Detection is deliberately narrow to avoid deadlocking non-bug work.
- `vibe commit` step 2 (`--reviewed`) enforces this as a hard gate (exit 9); step 1 only prints the proactive hint so the agent can grep before writing the summary.
- `--quick` / `--no-verify` are documented escape hatches and skip the mechanical gate (consistent with the rest of the review/verify flow). A retro MUST explain why the scan was skipped.
- The Pi extension blocks raw `git commit` and `vibe commit --reviewed` of bug fixes without the scan marker, but passes step 1 and `--quick` / `--no-verify`.
- An independent reviewer MUST re-run the claimed `Sibling-Bug-Scan` grep and verify the count/result; a written "已排查" without reviewer-verified output is form-pass. (Rule id renamed from 69 to 70 because 69 already existed for ignored-agents force-add.)

<!-- ENFORCE: id=R59, hook=tool_call, tool=bash, match=vibe(?:\.py)?\s+advance[\s\S]*--force, action=block_force_non_emergency, message=--force 需要真实理由：emergency/urgent/hotfix/critical，或评审轮次用尽（cap-exhausted）；理由写进 --reason，不要编造不存在的紧急情况（关键词检查只为留痕，不是难绕过的控制） -->

<!-- ENFORCE: id=R30c, hook=tool_call, tool=bash, match=^(?![\s\S]*--configured)[\s\S]*vibe(?:\.py)?\s+evidence\b[\s\S]*\bobserve\b, action=block_observe_no_configured, message=observe evidence 必须带 --configured，否则 Command-Digests 为 N/A -->

    53c. **Governance batch review gate**: When committing, if the
    staged set includes both business code (src/, backend/,
    frontend/) and governance files (.agents/ files), and the
    governance file count exceeds 5, the commit must either:
    (a) use `--quick` (governance-only commits), or (b) split
    into two commits: one for business code (strict review) and
    one for governance (batch). Review-summary line-ref checks
    only apply to business code files. Auto-generated .agents/
    files (evidence, plans, retros) are exempt from per-file
    line-ref requirements.

<!-- ENFORCE: id=R10p, hook=tool_call, tool=bash, match=python3?|pytest, action=block_sandbox_async_db, message=pi sandbox环境跑async DB会hang，必须降级到grep+MagicMock -->

    10p. **Pi sandbox async DB fallback**: In Pi Agent sandbox
    environments, running real async DB operations (e.g.
    `asyncio.run(ensure_default_admin())`) triggers a PTY
    timeout (60s+ hang) because the dev DB lock is held by
    the sandbox process. The verify command must downgrade:
    (1) grep static verification first, (2) MagicMock(spec=[])
    for async DB calls, (3) temp async DB fixture as last
    resort. Never run real async DB writes in sandbox.

<!-- ENFORCE: id=R5c, hook=tool_call, tool=bash, match=vibe(?:\.py)?\s+advance.*review, action=block_solo_review, message=solo session review必须声明待独立reviewer验证 -->

    5c. **Solo session review declaration**: When advancing to
    review in a solo-session (builder == reviewer same session),
    the review document MUST include a "Solo Session Limitation
    Disclosure" section with: (1) a placeholder reviewer session
    ID, (2) a note that independent review is pending, (3) a
    follow-up action item to validate by a future session.
    This prevents self-review from being silently accepted.

<!-- ENFORCE: id=R60f, hook=tool_call, tool=bash, match=vibe(?:\.py)?\s+advance.*done, action=block_unresolved_followup, message=retro含follow-up但未建draft spec不能advance done -->
<!-- ENFORCE: id=R-D-68, hook=tool_call, action=block_direct_spec_status_edit, message=禁止直接改spec状态行，必须用vibe advance让门禁检查evidence/review -->
<!-- ENFORCE: id=R66, hook=tool_call, action=block_no_vibe_status, message=修改性操作（vibe commit/advance/amend/evidence/review-decision、git commit）前必须先恢复上下文：vibe resume（或 vibe status+vibe next），禁止凭记忆继续；纯探索命令不阻断 -->

    60f. **Retro follow-up resolution gate**: When advancing a
    spec to done, if the retro contains a `[follow-up: <id>]`
    item, a draft spec `.agents/specs/<id>.md` MUST exist.
    Follow-ups without corresponding specs signal forgotten
    work. The draft spec must be created in the same commit or
    before advancing to done.

    53b. **Review-then-commit enforcement**: `vibe commit --reviewed`
    MUST NOT be used unless a prior `vibe commit` (step 1, without
    `--reviewed`) was run in the same project first. Step 1 creates
    a `.agents/.vibe-review-pending` marker; step 2 (`--reviewed`)
    consumes it. If the marker is missing, the commit is blocked.
    This prevents the observed failure mode where agents add
    `--reviewed` upfront and never actually read the diff. The
    agent must inspect the diff for unintended modifications,
    scope creep, or regressions before proceeding. `--quick`
    skips this gate for docs-only commits.
to push a spec to
    in-progress without full review.

66. **Session recovery: Agent MUST re-read project state after context loss**: When an Agent's session is interrupted, compacted, restarted, or otherwise loses in-memory context, the Agent MUST NOT continue work based on memory alone. Before doing anything else, the Agent MUST run `vibe resume` (a read-only recovery brief: which spec, which plan task, what next) and, when an authoritative gate verdict is needed, `vibe status --brief` followed by `vibe next --brief` to re-read the project's `.agents/` state (specs, plans, activity, retros, workflow.json). Both flags run the same gates and carry the same decision markers as the full form; on a 44-spec project the two commands drop from 6.3KB + 7.2KB to 1.7KB + 1.1KB (measured 2026-12-04). Use the unflagged form only when diagnosing what produced a verdict — never as the routine session-opening read. The Agent MUST then confirm the active spec, current phase, and any open action items with the user before proceeding. This is a structural forcing function: the `.agents/` directory is the single source of truth; an Agent's memory is ephemeral and unreliable after a session break. For multi-turn conversations where `vibe status` was already run in the current session, the Agent MAY skip the re-read, provided it can cite the last known state from the conversation context. When the Agent cannot determine whether the conversation is a continuation or a fresh session, it MUST default to re-reading. This rule applies regardless of the host platform (Codex, Claude Code, Cursor, or any other agent runner).

    **Host Integration Required**: The `templates/agents.md` "Session 恢复与断点续传" section MUST be treated as a mandatory system-prompt prefix. Host implementations SHOULD inject this section at the start of every new session / compact / context switch, or at minimum ensure the Agent reads AGENTS.md before the first user message. The `<!-- AGENT-MANDATORY-FIRST-ACTION -->` HTML comment in the template signals this priority to host tooling. When the host does not support automatic injection, the Agent is responsible for reading AGENTS.md explicitly on session start.

    **Governance batch boundary**: A single commit may touch many
    `.agents/` files when all changes share one root cause (e.g.
    project guidance auto-refresh triggers one plan digest update per
    live spec,
    or a schema version bump). This is distinct from multi-spec
    aggregation (which hides "ghost specs" and is forbidden). A
    governance batch is allowed when:
    1. All changes are auto-refresh output (digest headers only) or
       ≤ 5 lines per file, AND
    2. The commit message declares the single root cause, AND
    3. The review-summary explains why a single batch is justified.
    The auto-stage mechanism (2.7/2.8 segments) ensures refreshed
    files enter the commit rather than staying dirty.

    **Terminal specs are excluded from guidance refresh**: When
    `AGENTS.md`, `.agents/rules/`, `.agents/checklists/`, or
    `workflow.json` changes, only plans whose spec is still live
    (`draft` / `spec-ready` / `in-progress` / `review` / `released` /
    `blocked`) get their digest header rewritten. A plan for a terminal
    spec (`done` / `cancelled` / `superseded`) is a historical execution
    snapshot, not a live document: it is neither refreshed, nor staged,
    nor reported stale by `vibe doctor` / `vibe status`. Without this,
    one guidance edit rewrote every plan in the repo (2026-10-17:
    273 files, 261 belonging to done specs).

## Rule Skill-R-D-59: Independent Review Must Be Genuinely Independent

When a review claims `--reviewer independent`, the enforcer-log MUST contain evidence of an independent session (e.g., an independent subagent/session (`用 reviewer 评审 …` when the current agent is Pi; a native subagent marker on other hosts), `codex exec`, or `spawn_reviewer`). If no independent session record exists, the review is blocked.

Use the Pi `reviewer` subagent only when the current agent is Pi: inside Pi say `用 reviewer 评审 <spec/diff/evidence>`; if you need to launch Pi non-interactively for that Pi-side review, use `pi --print --no-session "用 reviewer 评审 <prompt>"` and do not pass `--no-extensions` because it disables the `subagent` tool. On non-Pi agents, do not force a Pi CLI: prefer their own independent subagent/delegation. Keep `codex exec` and `spawn_reviewer.sh` as portable fallbacks when no native subagent is available.

This prevents the failure mode where an agent claims independent review but actually self-reviews in the same session.

**Where the gate actually lives (2026-12-04)**: `record_review.py`
`_enforce_independent_session()` — it RAISES when the claim has no valid
session artifact, so the block is real. Note the mechanism is NOT an
enforcer-log grep: that older approach had three measured holes (an
unrelated old line mentioning `subagent` passed; a failed `action=block`
line passed; and the block message itself contained the words it looked
for). Evidence now comes from `.agents/reviews/sessions/<spec>-<UTC>.md`
via `vibe session-record`. The extension-layer `ENFORCE` declaration was
removed because the Python gate is stricter and already runs.

## Rule Skill-R-D-69: Retro Self-Proof (Substantive Compliance)

When advancing a spec to done, the retro MUST contain a "实质合规自证" (substantive compliance self-proof) section. Each self-proof item MUST include specific evidence (command + output + file reference), not just "是" (yes) without elaboration.

Lazy answers (e.g., "evidence 命令是否真实执行: 是" without citing the actual command and output) are rejected. The 5 required self-proof items are:

1. Evidence commands were actually executed (cite command + exit code)
2. Review was genuinely independent (cite reviewer session method)
3. Observe produced real output (cite actual HTTP response or test result)
4. Spec Fix Scope matches actual changes (cite diff stat vs spec scope)
5. AC verified per-item (cite each AC + corresponding test/evidence)

This prevents the failure mode where retro is form-compliant but substantively empty — the agent fills in the template without actually verifying each claim.

## Rule Skill-R-D-70: Test Environment Isolation

Tests MUST NOT operate on production databases. Two sub-rules:

### R-D-70a: Test env vars must override, not setdefault

Test fixtures that set environment variables MUST use `os.environ["KEY"] = "value"` (force override). `os.environ.setdefault("KEY", "value")` is **prohibited** for any env var that affects database selection, API endpoints, or data persistence.

`setdefault` silently skips when the variable is already loaded (e.g., from `.env`), causing tests to run against the development database.

**Exception**: `setdefault` is allowed for non-critical config (e.g., `DEBUG=True`, `LOG_LEVEL=DEBUG`).

### R-D-70b: TestClient must use isolated database

When using `TestClient(app)` (or equivalent) that triggers application lifespan/startup, the test fixture MUST ensure the application connects to a temporary or in-memory database, not the development/production database.

This is a governance rule (what must be true), not an implementation prescription (how to achieve it). Projects implement isolation via their own mechanism — temp files, in-memory SQLite, test containers, etc.

### R-D-70c: Auto-backup is project-level, not Skill-level

Auto-backup of development databases before test runs is a project-level safety net, not a Skill rule. The Skill only requires isolation (R-D-70a + R-D-70b). Projects that want an additional safety net can implement backup logic in their test fixtures.

Source: 20260723-test-db-isolation candidate (fix-test-env-vars-overwrite-dev-db retro).
## Rule Skill-R-D-71: Ghost Test Ban (No Mocking the System Under Test)

Tests MUST NOT mock the system under test. Mocking is for dependencies (external services, databases, file I/O); the code being tested must run as-is. A test that patches the function it claims to verify is a ghost test — it passes even if the implementation is deleted.

**Detection**: If removing the implementation code causes the test to still pass, the test is a ghost. Common patterns:
- `@patch('module.function_under_test')` — patching the function being tested
- `MagicMock(return_value=...)` replacing the method under test
- `monkeypatch.setattr(cls, 'method_under_test', mock)` — replacing the method being tested

**Exception**: Mocking internal private helpers called by the public method under test is allowed, as long as the public method itself is not mocked.

This is a governance rule (what must be true). Projects implement detection via their own grep/lint rules. The Skill provides the principle; projects add the enforcement mechanism.

Source: 2026-07-23 S1 candidate (dlink-test-coverage retro: 6/7 tests were ghost tests).

<!-- ENFORCE: id=Skill-R-D-71, hook=agent_end, action=check_ghost_tests, message=测试不能mock被测方法本身，ghost test比没测试更危险 -->

## Rule Skill-R-D-72: Degradation-Path Coverage Required

When a spec's Acceptance Criteria include degradation-path items (error handling, fallback, boundary conditions), the verify evidence MUST cover those degradation-path ACs, not just happy-path ACs.

Happy-path-only verification is insufficient when the spec explicitly defines failure/fallback scenarios. The spec template already requires labeling each AC as `[happy-path]` or `[degradation-path]`; this rule ensures the evidence matches that labeling.

**Detection**: `vibe evidence` for verify phase checks whether the spec has degradation-path ACs. If present, the evidence description must reference at least one degradation-path test or manual verification. Advisory (warning only, not blocking) at the Skill level; projects may opt into hard gates via `workflow.json`.

Source: 2026-07-23 S2 candidate (9/287 retros had happy-path-only verification).

<!-- ENFORCE: id=Skill-R-D-72, hook=tool_call, tool=bash, match=vibe(?:\.py)?\s+evidence[\s\S]*\bverify\b(?!-), action=check_degradation_coverage, message=spec含degradation-path AC但evidence未覆盖，需补degradation-path验证 -->

## Rule Skill-R-D-72b: Discriminating-Power Evidence for Safety-Claim ACs

When an AC claims a *safety property* — that an interrupted, failed, or
concurrent operation "leaves no partial state", "stays atomic", "does not
half-commit", "keeps no orphan files", or "preserves the original on error" —
a passing happy-path test is NOT evidence for that AC. The implementation may
exist and still be semantically degraded, so the test must be shown to have
**discriminating power**.

Required evidence for such an AC (all four):

1. **Failure/interrupt injection**: a test that triggers the failure mode the AC
   names (raise mid-write, corrupt input, kill between steps, concurrent writer).
   Asserting only the success path leaves the claim unverified.
2. **Terminal-state assertion**: assert the *end state* the AC promises (no
   partial artifact at the real output path, no leftover temp file, structured
   error) — not merely that the call raised.
3. **Mutation probe**: degrade the mechanism (e.g. replace atomic rename with a
   direct write, delete the cleanup branch) and confirm the test **turns red**.
   Paste the raw before/after run. A test that stays green under a degraded
   implementation is a ghost test in this family (see Skill-R-D-71).
4. **Confirm the probe verified the mutated artifact**: before trusting a green
   result, prove the verification actually reached the mutated copy — pass the
   endpoint, port, or file path **explicitly** rather than letting a default
   resolve. A default that points at a long-lived server or dev instance makes
   the probe test the *unmutated* workspace while appearing to test the
   mutation; that is a false green, worse than a failure. Paste raw evidence
   that identifies the target (for example, the gate's own `url=` line, a
   checksum of the served bytes, or the temp path in the output). Self-check:
   *"Which bytes did my verification just read?"* If the answer comes from a
   default rather than from an argument you passed, the probe is not yet
   trustworthy.

This is keyed on what the AC *claims*, not on project keywords, so it does not
need a "backup/migration" word list: if an AC does not claim a safety property,
this rule is silent.

**Scope note**: this extends Skill-R-D-71 (delete-implementation ghost) to the
semantic-degradation case, and complements Skill-R-D-72 (degradation-path ACs must be
covered) — Skill-R-D-72 requires the failure path be exercised, this rule requires the
test be *able to fail* when the safety mechanism is weakened.

Source: 2026-09-22 candidate (sub-p0-auto-backup: an atomic-write AC had 12/12
tests green under a direct-write mutant; after adding interrupt injection the
same mutant turned 9 tests red).

## Rule Skill-R-D-85: Gate/Matcher Spec ACs Must State the Judgement Form

When a spec changes **regex / string matching / exemption logic** (gates, parsers, matchers), behavioural ACs alone are not mechanically verifiable: the reviewer can only re-read source to hunt for drift, so rework rounds balloon (measured: 4 review rounds, 3 CHANGES_REQUESTED, every one from AC fact drift). Such ACs MUST additionally state:

1. **Judgement form + semantic anchor**: name the rule / regex / constant that implements the criterion (e.g. "the `NEGATION_RE` definition"), NOT just a line number — line numbers drift whenever a comment is added or removed.
2. **Every case must be provable as hitting the criterion**: a case whose input never reaches the pattern is a vacuous assertion — it stays green even after the implementation is deleted. Cite Skill-R-D-72b's mutation probe, and the failure-attribution guard in `templates/rules/review.md` (a probe that dies on a scaffold error proves nothing).
3. **Known-gaps list**: what this gate still misses, each item carrying (a) direction — "let through what should have been blocked" vs "blocked what should have passed"; (b) at least one reproducible input; (c) fixed or not (+ reason / follow-up).

**Negative criteria** ("this string / call / branch must NOT appear") need one more thing on top of the three above: a literal pattern proves the *spelling* is gone, not the *semantics*. That requirement — equivalent-form attack, plus how to widen safely — lives in **Skill-R-D-323** so it applies to every reverse gate, not only to spec ACs. Point 2 here is a different failure: it asks "can this case hit the criterion?"; R-D-323 asks the opposite — "can the criterion be satisfied while the defect is still present?"

**Scope**: only specs that touch judgement logic. A semantic description is acceptable in place of a verbatim regex — do not bind the spec to implementation details. Advisory: enforced through review, not by an automated check.

Source: 2026-11-17 candidate (review-guard negation-whitelist: 3/4 review rounds CHANGES_REQUESTED over AC fact drift — reversed known-gap direction, stale line reference, "14 cases" that were actually 18/19). The equivalent-form half, previously point 4 here, was merged into Skill-R-D-323 on 2026-12-02 (source: 2026-11-20 fix-tz-source-mixed-audit) to stop two rules describing one requirement.

## Rule Skill-R-D-324: Feeding a Consumer Requires Proving Its Input Has a Producer

An AC of the form "add field / parameter / event X **so that** Y can use it" is valid only if Y is
**reachable** and the thing Y reads has a **writer**. "Y exists" is not evidence: a function can be
complete, correctly typed and internally coherent, and still be unreachable, reading a node that
nothing creates.

**Before writing such an AC**, run the producer check and put the result INTO the AC:

| Check | How | If it fails |
|---|---|---|
| Does Y exist? | grep Y's definition | the AC is void |
| Is Y reachable? | trace Y's call chain / the DOM node / the event source it reads | the AC is void |
| **Does anything write the position Y reads?** | grep the **assignment** side of that dataset / field / event | **0 hits -> the AC is void** |

All three pass -> write the AC and **name the producer** (e.g. "`card.dataset.errorCat` is written
by `app.js:1234`").

Field case (2026-12-02): an AC required three new payload fields "for `_showWarnTip` to render the
limit warning". The function existed and was called — from a handler guarded by
`e.target.closest('.bookmark-warn')`, while `.bookmark-warn` had had **no creation point** since an
earlier commit, and `data-error-cat` had **0** writers. The fields could never be read. Cost: two
review rounds plus a verdict-only round, and an interim state where the comment said "reverted"
while the code still read the field.

**Why reading the code cannot catch it**: the consumer is internally self-consistent. Only grepping
the write side falsifies it.

**Not the same as dead-code cleanup**: this rule does not decide whether dead code should be
deleted. It decides whether to build something new on top of it.

**The converse also holds**: if the check fails after implementation has started, retract the AC
**completely** (spec text + plan marked withdrawn + code removed) — not "comment says reverted,
code still reads it", which manufactures the appearance of cleanup.

**Known limits**: dynamically built writes (`Object.assign(el.dataset, {...})`, key-by-key loops)
may not be greppable; framework/library-bound writes need a human check. A writer that exists but
never executes (e.g. inside `if False:`) passes this check — it needs runtime evidence.

**Mirror rule**: the project-level "after changing a field's WRITE semantics, audit every reader"
is the other direction — there you own the writer and hunt readers; here you own the consumer's
input and hunt writers.

Source: 2026-12-02 candidate (`feat-post-size-limit-and-concurrency-gate`, AC7-⑥: three payload
fields fed a dead function; caught by code review r2 B2 / r3 B1, not by tests).

## Rule Skill-R-D-73: AC Numeric Claims Must Be Grep-Verified

When an Acceptance Criterion contains a numeric claim (e.g., "13 处", "5 个调用点"), the spec-ready or verify phase MUST include a grep/count command that reproduces the number. Agents must not estimate counts from memory.

**Detection**: Advisory only — there is NO opt-in hard gate. (2026-12-04: this
line previously claimed projects could "opt into hard gates via validate_spec.py";
`validate_spec.py` has no such option and never had, so the sentence promised a
switch that did not exist. Counts still must come from a command, but nothing
blocks without one.)

Source: 2026-07-23 NC2 candidate (AC "13 处" was actually 11).

<!-- ENFORCE: id=Skill-R-D-73, hook=agent_end, action=check_ac_numeric_grep, message=AC含数字声明但无grep实测，数字必须由grep/count复现 -->

## Rule Skill-R-D-74: Snapshot Recency Tolerance

Evidence snapshots (fix-regression, observe, review) are valid if created within the same commit batch or within 30 minutes of the advance check. Strict "must be HEAD" requirements cause dead loops when each commit updates the snapshot.

This codifies the existing 30-minute tolerance in `set_status.py` into a formal Skill rule, preventing agents from over-enforcing snapshot freshness.

Source: 2026-07-23 NC3 candidate (snapshot staleness dead loop).

## Rule Skill-R-D-75: Follow-Up Tag Must Include Spec-ID

When a spec Out of Scope section uses `[follow-up]` tags, each tag MUST include a spec-id: `[follow-up: spec-id]`. Bare `[follow-up]` without a spec-id causes `vibe advance` to fail because the gate cannot match the follow-up to a draft spec.

The spec template already shows the format with spec-id; this rule makes it a hard requirement, not just a template convention.

Source: 2026-07-23 NC6 candidate (csrf-jwt-hardening advance failure).

<!-- ENFORCE: id=Skill-R-D-75, hook=tool_call, tool=bash, match=vibe(?:\.py)?\s+advance, action=check_followup_format, message=follow-up tag必须含spec-id，[follow-up]无id会导致advance失败 -->

## Rule Skill-R-D-76: Review Must Be Verifiably Independent (Script-Path Gate)

`record_review.py` is an escape hatch: calling it directly bypasses `vibe commit --reviewed` and `vibe advance review`, which means R5b/R5d/Skill-R-D-59 ENFORCE gates (which only match `vibe` CLI commands) do not fire. This rule closes that gap.

When `record_review.py` is called with `--reviewer` containing "independent", it MUST find a valid session artifact under `.agents/reviews/sessions/<spec>-<UTC>.md`. Produce one **after running the independent review** with `vibe session-record <root> <spec> <output-file> --command "..." --model "..."`. The artifact carries `spec:` / `verdict:` / `recorded_at:` headers plus the sanitised raw output in a fenced block; it is version-controllable, so the evidence survives a machine change. Both writing and validating live in `scripts/review_session.py` — one parser, never a second drifting one (B2/B4 lesson). If no valid artifact is bound to THIS spec, the call raises `ValueError` and the review is not recorded.

**Why the enforcer-log grep was removed (2026-11-09):** the old gate scanned `.agents/enforcer-log.md`, which is gitignored, written only when a rule happens to fire, and never written by `pi --print` or a subagent. Probes confirmed three holes: an unrelated 2026-07 line mentioning `subagent` passed; an `action=block` failed attempt passed; and the Pi Skill-R-D-59 block message itself contains "独立 subagent/session", so one failed attempt permanently manufactured a passing condition. `record_review.py` no longer reads that log at all.

**Known limits (R-D-190 — state them, never present this as strong proof):**
- An agent can hand-write an artifact. This gate stops "forgot to run", **not** deliberate forgery. Strong evidence = a human reading the raw output, or a different model/account running the review.
- Ratchet: when `.agents/reviews/sessions/` does not exist, the gate is ADVISORY (an old project must not turn RED on upgrade day, and it emits `vibe:review_session_advisory`). Once the directory exists, missing or invalid artifacts are a hard failure.
- `VIBE_REVIEW_SESSION=off` is the explicit escape hatch; it leaves a marker.
- Relative mtime against the review file is judged by the project-side pre-commit; `record_review` runs while the review is still pending and does not judge it. Callers can pass `review_file` to `review_session.find_valid_session` to reuse that same judgement instead of writing a second one.
- B4 `--session-file` (Gen-Provenance) is a different mechanism: a transcript path machine-checked for referencing the review context. It does not replace this artifact.
- Pi-harness note: this ENFORCE entry's `action` currently has no handler in `pi-extension/vibe-enforcer.ts`; the real judgement is in the Python script, with a separate hard-coded Skill-R-D-59 handler as a Pi-side backstop (its log grep is the legacy one described above). Unifying the two is a follow-up, not part of this fix.

<!-- ENFORCE: id=Skill-R-D-76, hook=tool_call, tool=bash, match=scripts/record_review\.py, action=verify_independent_session, message=record_review 声称 independent 前必须用 vibe session-record 把本 spec 的评审原始输出落盘到 .agents/reviews/sessions 目录 不要依赖 enforcer-log -->

When running on Pi, the Pi review path delegates to the `reviewer` subagent, which inherits a read-only tool allowlist (`read/grep/find/ls/bash`). It must NOT use `--no-tools`/`--no-skills`, and must NOT use `--no-extensions` because that disables the `subagent` tool. A reviewer without tools cannot grep call sites, read implementation files, or verify claims against actual code, producing false-negative APPROVED results. The prompt MUST explicitly declare: "只读！不要修改任何文件！只用 grep/read/pytest 验证". 2026-08-03 verified: tool-enabled reviewer modified zero files and caught 5 blocking bugs that tool-less reviews missed.

### Independent Review Checklist (2026-08-03)

The tool-enabled reviewer MUST additionally check:

1. **New module wiring**: any new init/cleanup function (`load_*`, `cleanup_*`, `init_*`) MUST be grep-verified as actually called from the app lifecycle (main.py lifespan, router registration, event hooks). A function that exists + has tests but is never wired does not take effect in production. (`grep -rn "load_cache\|cleanup_stale" app/main.py`)
2. **R69 sibling-scan claims MUST be re-run independently**: when the commit/review-summary contains `Sibling-Bug-Scan: ...`, the reviewer MUST re-run the grep themselves and verify the claimed count/result. A written "已排查/无同类" without reviewer-verified grep output is form-pass and must be CHANGES_REQUESTED.
3. **TTL/expiry semantics**: any filter like `> now - CACHE_TTL` or `> now` MUST have its storage field semantics confirmed (created_at = past timestamp → `> now - TTL`; expires_at = future timestamp → `> now`). Comment must state semantics ("只保留未过期"), not a raw formula ("只留 7 天内"). If comment and formula disagree, resolve the field semantics first.

### Skill-R-D-76 Timeout Fallback

The Pi review path (`pi --print --no-session "用 reviewer 评审 …"`) may timeout (>=30s) on long Chinese prompts (>200 chars). The Skill does not control pi-agent performance; projects must choose a documented fallback:

1. **Retry with shorter prompt**: condense the review scope to <=100 chars, retry once. For tool-enabled reviews, use timeout >=300s (grep/read/pytest need time)
2. **Grep-based independent review**: use `git ls-files` + `grep` + `codex exec --allowedTools Read,Bash,Grep` instead; review file MUST contain `grep-independent-review-fallback` reviewer identifier (NOT `--reviewer independent` placeholder)
3. **Override-approver**: only with explicit user confirmation; 3-condition override path

Whichever fallback is used, the spec's `## fallback 原因` section MUST explain why the chosen review session timed out or was unavailable, and the retro MUST answer "为什么用 fallback" to prevent fallback abuse.

<!-- ENFORCE: id=Skill-R-D-76-fallback, hook=tool_call, tool=bash, match=record_review.*--reviewer.*grep-independent-review-fallback, action=check_fallback_justification, message=grep-independent-review-fallback fallback 必须含"fallback 原因"段 + retro 必答"为什么用 fallback" -->

### R-D-77: Risk-Gated Fallback Prohibition

The `grep-independent-review-fallback` path from Skill-R-D-76 may NOT be used for medium-risk or high-risk specs. The grep fallback cannot observe runtime semantics (data integrity, transaction ordering, exception swallowing, race conditions), so it misses the failure modes that medium/high-risk work is most likely to introduce.

| Spec risk level | Fallback allowed | Required |
|---|---|---|
| low | yes (any fallback path) | real session or grep with justification |
| **medium** | **NO grep fallback** | **must run a tool-enabled independent subagent (Pi: `用 reviewer 评审 …`; other hosts: native subagent or `codex exec` with read/grep/bash)**, output captured to `.agents/reviews/review-<spec>-pi-<date>.md` |
| high | NO fallback | must run >=2 independent sessions, second session must use a different review angle (e.g. first reviews code, second reviews evidence) |

If the medium/high-risk spec cannot run an independent session due to environment failure (independent subagent unavailable, no network), the spec must be **downgraded to low-risk** with explicit user confirmation, NOT silently downgraded via fallback.

`vibe advance review` gate MUST verify spec risk level vs reviewer identifier:
- medium/high spec + `grep-independent-review-fallback` reviewer → reject
- medium/high spec + `pi-agent-...` reviewer but no `.agents/reviews/review-<spec>-pi-<date>.md` → reject
- medium/high spec + ≥2 `pi-agent-...` review files → accept

Source: 2026-07-25 medium-risk-must-use-pi-agent candidate (feat-dev-seed-and-cleanup lost 3 user bookmarks + 94 cost_log rows due to grep fallback missing runtime issues).

## Rule Skill-R-D-79: Bug Diagnosis "Three-Layer Evidence Method"

When debugging a bug, agents MUST follow an evidence-driven (not hypothesis-driven) diagnostic flow. The 7-step framework below prevents wasted rounds (observed: 56 → 7, ~8x speedup) and identifies the binary split point within 5 rounds.

### Diagnostic Steps

| Step | Name | Action | Tool | Round budget |
|------|------|--------|------|--------------|
| 0 | Reproduce + describe | Ask user for specific observable behavior | dialogue | 1 |
| 1a | Passive evidence | Tail backend log — was there a request after user action? | `tail server.log` | 1 |
| 1b | Active evidence | Curl the API directly (bypass frontend) | `curl -s API` | 1 |
| 2 | Binary split | Was there a request? Branch into appropriate layer | reasoning | 1 |
| 3 | Minimal Console | Ask user to run 3 Console checks | F12 | 1-2 |
| 4 | Code location | Grep function name + 10-line context | `grep -n -A 10` | 1 |
| 5 | Fix + verify | git diff + retest | tools | 1 |

### Layer Matrix (where can the bug live?)

```
L1 - User input layer    : which button was clicked
L2 - Event binding layer : click handler bound?
L3 - JS execution layer  : handler actually runs?
L4 - Data request layer  : API request actually sent?
L5 - Backend service     : API returns correctly?
L6 - Third-party dep     : external API (Baidu/WeChat/Alipay) normal?
L7 - Browser env layer   : DOM/CSS/CORS/CSP/cache
```

### Binary Decision Tree

```
Evidence 1: Did backend log show /api/xxx request?
  ├─ NO  → problem in L1-L3 (frontend DOM/event/JS)
  │        → enter "Console check" branch
  └─ YES → Evidence 2: response status code?
       ├─ 4xx/5xx → problem in L5-L6 (backend / external API)
       │           → enter "backend log + curl replay" branch
       └─ 2xx    → problem in L4/L7 (frontend render / network)
                  → enter "Network tab + image load" branch
```

### Forbidden Tools (in bug diagnosis phase)

| ❌ Forbidden | ✅ Replacement |
|--------------|----------------|
| Chrome headless debug (macOS errors garbled) | ask user to F12 Console |
| Read whole file >3 times | grep key function + 10-line context |
| Repeat grep same string >2 times | grep once, note result, only re-grep on change |
| "Defensive fix just in case" without code evidence | fix MUST be based on step-4 grep location |

### Stall Circuit Breaker

**Any bug diagnosis exceeding 5 rounds without identifying a binary split point** → Agent MUST pause, reflect on methodology, return to step 0 and re-collect evidence.

Do NOT keep grinding on the wrong branch — cut back to the upper layer and start over.

Source: 2026-07-25 bug-diagnosis-three-evidence candidate (56 → 7 round speedup observed in baidu-qrcode bug case).

<!-- ENFORCE: id=Skill-R-D-79, hook=agent_end, action=check_diagnosis_rounds, message=bug 排查超过 5 轮无二分点 — 暂停, 回到 step 0 重新收集证据 -->

## Rule Skill-R-D-80: Operator Precedence Trap (Mixed Short-Circuit + Assignment + Ternary)

JS / Python / Rust expressions MUST NOT mix `&&` / `||` + `=` (assignment) + `===` / `==` + `?:` (ternary) in the same statement. The precedence confusion silently produces wrong results — most commonly the ternary result is discarded because `===` binds tighter than `?:`, but the assignment runs first.

Example anti-pattern:
```javascript
document.getElementById('themeIcon') && (document.getElementById('themeIcon').textContent = getTheme()) === 'dark' ? '🌙' : '☀️';
//                       ↑ assignment                                          ↑ compare  ↑ ternary
// textContent always becomes 'dark' string literal; emoji never reaches DOM
```

The lint-level enforcement belongs to the project's ESLint / flake8 config (Skill does not ship a JS linter). The Skill enforces this rule via:

1. `spec` template gets a "代码风格防御" subsection warning against this pattern
2. `review-summary` content gate warns when summary mentions mixed operators in changed lines

Source: 2026-07-26 operator-precedence-lint candidate (theme icon bug in `frontend/app.js:2568`).

## Rule Skill-R-D-81: Spec Scope Locked Before Plan

The spec's "涉及范围" section is **locked** once the spec reaches `in-progress`. Any new file required during `execute` is an amend trigger — agent MUST amend the spec first, re-record evidence, then proceed. The Plan template must include a "Plan 完整前自检" step that cross-checks every Plan task against the spec scope; if any Plan task touches a file not in spec scope, the Plan is incomplete and must trigger spec amend.

| Phase | Check |
|-------|-------|
| spec-ready → in-progress | "涉及范围" section must list ALL files that will be touched, with `新增文件 / 修改文件 / 不动文件 / 受影响的读路径` populated. |
| plan generation | Plan must cite spec scope section. Tasks touching out-of-scope files = spec amend trigger. |
| commit step 1 | Advisory: spec scope vs `git diff --cached` files. Mismatch = soft warning. |
| advance to done | retro must mention any spec amend that occurred during execute. |
| review (delta) | `vibe review` uses scope + spec artifacts as the diff boundary, so a re-review shows ONLY this spec's changes. A spec with an empty `## 涉及范围` cannot be filtered and falls back to the full diff — the material says so explicitly (2026-12-04: a real r3 material carried two other specs' proposal docs, 12.6 KB of diff of which part belonged to no one in the room). |

This rule eliminates the "Plan realized new file needed → spec amend + re-verify + re-review" wasted cycle (observed: 5+ minutes per occurrence).

Source: 2026-07-26 spec-scope-before-plan candidate.

## Rule Skill-R-D-82: Verify Command Exit Code Policy

commands.verify MUST specify an explicit pytest exit policy (-x or --maxfail=N). Without it, pytest exit code varies across versions - 92 failed may report exit=0 locally but exit=1 in pi-agent session.

Evidence files MUST record actual exit code AND cite the exit policy used (local vs CI vs pi-agent session).

Source: 2026-07-27 pytest-exit-code-env-difference candidate.

## Rule Skill-R-D-83: Medium-Risk Spec Requires >=3 Independent Review Rounds

R-D-77 v2: medium-risk spec review MUST complete at least 3 independent pi-agent rounds before advance to released. Each round must:

1. Re-read spec + diff + evidence fresh (no inheritance from previous round)
2. Cite file:line for any CHANGES_REQUESTED issue
3. Verify previous-round fixes actually landed (not just claimed)

| Round | Purpose |
|-------|---------|
| 1 | first independent pass: initial findings |
| 2 | post-fix-1 pass: verify round-1 fixes, surface new issues |
| 3 | post-fix-2 pass: final verdict |

vibe advance review gate MUST verify >=3 pi-agent-...round-N review files exist before allowing released.

Source: 2026-07-27 r-d-77-min-3-rounds candidate.

## Rule Skill-R-D-83b: Review Findings Must Be Classified (Blocking vs Nit) So the Loop Can Converge

An independent review loop only terminates if "no blocking issue remains" is a
reachable state. Without a classification contract, a reviewer asked to "find
problems" can always surface another wording, numbering, or formatting nit, so
every round returns CHANGES_REQUESTED and the loop never converges.

From **round 2 onward**, every review finding MUST be classified as exactly one of:

- **blocking** — the finding cites a *reproducible failure path*, an unmet
  Acceptance Criterion, a correctness/security/data-loss defect, or a file:line
  reference to actual defective behavior. Blocking findings MUST be fixed.
- **nit** — style, wording, numbering, ordering, formatting, or documentation
  consistency with no behavioral impact. Nits are recorded in the review file
  but MUST NOT withhold approval.

**Convergence rule**: when a round has zero blocking findings, the verdict MUST
be `APPROVED`, with the nit list attached as non-blocking follow-ups. A reviewer
MUST NOT return `CHANGES_REQUESTED` on nits alone.

**Anti-misclassification**: classification is by *evidence*, not by the
reviewer's severity opinion. A finding claiming to be blocking that cannot point
to a reproducible failure path or an unmet AC is a nit by definition. This cuts
both ways: it stops nit-driven non-convergence, and it stops a real defect being
downgraded to a nit — a finding with a reproducible failure path is blocking
regardless of how small the fix is.

**Round cap**: if the project defines a maximum number of evaluation rounds and
the loop reaches it without converging, the Agent MUST surface the non-convergence
with the outstanding blocking list rather than silently continuing past the cap.
Exceeding a cap silently is itself the failure mode this rule prevents.

Source: 2026-09-22 fix-test-teardown-asyncio-deadlock retro — a medium-risk plan
ran 11 evaluation rounds (project Rule 71 caps at 5); the first 3 rounds found
structural issues, the last 8 were documentation-consistency/self-consistency
nits with no convergence criterion to stop them.

## Rule Skill-R-D-84: Pi-Agent Short Prompt Fallback Template

When Skill-R-D-76 v2 short-prompt fallback is used, prompt MUST be standardized to enforce 3 required response elements:

1. VERDICT - APPROVED or CHANGES_REQUESTED
2. Blocking issues - file:line references with business conclusion
3. Round N carry-over - explicit YES/NO on previous-round fixes

record_review.py MUST validate that:
- short-prompt includes VERDICT template marker
- pi-agent output contains verdict + (if CHANGES_REQUESTED) >=1 file:line reference

Template at templates/pi-agent-review-short-prompt.md (canonical form).

Source: 2026-07-27 pi-agent-short-prompt-template candidate.

## Rule Skill-R-D-87: Project Documentation Discipline (docs/ maintenance)

Every vibe-coding project MUST maintain a `docs/` directory as cross-cutting project documentation. Per-feature specs/plans/retros cover individual changes, but docs/ holds the *cumulative project knowledge* that helps a fresh agent (or session-resume) become productive quickly.

### docs/ structure (recommended)

| File | Purpose | Trigger to update |
|------|---------|-------------------|
| `README.md` | index (TOC + last_updated) | new/deleted doc |
| `overview.md` | 1-page project summary | project positioning change |
| `tech-stack.md` | frameworks / services / deps + selection rationale | new dep added |
| `architecture.md` | system boundary + main components (C4 Level 1-2) | architecture change |
| `modules/<m>.md` | module responsibility / API / gotchas | module touched by spec done |
| `adr/N-<slug>.md` | key decisions | any tech selection |
| `glossary.md` | domain terms | new business term |

### Workflow integration

1. `vibe docs-init <root>` — idempotent skeleton creator (scans .agents/specs/, AGENTS.md, pyproject.toml to seed drafts)
2. `vibe tidy <root>` — relocates/archives stale docs (orphan, root-md-loose, agent-md-overlap, stale-doc)
3. `vibe doctor <root>` — advisory check: docs/ completeness + stale + orphan
4. Spec template `## 文档更新` section — required checkbox at spec done
5. Retro template `## 文档准确性` section — audit docs after spec

### Truth-source impact for policy/semantics changes

When a spec changes a domain's decision rule, policy, or chain semantics, the
spec MUST include a `## 真相源影响清单 (Truth-Source Impact)` section. A truth
source is any artifact other than code where that domain's authoritative facts
live: a decision ledger, diagram source, API contract, project doc, or the
comment/log string that defines the rule. List every known truth source for the
domain and mark each one `changed` (with path/line or commit evidence) or
`unchanged` (with the reason). `done` and independent review must reconcile
every row; a source that is neither changed nor explicitly justified is a
silent divergence. For specs created on or after 2026-10-15, `validate_spec.py`
blocks `spec-ready` unless the section is present and either contains explicit
`changed` / `unchanged` conclusions or states `N/A: <reason>`. Older specs are
not retroactively blocked.

Sync gates MUST compare the **expected change set**, not accept "any one source
changed". A gate whose condition is effectively `source A changed OR source B
changed` invites minimum satisfaction: the agent touches the cheapest source
and leaves the rest stale. Declare required and optional sources up front; every
required source must either change or carry an explicit `unchanged + reason`.
If a derived artifact is declared (for example a rendered diagram), also run the
derived-vs-authoritative drift check. Declare the granularity as file + section /
field, not just the file: "the ledger file changed" is too weak when only the
change-history section moved while the rule table stayed stale. When a project
introduces or changes such a sync gate, add a one-time negative probe: mutate
only one required source and confirm the gate fails; a gate that stays green is
decorative. Projects may implement this with a registry or equivalent config;
the Skill requirement is the fail-loud reconciliation, not a prescribed
registry format.

### Lifecycle states (frontmatter status)

- `CURRENT` — verified within 30 days
- `NEEDS_UPDATE` — content may be stale, manual review needed
- `NEEDS_AUTHOR` — placeholder, author must fill

### Old project migration

- < 7 days: `vibe init` already creates docs/ — no action
- 7-30 days: next `vibe upgrade` advises `vibe docs-init`
- 30-90 days: recommended `vibe docs-init`, then spec workflow auto-fills rest
- > 90 days: `vibe doctor` advisory recommends `vibe docs-init`

`vibe docs-init` is idempotent — re-running only fills missing files, never overwrites. Use `vibe tidy --apply` for cleanup.

Source: 2026-07-27 提案 (项目文档定期维护 + 联动 tidy/init/upgrade/doctor).

## Rule Skill-R-D-88: Plan Technical Claims Must Carry an Evidence Grade (M / S / U)

Every technical claim in a plan MUST be labeled with how it was established:

| Grade | Meaning | What must be attached |
|---|---|---|
| **M** (measured) | a command/test was actually run | the command + output summary |
| **S** (source) | readable from source / docs | `file:line` or doc link |
| **U** (unverified) | inferred / from experience | the words "not measured" + the exact command that would verify it |

**Why.** Plan-evaluation blocking findings are mostly not arithmetic errors — they are
*substituting reasoning for measurement*. Field data (two adjacent specs, 2026-11-25):
17 blocking findings across 9 plan rounds, 8 more across 4 code rounds,
**0 were business-logic errors**. Reproducible examples of "I thought so":

- "adding `request: Request | None = None` won't affect injection" -> **FastAPI raises at
  route registration** (the union annotation is parsed as a response-model field).
- "use the runtime-computed 'today in New York' as the expected value" -> the two zones
  share a calendar date for 13h of every day -> **the assertion is tautologically true**.
- "only 2 call sites need wiring" -> actually **4 existing gates/tests turn red**.

**Where it binds.**

1. `templates/plan.md` ships a "技术断言与证据等级" section with this table plus a
   claim / grade / evidence grid. Plans generated by `vibe plan` inherit it.
2. **Plan evaluation (Rule 71)**: a **U** claim with no verification plan attached is a
   **blocking** finding. Deferring a U claim to "first step of implementation" is acceptable
   **only** when that step is written as an explicit task.
3. Deliberately **not** a mechanical commit gate: "technical claim" cannot be recognized by
   regex, so a hard gate would only manufacture fake labels — exactly the failure mode this
   rule exists to prevent (see the formalism-gate warning in R-D-190).

**An M claim carries its environment.** A measured value is true in the environment you measured
it in, not in the project. Before writing a concrete value into a spec or an assertion (model
name, version, port, absolute path, default timezone), decide which kind it is:

| It is… | Write | Never write |
|---|---|---|
| **configuration** — a committed setting that applies everywhere | the literal, and cite the config file | — |
| **a field observation** — what happened to be true in your session | the RELATIONSHIP (e.g. "`PI_MODEL` equals the parent session's model") | the literal you happened to see |

Field case (2026-12-03): a spec asserted "`PI_MODEL` == `deepseek`" because the agent was running
on deepseek at that moment — the parent session was actually `minimax-m3.1-flash`. It cost a
blocking finding in review round 3, and only a reviewer re-running the check in a different
session could see it. Same shape with ports, version pins and absolute paths.

**Cost** ~2 minutes while writing the plan. **Benefit**: the "I thought so" class of findings
disappears from review rounds 3+, which is where the rework cost concentrates.

Source: 2026-11-25 `feat-checkin-local-day-boundary` + `fix-time-utc-residual-writes`
retro — 25 blocking findings, zero business-logic errors, all four categories traceable
to unverified claims.

## Rule Skill-R-D-89: Six Checks for Test Validity (skip / env / mock / mutation attribution / occurrence coverage)

A passing test proves nothing until you have confirmed the test was actually **exercising the
thing it claims to guard**. Three real failures from 2026-11-25, all found by independent review
or by machine gates, none by "the suite is green":

### 89a. A `skip` on a core assertion means the protection is zero for that run

A test written as "pick a fixed scenario; if the scenario is not constructible, `pytest.skip`"
silently stops guarding whenever the scenario is absent. Field data: an AC test hardcoded a
`+14` timezone against an `+8` server — both share a calendar date for **18 of 24 hours**, so the
test skipped **75% of the time**. It was the *only* test covering that AC, so for 18h a day CI
had **zero** ability to catch the regression. The author never noticed because all verifications
happened to run inside the 6-hour window where it did execute.

**Rule**: a core-AC test MUST NOT use `skip` as a fallback. Either construct the scenario
deterministically (pick from a candidate list until one satisfies the precondition — measured
union covered 24/24 hours), or `fail` loudly (environment is broken, not "not applicable").
If a test legitimately skips, record the skip rate as part of the evidence.

### 89b. Setting an environment factor proves nothing until you confirm the code reads it

A verification said "green under both `TZ=UTC` and `TZ=Asia/Shanghai`". The code under test read
`ADMIN_TIMEZONE`, and `TZ` never affects it — so the second run was a **no-op**. The same suite
also had an autouse fixture pinning `ADMIN_TIMEZONE`, which made `ADMIN_TIMEZONE=...` equally
inert.

**Rule**: before claiming an environment factor is covered, set it to two extreme values and
**observe that the behaviour changes** (or that a deliberately wrong implementation turns red).
Three states must be distinguished: (a) code reads it, (b) test pins it, (c) nothing reads it —
in (b) and (c) varying it externally is theatre. A factor is only "verified" when you can name
the path that consumes it.

### 89c. A mock that replaces the function under test turns the guard into a ghost

A guard test monkeypatched the whole function under test to raise, then asserted the caller
survived. Because the real function body never ran, its `try/except` was never exercised —
so if someone had removed the exception handling, the test would still pass. This is the same
family as "the test constructs its own expected state", but harder to see: the assertion is
correct, the mock is "reasonable", and only the *coverage* is imaginary.

**Rule**: mock the **dependencies the function calls**, never the function whose behaviour the
assertion is about. To exercise error handling, make an inner dependency fail — then the real
`try/except` runs. Corollary: if you cannot make the guard go red by mutating the code it
claims to protect, you have not written a guard yet.

**Why one rule**: all three are the same mistake — *trusting green*. The remedy is also one
question: **"if I break the thing this test claims to protect, does it actually turn red?"**
Answer it by mutation, not by reading.

**Cheap enforcement for 89c**: for every new guard test, run one mutation that removes the
protection and record the red output. If the mutation cannot be expressed, the guard is
protecting something else.

### 89d. A mutation that stays green may be blocked by the *environment*, not by a weak assertion

> **Prerequisite**: pass 89e's four scaffold gates first. If the probe ran with the wrong
> interpreter, without the test files, or judges only by exit code, it cannot even tell whether
> the mutation *should* have gone red — environment questions are moot at that point.
> (Numbering reflects discovery order, not reading order: 89e -> 89d.)

A mutation probe only proves something when the mutated code **would actually fail in the
environment it runs in**. If the defect is environment-dependent — wall-clock time, timezone,
locale, platform, filesystem ordering, random seed, data state — then running the mutation in an
environment where the defect does not manifest yields **green**, which looks identical to
"the assertion has no teeth".

Real case (2026-11-25): a guard asserted a date-window invariant that fails only when **local
time >= 16:00**. The mutation was run at 07:44 (the process had crossed midnight relative to UTC)
-> **1 passed** -> the author concluded "the assertion is toothless" and nearly "fixed" a correct
test. Re-running with a **frozen clock** across five times of day showed the old algorithm fails
3/5 and the new one passes 5/5.

**The trap is self-referential**: the defect under repair *was* the time dependence, so validating
the fix with "the current time" is validating a clock bug with the clock.

**Rule**:

1. Before writing a mutation, write down **what environmental condition makes the defect manifest**
   (time of day / timezone / locale / OS / ordering / seed / row count).
2. If it depends on one, **pin it** in the probe (frozen clock, explicit `TZ` **and** any
   application-level timezone variable — see 89b, explicit locale, sorted inputs, fixed seed).
3. **Diagnostic**: run the same mutation under **two extreme values** of that factor. If one goes
   red and the other stays green, the factor is load-bearing and must be pinned — that is proof,
   not a guess.
4. When a mutation stays green, check in this order before blaming the assertion:
   (a) did the mutation actually land (grep the mutated anchor in the temp copy)?
   (b) does the environment satisfy the trigger condition?
   (c) only then: is the assertion weak?

**Cheap enforcement**: every probe that mutates time/tz/locale-sensitive code MUST set an explicit
value for that factor (a probe that inherits the ambient clock is not a probe).
Corollary: record the environment in the evidence, otherwise a red is not reproducible either.

### 89e. A mutation probe needs four scaffold gates — without them "red" is unattributable

A probe reports "criterion has teeth" when the mutated code turns red. That inference is only valid
if the probe actually **ran the right thing in the right way**. Four gates, any one missing makes
the whole batch meaningless:

| # | Gate | Typical failure |
|---|---|---|
| 1 | Run with the **project interpreter** (its venv / toolchain), not the host default | `sys.executable` / bare `python3` -> missing deps -> **collection error** for the whole batch |
| 2 | **Copy the test files** into the isolated copy, not only the source | pytest reports `file not found` -> nothing ran |
| 3 | Judge "red" by **output content** (the expected error text / failing test name), never by exit code alone | `if rc != 0: ok += 1` counts a scaffold failure as "criterion works" |
| 4 | Assert the target **actually executed** (`collected > 0` / its name appears in the FAILED list) | an empty run is counted as a pass |

Field case (2026-11-25): a verification script claimed **12/12 passed**; independent review proved
statically that at least one could never fail. All three of gates 1-3 were violated simultaneously
-> **12/12 were false green**. After fixing: 13/13, each one also asserting the failure reason.

**Correct shape** (distinguish three outcomes, not two):

```python
if rc != 0 and expect_text in out:
    ok += 1                                   # criterion fired, and for the right reason
elif rc == 0:
    bad.append("criterion has no teeth")      # mutation did not turn anything red
else:
    bad.append(f"failed for the wrong reason (wanted {expect_text!r})")
```

**Self-check**: deliberately make the target test fail once; the probe must report "criterion
fired", not "wrong reason". If your probe cannot distinguish those two, it cannot distinguish
"verified" from "broken scaffold".

**Relation to 89d**: 89d is about the *defect's* trigger condition (environment); 89e is about the
*probe's own* scaffolding. Both produce green output that means nothing.

### 89f. A pattern that occurs N times must be asserted N times — "any occurrence" is not a check

`assert "X" in src`, a regex that may match any of several sites, and `count("X") >= 1` all prove
**at least one** occurrence exists — which is exactly the state a partial regression leaves behind.
Two ghost assertions from ONE spec (2026-12-02; the suite was 19/19 green throughout):

| Mutation | Assertion | Result |
|---|---|---|
| `_post_bytes += size` -> `_post_bytes = size` (per-item reset: a cross-item 1 GB cap never triggers) | `assert "_post_bytes" in fn_src` | 19/19 passed |
| delete the main download loop's `break` (the loop must abort at the limit) | `re.search(r'_post_failed = True[\s\S]{0,200}?break', src)` — matched the **retry** loop's `break` | 19/19 passed |

The function really contains **5** `break` statements and **2** `_post_bytes +=` sites; the
assertions pinned down "somewhere", not "everywhere".

**Rule**: when the guarded pattern can occur more than once inside the asserted scope, verify
**each occurrence** and state the expected count. Acceptable forms: AST node collection plus a
per-node assertion (`len(aug) >= 2`, and each `AugAssign` targets the right name with the right
operator), or an explicit enumerated list of line anchors. Not acceptable: substring presence,
"any match wins" regex, `count(...) >= 1`.

**Corollary**: if you cannot state the expected count, you do not yet know the code shape — count
it first (`grep -c` / AST), then assert that number.

**Known limits**: (a) the right COUNT at the wrong PLACE still passes (both `+=` inside a dead
branch) — position needs its own judgement; (b) a semantically equal rewrite (`x = x + 1` instead
of `x += 1`) is a different axis, see Skill-R-D-323; (c) an unenumerable set ("all `except`
branches") can only be sampled by category.

**Relation to 89a-89e**: 89a-89c ask "did the test run"; 89d-89e ask "can a non-red result be
attributed"; 89f asks "did the assertion cover every site it claims to cover". A suite can satisfy
all five and still be green over a real regression.

Source: 2026-11-25 three independent reviews —
`feat-checkin-tz-anomaly` (89c), `feat-user-tz-reminder-day-boundary` (89a + 89b).
89f: 2026-12-02 `feat-post-size-limit-and-concurrency-gate` (19 green tests over a per-item
reset and a deleted `break`).

## Rule Skill-R-D-323: 反向门禁必须验证能抓住「等价改写」

> 来源: 项目侧实测（2026-11-20 spec `fix-tz-source-mixed-audit`），
> 2026-11-26 从项目 `.agents/rules/` 提升进 skill 正文。
> 2026-12-02 合并 Skill-R-D-85 原第 4 点（同一要求写了两处），并补入其
> 「加宽必须双向验证」与「清单写在判据旁」两条约束。

**规则**：任何「禁止出现 X」型门禁（负向门禁）的反向探针，不能只造**字面违规**，
必须再造**等价改写**——即语义相同但写法不同的违规，确认门禁**也能抓住**。

| 层 | 只测字面（不够） | 必须加测等价改写 |
|---|---|---|
| 时间源 | `datetime.now()` | `datetime.today()` / `time.time()` / `now().timestamp()` |
| 硬编码常量 | `2026-08` | `f"{y}-{m:02d}"` / `strftime("%Y-%m")` |
| 未定义引用 | `foo()` | `getattr(mod, "foo")()` / `eval("foo()")` |
| 裸 import | `from x import y` 在函数内 | `importlib.import_module("x").y` |

**为什么**：只测字面违规 = 门禁只是「关键词黑名单」。真实违规往往用等价写法，
黑名单抓不到 → 门禁给出**虚假安全感**（R-D-190 ② 的「它漏掉什么」具体化）。

**漏检后只有两条合法出路**（沉默是把反向门禁变成装饰的原因）：
1. **加宽判据**——但必须**双向验证**：(a) 抓住你列出的每一条等价改写；(b) **不得**误伤
   spec / 规则自己推荐或允许的写法。只验 (a) 等于拿假绿换假红：实测同一项目里，
   禁止「要求评审重跑基线」的门禁把它**自己推荐的**逃生措辞「范围限制：不要重跑基线」也拦了。
2. **显式声明只管拼写**——在 AC 里写明「本门禁只匹配拼写，语义需人工评审」，让读者知道边界。

**记录位置**：等价改写清单写在**判据旁边**（spec 的 pattern 处 / 规则的判据段），
好让评审者直接拿去攻，不用重新发明。

**判据**：反向探针清单里，每个负向判据至少 1 条等价改写样例；
`Probe:` 行必须写明「字面 + 等价改写各 N 例」。

**与 Skill-R-D-85 第 2 点的区别**：第 2 点问「这个用例能不能命中判据」（防空转）；
本条问反方向——「判据满足了，缺陷还在不在」。判据可以完全非空转，却漏掉它禁止之事的每一种说法。
门禁类 spec 的 AC 该怎么写，见 Skill-R-D-85（本条是它的负向特例，但**不限于 spec**：
任何负向门禁的探针都适用）。

**已知漏检**：等价改写的枚举不可能完备（图灵完备语言里「同一语义」有无穷种写法）；
本规则只要求「想到的都要测」，不要求穷举。

## State Model

Normal states are:

```text
draft → spec-ready → in-progress → review → released → done
```

Risk profiles may skip `review` or `released`. Any active item may become
`blocked`, `cancelled`, or `superseded`. Requirement amendments reset the item
to `draft` and archive stale downstream artifacts.

Before advancing:

- Reject missing or cyclic dependencies.
- Reject stale plans, evidence, or reviews.
- For bug specs, require ordered `reproduction` and `fix-regression` evidence.
- Reject amended specs whose risk has not been reconfirmed.
- Require configured command fingerprints when commands exist.
- Require a structured review decision rather than manual conclusion edits.
- Require observation evidence before high-risk work becomes `done`.

## .agents/ Directory Contract

The `.agents/` directory is managed by the Skill. Each subdirectory has a
declared writer, purpose, and lifecycle. Agents must not create subdirectories
not listed here. Each piece of information has exactly one canonical location
(single source of truth).

| Directory | Writer | Purpose | Lifecycle |
|-----------|--------|---------|-----------|
| specs/ | create_spec / spec_amend | Feature specifications | Created to archived |
| plans/ | generate_plan / plan refresh | Implementation plans | Created to archived |
| evidence/ | record_evidence | Verification evidence | Created to archived |
| reviews/ | record_review | Review records | Created to archived |
| retros/ | retrospective | Retrospective records | Written after done, permanent |
| changelogs/ | changelog / commit | Change logs | Archived after release |
| intents/ | create_intent | Intent declarations | Before spec creation |
| reports/ | self_analyze | Structured analysis | Archived to archive/ |
| notes/ | Agent (any) | Temporary notes | No enforced lifecycle |
| archive/ | archive_status | Archived storage | For done/cancelled specs |
| skill-upgrade-candidates/ | Agent / retro | Skill upgrade proposals | Archived after admin review |
| rules/ | Agent / retro | Project-local rules | Adopted or abandoned |
| bugs/ | Agent | Bug inbox (opt-in) | Append-only ledger |
| templates/ | Agent | Prompt templates | Project-specific |
| goals/ | Agent | 多 spec 目标的成员名单（opt-in，不存状态） | active ⇄ archived |

**Key rules**:
- Do not create subdirectories not listed above without Skill update
- `reports/` is a derived view of `retros/`; the source of truth is `retros/`
- `skill-upgrade-proposals/` is deprecated; use `skill-upgrade-candidates/`
- `skill-upgrade-candidates/` filenames must include project slug: `skill-upgrade-candidate-YYYYMMDD-<project-slug>.md` (e.g., `skill-upgrade-candidate-20260719-gemkeep.md`). Multiple proposals same day: append letter suffix (`...-gemkeepb.md`, `...-gemkeepc.md`). This avoids filename collisions when multiple projects submit candidates on the same date.
- `discovery/` files older than 30 days should be archived
- `goals/` is **opt-in**: the membership gate only runs for projects that own
  `.agents/goals/`. Deleting the directory disables the gate entirely.
- `goals/` stores membership + a one-line objective only. Per-spec status
  always lives in that spec's `> 状态:` header (single source of truth).
- Only one writer owns each directory (no dual-write)
- **Candidate lifecycle**: after admin feedback, the agent MUST:
  1. Update the candidate file's `管理员反馈` section with the admin's decision (已采纳/已拒绝/已归档) and reason
  2. Move the file to `archive/skill-upgrade-candidates/` when status is 已采纳 or 已拒绝
  3. Before submitting a new candidate, check whether it matches any previously rejected pattern (same classification, same failure mode, same "no code fix" objection). If it does, do not submit unless there is a concrete distinguishing factor documented in the new candidate
  The candidate file is the single source of truth for the admin's decision. Do not leave it in the root candidates directory with "待定" status after receiving feedback.
  ```
  # After admin feedback, the candidate file should look like:
  ## 管理员反馈
  ### 候选 — 状态: 已拒绝
  - 拒绝原因: 模式观察而非具体代码缺陷，无修复方案
  ```

## 目标归属（Goal Anchor）

一次提出「一套 N 个 spec」的目标时，压缩会丢掉「这 N 个是一套、做到第几个」。
本机制给目标建立**盘上真相源**，让压缩与跨 session 恢复都能重算，而不是靠对话记忆。

**载体**：`.agents/goals/<goal-id>.md`（模板 `templates/goal.md`），只存两件事 ——
目标一句话 + 成员名单。**绝不存进度**。

**每个 spec 必须声明归属**（在 `advance in-progress` 之前写入 spec 头部）：

```
> 目标归属: <goal-id>     # 属于某个多 spec 目标
> 目标归属: 单 spec        # 只有它一个（也用本机制显式声明「不建 goal」）
```

**门禁（opt-in）**：项目存在 `.agents/goals/` 时，`set_status` 在 `→ in-progress`
新增四个硬门 finding：

| code | 触发 | 修法 |
|---|---|---|
| `goal-owner-missing` | 缺 `> 目标归属:` | 加一行（goal-id 或 `单 spec`） |
| `goal-missing` | 声明了但 `.agents/goals/<id>.md` 不存在 | 建 goal 或改声明 |
| `goal-archived` | 指向 `goals/archive/<id>.md`，或该文件 `> 状态: archived` | 复活 goal，或改声明 |
| `goal-member-missing` | 声明与成员表**双向不一致** | 往「规格集合」追加 `- <spec>` |

**生命周期**：

```
active ──(所有成员 ∈ {done, cancelled, superseded})──> archived
          改 `> 状态: archived` + git mv .agents/goals/<id>.md .agents/goals/archive/
archived ──(目标复活)──> active    git mv 回来 + 状态改回
```

**门槛**：≥2 个 spec 才建 goal；单 spec 只写 `> 目标归属: 单 spec`。
**归档不是硬门禁**：由脚本 / 压缩提示 / 场景表三层提醒，不拦提交。

## Project-Level Doctor Auto-Discovery (2026-07-20a)

Projects can place `scripts/doctor_*.py` in their root to add custom health checks.
These are automatically discovered and executed by `vibe doctor` and `vibe advance`.

- `vibe doctor` runs all discovered doctor scripts; failures appear as issues
- `vibe advance` runs only scripts matching the target phase (via `ADVANCE_PHASES:` metadata)
- Default: advisory (warnings only, does not block advance)
- Set `workflow.json` `advance_doctor_gate: "hard"` to make advance block on project doctor failure
- `--force` skips project-level doctor gates (same as other gates)

Doctor script metadata convention:
```python
"""doctor_r_d_58.py — R-D-58 evidence recording order

ADVANCE_PHASES: review, done
"""
```

No `ADVANCE_PHASES:` line means the script runs on all phases.

## Project Boundary

`.agents/workflow.json` contains only generic governance configuration:

- role assignments
- low/medium/high gate profiles
- verification, release, and observation commands
- optional repository membership

`.agents/policy-sources.json` records where project instructions come from and
how explicit conflicts were resolved. It stores governance metadata, not copies
of business rules. Default precedence is external mandate, existing project
policy, project-local Agent rules, then Skill defaults.

`.agents/policy-differences.md` is the human-readable summary for onboarding an
existing project. It lists higher-precedence project sources that still need
confirmation, where each source should land, open explicit conflicts, and
previously-seen sources that have gone missing.

`.agents/policy-confirmations.md` is the editable follow-up draft for those
pending sources. It gives each source a suggested landing and a minimal
decision skeleton plus a candidate patch snippet so the user or Agent can
confirm authority, chosen landing, and whether an explicit conflict is needed.

Specs may record owner, risk, dependencies, and release group. Cross-project
support is visibility and release-readiness reporting only; it is not an atomic
multi-repository deployment system.

These local artifacts provide consistency, not tamper-proof attestation.
Projects needing hostile-user resistance or regulated audit guarantees must
store evidence in an external trusted system.

## Operating Guidance

Prefer `scripts/vibe.py` for common operations. Use specialized scripts only
when the dispatcher does not expose the operation.

Run `vibe.py boundary <project_root>` before accepting a Skill-level
improvement. Deterministic project contamination is blocking; heuristic
technical-detail findings require human review.

Use `vibe.py next <project_root>` when the user asks what to do next. It must
consider unresolved high-risk policy conflicts, dependency cycles, risk gates,
artifact freshness, configured command evidence, review state, release state,
and missing retros. Return one primary action rather than every possible future
step, but explain it with a short gate summary, why a later stage is not yet
chosen, and one reasonable fallback action.

Read [references/workflow-reference.md](references/workflow-reference.md) only
when you need exact command syntax, script selection, phase checklists, or
self-improvement procedures. Do not load it for ordinary conversational
guidance when the next action is already clear.

Read [references/user-guide.md](references/user-guide.md) when the user asks
what they can say to the Skill, forgets available triggers, or needs a quick
reference for natural-language commands.

Read [references/adapters/opendesign.md](references/adapters/opendesign.md)
when the user explicitly asks to use Open Design, asks how to set up Open
Design, or provides Open Design artifacts as a UI design source. Treat the file
as adapter usage guidance only; Rule 40 still governs project constraints,
contracts, gates, and evidence mapping.

Run `doctor` before resuming an old or migrated workflow. Use migration rather
than inventing missing project decisions. Keep the Skill baseline generic and
compact.

### Plan Header Digest Placeholder Format

When `vibe plan` auto-generates a plan, the header lines `规格摘要:` and
`上下文摘要:` are written with real 16-hex digests computed from spec
content and project-context respectively. **When an Agent manually drafts
a plan file** (using `apply_patch_add_file` etc.), the placeholder MUST be
a 16-character lowercase hex string — `generate_plan.py:200` regex is
strict `[0-9a-f]{16}` and any non-hex placeholder (e.g. `待生成`, `TBD`,
`TBD-on-spec-load`) silently fails to match on `--refresh-digest-only`.

Use these placeholders for manual drafts:

- ✅ `规格摘要: 0000000000000000` (16 zeros)
- ✅ `上下文摘要: 0000000000000000` (16 zeros)
- ❌ `规格摘要: 待生成` (regex fails)
- ❌ `规格摘要: TBD-on-spec-load` (regex fails)

After drafting, run `vibe plan <project_root> <spec_name>
--refresh-digest-only` to replace the placeholder with the real digest.

Why this matters: spec content is hashed (`common.spec_digest`) into a
16-hex digest; any spec change invalidates the plan digest and forces a
re-evidence / re-plan cycle on the next advance. A non-hex placeholder
breaks `refresh` silently — the agent believes the plan was refreshed
but the header still reads `待生成`, which advances fail to detect.

## apply_patch Tool Selection

When editing files, choose the tool by target-content shape. Wrong selection
causes patch metadata to leak into structured files and breaks `spec_digest`
eviction (re-evidence required).

| Tool | Use for | Avoid for |
|---|---|---|
| `apply_patch_replace_file` | Structured text (plan / spec / frontmatter / review / retro / templates / docs that get re-parsed) | None — always safe, just re-types the whole file |
| `apply_patch_update_file` | Business code (`.py` / `.js` / `.ts` / `src/` / `tests/` / single-line tweaks) | Files whose top half is YAML frontmatter (a hunk that crosses `---` will misalign) |
| `apply_patch_batch` | Multiple independent file edits in one call | Single-file edits (use `update_file`); do NOT use to emit raw `*** Begin Patch` blocks into target files — `apply_patch` is parsed by the agent runtime, not stored |

Default selection:

- Plan / spec / spec-status / frontmatter / review / retro → `replace_file`
- Source code under `src/`, `tests/`, `frontend/`, `backend/` → `update_file`
- Bulk operations (clear old evidence + write new evidence across files) → `batch`

Failure mode: writing `*** Begin Patch` and `*** End Patch` literal lines into
a `.md` file via `apply_patch_*` — the agent runtime parses these as patch
metadata, but they end up as visible content. Always review the rendered file
post-patch; if patch metadata appears in the body, re-emit the content via
`replace_file`.

## Suite Architecture

This Skill is the **core** of a suite. Auxiliary Skills (e.g. `vibe-coding-reviewer`)
live as siblings in the same monorepo. The user installs the core once; the core
links each auxiliary on demand via `vibe.py install-auxiliary --all`. Auxiliaries
share the project's `.agents/` state and only contain thin wrappers plus
role-specific instructions — they never duplicate the core's logic or carry
business knowledge. Add a new auxiliary only when a role must be performed by a
separate identity in a fresh session; do not split a single workflow's steps
into multiple Skills.
