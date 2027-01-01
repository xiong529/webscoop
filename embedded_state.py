"""从 HTML 内嵌脚本中提取结构化数据（SSR/水合状态/内联 JSON）。

短视频平台大量数据并不在渲染后的 DOM，而在页面源码里：

- 抖音分享页：`window._ROUTER_DATA`（完整 videoInfoRes，含无水印 play_addr）
- 抖音首页：`<script id="RENDER_DATA" type="application/json">`（URL 编码 JSON）
- 小红书：`window.__INITIAL_STATE__`（noteDetailMap / imageList / video）
- 快手：`window.__APOLLO_STATE__` / `window.__INITIAL_STATE__`
- B 站：`window.__playinfo__`（DASH/durl 直链）+ `window.__INITIAL_STATE__`

本模块不依赖第三方库：定位赋值语句 → 花括号平衡扫描 → 清洗 JS 字面量
（undefined / new Set / new Map / 尾逗号）→ json.loads。解析失败静默跳过，
调用方拿到的是「可能为空的 dict/list 列表」。
"""

from __future__ import annotations

import json
import re
from urllib.parse import unquote

# 赋值型内嵌状态：window.XXX = {...}
_ASSIGN_MARKERS = (
    "window._ROUTER_DATA",
    "window.__INITIAL_STATE__",
    "window.__PRELOADED_STATE__",
    "window.__APOLLO_STATE__",
    "window.INIT_STATE",
    "window.__NUXT__",
    "window._SSR_HYDRATED_DATA",
    "window.__playinfo__",
    "window.__PLAYINFO__",
    "window.__INITIAL_DATA__",
    "window.__DATA__",
    "window.__STORE__",
    "window.pageData",
    "window.__NEXT_DATA__",
)

# <script> JSON 容器：id/type 特征
_JSON_SCRIPT_RE = re.compile(
    r"<script\b[^>]*\b(?:type=[\"']application/(?:ld\+)?json[\"']|"
    r"id=[\"'](?:RENDER_DATA|__NEXT_DATA__|__NUXT_DATA__|[\w-]*JSON[\w-]*)[\"'])"
    r"[^>]*>(.*?)</script>",
    re.IGNORECASE | re.DOTALL,
)
_SCRIPT_TAG_RE = re.compile(r"<script\b[^>]*>(.*?)</script>", re.IGNORECASE | re.DOTALL)

_MAX_BLOB = 6_000_000  # 单个内嵌 JSON 上限（字节），防超大页面拖死解析


def _find_balanced(text: str, open_pos: int) -> str | None:
    """从 open_pos 处的 { 或 [ 开始，做字符串感知的括号配对，返回完整片段。"""
    if open_pos < 0 or open_pos >= len(text) or text[open_pos] not in "{[":
        return None
    stack = []
    quote = ""
    escaped = False
    end = min(len(text), open_pos + _MAX_BLOB)
    for i in range(open_pos, end):
        ch = text[i]
        if quote:
            if escaped:
                escaped = False
            elif ch == "\\":
                escaped = True
            elif ch == quote:
                quote = ""
            continue
        if ch in ('"', "'"):
            quote = ch
        elif ch in "{[":
            stack.append(ch)
        elif ch in "}]":
            if not stack:
                return None
            opener = stack.pop()
            if (opener == "{" and ch != "}") or (opener == "[" and ch != "]"):
                return None
            if not stack:
                return text[open_pos:i + 1]
    return None


def _sanitize_js(obj_text: str) -> str:
    """把常见 JS 字面量清洗成合法 JSON。"""
    s = obj_text
    # new Set([...]) / new Map([...]) -> [...]
    for _ in range(3):
        ns = re.sub(r"new\s+(?:Set|Map|WeakSet|WeakMap)\s*\(\s*(\[.*?\])\s*\)",
                    r"\1", s, flags=re.DOTALL)
        if ns == s:
            break
        s = ns
    # 常量
    s = re.sub(r"(?<![\w\"'])undefined(?![\w\"'])", "null", s)
    s = re.sub(r"(?<![\w\"'])(?:NaN|Infinity|-Infinity)(?![\w\"'])", "null", s)
    # 尾逗号
    s = re.sub(r",\s*([}\]])", r"\1", s)
    # 单引号字符串（简单形态，引号内部无单引号）
    if "'" in s and '"' not in s:
        s = re.sub(r"'([^'\\]*(?:\\.[^'\\]*)*)'", lambda m: json.dumps(m.group(1)), s)
    return s


