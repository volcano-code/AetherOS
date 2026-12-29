"""Single-operator, opt-in Git repair. Every costly action has a durable reservation."""
from copy import deepcopy
from contextlib import contextmanager
import json
import re
from threading import Lock, Thread

from aetheros.approvals import ApprovalError
from aetheros.ledger import ConcurrentAppendError, EventAppend, GENESIS_HASH, canonical_json
from . import auto_jobs, linked_jobs, local_execution as engine, native_jobs, native_snapshot, resolution
from .local_repository import Repository, fingerprint
from .progress import Cancelled, SessionIndex, Timer
from . import causal_jobs, live_resolution
from . import acceptance, atomic_jobs, delivery_agent, delivery_bundle, recovery_agent, review_cycle, rule_search, scoped_jobs

STREAM = "workbench:local-repository:v1"
RUNNING = {"generating", "testing", "accepting"}


def fields(body, *keys):
    if (type(body) is not dict or set(body) != set(keys)
            or any(type(x) is not str or not x.strip() for x in body.values())):
        raise ApprovalError("invalid_project_request", 400)


def stoppable(job):
    # Pre-R4-21 generators own several I/O calls internally and have no boundary
    # for stopping between calls. Their separately approved test runs do.
    return job["status"] in {"testing", "accepting"} or (
        job["status"] == "generating" and bool(job.get("locate") or job.get("resolve"))
    )


def clear_unused_cache(job):
    # R4-23's timer assumes a resolution implies a vector search. Lexical jobs
    # skip the index completely. Normalize old rows only on a public copy.
    if job.get("rules_only") and job.get("model") == "lexical":
        for row in job.get("timeline", []):
            row["cache"] = None


def public(job):
    result = deepcopy(job)
    clear_unused_cache(result)
    for attempt in result["attempts"]:
        attempt.pop("code", None)
        attempt.pop("edits", None)
        attempt.pop("proofs", None)
        attempt.pop("turn", None)
        attempt.pop("events", None)
    for stage, check in result.get("checks", {}).items():
        for key in ("before", "after"):
            if key in check:
                for field in ("nodes", "selected", "failed_indices", "failures", "kind", "missing"):
                    check[key].pop(field, None)
    result.pop("operator_edits", None)
    result.pop("feedback", None)
    result.pop("examples", None)
    result.pop("public_examples", None)
    result.pop("native_feedback", None)
    return result


