"""视频+音频合并（可选，依赖系统 ffmpeg）。

B 站等 DASH 流的视频轨与音频轨是分开的；只下视频轨会得到无声视频。
本模块在系统装有 ffmpeg 时把二者无损封装为一个 mp4；没有 ffmpeg 时
静默跳过（保留视频轨，不影响下载成功）。
"""

from __future__ import annotations

import os
import shutil
import subprocess


def ffmpeg_available() -> bool:
    return bool(shutil.which("ffmpeg"))


def mux_audio(session, video_path: str, audio_url: str,
              headers: dict | None = None) -> bool:
    """下载音频轨并与视频轨合并，成功返回 True（原地替换 video_path）。"""
    if not audio_url or not os.path.exists(video_path) or not ffmpeg_available():
        return False
    audio_path = video_path + ".audio.part"
    out_path = video_path + ".mux.mp4"
    try:
        size = 0
        with open(audio_path, "wb") as f:
            for chunk, _total in session.iter_content(
                    audio_url, headers=headers or {}, chunk_size=65536):
                if chunk:
                    f.write(chunk)
                    size += len(chunk)
        if size <= 0:
            return False
        cmd = [
            "ffmpeg", "-y", "-loglevel", "error",
            "-i", video_path, "-i", audio_path,
            "-c", "copy", "-shortest", "-movflags", "+faststart",
            out_path,
        ]
        proc = subprocess.run(cmd, timeout=600, capture_output=True)
        if proc.returncode != 0 or not os.path.exists(out_path) \
                or os.path.getsize(out_path) <= 0:
            return False
        os.replace(out_path, video_path)
        return True
    except Exception:
        return False
    finally:
        for p in (audio_path, out_path):
            try:
                if os.path.exists(p):
                    os.remove(p)
            except OSError:
                pass