def _loads_js(obj_text: str):
    try:
        return json.loads(obj_text)
    except Exception:
        pass
    try:
        return json.loads(_sanitize_js(obj_text))
    except Exception:
        return None


def _parse_from_marker(html: str, marker: str) -> list:
    out = []
    start = 0
    while True:
        pos = html.find(marker, start)
        if pos < 0:
            break
        start = pos + len(marker)
        tail = html[start:start + 40]
        # 要求是赋值（= 或 :）而不是别的引用
        m = re.match(r"\s*(?:=|:)\s*", tail)
        if not m:
            continue
        val_pos = start + m.end()
        if html[val_pos:val_pos + 11] == "JSON.parse(":
            # window.X = JSON.parse("...")
            q = html.find("(", val_pos) + 1
            frag = _find_balanced_string(html, q)
            if frag:
                try:
                    parsed = json.loads(frag)
                    if isinstance(parsed, (dict, list)):
                        out.append(parsed)
                except Exception:
                    pass
            continue
        brace = html.find("{", val_pos)
        arr = html.find("[", val_pos)
        cands = [p for p in (brace, arr) if p >= 0]
        if not cands:
            continue
        p = min(cands)
        if p - val_pos > 8:
            continue
        frag = _find_balanced(html, p)
        if not frag:
            continue
        parsed = _loads_js(frag)
        if isinstance(parsed, (dict, list)):
            out.append(parsed)
    return out


def _find_balanced_string(text: str, quote_pos: int) -> str | None:
    if quote_pos >= len(text) or text[quote_pos] not in ('"', "'"):
        return None
    quote = text[quote_pos]
    escaped = False
    for i in range(quote_pos + 1, min(len(text), quote_pos + _MAX_BLOB)):
        ch = text[i]
        if escaped:
            escaped = False
        elif ch == "\\":
            escaped = True
        elif ch == quote:
            inner = text[quote_pos + 1:i]
            try:
                return json.loads('"' + inner.replace('"', '\\"') + '"')
            except Exception:
                return inner
    return None


def extract_embedded_json(html: str) -> list:
    """提取页面内嵌的全部结构化 JSON（dict/list），按出现顺序返回。

    覆盖：window._ROUTER_DATA / __INITIAL_STATE__ / __APOLLO_STATE__ /
    __playinfo__ / __NEXT_DATA__ 等赋值；application/ld+json；
    <script id="RENDER_DATA">（URL 编码 JSON，抖音）。
    """
    if not html:
        return []
    found: list = []

    # 1) <script> JSON 容器
    for m in _JSON_SCRIPT_RE.finditer(html):
        body = (m.group(1) or "").strip()
        if not body:
            continue
        if body.startswith("%7B") or body.startswith("%5B") or "%22" in body[:200]:
            try:
                body = unquote(body)
            except Exception:
                continue
        parsed = _loads_js(body)
        if isinstance(parsed, (dict, list)):
            found.append(parsed)

    # 2) 赋值型内嵌状态
    for marker in _ASSIGN_MARKERS:
        if marker in html:
            found.extend(_parse_from_marker(html, marker))

    # 3) <script>window.X = {...}</script> 中未被 marker 列表覆盖的通用 SSR 状态：
    #    只扫描含典型平台字段的脚本，避免把普通业务脚本误当 JSON
    if not found:
        hints = ("imageList", "aweme", "noteDetail", "playUrl", "photoUrl",
                 "videoInfoRes", "dash", "aweme_list", "noteCard")
        for m in _SCRIPT_TAG_RE.finditer(html):
            script = m.group(1) or ""
            if len(script) < 64 or len(script) > _MAX_BLOB:
                continue
            if not any(h in script for h in hints):
                continue
            brace = script.find("{")
            if brace < 0 or script.find("=") > brace:
                continue
            frag = _find_balanced(script, brace)
            if not frag:
                continue
            parsed = _loads_js(frag)
            if isinstance(parsed, (dict, list)):
                found.append(parsed)
    return found


def extract_embedded_json_flat(html: str) -> list:
    """兼容别名：返回与 extract_embedded_json 相同的列表。"""
    return extract_embedded_json(html)
