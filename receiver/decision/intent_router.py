"""Deterministic Chinese/English intent routing and request parsing."""

from __future__ import annotations

import re
from typing import Any, Mapping, Optional, Tuple

from .models import DecisionIntent


_CONTROL_PATTERNS = {
    "stop": ("停止", "暂停", "stop", "cancel"),
    "continue": ("继续", "接着看", "继续探索", "continue", "resume"),
    "add_budget": ("追加预算", "增加预算", "加预算", "设置预算", "预算设为", "调整预算", "提高预算", "把预算", "add budget"),
    "switch_autonomous": ("自主模式", "切换自主", "autonomous mode"),
    "switch_copilot": ("协同模式", "切换协同", "copilot mode"),
    "switch_manual": ("手动模式", "切换手动", "manual mode"),
}
# Contract category 2 is "spatial reference and copilot confirmation"; these
# confirmation phrases come from the gateway's documented fallback vocabulary.
_COPILOT_CONFIRM_TERMS = ("确认", "跳过", "放大", "清晰度", "交给你", "我来", "左边", "右边", "旁边")
# Generic control phrases that do not map to one specific action yet.
_CONTROL_HINT_TERMS = ("预算", "切换模式", "模式切换", "重播", "重新播报", "静音", "重置")
_SPATIAL_MARKERS = ("它旁边", "旁边那个", "左边那个", "右边那个", "上面那个", "下面那个", "刚才那个", "这个", "那个", "它的", "它")
_ATTRIBUTE_TERMS = (
    "直流还是交流", "交流还是直流", "直流", "交流", "电能号", "右侧占比", "占比", "剩余金额", "余额", "电量", "度数", "示数",
    "单位", "工作模式", "电压", "电流", "功率", "频率", "温度", "读数", "数值", "型号", "序列号", "状态", "模式", "开关", "指示灯", "压力", "流量",
    "voltage", "current", "power", "frequency", "temperature", "reading", "model", "serial number", "status", "mode",
)
_TARGET_TERMS = (
    "单相电能表", "电子四能表", "四能表", "电能表", "电表", "万用表", "电流表", "电压表", "仪表", "表盘", "示波器", "电源", "铭牌", "控制面板", "液晶屏", "显示屏", "数码管", "端子", "芯片", "开关", "指示灯", "电路板", "设备", "屏幕",
    "multimeter", "ammeter", "voltmeter", "meter", "oscilloscope", "power supply", "panel", "device", "screen",
)


def route_intent(text: str) -> DecisionIntent:
    lowered = text.lower()
    if (any(marker in lowered for markers in _CONTROL_PATTERNS.values() for marker in markers)
            or any(term in lowered for term in _CONTROL_HINT_TERMS)):
        return DecisionIntent.SYSTEM_CONTROL
    if (any(marker in lowered for marker in _SPATIAL_MARKERS)
            or any(term in lowered for term in _COPILOT_CONFIRM_TERMS)):
        return DecisionIntent.SPATIAL_REFERENCE
    return DecisionIntent.VISUAL_QA


_HOOK_INTENT_TYPES = {
    DecisionIntent.VISUAL_QA: "visual_qa",
    DecisionIntent.SPATIAL_REFERENCE: "spatial_copilot",
    DecisionIntent.SYSTEM_CONTROL: "system_control",
}


def route_voice_intent(text: str, session_state: Optional[Mapping[str, Any]] = None) -> dict[str, str]:
    """Gateway auto-discovery hook defined in docs/INTERFACES.md.

    ``communication.gateway.ExternalModelGateway.classify_intent`` calls this
    function and expects ``intent_type`` to use the public VoiceTranscript
    enum: ``visual_qa`` / ``spatial_copilot`` / ``system_control`` / ``unknown``.
    The internal ``spatial_reference`` value is mapped to ``spatial_copilot``.
    """
    if not isinstance(text, str) or not text.strip():
        return {"intent_type": "unknown"}
    return {"intent_type": _HOOK_INTENT_TYPES[route_intent(text)]}


