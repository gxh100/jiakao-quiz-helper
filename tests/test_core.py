"""核心模块单元测试：OCR 解析、题库检索、记录存储、配置合并。"""
from __future__ import annotations

import json
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from core.bank import Bank  # noqa: E402
from core.config import _merge  # noqa: E402
from core.parser import analyze  # noqa: E402
from core.records import Store  # noqa: E402


def _line(text: str, x: float, y: float, w: float = 400, h: float = 56) -> dict:
    return {"text": text, "x": x, "y": y, "w": w, "h": h}


def question_ocr() -> dict:
    """构造一页 1080x2400 的单选题 OCR 结果。"""
    lines = [
        _line("17:29", 77, 32, 200, 38),
        _line("倒计时42:16", 381, 138, 349, 48),
        _line("单选", 64, 483, 57, 28),
        _line("驾驶机动车在道路上违反道路交通安全法的行为", 166, 461, 865, 56),
        _line("属于什么行为?", 166, 556, 865, 58),
        _line("违章行为", 166, 823, 476, 56),
        _line("A", 72, 835, 32, 34),
        _line("违法行为", 166, 988, 476, 56),
        _line("B", 75, 1000, 28, 34),
        _line("过失行为", 166, 1153, 353, 56),
        _line("C", 72, 1164, 31, 36),
        _line("违规行为", 168, 1318, 475, 56),
        _line("D", 74, 1329, 29, 35),
        _line("8", 720, 2300, 40, 34),
        _line("1", 820, 2300, 40, 34),
        _line("10/100", 900, 2300, 102, 31),
    ]
    return {"width": 1080, "height": 2400, "lines": lines}


class ParserTests(unittest.TestCase):
    def test_question_page(self):
        a = analyze(question_ocr())
        self.assertEqual(a["screen_type"], "question")
        self.assertEqual(a["question"], "驾驶机动车在道路上违反道路交通安全法的行为属于什么行为?")
        self.assertEqual(
            a["options"],
            {"A": "违章行为", "B": "违法行为", "C": "过失行为", "D": "违规行为"},
        )
        self.assertEqual(a["question_index"], 10)
        self.assertEqual(a["correct_count"], 8)
        self.assertEqual(a["wrong_count"], 1)
        self.assertEqual([r["letter"] for r in a["option_rows"]], ["A", "B", "C", "D"])
        for row in a["option_rows"]:
            self.assertEqual(row["tap_x"], 270)

    def test_finished_beats_explanation_marker(self):
        data = question_ocr()
        data["lines"] += [
            _line("考试得分", 743, 1483, 165, 40),
            _line("现在交卷", 657, 1643, 188, 45),
            _line("试题详解", 370, 2018, 340, 56),
        ]
        a = analyze(data)
        self.assertEqual(a["screen_type"], "finished")

    def test_paused(self):
        data = {"width": 1080, "height": 2400, "lines": [
            _line("当前做题进度", 300, 900, 300, 50),
            _line("继续答题", 669, 1470, 188, 45),
        ]}
        self.assertEqual(analyze(data)["screen_type"], "paused")

    def test_explanation(self):
        data = {"width": 1080, "height": 2400, "lines": [
            _line("答案B", 91, 1449, 200, 45),
            _line("您选择A", 400, 1449, 200, 45),
            _line("试题详解", 370, 1973, 341, 57),
        ]}
        a = analyze(data)
        self.assertEqual(a["screen_type"], "explanation")
        self.assertEqual(a["correct_answer"], "B")
        self.assertEqual(a["selected_answer"], "A")


class BankTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.path = Path(self.tmp.name) / "bank.jsonl"
        records = [
            {
                "uid": "car:1",
                "question": "驾驶机动车在道路上违反道路交通安全法的行为，属于什么行为？",
                "options": ["违章行为", "违法行为", "过失行为", "违规行为"],
                "answer_letters": "B",
                "answer_texts": ["违法行为"],
                "option_type": 1,
                "explain": "违反道路交通安全法属于违法行为。",
                "concise_explain": "速记：违法=违法。",
            },
            {
                "uid": "car:2",
                "question": "夜间通过没有交通信号灯控制的路口时，应当怎样做？",
                "options": ["加速通过", "交替使用远近光灯", "持续使用远光灯", "鸣喇叭通过"],
                "answer_letters": "B",
                "answer_texts": ["交替使用远近光灯"],
                "option_type": 1,
            },
            {
                "uid": "car:3",
                "question": "这个标志是何含义？",
                "options": ["禁止驶入", "禁止通行", "停车让行", "减速让行"],
                "answer_letters": "A",
                "answer_texts": ["禁止驶入"],
                "has_image": True,
            },
            {
                "uid": "car:4",
                "question": "这个标志是何含义？",
                "options": ["禁止驶入", "禁止通行", "停车让行", "减速让行"],
                "answer_letters": "B",
                "answer_texts": ["禁止通行"],
                "has_image": True,
            },
        ]
        self.path.write_text("\n".join(json.dumps(r, ensure_ascii=False) for r in records) + "\n", encoding="utf-8")
        self.bank = Bank(self.path)

    def tearDown(self):
        self.tmp.cleanup()

    def test_maps_answer_text_to_shuffled_letter(self):
        res = self.bank.lookup(
            "驾驶机动车在道路上违反道路交通安全法的行为，属于什么行为？",
            {"A": "违法行为", "B": "违章行为", "C": "过失行为", "D": "违规行为"},
        )
        self.assertIsNotNone(res)
        self.assertFalse(res["conflict"])
        self.assertEqual(res["answer_letter"], "A")
        self.assertEqual(res["answer_text"], "违法行为")

    def test_fuzzy_stem_and_missing_punctuation(self):
        res = self.bank.lookup(
            "夜间通过没有交通信号灯控制的路口时应当怎样做",
            {"A": "加速通过", "B": "交替使用远近光灯", "C": "持续使用远光灯", "D": "鸣喇叭通过"},
        )
        self.assertIsNotNone(res)
        self.assertEqual(res["answer_letter"], "B")
        self.assertEqual(res["answer_text"], "交替使用远近光灯")

    def test_conflicting_duplicate_marks_uncertain(self):
        res = self.bank.lookup(
            "这个标志是何含义？",
            {"A": "禁止驶入", "B": "禁止通行", "C": "停车让行", "D": "减速让行"},
        )
        self.assertIsNotNone(res)
        self.assertTrue(res["conflict"])
        self.assertTrue(res["uncertain"])
        self.assertIn("多个不同答案", res["reason"])

    def test_no_match_returns_none(self):
        res = self.bank.lookup(
            "这是一道完全不存在的虚构题目请问答案是什么？",
            {"A": "甲", "B": "乙", "C": "丙", "D": "丁"},
        )
        self.assertIsNone(res)


class StoreTests(unittest.TestCase):
    def test_upsert_attempt_and_reload(self):
        with tempfile.TemporaryDirectory() as td:
            store = Store(Path(td) / "records")
            q = store.upsert_question(
                "行车中遇到后方车辆要求超车时，应怎样做？",
                {"A": "不让行", "B": "减速靠右让行"},
                "B", "减速靠右让行", ["单选"], "单选", None, source="bank",
            )
            store.add_attempt(q, 1, 3, "B", "减速靠右让行", True, answered_by="auto")
            store.update_round(1, {"question_index": 3, "screen_type": "question"})
            store.save()
            reloaded = Store(Path(td) / "records")
            self.assertEqual(len(reloaded.questions), 1)
            self.assertEqual(reloaded.questions[0]["answer_text"], "减速靠右让行")
            self.assertEqual(reloaded.questions[0]["correct_count"], 1)
            st = reloaded.stats()
            self.assertEqual(st["attempts_tracked"], 1)
            n = reloaded.start_new_round()
            self.assertEqual(n, 2)
            self.assertEqual(reloaded.rounds["1"]["status"], "stopped")
            self.assertEqual(reloaded.rounds["2"]["status"], "in_progress")


class ConfigTests(unittest.TestCase):
    def test_nested_merge_keeps_defaults(self):
        cfg = _merge({"online": {"enabled": True, "ai": {"model": "a", "temperature": 0}}},
                     {"online": {"ai": {"model": "b"}}})
        self.assertTrue(cfg["online"]["enabled"])
        self.assertEqual(cfg["online"]["ai"]["model"], "b")
        self.assertEqual(cfg["online"]["ai"]["temperature"], 0)


if __name__ == "__main__":
    unittest.main()
