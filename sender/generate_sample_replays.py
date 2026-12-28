"""Generate datasets/sample-replays.json matching the exact docs/INTERFACES.md schema.

Run from repo root:
    python -m sender.generate_sample_replays
"""

from __future__ import annotations

import asyncio
import json
from pathlib import Path
from typing import Any

from communication.budget import utc_now_iso
from communication.config import load_settings
from communication.gateway import ExternalModelGateway
from communication.schemas import CreateSessionRequest, RegionRequest, RevealRequest
from communication.session_manager import SessionManager
from sender.vault import RawImageVault

PROJECT_ROOT = Path(__file__).resolve().parent.parent
OUTPUT_PATH = PROJECT_ROOT / "datasets" / "sample-replays.json"


async def _run_electronics_lab(manager: SessionManager) -> dict[str, Any]:
    init = manager.create_session(
        CreateSessionRequest(
            scene_id="electronics_lab_01",
            control_mode="autonomous",
            voice_mode="full",
            budget_bytes=10240,
            smart_sender_enabled=False,
            thumbnail_format="webp",
            thumbnail_target_bytes=1200,
        )
    )
    sid = init.session_id

    await manager.handle_voice_transcribe(
        session_id=sid,
        text_fallback="右上角第三个仪表的电压是多少？",
        audio_duration_ms=2840,
    )
    p1 = manager.request_region(
        sid,
        RegionRequest(
            round_index=1,
            requester="autonomous",
            bbox_norm=[0.64, 0.06, 0.95, 0.42],
            max_bytes=2400,
            quality_hint=75,
            visual_mode="color",
            format="webp",
            reason="定位右上角第三个仪表表盘区域",
            progress_tts_short="正在定位右上角仪表",
        ),
    )
    p2 = manager.request_region(
        sid,
        RegionRequest(
            round_index=2,
            requester="autonomous",
            bbox_norm=[0.68, 0.13, 0.91, 0.28],
            max_bytes=1800,
            quality_hint=80,
            visual_mode="color",
            format="webp",
            reason="读取数字万用表 LCD 屏幕电压读数",
            progress_tts_short="正在读取电压数字",
        ),
    )
    p3 = manager.request_region(
        sid,
        RegionRequest(
            round_index=3,
            requester="autonomous",
            bbox_norm=[0.68, 0.25, 0.91, 0.36],
            max_bytes=1000,
            quality_hint=72,
            visual_mode="grayscale",
            format="webp",
            reason="灰度确认直流/交流测量模式与量程",
            progress_tts_short="正在确认直流模式",
        ),
    )
    # Multi-turn follow-up: 0-byte cache hit
    await manager.handle_voice_transcribe(
        session_id=sid,
        text_fallback="这个仪表显示的是直流还是交流？",
        audio_duration_ms=1720,
    )
    p4_cache = manager.request_region(
        sid,
        RegionRequest(
            round_index=4,
            requester="autonomous",
            bbox_norm=[0.68, 0.25, 0.91, 0.36],
            max_bytes=1000,
            quality_hint=72,
            visual_mode="grayscale",
            format="webp",
            reason="复用历史视觉记忆确认直流测量模式（0 字节）",
            progress_tts_short="复用缓存未耗流量",
        ),
    )
    # Spatial coreference follow-up: adjacent ammeter
    await manager.handle_voice_transcribe(
        session_id=sid,
        text_fallback="它旁边的电流表读数是多少？",
        audio_duration_ms=1900,
    )
    p5_adj = manager.request_region(
        sid,
        RegionRequest(
            round_index=5,
            requester="autonomous",
            bbox_norm=[0.35, 0.13, 0.59, 0.28],
            max_bytes=1800,
            quality_hint=75,
            visual_mode="color",
            format="webp",
            reason="空间指代定位相邻电流表（INST-02）读数",
            progress_tts_short="正在读取相邻电流表",
        ),
    )

    assert all(p.accepted for p in (p1, p2, p3, p4_cache, p5_adj))
    assert p4_cache.cache_hit and p4_cache.crop is not None and p4_cache.crop.encoded_bytes == 0

    await manager.finalize_and_reveal(
        sid,
        RevealRequest(
            answer_text="右上角第三个仪表显示的电压为 12.36V（直流模式）；相邻电流表读数为 0.482A。",
            spoken_script=(
                "右上角第三个仪表显示的电压为 12.36V，当前处于直流测量模式；"
                "相邻电流表读数为 0.482A。全程控制在 10KB 预算内，其中直流追问复用缓存消耗 0 字节。"
            ),
            evidence_bbox_norm=[0.68, 0.13, 0.91, 0.28],
            confidence=0.97,
        ),
    )
    exp = manager.export_replay(sid)
    return {
        "replay_id": "demo_electronics_lab_01",
        "title": "远程电子实验室巡检：右上角第三个仪表电压读数（含 0B 缓存复用与追问）",
        "question_text": "右上角第三个仪表的电压是多少？",
        "session_init": exp["session_init"],
        "transcripts": exp["transcripts"],
        "steps": exp["steps"],
        "final_reveal": exp["final_reveal"],
    }


