"""Check the exact JSON printed by the offline CLI without any provider or file I/O."""
import base64
import io
import json
import unittest
from contextlib import redirect_stdout

from .demo_offline_pipeline import LATE, main


class DemoTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        output = io.StringIO()
        with redirect_stdout(output):
            main(["--json"])
        cls.report = json.loads(output.getvalue())
        cls.rows = {item["scenario"]: item["timeline"] for item in cls.report["scenarios"]}

    def test_report(self):
        self.assertTrue(self.report["offline"])
        self.assertEqual(self.report["report_version"], 1)
        self.assertEqual(list(self.rows), ["normal", "manual", "interrupt", "before", "after"])
        for name, rows in self.rows.items():
            states = {}
            sequences = {}
            terminals = []
            elapsed = 0
            for row in rows:
                self.assertEqual(row["session_id"], "offline-" + name)
                self.assertIn(row["direction"], ("in", "out", "probe"))
                self.assertGreaterEqual(row["elapsed_ms"], elapsed)
                elapsed = row["elapsed_ms"]
                turn = row["turn_id"]
                self.assertEqual(row["state_before"], states.get(turn, "idle"))
                states[turn] = row["state_after"]
                self.assertIn("chunk_seq", row)
                if row["type"] in ("audio_chunk", "tts_audio_chunk"):
                    pair = (turn, row["direction"])
                    self.assertEqual(row["chunk_seq"], sequences.get(pair, 0))
                    sequences[pair] = row["chunk_seq"] + 1
                    data = base64.b64decode(row["audio_base64"], validate=True)
                    self.assertEqual(len(data), row["byte_count"])
                    self.assertNotEqual(data, LATE)
                if row["type"] in ("turn_completed", "turn_error", "cancel_ack"):
                    terminals.append(turn)
            self.assertCountEqual(terminals, states.keys())

    def test_normal(self):
        out = [r for r in self.rows["normal"] if r["direction"] == "out"]
        self.assertEqual([r["type"] for r in out], [
            "asr_partial", "asr_final", "tts_audio_chunk", "tts_audio_chunk", "turn_completed"])
        self.assertIn("万用标", out[1]["raw_text"])
        self.assertIn("万用表", out[1]["corrected_text"])
        self.assertTrue(out[1]["is_corrected"])
        self.assertIsNone(out[1]["confidence"])
        request, = [r for r in self.rows["normal"] if r["type"] == "tts_request"]
        spoken, = [r for r in self.rows["normal"] if r["type"] == "tts_input"]
        for raw, expected in [("-000.1146 mVDC", "负零零零点一一四六 mVDC"),
                              ("-000.1146 mV", "负零零零点一一四六毫伏"),
                              ("3.30 V", "三点三零伏"), ("STM32-F103", "STM32-F103")]:
            self.assertIn(raw, request["raw_text"])
            self.assertIn(expected, spoken["text"])

    def test_manual(self):
        rows = self.rows["manual"]
        final, = [r for r in rows if r["type"] == "asr_final"]
        self.assertTrue(final["is_manual_edit"])
        self.assertEqual(final["text"], "左边万用表读数是多少？")
        kinds = [r["type"] for r in rows]
        self.assertLess(kinds.index("asr_final"), kinds.index("late_asr_attempt"))
        self.assertLess(kinds.index("late_asr_attempt"), kinds.index("confirmed_question"))
        self.assertEqual(rows[kinds.index("confirmed_question")]["text"], final["text"])
        self.assertFalse(any(r["type"].startswith("asr_") for r in rows[kinds.index("late_asr_attempt"):]))

    def test_interrupt(self):
        rows = self.rows["interrupt"]
        kinds = [r["type"] for r in rows]
        self.assertEqual(kinds.count("cancel"), 2)
        self.assertIn("late_audio_attempt", kinds)
        self.assertEqual([(r["turn_id"], r["type"]) for r in rows if r["direction"] == "out"],
                         [("1", "tts_audio_chunk"), ("1", "cancel_ack"), ("2", "tts_audio_chunk"),
                          ("2", "tts_audio_chunk"), ("2", "turn_completed")])
        self.assertEqual(rows[-1]["late_audio_chunks"], 0)

    def test_failure_boundary(self):
        for name, expected in [("before", ["turn_error", "browser_fallback_required"]),
                               ("after", ["tts_audio_chunk", "turn_error"])]:
            rows = self.rows[name]
            self.assertEqual([r["type"] for r in rows if r["direction"] == "out"], expected)
            error, = [r for r in rows if r["type"] == "turn_error"]
            self.assertEqual(error["failure_stage"], name + "_first_chunk")
            self.assertEqual(error["error_code"], "disconnected")
            self.assertEqual(sum(r["type"] == "tts_request" for r in rows), 2)
            self.assertEqual(sum(r["type"] == "tts_input" for r in rows), 1)
