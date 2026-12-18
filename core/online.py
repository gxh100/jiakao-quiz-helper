"""联网检索与 AI 查询接口（题库未命中时的兜底）。

完全基于标准库（urllib），支持三类能力：
  1. 网页检索：Bing / DuckDuckGo / 自建 SearXNG（JSON API），返回标题、摘要、链接；
  2. 从检索结果中提取可能的答案字母 / 判断题答案（仅供参考）；
  3. 可选的 OpenAI 兼容大模型接口（默认 DeepSeek），直接根据题干和选项作答。

安全与隐私：
  - 只有启用联网（online.enabled=true）且本地题库/记录都查不到时，答题流程才会调用；
  - 发送给检索源或 AI 的内容仅为当前题干和选项，不包含手机信息或做题记录；
  - 默认 online.auto_click=false：联网结果只做参考展示，不自动点击；
  - API Key 只从环境变量或本地 config.json 读取，不会写入日志或提交到仓库。
"""
from __future__ import annotations

import base64
import gzip
import html as html_lib
import json
import os
import re
import urllib.error
import urllib.parse
import urllib.request

from .config import load_config

USER_AGENT = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/124.0 Safari/537.36"
)

_TAG_RE = re.compile(r"<[^>]+>")
_WS_RE = re.compile(r"\s+")


# ---------------------------------------------------------------------------
# HTTP 基础
# ---------------------------------------------------------------------------
def _http_get(url: str, timeout: int = 10, headers: dict | None = None) -> tuple[str, str]:
    req = urllib.request.Request(
        url,
        headers={
            "User-Agent": USER_AGENT,
            "Accept-Language": "zh-CN,zh;q=0.9,en;q=0.5",
            "Accept": "text/html,application/json;q=0.9,*/*;q=0.8",
            **(headers or {}),
        },
    )
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        raw = resp.read()
        if (resp.headers.get("Content-Encoding") or "").lower() == "gzip":
            raw = gzip.decompress(raw)
        charset = resp.headers.get_content_charset() or "utf-8"
        try:
            text = raw.decode(charset, "replace")
        except LookupError:
            text = raw.decode("utf-8", "replace")
        return text, resp.geturl()


def _http_post_json(url: str, payload: dict, timeout: int, headers: dict | None = None) -> dict:
    body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
    req = urllib.request.Request(
        url,
        data=body,
        method="POST",
        headers={
            "User-Agent": USER_AGENT,
            "Content-Type": "application/json",
            "Accept": "application/json",
            **(headers or {}),
        },
    )
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        raw = resp.read()
        if (resp.headers.get("Content-Encoding") or "").lower() == "gzip":
            raw = gzip.decompress(raw)
        return json.loads(raw.decode("utf-8", "replace"))


def _clean_html(s: str) -> str:
    s = _TAG_RE.sub("", s or "")
    s = html_lib.unescape(s)
    return _WS_RE.sub(" ", s).strip()


def _unwrap_redirect(href: str) -> str:
    """还原 Bing / DuckDuckGo 的跳转链接，拿不到原文就返回原链接。"""
    href = html_lib.unescape(href or "")
    if href.startswith("//"):
        href = "https:" + href
    try:
        u = urllib.parse.urlparse(href)
        qs = urllib.parse.parse_qs(u.query)
        if "bing.com" in u.netloc and u.path.startswith("/ck/") and qs.get("u"):
            raw = qs["u"][0]
            if raw.startswith("a1"):
                raw = raw[2:]
            raw += "=" * (-len(raw) % 4)
            return base64.urlsafe_b64decode(raw).decode("utf-8", "replace")
        if "duckduckgo.com" in u.netloc and u.path.startswith("/l/") and qs.get("uddg"):
            return qs["uddg"][0]
    except Exception:
        pass
    return href


# ---------------------------------------------------------------------------
# 各检索源解析（独立成函数便于单元测试）
# ---------------------------------------------------------------------------
def parse_bing_html(html: str, max_results: int = 5) -> list[dict]:
    results = []
    parts = re.split(r'<li[^>]*class="[^"]*b_algo[^"]*"[^>]*>', html or "", flags=re.I)[1:]
    for seg in parts:
        # 当前结果块截止到下一个 b_algo 之前（split 已切好）
        m = re.search(
            r'<h2[^>]*>\s*<a[^>]*href="([^"]+)"[^>]*>(.*?)</a>',
            seg, re.S | re.I,
        )
        if not m:
            continue
        title = _clean_html(m.group(2))
        url = _unwrap_redirect(m.group(1))
        p = re.search(r"<p[^>]*>(.*?)</p>", seg, re.S | re.I)
        snippet = _clean_html(p.group(1)) if p else ""
        if not title:
            continue
        results.append({"title": title, "url": url, "snippet": snippet, "source": "bing"})
        if len(results) >= max_results:
            break
    return results