async def _run_nameplate(manager: SessionManager) -> dict[str, Any]:
    init = manager.create_session(
        CreateSessionRequest(
            scene_id="equipment_nameplate_01",
            control_mode="autonomous",
            voice_mode="full",
            budget_bytes=10240,
            smart_sender_enabled=True,
            thumbnail_format="webp",
            thumbnail_target_bytes=1150,
        )
    )
    sid = init.session_id
    await manager.handle_voice_transcribe(
        session_id=sid,
        text_fallback="设备的额定功率是多少？",
        audio_duration_ms=1650,
    )
    p1 = manager.request_region(
        sid,
        RegionRequest(
            round_index=1,
            requester="autonomous",
            bbox_norm=[0.28, 0.23, 0.72, 0.76],
            max_bytes=2400,
            quality_hint=75,
            visual_mode="color",
            format="webp",
            reason="结合智能发送端候选热区定位金属铭牌",
            progress_tts_short="已定位设备铭牌",
        ),
    )
    p2 = manager.request_region(
        sid,
        RegionRequest(
            round_index=2,
            requester="autonomous",
            bbox_norm=[0.30, 0.48, 0.70, 0.59],
            max_bytes=1800,
            quality_hint=80,
            visual_mode="binary",
            format="webp",
            reason="二值高对比度模式高清读取 RATED POWER 参数行",
            progress_tts_short="正在读取额定功率",
        ),
    )
    assert p1.accepted and p2.accepted
    await manager.finalize_and_reveal(
        sid,
        RevealRequest(
            answer_text="该设备额定功率为 450W（型号 LP-4500X-PRO，220V~50/60Hz）。",
            spoken_script="设备铭牌标注的额定功率为 450W，型号 LP-4500X-PRO。",
            evidence_bbox_norm=[0.30, 0.48, 0.70, 0.59],
            confidence=0.96,
        ),
    )
    exp = manager.export_replay(sid)
    return {
        "replay_id": "demo_equipment_nameplate_01",
        "title": "工业电机设备铭牌：额定功率识别（Phase-2 热区 + 二值编码）",
        "question_text": "设备的额定功率是多少？",
        "session_init": exp["session_init"],
        "transcripts": exp["transcripts"],
        "steps": exp["steps"],
        "final_reveal": exp["final_reveal"],
    }


