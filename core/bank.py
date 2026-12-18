"""本地驾考题库的模糊检索。

题库是 JSONL，每行一道题（精简版 data/bank.jsonl，或原始完整题库均可）。
检索思路：
  1. 题干相似度 + 当前屏幕选项与题库选项的匹配数量打分；
  2. 取最高分题目，把题库里的正确答案文本映射回当前屏幕上的选项字母
     （App 会打乱选项顺序，所以必须按文本而不是按字母映射）；
  3. 如果相同/近似题干在题库里存在多个不同答案（典型的图片题），或者答案
     文本对不上选项，则标记为不确定，不自动点击。
"""
from __future__ import annotations

import argparse
import difflib
import json
import re
from pathlib import Path


def norm(s: str) -> str:
    s = s or ""
    s = s.replace("：", ":").replace("，", ",").replace("？", "?").replace("！", "!")
    s = s.replace("（", "(").replace("）", ")").replace("、", ",").replace("“", '"').replace("”", '"')
    s = re.sub(r"\s+", "", s)
    s = re.sub(r"[,.?;:!()\[\]{}<>《》\"'‘’\-—_/\\]", "", s)
    return s


def _answer_texts(q: dict) -> list[str]:
    texts = q.get("answer_texts")
    if texts:
        return [t for t in texts if t]
    opts = [o for o in (q.get("options") or []) if o]
    letters = q.get("answer_letters") or q.get("answer") or ""
    out = []
    for letter in letters:
        i = ord(letter.upper()) - 65
        if 0 <= i < len(opts) and opts[i]:
            out.append(opts[i])
    return out


