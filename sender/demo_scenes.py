"""Built-in high-resolution (1920x1080) Phase-1 demo scenes aligned to repo scene_type keys."""

from __future__ import annotations

import math
from dataclasses import dataclass
from typing import Any

from PIL import Image, ImageDraw, ImageFont


@dataclass(frozen=True)
class BuiltinSceneSpec:
    scene_id: str
    scene_type: str
    scene_name: str
    description: str
    default_question: str
    expected_answer: str
    builder_name: str


BUILTIN_SCENES: tuple[BuiltinSceneSpec, ...] = (
    BuiltinSceneSpec(
        scene_id="electronics_lab_01",
        scene_type="electronics_lab",
        scene_name="远程电子实验室巡检",
        description="包含直流电源、示波器、右上角第三个数字万用表（12.36V DC）、相邻电流表（0.482A）与主控电路板（STM32F103C8T6）。",
        default_question="右上角第三个仪表的电压是多少？",
        expected_answer="12.36V（直流测量模式）",
        builder_name="build_electronic_lab_scene",
    ),
    BuiltinSceneSpec(
        scene_id="equipment_nameplate_01",
        scene_type="equipment_nameplate",
        scene_name="工业电机设备铭牌",
        description="安装在设备机壳上的金属铭牌，含型号 LP-4500X-PRO、额定功率 450W、输入电压 220V~50/60Hz。",
        default_question="设备的额定功率是多少？",
        expected_answer="450W",
        builder_name="build_nameplate_scene",
    ),
    BuiltinSceneSpec(
        scene_id="industrial_panel_01",
        scene_type="industrial_panel",
        scene_name="工业控制面板巡检",
        description="工厂配电控制柜面板，含 4 路拨动开关（SW-03 处于 ON 开启态）、压力表（0.64 MPa）与告警指示灯。",
        default_question="哪个开关处于开启状态？",
        expected_answer="SW-03（主泵阀门开关）处于 ON 开启状态",
        builder_name="build_control_panel_scene",
    ),
)


def _load_font(size: int, bold: bool = False) -> ImageFont.FreeTypeFont | ImageFont.ImageFont:
    candidates = (
        ["C:/Windows/Fonts/consolab.ttf", "C:/Windows/Fonts/arialbd.ttf", "C:/Windows/Fonts/msyhbd.ttc"]
        if bold
        else ["C:/Windows/Fonts/consola.ttf", "C:/Windows/Fonts/arial.ttf", "C:/Windows/Fonts/msyh.ttc"]
    )
    for path in candidates:
        try:
            return ImageFont.truetype(path, size=size)
        except OSError:
            continue
    return ImageFont.load_default()


def _draw_textured_background(draw: ImageDraw.ImageDraw, w: int, h: int, base: tuple[int, int, int]) -> None:
    draw.rectangle([0, 0, w, h], fill=base)
    r, g, b = base
    for x in range(0, w, 40):
        draw.line([(x, 0), (x, h)], fill=(max(0, r - 12), max(0, g - 12), max(0, b - 10)), width=1)
    for y in range(0, h, 40):
        draw.line([(0, y), (w, y)], fill=(max(0, r - 10), max(0, g - 10), max(0, b - 8)), width=1)
    for x in range(20, w, 40):
        for y in range(20, int(h * 0.52), 40):
            draw.ellipse([x - 3, y - 3, x + 3, y + 3], fill=(max(0, r - 24), max(0, g - 24), max(0, b - 20)))


