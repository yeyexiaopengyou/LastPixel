"""Keep recognition corrections and speech-only formatting separate."""
import re

HOTWORDS = ("万用表", "示波器", "直流电源", "铭牌", "额定电压", "毫安", "指示灯")
_ALIASES = {"万用标": "万用表", "示波气": "示波器", "直流电原": "直流电源",
            "额定电鸭": "额定电压", "指示登": "指示灯", "设备名牌": "设备铭牌"}
_PROTECTED = re.compile(r"左|右|没有|没|有|不|无|非|未|[千兆毫微纳皮]?[伏安瓦欧赫]|[a-zA-Z0-9.+−-]+")


def correct(text: str, aliases=None) -> str:
    rules = _ALIASES if aliases is None else aliases
    if not rules:
        return text
    pattern = "|".join(map(re.escape, sorted(rules, key=len, reverse=True)))

    def safe_replace(match):
        old = match[0]
        new = rules[old]
        if not old or not new or _PROTECTED.search(old) or _PROTECTED.search(new):
            return old
        return new

    result = re.sub(pattern, safe_replace, text)
    # A replacement adjacent to a unit can also alter its prefix.
    return result if _PROTECTED.findall(result) == _PROTECTED.findall(text) else text


_DIGITS = str.maketrans("0123456789", "零一二三四五六七八九")
_UNITS = {"V": "伏", "A": "安", "W": "瓦", "Hz": "赫兹", "Ω": "欧姆"}
_PREFIX = {"": "", "m": "毫", "k": "千", "M": "兆", "µ": "微", "μ": "微", "u": "微"}
_JOINERS = re.escape("-‐‑‒–—―−﹣－")
_TOKEN = re.compile(
    rf"(?<![A-Za-z0-9_.+{_JOINERS}])(?:"
    r"(?P<supply>DC|AC)?"
    r"(?P<number>[+−-]?[0-9]+(?:\.[0-9]+)?)(?:[ \t]*(?P<prefix>[mkMµμu]?)(?P<unit>Hz|[VAWΩ]))?"
    r"|(?P<model>[A-Za-z]+[0-9][A-Za-z0-9]*))"
    rf"(?![A-Za-z0-9_+{_JOINERS}]|\.[A-Za-z0-9])"
)


def _integer(value):
    if value.startswith("0") or len(value) > 4:
        return value.translate(_DIGITS)
    words = ""
    pending_zero = False
    for index, digit in enumerate(value):
        place = len(value) - index - 1
        if digit == "0":
            pending_zero = True
            continue
        if pending_zero:
            words += "零"
            pending_zero = False
        if not (index == 0 and place == 1 and digit == "1"):
            words += digit.translate(_DIGITS)
        words += ("", "十", "百", "千")[place]
    return words


def _read(match):
    if match["model"]:
        return " ".join(match["model"].translate(_DIGITS))
    value = match["number"]
    sign = {"-": "负", "−": "负", "+": "正"}.get(value[0], "")
    whole, _, fraction = value.lstrip("-−+").partition(".")
    words = sign + _integer(whole)
    if fraction:
        words += "点" + fraction.translate(_DIGITS)
    if match["unit"]:
        words += _PREFIX[match["prefix"]] + _UNITS[match["unit"]]
    if match["supply"]:
        if not match["unit"]:
            return match[0]
        words = " ".join(match["supply"]) + " " + words
    return words


def spoken(text: str) -> str:
    return _TOKEN.sub(_read, text)
