"""No model or network needed for the indicator cross-check."""
from dataclasses import replace
from io import BytesIO

import pytest
from PIL import Image, ImageDraw

from receiver.perception.indicator import confirm_indicator
from receiver.perception.schemas import Observation, PerceptionRequest, VisualInput


def scene(color=0, flat=False, double=False):
    im = Image.new("RGB", (160, 160), (20, 20, 20))
    draw = ImageDraw.Draw(im)
    for cx in ([71, 89] if double else [80]):
        for radius in range(7, 0, -1):
            rgb = [25, 25, 25]
            rgb[color] = 245 if flat else 255-10*radius
            draw.ellipse((cx-radius, 80-radius, cx+radius, 80+radius), fill=tuple(rgb))
    data = BytesIO()
    im.save(data, "PNG")
    visual = VisualInput(data.getvalue(), "region_crop", (.5, .5, 1., 1.))
    return PerceptionRequest("指示灯是否亮起，是什么颜色？", visual)


def claim():
    return Observation(target="指示灯", answer="亮，红色", confidence=.96,
                       bbox_norm=(.4, .4, .6, .6))


@pytest.mark.parametrize("channel,name", list(enumerate("红绿蓝")))
def test_confirm_and_map_to_frame(channel, name):
    obs = replace(claim(), answer=f"亮，{name}色")
    result = confirm_indicator(scene(channel), obs, None)
    assert result.answer_candidate == obs.answer
    x, y, r, b = result.bbox_norm
    assert .70 < x < .75 < r < .80 and .70 < y < .75 < b < .80


@pytest.mark.parametrize("channel,name", list(enumerate("红绿蓝")))
def test_reject_flat_printed_mark(channel, name):
    obs = replace(claim(), answer=f"亮，{name}色")
    assert confirm_indicator(scene(channel, flat=True), obs, None) is None


def test_reject_unrelated_evidence():
    assert confirm_indicator(scene(double=True), claim(), None) is None
    assert confirm_indicator(scene(1), claim(), None) is None
    assert confirm_indicator(scene(), replace(claim(), confidence=.6), None) is None
    assert confirm_indicator(scene(), claim(), Observation(answer="未亮")) is None
    assert confirm_indicator(scene(), claim(), Observation(answer="未点亮")) is None
    for text in ("灯灭", "已灭", "灭"):
        assert confirm_indicator(scene(), claim(), Observation(answer=text)) is None
    assert confirm_indicator(scene(), claim(), Observation(answer="GREEN")) is None
    assert confirm_indicator(scene(), claim(), Observation(text="GREEN LED")) is None
    assert confirm_indicator(scene(), claim(), Observation(answer="0", evidence_text="指示灯 OFF 0")) is None
    assert confirm_indicator(scene(), claim(), Observation(answer="亮，绿色")) is None
    assert confirm_indicator(scene(), claim(), Observation(answer="OFF")) is None
    assert confirm_indicator(scene(), claim(), Observation(answer="蓝灯")) is None
