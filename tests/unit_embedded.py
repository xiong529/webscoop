"""内嵌状态解析 + 静态分享页兜底单测（无网络/浏览器）。

覆盖本轮增强：
1. embedded_state 能从 _ROUTER_DATA / RENDER_DATA / __INITIAL_STATE__ /
   __playinfo__ / JSON-LD 中还原 JSON（含 undefined / new Set / 尾逗号）。
2. 抖音适配器 extract_from_html：分享页 playwm 直链自动换 play（无水印）。
3. 小红书适配器从 __INITIAL_STATE__（noteDetailMap）提取图文/视频。
4. B 站 __playinfo__ 提取 DASH 视频 + 音频轨道（audio_url）。
5. platform_static 两段式请求：首次空壳 -> 同会话重试拿到 _ROUTER_DATA。
"""
import json
import os
import sys
from urllib.parse import quote

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from embedded_state import extract_embedded_json
from platform_adapters import (BilibiliAdapter, DouyinAdapter,
                               XiaohongshuAdapter)
from platform_static import fetch_static_share

PASS = 0
FAIL = 0


def check(name, got, expected=True):
    global PASS, FAIL
    ok = got is expected if isinstance(expected, bool) else got == expected
    if ok:
        PASS += 1
        print("PASS", name)
    else:
        FAIL += 1
        print("FAIL", name, "got=", repr(got), "expected=", repr(expected))


# ---------- 1. 抖音分享页 _ROUTER_DATA ----------
router = {
    "loaderData": {
        "video_(id)/page": {
            "videoInfoRes": {
                "item_list": [{
                    "aweme_id": "7300000000000000001",
                    "desc": "分享页测试视频",
                    "video": {
                        "play_addr": {
                            "uri": "v0200fg10000abc",
                            "width": 1080, "height": 1920,
                            "url_list": [
                                "https://aweme.snssdk.com/aweme/v1/playwm/?video_id=v0200fg10000abc&ratio=720p"
                            ],
                        },
                        "cover": {"url_list": ["https://p.douyin.com/c.jpg"]},
                    },
                }]
            }
        }
    }
}
share_html = ("<html><script>window._ROUTER_DATA = "
              + json.dumps(router, ensure_ascii=False) + "</script></html>")
blobs = extract_embedded_json(share_html)
check("embedded: _ROUTER_DATA parsed", len(blobs) == 1)
du = DouyinAdapter()
items = du.extract_from_html(share_html, "https://www.iesdouyin.com/share/video/7300000000000000001/")
check("douyin html: 1 video", len(items) == 1 and items[0]["kind"] == "video")
check("douyin html: playwm -> play (no watermark)",
      "/play/" in items[0]["url"] and "/playwm/" not in items[0]["url"])
check("douyin html: stable alt_url kept",
      items[0]["alt_url"].startswith("https://www.douyin.com/aweme/v1/play/"))
check("douyin static target from detail url",
      du.static_targets("https://www.douyin.com/video/7300000000000000001") ==
      ["https://www.iesdouyin.com/share/video/7300000000000000001/"])
check("douyin static target from modal_id",
      du.static_targets("https://www.douyin.com/user/x?modal_id=7300000000000000002") ==
      ["https://www.iesdouyin.com/share/video/7300000000000000002/"])

# ---------- 2. 抖音 RENDER_DATA（URL 编码 JSON） ----------
render_data = {"app": {"videoDetail": {"aweme_id": "7300000000000000003",
                                       "desc": "renderdata",
                                       "images": [{"url_list": ["https://p.douyin.com/i.jpg"],
                                                   "width": 800, "height": 600}]}}}
rd_html = ('<script id="RENDER_DATA" type="application/json">'
           + quote(json.dumps(render_data)) + "</script>")
items = du.extract_from_html(rd_html, "https://www.douyin.com/")
check("douyin RENDER_DATA: image extracted",
      len(items) == 1 and items[0]["kind"] == "image")

# ---------- 3. 小红书 __INITIAL_STATE__（undefined / new Set） ----------
xhs_state = (
    'window.__INITIAL_STATE__={"note":{"noteDetailMap":{"n1":{"note":'
    '{"noteId":"n1","title":"小红书笔记","imageList":[{"urlDefault":'
    '"https://sns-img.xhscdn.com/a.jpg","urlOrigin":"https://sns-img.xhscdn.com/a-o.jpg"}],'
    '"video":{"media":{"stream":{"h264":[{"masterUrl":"https://sns-video.xhscdn.com/v.mp4"}]}},'
    '"cover":{"urlDefault":"https://sns-img.xhscdn.com/c.jpg"}},"tags":new Set(["x"]),'
    '"x":undefined,"n":NaN,}}}}};</script>'
)
xhs_html = "<html><script>" + xhs_state + "</script></html>"
blobs = extract_embedded_json(xhs_html)
check("embedded: __INITIAL_STATE__ with new Set/undefined parsed", len(blobs) == 1)
xhs = XiaohongshuAdapter()
items = xhs.extract_from_html(xhs_html)
kinds = sorted(i["kind"] for i in items)
check("xhs html: video+image", kinds == ["image", "video"])
img = next(i for i in items if i["kind"] == "image")
vid = next(i for i in items if i["kind"] == "video")
check("xhs html: prefers urlOrigin", img["url"].endswith("a-o.jpg"))
check("xhs html: video masterUrl", vid["url"].endswith("v.mp4"))

