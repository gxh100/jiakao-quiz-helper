#!/usr/bin/env python3
"""把完整驾考题库 JSONL 转换为项目使用的精简题库 data/bank.jsonl。

用法：
  python scripts/build_bank.py /path/to/questions_kemu1_all.jsonl
  python scripts/build_bank.py input.jsonl --output data/bank.jsonl

输入要求：每行一个 JSON 对象，至少包含 question / options / answer_letters（或 answer）等字段。
输出仅保留运行需要的字段，体积约为原始完整题库的 40%。
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

KEEP_FIELDS = (
    "uid", "question_id", "question", "options", "answer_letters", "answer_texts",
    "option_type", "explain", "concise_explain", "courses", "is_henan_kemu1",
    "chapter_names", "media_key", "has_image", "media_type",
)


def compact(record: dict) -> dict | None:
    if not isinstance(record, dict) or not record.get("question"):
        return None
    out = {k: record.get(k) for k in KEEP_FIELDS if record.get(k) not in (None, "", [], False)}
    out["options"] = [o for o in (record.get("options") or []) if o]
    if not out.get("answer_texts"):
        texts = record.get("answer_texts") or []
        if texts:
            out["answer_texts"] = [t for t in texts if t]
        elif record.get("answer_text"):
            out["answer_texts"] = [record["answer_text"]]
    if not out.get("answer_letters") and record.get("answer"):
        out["answer_letters"] = record["answer"]
    if not out.get("uid") and record.get("question_id"):
        out["uid"] = record["question_id"]
    return out


def main() -> int:
    ap = argparse.ArgumentParser(description="构建精简题库")
    ap.add_argument("input", help="完整题库 JSONL 路径")
    ap.add_argument("-o", "--output", default="data/bank.jsonl", help="输出路径（默认 data/bank.jsonl）")
    args = ap.parse_args()
    src = Path(args.input)
    dst = Path(args.output)
    if not src.exists():
        print(f"输入文件不存在：{src}", file=sys.stderr)
        return 2
    dst.parent.mkdir(parents=True, exist_ok=True)
    count = 0
    with src.open("r", encoding="utf-8", errors="replace") as fin, dst.open("w", encoding="utf-8") as fout:
        for line in fin:
            line = line.strip()
            if not line:
                continue
            try:
                rec = json.loads(line)
            except Exception:
                continue
            item = compact(rec)
            if not item:
                continue
            fout.write(json.dumps(item, ensure_ascii=False) + "\n")
            count += 1
    print(f"已写入 {count} 题 -> {dst}（{dst.stat().st_size / 1e6:.2f} MB）")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
