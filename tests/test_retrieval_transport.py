"""No Docker daemon required to exercise byte, time and cancellation bounds."""

from contextlib import ExitStack
import os
from threading import Event, Timer
import unittest
from unittest.mock import patch

from scripts.ci.retrieval_transport import connect, exchange, verify_container
from aetheros.retrieval.protocol import MAX_FRAME


class TransportTests(unittest.TestCase):
    def setUp(self):
        self.stop = Event()
        stack = self.enterContext(ExitStack())
        r, w = os.pipe()
        self.reader = stack.enter_context(os.fdopen(r, "rb", buffering=0))
        self.write = stack.enter_context(os.fdopen(w, "wb", buffering=0))
        self.sink = stack.enter_context(open(os.devnull, "wb"))

    def test_reject_unexpected_and_oversized_frames(self):
        for wire in (b'{}\n{}\n', b'{"a":1,"a":1}\n'):
            self.write.write(wire)
            with self.assertRaises(ValueError):
                exchange(self.sink, self.reader, {}, self.stop, .2)
        with self.assertRaises(ValueError):
            exchange(self.sink, self.reader, {"x": "a" * MAX_FRAME}, self.stop, .2)

    def test_timeout_and_cancellation_interrupt_stalled_peer(self):
        with self.assertRaises(TimeoutError):
            exchange(self.sink, self.reader, {}, self.stop, .02)
        timer = Timer(.02, self.stop.set)
        timer.start()
        self.addCleanup(timer.join)
        with self.assertRaises(InterruptedError):
            exchange(self.sink, self.reader, {}, self.stop, 2)

    def test_cancellation_during_wait_prevents_next_write(self):
        def cancelled(_reads, writes, _errors, _timeout):
            self.stop.set()
            return [], writes, []

        receive, send = os.pipe()
        with os.fdopen(send, "wb", buffering=0) as writer, os.fdopen(receive, "rb") as receiver:
            with patch("select.select", side_effect=cancelled), self.assertRaises(InterruptedError):
                exchange(writer, self.reader, {"payload": 1}, self.stop, .1)
            writer.close()
            self.assertEqual(receiver.read(), b"")

    def test_missing_create_ack_reconciles_only_the_labelled_unique_name(self):
        controls = []
        cid = b"1" * 64

        def control(profile, *args):
            controls.append(args)
            if args[0] == "create":
                raise TimeoutError
            if args[0] == "ps" and len(controls) == 2:
                return cid
            if args[0] == "rm":
                return cid
            return b""

        with patch("scripts.ci.retrieval_transport._control", side_effect=control):
            with self.assertRaises(TimeoutError):
                with connect("sha256:" + "0"*64, {}, "x", "y", self.stop):
                    self.fail("unconfirmed launch")
        self.assertEqual(len(controls), 4)
        name = controls[0][controls[0].index("--name") + 1]
        self.assertIn("label=io.aetheros.run=" + name, controls[1])
        self.assertIn("name=^/" + name + "$", controls[1])
        self.assertEqual(controls[2], ("rm", "-f", cid.decode()))

    def test_wrong_container_is_not_admitted(self):
        with self.assertRaises(ValueError):
            verify_container({"Config": {}, "HostConfig": {}}, "sha256:" + "0"*64)
