# -*- coding: utf-8 -*-
"""《ハテ》谱面段整屏后处理链 —— OpenGL 3.3 真值实现。

链路（PostProcessingManager.AddEffect 的实际顺序）：
    背景黑幕 bgCanvas/BlackMask  →  Glitch  →  RGBShift  →  VignettePlus  →  LensDistortion  →  ESCContol
每个 pass 写 RGBA8 临时 RT（和 Unity Graphics.Blit 的 ARGB32 临时目标一致）。
五个 shader 与全部参数/关键帧见 assets/hate/chart/ 和 hate_truth/chart_timeline.py。

只负责渲染一帧；窗口/抓屏在根目录 chart_fx.py，离线演示视频在 render_chart_filter_demo.py。
"""
import os
import sys
import math

import numpy as np
import moderngl

from . import chart_timeline as TL

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = getattr(sys, "_MEIPASS", None) or os.path.dirname(HERE)
SHADER_DIR = os.path.join(ROOT, "assets", "hate", "chart")
GLITCH_TEX = os.path.join(ROOT, "assets", "hate", "glitch", "tex_Glitch4in1.png")

VERT_BLIT = "blit.vert"


def _read(name):
    with open(os.path.join(SHADER_DIR, name), "r", encoding="utf-8") as f:
        return f.read()


def _create_context():
    if sys.platform.startswith("linux"):
        return moderngl.create_standalone_context(backend="egl")
    return moderngl.create_standalone_context()


def _tex_u8(ctx, w, h, filt=moderngl.LINEAR):
    t = ctx.texture((int(w), int(h)), 4, dtype="f1")
    t.filter = (filt, filt)
    t.repeat_x = False
    t.repeat_y = False
    return t


