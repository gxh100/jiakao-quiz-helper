#!/usr/bin/env python3
"""驾考答题助手 - 桌面悬浮快捷按钮（tkinter）。

直接运行：pythonw.exe gui.py（需带 tkinter 的 Python，如官方 Windows 安装包）
操作：
  [识题并作答] / Enter / F9  识别当前手机屏幕 → 查答案/联网检索 → 自动点击
  [只查答案]     / F8        只显示答案，不点击屏幕
  [联网搜题]     / F7        强制联网检索当前题目，不点击屏幕
"""
from __future__ import annotations

import json
import os
import queue
import subprocess
import sys
import threading
import tkinter as tk
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent
QUIZ_PY = BASE_DIR / "quiz.py"
CREATE_NO_WINDOW = 0x08000000 if os.name == "nt" else 0

FONT = "Microsoft YaHei UI"
BG = "#F3F5FA"
CARD = "#FFFFFF"
PRIMARY = "#2563EB"
PRIMARY_ACTIVE = "#1D4ED8"
SECONDARY = "#E5E7EB"
SECONDARY_ACTIVE = "#D1D5DB"
TEXT = "#111827"
MUTED = "#6B7280"
GREEN = "#15803D"
RED = "#B91C1C"
ORANGE = "#C2410C"


