# ADR 0006: Evidence-led runtime evolution and cloud provider acceptance

- Status: Accepted for planning; upgrade not executed
- Date: 2026-12-11

## Context

Phase 1.6 establishes durable admission for the existing workspace and narrow
registry consumers. It does not establish a model-generated Issue repair loop,
an Agent task-success benchmark, or admission across the complete Hermes
runtime. The next product milestone needs real bounded proposals, independent
evaluation and a reviewable application flow. The longer-term Personal Agent
direction remains; it does not expand the immediate implementation scope.

Runtime selection should follow maintainability and measured task outcomes.
Upstream feature availability is not evidence that AetherOS integrates that
feature. Deterministic contract counts are not model task-success rates.

## Verified upstream baseline

The following observations were checked on 2026-12-11. They record that check,
not a promise that the same release will remain latest.

| Reference | Verified identity or timestamp |
|---|---|
| AetherOS validated Hermes pin | `f7e2898aaefc8f967dbf7345e3999a65672fe60e` |
| Pin committer timestamp | `2026-11-18T04:41:30Z` |
| Latest non-prerelease returned by GitHub | `v1.0.2` |
| Annotated tag object for v1.0.2 | `1b2bfa83bc7b66bfeafaacacaf711e560df19ee6` |
| Commit referenced by that tag object | `750c82d8c6ea29fe0d431cd71d4baef86692eb64` |
| GitHub release publication timestamp | `2026-12-11T08:05:57Z` |
| Date written in the v1.0.2 release notes | `2026-12-10` |

The [release API][latest-api], [tag ref][tag-ref] and [annotated tag][tag-object]
were checked separately; `target_commitish` alone is not a verified commit pin.
The [existing commit][old-commit] is a November snapshot, not evidence of an
abandoned runtime. The publication timestamp and the date in the
[v1.0.2 notes][release-102] are intentionally recorded separately.

The [v1.0.0 release][release-100] describes continuing work on MCP management,
reconnection and OAuth, subagent recovery, prompt-cache lifecycle, plugins and
the Desktop/Webapp. It also describes changed defaults and migration concerns,
including optional automatic subagent resumption, delegation limits, plugin
migrations and storage interfaces. Some release checks were explicitly waived.
These are reasons to test our own integration, not proof that it is incompatible.
Neither upstream feature lists nor a stable tag establish our acceptance result.

## Decision

Keep Hermes as the sole runtime under [ADR 0001](0001-hermes-runtime-and-control-plane.md).
Keep a narrow adapter and retain AetherOS ownership of identity, task state,
approval, capability admission, effect consumption, settlement and UNKNOWN
reconciliation. This ADR records a development plan; it changes no runtime pin,
credentials, tool exposure or execution behavior.

Use v1.0.2 at the exact commit above as the first comparison candidate in
**Phase 1.7a**. A passed candidate may receive a separate, reviewable pin update.
Do not track `main`, `latest` or canary tags as the executable dependency, and
do not enable new upstream features merely because an upgrade contains them.

### Static observations, not compatibility acceptance

The [candidate AIAgent facade][new-facade] still declares the parameters used by
the [existing AetherOS worker][aetheros-worker], including explicit iteration
limits, empty toolsets and the memory/context/background-review switches.
`run_conversation` and `close()` remain exposed. The candidate's cleanup includes
cancelling prompt-cache warming. None of these source observations demonstrates
a successful provider call, complete termination or unchanged runtime behavior.

Both the [old initializer][old-init] and [candidate initializer][new-init] perform
startup recovery and plugin discovery before producing the tool snapshot.
`enabled_toolsets=[]` is not an import sandbox. The candidate also moves tool
implementation behind `tools.schemas`, `tools.calls` and `tools.toolsets`; the
[old module name][compat-module] remains a compatibility shim. Import and
registry probes must inspect actual loaded modules and dispatch behavior.

The candidate's [safe-worker policy][private-policy] identifies itself as a
private bootstrap facility, not a sandbox or public launch switch. Do not adopt
private bypasses as a substitute for the existing AetherOS execution boundary.

### Phase 1.7a: isolated comparison and acceptance

Run the validated pin and candidate in separate disposable environments with
exact source, dependency, Python and configuration identities. Preserve the old
baseline and its evidence. Record incompatible behavior before attempting fixes.

The comparison must cover:

1. All existing required contract, Hermes registry/workspace/admission,
   recovery, Docker, approval-browser, GitHub, packaging and compliance gates.
   Preserve their real-versus-simulated provider boundaries in the report.
2. Actual `AIAgent` import, initialization and cleanup in a clean profile;
   constructor inspection or a fake facade alone cannot pass this gate.
