#!/usr/bin/env python3
"""驾考答题助手 - 命令行入口。

用法：
  python quiz.py check       只识别当前屏幕题目并给出答案，不点击
  python quiz.py answer      识别 → 查答案 → 自动点击选项
  python quiz.py watch       连续自动作答，直到结束或遇到需要人工处理的题
  python quiz.py webcheck    强制联网检索当前屏幕题目（不点击）
  python quiz.py lookup "题干" --options "A=..|B=..|C=..|D=.."
                             文本检索：本地题库 + 联网检索/AI（不依赖手机）
  python quiz.py status      查看记录统计
  python quiz.py new-round   开始新一轮记录（换新一轮模考时用）

加 --json 输出机器可读 JSON（需写在子命令前面，如 `python quiz.py --json check`）。
"""
from __future__ import annotations

import argparse
import json
import sys

from core.config import ConfigError, load_config, resolve_path
from core.device import DeviceError
from core.engine import Engine
from core.online import lookup_online, summarize_online
from core.records import Store

SOURCE_LABELS = {"bank": "题库", "record": "本地记录", "online": "联网参考", "ai": "AI"}


def emit(result: dict, as_json: bool, formatter=None) -> None:
    if as_json:
        print(json.dumps(result, ensure_ascii=False))
    else:
        print((formatter or format_result)(result))


def parse_options(text: str | None) -> dict[str, str]:
    opts: dict[str, str] = {}
    for part in (text or "").split("|"):
        if not part.strip():
            continue
        k, sep, v = part.partition("=")
        if not sep:
            k, sep, v = part.partition(":")
        if sep and k.strip():
            opts[k.strip().upper()[:1]] = v.strip()
    return opts


def format_online_block(online: dict | None, limit: int = 3) -> list[str]:
    """把联网检索/AI 结果格式化成多行文本。"""
    if not online:
        return []
    lines: list[str] = []
    ai = online.get("ai") or {}
    if ai:
        if ai.get("ok"):
            msg = "AI 查询：已配置并返回答案"
            if ai.get("model"):
                msg += f"（{ai['model']}）"
            lines.append(msg)
            if ai.get("brief"):
                lines.append("AI 依据：" + ai["brief"])
        elif not ai.get("skipped") and ai.get("error"):
            lines.append("AI 查询：" + str(ai["error"]))
    results = online.get("results") or []
    if results:
        provider = online.get("provider") or "web"
        lines.append(f"网页检索（{provider}，共 {len(results)} 条）：")
        for i, r in enumerate(results[:limit], 1):
            title = (r.get("title") or "").strip()
            snippet = (r.get("snippet") or "").strip()
            url = (r.get("url") or "").strip()
            lines.append(f"  {i}. {title[:70]}")
            if snippet:
                lines.append(f"     {snippet[:150]}")
            if url:
                lines.append(f"     {url[:110]}")
    if online.get("error"):
        lines.append("联网检索：" + str(online["error"]))
    return lines


