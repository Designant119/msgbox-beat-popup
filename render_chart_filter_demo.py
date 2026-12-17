# -*- coding: utf-8 -*-
"""渲染《ハテ》谱面滤镜演示视频：官方曲绘做底图 + 完整谱面时间轴 + hate_music.wav。

用法：
    python render_chart_filter_demo.py --out "ハテ谱面滤镜_曲绘演示.mp4"
注意：底图是ハテ 曲绘（assets/hate/曲绘.png 合成的黑底图），不是游戏谱面原片；滤镜链/关键帧/贴图全部来自原版资源真值。
"""
import argparse
import os
import subprocess
import sys
import time

import numpy as np
from PIL import Image, ImageOps

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
from hate_truth.chart_gl import ChartGLRenderer  # noqa: E402
import hate_truth.chart_timeline as TL  # noqa: E402


def fit_cover(path, w, h):
    im = Image.open(path).convert("RGB")
    im = ImageOps.fit(im, (w, h), method=Image.LANCZOS)
    return np.ascontiguousarray(np.asarray(im, dtype=np.uint8))


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--image", default=os.path.join(HERE, "artwork", "hate_illustration.png"))
    ap.add_argument("--audio", default=os.path.join(HERE, "hate_music.wav"))
    ap.add_argument("--out", default=os.path.join(HERE, "ハテ谱面滤镜_曲绘演示.mp4"))
    ap.add_argument("--width", type=int, default=1280)
    ap.add_argument("--height", type=int, default=720)
    ap.add_argument("--fps", type=int, default=30)
    ap.add_argument("--crf", type=int, default=20)
    ap.add_argument("--duration", type=float, default=0.0)
    ap.add_argument("--start", type=float, default=0.0)
    ap.add_argument("--end", type=float, default=0.0)
    ap.add_argument("--preset", default="medium")
    args = ap.parse_args()

    # 音频总长（取滤镜末帧之后一点，和原曲一致）
    probe = subprocess.run(
        ["ffprobe", "-v", "error", "-show_entries", "format=duration",
         "-of", "default=nw=1:nk=1", args.audio],
        capture_output=True, text=True, check=True)
    audio_dur = float(probe.stdout.strip())
    t0 = max(0.0, args.start)
    t1 = args.end if args.end > t0 else audio_dur
    if args.duration > 0:
        t1 = min(t1, t0 + args.duration)
    dur = t1 - t0
    nframes = max(1, int(round(dur * args.fps)))

    base = fit_cover(args.image, args.width, args.height)
    r = ChartGLRenderer(args.width, args.height, False)

    cmd = [
        "ffmpeg", "-loglevel", "error", "-y",
        "-f", "rawvideo", "-pix_fmt", "rgb24",
        "-s", f"{args.width}x{args.height}", "-r", str(args.fps), "-i", "-",
        "-ss", f"{t0:.6f}", "-t", f"{dur:.6f}", "-i", args.audio,
        "-map", "0:v:0", "-map", "1:a:0",
        "-c:v", "libx264", "-preset", args.preset, "-crf", str(args.crf),
        "-pix_fmt", "yuv420p", "-profile:v", "high", "-level", "4.1",
        "-c:a", "aac", "-b:a", "192k",
        "-movflags", "+faststart", "-shortest", args.out,
    ]
    proc = subprocess.Popen(cmd, stdin=subprocess.PIPE)
    t_start = time.time()
    for i in range(nframes):
        t = t0 + i / args.fps
        frame = r.render_rgb_topdown(base, t)
        proc.stdin.write(frame.tobytes())
        if (i + 1) % 300 == 0:
            el = time.time() - t_start
            print(f"  渲染 {i+1}/{nframes} 帧，{el:.1f}s", flush=True)
    proc.stdin.close()
    rc = proc.wait()
    r.close()
    if rc != 0:
        raise SystemExit(f"ffmpeg 退出码 {rc}")
    print(f"完成：{args.out}（{nframes} 帧，{dur:.2f}s，耗时 {time.time()-t_start:.1f}s）")


if __name__ == "__main__":
    main()