3. Startup plugin discovery, migration hooks, environment/configuration reads,
   unexpected file/network activity and model-visible tool definitions. Keep
   default model toolsets disabled and reject unreviewed capability expansion.
4. Iteration and wall-time limits, cancellation, child cleanup, provider retry
   behavior, auxiliary model requests, background review and cache warming.
   Observe the complete request/cost boundary, including activity after a result.
5. An explicitly enabled real-provider proposal acceptance run, only with
   authorized credentials and an authorized token/spend/time budget. Record
   provider/model, runtime SHA, request usage, latency and failure categories.
   Model proposals do not grant edit, test or delivery authority.

Only a candidate that passes the applicable gates may replace the pin. Keep the
old SHA available for rollback. A missing required provider run leaves acceptance
blocked; deterministic tests remain useful but do not convert that gap to passed.
No compatibility test or runtime upgrade has been executed by this planning ADR.

### Bounded amendment to ADR 0003

[ADR 0003](0003-cloud-first-development.md) previously assigned all live provider
authentication and billable calls to local acceptance. Amend only that part:
provider acceptance may run in an explicitly enabled, protected cloud workflow
when the user has authorized its credentials, quota and spending bounds.

Keep secrets outside source and artifacts, prevent their use by untrusted PR
code, and publish a sanitized result with the tested commit and environment.
Absence of configured credentials or quota is reported as **blocked**; no silent
mock fallback or skip-to-pass is permitted. Fake-provider checks retain their
own explicit labels. This planning change does not configure credentials,
dispatch a paid workflow or invoke a model.

User-specific desktop/browser permissions, local Hermes profiles, GPU inference
and GPU resource measurements remain local acceptance responsibilities. Cloud
acceptance does not certify those environments. The other ADR 0003 decisions
continue to apply, including reviewable PRs and the existing merge boundary.

### Upgrade and replacement triggers

Review upgrades when a real product requirement is blocked, a relevant security
or maintenance issue requires action, or measured task quality/cost justifies
the change. Use the same versioned task set, independent oracle, constraints
and budget when comparing candidates; report failures and cost as well as wins.
Popularity or framework-name coverage alone does not justify a migration.

If Hermes cannot support the required boundary or its maintenance cost becomes
unacceptable, document the evidence and propose a separate replacement ADR.
That decision must explain state/protocol migration and preserve approvals and
non-replayable effects. Do not silently add a second runtime alongside Hermes.

## Consequences

The near-term sequence is bounded Issue context to model proposal, existing
independent approvals and execution, limited repair, independent evaluation,
and a demonstrable application. Runtime investigation supports this sequence
without becoming a prerequisite to every unrelated planning or evaluation task.
MCP, retrieval, Skills and broader Personal Agent work retain explicit admission
and evaluation gates. Upstream capabilities remain upstream-only until those
product paths are implemented and accepted.

[latest-api]: https://api.github.com/repos/NousResearch/hermes-agent/releases/latest
[tag-ref]: https://api.github.com/repos/NousResearch/hermes-agent/git/ref/tags/v1.0.2
[tag-object]: https://api.github.com/repos/NousResearch/hermes-agent/git/tags/1b2bfa83bc7b66bfeafaacacaf711e560df19ee6
[old-commit]: https://github.com/NousResearch/hermes-agent/commit/f7e2898aaefc8f967dbf7345e3999a65672fe60e
[release-100]: https://github.com/NousResearch/hermes-agent/releases/tag/v1.0.0
[release-102]: https://github.com/NousResearch/hermes-agent/releases/tag/v1.0.2
[new-facade]: https://github.com/NousResearch/hermes-agent/blob/750c82d8c6ea29fe0d431cd71d4baef86692eb64/run_agent.py
[aetheros-worker]: https://github.com/volcano-code/AetherOS/blob/99f015db1c4123467de9ba28ce1df65f1f27f0f6/aetheros/integrations/hermes/worker.py
[old-init]: https://github.com/NousResearch/hermes-agent/blob/f7e2898aaefc8f967dbf7345e3999a65672fe60e/agent/agent_init.py
[new-init]: https://github.com/NousResearch/hermes-agent/blob/750c82d8c6ea29fe0d431cd71d4baef86692eb64/agent/agent_init.py
[compat-module]: https://github.com/NousResearch/hermes-agent/blob/750c82d8c6ea29fe0d431cd71d4baef86692eb64/model_tools.py
[private-policy]: https://github.com/NousResearch/hermes-agent/blob/750c82d8c6ea29fe0d431cd71d4baef86692eb64/agent/safe_worker_policy.py
