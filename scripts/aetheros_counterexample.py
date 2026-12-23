"""Post-freeze development probe using a public counterexample from an injected edit."""
import argparse
import asyncio
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from scripts import aetheros_correction_probe as demo
from aetheros.history import counterexample, study_v4 as s
from aetheros.history.admission import require
from aetheros.history.snapshot import digest

SEED = "7672698111e4da2e3ff3997c59bdd343cdfcbe66131153abea76b02aa5b1548c"


STRICT = "6d58c4048139980ca54b793c164af01497c003a557fe95d9e401d64e769545b6"


async def exercise(folder, recorded=None):
    baseline = demo.load_checked(s.PUBLIC / "synthetic/report.json", SEED)
    strict = demo.load_checked(s.PUBLIC / "synthetic/strict.json", STRICT)
    cached, = strict["turns"]
    require(strict["reason"] == "unbound_counterexample", "unexpected baseline")
    config = dict(review_sha256=STRICT, seed=SEED, synthetic=True, affects_score=False, program=digest(Path(__file__).read_bytes()),
                  policy=digest(Path(counterexample.__file__).read_bytes()), runtime=demo.policy())
    require(config["runtime"] == baseline["policy"], "control drift")
    checks, turns, seen = [], [], set()
    if recorded is None:
        folder.mkdir(mode=0o700)
        s.save(folder / "started.json", config)
    else:
        require(recorded["config"] == config, "policy drift")

    def check(module, suite="public"):
        actual = demo.observe(module, suite)
        if recorded is not None:
            saved = recorded["checks"][len(checks)]
            require(s.equivalent(saved) == s.equivalent(actual)
                    and saved["run_id"] != actual["run_id"], "test drift")
            actual = saved
        if suite == "public":
            s.agent.validate_public(actual, seen, checks[0] if checks else None)
        else:
            require(actual["run_id"] not in seen, "receipt reuse")
            seen.add(actual["run_id"])
        checks.append(actual)
        return actual

    cite, = demo.function_search.search({demo.TARGET: demo.SOURCE}, digest(demo.SOURCE), demo.ISSUE)
    seed, _ = demo.patch_v4.render(demo.SOURCE, cite, demo.SEED)
    parent, failed = check(demo.SOURCE), check(seed)
    require(list(map(s.equivalent, checks)) == list(map(s.equivalent, baseline["tests"][:2]))
            and s.agent.classify(parent, failed) == "regression", "seed drift")
    flow = counterexample.alternative(demo.ISSUE, demo.patch_v4.numbered(cite, demo.SOURCE.decode().rstrip()),
                                      parent, failed, demo.SEED)
    result = dict(config=config, turns=turns, checks=checks, recovered=False)
    try:
        request = next(flow)
        while True:
            if request["stage"] == "rethink":
                # Keep the identical, validated review instead of giving the model another try.
                event = cached
            elif recorded is None:
                s.save(folder / (request["stage"]+".started"), request)
                event = await demo.generate(request)
                s.save(folder / (request["stage"]+".json"), event)
            else:
                event = recorded["turns"][len(turns)]
            s.agent._verify(request, event, seen, parent)
            turns.append(event)
            request = flow.send(event)
    except ValueError as exc:
        result["reason"] = str(exc)
    except StopIteration as done:
        result["edit"] = done.value
        try:
            module, patch = demo.patch_v4.render(demo.SOURCE, cite, done.value)
        except ValueError as exc:
            result["reason"] = str(exc)
        else:
            grant = s.agent._probe("development", 2, s.fingerprint(config), parent, patch, module)
            require(grant["grant"]["status"] == "approved", "unapproved public execution")
            result["probe"] = grant
            result["reason"] = s.agent.classify(parent, check(module))
            if result["reason"] == "public_pass":
                if recorded is None:
                    s.save(folder / "sealed.json", result)
                independent = check(module, "independent")
                if independent["matched"] == independent["total"]:
                    fresh, _ = demo.patch_v4.render(demo.SOURCE, cite, done.value)
                    result["recovered"] = s.equivalent(check(fresh, "independent")) == s.equivalent(independent)
    if recorded is None:
        s.save(folder / "report.json", result)
    else:
        require(s.fingerprint(result) == s.fingerprint(recorded), "report drift")
    return result


def main():
    cli = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    cli.add_argument("mode", choices=("run", "verify"))
    cli.add_argument("--dir", type=Path, required=True)
    cli.add_argument("--report-sha256")
    args = cli.parse_args()
    path = args.dir / "report.json"
    recorded = demo.load_checked(path, args.report_sha256) if args.mode == "verify" else None
    require(args.mode == "run" or isinstance(recorded, dict), "missing report")
    result = asyncio.run(exercise(args.dir, recorded))
    print(digest(path.read_bytes()), result["reason"], result["recovered"])


if __name__ == "__main__":
    main()
