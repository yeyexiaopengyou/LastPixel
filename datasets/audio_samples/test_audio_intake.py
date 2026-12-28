#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""LastPixel 二号位｜audio_intake.py 纯离线自测套件（仅标准库）。

安全保证：
- 所有测试 WAV、临时题目清单与输出清单均在 tempfile.TemporaryDirectory() 中生成并在测后自动彻底清理；
- 绝不向 datasets/audio_samples/dev/ 或 eval_test/ 写入任何假音频文件；
- 绝不修改 datasets/images/、receiver/speech/ 或 benchmark/ 内任何文件。
"""
from __future__ import annotations

import csv
import json
import math
import struct
import sys
sys.dont_write_bytecode = True
import tempfile
import unittest
import wave
from pathlib import Path
from typing import List

SCRIPT_DIR = Path(__file__).resolve().parent
PROJECT_ROOT = SCRIPT_DIR.parent.parent

if str(SCRIPT_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPT_DIR))

import audio_intake as ai  # noqa: E402


def make_pcm_samples(
    *,
    sr: int = 16000,
    lead_ms: int = 300,
    speech_ms: int = 800,
    tail_ms: int = 300,
    freq_hz: float = 440.0,
    amplitude: int = 12000,
) -> List[int]:
    lead = [0] * int(sr * lead_ms / 1000)
    tail = [0] * int(sr * tail_ms / 1000)
    n_speech = int(sr * speech_ms / 1000)
    speech = [
        max(-32768, min(32767, int(round(amplitude * math.sin(2.0 * math.pi * freq_hz * i / sr)))))
        for i in range(n_speech)
    ]
    return lead + speech + tail


def write_standard_wav(
    path: Path,
    samples: List[int],
    *,
    sr: int = 16000,
    channels: int = 1,
    sampwidth: int = 2,
) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with wave.open(str(path), "wb") as wf:
        wf.setnchannels(channels)
        wf.setsampwidth(sampwidth)
        wf.setframerate(sr)
        if sampwidth == 2:
            if channels == 1:
                raw = struct.pack(f"<{len(samples)}h", *samples)
            else:
                interleaved = []
                for s in samples:
                    interleaved.extend([s] * channels)
                raw = struct.pack(f"<{len(interleaved)}h", *interleaved)
        elif sampwidth == 1:
            raw = bytes(max(0, min(255, (s >> 8) + 128)) for s in samples)
        else:
            raise ValueError("unsupported test sampwidth")
        wf.writeframes(raw)


def write_extensible_wav(path: Path, samples: List[int], *, sr: int = 16000) -> None:
    """构造 WAVE_FORMAT_EXTENSIBLE (0xFFFE, 40 字节 fmt 块) 的非标准扩展头 WAV。"""
    path.parent.mkdir(parents=True, exist_ok=True)
    pcm = struct.pack(f"<{len(samples)}h", *samples)
    channels = 1
    bits = 16
    block_align = channels * (bits // 8)
    byte_rate = sr * block_align
    # KSDATAFORMAT_SUBTYPE_PCM GUID
    subformat_pcm = bytes.fromhex("0100000000001000800000aa00389b71")
    fmt_body = struct.pack(
        "<HHIIHHHHI16s",
        0xFFFE,      # WAVE_FORMAT_EXTENSIBLE
        channels,
        sr,
        byte_rate,
        block_align,
        bits,
        22,          # cbSize
        bits,        # wValidBitsPerSample
        4,           # dwChannelMask (SPEAKER_FRONT_CENTER)
        subformat_pcm,
    )
    fmt_chunk = b"fmt " + struct.pack("<I", len(fmt_body)) + fmt_body
    data_chunk = b"data" + struct.pack("<I", len(pcm)) + pcm
    riff_size = 4 + len(fmt_chunk) + len(data_chunk)
    raw = b"RIFF" + struct.pack("<I", riff_size) + b"WAVE" + fmt_chunk + data_chunk
    path.write_bytes(raw)


def write_ieee_float_wav(path: Path, *, sr: int = 16000, nframes: int = 1600) -> None:
    """构造 format=3 (IEEE float 32-bit) 非 PCM WAV。"""
    path.parent.mkdir(parents=True, exist_ok=True)
    floats = struct.pack(f"<{nframes}f", *[0.3 * math.sin(i * 0.1) for i in range(nframes)])
    fmt_body = struct.pack("<HHIIHH", 3, 1, sr, sr * 4, 4, 32)
    fmt_chunk = b"fmt " + struct.pack("<I", len(fmt_body)) + fmt_body
    data_chunk = b"data" + struct.pack("<I", len(floats)) + floats
    riff_size = 4 + len(fmt_chunk) + len(data_chunk)
    path.write_bytes(b"RIFF" + struct.pack("<I", riff_size) + b"WAVE" + fmt_chunk + data_chunk)


def write_sample_questions(path: Path) -> None:
    payload = {
        "schema_version": "1.0.0-draft",
        "items": [
            {
                "question_id": "Q-DEV-001",
                "image_id": "DEV-IMG-LAB-01",
                "split": "dev",
                "scene": "lab",
                "scene_group_id": "SG-DEV-LAB-01",
                "turn_order": 1,
                "depends_on_question_id": None,
                "prompt_text": "这台直流稳压电源标着 CURRENT 的电流显示区现在显示多少安？",
                "audio_id": None,
                "planned_audio_id": "AUD-DEV-001",
                "audio_source": "none_yet",
                "review_status": "pending_review",
            },
            {
                "question_id": "Q-DEV-003",
                "image_id": "DEV-IMG-LAB-02",
                "split": "dev",
                "scene": "lab",
                "scene_group_id": "SG-DEV-LAB-02",
                "turn_order": 1,
                "depends_on_question_id": None,
                "prompt_text": "这台黄色护套万用表屏幕上当前显示的测量读数和单位是多少？",
                "audio_id": None,
                "planned_audio_id": "AUD-DEV-003",
                "audio_source": "none_yet",
                "review_status": "pending_review",
            },
            {
                "question_id": "Q-EVAL-001",
                "image_id": "IMG-LAB-01",
                "split": "eval_test",
                "scene": "lab",
                "scene_group_id": "SG-EVAL-LAB-01",
                "turn_order": 1,
                "depends_on_question_id": None,
                "prompt_text": "画面右下角那台台式数字万用表屏幕上当前显示的读数和单位是多少？",
                "audio_id": None,
                "planned_audio_id": "AUD-EVAL-001",
                "audio_source": "none_yet",
                "review_status": "pending_review",
            },
        ],
    }
    path.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")


class AudioIntakeTests(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory(prefix="lastpixel_audio_intake_test_")
        self.tmp_root = Path(self._tmp.name)
        self.audio_root = self.tmp_root / "audio_samples"
        (self.audio_root / "dev" / "human_recorded").mkdir(parents=True)
        (self.audio_root / "dev" / "tts_synthetic_non_eval").mkdir(parents=True)
        (self.audio_root / "eval_test" / "human_recorded").mkdir(parents=True)
        self.questions_path = self.tmp_root / "questions.json"
        write_sample_questions(self.questions_path)

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def test_01_valid_wav_check_and_manifest_generation(self) -> None:
        wav_dev = self.audio_root / "dev" / "human_recorded" / "AUD-DEV-001.wav"
        wav_eval = self.audio_root / "eval_test" / "human_recorded" / "AUD-EVAL-001.wav"
        write_standard_wav(wav_dev, make_pcm_samples(freq_hz=440.0))
        write_standard_wav(wav_eval, make_pcm_samples(freq_hz=660.0))

        rc = ai.main([
            "--check",
            "--generate-manifest",
            "--audio-root", str(self.audio_root),
            "--questions", str(self.questions_path),
            "--out-dir", str(self.audio_root),
            "--speaker-tag", "SPK-TEST",
        ])
        self.assertEqual(rc, 0)

        m_json = json.loads((self.audio_root / "audio_manifest.json").read_text(encoding="utf-8"))
        self.assertEqual(len(m_json["items"]), 2)
        self.assertEqual(m_json["summary"]["dev_human_recorded_covered"], 1)
        self.assertEqual(m_json["summary"]["eval_test_human_recorded_covered"], 1)
        for item in m_json["items"]:
            self.assertEqual(item["review_status"], "pending_review")
            self.assertIsNone(item["qc_text_exact_match"])
            self.assertTrue(item["qc_decodable"])
            self.assertTrue(item["qc_no_truncation"])
            self.assertTrue(item["qc_no_excess_silence"])
            self.assertTrue(item["qc_no_clipping"])
            self.assertEqual(item["sample_rate_hz"], 16000)
            self.assertEqual(item["channels"], 1)
            self.assertEqual(item["bit_depth"], 16)
            self.assertEqual(item["duration_ms"], 1400)
            self.assertEqual(len(item["sha256"]), 64)

        with (self.audio_root / "audio_manifest.csv").open(encoding="utf-8") as f:
            rows = list(csv.DictReader(f))
        self.assertEqual(len(rows), 2)
        self.assertEqual({r["audio_id"] for r in rows}, {"AUD-DEV-001", "AUD-EVAL-001"})

    def test_02_invalid_sample_rate_channels_bitdepth_and_extensible_header(self) -> None:
        q_idx, _ = ai.load_questions_index(self.questions_path)
        cfg = ai.QCConfig()

        p_sr = self.audio_root / "dev" / "human_recorded" / "AUD-DEV-001.wav"
        write_standard_wav(p_sr, make_pcm_samples(sr=44100), sr=44100)
        r_sr = ai.inspect_wav_file(p_sr, self.audio_root, "dev", "human_recorded", q_idx, cfg)
        self.assertFalse(r_sr.passed_hard_checks)
        self.assertTrue(any("44100" in e for e in r_sr.errors))

        write_standard_wav(p_sr, make_pcm_samples(), channels=2)
        r_ch = ai.inspect_wav_file(p_sr, self.audio_root, "dev", "human_recorded", q_idx, cfg)
        self.assertFalse(r_ch.passed_hard_checks)
        self.assertTrue(any("声道" in e for e in r_ch.errors))

        write_standard_wav(p_sr, make_pcm_samples(), sampwidth=1)
        r_bit = ai.inspect_wav_file(p_sr, self.audio_root, "dev", "human_recorded", q_idx, cfg)
        self.assertFalse(r_bit.passed_hard_checks)
        self.assertTrue(any("位深" in e for e in r_bit.errors))

        write_extensible_wav(p_sr, make_pcm_samples())
        r_ext = ai.inspect_wav_file(p_sr, self.audio_root, "dev", "human_recorded", q_idx, cfg)
        self.assertFalse(r_ext.passed_hard_checks)
        self.assertTrue(any("扩展头" in e or "WAVE_FORMAT_EXTENSIBLE" in e for e in r_ext.errors))

        write_ieee_float_wav(p_sr)
        r_flt = ai.inspect_wav_file(p_sr, self.audio_root, "dev", "human_recorded", q_idx, cfg)
        self.assertFalse(r_flt.passed_hard_checks)
        self.assertTrue(any("IEEE_FLOAT" in e for e in r_flt.errors))

    def test_03_all_silence_excess_silence_truncation_and_clipping(self) -> None:
        q_idx, _ = ai.load_questions_index(self.questions_path)
        cfg = ai.QCConfig()
        p = self.audio_root / "dev" / "human_recorded" / "AUD-DEV-001.wav"

        # 全零静音
        write_standard_wav(p, [0] * 16000)
        r_sil = ai.inspect_wav_file(p, self.audio_root, "dev", "human_recorded", q_idx, cfg)
        self.assertTrue(r_sil.is_all_silent)
        self.assertFalse(r_sil.passed_hard_checks)

        # 过长空白（开头 1.3s 静音）
        write_standard_wav(p, make_pcm_samples(lead_ms=1300, speech_ms=500, tail_ms=300))
        r_long = ai.inspect_wav_file(p, self.audio_root, "dev", "human_recorded", q_idx, cfg)
        self.assertTrue(r_long.passed_hard_checks)
        self.assertFalse(r_long.qc_no_excess_silence)
        self.assertTrue(any("过长空白" in w for w in r_long.warnings))

        # 疑似切头切尾（开头 20ms，结尾 20ms）
        write_standard_wav(p, make_pcm_samples(lead_ms=20, speech_ms=600, tail_ms=20))
        r_trunc = ai.inspect_wav_file(p, self.audio_root, "dev", "human_recorded", q_idx, cfg)
        self.assertTrue(r_trunc.passed_hard_checks)
        self.assertFalse(r_trunc.qc_no_truncation)
        self.assertTrue(any("截断风险" in w for w in r_trunc.warnings))

        # 爆音/削波（满幅 32767）
        clipped_samples = make_pcm_samples(amplitude=45000)
        write_standard_wav(p, clipped_samples)
        r_clip = ai.inspect_wav_file(p, self.audio_root, "dev", "human_recorded", q_idx, cfg)
        self.assertTrue(r_clip.passed_hard_checks)
        self.assertFalse(r_clip.qc_no_clipping)
        self.assertGreater(r_clip.clipping_ratio or 0.0, cfg.max_clipping_ratio)
        self.assertTrue(any("削波" in w for w in r_clip.warnings))

    def test_container_integrity(self):
        path = self.audio_root / "dev/human_recorded/AUD-DEV-001.wav"
        write_standard_wav(path, make_pcm_samples())
        raw = path.read_bytes()
        index, _ = ai.load_questions_index(self.questions_path)
        for extra in (raw[12:36], raw[36:]):
            body = raw[8:] + extra
            path.write_bytes(b"RIFF" + struct.pack("<I",len(body)) + body)
            result = ai.inspect_wav_file(path, self.audio_root, "dev", "human_recorded", index, ai.QCConfig())
            self.assertFalse(result.passed_hard_checks)
        for offset in (4, 28):
            data = bytearray(raw)
            data[offset] ^= 1
            path.write_bytes(data)
            result = ai.inspect_wav_file(path, self.audio_root, "dev", "human_recorded", index, ai.QCConfig())
            self.assertFalse(result.passed_hard_checks)

    def test_04_duplicate_sha256_blocked(self) -> None:
        samples = make_pcm_samples(freq_hz=500.0)
        write_standard_wav(self.audio_root / "dev" / "human_recorded" / "AUD-DEV-001.wav", samples)
        write_standard_wav(self.audio_root / "dev" / "human_recorded" / "AUD-DEV-003.wav", samples)

        rc = ai.main([
            "--check",
            "--generate-manifest",
            "--audio-root", str(self.audio_root),
            "--questions", str(self.questions_path),
            "--out-dir", str(self.audio_root),
        ])
        self.assertEqual(rc, 1)
        self.assertFalse((self.audio_root / "audio_manifest.json").exists())

    def test_05_illegal_filenames_and_split_mismatch_rejected(self) -> None:
        bad_names = [
            "AUD-DEV-001-12.36V.wav",
            "AUD-DEV-001-ON.wav",
            "AUD-ON-001.wav", "AUD-LAB-001.wav", "AUD-DEV-0001.wav", "AUD-EVAL-01.wav",
            "左边绿灯亮.wav",
            "AUD-DEV-001.mp3",
        ]
        for name in bad_names:
            ok, errs = ai.check_filename(name)
            self.assertFalse(ok, f"Expected {name} to be rejected")
            self.assertTrue(len(errs) > 0)

        # 跨 split 放错目录：把 AUD-EVAL-001.wav 放进 dev/human_recorded/
        wrong_split = self.audio_root / "dev" / "human_recorded" / "AUD-EVAL-001.wav"
        write_standard_wav(wrong_split, make_pcm_samples())
        results, _, _ = ai.scan_audio_directories(self.audio_root, ("dev",), self.questions_path)
        self.assertEqual(len(results), 1)
        self.assertFalse(results[0].passed_hard_checks)
        self.assertTrue(any("split" in e for e in results[0].errors))

    def test_06_tts_synthetic_blocked_in_eval_test(self) -> None:
        rc = ai.main([
            "--check",
            "--split", "eval_test",
            "--include-dev-tts",
            "--audio-root", str(self.audio_root),
            "--questions", str(self.questions_path),
        ])
        self.assertEqual(rc, 2)

        # 若有人误在 eval_test 下建 tts_synthetic 目录放文件，同样阻断
        rogue = self.audio_root / "eval_test" / "tts_synthetic_non_eval" / "AUD-EVAL-001.wav"
        write_standard_wav(rogue, make_pcm_samples())
        _, _, global_errs = ai.scan_audio_directories(
            self.audio_root, ("eval_test",), self.questions_path
        )
        self.assertTrue(any("严禁导入正式集" in e for e in global_errs))

    def test_07_empty_directory_outputs_zero_items_manifest(self) -> None:
        rc = ai.main([
            "--check",
            "--generate-manifest",
            "--audio-root", str(self.audio_root),
            "--questions", str(self.questions_path),
            "--out-dir", str(self.audio_root),
        ])
        self.assertEqual(rc, 0)
        doc = json.loads((self.audio_root / "audio_manifest.json").read_text(encoding="utf-8"))
        self.assertEqual(doc["items"], [])
        self.assertEqual(doc["summary"]["real_covered_total"], 0)
        with (self.audio_root / "audio_manifest.csv").open(encoding="utf-8") as f:
            rows = list(csv.reader(f))
        self.assertEqual(len(rows), 1)  # 仅表头，0 数据行

    def test_08_single_file_cli_mode(self) -> None:
        wav_dev = self.audio_root / "dev" / "human_recorded" / "AUD-DEV-001.wav"
        write_standard_wav(wav_dev, make_pcm_samples())
        rc_ok = ai.main([
            "--check",
            "--file", str(wav_dev),
            "--audio-root", str(self.audio_root),
            "--questions", str(self.questions_path),
        ])
        self.assertEqual(rc_ok, 0)

        write_standard_wav(wav_dev, [0] * 16000)
        rc_bad = ai.main([
            "--check",
            "--file", str(wav_dev),
            "--audio-root", str(self.audio_root),
            "--questions", str(self.questions_path),
        ])
        self.assertEqual(rc_bad, 1)

    def test_09_end_to_end_validate_data_py_json_and_csv(self) -> None:
        """只读导入 benchmark/validate_data.py，验证生成的 JSON 与 CSV 清单均 0 错误通过双向校验。"""
        bench_dir = PROJECT_ROOT / "benchmark"
        if str(bench_dir) not in sys.path:
            sys.path.insert(0, str(bench_dir))
        import validate_data as vd  # type: ignore

        write_standard_wav(
            self.audio_root / "dev" / "human_recorded" / "AUD-DEV-001.wav",
            make_pcm_samples(freq_hz=420.0),
        )
        write_standard_wav(
            self.audio_root / "eval_test" / "human_recorded" / "AUD-EVAL-001.wav",
            make_pcm_samples(freq_hz=620.0),
        )
        rc = ai.main([
            "--generate-manifest",
            "--audio-root", str(self.audio_root),
            "--questions", str(self.questions_path),
            "--out-dir", str(self.audio_root),
        ])
        self.assertEqual(rc, 0)

        # 在临时目录中构造已绑定这两条 audio_id 的题目清单副本，检验 1:1 双向校验
        q_doc = json.loads(self.questions_path.read_text(encoding="utf-8"))
        q_doc["items"][0]["audio_id"] = "AUD-DEV-001"
        q_doc["items"][0]["audio_source"] = "human_recorded"
        q_doc["items"][2]["audio_id"] = "AUD-EVAL-001"
        q_doc["items"][2]["audio_source"] = "human_recorded"
        linked_q_json = self.tmp_root / "questions_linked.json"
        linked_q_json.write_text(json.dumps(q_doc, ensure_ascii=False, indent=2), encoding="utf-8")

        linked_q_csv = self.tmp_root / "questions_linked.csv"
        q_cols = [
            "question_id", "image_id", "split", "scene", "scene_group_id",
            "turn_order", "depends_on_question_id", "prompt_text",
            "audio_id", "audio_source", "review_status",
        ]
        with linked_q_csv.open("w", encoding="utf-8", newline="") as f:
            w = csv.writer(f)
            w.writerow(q_cols)
            for row in q_doc["items"]:
                w.writerow(["" if row.get(c) is None else row.get(c) for c in q_cols])

        rep_json = vd.build_report(
            str(PROJECT_ROOT / "datasets" / "images" / "manifest.json"),
            str(linked_q_json),
            str(self.audio_root / "audio_manifest.json"),
        )
        self.assertTrue(rep_json["ok"], f"JSON validate_data failed: {rep_json['errors']}")
        self.assertEqual(rep_json["error_count"], 0)
        self.assertEqual(rep_json["stats"]["audio_total"], 2)
        self.assertEqual(rep_json["stats"]["audios_referenced_by_questions"], 2)

        rep_csv = vd.build_report(
            str(PROJECT_ROOT / "datasets" / "images" / "manifest.csv"),
            str(linked_q_csv),
            str(self.audio_root / "audio_manifest.csv"),
        )
        self.assertTrue(rep_csv["ok"], f"CSV validate_data failed: {rep_csv['errors']}")
        self.assertEqual(rep_csv["error_count"], 0)
        self.assertEqual(rep_csv["stats"]["audio_total"], 2)


if __name__ == "__main__":
    unittest.main(verbosity=2)