def build_electronic_lab_scene() -> Image.Image:
    w, h = 1920, 1080
    img = Image.new("RGB", (w, h), (38, 44, 54))
    draw = ImageDraw.Draw(img)
    _draw_textured_background(draw, w, h, (44, 50, 62))

    draw.rectangle([0, 560, w, h], fill=(32, 68, 72))
    for x in range(0, w, 32):
        draw.line([(x, 560), (x, h)], fill=(40, 82, 86), width=1)
    for y in range(560, h, 32):
        draw.line([(0, y), (w, y)], fill=(40, 82, 86), width=1)

    f_title = _load_font(22, bold=True)
    f_label = _load_font(18, bold=False)
    f_lcd = _load_font(56, bold=True)
    f_lcd_sm = _load_font(24, bold=True)
    f_chip = _load_font(16, bold=True)

    # Instrument 1: DC Power Supply
    draw.rounded_rectangle([70, 75, 570, 445], radius=16, fill=(215, 220, 228), outline=(80, 90, 105), width=4)
    draw.text((95, 92), "INST-01  DC POWER SUPPLY  DP832", fill=(30, 41, 59), font=f_title)
    draw.rectangle([100, 140, 410, 270], fill=(15, 28, 36), outline=(50, 65, 80), width=3)
    draw.text((120, 155), "24.00 V", fill=(56, 189, 248), font=f_lcd)
    draw.text((122, 228), "CH1: 1.50 A   CV MODE", fill=(148, 220, 255), font=f_lcd_sm)
    for idx, cx in enumerate((455, 515)):
        draw.ellipse([cx - 22, 165, cx + 22, 209], fill=(55, 65, 81), outline=(15, 23, 42), width=3)
        draw.text((cx - 18, 220), ["VOLT", "CURR"][idx], fill=(51, 65, 85), font=f_label)

    # Instrument 2: Digital Ammeter
    draw.rounded_rectangle([650, 75, 1170, 445], radius=16, fill=(208, 214, 224), outline=(75, 85, 100), width=4)
    draw.text((675, 92), "INST-02  PRECISION AMMETER", fill=(30, 41, 59), font=f_title)
    draw.rectangle([685, 145, 1130, 290], fill=(22, 34, 26), outline=(52, 74, 58), width=3)
    draw.text((735, 165), "0.482 A", fill=(74, 222, 128), font=f_lcd)
    draw.text((710, 245), "DC CURRENT   RANGE: 2A", fill=(167, 243, 208), font=f_lcd_sm)

    # Instrument 3 (Top Right Target): Digital Multimeter 12.36 V DC
    draw.rounded_rectangle([1250, 75, 1810, 445], radius=18, fill=(234, 179, 8), outline=(113, 63, 18), width=5)
    draw.rounded_rectangle([1272, 95, 1788, 425], radius=12, fill=(38, 42, 48), outline=(20, 22, 26), width=2)
    draw.text((1295, 106), "INST-03  FLUKE-LP DIGITAL MULTIMETER", fill=(250, 204, 21), font=f_title)
    draw.rectangle([1310, 148, 1748, 305], fill=(198, 214, 188), outline=(72, 84, 70), width=4)
    draw.text((1330, 156), "AUTO   DC VOLTS", fill=(24, 42, 28), font=f_lcd_sm)
    draw.text((1352, 198), "12.36 V", fill=(15, 23, 20), font=_load_font(72, bold=True))
    draw.line([(1322, 276), (1736, 276)], fill=(90, 108, 88), width=2)
    draw.text((1332, 281), "MODE: DC   RANGE: 20V   TRMS", fill=(22, 44, 30), font=_load_font(19, bold=True))
    draw.ellipse([1345, 326, 1425, 406], fill=(55, 65, 81), outline=(203, 213, 225), width=3)
    draw.line([(1385, 366), (1412, 339)], fill=(250, 204, 21), width=5)
    draw.text((1450, 344), "V(DC)  [ACTIVE]", fill=(250, 204, 21), font=f_label)

    # Oscilloscope
    draw.rounded_rectangle([85, 610, 740, 1015], radius=14, fill=(48, 54, 66), outline=(100, 116, 139), width=4)
    draw.text((112, 628), "OSCILLOSCOPE  CH1: 1kHz SINE", fill=(226, 232, 240), font=f_title)
    draw.rectangle([115, 670, 610, 975], fill=(10, 18, 28), outline=(51, 65, 85), width=2)
    pts = [(px, 822 - int(85 * math.sin((px - 120) * 0.045))) for px in range(120, 606, 4)]
    draw.line(pts, fill=(250, 204, 21), width=4)

    # PCB with STM32F103C8T6
    draw.rounded_rectangle([840, 625, 1790, 1005], radius=12, fill=(18, 92, 54), outline=(180, 210, 160), width=4)
    draw.text((875, 645), "REV 2.4  LASTPIXEL CONTROLLER PCB", fill=(220, 252, 231), font=f_title)
    for ty in range(700, 970, 26):
        draw.line([(870, ty), (1755, ty)], fill=(34, 130, 76), width=3)
    draw.rectangle([1185, 735, 1445, 925], fill=(24, 26, 32), outline=(148, 163, 184), width=3)
    draw.text((1218, 785), "ST ARM", fill=(203, 213, 225), font=f_label)
    draw.text((1205, 822), "STM32F103C8T6", fill=(248, 250, 252), font=f_chip)
    draw.text((1218, 858), "LOT: 2648A", fill=(148, 163, 184), font=f_chip)

    return img


