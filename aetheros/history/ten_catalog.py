"""Preregister identities, admission and retrieval separately from blind generation."""
from pathlib import Path

from . import search_v3, study_v4 as s, ten_recent, ten_older, ten_claw, ten_support
from .admission import require
from .admit_runner import fingerprint
from .snapshot import digest

KEYS = [f"T{i:02}" for i in range(1, 11)]
ROOT = s.ROOT
PUBLIC = ROOT / "docs/evidence/r4-10"
FILES = sorted(set(s.SOURCES + ["aetheros/history/" + name + ".py" for name in (
    "ten_catalog", "ten_support", "ten_recent", "ten_older", "ten_claw",
    "reserve_cases", "reserve_checks")]))


def cohort():
    cases = (*ten_recent.cohort(), *ten_older.cohort(), *ten_claw.cohort())
    require(all(isinstance(c, ten_support.HistoryCase) for c in cases)
            and [c.key for c in cases] == KEYS, "wrong schedule")
    return cases


def sources(paths):
    return {p: digest((ROOT / p).read_bytes()) for p in sorted(set(paths))}


def controls(data, seen):
    require(set(data) == set(KEYS), "wrong cohort")
    for record in data.values():
        for side in ("parent", "fixed"):
            s._runs(record[side], record["fixed"], seen)
            public = record["public"][side]
            s.agent.validate_public(public, seen, record["public"]["parent"])
            rows = [public, *record[side]]
            require(len({r["collection_sha256"] for r in rows}) == 3 and all(
                r["total"] >= ten_support.MINIMUM[r["suite"]] and 0 < r["matched"] <= r["total"]
                and (r["matched"] == r["total"]) == (side == "fixed") for r in rows), "invalid admission")


def catalog(repo, results):
    cases = cohort()
    specs = [c.spec(repo) for c in cases]
    # Older aggregate artifacts also contain the same upstream revisions. Avoid
    # silently re-admitting any of them as independent positions.
    past = list((ROOT / "docs/evidence").glob("r[34]-0[1-9]/**/*.json"))
    old = b"\n".join(p.read_bytes() for p in past if "r4-10" not in p.parts and p.stat().st_size < 8_000_000)
    require(len({c.repository for c in cases}) == 2
            and len({c.fixed.commit for c in cases}) == len(KEYS)
            and len({(c.repository, c.path, c.symbol) for c in cases}) == len(KEYS)
            and all(c.fixed.commit.encode() not in old for c in cases), "require ten new defects")
    controls(results, set())
    return dict(schedule=KEYS, tasks=specs, files=sources(FILES), controls=results,
                retrieval=search_v3.profile(), setup="parent-only precompute; no rank feedback during development")


def prepare(repo, folder, admissions):
    folder.mkdir(mode=0o700)
    data = {key: s._read(admissions / (key+".json")) for key in KEYS}
    s.save(folder / "catalog.json", catalog(repo, data))
    return digest((folder / "catalog.json").read_bytes())


def checked(repo, folder, pin):
    record = s.pair_protocol.load_checked(Path(folder) / "catalog.json", pin)
    require(fingerprint(catalog(repo, record["controls"])) == fingerprint(record), "catalog drift")
    return record


def encode(repo, folder, pin):
    checked(repo, folder, pin)
    for case in cohort():
        dest = folder / (case.key+".json")
        view = case.inputs(repo)
        if dest.exists():
            search_v3.replay(view, s._read(dest))
        else:
            index = search_v3.precompute(view)
            s.save(dest, index)
            print(case.key, index["elapsed_ms"], flush=True)
