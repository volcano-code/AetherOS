"""A deterministic, data-only candidate. Use the source checkout for active tests."""

from copy import deepcopy
import unittest


class Portable(unittest.TestCase):
    def test_controlled_totals_must_reconcile_with_every_task(self):
        from scripts import aetheros_candidate as rc
        from aetheros.history import scorecard

        dev = scorecard.development()
        self.assertEqual(rc.replay.controlled(dev, "E", 12), 10)
        for key in ("wins", "pairs", "recovered", "net", "rules", "tokens", "requests", "ms"):
            changed = deepcopy(dev)
            if isinstance(changed[key], list):
                changed[key][0] += 1
            else:
                changed[key] += 1
            with self.subTest(key=key), self.assertRaises(ValueError):
                rc.replay.controlled(changed, "E", 12)
        with self.assertRaises(ValueError):
            rc.replay.controlled(dev, "F", 24)

    def test_review_does_not_expose_payload_as_active_markup(self):
        from scripts import aetheros_candidate as rc

        payload = {"issue": "</script><img src=x onerror=bad()> & 测试"}
        a = rc.html(payload)
        self.assertEqual(a, rc.html(payload))
        self.assertNotIn(b"<img", a)
        self.assertNotIn(b"https://", a)
        self.assertIn(b"default-src 'none'", a)
        self.assertIn("测试", a.decode())
        self.assertEqual(a.count(b"</script>"), 1)

    def test_release_rejects_tampering_and_extras(self):
        from scripts import aetheros_candidate as rc

        files = {name: b"simple bytes" for name in rc.replay.ASSETS}
        manifest = rc.manifest("a" * 40, files)
        rc.replay.integrity(manifest, files)
        for bad in (
            dict(files, **{"../private": "shadow"}),
            dict(files, **{"index.html": b"mutated"}),
            {},
        ):
            with self.assertRaises(ValueError):
                rc.replay.integrity(manifest, bad)

    def test_archive_is_bound_to_checkout_even_when_inner_manifest_is_rebuilt(self):
        from io import BytesIO
        from unittest.mock import patch
        from zipfile import ZIP_DEFLATED, ZipFile, ZipInfo
        from scripts import aetheros_candidate as rc

        files = {name: b"{}" for name in rc.replay.ASSETS}

        def pack(entries, *, link=False, commit="a" * 40):
            stream = BytesIO()
            with ZipFile(stream, "w") as archive:
                data = {**entries, "manifest.json": rc.encode(rc.manifest(commit, entries))}
                for name, value in data.items():
                    item = ZipInfo(name, (2026, 12, 27, 0, 0, 0))
                    item.create_system = 3
                    item.external_attr = (
                        0o120777 if link and name == "index.html" else 0o100644
                    ) << 16
                    archive.writestr(item, value, compress_type=ZIP_DEFLATED)
            return stream

        def verify(stream):
            return rc.check_archive(stream, expected_files=files, expected_source="a" * 40)

        with patch.object(rc.replay, "recount", return_value={}):
            self.assertEqual(verify(pack(files)), {"source": "a" * 40})
            for bad in [
                pack(dict(files, **{"index.html": b"replaced"})),
                pack(files, link=True),
                pack(files, commit="f" * 40),
                pack(dict(files, **{"../extra": b"extra"})),
            ]:
                with self.assertRaises(ValueError):
                    verify(bad)