class QuizGui:
    def __init__(self, root: tk.Tk):
        self.root = root
        self.busy = False
        self.q: queue.Queue = queue.Queue()

        root.title("驾考答题助手")
        root.configure(bg=BG)
        root.resizable(False, False)
        root.attributes("-topmost", True)
        w, h = 440, 432
        sw = root.winfo_screenwidth()
        x = max(20, sw - w - 28)
        root.geometry(f"{w}x{h}+{x}+80")

        # 标题
        head = tk.Frame(root, bg=BG)
        head.pack(fill="x", padx=20, pady=(16, 8))
        tk.Label(head, text="驾考答题助手", font=(FONT, 16, "bold"), bg=BG, fg=TEXT).pack(anchor="w")
        tk.Label(
            head, text="手机屏幕识别 · 本地题库 + 联网检索 · 一键点击作答",
            font=(FONT, 9), bg=BG, fg=MUTED,
        ).pack(anchor="w", pady=(2, 0))

        # 主按钮
        self.btn_answer = tk.Button(
            root, text="识题并作答  (Enter)", font=(FONT, 14, "bold"),
            bg=PRIMARY, fg="white", activebackground=PRIMARY_ACTIVE, activeforeground="white",
            relief="flat", bd=0, cursor="hand2", pady=11, command=lambda: self.start("answer"),
        )
        self.btn_answer.pack(fill="x", padx=20, pady=(8, 6))

        # 次按钮：只查答案 / 联网搜题
        row = tk.Frame(root, bg=BG)
        row.pack(fill="x", padx=20, pady=(0, 10))
        self.btn_check = tk.Button(
            row, text="只查答案（不点击） F8", font=(FONT, 10),
            bg=SECONDARY, fg=TEXT, activebackground=SECONDARY_ACTIVE, activeforeground=TEXT,
            relief="flat", bd=0, cursor="hand2", pady=7, command=lambda: self.start("check"),
        )
        self.btn_check.pack(side="left", fill="x", expand=True, padx=(0, 4))
        self.btn_web = tk.Button(
            row, text="联网搜题（不点击） F7", font=(FONT, 10),
            bg=SECONDARY, fg=TEXT, activebackground=SECONDARY_ACTIVE, activeforeground=TEXT,
            relief="flat", bd=0, cursor="hand2", pady=7, command=lambda: self.start("webcheck"),
        )
        self.btn_web.pack(side="left", fill="x", expand=True, padx=(4, 0))

        # 结果卡片
        card = tk.Frame(root, bg=CARD, highlightbackground="#E5E7EB", highlightthickness=1)
        card.pack(fill="both", expand=True, padx=20, pady=(0, 10))
        self.answer_lbl = tk.Label(
            card, text="答案：—", font=(FONT, 15, "bold"), bg=CARD, fg=TEXT,
            anchor="w", justify="left", wraplength=370,
        )
        self.answer_lbl.pack(fill="x", padx=14, pady=(12, 4))
        self.question_lbl = tk.Label(
            card, text="点击上方按钮识别手机当前屏幕上的题目。", font=(FONT, 9), bg=CARD, fg=MUTED,
            anchor="w", justify="left", wraplength=370,
        )
        self.question_lbl.pack(fill="x", padx=14)
        self.detail_lbl = tk.Label(
            card, text="", font=(FONT, 9), bg=CARD, fg=MUTED,
            anchor="nw", justify="left", wraplength=370,
        )
        self.detail_lbl.pack(fill="both", expand=True, padx=14, pady=(4, 10))

        # 状态栏
        self.status_lbl = tk.Label(root, text="就绪", font=(FONT, 9), bg=BG, fg=MUTED, anchor="w")
        self.status_lbl.pack(fill="x", padx=20, pady=(0, 12))

        root.bind("<Return>", lambda e: self.start("answer"))
        root.bind("<F9>", lambda e: self.start("answer"))
        root.bind("<F8>", lambda e: self.start("check"))
        root.bind("<F7>", lambda e: self.start("webcheck"))

        self.root.after(80, self._poll)

    # ---------- 启动任务 ----------
    def _set_buttons(self, state: str, answer_text: str | None = None) -> None:
        self.btn_answer.configure(state=state, text=answer_text or "识题并作答  (Enter)")
        self.btn_check.configure(state=state)
        self.btn_web.configure(state=state)

    def start(self, mode: str) -> None:
        if self.busy:
            return
        self.busy = True
        self._set_buttons("disabled", "正在识别…")
        if mode == "webcheck":
            tip = "正在联网检索当前题目（数秒，不点击屏幕）…"
        else:
            tip = "正在截屏、识别并检索答案，请稍候（约 2~4 秒）…"
        self.status_lbl.configure(text=tip, fg=PRIMARY)
        threading.Thread(target=self._worker, args=(mode,), daemon=True).start()

    def _worker(self, mode: str) -> None:
        env = os.environ.copy()
        env["PYTHONIOENCODING"] = "utf-8"
        env["PYTHONUTF8"] = "1"
        try:
            r = subprocess.run(
                [sys.executable, str(QUIZ_PY), "--json", mode],
                cwd=str(BASE_DIR), capture_output=True, timeout=150,
                creationflags=CREATE_NO_WINDOW, env=env,
            )
            out = (r.stdout or b"").decode("utf-8", "replace").strip()
            err = (r.stderr or b"").decode("utf-8", "replace").strip()
            data = None
            for line in reversed(out.splitlines()):
                line = line.strip()
                if line.startswith("{"):
                    try:
                        data = json.loads(line)
                        break
                    except Exception:
                        continue
            if data is None:
                data = {
                    "ok": False, "status": "error",
                    "message": err[-400:] or out[-400:] or f"quiz.py 没有返回结果（退出码 {r.returncode}）",
                }
        except Exception as exc:
            data = {"ok": False, "status": "error", "message": f"调用 quiz.py 失败：{exc}"}
        self.q.put(data)

    def _poll(self) -> None:
        try:
            while True:
                data = self.q.get_nowait()
                self._show(data)
        except queue.Empty:
            pass
        self.root.after(80, self._poll)

    # ---------- 展示结果 ----------
    @staticmethod
    def _source_label(src: str | None) -> str:
        return {"bank": "题库", "record": "本地记录", "online": "联网参考", "ai": "AI"}.get(src or "", src or "")

    @staticmethod
    def _online_detail(online: dict | None) -> str:
        if not online:
            return ""
        parts = []
        ai = online.get("ai") or {}
        if ai.get("brief"):
            parts.append("AI 依据：" + ai["brief"])
        results = online.get("results") or []
        if results:
            r0 = results[0]
            title = (r0.get("title") or "")[:48]
            snippet = (r0.get("snippet") or "")[:90]
            provider = online.get("provider") or "web"
            parts.append(f"{provider} 第1条：{title}\n{snippet}")
        if online.get("error") and not results and not ai.get("brief"):
            parts.append(str(online["error"]))
        return "\n".join(p for p in parts if p)

    def _show(self, r: dict) -> None:
        self.busy = False
        self._set_buttons("normal")
        status = r.get("status", "")
        ok = bool(r.get("ok"))

        if status == "error":
            self.answer_lbl.configure(text="出错了", fg=RED)
            self.question_lbl.configure(text=r.get("message", "未知错误"))
            self.detail_lbl.configure(text="")
            self.status_lbl.configure(text="请检查手机连接、adb 路径和 config.json", fg=RED)
            return

        if status in ("finished", "explanation", "not_question"):
            self.answer_lbl.configure(text="当前不是题目页", fg=ORANGE)
            self.question_lbl.configure(text=r.get("message", ""))
            extra = ""
            if status == "explanation" and r.get("correct_answer"):
                extra = f"本题正确答案：{r.get('correct_answer')}（你选了 {r.get('selected_answer') or '?'}）"
            elif r.get("text"):
                extra = "屏幕文字：" + r["text"][:80]
            self.detail_lbl.configure(text=extra)
            self.status_lbl.configure(text="未执行点击", fg=ORANGE)
            return

        q = r.get("question") or ""
        self.question_lbl.configure(text=q or "（未识别到题干）")

        if status == "no_answer":
            online = r.get("online") or {}
            letter0 = online.get("suggested_letter")
            if letter0:
                tag = "AI 参考" if online.get("provider") == "ai" else "联网参考"
                self.answer_lbl.configure(
                    text=f"题库未命中 · {tag}：{letter0} {online.get('suggested_text') or ''}", fg=ORANGE,
                )
            else:
                self.answer_lbl.configure(text="未确定答案", fg=ORANGE)
            parts = [r.get("message") or "题库中未找到这道题"]
            hint = r.get("hint") or {}
            if hint.get("question") and hint.get("answer_letter"):
                parts.append(
                    f"最相近：{hint.get('question')[:46]} → {hint.get('answer_letter')} {hint.get('answer_text') or ''}"
                )
            extra = self._online_detail(online)
            if extra:
                parts.append(extra)
            self.detail_lbl.configure(text="\n".join(parts))
            self.status_lbl.configure(text="未点击屏幕，请人工判断", fg=ORANGE)
            return

        if status == "webcheck":
            online = r.get("online") or {}
            letter0 = r.get("answer_letter") or online.get("suggested_letter")
            if letter0:
                tag = "AI 参考" if r.get("source") == "ai" else "联网参考"
                self.answer_lbl.configure(
                    text=f"{tag}：{letter0}  {r.get('answer_text') or online.get('suggested_text') or ''}", fg=ORANGE,
                )
                detail = f"仅供核对，未点击屏幕 · 置信度 {r.get('confidence') or online.get('confidence') or 0}"
                if online.get("basis"):
                    detail = f"依据：{online.get('basis')} · 未点击屏幕"
                extra = self._online_detail(online)
                self.detail_lbl.configure(text=detail + ("\n" + extra if extra else ""))
            else:
                self.answer_lbl.configure(text="联网检索无明确答案", fg=ORANGE)
                self.detail_lbl.configure(text=self._online_detail(online) or r.get("message") or "")
            self.status_lbl.configure(text="联网检索完成（未点击）", fg=ORANGE)
            return

        letter = r.get("answer_letter") or ""
        answer_text = r.get("answer_text") or ""
        meta = self._source_label(r.get("source"))
        if r.get("confidence"):
            meta += f" · 相似度 {r['confidence']}"
        if r.get("image_suspected"):
            meta += " · 图片题"

        if status == "image_manual":
            self.answer_lbl.configure(text=f"图片题未自动点击：{letter}  {answer_text}", fg=ORANGE)
            self.detail_lbl.configure(text=meta + " · 配置中关闭了图片题自动作答")
            self.status_lbl.configure(text="答案仅供参考，请对照屏幕原图", fg=ORANGE)
            return

        if status == "check":
            self.answer_lbl.configure(text=f"答案：{letter}  {answer_text}", fg=GREEN)
            detail = meta
            if r.get("explanation"):
                detail += "\n" + r["explanation"]
            extra = self._online_detail(r.get("online"))
            if extra:
                detail += "\n" + extra
            self.detail_lbl.configure(text=detail)
            self.status_lbl.configure(text="只查询答案，未点击屏幕", fg=MUTED)
            return

        if status == "answered":
            if r.get("correct") is True:
                self.answer_lbl.configure(text=f"已答对：{letter}  {answer_text}", fg=GREEN)
                status_text = "回答正确"
            else:
                self.answer_lbl.configure(text=f"答错了：{letter}  {answer_text}", fg=RED)
                status_text = "回答错误"
            detail = meta
            if r.get("note"):
                detail += "\n" + r["note"]
            if r.get("correct") is False:
                detail += "\n已按 App 解析页纠正记录。"
            self.detail_lbl.configure(text=detail)
            self.status_lbl.configure(text=status_text, fg=GREEN if r.get("correct") else RED)
            return

        if status == "unverified":
            self.answer_lbl.configure(text=f"已点击：{letter}  {answer_text}", fg=ORANGE)
            self.detail_lbl.configure(text=meta + "\n请看一眼手机屏幕确认对错。")
            self.status_lbl.configure(text="已点击，未能自动确认结果", fg=ORANGE)
            return

        # 其它（如 no_tap_row）
        self.answer_lbl.configure(text=r.get("message") or "未完成", fg=ORANGE)
        self.detail_lbl.configure(text="" if ok else (r.get("explanation") or ""))
        self.status_lbl.configure(text="未点击" if not r.get("clicked") else "已点击", fg=ORANGE)


def main() -> None:
    root = tk.Tk()
    QuizGui(root)
    root.mainloop()


if __name__ == "__main__":
    main()
