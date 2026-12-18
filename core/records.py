"""答题记录存储：题目缓存、作答事件、轮次与状态。"""
from __future__ import annotations

import difflib
import json
import re
import shutil
from datetime import datetime
from pathlib import Path


def now_iso() -> str:
    return datetime.now().astimezone().isoformat(timespec="seconds")


def clean_text(s: str) -> str:
    if not s:
        return ""
    s = re.sub(r"<br\s*/?>", "\n", s, flags=re.I)
    s = re.sub(r"</p\s*>", "\n", s, flags=re.I)
    s = re.sub(r"<[^>]+>", "", s)
    s = s.replace("&nbsp;", " ").replace("&lt;", "<").replace("&gt;", ">").replace("&amp;", "&")
    s = re.sub(r"[ \t]+", " ", s)
    s = re.sub(r"\n{3,}", "\n\n", s)
    return s.strip()


def norm(s: str) -> str:
    s = s or ""
    s = s.replace("：", ":").replace("，", ",").replace("？", "?").replace("！", "!")
    s = s.replace("（", "(").replace("）", ")").replace("、", ",").replace("“", '"').replace("”", '"')
    s = re.sub(r"\s+", "", s)
    s = re.sub(r"[,.?;:!()\[\]{}<>《》\"'‘’\-—_/\\]", "", s)
    return s


def stem_similar(a: str, b: str) -> float:
    return difflib.SequenceMatcher(None, norm(a), norm(b)).ratio()


def option_norm_set(options: dict) -> set[str]:
    return {norm(v) for v in (options or {}).values() if norm(v)}


