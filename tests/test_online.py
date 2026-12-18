"""联网检索与 AI 接口单元测试（不访问外网，使用本地 mock 服务）。"""
from __future__ import annotations

import json
import os
import sys
import threading
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from core.online import (  # noqa: E402
    ai_answer,
    build_query,
    infer_from_results,
    lookup_online,
    parse_bing_html,
    parse_ddg_html,
)

BING_HTML = """
<ol id="b_results">
<li class="b_algo"><h2><a href="https://example.com/a">题目：测试题 答案：B</a></h2>
  <p>正确答案：B，违法行为。</p></li>
<li class="b_algo"><h2><a href="https://example.com/b">测试题解析</a></h2>
  <p>本题答案：B。</p></li>
</ol>
"""

DDG_HTML = """
<div class="result result__body">
  <a rel="nofollow" class="result__a" href="//duckduckgo.com/l/?uddg=https%3A%2F%2Fexample.org%2Fq">驾考题目解析</a>
  <a class="result__snippet" href="#">正确答案：A 选项文本</a>
</div>
"""


class OnlineParseTests(unittest.TestCase):
    def test_parse_bing(self):
        res = parse_bing_html(BING_HTML, 5)
        self.assertEqual(len(res), 2)
        self.assertEqual(res[0]["title"], "题目：测试题 答案：B")
        self.assertEqual(res[0]["url"], "https://example.com/a")
        self.assertIn("正确答案", res[0]["snippet"])

    def test_parse_ddg_and_unwrap(self):
        res = parse_ddg_html(DDG_HTML, 5)
        self.assertEqual(len(res), 1)
        self.assertEqual(res[0]["url"], "https://example.org/q")
        self.assertEqual(res[0]["title"], "驾考题目解析")

    def test_infer_letter_votes(self):
        res = parse_bing_html(BING_HTML, 5)
        sug = infer_from_results(res, {"A": "违章行为", "B": "违法行为", "C": "过失行为", "D": "违规行为"})
        self.assertIsNotNone(sug)
        self.assertEqual(sug["letter"], "B")
        self.assertEqual(sug["text"], "违法行为")
        self.assertGreaterEqual(sug["confidence"], 0.65)

    def test_infer_judge_answer(self):
        results = [{"title": "题解", "snippet": "正确答案：错误", "url": ""}]
        sug = infer_from_results(results, {"A": "正确", "B": "错误"})
        self.assertIsNotNone(sug)
        self.assertEqual(sug["letter"], "B")

    def test_infer_tie_returns_none(self):
        results = [
            {"title": "解析1", "snippet": "答案：A", "url": ""},
            {"title": "解析2", "snippet": "答案：B", "url": ""},
        ]
        self.assertIsNone(infer_from_results(results, {"A": "甲", "B": "乙", "C": "丙", "D": "丁"}))

    def test_build_query(self):
        self.assertIn("对还是错", build_query("这个说法正确吗？", {"A": "正确", "B": "错误"}))
        self.assertIn("科目一", build_query("某单选题题干", {"A": "甲", "B": "乙"}))


class _MockAIHandler(BaseHTTPRequestHandler):
    def do_POST(self):
        length = int(self.headers.get("Content-Length") or 0)
        body = json.loads(self.rfile.read(length).decode("utf-8"))
        self.server.requests.append({
            "path": self.path,
            "auth": self.headers.get("Authorization"),
            "body": body,
        })
        content = json.dumps({
            "answer": "B", "answer_text": "违法行为", "confidence": 0.92,
            "brief": "违反道路交通安全法的行为属于违法行为。",
        }, ensure_ascii=False)
        resp = {"choices": [{"message": {"role": "assistant", "content": content}}]}
        raw = json.dumps(resp, ensure_ascii=False).encode("utf-8")
        self.send_response(200)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(raw)))
        self.end_headers()
        self.wfile.write(raw)

    def log_message(self, *args):
        pass


class AITests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.server = ThreadingHTTPServer(("127.0.0.1", 0), _MockAIHandler)
        cls.server.requests = []
        cls.thread = threading.Thread(target=cls.server.serve_forever, daemon=True)
        cls.thread.start()
        cls.base_url = f"http://127.0.0.1:{cls.server.server_port}/v1"

    @classmethod
    def tearDownClass(cls):
        cls.server.shutdown()
        cls.server.server_close()

    def setUp(self):
        self.server.requests.clear()
        self._env = os.environ.pop("QUIZ_AI_API_KEY", None)
        self.cfg = {
            "online": {
                "enabled": True,
                "providers": ["bing"],
                "timeout": 5,
                "max_results": 3,
                "auto_click": False,
                "ai": {
                    "enabled": True,
                    "base_url": self.base_url,
                    "model": "mock-model",
                    "api_key_env": "QUIZ_AI_API_KEY",
                    "api_key": "sk-test",
                    "timeout": 5,
                    "temperature": 0,
                },
            }
        }
        self.question = "驾驶机动车在道路上违反道路交通安全法的行为，属于什么行为？"
        self.options = {"A": "违章行为", "B": "违法行为", "C": "过失行为", "D": "违规行为"}

    def tearDown(self):
        if self._env is not None:
            os.environ["QUIZ_AI_API_KEY"] = self._env

    def test_ai_answer_success(self):
        res = ai_answer(self.question, self.options, self.cfg)
        self.assertTrue(res["ok"], res)
        self.assertEqual(res["letter"], "B")
        self.assertEqual(res["answer_text"], "违法行为")
        self.assertEqual(res["confidence"], 0.92)
        self.assertEqual(res["model"], "mock-model")
        req = self.server.requests[0]
        self.assertEqual(req["path"], "/v1/chat/completions")
        self.assertEqual(req["auth"], "Bearer sk-test")
        self.assertEqual(req["body"]["model"], "mock-model")
        joined = json.dumps(req["body"], ensure_ascii=False)
        self.assertIn(self.question, joined)
        self.assertIn("B. 违法行为", joined)

    def test_ai_without_key_is_skipped(self):
        self.cfg["online"]["ai"]["api_key"] = ""
        res = ai_answer(self.question, self.options, self.cfg)
        self.assertFalse(res["ok"])
        self.assertTrue(res["skipped"])

    def test_lookup_online_prefers_ai(self):
        res = lookup_online(self.question, self.options, self.cfg)
        self.assertTrue(res["ok"])
        self.assertEqual(res["provider"], "ai")
        self.assertEqual(res["suggested_letter"], "B")
        self.assertEqual(res["suggested_text"], "违法行为")
        self.assertEqual(res["results"], [])

    def test_lookup_online_web_fallback_when_no_ai_key(self):
        self.cfg["online"]["ai"]["api_key"] = ""
        self.cfg["online"]["ai"]["api_key_env"] = "QUIZ_TEST_UNSET_KEY"
        fake_results = parse_bing_html(BING_HTML, 5)
        with mock.patch("core.online.web_search", return_value=(fake_results, "bing", None, [])):
            res = lookup_online(self.question, self.options, self.cfg)
        self.assertTrue(res["ok"])
        self.assertEqual(res["provider"], "bing")
        self.assertEqual(res["suggested_letter"], "B")
        self.assertTrue(res["ai"]["skipped"])
        self.assertEqual(len(res["results"]), 2)

    def test_lookup_online_disabled(self):
        self.cfg["online"]["enabled"] = False
        res = lookup_online(self.question, self.options, self.cfg)
        self.assertFalse(res["ok"])
        self.assertFalse(res["enabled"])
        self.assertIn("已关闭", res["error"])


if __name__ == "__main__":
    unittest.main()
