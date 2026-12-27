#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""LastPixel 二号位｜清单字段与评测记录字段的共享映射（仅标准库）。

这里集中三件容易在各脚本里写歪的事：
1. split 别名：Engineer 清单用 eval_test，离线评测内部用 test。
2. 录音来源别名：清单 questions 用 audio_source，评测 records 用
   input_audio_source；二者统一映射成同一个小写值。
3. 合成来源判定：只要值带 synthetic（tts_synthetic / synthetic_or_placeholder 等）
   就视为非真实来源，绝不能计入正式统计。

本模块不读写任何文件、不调用网络。
"""
from __future__ import annotations

from typing import Any, Dict, Optional, Tuple

SPLIT_ALIASES: Dict[str, str] = {
    "eval_test": "test",
    "test": "test",
    "dev": "dev",
    "debug": "debug",
}
FORMAL_SPLIT = "test"
FORMAL_SPLIT_ALIASES = ("eval_test", "test")
NON_FORMAL_SPLITS = ("dev", "debug")

SYNTHETIC_SOURCES = frozenset(
    {
        "tts_synthetic",
        "synthetic_tts",
        "synthetic",
        "synthetic_or_placeholder",
        "tts_synthetic_non_eval",
    }
)

# 评测记录里的统一字段（audio_source 是兼容别名，统一写成 input_audio_source）
RECORD_AUDIO_SOURCE_FIELD = "input_audio_source"
AUDIO_SOURCE_ALIASES = ("input_audio_source", "audio_source")
# 录音清单里的来源字段（source 是 Engineer 音频清单的写法）
MANIFEST_AUDIO_SOURCE_FIELDS = ("source", "audio_source", "input_audio_source")


def as_text(value: Any) -> str:
    """只接受字符串；其他类型一律当空（供必填/白名单判断）。"""
    return value.strip() if isinstance(value, str) else ""


def normalise_split(value: Any) -> str:
    """eval_test -> test；其余原样去空白。缺失/非字符串返回空串。"""
    text = as_text(value)
    return SPLIT_ALIASES.get(text, text)


def is_formal_split(value: Any) -> bool:
    return as_text(value) in FORMAL_SPLIT_ALIASES


def is_synthetic_source(value: Any) -> bool:
    low = value.strip().lower() if isinstance(value, str) else ""
    return bool(low) and (low in SYNTHETIC_SOURCES or "synthetic" in low)


def normalise_audio_source_value(value: Any) -> Optional[str]:
    low = value.strip().lower() if isinstance(value, str) else ""
    return low or None


def canonical_audio_source(row: Dict[str, Any]) -> Tuple[Optional[str], bool, bool]:
    """把 input_audio_source / audio_source 映射成统一值。

    返回 (统一值, 冲突?, 非法?)。两者同时给出且不同 -> 冲突；给出非字符串或空串
    -> 非法；都缺失 -> (None, False, False)。
    """
    values = []
    invalid = False
    for key in AUDIO_SOURCE_ALIASES:
        if key not in row or row.get(key) is None:
            continue
        raw = row.get(key)
        if not isinstance(raw, str) or not raw.strip():
            invalid = True
            continue
        values.append(raw.strip().lower())
    distinct = sorted(set(values))
    if len(distinct) > 1:
        return None, True, invalid
    return (distinct[0] if distinct else None), False, invalid


def manifest_audio_source(row: Dict[str, Any]) -> Tuple[Optional[str], bool, bool]:
    """读取 audio 清单行声明的真实/合成来源（source / audio_source / input_audio_source）。"""
    values = []
    invalid = False
    for key in MANIFEST_AUDIO_SOURCE_FIELDS:
        if key not in row or row.get(key) is None:
            continue
        raw = row.get(key)
        if not isinstance(raw, str) or not raw.strip():
            invalid = True
            continue
        values.append(raw.strip().lower())
    distinct = sorted(set(values))
    if len(distinct) > 1:
        return None, True, invalid
    return (distinct[0] if distinct else None), False, invalid