def parse_ddg_html(html: str, max_results: int = 5) -> list[dict]:
    html = html or ""
    anchors = list(re.finditer(
        r'<a[^>]*class="[^"]*result__a[^"]*"[^>]*href="([^"]+)"[^>]*>(.*?)</a>',
        html, re.S | re.I,
    ))
    results = []
    for i, m in enumerate(anchors):
        end = anchors[i + 1].start() if i + 1 < len(anchors) else min(len(html), m.end() + 4000)
        seg = html[m.end():end]
        title = _clean_html(m.group(2))
        if not title:
            continue
        s = re.search(r'class="[^"]*result__snippet[^"]*"[^>]*>(.*?)</(?:a|div)>', seg, re.S | re.I)
        snippet = _clean_html(s.group(1)) if s else ""
        results.append({
            "title": title,
            "url": _unwrap_redirect(m.group(1)),
            "snippet": snippet,
            "source": "duckduckgo",
        })
        if len(results) >= max_results:
            break
    return results


def search_bing(query: str, timeout: int = 10, max_results: int = 5) -> list[dict]:
    url = "https://cn.bing.com/search?" + urllib.parse.urlencode(
        {"q": query, "setlang": "zh-hans", "mkt": "zh-CN", "count": "10"}
    )
    html, _ = _http_get(url, timeout=timeout)
    return parse_bing_html(html, max_results)


def search_duckduckgo(query: str, timeout: int = 10, max_results: int = 5) -> list[dict]:
    url = "https://html.duckduckgo.com/html/?" + urllib.parse.urlencode({"q": query})
    html, _ = _http_get(url, timeout=timeout)
    return parse_ddg_html(html, max_results)


def search_searxng(query: str, base_url: str, timeout: int = 10, max_results: int = 5) -> list[dict]:
    if not base_url:
        raise ValueError("未配置 searxng_url")
    url = base_url.rstrip("/") + "/search?" + urllib.parse.urlencode(
        {"q": query, "format": "json", "language": "zh-CN"}
    )
    text, _ = _http_get(url, timeout=timeout, headers={"Accept": "application/json"})
    data = json.loads(text)
    out = []
    for item in (data.get("results") or [])[:max_results]:
        if not isinstance(item, dict):
            continue
        out.append({
            "title": str(item.get("title") or ""),
            "url": str(item.get("url") or ""),
            "snippet": str(item.get("content") or item.get("snippet") or ""),
            "source": "searxng",
        })
    return out


def web_search(query: str, cfg: dict, providers: list[str] | None = None,
               timeout: int | None = None, max_results: int | None = None):
    """按配置顺序尝试检索源，返回 (results, provider, error, errors)。"""
    oc = cfg.get("online") or {}
    timeout = int(timeout or oc.get("timeout") or 10)
    max_results = int(max_results or oc.get("max_results") or 5)
    providers = providers or oc.get("providers") or ["bing", "duckduckgo", "searxng"]
    errors: list[str] = []
    for name in providers:
        name = str(name).lower()
        try:
            if name == "bing":
                res = search_bing(query, timeout, max_results)
            elif name in ("ddg", "duckduckgo"):
                res = search_duckduckgo(query, timeout, max_results)
            elif name == "searxng":
                res = search_searxng(query, str(oc.get("searxng_url") or ""), timeout, max_results)
            else:
                errors.append(f"未知检索源：{name}")
                continue
        except Exception as exc:  # 网络/解析错误都记录后尝试下一个
            errors.append(f"{name}: {exc}")
            continue
        if res:
            return res[:max_results], name, None, errors
        errors.append(f"{name}: 未返回结果")
    return [], None, ("; ".join(errors) or "没有可用的检索源"), errors