def build_nameplate_scene() -> Image.Image:
    w, h = 1920, 1080
    img = Image.new("RGB", (w, h), (58, 64, 72))
    draw = ImageDraw.Draw(img)
    _draw_textured_background(draw, w, h, (56, 62, 70))
    for y in range(40, h - 40, 22):
        draw.rectangle([40, y, w - 40, y + 10], fill=(74, 82, 92))

    draw.rounded_rectangle([540, 255, 1380, 815], radius=16, fill=(214, 220, 226), outline=(30, 41, 59), width=6)
    draw.rectangle([568, 283, 1352, 787], fill=(238, 242, 246), outline=(51, 65, 85), width=3)

    f_hdr = _load_font(34, bold=True)
    f_row = _load_font(28, bold=True)
    f_sub = _load_font(22, bold=False)

    draw.rectangle([568, 283, 1352, 355], fill=(15, 23, 42))
    draw.text((620, 300), "LASTPIXEL INDUSTRIAL DRIVE MOTOR", fill=(248, 250, 252), font=f_hdr)
    rows = [
        ("MODEL NO.", "LP-4500X-PRO"),
        ("RATED VOLTAGE", "220 V ~ 50/60 Hz"),
        ("RATED POWER", "450 W  (0.6 HP)"),
        ("RATED CURRENT", "2.45 A   IP65"),
        ("SERIAL NO.", "SN-2026-0842-HK"),
    ]
    y = 385
    for k, v in rows:
        draw.line([(590, y + 58), (1330, y + 58)], fill=(203, 213, 225), width=2)
        draw.text((605, y + 10), k, fill=(71, 85, 105), font=f_sub)
        draw.text((905, y + 8), v, fill=(15, 23, 42), font=f_row)
        y += 74
    return img


def build_control_panel_scene() -> Image.Image:
    w, h = 1920, 1080
    img = Image.new("RGB", (w, h), (52, 58, 66))
    draw = ImageDraw.Draw(img)
    _draw_textured_background(draw, w, h, (52, 58, 68))

    draw.rounded_rectangle([110, 80, 1810, 990], radius=20, fill=(204, 210, 218), outline=(51, 65, 85), width=6)
    f_hdr = _load_font(34, bold=True)
    f_lbl = _load_font(26, bold=True)
    f_sm = _load_font(20, bold=True)

    draw.rectangle([140, 108, 1780, 178], fill=(30, 41, 59))
    draw.text((175, 124), "ZONE-B PUMP & VALVE CONTROL PANEL", fill=(248, 250, 252), font=f_hdr)

    gauges = [("PRESSURE", "0.64 MPa", (14, 165, 233)), ("TEMP", "38.2 C", (34, 197, 94)), ("FLOW", "14.8 L/m", (245, 158, 11))]
    for idx, (title, val, color) in enumerate(gauges):
        cx = 400 + idx * 560
        draw.rounded_rectangle([cx - 210, 220, cx + 210, 495], radius=14, fill=(30, 41, 59), outline=(100, 116, 139), width=3)
        draw.text((cx - 175, 240), title, fill=(148, 163, 184), font=f_lbl)
        draw.text((cx - 175, 325), val, fill=color, font=_load_font(54, bold=True))

    switches = [("SW-01", "COOLING FAN", False), ("SW-02", "AUX HEATER", False), ("SW-03", "MAIN VALVE", True), ("SW-04", "BACKUP PUMP", False)]
    for idx, (code, name, is_on) in enumerate(switches):
        sx1 = 180 + idx * 405
        sx2 = sx1 + 345
        border = (22, 163, 74) if is_on else (100, 116, 139)
        draw.rounded_rectangle([sx1, 565, sx2, 925], radius=14, fill=(241, 245, 249), outline=border, width=5)
        draw.text((sx1 + 28, 588), code, fill=(15, 23, 42), font=f_hdr)
        draw.text((sx1 + 28, 634), name, fill=(71, 85, 105), font=f_sm)
        led_color = (34, 197, 94) if is_on else (148, 163, 184)
        draw.ellipse([sx2 - 66, 590, sx2 - 26, 630], fill=led_color, outline=(30, 41, 59), width=3)
        draw.rounded_rectangle([sx1 + 92, 685, sx2 - 92, 850], radius=10, fill=(30, 41, 59), outline=(15, 23, 42), width=3)
        if is_on:
            draw.rectangle([sx1 + 104, 697, sx2 - 104, 768], fill=(34, 197, 94))
            draw.text((sx1 + 142, 718), "ON", fill=(255, 255, 255), font=f_lbl)
            draw.text((sx1 + 90, 870), "STATUS: ON", fill=(21, 128, 61), font=f_lbl)
        else:
            draw.rectangle([sx1 + 104, 768, sx2 - 104, 838], fill=(100, 116, 139))
            draw.text((sx1 + 132, 790), "OFF", fill=(255, 255, 255), font=f_lbl)
            draw.text((sx1 + 82, 870), "STATUS: OFF", fill=(100, 116, 139), font=f_lbl)
    return img


SCENE_BUILDERS: dict[str, Any] = {
    "build_electronic_lab_scene": build_electronic_lab_scene,
    "build_nameplate_scene": build_nameplate_scene,
    "build_control_panel_scene": build_control_panel_scene,
}
