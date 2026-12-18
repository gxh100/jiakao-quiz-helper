"""答题引擎离线测试：不连接手机、不访问网络。

通过替换 grab / _wait_result / _online_lookup_safe 模拟手机画面变化，
覆盖 check、answer 点击、解析页纠正、联网兜底与联网自动点击。
"""
from __future__ import annotations

import copy
import json
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from core.config import DEFAULT_CONFIG  # noqa: E402
from core.engine import Engine  # noqa: E402

BANK_RECORD = {
    "uid": "car:1",
    "question": "驾驶机动车在道路上违反道路交通安全法的行为，属于什么行为？",
    "options": ["违章行为", "违法行为", "过失行为", "违规行为"],
    "answer_letters": "B",
    "answer_texts": ["违法行为"],
    "option_type": 1,
    "explain": "违反道路交通安全法属于违法行为。",
    "concise_explain": "速记：违法即违法。",
}


class FakeDevice:
    def __init__(self):
        self.taps: list[tuple[int, int]] = []
        self.swipes: list[tuple] = []

    def tap(self, x, y):
        self.taps.append((round(x), round(y)))

    def swipe(self, *args):
        self.swipes.append(args)


def make_analysis(question: str, options: dict, idx: int = 1, screen_type: str = "question") -> dict:
    rows = []
    for i, (k, v) in enumerate(options.items()):
        rows.append({
            "letter": k, "text": v, "label_x": 72, "label_y": 820 + 50 * i,
            "label_h": 34, "tap_x": 270, "tap_y": 800 + 50 * i,
        })
    return {
        "screen_type": screen_type,
        "question": question,
        "options": dict(options),
        "option_rows": rows,
        "tags": ["单选"],
        "question_index": idx,
        "correct_count": 0,
        "wrong_count": 0,
        "correct_answer": None,
        "selected_answer": None,
        "raw_lines": [],
        "width": 1080,
        "height": 2400,
        "_shot": None,
        "_layout": {},
    }


QUESTION = BANK_RECORD["question"]
OPTIONS = {"A": "违章行为", "B": "违法行为", "C": "过失行为", "D": "违规行为"}
NEXT_A = make_analysis("下一题占位题干", {"A": "甲", "B": "乙"}, idx=2)


class EngineOfflineTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        tmp = Path(self.tmp.name)
        bank = tmp / "bank.jsonl"
        bank.write_text(json.dumps(BANK_RECORD, ensure_ascii=False) + "\n", encoding="utf-8")
        self.cfg = copy.deepcopy(DEFAULT_CONFIG)
        self.cfg.update({
            "bank_file": str(bank),
            "records_dir": str(tmp / "records"),
            "winocr_ps1": str(ROOT / "tools" / "winocr.ps1"),
            "auto_answer_image": True,
        })
        self.cfg["online"]["enabled"] = True
        self.cfg["online"]["auto_click"] = False
        self.eng = Engine(self.cfg)
        self.device = FakeDevice()
        self.eng._device = self.device

    def tearDown(self):
        self.tmp.cleanup()

    def _mock_grab(self, a: dict):
        self.eng.grab = lambda: (a, Path("fake.png"))

    def test_check_does_not_click(self):
        self._mock_grab(make_analysis(QUESTION, OPTIONS))
        r = self.eng.check()
        self.assertTrue(r["ok"])
        self.assertEqual(r["status"], "check")
        self.assertEqual(r["answer_letter"], "B")
        self.assertEqual(r["answer_text"], "违法行为")
        self.assertEqual(r["source"], "bank")
        self.assertFalse(r["clicked"])
        self.assertEqual(self.device.taps, [])

    def test_answer_clicks_and_verifies_next_question(self):
        self._mock_grab(make_analysis(QUESTION, OPTIONS))
        self.eng._wait_result = lambda before, letter, opts, timeout=9.0: (NEXT_A, Path("fake.png"))
        r = self.eng.answer_once(click=True)
        self.assertEqual(r["status"], "answered")
        self.assertTrue(r["correct"])
        self.assertEqual(r["answer_letter"], "B")
        self.assertEqual(self.device.taps, [(270, 850)])
        attempts = self.eng.store.attempts_file.read_text(encoding="utf-8").strip().splitlines()
        self.assertEqual(len(attempts), 1)
        self.assertTrue(json.loads(attempts[0])["correct"])

    def test_wrong_answer_corrected_by_explanation(self):
        self._mock_grab(make_analysis(QUESTION, OPTIONS))
        exp = make_analysis(QUESTION, OPTIONS, idx=1, screen_type="explanation")
        exp.update({"correct_answer": "A", "selected_answer": "B"})
        self.eng._wait_result = lambda before, letter, opts, timeout=9.0: (exp, Path("fake.png"))
        r = self.eng.answer_once(click=True)
        self.assertEqual(r["status"], "answered")
        self.assertFalse(r["correct"])
        self.assertIn("正确答案 A", r["note"])
        q = self.eng.store.find(QUESTION, OPTIONS)
        self.assertTrue(q.get("corrected_by_app"))
        self.assertEqual(q["answer"], "A")
        self.assertEqual(q["answer_text"], "违章行为")

    def test_unknown_question_uses_online_reference_without_click(self):
        q2 = "这是一道本地题库里完全没有的新题目，应该怎么选择？"
        opts2 = {"A": "甲方案", "B": "乙方案", "C": "丙方案", "D": "丁方案"}
        self._mock_grab(make_analysis(q2, opts2))
        online = {
            "ok": True, "enabled": True, "query": q2, "provider": "bing", "ai": None,
            "results": [{"title": "示例结果", "snippet": "参考答案：C 丙方案", "url": "https://example.com/x"}],
            "suggested_letter": "C", "suggested_text": "丙方案", "confidence": 0.65,
            "basis": "网页摘要中的明确答案表述", "source": "https://example.com/x", "error": None, "errors": [],
        }
        self.eng._online_lookup_safe = lambda a: online
        r = self.eng.answer_once(click=True)
        self.assertFalse(r["ok"])
        self.assertEqual(r["status"], "no_answer")
        self.assertFalse(r["clicked"])
        self.assertEqual(self.device.taps, [])
        self.assertIn("联网参考：C 丙方案", r["message"])
        self.assertEqual(r["online"]["suggested_letter"], "C")
        self.assertEqual(len(r["online"]["results"]), 1)

    def test_unknown_question_online_auto_click_when_enabled(self):
        q2 = "这是一道本地题库里完全没有的新题目，应该怎么选择？"
        opts2 = {"A": "甲方案", "B": "乙方案", "C": "丙方案", "D": "丁方案"}
        self._mock_grab(make_analysis(q2, opts2))
        self.cfg["online"]["auto_click"] = True
        self.eng.cfg = self.cfg
        online = {
            "ok": True, "enabled": True, "query": q2, "provider": "bing", "ai": None,
            "results": [], "suggested_letter": "C", "suggested_text": "丙方案",
            "confidence": 0.65, "basis": "test", "source": "web", "error": None, "errors": [],
        }
        self.eng._online_lookup_safe = lambda a: online
        self.eng._wait_result = lambda before, letter, opts, timeout=9.0: (NEXT_A, Path("fake.png"))
        r = self.eng.answer_once(click=True)
        self.assertEqual(r["status"], "answered")
        self.assertEqual(r["source"], "online")
        self.assertEqual(r["answer_letter"], "C")
        self.assertEqual(self.device.taps, [(270, 900)])
        stored = self.eng.store.find(q2, opts2)
        self.assertEqual(stored["source"], "online")
        self.assertEqual(stored["answer"], "C")

    def test_webcheck_returns_online_reference(self):
        self._mock_grab(make_analysis(QUESTION, OPTIONS))
        online = {
            "ok": True, "enabled": True, "query": QUESTION, "provider": "bing", "ai": None,
            "results": [{"title": "t", "snippet": "答案：B", "url": "https://example.com"}],
            "suggested_letter": "B", "suggested_text": "违法行为", "confidence": 0.65,
            "basis": "网页摘要中的明确答案表述", "source": "https://example.com", "error": None, "errors": [],
        }
        self.eng._online_lookup_safe = lambda a: online
        r = self.eng.webcheck()
        self.assertTrue(r["ok"])
        self.assertEqual(r["status"], "webcheck")
        self.assertEqual(r["answer_letter"], "B")
        self.assertFalse(r["clicked"])
        self.assertIn("联网参考：B 违法行为", r["message"])
        self.assertEqual(self.device.taps, [])

    def test_paused_screen_taps_continue_then_answers(self):
        paused = make_analysis("", {}, idx=1, screen_type="paused")
        q = make_analysis(QUESTION, OPTIONS, idx=1)
        screens = [paused, q]

        def fake_grab():
            return screens.pop(0), Path("fake.png")

        self.eng.grab = fake_grab
        self.eng._wait_result = lambda before, letter, opts, timeout=9.0: (NEXT_A, Path("fake.png"))
        self.eng.cfg["online"]["enabled"] = False
        r = self.eng.answer_once(click=True)
        self.assertEqual(r["status"], "answered")
        # 第一次 tap 为点击“继续答题”的兜底坐标 (0.706W, 0.622H)
        self.assertEqual(len(self.device.taps), 2)
        self.assertEqual(self.device.taps[0], (round(1080 * 0.706), round(2400 * 0.622)))
        self.assertEqual(self.device.taps[1], (270, 850))


if __name__ == "__main__":
    unittest.main()
