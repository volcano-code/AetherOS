"""Offline report links the measured decisions, repeat receipts and the published UI."""

from copy import deepcopy
from hashlib import sha256
import json
from pathlib import Path
import sqlite3
from tempfile import TemporaryDirectory
from unittest import TestCase

from aetheros.history import twentyone as study


class Publication(TestCase):
    def test_data_ends_inside_the_intended_element(self):
        from scripts import aetheros_twentyone_report as page

        start, end = page.START, page.END
        template = "intro" + start + "[]" + end + "<p>tail</p>"
        payload = {"evidence": "</script><script>bad()</script>混合检索"}
        result = page.render(template, payload)
        self.assertEqual(result.count(end), 1)
        self.assertEqual(json.loads(result.split(start)[1].split(end)[0]), payload)
        self.assertEqual(page.render(result, payload), result)
        for broken in (template * 2, start, "no data"):
            with self.subTest(broken=broken), self.assertRaises(ValueError):
                page.render(broken, payload)

    def test_cache_receipt_recomputes_every_row_in_order_and_never_creates_input(self):
        from scripts import aetheros_twentyone_report as page

        with TemporaryDirectory() as folder:
            path = Path(folder) / "index.sqlite"
            with self.assertRaises((FileNotFoundError, ValueError)):
                page.cache_digest(path)
            self.assertFalse(path.exists())
            db = sqlite3.connect(path)
            self.addCleanup(db.close)
            path.chmod(0o600)
            db.execute("CREATE TABLE vectors(key TEXT PRIMARY KEY, row BLOB, seal TEXT)")
            records = []
            for i in (2, 1):
                key = sha256(bytes([i])).hexdigest()
                raw = study.vectors.bge.FORMAT.pack(*(float(j == i) for j in range(1024)))
                records.append((key, raw, sha256(key.encode() + raw).hexdigest()))
            with db:
                db.executemany("INSERT INTO vectors VALUES (?,?,?)", records)
            actual = page.cache_digest(path)
            h = sha256()
            for key, _, seal in sorted(records):
                h.update(bytes.fromhex(key + seal))
            self.assertEqual(actual["ordered_key_seal_sha256"], h.hexdigest())
            self.assertEqual(actual["rows"], 2)
            keys = {record[0] for record in records}
            self.assertEqual(page.cache_digest(path, keys), actual)
            for unexpected in (set(), {records[0][0]}, keys | {"f" * 64}):
                with self.assertRaises(ValueError):
                    page.cache_digest(path, unexpected)
            with db:
                db.execute("UPDATE vectors SET row = zeroblob(length(row))")
            with self.assertRaises(ValueError):
                page.cache_digest(path)
            # A matching checksum alone does not make a row a unit vector.
            with db:
                for key, raw, _ in records:
                    seal = sha256(key.encode() + bytes(len(raw))).hexdigest()
                    db.execute("UPDATE vectors SET seal=? WHERE key=?", (seal, key))
            with self.assertRaises(ValueError):
                page.cache_digest(path)

    def test_parent_replay_recomputes_cross_task_hits_without_encoding_or_labels(self):
        from aetheros.workbench import local_repository as local
        from scripts import aetheros_twentyone_report as page

        def parent(second):
            data = {"a.py": b"def a():\n    return 1\n", "b.py": second}
            revision = "a" * 40
            index = [row for k, v in data.items() for row in local.functions(k, v, revision)]
            return local.Repository("toy", revision, data, index, [])

        a, b = (parent(f"def b():\n    return {i}\n".encode()) for i in (2, 3))
        cohort = [("old", a, None), ("new", b, None)]
        ns = study.fingerprint(study.vectors.profile())
        rows = {}
        for k, source, _ in cohort:
            keys, _ = study.vectors.documents(source, ns)
            hits = int(k == "new")
            rows[k] = dict(
                functions=2, hits=hits, misses=2 - hits, documents=study.fingerprint(keys)
            )
        self.assertEqual(len(page.document_keys(cohort, rows)), 3)
        for wrong in (cohort[:-1], cohort[::-1], [cohort[0], ("new", a, None)]):
            with self.assertRaises(ValueError):
                page.document_keys(wrong, rows)
        with self.assertRaises(ValueError):
            page.document_keys(cohort, dict(rows, new=dict(rows["new"], hits=2, misses=0)))

    def test_checkpoint_receipt_counts_the_query_once_and_reconciles_index_time(self):
        from scripts import aetheros_twentyone_report as page

        row = dict(misses=513, batches=3, elapsed_ms=8)
        chunks = [
            dict(offset=256, size=256, duration_ns=3_200_000),
            dict(offset=512, size=2, duration_ns=1_000_000),
            dict(offset=0, size=256, duration_ns=4_700_000),
        ]
        page.check_blocks(row, chunks, 256)
        page.check_blocks(
            dict(misses=0, batches=1, elapsed_ms=8),
            [dict(offset=0, size=1, duration_ns=8_000_000)],
            256,
        )
        for bad in (chunks[:-1], chunks[::-1], chunks * 2):
            with self.assertRaises(ValueError):
                page.check_blocks(row, bad, 256)
        for field, value in (("offset", 256), ("size", 1), ("duration_ns", 2_000_000)):
            bad = deepcopy(chunks)
            bad[1][field] = value
            with self.assertRaises(ValueError):
                page.check_blocks(row, bad, 256)

    def test_published_replay_must_cover_every_source_and_actual_request(self):
        from scripts import aetheros_twentyone_report as page

        def read(key):
            return study.load(study.EV / (key + ".json"))

        plan, frozen, repeat = read("plan"), read("frozen"), read("validation")
        details = page.check_repeat(plan, frozen, repeat)
        self.assertEqual(details["rows"], sum(r["misses"] for r in repeat["cold"].values()))
        self.assertGreater(details["duration_ms"], 0)
        for keys in (
            ["live", "mode"],
            ["recorded", "probes", "E08"],
            ["cold", "E02", "documents"],
            ["cold", "E01", "hits"],
            ["cold", "E03", "batches"],
            ["cold", "E04", "functions"],
            ["cold", "E04", "elapsed_ms"],
            ["preparation", "execution"],
            ["preparation", "initial_rows"],
            ["preparation", "blocks", "E02", 0, "duration_ns"],
            ["cache", "rows"],
            ["wall_ms"],
            ["live_wall_ms"],
            ["scope"],
            ["paid_api_calls"],
            ["cache", "ordered_key_seal_sha256"],
            ["batch"],
        ):
            bad = deepcopy(repeat)
            node = bad
            for key in keys[:-1]:
                node = node[key]
            node[keys[-1]] = -1
            with self.subTest(path=keys), self.assertRaises(ValueError):
                page.check_repeat(plan, frozen, bad)

    def test_review_rebuild_matches_the_published_report(self):
        from scripts import aetheros_twentyone_report as page

        template = (study.EV / "report.html").read_text(encoding="utf-8")
        data = page.public_data(study.EV)
        self.assertEqual(list(data["tasks"]), list(data["report"]["by_task"]))
        self.assertEqual(data["report"]["usage"]["generation_calls"], 0)
        self.assertEqual(
            data["trial"]["screens"], len(study.load(study.EV / "workbench.json")["screenshots"])
        )
        self.assertEqual(page.render(template, data), template)
        self.assertNotIn("cosines", data["tasks"]["E01"])
        cold = study.load(study.EV / "validation.json")["cold"]
        for key, task in data["tasks"].items():
            values = ("hits", "misses", "batches", "elapsed_ms")
            self.assertEqual(task["indexing"], {k: cold[key][k] for k in values})

    def test_publication_binds_the_displayed_product_counts_to_the_actual_receipts(self):
        from scripts import aetheros_twentyone_report as page

        native = study.load(study.EV / "native.json")
        browser = study.load(study.EV / "workbench.json")
        details = {
            "native": page.product.check_native(native),
            "workbench": page.product.check_browser(browser, native),
            "native_sources": dict(verified_snapshots=20, execution=False),
        }
        page.check_products(native, browser, details)
        for group, key in (
            ("native", "isolated_runs"),
            ("workbench", "human_participants"),
            ("native_sources", "verified_snapshots"),
        ):
            with self.subTest(group=group), self.assertRaises(ValueError):
                bad = deepcopy(details)
                bad[group][key] += 1
                page.check_products(native, browser, bad)
