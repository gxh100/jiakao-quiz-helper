"""把 Windows OCR 的逐行结果解析成题目、选项、题型和可点击坐标。"""
from __future__ import annotations

import re

UI_WORDS = {
    "收藏", "交卷", "设置", "免广告", "反馈", "广告", "单选", "判断", "多选",
    "新规题", "本市考题", "真题", "模拟", "视频讲解", "本题技巧",
    "试题详解", "查看完整技巧", "有问题", "点我讲题",
}

CJK_RE = re.compile(r"[\u4e00-\u9fff]")


def norm(s: str) -> str:
    s = s or ""
    s = s.replace("：", ":").replace("，", ",").replace("？", "?").replace("！", "!")
    s = s.replace("（", "(").replace("）", ")").replace("、", ",")
    return re.sub(r"\s+", "", s).strip()


def looks_like_ui(text: str) -> bool:
    t = norm(text)
    if not t:
        return True
    if t in UI_WORDS:
        return True
    if any(t.startswith(w) or t.endswith(w) for w in ["倒计时", "设置", "免广告", "反馈", "新规题", "本市考题"]):
        if len(t) < 16 or t.startswith("倒计时"):
            return True
    if re.search(r"(\d{1,2})[:：](\d{2})", t) and len(t) < 20:
        return True
    if t.endswith("%") and len(t) < 8:
        return True
    return False


def _find_bottom_counts(lines, W, H):
    bottom = [l for l in lines if l["y"] > H * 0.88]
    fraction = None
    for l in bottom:
        m = re.search(r"(\d{1,3})\s*/\s*100", norm(l["text"]))
        if m:
            fraction = int(m.group(1))
            break
    nums = []
    for l in bottom:
        t = norm(l["text"])
        if re.fullmatch(r"\d{1,3}", t) and l["y"] > H * 0.94:
            nums.append((l["x"], int(t), l["y"]))
    nums.sort(key=lambda z: z[2], reverse=True)
    correct = wrong = None
    for x, val, _ in nums:
        if correct is None and W * 0.52 <= x <= W * 0.72:
            correct = val
        elif wrong is None and W * 0.72 < x <= W * 0.83:
            wrong = val
    if correct is None or wrong is None:
        vals = [v for _, v, _ in nums]
        if len(vals) >= 2:
            if correct is None:
                correct = vals[-2]
            if wrong is None:
                wrong = vals[-1]
    return fraction, correct, wrong


def _clean_question_line(t: str) -> str:
    t = re.sub(r"^(单选|判断|多选|新规题|本市考题)+", "", t)
    return t


def _fallback_question(lines, top: float, bottom_limit: float, H: float) -> str:
    collected = []
    for l in sorted(lines, key=lambda z: (z["y"], z["x"])):
        if l["y"] < top or l["y"] >= bottom_limit:
            continue
        t = norm(l["text"])
        if not t or t in UI_WORDS or looks_like_ui(t):
            continue
        t = _clean_question_line(t)
        if not t or not CJK_RE.search(t):
            continue
        if l["h"] < H * 0.018:
            continue
        collected.append((l["y"], l["x"], t))
    collected.sort(key=lambda z: (round(z[0] / 20), z[1]))
    return "".join(z[2] for z in collected)