async def _run_control_panel(manager: SessionManager) -> dict[str, Any]:
    init = manager.create_session(
        CreateSessionRequest(
            scene_id="industrial_panel_01",
            control_mode="copilot",
            voice_mode="full",
            budget_bytes=10240,
            smart_sender_enabled=False,
            thumbnail_format="webp",
            thumbnail_target_bytes=1150,
        )
    )
    sid = init.session_id
    await manager.handle_voice_transcribe(
        session_id=sid,
        text_fallback="哪个开关处于开启状态？",
        audio_duration_ms=1550,
    )
    p1 = manager.request_region(
        sid,
        RegionRequest(
            round_index=1,
            requester="copilot",
            bbox_norm=[0.08, 0.51, 0.92, 0.87],
            max_bytes=2400,
            quality_hint=75,
            visual_mode="color",
            format="webp",
            reason="扫描四路开关排并定位绿色指示灯",
            copilot_confirmed=True,
            progress_tts_short="正在扫描四路开关",
        ),
    )
    await manager.handle_voice_transcribe(
        session_id=sid,
        text_fallback="确认，放大右边第二个亮绿灯的开关",
        audio_duration_ms=1920,
        pointer_hint=[0.60, 0.70],
    )
    p2 = manager.request_region(
        sid,
        RegionRequest(
            round_index=2,
            requester="copilot",
            bbox_norm=[0.50, 0.52, 0.70, 0.86],
            max_bytes=2000,
            quality_hint=80,
            visual_mode="color",
            format="webp",
            reason="结合用户语音与画布点击确认 SW-03 开关状态",
            copilot_confirmed=True,
            progress_tts_short="正在确认三号开关",
        ),
    )
    assert p1.accepted and p2.accepted
    await manager.finalize_and_reveal(
        sid,
        RevealRequest(
            answer_text="SW-03（MAIN VALVE 主泵阀门开关）处于 ON 开启状态，其余三路开关关闭。",
            spoken_script="经核验，控制面板中 SW-03 主泵阀门开关处于开启状态，绿色指示灯点亮。",
            evidence_bbox_norm=[0.50, 0.52, 0.70, 0.86],
            confidence=0.98,
        ),
    )
    exp = manager.export_replay(sid)
    return {
        "replay_id": "demo_industrial_panel_01",
        "title": "工业控制面板巡检：Copilot 语音 + 点击协同确认开关状态",
        "question_text": "哪个开关处于开启状态？",
        "session_init": exp["session_init"],
        "transcripts": exp["transcripts"],
        "steps": exp["steps"],
        "final_reveal": exp["final_reveal"],
    }


async def generate_all(output_path: Path = OUTPUT_PATH) -> dict[str, Any]:
    vault = RawImageVault(preload_builtins=True)
    gateway = ExternalModelGateway(load_settings(PROJECT_ROOT))
    manager = SessionManager(vault=vault, gateway=gateway)

    replays = [
        await _run_electronics_lab(manager),
        await _run_nameplate(manager),
        await _run_control_panel(manager),
    ]
    for item in replays:
        item["final_reveal"]["simulated"] = True
    bundle = {
        "schema_version": "0.2.0",
        "generated_at": utc_now_iso(),
        "description": (
            "离线演示与前端零阻塞开发示例数据包（由三号位 sender/ + communication/ 真实流水线生成，"
            "严格符合 docs/INTERFACES.md 五大 JSON 契约，含真实 Base64 缩略图、10KB 传统基线、局部高清切片与终局原图）。"
        ),
        "replays": replays,
    }
    output_path.parent.mkdir(parents=True, exist_ok=True)
    output_path.write_text(json.dumps(bundle, ensure_ascii=False, indent=2), encoding="utf-8")
    return bundle


if __name__ == "__main__":
    result = asyncio.run(generate_all())
    for item in result["replays"]:
        m = item["final_reveal"]["summary_metrics"]
        print(
            f"[OK] {item['replay_id']}: used={m['total_used_bytes']}B / 10240B "
            f"(rem={m['remaining_bytes']}B, req={m['request_count']}, steps={len(item['steps'])})"
        )
    print(f"Written: {OUTPUT_PATH} ({OUTPUT_PATH.stat().st_size} bytes)")
