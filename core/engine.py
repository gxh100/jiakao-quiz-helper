"""答题引擎：抓屏 → OCR → 解析 → 题库/记录检索 → 点击 → 校验结果。"""
from __future__ import annotations

import difflib
import json
import os
import re
import subprocess
import sys
import time
from pathlib import Path

from .bank import Bank, norm
from .config import BASE_DIR, find_adb, load_config, resolve_path, resolve_serial
from .device import Device
from .online import lookup_online, summarize_online
from .parser import analyze
from .records import Store, clean_text, now_iso

CREATE_NO_WINDOW = 0x08000000 if os.name == "nt" else 0


def infer_type(a: dict, bank_result: dict | None) -> str:
    if bank_result:
        ot = bank_result.get("option_type")
        if ot == 0:
            return "判断"
        if ot == 2:
            return "多选"
    tags = a.get("tags") or []
    if any("判断" in t for t in tags):
        return "判断"
    if any("多选" in t for t in tags):
        return "多选"
    vals = {norm(v) for v in (a.get("options") or {}).values() if norm(v)}
    if vals and vals <= {"正确", "错误"}:
        return "判断"
    return "单选"


def _short_explain(bres: dict | None) -> str:
    if not bres:
        return ""
    concise = clean_text(bres.get("concise_explain") or "")
    if concise:
        return concise
    text = clean_text(bres.get("explain") or "")
    if not text:
        return ""
    return text.split("\n")[0][:160]