# ---------------------------------------------------------------------------
# 从检索结果中提取答案（仅作参考）
# ---------------------------------------------------------------------------
_ANS_LETTER_RE = re.compile(r"(?:正确|参考)?答案\s*(?:是|为|[:：])?\s*[（(]?\s*([A-Da-d])(?![A-Za-z])")
_PICK_LETTER_RE = re.compile(r"(?:应)?选\s*([A-Da-d])(?![A-Za-z])")
_ANS_JUDGE_RE = re.compile(r"(?:参考)?答案\s*(?:是|为|[:：])?\s*(正确|错误|对|错)")
_JUDGE_WORDS = {"正确", "错误", "对", "错"}


def _result_text(r: dict) -> str:
    return f"{r.get('title', '')} {r.get('snippet', '')}"


def infer_from_results(results: list[dict], options: dict[str, str]) -> dict | None:
    """从搜索结果中提取答案，返回 {letter, text, confidence, url} 或 None。

    优先采用明确出现的“答案：B / 选 B / 正确答案：正确”等表述；没有明确字母时，
    才会用选项文本在摘要中出现的频次做低置信度推断（判断题不做文本频次推断）。
    """
    if not results or not options:
        return None
    opts = {str(k).upper(): str(v) for k, v in options.items() if str(v).strip()}
    votes: dict[str, int] = {}
    evidence_url: dict[str, str] = {}

    for r in results:
        text = _result_text(r)
        found = None
        for m in _ANS_LETTER_RE.finditer(text):
            letter = m.group(1).upper()
            if letter in opts:
                found = letter
                break
        if found is None:
            for m in _PICK_LETTER_RE.finditer(text):
                letter = m.group(1).upper()
                if letter in opts:
                    found = letter
                    break
        if found is None:
            m = _ANS_JUDGE_RE.search(text)
            if m:
                word = "正确" if m.group(1) in ("正确", "对") else "错误"
                for k, v in opts.items():
                    if v.strip() == word:
                        found = k
                        break
        if found:
            votes[found] = votes.get(found, 0) + 1
            evidence_url.setdefault(found, r.get("url") or "")

    if votes:
        ranked = sorted(votes.items(), key=lambda kv: kv[1], reverse=True)
        top_letter, top_votes = ranked[0]
        second_votes = ranked[1][1] if len(ranked) > 1 else 0
        if top_votes >= 1 and top_votes > second_votes:
            return {
                "letter": top_letter,
                "text": opts[top_letter],
                "confidence": 0.65 if top_votes >= 2 else 0.4,
                "url": evidence_url.get(top_letter, ""),
                "basis": "网页摘要中的明确答案表述",
            }

    # 低置信度兜底：非判断题，选项文本在摘要中出现的次数唯一最多
    all_opts_judge = {v.strip() for v in opts.values()} <= _JUDGE_WORDS
    if all_opts_judge or len(opts) < 3:
        return None
    counts: dict[str, int] = {}
    for k, v in opts.items():
        vn = re.sub(r"[\s，,。.、；;：:（）()“”\"'？?！!]", "", v)
        if len(vn) < 3:
            continue
        c = sum(1 for r in results if vn in re.sub(r"[\s，,。.、；;：:（）()“”\"'？?！!]", "", _result_text(r)))
        if c:
            counts[k] = c
    if counts:
        ranked = sorted(counts.items(), key=lambda kv: kv[1], reverse=True)
        top_letter, top_count = ranked[0]
        second = ranked[1][1] if len(ranked) > 1 else 0
        if top_count >= 2 and top_count > second:
            return {
                "letter": top_letter,
                "text": opts[top_letter],
                "confidence": 0.3,
                "url": "",
                "basis": "多个网页摘要提到该选项文本（低置信度）",
            }
    return None


# ---------------------------------------------------------------------------
# 可选：OpenAI 兼容大模型接口
# ---------------------------------------------------------------------------
def ai_api_key(cfg: dict) -> str:
    ai = (cfg.get("online") or {}).get("ai") or {}
    env_name = str(ai.get("api_key_env") or "QUIZ_AI_API_KEY")
    return (os.environ.get(env_name) or str(ai.get("api_key") or "")).strip()