def format_result(r: dict) -> str:
    lines = []
    if r.get("question"):
        lines.append("题目：" + r["question"])
    opts = r.get("options") or {}
    for k in ("A", "B", "C", "D"):
        if opts.get(k):
            lines.append(f"  {k}. {opts[k]}")
    status = r.get("status", "")
    if status == "webcheck":
        if r.get("answer_letter"):
            tag = "AI 参考" if r.get("source") == "ai" else "联网参考"
            lines.append(f"{tag}：{r['answer_letter']}  {r.get('answer_text', '')}")
            if r.get("confidence"):
                lines.append(f"置信度：{r['confidence']}（仅供参考，未点击屏幕）")
        else:
            lines.append("联网检索未得出明确答案。")
        lines.extend(format_online_block(r.get("online")))
        if not r.get("online"):
            lines.append(r.get("message") or "")
        return "\n".join(lines)
    if status in ("check", "answered", "unverified", "image_manual"):
        if r.get("answer_letter"):
            tag = "答案" if status in ("check", "image_manual") else "已点击"
            lines.append(f"{tag}：{r['answer_letter']}  {r.get('answer_text', '')}")
            src = SOURCE_LABELS.get(r.get("source"), str(r.get("source") or ""))
            meta = f"来源：{src}"
            if r.get("confidence"):
                meta += f"  置信度：{r['confidence']}"
            if r.get("image_suspected"):
                meta += "  图片题"
            lines.append(meta)
        if status == "answered":
            lines.append("结果：" + ("回答正确" if r.get("correct") else "回答错误"))
            if r.get("note"):
                lines.append("说明：" + r["note"])
            if r.get("correct") is False and r.get("source") != "online":
                lines.append("提示：已按 App 解析页纠正记录，下次会优先使用正确答案。")
        elif status == "unverified":
            lines.append("结果：已点击，但无法自动确认对错，请核对手机屏幕。")
        if r.get("explanation"):
            lines.append("速记：" + r["explanation"])
        if r.get("online"):
            lines.extend(format_online_block(r["online"], limit=2))
        if status == "image_manual":
            lines.append(r.get("message", ""))
    elif status == "no_answer":
        lines.append("未能确定答案：" + (r.get("message") or ""))
        hint = r.get("hint") or {}
        if hint.get("question"):
            lines.append(
                f"题库最相近：{hint.get('question')} -> {hint.get('answer_letter')} {hint.get('answer_text')}"
            )
        lines.extend(format_online_block(r.get("online")))
    else:
        lines.append(r.get("message") or "")
        if r.get("text"):
            lines.append("屏幕文字：" + r["text"])
    return "\n".join(lines)


def format_lookup(r: dict) -> str:
    lines = []
    if r.get("question"):
        lines.append("题目：" + r["question"])
    opts = r.get("options") or {}
    for k in ("A", "B", "C", "D"):
        if opts.get(k):
            lines.append(f"  {k}. {opts[k]}")
    if r.get("query"):
        lines.append("检索词：" + r["query"])
    if r.get("answer_letter"):
        tag = "AI 参考" if r.get("source") == "ai" else "联网参考"
        lines.append(f"{tag}：{r['answer_letter']}  {r.get('answer_text', '')}")
        if r.get("confidence"):
            lines.append(f"置信度：{r['confidence']}（仅供参考）")
        if r.get("basis"):
            lines.append("依据：" + str(r["basis"]))
    else:
        lines.append("未从联网结果中提取到明确答案：" + str(r.get("message") or ""))
    lines.extend(format_online_block(r.get("online")))
    return "\n".join(lines)


def format_watch(r: dict) -> str:
    lines = []
    for i, s in enumerate(r.get("steps") or [], 1):
        status = s.get("status")
        mark = "正确" if s.get("correct") is True else ("错误" if s.get("correct") is False else "未确认")
        lines.append(f"{i:02d}. {s.get('answer_letter') or '?'} {s.get('answer_text') or ''}  [{status} / {mark}]")
    lines.append(r.get("message") or "")
    return "\n".join(lines)


def cmd_lookup(args) -> dict:
    cfg = load_config()
    opts = parse_options(getattr(args, "options", None))
    question = (args.question or "").strip()
    if not question:
        # 不带题干时：抓取当前手机屏幕上的题目作为检索内容
        engine = Engine(cfg)
        a, _ = engine.grab()
        if a.get("screen_type") != "question":
            return {
                "ok": False, "status": "not_question", "screen_type": a.get("screen_type"),
                "message": "当前屏幕没有识别到题目，请用参数提供题干：quiz.py lookup \"题干\"",
                "question": a.get("question") or "", "options": a.get("options") or {},
            }
        question = a.get("question") or ""
        opts = opts or a.get("options") or {}
    if len(opts) < 2:
        return {
            "ok": False, "status": "need_options", "question": question, "options": opts,
            "message": "请用 --options \"A=选项1|B=选项2|C=选项3|D=选项4\" 提供至少两个选项，便于匹配答案。",
        }
    online = lookup_online(question, opts, cfg, use_ai=not getattr(args, "no_ai", False))
    return {
        "ok": bool(online.get("ok") or online.get("suggested_letter")),
        "status": "lookup",
        "question": question,
        "options": opts,
        "query": online.get("query"),
        "answer_letter": online.get("suggested_letter"),
        "answer_text": online.get("suggested_text") or "",
        "source": online.get("provider") if online.get("suggested_letter") else None,
        "confidence": online.get("confidence") or 0,
        "basis": online.get("basis"),
        "online": summarize_online(online),
        "message": online.get("error") or "",
    }