def control_action(text: str) -> Optional[str]:
    lowered = text.lower()
    for action, markers in _CONTROL_PATTERNS.items():
        if any(marker in lowered for marker in markers):
            return action
    return None


def _first_term(text: str, terms: Tuple[str, ...]) -> Optional[str]:
    lowered = text.lower()
    found = [(lowered.find(term.lower()), term) for term in terms if lowered.find(term.lower()) >= 0]
    return min(found)[1] if found else None


def parse_target_attribute(text: str) -> tuple[str, Optional[str]]:
    attribute = _first_term(text, _ATTRIBUTE_TERMS)
    # AC/DC can describe the instrument rather than the requested reading.
    if attribute in ("直流", "交流") and not any(x in text for x in ("模式", "还是")):
        attribute = _first_term(text, ("电流", "电压", "功率", "频率", "current", "voltage")) or attribute
    target = _first_term(text, _TARGET_TERMS)
    if target is None:
        # Keep a deterministic, bounded phrase as a useful description for a future VLM.
        cleaned = re.sub(r"[？?。！!，,\s]+", " ", text).strip()
        target = cleaned[:80] or "用户指定目标"
    return target, attribute


def is_attribute_followup(text: str) -> bool:
    if route_intent(text) == DecisionIntent.SYSTEM_CONTROL or not _first_term(text, _ATTRIBUTE_TERMS):
        return False
    if re.search(r"旁边|另一个|左|右|上方|下方|第[一二三四五六七八九0-9]", text):
        return False
    return text.startswith(("这个", "这块", "它", "刚才", "该", "上一个")) or not _first_term(text, _TARGET_TERMS)


def parse_spatial_description(text: str) -> Optional[str]:
    for marker in _SPATIAL_MARKERS:
        if marker in text.lower():
            return marker
    # Match compound spatial & ordinal descriptors before single-axis fallbacks so
    # natural human phrasings ("上方中间", "第二个", "最左边", "从右往左数第一个",
    # "倒数第一个", "左上", "top-left", "second") are preserved intact.
    match = re.search(
        r"从左[往到向]?右[数]?第?[一二三四1234][块个台张]?|"
        r"从右[往到向]?左[数]?第?[一二三四1234][块个台张]?|"
        r"上方中间|上面中间|上方正中|上排中间|第一排中间|顶部中间|中上方?|正上方|"
        r"下方中间|下面中间|下方正中|下排中间|第二排中间|底部中间|中下方?|正下方|"
        r"左上角|左上方|左上|右上角|右上方|右上|左下角|左下方|左下|右下角|右下方|右下|"
        r"最左侧|最左边|最左面|最左|最右侧|最右边|最右面|最右|最上面|最上方|最顶部|最下面|最下方|最底部|"
        r"[左右上下]侧第?[一二三四1234][块个台张]?|"
        r"[左右上下]边第?[一二三四1234][块个台张]?|"
        r"倒数第[一二12][块个台张]?|最后一个|最后一块|最后一台|头一个|头一块|最边上|"
        r"第[一二三四1234][块个台张个]?|"
        r"左手边|右手边|左侧|左边|左面|右侧|右边|右面|上方|上面|上头|顶部|下方|下面|下头|底部|正中间|中间|中央|中心|正中|当中|"
        r"靠近.{1,12}|"
        r"top[\s-]?left|top[\s-]?right|bottom[\s-]?left|bottom[\s-]?right|"
        r"top[\s-]?middle|top[\s-]?center|bottom[\s-]?middle|bottom[\s-]?center|"
        r"leftmost|rightmost|first|second|third|middle|center",
        text,
        re.IGNORECASE,
    )
    return match.group(0) if match else None


def pointer_bbox(pointer: Optional[Tuple[float, float]], half_size: float = 0.12) -> Optional[tuple[float, float, float, float]]:
    if pointer is None:
        return None
    x, y = pointer
    return (max(0.0, x - half_size), max(0.0, y - half_size), min(1.0, x + half_size), min(1.0, y + half_size))