def ai_answer(question: str, options: dict[str, str], cfg: dict) -> dict:
    """调用 OpenAI 兼容的 Chat Completions 接口作答。

    返回 {"ok": True, "letter": ..., "answer_text": ..., "confidence": ..., "brief": ..., "model": ...}
    或 {"ok": False, "error": ...}（未配置 Key 时带 skipped=True）。
    """
    oc = cfg.get("online") or {}
    ai = oc.get("ai") or {}
    if not ai.get("enabled", True):
        return {"ok": False, "skipped": True, "error": "AI 接口已在配置中关闭"}
    key = ai_api_key(cfg)
    if not key:
        return {"ok": False, "skipped": True, "error": "未配置 API Key（环境变量 QUIZ_AI_API_KEY 或 config.online.ai.api_key）"}
    opts = {str(k).upper(): str(v) for k, v in (options or {}).items() if str(v).strip()}
    if not question or len(opts) < 2:
        return {"ok": False, "error": "题干或选项不足，无法调用 AI 接口"}

    base = str(ai.get("base_url") or "https://api.deepseek.com/v1").rstrip("/")
    url = base if base.endswith("/chat/completions") else base + "/chat/completions"
    model = str(ai.get("model") or "deepseek-chat")
    timeout = int(ai.get("timeout") or oc.get("timeout") or 30)
    option_text = "\n".join(f"{k}. {v}" for k, v in sorted(opts.items()))
    system_prompt = (
        "你是中国机动车驾驶人科目一（道路交通安全法律、法规和相关知识）考试助手。"
        "请根据题目和选项独立判断正确答案。只返回一个 JSON 对象，不要输出 Markdown 代码块或任何解释文字，格式："
        '{"answer":"选项字母如A","answer_text":"对应选项原文","confidence":0到1的小数,"brief":"不超过50字的判断依据"}'
        "。若题目含图片而文字信息不足以唯一确定，请把 confidence 设为 0.3 以下。"
    )
    user_prompt = f"题目：{question}\n选项：\n{option_text}\n请给出答案 JSON。"
    payload = {
        "model": model,
        "messages": [
            {"role": "system", "content": system_prompt},
            {"role": "user", "content": user_prompt},
        ],
        "temperature": ai.get("temperature", 0),
        "stream": False,
    }
    try:
        data = _http_post_json(url, payload, timeout=timeout, headers={"Authorization": f"Bearer {key}"})
    except urllib.error.HTTPError as exc:
        body = ""
        try:
            body = exc.read().decode("utf-8", "replace")[:300]
        except Exception:
            pass
        return {"ok": False, "error": f"AI 接口 HTTP {exc.code}：{body or exc.reason}"}
    except Exception as exc:
        return {"ok": False, "error": f"AI 接口调用失败：{exc}"}

    try:
        content = data["choices"][0]["message"]["content"]
    except Exception:
        return {"ok": False, "error": "AI 接口返回格式不符合 OpenAI Chat Completions 规范"}
    if not isinstance(content, str):
        return {"ok": False, "error": "AI 返回内容为空"}

    payload_text = content.strip()
    payload_text = re.sub(r"^```(?:json)?\s*|\s*```$", "", payload_text, flags=re.I | re.S)
    m = re.search(r"\{.*\}", payload_text, re.S)
    obj = None
    if m:
        try:
            obj = json.loads(m.group(0))
        except Exception:
            obj = None
    if not isinstance(obj, dict):
        return {"ok": False, "error": "AI 返回内容不是合法 JSON", "raw": content[:200]}

    letter = None
    raw_ans = str(obj.get("answer") or "").strip().upper()
    m2 = re.fullmatch(r"([A-D])(?:[\.、:：\s].*)?", raw_ans)
    if m2 and m2.group(1) in opts:
        letter = m2.group(1)
    if letter is None:
        # 允许模型只返回选项原文，按文本匹配回字母
        raw_text = re.sub(r"\s+", "", str(obj.get("answer_text") or raw_ans))
        for k, v in opts.items():
            if raw_text and (raw_text == re.sub(r"\s+", "", v) or raw_text in re.sub(r"\s+", "", v)):
                letter = k
                break
    if letter is None:
        return {"ok": False, "error": f"AI 返回的答案无法对应选项：{raw_ans[:30]}", "raw": content[:200]}

    try:
        conf = float(obj.get("confidence", 0.7))
    except Exception:
        conf = 0.7
    conf = max(0.0, min(1.0, conf))
    return {
        "ok": True,
        "letter": letter,
        "answer_text": opts[letter],
        "confidence": round(conf, 3),
        "brief": str(obj.get("brief") or "")[:200],
        "model": model,
        "provider": "ai",
    }