def analyze(data: dict) -> dict:
    """解析一页 OCR 结果。

    返回字段保持与旧版兼容：screen_type / question / options / option_rows /
    correct_answer / selected_answer / question_index / correct_count / wrong_count。
    """
    lines = sorted(data.get("lines", []), key=lambda l: (l["y"], l["x"]))
    W = data.get("width") or 1080
    H = data.get("height") or 2400
    all_text = " ".join(l["text"] for l in lines)
    fraction, correct, wrong = _find_bottom_counts(lines, W, H)

    result = {
        "width": W, "height": H, "question_index": fraction,
        "correct_count": correct, "wrong_count": wrong,
        "screen_type": "unknown", "question": "", "options": {},
        "option_rows": [], "tags": [], "correct_answer": None,
        "selected_answer": None, "all_text": all_text,
        "raw_lines": lines,
    }

    norm_all = norm(all_text)

    # 1) 页面类型
    if "现在交卷" in norm_all or "考试得分" in norm_all:
        result["screen_type"] = "finished"
    elif "当前做题进度" in norm_all or "继续答题" in norm_all:
        result["screen_type"] = "paused"
        return result
    if result["screen_type"] != "finished" and (
        ("您选择" in norm_all and "答案" in norm_all) or "试题详解" in norm_all
    ):
        m = re.search(r"答案([A-D])", norm_all)
        n = re.search(r"您选择([A-D])", norm_all)
        result["screen_type"] = "explanation"
        if m:
            result["correct_answer"] = m.group(1)
        if n:
            result["selected_answer"] = n.group(1)

    # 2) 题型标签（单选/判断/多选）所在纵坐标，用来定位题干起点
    tag_y = None
    tags = []
    for l in lines:
        t = norm(l["text"])
        if l["x"] < W * 0.2 and re.match(r"^(单选|判断|多选)", t):
            if t not in ("单选", "判断", "多选"):
                tags += re.findall(r"(单选|判断|多选|新规题|本市考题|真题|模拟|英文|图片|视频)", t)
            else:
                tags.append(t)
            if tag_y is None or l["y"] < tag_y:
                tag_y = l["y"]
    result["tags"] = sorted(set(tags))

    # 3) 选项字母 A/B/C/D 的位置
    labels = []
    for l in lines:
        t = norm(l["text"]).upper()
        if t in ("A", "B", "C", "D") and l["x"] < W * 0.22 and H * 0.18 < l["y"] < H * 0.92:
            labels.append({**l, "letter": t, "cy": l["y"] + l["h"] / 2})
    labels.sort(key=lambda z: z["cy"])

    # OCR 丢了 A/B/C/D 圆形字母时的兜底：按缩进文本分组
    option_rows_fallback = []
    if len(labels) < 2 and result["screen_type"] not in ("paused", "explanation", "finished"):
        iy = tag_y + 20 if tag_y is not None else H * 0.22
        candidates = []
        for l in lines:
            t = norm(l["text"])
            if not t or t in UI_WORDS:
                continue
            if not (W * 0.12 <= l["x"] <= W * 0.21):
                continue
            if l["y"] < iy or l["y"] > H * 0.9:
                continue
            if looks_like_ui(t):
                continue
            candidates.append(l)
        candidates.sort(key=lambda l: l["y"])
        groups = []
        for l in candidates:
            if not groups or l["y"] - groups[-1][-1]["y"] > H * 0.042:
                groups.append([l])
            else:
                groups[-1].append(l)
        groups = groups[:4] if 2 <= len(groups) <= 8 else []
        groups = [g for g in groups if sum(1 for l in g if l["h"] >= H * 0.015) >= 1][:4]
        if 2 <= len(groups) <= 4:
            for idx, g in enumerate(groups):
                letter = "ABCD"[idx]
                option_rows_fallback.append({
                    "letter": letter,
                    "text": "".join(norm(l["text"]) for l in g),
                    "label_x": 60, "label_y": g[0]["y"] - (g[0]["h"] * 0.25),
                    "label_h": g[0]["h"],
                    "tap_x": int(W * 0.25),
                    "tap_y": int(g[0]["y"] + g[0]["h"] / 2),
                })
        if option_rows_fallback:
            labels = [{
                "letter": r["letter"], "text": r["letter"], "x": r["label_x"],
                "y": r["label_y"], "w": 30, "h": r["label_h"],
                "cy": r["tap_y"],
            } for r in option_rows_fallback]

    # 4) 解析题干和选项文本
    if len(labels) >= 2 and result["screen_type"] not in ("paused", "finished"):
        top = tag_y - 80 if tag_y is not None else H * 0.10
        bottom_limit = labels[0]["y"] - 20
        q_lines = []
        q_start_y = None
        q_end_y = None
        prev_y = None
        for l in sorted(lines, key=lambda z: (z["y"], z["x"])):
            if l["y"] < top or l["y"] >= bottom_limit:
                continue
            t = norm(l["text"])
            if not t or t in UI_WORDS:
                continue
            if tag_y is None and l["h"] < H * 0.02:
                continue
            t = _clean_question_line(t)
            if not t or looks_like_ui(t):
                continue
            # 过滤纯数字/纯符号的噪声行（如把图标识别成 "0"）
            if not CJK_RE.search(t) and len(t) < 4:
                continue
            if q_lines and prev_y is not None and l["y"] - prev_y > max(120, H * 0.055):
                # 题干与下一行之间出现大空隙：多半是题目配图或广告，停在这里
                break
            q_lines.append((l["y"], l["x"], t))
            if q_start_y is None:
                q_start_y = l["y"]
            q_end_y = l["y"] + l["h"]
            prev_y = l["y"]
            if re.search(r"[？?]\s*$", l["text"].strip()):
                break
        q_lines.sort(key=lambda z: (round(z[0] / 20), z[1]))
        result["question"] = "".join(z[2] for z in q_lines)

        # 题干太短（OCR 误把图标/数字当题干）时，用题干区域里所有正文行兜底
        if len(norm(result["question"])) < 3:
            fb = _fallback_question(lines, top, bottom_limit, H)
            if len(fb) > len(result["question"]):
                result["question"] = fb
            if q_start_y is None:
                q_start_y = top
            if q_end_y is None:
                q_end_y = bottom_limit

        result["_layout"] = {
            "question_start_y": q_start_y,
            "question_end_y": q_end_y,
            "first_option_y": labels[0]["y"],
            "badge_found": tag_y is not None,
        }

        # 先按字母行位置切分每个选项的文本
        for i, lab in enumerate(labels):
            row_start = lab["cy"] - 50
            row_end = labels[i + 1]["cy"] - 30 if i + 1 < len(labels) else H * 0.9
            text_parts = []
            for l in lines:
                if l is lab:
                    continue
                t = norm(l["text"])
                if not t or t in UI_WORDS:
                    continue
                cy = l["y"] + l["h"] / 2
                if row_start <= cy < row_end and l["x"] > W * 0.1:
                    if looks_like_ui(t):
                        continue
                    text_parts.append((l["y"], l["x"], t))
            text_parts.sort(key=lambda z: (round(z[0] / 20), z[1]))
            result["options"][lab["letter"]] = "".join(z[2] for z in text_parts)
            result["option_rows"].append({
                "letter": lab["letter"], "text": result["options"][lab["letter"]],
                "label_x": lab["x"], "label_y": lab["y"], "label_h": lab["h"],
                "tap_x": int(W * 0.25), "tap_y": int(lab["cy"]),
            })

        if option_rows_fallback:
            for r in option_rows_fallback:
                result["options"][r["letter"]] = r["text"]
            result["option_rows"] = option_rows_fallback

        if result["screen_type"] != "explanation":
            result["screen_type"] = "question"

        # 更稳的选项文本恢复：按缩进文本分组成 2 或 4 行，取最后一组，避免 OCR
        # 漏掉个别 A/B/C/D 字母时整体错位。
        if result["screen_type"] == "question":
            start_y = (q_end_y + 15) if q_end_y is not None else (min(l["y"] for l in labels) - 40)
            end_y = H * 0.9
            cand = []
            for l in lines:
                t = norm(l["text"])
                if not t or t in UI_WORDS:
                    continue
                if not (W * 0.10 <= l["x"] <= W * 0.45):
                    continue
                if l["y"] < start_y or l["y"] >= end_y:
                    continue
                if l["h"] < H * 0.015:
                    continue
                if looks_like_ui(t):
                    continue
                cand.append(l)
            cand.sort(key=lambda l: (l["y"], l["x"]))
            groups = []
            for l in cand:
                if not groups or l["y"] - groups[-1][-1]["y"] > H * 0.045:
                    groups.append([l])
                else:
                    groups[-1].append(l)
            type_hint = "".join(result.get("tags") or [])
            last_two = {norm(l["text"]) for g in groups[-2:] for l in g} if len(groups) >= 2 else set()
            if "判断" in type_hint:
                expected_options = 2
            elif "单选" in type_hint or "多选" in type_hint:
                expected_options = 4
            elif last_two <= {"正确", "错误"}:
                expected_options = 2
            elif len(labels) >= 3 or len(groups) >= 4:
                expected_options = 4
            elif len(labels) == 2:
                expected_options = 2
            else:
                expected_options = 4
            if 2 <= expected_options <= 4 and len(groups) >= expected_options:
                groups = groups[-expected_options:]
                recovered_rows = []
                for idx, g in enumerate(groups):
                    letter = "ABCD"[idx]
                    text = "".join(norm(l["text"]) for l in g)
                    recovered_rows.append({
                        "letter": letter,
                        "text": text,
                        "label_x": 60,
                        "label_y": g[0]["y"] - (g[0]["h"] * 0.25),
                        "label_h": g[0]["h"],
                        "tap_x": int(W * 0.25),
                        "tap_y": int(g[0]["y"] + g[0]["h"] / 2),
                    })
                # 只有当恢复出的选项比按字母切分的更完整时才替换，避免把题干
                # 残行误当成选项。
                recovered_texts = [r["text"] for r in recovered_rows]
                current_texts = [result["options"].get(r["letter"], "") for r in recovered_rows]
                if len("".join(recovered_texts)) >= len("".join(current_texts)):
                    result["options"] = {r["letter"]: r["text"] for r in recovered_rows}
                    result["option_rows"] = recovered_rows
                    result["_layout"]["first_option_y"] = groups[0][0]["y"]

    # 5) 计数缺失时的推导（与旧版一致）
    if (
        result["screen_type"] in ("question", "explanation")
        and result["question_index"] is not None
        and result["correct_count"] is not None
        and result["correct_count"] > 0
        and result["wrong_count"] is None
    ):
        answered = result["question_index"] if result["screen_type"] == "explanation" else result["question_index"] - 1
        derived = answered - result["correct_count"]
        if 0 <= derived <= 100:
            result["wrong_count"] = derived
            result["_counters_derived"] = True

    return result