class Engine:
    def __init__(self, cfg: dict | None = None):
        self.cfg = cfg or load_config()
        self.records_dir = resolve_path(self.cfg["records_dir"])
        self.live_shots = self.records_dir / "live_shots"
        self.records_dir.mkdir(parents=True, exist_ok=True)
        self.live_shots.mkdir(parents=True, exist_ok=True)
        self.bank = Bank(resolve_path(self.cfg["bank_file"]))
        self.store = Store(self.records_dir)
        self.winocr = resolve_path(self.cfg["winocr_ps1"])
        if not self.winocr.exists():
            raise FileNotFoundError(f"找不到 OCR 脚本：{self.winocr}")
        self._device: Device | None = None
        self._seq = 0

    # ---------- 设备 ----------
    @property
    def device(self) -> Device:
        if self._device is None:
            adb = find_adb(self.cfg)
            serial = resolve_serial(self.cfg)
            self._device = Device(adb, serial)
        return self._device

    # ---------- 抓屏 + OCR ----------
    def _prune_shots(self) -> None:
        keep = max(5, int(self.cfg.get("keep_live_shots") or 40))
        try:
            shots = sorted(self.live_shots.glob("shot_*.png"), key=lambda p: p.stat().st_mtime, reverse=True)
            for p in shots[keep:]:
                p.unlink(missing_ok=True)
        except Exception:
            pass

    def ocr(self, image_path: Path) -> dict:
        out_json = self.live_shots / "_last_ocr.json"
        r = subprocess.run(
            [
                "powershell.exe", "-NoProfile", "-ExecutionPolicy", "Bypass",
                "-File", str(self.winocr),
                "-ImagePath", str(image_path), "-OutJson", str(out_json),
            ],
            capture_output=True, timeout=45, creationflags=CREATE_NO_WINDOW,
        )
        if r.returncode != 0:
            err = (r.stderr or b"").decode("utf-8", "replace").strip()
            raise RuntimeError(f"Windows OCR 失败：{err[-500:] or '未知错误'}")
        return json.loads(out_json.read_text(encoding="utf-8"))

    def grab(self) -> tuple[dict, Path]:
        self._seq += 1
        shot = self.live_shots / f"shot_{time.strftime('%H%M%S')}_{self._seq}.png"
        self.device.capture(shot)
        data = self.ocr(shot)
        a = analyze(data)
        try:
            a["_shot"] = shot.relative_to(BASE_DIR).as_posix()
        except Exception:
            a["_shot"] = str(shot)
        round_no = int(self.store.state.get("current_round") or 1)
        # 手机重新开了一轮模考：题号从高位回落到个位数/十几题且对题数很少
        cur_round = self.store.rounds.get(str(round_no)) or {}
        prev_max = cur_round.get("max_index_seen") or 0
        qi = a.get("question_index")
        if (
            a.get("screen_type") == "question"
            and qi is not None
            and prev_max >= 20
            and qi <= 15
            and qi + 15 < prev_max
            and (a.get("correct_count") or 0) <= 3
        ):
            round_no = self.store.start_new_round()
        self.store.update_round(round_no, a)
        self.store.state["last_analysis_at"] = now_iso()
        self.store.state["last_shot"] = a["_shot"]
        self.store.save()
        self._prune_shots()
        return a, shot

    # ---------- 页面操作 ----------
    def tap_continue(self, a: dict) -> None:
        line = next((l for l in a.get("raw_lines", []) if "继续答题" in norm(l["text"])), None)
        if line:
            x = line["x"] + line["w"] / 2
            y = line["y"] + line["h"] / 2
        else:
            x = a["width"] * 0.706
            y = a["height"] * 0.622
        self.device.tap(x, y)

    def swipe_next(self, a: dict) -> None:
        W, H = a["width"], a["height"]
        self.device.swipe(W * 0.60, H * 0.50, W * 0.32, H * 0.50, 250)

    # ---------- 答案解析 ----------
    @staticmethod
    def image_likely(a: dict, bres: dict | None):
        gap = None
        lay = a.get("_layout") or {}
        if lay.get("question_end_y") is not None and lay.get("first_option_y") is not None:
            gap = lay["first_option_y"] - lay["question_end_y"]
        bank_image = bool((bres or {}).get("has_image"))
        q = a.get("question") or ""
        sign_stem = bool(re.search(r"标志.*(含义|表示|是什么|哪个)|(含义|表示).*标志", q))
        generic_image = bool(re.search(r"如图|图中|所示|这种情形|这种情况|此图", q))
        present = (
            bank_image
            or (gap is not None and gap > 240)
            or ((sign_stem or generic_image) and gap is not None and gap > 180)
        )
        return present, gap, bank_image

    def resolve(self, a: dict) -> dict:
        bres = self.bank.lookup(a.get("question", ""), a.get("options") or {})
        record = self.store.find(a.get("question", ""), a.get("options") or {}, bres.get("uid") if bres else None)

        rec_pick = None
        if record and record.get("answer_text"):
            best_letter, best_sim = None, 0.0
            for k, v in (a.get("options") or {}).items():
                s = difflib.SequenceMatcher(None, norm(v), norm(record["answer_text"])).ratio()
                if s > best_sim:
                    best_sim, best_letter = s, k
            if best_letter and best_sim >= 0.80:
                rec_pick = {
                    "ok": True,
                    "letter": best_letter,
                    "answer_text": a["options"].get(best_letter, ""),
                    "source": "record",
                    "confidence": best_sim,
                    "record": record,
                    "bank_result": bres,
                    "reason": "",
                }

        bank_ok = bool(bres and bres.get("answer_letter") and not bres.get("conflict"))
        if bank_ok:
            # 之前被 App 解析页纠正过的记录，如果与题库冲突，以 App 为准
            bank_letter = bres.get("answer_letter")
            bank_text = a["options"].get(bank_letter, "") if bank_letter else ""
            if (
                rec_pick
                and record
                and record.get("corrected_by_app")
                and norm(rec_pick["answer_text"]) != norm(bank_text)
            ):
                return rec_pick
            return {
                "ok": True,
                "letter": bres["answer_letter"],
                "answer_text": a["options"].get(bres["answer_letter"]) or bres.get("answer_text") or "",
                "source": "bank",
                "confidence": (bres.get("match") or {}).get("question_sim", 0),
                "record": record,
                "bank_result": bres,
                "reason": "",
            }

        # 题库没有确定答案时，回退到本地已作答记录（例如图片题上次人工确认过）
        if rec_pick:
            return rec_pick

        if bres and bres.get("reason"):
            reason = bres["reason"]
        elif not a.get("options"):
            reason = "未识别出选项"
        elif not (a.get("question") or "").strip():
            reason = "未识别出题干"
        else:
            reason = "题库中未找到这道题"

        return {
            "ok": False,
            "letter": None,
            "answer_text": "",
            "source": None,
            "confidence": 0,
            "record": record,
            "bank_result": bres,
            "reason": reason,
        }

    @staticmethod
    def _brief_bank(bres: dict | None) -> dict | None:
        if not bres:
            return None
        m = bres.get("match") or {}
        return {
            "uid": bres.get("uid"),
            "question": bres.get("question"),
            "answer_letter": bres.get("answer_letter"),
            "answer_text": bres.get("answer_text"),
            "has_image": bres.get("has_image"),
            "question_sim": m.get("question_sim"),
            "option_matches": m.get("option_matches"),
            "cur_options": m.get("cur_options"),
            "conflict": bres.get("conflict"),
            "reason": bres.get("reason") or "",
        }

    # ---------- 作答并校验 ----------
    def _changed(self, before: dict, after: dict) -> bool:
        i0, i1 = before.get("question_index"), after.get("question_index")
        if i0 is not None and i1 is not None:
            return i0 != i1
        return bool(after.get("question")) and after.get("question") != before.get("question")

    def _wait_result(self, before: dict, letter: str, options_before: dict, timeout: float = 9.0):
        deadline = time.time() + timeout
        final_a = None
        final_p = None
        while time.time() < deadline:
            time.sleep(0.5)
            final_a, final_p = self.grab()
            st = final_a["screen_type"]
            if st in ("explanation", "finished", "paused"):
                break
            if st == "question":
                if self._changed(before, final_a):
                    break
                # 有些题点错后会停在原题并弹出提示，多等一会儿再判断
        return final_a, final_p

    def _online_lookup_safe(self, a: dict) -> dict:
        """题库与记录都没有答案时的联网查询兜底（异常不向上抛）。"""
        q = a.get("question") or ""
        opts = a.get("options") or {}
        try:
            oc = self.cfg.get("online") or {}
            if not oc.get("enabled", True):
                return {
                    "ok": False, "enabled": False, "query": q, "provider": None, "ai": None,
                    "results": [], "suggested_letter": None, "suggested_text": "",
                    "confidence": 0, "basis": None, "source": None,
                    "error": "联网检索已关闭（config.online.enabled=false）", "errors": [],
                }
            return lookup_online(q, opts, self.cfg)
        except Exception as exc:
            return {
                "ok": False, "enabled": True, "query": q, "provider": None, "ai": None,
                "results": [], "suggested_letter": None, "suggested_text": "",
                "confidence": 0, "basis": None, "source": None,
                "error": f"联网检索异常：{exc}", "errors": [],
            }

    def webcheck(self) -> dict:
        """强制联网检索当前屏幕题目（不查本地题库、不点击）。"""
        a, _ = self.grab()
        if a["screen_type"] == "paused":
            self.tap_continue(a)
            time.sleep(0.8)
            a, _ = self.grab()
        if a["screen_type"] != "question":
            return {
                "ok": False, "status": "not_question", "clicked": False,
                "screen_type": a.get("screen_type"),
                "message": "当前屏幕没有识别到题目。",
                "text": (a.get("all_text") or "")[:160],
                "shot": a.get("_shot"),
            }
        online = self._online_lookup_safe(a)
        letter = online.get("suggested_letter")
        text = online.get("suggested_text") or ""
        if letter:
            tag = "AI 参考" if online.get("provider") == "ai" else "联网参考"
            msg = f"{tag}：{letter} {text}（仅供参考，未点击屏幕）"
        elif online.get("error"):
            msg = online["error"]
        else:
            msg = "联网检索未得出明确答案。"
        return {
            "ok": bool(online.get("ok")),
            "status": "webcheck",
            "clicked": False,
            "question": a.get("question") or "",
            "options": a.get("options") or {},
            "tags": a.get("tags") or [],
            "question_index": a.get("question_index"),
            "answer_letter": letter,
            "answer_text": text,
            "source": online.get("provider"),
            "confidence": round(float(online.get("confidence") or 0), 4),
            "online": summarize_online(online),
            "message": msg,
            "shot": a.get("_shot"),
        }

    def _do_answer(self, a: dict, click: bool = True, reason: str = ""):
        """对一页已解析的题目给出答案；click=True 时点击选项并校验。

        返回 (result, next_analysis)。next_analysis 只在需要继续导航时有值。
        """
        round_no = int(self.store.state.get("current_round") or 1)
        res = self.resolve(a)
        bres = res.get("bank_result")
        image_suspected, gap, bank_image = self.image_likely(a, bres)
        base = {
            "question": a.get("question") or "",
            "options": a.get("options") or {},
            "tags": a.get("tags") or [],
            "question_index": a.get("question_index"),
            "correct_count": a.get("correct_count"),
            "wrong_count": a.get("wrong_count"),
            "image_suspected": image_suspected,
            "image_gap": gap,
            "shot": a.get("_shot"),
        }

        # 本地题库/记录未命中时，走联网检索 / AI 查询接口
        online = None
        if not res.get("ok"):
            online = self._online_lookup_safe(a)
            oc = self.cfg.get("online") or {}
            if (
                online.get("enabled", True)
                and online.get("suggested_letter")
                and oc.get("auto_click", False)
                and online["suggested_letter"] in (a.get("options") or {})
            ):
                letter = online["suggested_letter"]
                res = {
                    "ok": True,
                    "letter": letter,
                    "answer_text": a["options"].get(letter, ""),
                    "source": "online",
                    "confidence": online.get("confidence") or 0.3,
                    "record": res.get("record"),
                    "bank_result": None,
                    "reason": "",
                }
                bres = None

        if not res.get("ok"):
            hint = self._brief_bank(bres)
            parts = [res.get("reason") or "未找到确定答案"]
            if hint and hint.get("answer_letter"):
                parts.append(
                    f"题库最相近答案：{hint['answer_letter']} {hint.get('answer_text') or ''}（不确定）"
                )
            online_sum = summarize_online(online) if online else None
            if online and online.get("enabled", True):
                if online.get("suggested_letter"):
                    tag = "AI 参考" if online.get("provider") == "ai" else "联网参考"
                    auto_note = "仅供参考，未自动点击" if not (self.cfg.get("online") or {}).get("auto_click") else "未自动点击"
                    parts.append(
                        f"{tag}：{online['suggested_letter']} {online.get('suggested_text') or ''}（{auto_note}）"
                    )
                elif online.get("error"):
                    parts.append(f"联网检索：{online['error']}")
                elif online.get("results"):
                    parts.append(f"联网检索返回 {len(online['results'])} 条结果，但未能确定答案")
            return {
                **base,
                "ok": False,
                "status": "no_answer",
                "clicked": False,
                "message": "；".join(parts),
                "hint": hint,
                "online": online_sum,
            }, None

        letter = res["letter"]
        answer_text = res["answer_text"]
        source = res["source"]
        short = _short_explain(bres) if source != "online" else ""
        online_sum = summarize_online(online) if online else None

        if image_suspected and not self.cfg.get("auto_answer_image", True):
            return {
                **base,
                "ok": False,
                "status": "image_manual",
                "clicked": False,
                "message": "这是图片题，已按配置跳过自动点击。",
                "answer_letter": letter,
                "answer_text": answer_text,
                "source": source,
                "hint": self._brief_bank(bres),
                "online": online_sum,
            }, None

        common = {
            **base,
            "answer_letter": letter,
            "answer_text": answer_text,
            "source": source,
            "confidence": round(float(res.get("confidence") or 0), 4),
            "explanation": short,
            "online": online_sum,
        }

        if not click:
            return {
                **common,
                "ok": True,
                "status": "check",
                "clicked": False,
                "message": "只查询答案，未点击屏幕。",
            }, None

        row = next((r for r in a.get("option_rows", []) if r["letter"] == letter), None)
        if not row:
            return {
                **common,
                "ok": False,
                "status": "no_tap_row",
                "clicked": False,
                "message": f"识别到答案 {letter}，但没有找到对应的可点击选项行。",
            }, None

        options_before = dict(a.get("options") or {})
        q = self.store.upsert_question(
            a["question"], options_before, letter, answer_text,
            a.get("tags") or [], infer_type(a, bres), bres,
            reasoning=reason, source=source,
        )
        before_shot = a.get("_shot")
        if before_shot:
            shot = self.store.copy_screenshot(
                resolve_path(before_shot), q,
                f"round{round_no}_idx{a.get('question_index')}_before",
            )
            if shot:
                q["screenshots"] = sorted(set((q.get("screenshots") or []) + [shot]))
        self.store.save()

        # 真正点击
        self.device.tap(row["tap_x"], row["tap_y"])

        final_a, final_p = self._wait_result(a, letter, options_before)
        if final_a is None:
            return {
                **common,
                "ok": True,
                "status": "unverified",
                "clicked": True,
                "correct": None,
                "message": f"已点击 {letter}，但等待页面响应超时，请看一眼手机屏幕。",
            }, None

        correct = None
        note = ""
        if final_a["screen_type"] == "question" and self._changed(a, final_a):
            correct = True
            note = "已自动进入下一题"
        elif final_a["screen_type"] == "explanation":
            ca = final_a.get("correct_answer")
            sel = final_a.get("selected_answer") or letter
            if ca:
                correct = (ca == letter)
                note = f"App 解析页：正确答案 {ca}，选择 {sel}"
                if not correct:
                    new_text = options_before.get(ca, "")
                    if new_text:
                        self.store.set_corrected_answer(q, ca, new_text)
            else:
                note = "解析页未识别出答案字母"
        elif final_a["screen_type"] == "finished":
            note = "页面进入考试结束/交卷界面"

        # 用顶部/底部的对错计数兜底判断
        if correct is None and final_a.get("correct_count") is not None and a.get("correct_count") is not None:
            if final_a["correct_count"] == a["correct_count"] + 1:
                correct = True
                note = note or "正确计数 +1"
            elif final_a.get("wrong_count") is not None and a.get("wrong_count") is not None and final_a["wrong_count"] == a["wrong_count"] + 1:
                correct = False
                note = note or "错误计数 +1"

        if final_p and final_p.exists():
            shot = self.store.copy_screenshot(
                final_p, q, f"round{round_no}_idx{a.get('question_index')}_after",
            )
            if shot:
                q["screenshots"] = sorted(set((q.get("screenshots") or []) + [shot]))

        if correct is None:
            self.store.save()
            return {
                **common,
                "ok": True,
                "status": "unverified",
                "clicked": True,
                "correct": None,
                "next_screen": final_a["screen_type"],
                "next_index": final_a.get("question_index"),
                "note": note,
                "message": f"已点击 {letter}，但无法确认对错，请核对手机屏幕。",
            }, final_a

        q["verified_by_app"] = bool(correct)
        self.store.add_attempt(
            q, round_no, a.get("question_index") or 0, letter, answer_text, bool(correct),
            answered_by="auto", screenshot_before=before_shot,
            screenshot_after=(str(final_p) if final_p else None), note=note,
        )
        self.store.save()

        msg = f"已作答 {letter}（{answer_text}），{'回答正确' if correct else '回答错误'}。"
        return {
            **common,
            "ok": True,
            "status": "answered",
            "clicked": True,
            "correct": bool(correct),
            "next_screen": final_a["screen_type"],
            "next_index": final_a.get("question_index"),
            "note": note,
            "message": msg,
        }, final_a

    # ---------- 对外动作 ----------
    def check(self) -> dict:
        return self.answer_once(click=False)

    def answer_once(self, click: bool = True, reason: str = "") -> dict:
        a, _ = self.grab()
        if a["screen_type"] == "paused":
            self.tap_continue(a)
            time.sleep(0.8)
            a, _ = self.grab()
        if a["screen_type"] == "finished":
            return {
                "ok": False, "status": "finished", "clicked": False, "screen_type": "finished",
                "message": "当前是考试结束/交卷页面，没有可作答的题目。",
            }
        if a["screen_type"] == "explanation":
            return {
                "ok": False, "status": "explanation", "clicked": False, "screen_type": "explanation",
                "correct_answer": a.get("correct_answer"), "selected_answer": a.get("selected_answer"),
                "question": a.get("question") or "", "options": a.get("options") or {},
                "message": "当前是答案解析页，不是待作答题目。",
            }
        if a["screen_type"] != "question":
            return {
                "ok": False, "status": "not_question", "clicked": False,
                "screen_type": a.get("screen_type"),
                "message": "当前屏幕没有识别到题目。",
                "text": (a.get("all_text") or "")[:160],
                "shot": a.get("_shot"),
            }
        result, _ = self._do_answer(a, click=click, reason=reason)
        return result

    def watch(self, max_steps: int = 100) -> dict:
        steps: list[dict] = []
        a = None
        for _ in range(max_steps):
            if a is None:
                a, _ = self.grab()
            st = a["screen_type"]
            if st == "paused":
                self.tap_continue(a)
                time.sleep(0.8)
                a = None
                continue
            if st == "finished":
                return {"ok": True, "status": "finished", "message": "考试已结束。", "steps": steps}
            if st == "explanation":
                self.swipe_next(a)
                time.sleep(0.7)
                a = None
                continue
            if st != "question":
                return {
                    "ok": False, "status": "stopped",
                    "message": "当前屏幕不是题目页，自动连续作答已停止。",
                    "screen_type": st, "steps": steps,
                }
            res, next_a = self._do_answer(a, click=True, reason="auto")
            brief = {
                "question": res.get("question"),
                "answer_letter": res.get("answer_letter"),
                "answer_text": res.get("answer_text"),
                "status": res.get("status"),
                "correct": res.get("correct"),
            }
            steps.append(brief)
            if res.get("ok") and res.get("status") == "answered":
                a = next_a
                time.sleep(0.3)
                continue
            if res.get("ok") and res.get("status") == "unverified":
                return {
                    "ok": True, "status": "stopped_unverified",
                    "message": res.get("message") or "无法确认作答结果，已停止。",
                    "last": res, "steps": steps,
                }
            return {
                "ok": False, "status": res.get("status") or "stopped",
                "message": res.get("message") or "需要人工处理，已停止。",
                "last": res, "steps": steps,
            }
        return {"ok": True, "status": "max_steps", "message": f"已达到最大步数 {max_steps}。", "steps": steps}