class ChartGLRenderer:
    """给定分辨率和 t（谱面秒），渲染一帧《ハテ》谱面滤镜。

    source_bgra_bottom_up=True：输入是 Windows GDI 抓屏的 BGRA、行 0 在屏幕底（正高度 DIB 的内存顺序）；
    source_bgra_bottom_up=False：输入是通行的 top-down RGB uint8（H,W,3），用于离线预览/校验。
    """

    def __init__(self, width, height, source_bgra_bottom_up=False):
        self.w = int(width)
        self.h = int(height)
        self.bgra_in = bool(source_bgra_bottom_up)
        self.ctx = _create_context()
        ctx = self.ctx

        self.vbo = ctx.buffer(np.array([-1, -1, 1, -1, -1, 1, 1, 1], dtype="f4").tobytes())

        vert = _read(VERT_BLIT)
        vert_glitch = _read("glitch.vert")
        self.progs = {}
        self.vaos = {}
        for key, vsh, fname in [
            ("mask", vert, "mask.frag"),
            ("present", vert, "present.frag"),
            ("glitch", vert_glitch, "glitch.frag"),
            ("rgb_shift", vert, "rgb_shift.frag"),
            ("vignette_noise", vert, "vignette_noise.frag"),
            ("vignette", vert, "vignette_pass0.frag"),
            ("lens", vert, "lens_distortion.frag"),
            ("esc", vert, "esc_control.frag"),
        ]:
            p = ctx.program(vertex_shader=vsh, fragment_shader=_read(fname))
            self.progs[key] = p
            self.vaos[key] = ctx.vertex_array(p, [(self.vbo, "2f", "in_pos")])
            # 固定采样器单元
            if key == "glitch":
                if "_GlitchTex" in p: p["_GlitchTex"].value = 0
                if "_MainTex" in p: p["_MainTex"].value = 1
            elif key == "vignette":
                if "_MainTex" in p: p["_MainTex"].value = 0
                if "_NoiseCol" in p: p["_NoiseCol"].value = 1
            elif "_MainTex" in p:
                p["_MainTex"].value = 0

        # 固定参数（来自 prefab 真值）
        pg = self.progs["glitch"]
        pg["_Layer1Strength"].value = TL.GLITCH["layer1Strength"]
        pg["_Layer2Strength"].value = TL.GLITCH["layer2Strength"]
        pg["_Layer3Strength"].value = TL.GLITCH["layer3Strength"]
        pg["_Layer1Speed"].value = TL.GLITCH["layer1Speed"]
        pg["_Layer2Speed"].value = TL.GLITCH["layer2Speed"]
        pg["_Layer3Speed"].value = TL.GLITCH["layer3Speed"]

        pr = self.progs["rgb_shift"]
        pr["_Deform"].value = TL.RGB_SHIFT["deform"]
        pr["_Center"].value = TL.RGB_SHIFT["center"]

        pv = self.progs["vignette"]
        pv["_Smooth"].value = TL.VIGNETTE["smoothness"]
        pv["_Center"].value = TL.VIGNETTE["center"]
        pn = self.progs["vignette_noise"]
        pn["_NoiseSaturation"].value = TL.VIGNETTE["noiseSaturation"]

        pl = self.progs["lens"]
        pl["_Center"].value = TL.LENS["center"]
        pl["_Size"].value = TL.LENS["size"] * TL.LENS["scale"]
        pl["_Aspect"].value = TL.LENS["manualAspect"]

        pe = self.progs["esc"]
        pe["_Brightness"].value = TL.COLOR_BALANCE["brightness"]
        pe["_Saturation"].value = TL.COLOR_BALANCE["saturation"]
        pe["_AverageColor"].value = TL.COLOR_BALANCE["averageColor"]

        pm = self.progs["mask"]
        pm["_SwapRGB"].value = 1 if self.bgra_in else 0
        self.progs["present"]["_SwapOut"].value = 1 if self.bgra_in else 0

        # 纹理 / FBO（全部 RGBA8，模拟 ARGB32 临时目标）
        self.tex_in = _tex_u8(ctx, self.w, self.h)
        self.tex_a = _tex_u8(ctx, self.w, self.h)
        self.tex_b = _tex_u8(ctx, self.w, self.h)
        self.tex_out = _tex_u8(ctx, self.w, self.h)
        self.fbo_a = ctx.framebuffer(color_attachments=[self.tex_a])
        self.fbo_b = ctx.framebuffer(color_attachments=[self.tex_b])
        self.fbo_out = ctx.framebuffer(color_attachments=[self.tex_out])

        self.nw = max(1, int(self.w * TL.VIGNETTE["noiseSampleRate"]))
        self.nh = max(1, int(self.h * TL.VIGNETTE["noiseSampleRate"]))
        self.tex_noise = _tex_u8(ctx, self.nw, self.nh)
        self.fbo_noise = ctx.framebuffer(color_attachments=[self.tex_noise])

        # Glitch4in1：512x512，Point 采样（Mirror 在 shader 里做）
        from PIL import Image
        im = Image.open(GLITCH_TEX).convert("RGBA")
        arr = np.asarray(im, dtype=np.uint8)
        arr = np.ascontiguousarray(arr[::-1])  # GL 纹理 v=0 在底部
        self.tex_glitch = ctx.texture((arr.shape[1], arr.shape[0]), 4, arr.tobytes(), dtype="f1")
        self.tex_glitch.filter = (moderngl.NEAREST, moderngl.NEAREST)
        self.tex_glitch.repeat_x = False
        self.tex_glitch.repeat_y = False

        ctx.disable(moderngl.DEPTH_TEST)
        ctx.disable(moderngl.BLEND)

    # ---- 输入 ----
    def write_rgb_topdown(self, rgb_u8):
        """离线：top-down RGB uint8 (H,W,3) → GL 纹理（底部行先写，RGBA）。"""
        h, w = rgb_u8.shape[:2]
        if (w, h) != (self.w, self.h):
            raise ValueError("frame size %r != renderer %r" % ((w, h), (self.w, self.h)))
        rgba = np.empty((h, w, 4), dtype=np.uint8)
        rgba[..., :3] = rgb_u8[::-1]
        rgba[..., 3] = 255
        self.tex_in.write(rgba.tobytes())

    def write_raw_bgra_bottomup(self, raw):
        """Windows GDI：BGRA、行 0=屏幕底 的原始字节。"""
        self.tex_in.write(raw)

    # ---- 渲染 ----
    def _draw(self, key, fbo, uniforms=None):
        fbo.use()
        self.ctx.viewport = (0, 0, fbo.size[0], fbo.size[1])
        if uniforms:
            p = self.progs[key]
            for k, v in uniforms.items():
                p[k].value = v
        self.vaos[key].render(moderngl.TRIANGLE_STRIP)

    def render(self, t):
        """按谱面时间 t 渲染一帧，返回 tex_out 的 RGBA 字节（行 0 在底；Windows 路径已是 BGRA）。"""
        t = float(max(0.0, min(t, TL.END_TIME + 5.0)))
        P = TL.params_at(t)
        ctx = self.ctx
        progs = self.progs

        # 0) 抓屏 → 转 RGB → 背景黑幕
        self.tex_in.use(location=0)
        self._draw("mask", self.fbo_a, {"_BlackAlpha": P["bgAlpha"]})

        cur_tex, cur_fbo = self.tex_a, self.fbo_a
        oth_tex, oth_fbo = self.tex_b, self.fbo_b

        def swap():
            nonlocal cur_tex, cur_fbo, oth_tex, oth_fbo
            cur_tex, oth_tex = oth_tex, cur_tex
            cur_fbo, oth_fbo = oth_fbo, cur_fbo

        # 1) Glitch（glitchRange > 0 才挂着）
        if P["glitchRange"] > 0.0:
            cur_tex.use(location=1)
            self.tex_glitch.use(location=0)
            tf = float(t)
            _time = (tf / 20.0, tf, tf * 2.0, tf * 3.0)
            _cos = (math.cos(tf / 8.0), math.cos(tf / 4.0), math.cos(tf / 2.0), math.cos(tf))
            self._draw("glitch", oth_fbo, {
                "_GlitchRange": P["glitchRange"],
                "_Time": _time,
                "_CosTime": _cos,
            })
            swap()

        # 2) RGBShift（radius < 6.5 才真正渲染）
        if P["shiftRadius"] < 6.5:
            cur_tex.use(location=0)
            self._draw("rgb_shift", oth_fbo, {"_Radius": P["shiftRadius"]})
            swap()

        # 3) VignettePlus：先半分辨率噪声 pass，再主 pass
        if P["noiseBrightness"] > 0.0:
            tf = float(t)
            sin_t = (math.sin(tf / 8.0), math.sin(tf / 4.0),
                     math.sin(tf / 2.0), math.sin(tf))
            self._draw("vignette_noise", self.fbo_noise, {
                "_SinTime": sin_t,
                "_NoiseBrightness": P["noiseBrightness"],
            })
            cur_tex.use(location=0)
            self.tex_noise.use(location=1)
            self._draw("vignette", oth_fbo, {
                "_Radius": P["vignetteRadius"],
                "_Darkness": P["vignetteDarkness"],
                "_LineOpacity": P["lineOpacity"],
                "_NoiseBrightness": P["noiseBrightness"],
            })
            swap()

        # 4) LensDistortion（size*0.01，convergence*0.01，见 SetMaterialData 反汇编）
        cur_tex.use(location=0)
        self._draw("lens", oth_fbo, {
            "_Convergence": P["conv"] * TL.LENS["scale"],
            "_EdgeSmoothness": P["edge"],
        })
        swap()

        # 5) ESCContol（对比度；亮度/饱和度恒为 1）
        cur_tex.use(location=0)
        self._draw("esc", oth_fbo, {"_Contrast": P["contrast"]})
        swap()

        # 6) present：alpha=1；Windows 输出时 R/B 换回 BGRA
        cur_tex.use(location=0)
        self._draw("present", self.fbo_out)
        return self.fbo_out.read(components=4)

    def render_rgb_topdown(self, rgb_u8, t):
        """离线：输入 top-down RGB uint8 → 输出 top-down RGB uint8 (H,W,3)。"""
        self.write_rgb_topdown(rgb_u8)
        raw = self.render(t)
        arr = np.frombuffer(raw, dtype=np.uint8).reshape(self.h, self.w, 4)
        return arr[::-1, :, :3].copy()

    def close(self):
        try:
            self.ctx.release()
        except Exception:
            pass
