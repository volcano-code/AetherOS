from concurrent.futures import ThreadPoolExecutor
from dataclasses import fields, replace
from datetime import datetime, timedelta, timezone
from pathlib import Path
import tempfile
import threading
import traceback
import unittest
from unittest.mock import patch

from aetheros.effects import EffectStatus, EffectTransitionError
from aetheros.effects.gateway import (
    DispatchDenied,
    DispatchGateway,
    DispatchOutcomeUnknown,
    Outcome,
    ToolIdentity,
    DispatchScope,
    content_digest,
)
from aetheros.ledger import ConcurrentAppendError, SQLiteEventStore
from aetheros.ledger.models import canonical_json
from aetheros.security.approval import ApprovalRequest, ApprovalStatus, decide


class SimulatedCancellation(BaseException):
    pass


class DispatchGatewayTests(unittest.TestCase):
    def setUp(self):
        self.store = SQLiteEventStore()
        self.now = datetime(2026, 12, 1, tzinfo=timezone.utc)
        self.scope = DispatchScope(
            principal_id="agent-1", approver_id="owner-1", task_id="task-1",
            execution_id="execution-1", hermes_session_id="session-1",
            profile_id="profile-1", harness_digest="a" * 64, origin="hermes.registry",
        )
        self.tool = ToolIdentity("reviewed-tool", "b" * 64, "c" * 64)
        self.gateway = DispatchGateway(self.store, self.scope, clock=lambda: self.now)
        self.calls = []

    def tearDown(self):
        self.store.close()

    def prepare(self, gateway=None, **kwargs):
        gateway = gateway or self.gateway
        return gateway.prepare(
            self.tool, kwargs.pop("arguments", {"document": {"tags": ["draft"]}}),
            expires_at=kwargs.pop("expires_at", self.now + timedelta(minutes=1)),
            **kwargs,
        )

    def approve(self, action):
        request = ApprovalRequest("approval-1", self.scope.approver_id, action.action_digest)
        return decide(
            request, actor_id=self.scope.approver_id,
            action_digest=action.action_digest, approve=True,
        )

    def permitted(self, gateway=None, **kwargs):
        gateway = gateway or self.gateway
        action = self.prepare(gateway, **kwargs)
        return action, gateway.issue_permit(action, self.approve(action))

    def invoke(self, arguments):
        self.calls.append(arguments)
        return {"confirmed": True}

    def snapshot(self, action, gateway=None):
        return (gateway or self.gateway).effects.get(action.stream_id, action.effect_id)

    def test_every_bound_field_changes_digest_and_rejects_old_permit(self):
        action, permit = self.permitted()
        variants = {}
        for field in fields(self.scope):
            value = "d" * 64 if field.name == "harness_digest" else "different-" + field.name
            variants["scope." + field.name] = replace(
                action, scope=replace(self.scope, **{field.name: value}),
            )
        for field in fields(self.tool):
            value = "different-tool" if field.name == "name" else "e" * 64
            variants["tool." + field.name] = replace(
                action, tool=replace(self.tool, **{field.name: value}),
            )
        variants["effect_id"] = replace(action, effect_id="another-effect")
        variants["arguments"] = replace(action, arguments={"document": {"tags": ["publish"]}})
        variants["expires_at"] = replace(action, expires_at=action.expires_at + timedelta(seconds=1))
        for name, changed in variants.items():
            with self.subTest(field=name):
                self.assertNotEqual(changed.action_digest, action.action_digest)
                with self.assertRaises(DispatchDenied):
                    self.gateway.dispatch(changed, permit, self.invoke,
                                          classify_result=lambda _: Outcome.SUCCEEDED)
        self.assertEqual(self.calls, [])
        self.assertEqual(self.snapshot(action).status, EffectStatus.PERMITTED)

    def test_receipt_must_bind_host_approver_and_exact_action(self):
        action = self.prepare()
        approved = self.approve(action)
        invalid = (
            replace(approved, user_id="another-user"),
            replace(approved, decided_by="another-actor"),
            replace(approved, decided_by=None),
            replace(approved, status=ApprovalStatus.PENDING),
            replace(approved, status=ApprovalStatus.DENIED),
            replace(approved, action_digest="sha256:" + "f" * 64),
        )
        for receipt in invalid:
            with self.subTest(receipt=receipt):
                with self.assertRaises(DispatchDenied):
                    self.gateway.issue_permit(action, receipt)
        self.assertEqual(self.snapshot(action).status, EffectStatus.INTENT_RECORDED)
        self.gateway.issue_permit(action, approved)
        self.assertEqual(self.snapshot(action).status, EffectStatus.PERMITTED)

    def test_permit_fields_cannot_be_replaced_with_caller_supplied_authority(self):
        action, permit = self.permitted()
        invalid = (
            replace(permit, effect_id="another-effect"),
            replace(permit, action_digest="sha256:" + "f" * 64),
            replace(permit, permit_id="another-permit"),
        )
        for changed in invalid:
            with self.subTest(permit=changed):
                with self.assertRaises((DispatchDenied, EffectTransitionError)):
                    self.gateway.dispatch(action, changed, self.invoke,
                                          classify_result=lambda _: Outcome.SUCCEEDED)
        self.assertEqual(self.calls, [])
        self.assertEqual(self.snapshot(action).status, EffectStatus.PERMITTED)

    def test_expired_prepare_or_approval_does_not_create_authority(self):
        with self.assertRaises(DispatchDenied):
            self.prepare(effect_id="expired", expires_at=self.now)
        self.assertEqual(self.store.verify_stream("effect:expired"), ())
        action = self.prepare()
        self.now = action.expires_at
        with self.assertRaises(DispatchDenied):
            self.gateway.issue_permit(action, self.approve(action))
        self.assertEqual(self.snapshot(action).status, EffectStatus.INTENT_RECORDED)

    def test_expired_dispatch_does_not_consume_or_invoke(self):
        action, permit = self.permitted()
        self.now = action.expires_at
        with self.assertRaises(DispatchDenied):
            self.gateway.dispatch(action, permit, self.invoke,
                                  classify_result=lambda _: Outcome.SUCCEEDED)
        self.assertEqual(self.calls, [])
        self.assertEqual(self.snapshot(action).status, EffectStatus.PERMITTED)

    def test_expiry_while_consuming_permit_does_not_invoke_or_allow_replay(self):
        action, permit = self.permitted()
        original_begin = self.gateway.effects.begin_dispatch

        def begin_then_expire(**kwargs):
            started = original_begin(**kwargs)
            self.now = action.expires_at
            return started

        with patch.object(self.gateway.effects, "begin_dispatch", side_effect=begin_then_expire):
            with self.assertRaises(DispatchOutcomeUnknown):
                self.gateway.dispatch(action, permit, self.invoke,
                                      classify_result=lambda _: Outcome.SUCCEEDED)
        self.assertEqual(self.calls, [])
        self.assertEqual(self.snapshot(action).status, EffectStatus.UNKNOWN)
        self.now -= timedelta(seconds=1)
        with self.assertRaises(EffectTransitionError):
            self.gateway.dispatch(action, permit, self.invoke,
                                  classify_result=lambda _: Outcome.SUCCEEDED)

    def test_nested_arguments_are_frozen_and_handler_receives_a_fresh_copy(self):
        original = {"document": {"tags": ["draft"]}}
        action, permit = self.permitted(arguments=original)
        digest = action.action_digest
        original["document"]["tags"].append("unapproved")
        with self.assertRaises(TypeError):
            action.arguments["document"]["tags"] = ("replacement",)
        with self.assertRaises(TypeError):
            action.arguments["document"]["tags"][0] = "replacement"

        def mutate_copy(arguments):
            self.assertEqual(arguments, {"document": {"tags": ["draft"]}})
            self.assertEqual(self.snapshot(action).status, EffectStatus.DISPATCH_STARTED)
            arguments["document"]["tags"].append("handler-local")
            return {"confirmed": True}

        self.gateway.dispatch(action, permit, mutate_copy, classify_result=lambda _: Outcome.SUCCEEDED)
        self.assertEqual(action.copy_arguments(), {"document": {"tags": ["draft"]}})
        self.assertEqual(action.action_digest, digest)

    def test_known_success_and_failure_preserve_the_handler_result(self):
        for outcome, expected in ((Outcome.SUCCEEDED, EffectStatus.SUCCEEDED),
                                  (Outcome.FAILED, EffectStatus.FAILED)):
            with self.subTest(outcome=outcome):
                action, permit = self.permitted()
                result = {"confirmed_outcome": outcome.value, "data": ["unchanged", {"n": 1}]}
                returned = self.gateway.dispatch(
                    action, permit, lambda _: result, classify_result=lambda _: outcome,
                )
                self.assertIs(returned, result)
                snapshot = self.snapshot(action)
                self.assertEqual(snapshot.status, expected)
                self.assertEqual(snapshot.result_digest, "sha256:" + content_digest(result))

    def test_error_strings_and_invalid_classifier_results_do_not_imply_success(self):
        for classification in (Outcome.UNKNOWN, "succeeded", None):
            with self.subTest(classification=classification):
                action, permit = self.permitted()
                with self.assertRaises(DispatchOutcomeUnknown):
                    self.gateway.dispatch(
                        action, permit, lambda _: '{"error":"network timeout after send"}',
                        classify_result=lambda _: classification,
                    )
                self.assertEqual(self.snapshot(action).status, EffectStatus.UNKNOWN)

    def test_handler_and_classifier_exceptions_are_unknown_and_not_retried(self):
        for failure_site in ("handler", "classifier"):
            with self.subTest(failure_site=failure_site):
                action, permit = self.permitted()

                def handler(arguments):
                    self.calls.append(arguments)
                    if failure_site == "handler":
                        raise TimeoutError("transport failed after send")
                    return {"received": True}

                def classifier(result):
                    raise ValueError("unrecognized connector response")

                with self.assertRaises(DispatchOutcomeUnknown):
                    self.gateway.dispatch(action, permit, handler, classify_result=classifier)
                self.assertEqual(self.snapshot(action).status, EffectStatus.UNKNOWN)
                count = len(self.calls)
                with self.assertRaises(EffectTransitionError):
                    self.gateway.dispatch(action, permit, handler, classify_result=classifier)
                self.assertEqual(len(self.calls), count)
        self.assertEqual(len(self.calls), 2)

    def test_base_exception_is_reraised_after_recording_unknown(self):
        action, permit = self.permitted()
        interrupted = SimulatedCancellation("worker stopped")

        def handler(arguments):
            self.calls.append(arguments)
            raise interrupted

        with self.assertRaises(SimulatedCancellation) as caught:
            self.gateway.dispatch(action, permit, handler, classify_result=lambda _: Outcome.SUCCEEDED)
        self.assertIs(caught.exception, interrupted)
        self.assertEqual(len(self.calls), 1)
        self.assertEqual(self.snapshot(action).status, EffectStatus.UNKNOWN)

    def test_failed_durable_consume_never_invokes_handler(self):
        action, permit = self.permitted()
        with patch.object(self.store, "append", side_effect=OSError("ledger unavailable")):
            with self.assertRaises(OSError):
                self.gateway.dispatch(action, permit, self.invoke,
                                      classify_result=lambda _: Outcome.SUCCEEDED)
        self.assertEqual(self.calls, [])
        self.assertEqual(self.snapshot(action).status, EffectStatus.PERMITTED)

    def test_settlement_failure_after_success_becomes_unknown(self):
        action, permit = self.permitted()
        with patch.object(self.gateway.effects, "settle", side_effect=OSError("disk failure")):
            with self.assertRaises(DispatchOutcomeUnknown):
                self.gateway.dispatch(action, permit, self.invoke,
                                      classify_result=lambda _: Outcome.SUCCEEDED)
        self.assertEqual(len(self.calls), 1)
        self.assertEqual(self.snapshot(action).status, EffectStatus.UNKNOWN)

    def test_storage_outage_after_handler_leaves_durable_nonreplayable_started_marker(self):
        with tempfile.TemporaryDirectory() as tmp:
            database = Path(tmp) / "effects.sqlite"
            with SQLiteEventStore(database) as store:
                gateway = DispatchGateway(store, self.scope, clock=lambda: self.now)
                action, permit = self.permitted(gateway)
                with patch.object(gateway.effects, "settle", side_effect=OSError("disk failure")), \
                     patch.object(gateway.effects, "mark_unknown", side_effect=OSError("disk failure")):
                    with self.assertRaises(DispatchOutcomeUnknown):
                        gateway.dispatch(action, permit, self.invoke,
                                         classify_result=lambda _: Outcome.SUCCEEDED)
                self.assertEqual(self.snapshot(action, gateway).status, EffectStatus.DISPATCH_STARTED)
            with SQLiteEventStore(database) as reopened:
                restarted = DispatchGateway(reopened, self.scope, clock=lambda: self.now)
                with self.assertRaises(EffectTransitionError):
                    restarted.dispatch(action, permit, self.invoke,
                                       classify_result=lambda _: Outcome.SUCCEEDED)
                self.assertEqual(self.snapshot(action, restarted).status, EffectStatus.DISPATCH_STARTED)
        self.assertEqual(len(self.calls), 1)

    def test_restart_after_consume_before_call_never_reuses_permit(self):
        with tempfile.TemporaryDirectory() as tmp:
            database = Path(tmp) / "effects.sqlite"
            with SQLiteEventStore(database) as store:
                gateway = DispatchGateway(store, self.scope, clock=lambda: self.now)
                action, permit = self.permitted(gateway)
                gateway.effects.begin_dispatch(
                    stream_id=action.stream_id, effect_id=action.effect_id,
                    action_digest=action.action_digest, permit_id=permit.permit_id,
                    dispatcher_id=self.scope.principal_id,
                )
            with SQLiteEventStore(database) as reopened:
                restarted = DispatchGateway(reopened, self.scope, clock=lambda: self.now)
                with self.assertRaises(EffectTransitionError):
                    restarted.dispatch(action, permit, self.invoke,
                                       classify_result=lambda _: Outcome.SUCCEEDED)
                self.assertEqual(self.snapshot(action, restarted).status, EffectStatus.DISPATCH_STARTED)
        self.assertEqual(self.calls, [])

    def test_separate_connections_racing_same_permit_invoke_exactly_once(self):
        with tempfile.TemporaryDirectory() as tmp:
            database = Path(tmp) / "effects.sqlite"
            with SQLiteEventStore(database) as first_store, SQLiteEventStore(database) as second_store:
                first = DispatchGateway(first_store, self.scope, clock=lambda: self.now)
                second = DispatchGateway(second_store, self.scope, clock=lambda: self.now)
                action, permit = self.permitted(first)
                barrier = threading.Barrier(2)
                call_lock = threading.Lock()

                def synchronized_read(store):
                    original = store.verify_stream
                    armed = True

                    def read(stream_id):
                        nonlocal armed
                        snapshot = original(stream_id)
                        if armed:
                            armed = False
                            barrier.wait(timeout=5)
                        return snapshot
                    return read

                def handler(arguments):
                    with call_lock:
                        self.calls.append(arguments)
                    return {"confirmed": True}

                def dispatch(gateway):
                    try:
                        return gateway.dispatch(action, permit, handler,
                                                classify_result=lambda _: Outcome.SUCCEEDED)
                    except (ConcurrentAppendError, EffectTransitionError) as exc:
                        return exc

                with patch.object(first_store, "verify_stream", side_effect=synchronized_read(first_store)), \
                     patch.object(second_store, "verify_stream", side_effect=synchronized_read(second_store)):
                    with ThreadPoolExecutor(max_workers=2) as pool:
                        first_future = pool.submit(dispatch, first)
                        second_future = pool.submit(dispatch, second)
                        outcomes = [first_future.result(timeout=10), second_future.result(timeout=10)]
                self.assertEqual(len(self.calls), 1)
                self.assertEqual(sum(isinstance(value, dict) for value in outcomes), 1)
                self.assertEqual(sum(isinstance(value, (ConcurrentAppendError, EffectTransitionError))
                                     for value in outcomes), 1)
                self.assertEqual(self.snapshot(action, first).status, EffectStatus.SUCCEEDED)

    def test_argument_result_and_exception_secrets_never_enter_ledger(self):
        for fail in (False, True):
            with self.subTest(fail=fail):
                secret = "NEVER_RECORD_THIS_TOKEN_5842"
                action, permit = self.permitted(arguments={"api_key": secret})

                def handler(arguments):
                    if fail:
                        raise RuntimeError(secret)
                    return {"private_result": secret}

                if fail:
                    with self.assertRaises(DispatchOutcomeUnknown) as caught:
                        self.gateway.dispatch(action, permit, handler,
                                              classify_result=lambda _: Outcome.SUCCEEDED)
                    rendered = "".join(traceback.format_exception(caught.exception))
                    self.assertNotIn(secret, rendered)
                else:
                    self.gateway.dispatch(action, permit, handler,
                                          classify_result=lambda _: Outcome.SUCCEEDED)
                encoded = canonical_json([event.hash_body()
                                          for event in self.store.verify_stream(action.stream_id)])
                self.assertNotIn(secret, encoded)
                self.assertNotIn("api_key", encoded)
                self.assertNotIn("private_result", encoded)


if __name__ == "__main__":
    unittest.main()
