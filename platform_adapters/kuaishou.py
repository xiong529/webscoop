"""快手适配器（kuaishou.com / gifshow.com）——实验性适配器。

页面空壳，数据走 ``/graphql`` 接口（浏览器内签名）。响应结构通常为
``data.data.allData[*].feed    ->  video.photo（含 photoUrl /
mainMvUrls）`` 或 ``vision/videoInfo`` 类详情结构，形态不固定，
所以 `extract` 做宽松搜索：找含 ``photoUrl`` / ``mainMvUrls`` 且带
``id`` 的节点。快手接口与页面结构改动频繁，命中率不做保证。
"""

from __future__ import annotations

import re

from platform_adapters import PlatformAdapter


class KuaishouAdapter(PlatformAdapter):
    name = "kuaishou"
    hosts = ("kuaishou.com", "gifshow.com")
    path_regex = (r"^/(short-video|live|photo|profile)/",)
    # graphql 是统一数据口；另含 PC 分享页 /rest/wd/photo 详情接口
    api_filters = ("/graphql?", "/graphql", "/rest/wd/photo", "/rest/wd/webFeed")
    scroll_max = 4

    def static_targets(self, page_url: str) -> list[str]:
        """快手短链/详情页 -> PC 短链入口（移动 UA 会 302 到 m.gifshow.com
        服务端渲染页，内嵌 window.INIT_STATE 含 mainMvUrls 直链）。"""
        m = re.search(r"/(?:short-video|photo)/([0-9A-Za-z_-]+)", page_url or "")
        if not m:
            m = re.search(r"[?&](?:photoId|videoId)=([0-9A-Za-z_-]+)", page_url or "")
        if not m:
            return []
        pid = m.group(1)
        return [f"https://www.kuaishou.com/short-video/{pid}"]

    def _photo_resources(self, photo: dict, _depth: int = 0) -> list[dict]:
        if _depth > 3:
            return []
        out = []
        # 主视频：mainMvUrls 是 [{url,...}]（新版可能直接是字符串列表），
        # photoUrl 是低清直链
        mv = photo.get("mainMvUrls") or []
        urls = [u.get("url") if isinstance(u, dict) else u for u in mv]
        urls = [u for u in urls if isinstance(u, str) and u.startswith("http")]
        if not urls and isinstance(photo.get("photoUrl"), str) \
                and photo["photoUrl"].startswith("http"):
            urls = [photo["photoUrl"]]
        # 有时主视频藏在 photo 子节点 / shareInfo 里
        for sub_key in ("photo", "shareInfo"):
            sub = photo.get(sub_key)
            if isinstance(sub, dict) and sub is not photo:
                for it in self._photo_resources(sub, _depth + 1):
                    if it.get("kind") == "video":
                        out.append(it)
        pic = photo.get("coverUrl") or photo.get("poster") \
            or ((photo.get("coverUrls") or [None])[0] if isinstance(photo.get("coverUrls"), list) else None)
        if urls:
            name = (photo.get("caption") or photo.get("photoId") or "kuaishou")
            vid = photo.get("photoId") or photo.get("id") or ""
            out.append({
                "url": urls[0],
                "kind": "video",
                "name": str(name)[:60],
                "ext": "mp4",
                "page": urls[0],
                "preview": pic if isinstance(pic, str) else "",
                "width": 0, "height": 0,
                "alt_url": f"https://www.kuaishou.com/short-video/{vid}" if vid else "",
            })
        # 图集
        for img in (photo.get("images") or []):
            u = img.get("url") if isinstance(img, dict) else None
            if isinstance(u, str) and u.startswith("http"):
                out.append({
                    "url": u, "kind": "image", "name": str(
                        photo.get("caption") or "kuaishou-img")[:60],
                    "ext": "jpg", "page": u, "preview": u,
                    "width": 0, "height": 0, "alt_url": "",
                })
        return out

    def extract(self, apis: list[dict], limit: int = 300) -> list[dict]:
        results: list[dict] = []
        seen: set[str] = set()
        acks: list[dict] = []

        def walk(o):
            if isinstance(o, dict):
                if (("id" in o or "photoId" in o)
                        and ("mainMvUrls" in o or "photoUrl" in o)) \
                        or ("photoId" in o and "caption" in o
                            and ("coverUrl" in o or "images" in o)):
                    acks.append(o)
                    return
                for v in o.values():
                    walk(v)
            elif isinstance(o, list):
                for v in o:
                    walk(v)

        for ap in apis:
            walk(ap)
        for ph in acks:
            for it in self._photo_resources(ph):
                key = it["url"].split("?")[0]
                if key in seen:
                    continue
                seen.add(key)
                results.append(it)
                if len(results) >= limit:
                    return results
        return results