class Bank:
    def __init__(self, path: str | Path):
        self.path = Path(path)
        self.records: list[dict] = []
        if not self.path.exists():
            raise FileNotFoundError(f"题库文件不存在：{self.path}")
        for line in self.path.read_text(encoding="utf-8").splitlines():
            if not line.strip():
                continue
            try:
                q = json.loads(line)
            except Exception:
                continue
            if not q.get("question"):
                continue
            options = [o for o in (q.get("options") or []) if o]
            q["_options_clean"] = options
            q["_options_norm"] = [norm(o) for o in options if norm(o)]
            q["_question_norm"] = norm(q["question"])
            q["_answer_texts"] = _answer_texts(q)
            q["_answer_norm"] = {norm(t) for t in q["_answer_texts"] if norm(t)}
            q["_chars"] = set(q["_question_norm"])
            self.records.append(q)
        # 同一题（uid + 题干 + 答案）去重
        seen = set()
        uniq = []
        for q in self.records:
            key = (q.get("uid") or q.get("question_id"), q["_question_norm"], tuple(sorted(q["_answer_norm"])))
            if key in seen:
                continue
            seen.add(key)
            uniq.append(q)
        self.records = uniq

    def lookup(self, question: str, options: dict[str, str]) -> dict | None:
        cur_norm_q = norm(question)
        cur_opts = [(k, norm(v)) for k, v in (options or {}).items() if norm(v)]
        if not cur_norm_q or len(cur_opts) < 2:
            return None
        cur_chars = set(cur_norm_q)

        candidates = []
        for q in self.records:
            # 廉价的字符重合预筛：避免对全部 4900 题都跑 SequenceMatcher
            q_chars = q["_chars"]
            if q_chars:
                overlap = len(cur_chars & q_chars) / max(1, min(len(cur_chars), len(q_chars)))
                if overlap < 0.45:
                    continue
            qs = difflib.SequenceMatcher(None, cur_norm_q, q["_question_norm"]).ratio()
            if qs < 0.55:
                continue
            matched = []
            for k, v in cur_opts:
                if not q["_options_norm"]:
                    break
                best_i, best_s = max(
                    ((i, difflib.SequenceMatcher(None, v, o).ratio()) for i, o in enumerate(q["_options_norm"])),
                    key=lambda z: z[1],
                )
                matched.append((k, best_i, best_s))
            n_good = sum(1 for _, _, s in matched if s >= 0.82)
            score = qs + 0.08 * n_good
            if q.get("courses") and "kemu1" in q["courses"]:
                score += 0.03
            if q.get("is_henan_kemu1"):
                score += 0.01
            candidates.append((score, qs, n_good, matched, q))

        if not candidates:
            return None
        candidates.sort(key=lambda z: z[0], reverse=True)
        score, qs, n_good, matched, q = candidates[0]

        # 置信度门槛：题干几乎一样，或者题干较像且选项大部分对得上
        good_options = n_good >= max(2, min(len(cur_opts), 3))
        if qs < 0.86 and not (qs >= 0.78 and good_options):
            return None
        if len(cur_opts) >= 3 and not good_options:
            return None

        # 把题库答案文本映射回当前屏幕的选项字母
        ans_norms = [norm(t) for t in q["_answer_texts"] if norm(t)]
        best_letter = None
        best_ans_sim = 0.0
        for k, v in cur_opts:
            for at in ans_norms:
                s = difflib.SequenceMatcher(None, v, at).ratio()
                if s > best_ans_sim:
                    best_ans_sim, best_letter = s, k

        top_ans = q["_answer_norm"]
        top_opts = tuple(sorted(q["_options_norm"]))

        conflict = False
        reason = ""
        # (a) 题干、选项完全相同的重复题，答案却不同
        for sc2, qs2, ng2, m2, q2 in candidates[:20]:
            if q2 is q:
                continue
            if q2["_question_norm"] != q["_question_norm"] or ng2 < n_good:
                continue
            if tuple(sorted(q2["_options_norm"])) != top_opts:
                continue
            if q2["_answer_norm"] and top_ans and q2["_answer_norm"] != top_ans:
                conflict = True
                reason = "题库中相同题干存在多个不同答案，无法仅凭文字确定"
                break

        # (b) 近似题干（典型是图片题：“这个标志是何含义？”）有多个版本，且本次
        # 选项没有全部干净对上，或分数非常接近，就不能凭文字猜。
        if not conflict:
            for sc2, qs2, ng2, m2, q2 in candidates[1:16]:
                if qs2 < 0.93 or q2["_answer_norm"] == top_ans or not q2["_answer_norm"]:
                    continue
                if n_good < len(cur_opts):
                    if ng2 >= max(2, n_good - 1):
                        conflict = True
                        reason = "图片题/相似题干有多个版本，当前选项未完全匹配，需看原图"
                        break
                elif score - sc2 <= 0.02:
                    conflict = True
                    reason = "题库中有多个得分接近的不同答案，需人工确认"
                    break

        if best_letter is None or best_ans_sim < 0.80:
            conflict = True
            reason = reason or "题库答案与屏幕选项匹配度不足"

        return {
            "uid": q.get("uid") or q.get("question_id"),
            "question": q["question"],
            "answer_letters": q.get("answer_letters") or q.get("answer") or "",
            "answer_texts": q["_answer_texts"],
            "option_type": q.get("option_type"),
            "explain": q.get("explain") or q.get("analysis") or q.get("explanation") or "",
            "concise_explain": q.get("concise_explain") or "",
            "courses": q.get("courses"),
            "is_henan_kemu1": q.get("is_henan_kemu1"),
            "chapter_names": q.get("chapter_names"),
            "media_key": q.get("media_key"),
            "has_image": q.get("has_image"),
            "media_type": q.get("media_type"),
            "match": {
                "question_sim": round(qs, 4),
                "option_matches": n_good,
                "cur_options": len(cur_opts),
                "bank_option_count": len(q["_options_norm"]),
                "answer_text_sim": round(best_ans_sim, 4),
                "score": round(score, 4),
            },
            "answer_letter": best_letter,
            "answer_text": (options or {}).get(best_letter) or (ans_norms[0] if ans_norms else ""),
            "conflict": conflict,
            "uncertain": conflict,
            "reason": reason,
        }


def main():
    ap = argparse.ArgumentParser(description="本地题库检索测试")
    ap.add_argument("--bank", default=str(Path(__file__).resolve().parent.parent / "data" / "bank.jsonl"))
    ap.add_argument("--question", required=True)
    ap.add_argument("--options", required=True, help="A=xxx|B=xxx|C=xxx|D=xxx")
    args = ap.parse_args()
    opts = {}
    for part in args.options.split("|"):
        k, _, v = part.partition("=")
        opts[k.strip()] = v.strip()
    bank = Bank(args.bank)
    res = bank.lookup(args.question, opts)
    print(json.dumps(res or {"error": "no match"}, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