def main() -> int:
    try:
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
        sys.stderr.reconfigure(encoding="utf-8", errors="replace")
    except Exception:
        pass

    ap = argparse.ArgumentParser(description="驾考答题助手")
    ap.add_argument("--json", action="store_true", help="输出 JSON")
    sub = ap.add_subparsers(dest="cmd", required=True)
    for name in ("check", "answer"):
        p = sub.add_parser(name)
        p.add_argument("--reason", default="")
    p = sub.add_parser("watch")
    p.add_argument("--max", type=int, default=100)
    p = sub.add_parser("webcheck")
    p.add_argument("--no-ai", action="store_true", help="忽略 AI 接口，只用网页检索")
    p = sub.add_parser("lookup")
    p.add_argument("question", nargs="?", default="", help="题干；省略时抓取当前手机屏幕")
    p.add_argument("--options", default="", help='选项，如 "A=违章行为|B=违法行为|C=过失行为|D=违规行为"')
    p.add_argument("--no-ai", action="store_true", help="忽略 AI 接口，只用网页检索")
    sub.add_parser("status")
    sub.add_parser("new-round")
    args = ap.parse_args()

    try:
        if args.cmd == "status":
            cfg = load_config()
            store = Store(resolve_path(cfg["records_dir"]))
            stats = store.stats()
            if args.json:
                emit(stats, True)
            else:
                print(f"当前轮次：第 {stats['current_round']} 轮")
                print(f"已见题目：{stats['unique_questions']} 题（已作答 {stats['unique_answered_questions']} 题）")
                print(f"累计作答：{stats['attempts_tracked']} 次，正确 {stats['correct_tracked']}，错误 {stats['wrong_tracked']}")
                for k, v in stats.get("rounds", {}).items():
                    print(f"  第{k}轮：{v.get('status')} 最大题号 {v.get('max_index_seen')} 对 {v.get('last_correct')} 错 {v.get('last_wrong')}")
            return 0

        if args.cmd == "new-round":
            cfg = load_config()
            store = Store(resolve_path(cfg["records_dir"]))
            n = store.start_new_round()
            emit({"ok": True, "status": "new_round", "round": n, "message": f"已开始第 {n} 轮记录。"}, args.json)
            return 0

        if args.cmd == "lookup":
            r = cmd_lookup(args)
            emit(r, args.json, formatter=format_lookup)
            return 0 if r.get("ok") else 1

        if args.cmd == "webcheck":
            cfg = load_config()
            if getattr(args, "no_ai", False):
                oc = dict(cfg.get("online") or {})
                oc["ai"] = {**(oc.get("ai") or {}), "enabled": False}
                cfg["online"] = oc
            engine = Engine(cfg)
            r = engine.webcheck()
            emit(r, args.json)
            return 0 if r.get("ok") else 1

        engine = Engine()
        if args.cmd == "check":
            r = engine.check()
        elif args.cmd == "answer":
            r = engine.answer_once(click=True, reason=getattr(args, "reason", ""))
        elif args.cmd == "watch":
            r = engine.watch(max_steps=args.max)
            if args.json:
                emit(r, True)
            else:
                print(format_watch(r))
            return 0 if r.get("ok") else 1
        else:
            r = {"ok": False, "status": "error", "message": "未知命令"}
        emit(r, args.json)
        return 0 if r.get("ok") else 1

    except (ConfigError, DeviceError, FileNotFoundError, RuntimeError) as exc:
        r = {"ok": False, "status": "error", "message": str(exc)}
        emit(r, args.json)
        return 2
    except Exception as exc:  # 防止 GUI 拿不到 JSON
        r = {"ok": False, "status": "error", "message": f"程序异常：{exc}"}
        emit(r, args.json)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
