"""平台静态兜底抓取（不依赖浏览器）。

有些平台的数据接口需要 JS 签名（a_bogus / x-s），但同一内容的**移动分享页**
是服务端渲染的，源码里直接内嵌完整数据：

- 抖音：`v.douyin.com/xxx` 302 -> `iesdouyin.com/share/video/{id}/`，
  页面 `window._ROUTER_DATA` 含 videoInfoRes（无水印直链、图集、封面）。
  反爬细节（参考 douyin-kit 等开源实现）：首次请求只下发 ttwid Cookie 并
  返回空壳页，需在**同一会话**带 Cookie 重试一次才拿得到真数据。

本模块只做「按适配器的 static_targets 发请求 + 提取内嵌数据」，解析仍由
platform_adapters 的适配器完成。
"""

from __future__ import annotations

MOBILE_UA = (
    "Mozilla/5.0 (iPhone; CPU iPhone OS 17_0 like Mac OS X) "
    "AppleWebKit/605.1.15 (KHTML, like Gecko) Version/17.0 "
    "Mobile/15E148 Safari/604.1"
)


def _fetch_html(session, url: str, ua: str | None) -> tuple[str, str]:
    """GET 页面文本，返回 (html, final_url)；失败返回 ("", url)。"""
    headers = {"User-Agent": ua} if ua else None
    try:
        resp = session.get(url, headers=headers)
    except TypeError:
        # 兼容仅接受 url 的简化 session（测试替身）
        try:
            resp = session.get(url)
        except Exception:
            return "", url
    except Exception:
        return "", url
    status = getattr(resp, "status_code", 200)
    if status >= 400:
        return "", getattr(resp, "url", url) or url
    text = getattr(resp, "text", "") or ""
    if not text:
        try:
            text = (getattr(resp, "content", b"") or b"").decode("utf-8", "replace")
        except Exception:
            text = ""
    return text, getattr(resp, "url", url) or url


def fetch_static_share(session, adapter, page_url: str):
    """尝试适配器的静态分享页入口。

    返回 (html, final_url, items)。无候选/失败返回 ("", page_url, [])。
    """
    if adapter is None or not hasattr(adapter, "static_targets"):
        return "", page_url, []
    try:
        targets = adapter.static_targets(page_url) or []
    except Exception:
        targets = []
    for target in targets:
        # 两段式请求：第一次拿 ttwid（空壳），同会话带 Cookie 重试拿真数据
        for _attempt in range(2):
            html, final = _fetch_html(session, target, MOBILE_UA)
            if not html:
                break
            try:
                items = adapter.extract_from_html(html, final)
            except Exception:
                items = []
            if items:
                return html, final, items
    return "", page_url, []


_BILI_UA = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
    "AppleWebKit/537.36 (KHTML, like Gecko) "
    "Chrome/131.0.0.0 Safari/537.36"
)


def _bilibili_api_items(session, url: str):
    """B 站静态 API 链（view + playurl），不依赖浏览器。

    先向 /x/frontend/finger/spi 取 buvid3/buvid4 作为 Cookie（降低 412
    风控概率），再查视频元信息拿到 cid，最后取 playurl（DASH 视频+音频）。
    返回 (blobs, html)；失败返回 ([], "")。
    """
    import json
    import re
    try:
        resp = session.get(url)
        final = getattr(resp, "url", "") or url
    except Exception:
        final = url
    m = re.search(r"BV[0-9A-Za-z]{10}", final) or re.search(r"BV[0-9A-Za-z]{10}", url)
    if not m:
        return [], ""
    bvid = m.group(0)
    headers = {
        "User-Agent": _BILI_UA,
        "Referer": "https://www.bilibili.com/",
        "Origin": "https://www.bilibili.com",
        "Accept": "application/json, text/plain, */*",
        "Accept-Language": "zh-CN,zh;q=0.9,en;q=0.8",
    }
    # buvid3/buvid4（finger/spi 无需登录）
    try:
        fr = session.get("https://api.bilibili.com/x/frontend/finger/spi",
                         headers=headers)
        fj = json.loads(getattr(fr, "text", "") or "{}")
        if isinstance(fj, dict) and fj.get("code") == 0:
            fd = fj.get("data") or {}
            b3, b4 = fd.get("b_3"), fd.get("b_4")
            if b3:
                headers["Cookie"] = f"buvid3={b3}" + (f"; buvid4={b4}" if b4 else "")
    except Exception:
        pass
    blobs = []
    try:
        vr = session.get(
            f"https://api.bilibili.com/x/web-interface/view?bvid={bvid}",
            headers=headers)
        vj = json.loads(getattr(vr, "text", "") or "{}")
    except Exception:
        return [], ""
    if not isinstance(vj, dict) or vj.get("code") != 0:
        return [], ""
    blobs.append(vj)
    vd = vj.get("data") or {}
    cid = vd.get("cid")
    if not cid:
        pages = vd.get("pages") or []
        if pages and isinstance(pages[0], dict):
            cid = pages[0].get("cid")
    if cid:
        try:
            pr = session.get(
                "https://api.bilibili.com/x/player/playurl"
                f"?bvid={bvid}&cid={cid}&qn=80&fnval=4048&fourk=1",
                headers=headers)
            pj = json.loads(getattr(pr, "text", "") or "{}")
            if isinstance(pj, dict) and pj.get("code") == 0:
                blobs.append(pj)
        except Exception:
            pass
    return blobs, "<html></html>"


def static_platform_items(session, adapter, page_url: str):
    """平台页静态提取：原页内嵌状态 -> 移动分享页 / 平台静态 API。

    返回 (html, final_url, items)。全失败返回 ("", page_url, [])。
    """
    if adapter is None:
        return "", page_url, []
    from embedded_state import extract_embedded_json
    html, final = _fetch_html(session, page_url, None)
    if html:
        try:
            blobs = extract_embedded_json(html)
            items = adapter.extract(blobs) if blobs else []
        except Exception:
            items = []
        if items:
            return html, final, items
    # B 站：静态 API（view + playurl），页面 412/无 __playinfo__ 时兜底
    if getattr(adapter, "name", "") == "bilibili":
        blobs, api_html = _bilibili_api_items(session, page_url)
        if blobs:
            try:
                items = adapter.extract(blobs)
            except Exception:
                items = []
            if items:
                return api_html or "<html></html>", final, items
    return fetch_static_share(session, adapter, page_url)


def resolve_short_url(session, url: str) -> str:
    """HEAD/GET 跟随短链重定向，返回最终 URL（失败返回原 URL）。"""
    try:
        resp = session.get(url)
        return getattr(resp, "url", "") or url
    except Exception:
        return url