class Store:
    def __init__(self, root: str | Path):
        self.root = Path(root)
        self.shot_dir = self.root / "screenshots"
        self.questions_file = self.root / "questions.jsonl"
        self.attempts_file = self.root / "attempts.jsonl"
        self.rounds_file = self.root / "rounds.json"
        self.state_file = self.root / "state.json"
        self.root.mkdir(parents=True, exist_ok=True)
        self.shot_dir.mkdir(parents=True, exist_ok=True)
        self.questions = self._load(self.questions_file)
        self.rounds = self._load_obj(self.rounds_file, {})
        self.state = self._load_obj(self.state_file, {})

    @staticmethod
    def _load(path: Path) -> list:
        if not path.exists():
            return []
        out = []
        for line in path.read_text(encoding="utf-8").splitlines():
            if line.strip():
                out.append(json.loads(line))
        return out

    @staticmethod
    def _load_obj(path: Path, default):
        if not path.exists():
            return default
        try:
            return json.loads(path.read_text(encoding="utf-8"))
        except Exception:
            return default

    def save(self) -> None:
        with self.questions_file.open("w", encoding="utf-8") as f:
            for q in self.questions:
                f.write(json.dumps(q, ensure_ascii=False) + "\n")
        self.rounds_file.write_text(json.dumps(self.rounds, ensure_ascii=False, indent=2), encoding="utf-8")
        self.state_file.write_text(json.dumps(self.state, ensure_ascii=False, indent=2), encoding="utf-8")

    def find(self, question: str, options: dict, bank_uid: str | None = None):
        qn = norm(question)
        for q in self.questions:
            if q.get("stem_norm") == qn:
                return q
        if bank_uid:
            for q in self.questions:
                if q.get("bank_uid") == bank_uid:
                    return q
        cur_opts = option_norm_set(options)
        best = None
        for q in self.questions:
            s = stem_similar(question, q.get("question", ""))
            if s < 0.94:
                continue
            q_opts = option_norm_set(q.get("options") or {})
            if cur_opts and q_opts and len(cur_opts & q_opts) < max(1, min(len(cur_opts), len(q_opts)) - 1):
                continue
            if best is None or s > best[0]:
                best = (s, q)
        return best[1] if best else None

    def upsert_question(self, question: str, options: dict, answer_letter: str, answer_text: str,
                        tags: list[str], option_type: str, bank_result: dict | None,
                        reasoning: str = "", source: str = "bank") -> dict:
        bank_uid = (bank_result or {}).get("uid")
        q = self.find(question, options, bank_uid)
        now = now_iso()
        if q is None:
            qid = f"Q{len(self.questions) + 1:03d}"
            q = {
                "id": qid,
                "stem_norm": norm(question),
                "question": question,
                "options": options,
                "answer": answer_letter,
                "answer_text": answer_text,
                "option_type": option_type,
                "tags": sorted(set(tags)),
                "bank_uid": bank_uid,
                "source": source,
                "reasoning": reasoning,
                "explanation": clean_text((bank_result or {}).get("explain") or ""),
                "concise_explanation": clean_text((bank_result or {}).get("concise_explain") or ""),
                "courses": (bank_result or {}).get("courses") or [],
                "is_henan_kemu1": (bank_result or {}).get("is_henan_kemu1"),
                "chapter_names": (bank_result or {}).get("chapter_names") or [],
                "has_image": bool((bank_result or {}).get("has_image")),
                "created_at": now,
                "last_seen": now,
                "seen_count": 0,
                "answered_count": 0,
                "correct_count": 0,
                "wrong_count": 0,
                "last_answer_letter": None,
                "last_active_at": None,
            }
            self.questions.append(q)
        else:
            q["options"] = options
            q["answer"] = answer_letter
            q["answer_text"] = answer_text
            if tags:
                q["tags"] = sorted(set((q.get("tags") or []) + tags))
            if bank_result:
                if not q.get("bank_uid"):
                    q["bank_uid"] = bank_uid
                if not q.get("explanation"):
                    q["explanation"] = clean_text(bank_result.get("explain") or "")
                if not q.get("concise_explanation"):
                    q["concise_explanation"] = clean_text(bank_result.get("concise_explain") or "")
            if reasoning and not q.get("reasoning"):
                q["reasoning"] = reasoning
            q["last_seen"] = now
        q["seen_count"] = (q.get("seen_count") or 0) + 1
        q["last_answer_letter"] = answer_letter
        return q

    def add_attempt(self, q: dict, round_no: int, index: int, selected_letter: str,
                    selected_text: str, correct: bool, answered_by: str = "auto",
                    screenshot_before: str | None = None, screenshot_after: str | None = None,
                    note: str = "") -> dict:
        now = now_iso()
        attempt = {
            "timestamp": now,
            "round": round_no,
            "index": index,
            "question_id": q["id"],
            "question": q["question"],
            "selected_letter": selected_letter,
            "selected_text": selected_text,
            "correct": bool(correct),
            "answered_by": answered_by,
            "bank_uid": q.get("bank_uid"),
            "note": note,
            "screenshot_before": screenshot_before,
            "screenshot_after": screenshot_after,
        }
        with self.attempts_file.open("a", encoding="utf-8") as f:
            f.write(json.dumps(attempt, ensure_ascii=False) + "\n")
        q["answered_count"] = (q.get("answered_count") or 0) + 1
        if correct:
            q["correct_count"] = (q.get("correct_count") or 0) + 1
        else:
            q["wrong_count"] = (q.get("wrong_count") or 0) + 1
        q["last_answer_letter"] = selected_letter
        q["last_active_at"] = now
        return attempt

    def set_corrected_answer(self, q: dict, answer_letter: str, answer_text: str) -> None:
        q["answer"] = answer_letter
        q["answer_text"] = answer_text
        q["corrected_by_app"] = True

    def update_round(self, round_no: int, analysis: dict) -> None:
        r = self.rounds.setdefault(str(round_no), {})
        now = now_iso()
        r.setdefault("started_at", now)
        r["updated_at"] = now
        if analysis:
            r["last_screen"] = {
                "question_index": analysis.get("question_index"),
                "correct_count": analysis.get("correct_count"),
                "wrong_count": analysis.get("wrong_count"),
                "screen_type": analysis.get("screen_type"),
                "at": now,
            }
            if analysis.get("question_index"):
                r["max_index_seen"] = max(r.get("max_index_seen") or 0, analysis["question_index"])
            if analysis.get("correct_count") is not None:
                r["last_correct"] = analysis["correct_count"]
            if analysis.get("wrong_count") is not None:
                r["last_wrong"] = analysis["wrong_count"]
        self.state["current_round"] = round_no
        self.state["updated_at"] = now

    def start_new_round(self) -> int:
        cur = int(self.state.get("current_round") or 1)
        prev = self.rounds.get(str(cur))
        if prev and prev.get("status") in (None, "", "in_progress"):
            prev["status"] = "stopped"
            prev["ended_at"] = now_iso()
        new_round = cur + 1
        self.state["current_round"] = new_round
        self.rounds[str(new_round)] = {
            "round": new_round,
            "status": "in_progress",
            "started_at": now_iso(),
            "agent_takeover_index": 1,
        }
        self.state["updated_at"] = now_iso()
        self.save()
        return new_round

    def stats(self) -> dict:
        qn = len(self.questions)
        answered = sum(1 for q in self.questions if (q.get("answered_count") or 0) > 0)
        correct = sum(q.get("correct_count") or 0 for q in self.questions)
        wrong = sum(q.get("wrong_count") or 0 for q in self.questions)
        return {
            "unique_questions": qn,
            "unique_answered_questions": answered,
            "attempts_tracked": correct + wrong,
            "correct_tracked": correct,
            "wrong_tracked": wrong,
            "bank_matched": sum(1 for q in self.questions if q.get("bank_uid")),
            "by_type": self._counts("option_type"),
            "by_source": self._counts("source"),
            "current_round": int(self.state.get("current_round") or 1),
            "rounds": {
                k: {
                    "status": v.get("status"),
                    "max_index_seen": v.get("max_index_seen"),
                    "last_correct": v.get("last_correct"),
                    "last_wrong": v.get("last_wrong"),
                }
                for k, v in self.rounds.items()
            },
        }

    def _counts(self, field: str) -> dict:
        out = {}
        for q in self.questions:
            v = q.get(field) or "(none)"
            out[str(v)] = out.get(str(v), 0) + 1
        return out

    def copy_screenshot(self, src: str | Path | None, q: dict, suffix: str) -> str | None:
        if not src:
            return None
        src = Path(src)
        if not src.exists():
            return None
        dst = self.shot_dir / f"{q['id']}_{suffix}{src.suffix}"
        shutil.copy2(src, dst)
        try:
            return dst.relative_to(self.root).as_posix()
        except Exception:
            return str(dst)
