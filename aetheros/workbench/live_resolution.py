"""Place operator checkpoints at I/O boundaries without changing the registered R4-21 policy."""

from contextlib import nullcontext

from aetheros.history.admit_runner import fingerprint
from . import execution_context, grounded_revision, local_execution, resolution


class Search:
    def __init__(self, vectors, effect, lexical=None):
        self.vectors = vectors
        self.effect = effect
        self.lexical = lexical
        self.locating = True

    def stage(self, name):
        return self.effect(name) if self.effect else nullcontext()

    def score(self, repo, issue):
        # SessionIndex checks before each batch. This also checks after the final
        # batch and on memory hits, before any probe may start.
        with self.stage("index"):
            return self.vectors.score(repo, issue)

    def trace(self, *args):
        with self.stage("probe" if self.locating else "candidate"):
            return execution_context.spectrum(*args)

    def read(self, cite, text):
        with self.stage("read"):
            return local_execution.read(cite, text)

    def locate(self, repo, ticket, index, trace):
        point = (
            self.lexical(repo, ticket, trace)
            if self.lexical
            else resolution.locate(repo, ticket, index, trace)
        )
        self.locating = False
        return point

    async def decide(self, repo, ticket, ask=None, solver=None):
        async def request(prompt):
            stage = prompt["stage"]
            with self.stage("diagnose" if stage == "diagnostic" else stage):
                return await ask(prompt)

        return await grounded_revision.decide(
            repo,
            ticket,
            request if ask else None,
            self.read,
            self.trace,
            self,
            solver=solver,
            locator=self.locate,
        )


async def generate(repo, ticket, profile, root=None, *, vectors, effect):
    async with grounded_revision.local_model(profile, root) as ask:
        return await Search(vectors, effect).decide(repo, ticket, ask, resolution.Policy)


def preview(job, repo, ticket, vectors, effect):
    # Preserve resolution.preview's public receipt. The frozen helper doesn't
    # accept a trace callback, so supply one directly to its underlying locator.
    search = Search(vectors, effect)
    point = search.locate(repo, ticket, search, search.trace)
    if point["choice"] is not None:
        job["citation"] = point["probes"][point["choice"]]["sites"]["A"]
        status = "located" if ticket.inputs else "static_only"
    else:
        status = point["reason"]
    receipt = fingerprint(point)
    job["attempts"].append(
        dict(
            receipt=receipt,
            summary=dict(
                status=status, probes=len(point["probes"]), resolution=resolution.summary(point)
            ),
            error=status if point["choice"] is None else None,
        )
    )
    job.update(status=status, binding=fingerprint([job["id"], receipt]))