# ---------- 4. B 站 __playinfo__（DASH 视频 + 音频） ----------
playinfo = {"code": 0, "data": {
    "dash": {
        "video": [
            {"id": 32, "height": 480, "width": 854, "baseUrl": "https://upos/a-480.m4s"},
            {"id": 80, "height": 1080, "width": 1920, "baseUrl": "https://upos/a-1080.m4s"},
        ],
        "audio": [
            {"id": 30280, "bandwidth": 192000, "baseUrl": "https://upos/audio-lo.m4s"},
            {"id": 30216, "bandwidth": 64000, "baseUrl": "https://upos/audio-hi.m4s"},
        ],
    }
}}
bili_html = ("<script>window.__playinfo__=" + json.dumps(playinfo)
             + "</script><script>window.__INITIAL_STATE__="
             + json.dumps({"videoData": {"bvid": "BV1test", "title": "B站测试",
                                          "pic": "https://i0.hdslb.com/p.jpg"}})
             + "</script>")
bili = BilibiliAdapter()
items = bili.extract_from_html(bili_html, "https://www.bilibili.com/video/BV1test")
check("bili html: dash video picked 1080", len(items) == 1
      and "1080" in items[0]["url"] and items[0]["name"] == "B站测试")
check("bili html: audio_url attached (best bandwidth)",
      items[0].get("audio_url") == "https://upos/audio-lo.m4s")

# ---------- 5. JSON-LD VideoObject ----------
ld_html = ('<script type="application/ld+json">'
           + json.dumps({"@type": "VideoObject", "contentUrl": "https://cdn.example/v.mp4",
                         "thumbnailUrl": "https://cdn.example/t.jpg"})
           + "</script>")
from discover_common import extract_media_from_html
media = extract_media_from_html(ld_html, "https://example.com/v")
check("jsonld: contentUrl -> video_url", media["video_url"] == "https://cdn.example/v.mp4")
check("jsonld: thumbnailUrl -> image_url", media["image_url"].startswith("https://cdn.example/t.jpg"))


# ---------- 6. 两段式分享页抓取（首次空壳 -> 同会话重试） ----------
class _Resp:
    def __init__(self, text, url="https://www.iesdouyin.com/share/video/7300000000000000001/"):
        self.text = text
        self.url = url
        self.status_code = 200
        self.content = text.encode()


class _FakeSession:
    def __init__(self):
        self.calls = 0

    def get(self, url, headers=None):
        self.calls += 1
        if self.calls == 1:
            return _Resp("<html><script>window._ROUTER_DATA={}</script></html>")
        return _Resp(share_html)


sess = _FakeSession()
html, final, items = fetch_static_share(
    sess, du, "https://www.douyin.com/video/7300000000000000001")
check("static share: retried twice", sess.calls == 2)
check("static share: items extracted", len(items) == 1)

# ---------- 7. 快手移动分享页 window.INIT_STATE ----------
from platform_adapters import KuaishouAdapter
ks_state = {"photo": {"photoId": "3xtest", "caption": "快手测试",
                      "mainMvUrls": [{"url": "https://txmov2.a.kwimgs.com/v.mp4"}],
                      "coverUrls": [{"url": "https://p.a.yximgs.com/c.jpg"}]}}
ks_html = ("<html><script>window.INIT_STATE = "
           + json.dumps(ks_state, ensure_ascii=False) + ";</script></html>")
ks = KuaishouAdapter()
items = ks.extract_from_html(ks_html, "https://m.gifshow.com/fw/photo/3xtest")
check("kuaishou html: INIT_STATE video extracted",
      len(items) == 1 and items[0]["kind"] == "video"
      and items[0]["url"].endswith("v.mp4"))
check("kuaishou static target from short-video url",
      ks.static_targets("https://www.kuaishou.com/short-video/3xtest") ==
      ["https://www.kuaishou.com/short-video/3xtest"])

print(f"DONE  PASS={PASS} FAIL={FAIL}")
sys.exit(1 if FAIL else 0)
