from unittest.mock import patch

from django.test import SimpleTestCase

from api.views.calculate import accurate
from api.views.tongyiAPI import get_answer


class CalculatorTests(SimpleTestCase):
    def test_supported_math23k_notation(self):
        cases = {
            "[(8*3.5+6*3.5)*2-16]/2*1": "41.0",
            "3/4+25%": "1.0",
            "2^3": "8.0",
            "-{2+3}": "-5.0",
        }
        for expression, expected in cases.items():
            with self.subTest(expression=expression):
                self.assertEqual(accurate(expression), expected)

    def test_code_execution_is_rejected(self):
        with self.assertRaises(ValueError):
            accurate("__import__('os').system('echo unsafe')")


class IntelligentAnalysisFallbackTests(SimpleTestCase):
    @patch("api.views.tongyiAPI.dashscope.api_key", None)
    def test_local_fallback_without_api_key(self):
        analysis, exercise = get_answer("已知数量关系", "x=3+4", "x=3+4")
        self.assertIn("参考答案一致", analysis)
        self.assertTrue(exercise)