# ---------------------------------------------------------------------------
# 对外统一入口
# ---------------------------------------------------------------------------
def build_query(question: str, options: dict[str, str] | None = None) -> str:
    q = _WS_RE.sub(" ", (question or "").strip()).strip("？?。. ")
    if not q:
        return ""
    vals = {str(v).strip() for v in (options or {}).values()}
    if vals <= _JUDGE_WORDS and vals:
        return f"{q} 对还是错 正确答案"
    return f"{q} 科目一 正确答案"


def lookup_online(question: str, options: dict[str, str], cfg: dict | None = None,
                  use_ai: bool = True, use_web: bool = True) -> dict:
    """题库未命中时的联网查询入口。

    返回统一结构：
      ok: 是否拿到了检索结果或 AI 答案
      provider: "ai" / "bing" / "duckduckgo" / "searxng" / None
      ai: AI 调用摘要（含 error / skipped）
      results: 网页检索结果列表
      suggested_letter / suggested_text / confidence / basis / source: 建议答案（仅供参考）
      error: 失败原因
    """
    cfg = cfg or load_config()
    oc = cfg.get("online") or {}
    out = {
        "ok": False,
        "enabled": bool(oc.get("enabled", True)),
        "query": question or "",
        "provider": None,
        "ai": None,
        "results": [],
        "suggested_letter": None,
        "suggested_text": "",
        "confidence": 0.0,
        "basis": None,
        "source": None,
        "error": None,
        "errors": [],
    }
    if not out["enabled"]:
        out["error"] = "联网检索已关闭（config.online.enabled=false）"
        return out
    if not (question or "").strip():
        out["error"] = "没有可检索的题干"
        return out

    # 1) 配置了 AI Key 时优先用大模型作答
    if use_ai:
        ai = ai_answer(question, options, cfg)
        out["ai"] = {
            "ok": bool(ai.get("ok")),
            "skipped": bool(ai.get("skipped")),
            "error": ai.get("error") if not ai.get("ok") else None,
            "model": ai.get("model") if ai.get("ok") else None,
            "brief": ai.get("brief") if ai.get("ok") else None,
        }
        if ai.get("ok"):
            out.update({
                "ok": True, "provider": "ai",
                "suggested_letter": ai["letter"],
                "suggested_text": ai["answer_text"],
                "confidence": ai["confidence"],
                "basis": "AI 作答（" + str(ai.get("model") or "model") + "）",
                "source": "ai",
            })
            if not oc.get("also_web", False):
                return out

    # 2) 网页检索
    if use_web:
        query = build_query(question, options)
        out["query"] = query
        results, provider, err, errors = web_search(query, cfg)
        out["results"] = results
        out["errors"] = errors
        if provider:
            out["provider"] = out["provider"] or provider
        if results:
            out["ok"] = True
            sug = infer_from_results(results, options)
            if sug and not out["suggested_letter"]:
                out.update({
                    "suggested_letter": sug["letter"],
                    "suggested_text": sug["text"],
                    "confidence": sug["confidence"],
                    "basis": sug["basis"],
                    "source": sug["url"],
                })
        elif err and not out["ok"]:
            out["error"] = f"联网检索失败：{err}"

    if not out["ok"] and not out["error"]:
        out["error"] = "联网检索没有返回可用结果"
    return out


def summarize_online(online: dict | None, max_results: int = 3) -> dict:
    """裁剪成适合写入记录/界面展示的摘要。"""
    if not online:
        return {}
    ai = online.get("ai") or None
    return {
        "ok": bool(online.get("ok")),
        "enabled": bool(online.get("enabled", True)),
        "provider": online.get("provider"),
        "query": online.get("query"),
        "suggested_letter": online.get("suggested_letter"),
        "suggested_text": online.get("suggested_text") or "",
        "confidence": online.get("confidence") or 0,
        "basis": online.get("basis"),
        "source": online.get("source"),
        "error": online.get("error"),
        "ai": (
            {
                "ok": ai.get("ok"), "skipped": ai.get("skipped"),
                "error": ai.get("error"), "model": ai.get("model"),
                "brief": ai.get("brief"),
            }
            if isinstance(ai, dict) else None
        ),
        "results": [
            {"title": r.get("title", ""), "snippet": r.get("snippet", ""), "url": r.get("url", "")}
            for r in (online.get("results") or [])[:max_results]
        ],
    }