class LocalJobs:
    def __init__(self, queue, specs, *, test_dependencies=(), vector_cache=None, contracts=()):
        self.queue = queue
        self.lock = Lock()
        self.active = None
        self.timer = None
        self.repos = {}
        sources = {}
        for spec in specs:
            repo = Repository.open(spec)
            self.repos[repo.key] = repo
            sources[repo.key] = spec
        if not 1 <= len(self.repos) <= 8:
            raise ValueError("choose 1–8 distinct local repositories")
        self.native = native_snapshot.Registry(sources, self.repos.values(), test_dependencies)
        self.native_menu = self.native.describe()
        self.contracts = acceptance.registry(sources, contracts, test_dependencies)
        self.vectors = SessionIndex(path=vector_cache)
        self.models = engine.models()
        self.profiles = auto_jobs.configured()
        self.auto_models = auto_jobs.choices(self.profiles, self.models)

    def _guard(self, who):
        self.queue.credentials.guard(who)
        if who.owner_id != "demo:operator":
            raise ApprovalError("forbidden", 403)

    def history(self):
        jobs = {}
        events = self.queue.store.verify_stream(STREAM)
        for event in events:
            job = json.loads(canonical_json(event.payload))
            jobs[job["id"]] = job
        return jobs, events[-1].event_hash if events else GENESIS_HASH

    def _checkpoint(self, who, name=None):
        with self.lock:
            self._guard(who)
            if name:
                self.timer.enter(name)
            else:
                self.timer.check()

    def _stop(self, who, body, jobs, head):
        fields(body, "action", "id", "binding")
        job = jobs.get(body["id"])
        if (not job or self.active != job["id"] or not stoppable(job)
                or self.timer.stopping or self.timer.reservation != body["binding"]
                or job.get("progress", {}).get("reservation") != body["binding"]):
            raise ApprovalError("stale_project_review", 409)
        job["progress"] = dict(self.timer.live(), stopping=True)
        try:
            event = EventAppend(STREAM, "project.stop", who.owner_id, job)
            self.queue._command(who, [event], {STREAM: head})
        except ConcurrentAppendError:
            raise ApprovalError("project_busy", 409) from None
        self.timer.stop()
        return public(job)

    def _effect(self, who):
        @contextmanager
        def authorize(name):
            self._checkpoint(who, name)
            yield
            self._checkpoint(who, "review" if name in ("edit", "correct", "candidate") else None)
        return authorize

    def snapshot(self, who):
        self._guard(who)
        with self.lock:
            jobs, _ = self.history()
            visible = []
            for key in reversed(jobs):
                job = jobs[key]
                if job["repo"] not in self.repos:
                    continue
                item = public(job)
                if item["status"] in RUNNING:
                    if key != self.active:
                        item["status"] = "interrupted"
                        item.pop("progress", None)
                    else:
                        item["progress"] = dict(self.timer.live(), stoppable=stoppable(job))
                visible.append(item)
                if len(visible) == 20:
                    break
            return dict(enabled=True, repositories=[r.describe() for r in self.repos.values()],
                        native=deepcopy(self.native_menu),
                        contracts={k: c.summary() for k, c in self.contracts.items()},
                        rule_policy=rule_search.descriptor(),
                        resolution_policy=resolution.descriptor(),
                        recovery_policy=recovery_agent.descriptor(),
                        delivery_policy=delivery_agent.descriptor(),
                        atomic_policy=atomic_jobs.descriptor(),
                        reliable_policy=atomic_jobs.reliable_descriptor(),
                        scoped_policy=scoped_jobs.descriptor(),
                        causal_policy=causal_jobs.descriptor(),
                        retry_policy=causal_jobs.retry_descriptor(),
                        context_policy=causal_jobs.context_descriptor(),
                        statement_policy=linked_jobs.grounded_revision.descriptor(),
                        expression_policy=linked_jobs.expression_agent.descriptor(),
                        compact_policy=linked_jobs.compact_agent.descriptor(),
                        guided_policy=linked_jobs.guided_agent.descriptor(),
                        preferred_policy=linked_jobs.PREFERRED_POLICY,
                        models=self.models, auto_models=self.auto_models, jobs=visible, busy=self.active is not None)

    def _contract(self, job):
        contract = self.contracts.get(job["repo"])
        if (contract is None or job.get("contract") != contract.binding
                or job.get("native_binding") != contract.binding):
            raise ApprovalError("stale_project_review", 409)
        return contract

    def _approve(self, job, stage):
        try:
            acceptance.approve(self._contract(job), job, self._candidate(job), stage)
        except (KeyError, TypeError, ValueError, AttributeError) as exc:
            raise ApprovalError("stale_project_review", 409) from exc

    def _input(self, body):
        repo = self.repos.get(body["repo"])
        try:
            issue = auto_jobs.issue_text(body["issue"])
        except ValueError:
            raise ApprovalError("invalid_project_issue", 400) from None
        if not repo:
            raise ApprovalError("invalid_project_issue", 400)
        return repo, issue

    def submit(self, who, body):
        self._guard(who)
        if type(body) is not dict:
            raise ApprovalError("invalid_project_request", 400)
        action = body.get("action")
        if action == "plan_tests":
            fields(body, "action", "repo", "reference", "suite")
            return native_jobs.preview(self.native, body)
        if action == "search":
            fields(body, "action", "repo", "issue")
            repo, issue = self._input(body)
            return dict(hits=[dict(c, code=repo.excerpt(c), choice=fingerprint([repo.key, issue, c]))
                              for c in repo.search(issue)])
        with self.lock:
            jobs, head = self.history()
            events=[]
            if action == "stop":
                return self._stop(who, body, jobs, head)
            if action == "bundle":
                fields(body, "action", "id", "binding")
                job = jobs.get(body["id"])
                if not job or job.get("binding") != body["binding"] or job.get("status") != "verified":
                    raise ApprovalError("stale_project_review", 409)
                try:
                    return delivery_bundle.export(self._contract(job), job, self._candidate(job))
                except (KeyError, TypeError, ValueError, AttributeError) as exc:
                    raise ApprovalError("stale_project_review", 409) from exc
            if action in ("deliver", "propose", "compose", "reliable", "scoped", *causal_jobs.ACTIONS):
                extra = {"propose": ("choice", "edits"), "reliable": ("examples",), "scoped": ("examples",),
                         **dict.fromkeys(causal_jobs.ACTIONS, ("examples",))}.get(action, ())
                fields(body, "action", "id", "repo", "issue", "model", *extra)
                repo, issue = self._input(body)
                job = delivery_agent.reserve(repo, issue, body, self.auto_models, self.contracts, jobs)
                if action in ("compose", "reliable", "scoped", *causal_jobs.ACTIONS):
                    job["atomic"] = True
                if action in ("reliable", "scoped", *causal_jobs.ACTIONS):
                    ticket = auto_jobs.ticket(issue, body["examples"])
                    if action in causal_jobs.ACTIONS:
                        if not ticket.inputs or action == "causal_context" and not ticket.actual:
                            raise ApprovalError("invalid_examples", 400)
                        job["causal"] = True
                        if action != "causal":
                            job["retry"] = True
                        if action == "causal_context":
                            job["module_context"] = True
                    job.update(reliable=True, public_examples=body["examples"])
                    if action == "scoped":
                        job["scoped"] = True
            elif action == "revise":
                fields(body,"action","id","binding","proposal")
                if jobs.get(body["id"],{}).get("repo") not in self.repos:
                    raise ApprovalError("stale_project_review",409)
                parent,job=review_cycle.revise(self.native,jobs,body,self._candidate,self.auto_models, self._contract)
                events.append(EventAppend(STREAM,"project.supersede",who.owner_id,parent))
            elif action == "reproduce":
                fields(body, "action", "id", "binding", "repo", "reference", "suite")
                job = native_jobs.reserve(self.native, body, jobs)
            elif action in rule_search.ROUTES:
                fields(body, "action", "repo", "issue", "examples", "id")
                repo, issue = self._input(body)
                job = rule_search.reserve(repo, issue, body, jobs, self.native, self.contracts)
            elif action == "locate":
                fields(body, "action", "repo", "issue", "examples", "id")
                repo, issue = self._input(body)
                auto_jobs.ticket(issue, body["examples"])
                if not re.fullmatch("[a-f0-9]{32}", body["id"]):
                    raise ApprovalError("invalid_project_request", 400)
                if body["id"] in jobs:
                    raise ApprovalError("duplicate_request", 409)
                job = dict(id=body["id"], repo=repo.key, revision=repo.revision, issue=issue, locate=True,
                           model="bge", examples=body["examples"], attempts=[], round=1, auto=True,
                           status="generating", citation=dict(symbol="自主定位"), policy=resolution.VERSION)
            elif action in ("generate", "auto", "linked", "extended", "statement", "expression", "compact", "guided", "resolve", "recover"):
                auto = action != "generate"
                fields(body, "action", "repo", "issue", "model", "examples" if auto else "choice", "id")
                repo, issue = self._input(body)
                if auto:
                    auto_jobs.ticket(issue, body["examples"])
                    chosen = dict(symbol="自主定位")
                else:
                    hits = repo.search(issue)
                    chosen = next((c for c in hits if fingerprint([repo.key, issue, c]) == body["choice"]), None)
                models = self.auto_models if auto else self.models
                if (not chosen or not re.fullmatch("[a-f0-9]{32}", body["id"])
                        or body["model"] not in {m["id"] for m in models if m["ready"]}):
                    raise ApprovalError("invalid_project_choice", 400)
                if body["id"] in jobs:
                    raise ApprovalError("duplicate_request", 409)
                job = dict(id=body["id"], repo=repo.key, revision=repo.revision, issue=issue, citation=chosen,
                           model=body["model"], attempts=[], round=1, status="generating")
                if auto:
                    job.update(auto=True, examples=body["examples"])
                    if action in ("linked", "extended", "statement", "expression", "compact", "guided", "resolve", "recover"):
                        job["linked"] = True
                        if action=="recover":
                            job.update(resolve=True,public_examples=body["examples"])
                        if action in ("resolve","recover"):
                            job["guided"] = True
                            if action=="recover" and repo.key in self.contracts:
                                pin = self.contracts[repo.key].binding
                                job.update(contract=pin, native_binding=pin, test_problem=None)
                            else:
                                native_jobs.attach(self.native, job)
                        if action in ("compact", "guided", "resolve","recover"):
                            job["expression"] = True
                        if action != "linked":
                            job[action] = True
            elif action == "accept":
                fields(body, "action", "id", "binding")
                job = jobs.get(body["id"])
                if not job or job.get("binding") != body["binding"] or job["status"] != "passed":
                    raise ApprovalError("stale_project_review", 409)
                self._approve(job, "independent")
            else:
                fields(body, "action", "id", "binding")
                job = jobs.get(body["id"])
                if (not job or job["repo"] not in self.repos or job.get("binding") != body["binding"]
                        or job["status"] not in {"review", "failed", "invalid"}):
                    raise ApprovalError("stale_project_review", 409)
                if action == "reject":
                    job["status"] = "denied"
                elif action == "test" and job["status"] == "review" and (
                        job.get("resolve") or self.repos[job["repo"]].tests):
                    if job.get("contract"):
                        self._approve(job, "public")
                    else:
                        if job.get("resolve"):
                            native_jobs.approved_plan(self.native, job)
                        self._candidate(job)
                        job["status"] = "testing"
                elif (action == "correct" and not job.get("auto")
                      and job["status"] in {"failed", "invalid"} and job["round"] == 1):
                    last = job["attempts"][-1]
                    job.update(status="generating", round=2,
                               feedback=dict(error=last["error"], previous=str(last["edits"])[:340],
                                             test=last.get("after", {}).get("detail", "")[:380]))
                else:
                    raise ApprovalError("invalid_project_decision", 409)
            if self.active is not None:
                raise ApprovalError("project_busy", 409)
            if job["status"] in RUNNING:
                timer = Timer(job, action, jobs.get(job.get("parent")) if action == "revise" else None)
                job["progress"] = dict(timer.live(), stoppable=stoppable(job))
            try:
                events.append(EventAppend(STREAM, "project."+action, who.owner_id, job))
                self.queue._command(who, events, {STREAM: head})
            except ConcurrentAppendError:
                raise ApprovalError("project_busy", 409) from None
            if job["status"] in RUNNING:
                self.active = job["id"]
                self.timer = timer
                worker = Thread(target=self._work, args=(who, deepcopy(job)), name="project-worker", daemon=False)
                try:
                    worker.start()
                except RuntimeError:
                    self.timer = None
                    self.active = None
                    raise ApprovalError("project_start_failed", 503) from None
            return public(job)

    def _candidate(self, job):
        repo = self.repos[job["repo"]]
        last = job["attempts"][-1]
        if job.get("delivery"):
            if job.get("causal"):
                return causal_jobs.candidate(repo, job)
            scoped_jobs.validate(job)
            agent = atomic_jobs if job.get("atomic") else delivery_agent
            return agent.candidate(repo, job)
        if job.get("linked"):
            return linked_jobs.candidate(repo, job)
        if job.get("auto"):
            module, diff = auto_jobs.autopilot.candidate_module(repo, job["citation"], last["code"])
        else:
            module, diff = engine.render(repo, job["citation"], last["edits"])
        if last["diff"] != diff or job["binding"] != engine.binding(repo, job, module, diff):
            raise ApprovalError("project_candidate_changed", 409)
        return module

    def _generate(self, job, repo):
        attempt = engine.propose(repo, job)
        turn = attempt["turn"]
        attempt.update(tokens=turn["usage"]["total_tokens"], elapsed_ms=turn["elapsed_ms"],
                       calls=sum(len(p) for p in attempt["proofs"]), receipt=turn["sha256"])
        job["attempts"].append(attempt)
        if not attempt["error"]:
            try:
                module, diff = engine.render(repo, job["citation"], attempt["edits"])
            except ValueError as exc:
                attempt["error"] = str(exc)[:80]
            else:
                if any(a.get("diff") == diff for a in job["attempts"][:-1]):
                    attempt["error"] = "duplicate"
                else:
                    attempt["diff"] = diff
                    job.update(binding=engine.binding(repo, job, module, diff), status="review")
                    return
        job.update(status="invalid", binding=fingerprint([job["id"], job["round"], turn["sha256"]]))

    def _test(self, who, job, repo):
        last = job["attempts"][-1]
        module = self._candidate(job)
        self._checkpoint(who, "container")
        if job.get("contract"):
            stage = "independent" if job["status"] == "accepting" else "public"
            acceptance.perform(self._contract(job), job, module, stage, lambda: self._checkpoint(who))
            return
        if job.get("resolve"):
            native_jobs.test_candidate(self.native, job, module, lambda: self._checkpoint(who))
            return
        path = job["citation"]["path"]
        before = last["before"] = engine.run_tests(repo, path, repo.files[path])
        self._checkpoint(who)
        after = last["after"] = (linked_jobs.test_snapshot(repo, path, module) if job.get("linked")
                                 else engine.run_tests(repo, path, module))
        if (before["suite"] != after["suite"] or before["total"] != after["total"]
                or before["skipped"] != after["skipped"] or before["run"] == after["run"]):
            job["status"] = "inconclusive"
        elif after["failed"]:
            last["error"] = "test_failed"
            job["status"] = "failed"
        else:
            job["status"] = "passed" if before["failed"] else "unreproduced"

    def _work(self, who, job):
        try:
            self.vectors.checkpoint = lambda: self._checkpoint(who)
            self._checkpoint(who)
            repo = self.repos[job["repo"]]
            if job.get("native"):
                self._checkpoint(who, "container")
                native_jobs.execute(self.native, job, lambda: self._checkpoint(who))
            elif job.get("locate"):
                ticket = auto_jobs.ticket(job["issue"], job.pop("examples"))
                live_resolution.preview(job, repo, ticket, self.vectors, self._effect(who))
            elif job["status"] == "generating" and job.get("delivery"):
                agent = (causal_jobs if job.get("causal") else scoped_jobs if job.get("scoped")
                         else atomic_jobs if job.get("atomic") else delivery_agent)
                agent.generate(job, repo, self.profiles[job["model"]], self.vectors, self._effect(who))
            elif job["status"] == "generating" and job.get("rules_only"):
                linked_jobs.generate(job, repo, (), vectors=self.vectors, effect=self._effect(who))
            elif job["status"] == "generating" and job.get("resolve"):
                linked_jobs.generate(job, repo, self.profiles[job["model"]], vectors=self.vectors,
                                     effect=self._effect(who))
            elif job["status"] == "generating" and job.get("linked"):
                self._checkpoint(who, "generate")
                linked_jobs.generate(job, repo, self.profiles[job["model"]])
            elif job["status"] == "generating" and job.get("auto"):
                self._checkpoint(who, "generate")
                auto_jobs.generate(job, repo, self.profiles[job["model"]])
            elif job["status"] == "generating":
                self._checkpoint(who, "generate")
                self._generate(job, repo)
            else:
                self._test(who, job, repo)
            self._checkpoint(who)
        except Cancelled:
            job["status"] = "cancelled"
        except resolution.IndexUnavailable as exc:
            job.update(status=str(exc), binding=fingerprint([job["id"], str(exc)]))
        except Exception:
            job["status"] = "unconfirmed"
        finally:
            with self.lock:
                try:
                    jobs, head = self.history()
                    if jobs[job["id"]]["status"] in RUNNING:
                        if self.timer.stopping and job["status"] != "unconfirmed":
                            job["status"] = "cancelled"
                            job.setdefault("binding", fingerprint([job["id"], self.timer.reservation]))
                        self.timer.settle(job)
                        clear_unused_cache(job)
                        self.queue.store.append(stream_id=STREAM, event_type="project.settled",
                                                actor_id="project-worker", payload=job,
                                                expected_previous_hash=head)
                finally:
                    self.vectors.checkpoint = None
                    self.timer = None
                    self.active = None
