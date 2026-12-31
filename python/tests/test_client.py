# SPDX-License-Identifier: GPL-3.0-only
"""Pruebas de órdenes con una conexión simulada. Sin acceso al editor."""

import unittest
from decimal import Decimal
from unittest.mock import Mock, patch

from audatown import Audatown, AudatownError, from_ns, to_ns


def info(**changes):
    return {
        "sessionId": "1",
        "projectId": "2",
        "revision": "3",
        "grants": ["read", "selection", "transport", "rename"],
        "transport": {"state": "stopped", "epoch": "4", "positionNs": "2300000000"},
        **changes,
    }


def operation(status="observed", failure=None):
    return {"operationId": "9", "status": status, "failureCode": failure}


def ok(value):
    return {"ok": True, "data": value}


class ConversionTest(unittest.TestCase):
    def test_seconds(self):
        for value, ns in [
            (0, 0),
            ("2.500000001", 2500000001),
            (0.1 + 0.2, 300000000),
            (Decimal("0.0000000005"), 1),
            ("0.0000000004", 0),
            ("9223372036.854775807", 2**63 - 1),
        ]:
            self.assertEqual(to_ns(value), ns)
        self.assertEqual(from_ns("12500000000"), 12.5)
        self.assertEqual(from_ns(-1), -1e-9)

    def test_bad_values(self):
        for v in (None, True, -1, "bad", "2,2", float("inf"), float("nan"), "9223372036.854775808"):
            with self.assertRaises(ValueError):
                to_ns(v)
        with self.assertRaises(ValueError):
            from_ns(2.5)


class ClientTest(unittest.TestCase):
    def setUp(self):
        a = self.a = Audatown.__new__(Audatown)
        a._connection = {}
        a._sid = "1"
        a._project = None
        a._wire = Mock()
        a.timeout = 1

    def responses(self, *values):
        self.a._wire.side_effect = [ok(v) for v in values]

    def test_guards_and_unique_keys(self):
        self.responses(info(), operation(), info(), operation())
        self.a.play(2.5)
        self.a.play("2.5")
        calls = self.a._wire.call_args_list
        self.assertEqual([x.args[1] for x in calls], ["session.get", "transport.seek"] * 2)
        first = dict(calls[1].args[2])
        key = first.pop("requestKey")
        self.assertRegex(key, "^[0-9a-f]{32}$")
        self.assertNotEqual(calls[3].args[2]["requestKey"], key)
        self.assertEqual(
            first,
            {
                "sessionId": "1",
                "projectId": "2",
                "expectedRevision": "3",
                "expectedEpoch": "4",
                "targetNs": "2500000000",
                "mode": "play",
            },
        )

    def test_queued_is_not_observed(self):
        self.responses(info(), operation("queued"), operation("dispatched"), operation())
        self.assertEqual(self.a.pause()["status"], "observed")
        self.assertEqual(
            [x.args[1] for x in self.a._wire.call_args_list],
            ["session.get", "transport.pause", "operation.get", "operation.get"],
        )

    def test_explicit_poll(self):
        self.responses(info(), operation("queued"), info(), operation("failed", "USER_CANCELLED"))
        self.assertEqual(self.a.rename_clip("t_9", "c_1", "Título")["status"], "queued")
        with self.assertRaises(AudatownError) as err:
            self.a.wait(9)
        self.assertEqual((err.exception.code, err.exception.operation_id), ("USER_CANCELLED", "9"))

    def test_pending_action_id(self):
        self.responses(info(), operation("queued"))
        self.a.timeout = 0.001
        with (
            patch("audatown.client.time.perf_counter", side_effect=[10, 10, 10.01]),
            self.assertRaises(AudatownError) as err,
        ):
            self.a.resume()
        self.assertEqual((err.exception.code, err.exception.operation_id), ("PENDING", "9"))

    def test_no_retry_after_disconnect(self):
        self.a._wire.side_effect = [ok(info()), ConnectionError()]
        with self.assertRaises(AudatownError) as err:
            self.a.stop()
        self.assertEqual(err.exception.code, "RESULT_UNKNOWN")
        self.assertEqual(self.a._wire.call_count, 2)

    def test_reject_stale_context(self):
        self.responses(info(), info(projectId="6"))
        self.a.session()
        with self.assertRaises(AudatownError) as err:
            self.a.select(1, 2)
        self.assertEqual(err.exception.code, "STALE_PROJECT")
        self.responses(info(sessionId="99"))
        with self.assertRaises(AudatownError) as err:
            self.a.play(2)
        self.assertEqual(err.exception.code, "STALE_SESSION")

    def test_missing_project(self):
        self.responses(info(projectId=None))
        with self.assertRaises(AudatownError) as err:
            self.a.play()
        self.assertEqual(err.exception.code, "NO_PROJECT")

    def test_read_only(self):
        for fn in (
            self.a.pause,
            self.a.clear_loop,
            lambda: self.a.select(1, 2),
            lambda: self.a.rename_clip("t", "c", "Á"),
        ):
            self.responses(info(grants=["read"]))
            with self.assertRaises(AudatownError) as err:
                fn()
            self.assertEqual(err.exception.code, "FORBIDDEN")
        self.assertEqual(self.a._wire.call_count, 4)

    def test_input_validation_before_send(self):
        for fn in (
            lambda: self.a.select(2, 1),
            lambda: self.a.play(float("nan")),
            lambda: self.a.seek(-1),
            lambda: self.a.set_loop(0, 0.0001),
            lambda: self.a.tracks(page_size=101),
            lambda: self.a.operation("01"),
            lambda: self.a.rename_clip("t", "c", "  "),
        ):
            with self.assertRaises(ValueError):
                fn()
        self.a._wire.assert_not_called()

    def test_pagination_and_revision(self):
        p = {"items": [{"x": 1}], "nextCursor": "k", "revision": "3"}
        q = {"items": [{"x": 2}], "nextCursor": None, "revision": "3"}
        self.responses(info(), p, q)
        self.assertEqual(self.a.clips("t_1", page_size=1), [{"x": 1}, {"x": 2}])
        self.assertEqual(self.a._wire.call_args.args[2]["cursor"], "k")
        self.responses(info(), p, dict(q, revision="4"))
        with self.assertRaises(AudatownError) as err:
            self.a.effects(page_size=1)
        self.assertEqual(err.exception.code, "STALE_CURSOR")
        self.responses(info(), p, p)
        with self.assertRaises(AudatownError):
            self.a.commands()

    def test_play_at_cursor_then_resume(self):
        self.responses(info(), operation(), info(transport={"state": "paused", "epoch": "5"}), operation())
        self.a.play()
        self.assertEqual(self.a._wire.call_args.args[2]["targetNs"], "2300000000")
        self.a.play()
        self.assertEqual(self.a._wire.call_args.args[1], "transport.resume")

    def test_error_from_host(self):
        self.a._wire.side_effect = [
            ok(info()),
            {"ok": False, "error": {"code": "BUSY", "message": "ocupado", "retryable": True}},
        ]
        with self.assertRaises(AudatownError) as err:
            self.a.select_track("t_1")
        self.assertEqual(err.exception.code, "BUSY")
        self.assertTrue(err.exception.retryable)
        self.assertEqual(self.a._wire.call_count, 2)

    def test_event_batches(self):
        batch = {"items": [{"id": "5"}], "gap": True, "next": "5"}
        with patch.object(self.a, "events", return_value=batch) as events:
            listener = self.a.watch(interval=0.02)
            self.assertEqual(next(listener), batch)
            self.assertEqual(next(listener), batch)
            self.assertEqual(events.call_args.args, ("5",))
            listener.close()
