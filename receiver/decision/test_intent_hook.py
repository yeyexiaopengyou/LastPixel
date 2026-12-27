"""Tests for the gateway-facing route_voice_intent hook and intent routing."""
import unittest

try:
    from receiver.decision import route_voice_intent
    from receiver.decision.intent_router import control_action, route_intent
    from receiver.decision.models import DecisionIntent
except ModuleNotFoundError:  # relative import when executed inside the package
    from . import route_voice_intent
    from .intent_router import control_action, route_intent
    from .models import DecisionIntent


class IntentHookTests(unittest.TestCase):
    def test_hook_returns_public_intent_type_values(self):
        cases = [
            ("右上角第三个仪表的电压是多少？", "visual_qa"),
            ("看它旁边那个并放大", "spatial_copilot"),
            ("它旁边的电流表读数", "spatial_copilot"),
            ("确认", "spatial_copilot"),
            ("我来", "spatial_copilot"),
            ("把预算设为 5KB 并切换模式", "system_control"),
            ("追加预算", "system_control"),
            ("切换手动模式", "system_control"),
            ("重播", "system_control"),
            ("", "unknown"),
            ("   ", "unknown"),
        ]
        for text, expected in cases:
            with self.subTest(text=text):
                result = route_voice_intent(text)
                self.assertIsInstance(result, dict)
                self.assertEqual(result["intent_type"], expected)

    def test_gateway_call_signature_and_internal_enum_mapping(self):
        result = route_voice_intent("看它旁边那个", {"control_mode": "copilot", "budget": {}})
        self.assertEqual(result, {"intent_type": "spatial_copilot"})
        self.assertEqual(route_intent("看它旁边那个"), DecisionIntent.SPATIAL_REFERENCE)
        self.assertEqual(route_intent("右上角电压是多少"), DecisionIntent.VISUAL_QA)
        self.assertEqual(route_intent("停止探索"), DecisionIntent.SYSTEM_CONTROL)

    def test_non_string_or_missing_text_is_unknown(self):
        self.assertEqual(route_voice_intent(None), {"intent_type": "unknown"})
        self.assertEqual(route_voice_intent(None, {}), {"intent_type": "unknown"})
        self.assertEqual(route_voice_intent(""), {"intent_type": "unknown"})

    def test_budget_phrases_map_to_add_budget_action(self):
        self.assertEqual(control_action("追加预算"), "add_budget")
        self.assertEqual(control_action("把预算设为 5KB"), "add_budget")
        self.assertEqual(control_action("提高预算再看"), "add_budget")
        self.assertIsNone(control_action("重播"))


if __name__ == "__main__":
    unittest.main()
