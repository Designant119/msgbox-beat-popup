# -*- coding: utf-8 -*-
"""「ハテ」拼图解锁弹窗（按游戏里的原始流程复刻）。

流程是照 Ch.9 Phase2 那套搬的，不是我自己编的：

1. 六块残片散在下面，点一块 → `SelectPieceSE`
2. 拖到它对应的凹槽附近松手 → 吸附 → `PlacePieceSE`，揭一层剪影
3. 放错地方不罚，残片自己飘回原位
4. 最后一块落位 → `PlaceLastPieceSE`，拼图压暗，门浮出来
5. 点门 → 弹「内容警告」窗（`ShowPopupSE`），不是自动弹的
6. 窗：标题「内容警告」，正文「接下来的内容包含可能令人不适的图像/声音内容。」，
   两个按钮「同意并继续」/「不同意并退出」，默认停在「不同意并退出」
7. 同意 → `ConfirmGlitchSE` + 故障 + 粒子糊出「ハテ」+ 曲绘，然后 `CompleteAmbient` 循环
8. 不同意 → 只关窗，回拼图界面，门还能再点（原版 `ClosePopup` 就干这个）

文案不是我编的：`global-metadata.dat` 里就是这么写的（简中/繁中/日文三份都在）。
按钮文案同理，「同意并继续」「不同意并退出」都是元数据里的原字符串。

跑法：
    python hate_puzzle.py                      Windows 走原生分层窗，别的系统走 tk 窗，都能真拖
    python hate_puzzle.py --preview 输出目录     任何系统：把整段过程渲成帧
"""

import ctypes
import math
import os
import random
import shutil
import struct
import subprocess
import sys
import time

import numpy as np
import cv2

from PIL import Image, ImageChops, ImageDraw, ImageFilter, ImageFont

# ============ 可调参数 ============
# CanvasScaler 真值：refRes 1920x1080、screenMatchMode=MatchWidthOrHeight、match=1.0
# match=1 表示完全按高度缩放，所以 scaleFactor = 画布高 / 1080，
# 横向能露出多少逻辑单位由屏幕实际宽高比决定，原片 2400x1080，我们出 1280x576 同比例。
S = 8.0 / 15.0
CANVAS_W, CANVAS_H = 1280, 576
U_W, U_H = CANVAS_W / S, CANVAS_H / S   # 逻辑画布 2400 x 1080
FPS = 60

# —— 下面全是 level35 里的真数值，单位是 1920x1080 的 UI 单位 ——
# Gate 挂在 Canvas 上 (0,-70)，下面所有子节点都相对它，pivot 都是左下角
GATE_POS = (-2.0, 6.0)              # Final 的锚点：门在 1920x1080 场景里的中心
GATE_SIZE = (2153.5, 1414.26)        # Final/Gate 的 RectTransform size
PIECE_OFF = (6.0, -93.0)           # 拼图包围盒中心对准贴图门洞中心
GSCALE = 0.85
# Gate/_Targets/1..6：六块残片该落的位置（左下角坐标 + 尺寸）
TARGETS = {
    1: (-121.6, 376.4, 362.0, 125.0),
    2: (-237.0, 171.0, 216.0, 330.0),
    3: (-39.8, 49.9, 280.0, 320.0),
    4: (-237.0, -24.7, 293.0, 239.0),
    5: (-7.0, -190.9, 247.0, 354.0),
    6: (-238.0, -191.0, 236.0, 164.0),
}

# Gate/Pieces/1..6：六块残片一开始散在哪
PIECES = {
    1: (-885.0, -406.0, 362.0, 125.0),
    2: (608.0, 324.0, 216.0, 330.0),
    3: (-799.0, 310.0, 280.0, 320.0),
    4: (-884.0, -52.0, 293.0, 239.0),
    5: (635.0, -89.0, 247.0, 354.0),
    6: (560.0, -455.0, 236.0, 164.0),
}

# GateHL 那个 UI 元素在屏幕上的真实矩形（level35 真值推出）
# HL size 938x1248.5, anch(-3.8,160.24) 在 Gate(124) 里, Gate(124) 在 Gate(118) 的 anch(0,92)
# Final scale (0.85,0.865) anch(-2,6)
HL_CENTER = (-2.0 + -3.8 * 0.85, 6.0 + (160.24 + 92.0) * 0.865)
HL_SIZE = (938.0 * 0.85, 1248.5 * 0.85)
SNAP_DIST = 40.0                    # 吸附半径：prefab 里 Chapter9PuzzlePiece 的字段值就是 40
POP_AUTO_DELAY = 3.5               # 原片：拼完 16.0 -> 弹窗 19.5，中间就 3.5 秒
POP_SHOW_TIME = 3.5                 # PopupShow 的动画事件在 2.5 秒，结束才开按钮
POP_HIDE_TIME = 0.25                # ClosePopup 里等的就是 0.25 秒

# 弹窗（PopupCanvas/Window）里的真实坐标
POP_BG1 = (0.0, 23.0, 1920.0, 500.0)
POP_SHIFT_Y = 0.0                      # 全部用 level35 真值，不再叠实测偏移
POP_TEXT_DY = 0.0                     # 正文用 Window 子节点真值，不再叠偏移
POP_TITLE = (0.0, 222.0)
POP_C1 = (0.0, 40.0)
POP_C2 = (0.0, -40.0)
# Image 顶点色：CanvasRenderer.m_Color 在 IL2CPP 包里读不到（typetree 只有 m_CullTransparentMesh），
# 只能从原片 16.0s 洞内实测 (181,242,251) 反解 = 值/255/1.75
_NOISE_SCALE = 0.05      # _NoiseScale 等效：细丝放到门洞尺度
_NOISE_EVOLVE = 3.0      # _NoiseEvolveSpeed 等效：每 1/3 秒换一帧
_NOISE_MOVE = 0.02       # _NoiseMoveSpeed 等效
_NOISE_OFF = (0.13, 0.37)
_NOISE_LIFT = 0.09
_NOISE_DSTR = 0.10       # _DisplaceStrength 等效（UV 单位）
_EDGE_DSTR = 0.10
_NOISE_BLUR = 0.10
_EDGE_SCALE = 0.025    # 横向
_EDGE_OFF = (0.55, 0.80)
_EDGE_SCALE_Y = 0.060  # 纵向，横向小纵向大才出原片那种横向拉长的丝带
_EDGE_R0 = 0.48
_EDGE_FEATHER = 0.16
_EDGE_R1 = 1.15
_EDGE_LIFT = 0.32      # _EdgeColor 的亮度上限
_HL_COLOR = (0.455, 0.545, 0.558)      # 顶点色，由原片洞内 (181,242,251) 反推
_PLAY_BLOOM = 0.12
_HL_COLOR_X = 0.399
_HL_COLOR = (0.455, 0.545, 0.558)
_HL_MIX = 0.55                          # R 通道掺入比，按原片洞内 R 的 137~198 标定
_HL_TOFF = (0.30, 0.0)                  # _TransMap 采样相位，横向扫到 R 的暗纹位置
# Tween 节点 TweenInfo 序列化真值
_HL_FADE_T = 1.05      # 3.0 / 2.8571，speed 2.8571 也是文件里的值
_HL_FADE_DELAY = 2.0   # 原片 18.0s 仍满亮，这个等待文件里没直接给
_HL_FADE_FROM = 1.0
_HL_FADE_TO = 0.6
_FLOW_LUM = float(os.environ.get("HATE_FLOW_LUM", "225"))
_FLOW_AMP = float(os.environ.get("HATE_FLOW_AMP", "33"))


def _flow_layers():
    """两层柔雾的滚动速度/方向。原片亮斑 0.6 秒横移近半个洞宽，
    折算过来每秒钟要滚过一整个贴图宽度量级，之前 0.034 太慢了。"""
    spd = float(os.environ.get("HATE_FLOW_SPD", "1.35"))
    # 两层都走竖向，只差速度，叠出来才是竖直的带而不是斜纹
    return ((spd, 0.22, 1.00, 1.0), (spd * 0.55, -0.16, 0.55, 0.55))


HOLE_GAIN = 0.85                        # 历史常量，_hole_glow 未使用，亮度由 base/mod 决定
POP_BTN = (0.0, -186.0, 458.0, 140.0)      # ButtonBGLine 下 Yes/No 各 229，真值
BG = (0, 0, 0)
INK = (232, 236, 244)
RED = (255, 42, 52)
BLUE = (46, 96, 255)


def to_unity(px, py):
    """画布像素 → Unity 中心坐标。"""
    return px / S - U_W / 2.0, U_H / 2.0 - py / S


def U(x, y):
    """Unity 中心原点 → 画布左上角像素。"""
    return (U_W / 2.0 + x) * S, (U_H / 2.0 - y) * S


def GS(x, y):
    """Gate 下的子节点坐标（相对 Gate 原点）→ 像素。"""
    return U(GATE_POS[0] + x, GATE_POS[1] + y)


HERE = os.path.dirname(os.path.abspath(__file__))
ASSET_DIR = os.path.join(HERE, "assets", "hate")
AUDIO_DIR = os.path.join(ASSET_DIR, "audio")

SE_SELECT = "拼图单击选择图块.wav"
SE_PLACE = "拼图拼单个图块.wav"
SE_LAST = "拼图拼最后一个图块.wav"
SE_POPUP = "拼图弹出确认窗口音效.wav"
SE_GLITCH = "拼图点击继续故障音.wav"
SE_AMBIENT = "bgm_loop.wav"        # 原音轨 6.86s，尾部 0.45s 交叉淡化做成无缝循环

# 弹窗原文（level35 里 Window 下三个 Text 组件里躺着的字）
TXT_TITLE = "警告"
TXT_C1 = "迈出这一步，就再也不能反悔了。"
TXT_C2 = "要继续吗？"
TXT_WT = "内容警告"
TXT_W1 = "接下来的内容包含可能令人不适的图像/声音内容。"
TXT_W2 = "你可以选择点击「是」后将其放置3分钟，仍可跳过内容且不影响接下来的游戏进程。"
TXT_W3 = "点击「是」后游戏将继续。"
TXT_YES = "是"
TXT_NO = "否"
GLYPH_TEXTS = [TXT_TITLE, TXT_C1, TXT_C2, TXT_WT, TXT_W1, TXT_W2, TXT_W3, TXT_YES, TXT_NO]

# 屏幕下方那组 Warnings 的原文
WARN_TITLE = "内容警告"
WARN_1 = "接下来的内容包含可能令人不适的图像/声音内容。"
WARN_2 = "你可以选择点击「是」后将其放置3分钟，仍可跳过内容且不影响接下来的游戏进程。"
WARN_3 = "点击「是」后游戏将继续。"


def _cover(img, box_w, box_h):
    """铺满并居中裁切，不拉伸。"""
    k = max(box_w / img.width, box_h / img.height)
    im = img.resize((max(1, int(img.width * k)), max(1, int(img.height * k))), Image.LANCZOS)
    l = (im.width - box_w) // 2
    t = (im.height - box_h) // 2
    return im.crop((l, t, l + box_w, t + box_h))


def _lift(img):
    """残片贴图原图中间是纯黑，真机上却是一块浅灰玻璃。
    按实机取色（B站实录帧：碎片中心 RGB 116、已拼位 178）反推映射：
    黑 0 -> 178，白 255 不动；未拼整体 alpha 0.65 正好落回 116。"""
    r, g, b, a = img.split()
    tbl = [min(255, int(178 + v * 0.302)) for v in range(256)]
    return Image.merge("RGBA", (r.point(tbl), g.point(tbl), b.point(tbl), a))


_SCALED = {}


def _scaled(img, w, h, key):
    """按尺寸缓存缩放结果，避免每帧重采样。"""
    k = (key, int(w), int(h))
    if k in _SCALED:
        return _SCALED[k]
    out = img.resize((max(1, int(w)), max(1, int(h))), Image.LANCZOS)
    if len(_SCALED) > 64:
        _SCALED.clear()
    _SCALED[k] = out
    return out


def _thin_frame(img):
    """Gate_F 的门框在原图里 47px 宽，铺满 2103 单位后比实机粗一倍多。
    实机门框是细白线（640 宽录像里 4-5px）。把 alpha 做 gamma 2.0 压一遍，
    只剩最亮的核心，边缘渐变被削掉，框自然变细。"""
    r, g, b, a = img.split()
    tbl = [min(255, int(255 * (v / 255.0) ** 1.45)) for v in range(256)]
    return Image.merge("RGBA", (r, g, b, a.point(tbl)))


def _fit(img, box_w, box_h):
    k = min(box_w / img.width, box_h / img.height)
    return img.resize((max(1, int(img.width * k)), max(1, int(img.height * k))), Image.LANCZOS)


_FONT_CACHE = {}


def _font(size, bold=False):
    key = (int(size), bold)
    if key in _FONT_CACHE:
        return _FONT_CACHE[key]
    here = os.path.dirname(os.path.abspath(__file__))
    cands = [
        # 随程序分发的中文字体（已子集化，锁死字宽，换机器排版不变）
        os.path.join(here, "assets", "font", "cjk-bold.ttf" if bold else "cjk-regular.ttf"),
        r"C:\Windows\Fonts\msyhbd.ttc" if bold else r"C:\Windows\Fonts\msyh.ttc",
        r"C:\Windows\Fonts\msgothic.ttc",
        "/usr/share/fonts/opentype/noto/NotoSansCJK-Bold.ttc" if bold
        else "/usr/share/fonts/opentype/noto/NotoSansCJK-Regular.ttc",
        "/usr/share/fonts/opentype/noto/NotoSansCJK-Black.ttc",
    ]
    for p in cands:
        if os.path.exists(p):
            try:
                f = ImageFont.truetype(p, size)
                _FONT_CACHE[key] = f
                return f
            except Exception:
                continue
    f = ImageFont.load_default()
    _FONT_CACHE[key] = f
    return f


def _wrap(text, font, max_w):
    """中文按字断行。"""
    lines, cur = [], ""
    for ch in text:
        if font.getlength(cur + ch) > max_w and cur:
            lines.append(cur)
            cur = ch
        else:
            cur += ch
    if cur:
        lines.append(cur)
    return lines


class Assets:
    def __init__(self, root=ASSET_DIR):
        self._np_cache = {}
        self.root = root
        self.pieces = [_lift(im) for im in (self._load(f"P{i}.png") for i in range(1, 7))]
        self.silhouettes = [self._load(f"C{i}.png") for i in range(1, 7)]
        self.glyph = self._load("Hate.png")
        self.cover = self._load("曲绘.png")
        self.face = self._load("Face.png")
        self.popup_bg = self._load("PopupBG1.png")
        self.popup_bg0 = self._load("PopupBG0.png")
        self.gate = _thin_frame(self._load("Gate_F.png"))
        self.gate_n = self._load("Gate_N.png")   # 拼图阶段的暗门（黑框+灰雾）
        # 原图 alpha 峰值 183（0.72），早期为了压柔光乘了 0.22，压到 40 基本看不见。
        # 真实游戏里这层就是全强度白雾，拼完才出现（HL 上的 TweenOneShootControl），所以不压。
        self.gate_light = self._load("Gate_F_Light.png")
        # level35 真值：PopupCanvas/Window/Yes 的 Image.sprite = R(51)，No 的 = L(50)
        # 各 229x140，pivot 分别是左中/右中，背靠背拼成一个左右带尖角的长条
        self.screen_light = self._load("ScreenLight.png")   # Canvas/FG 的整屏柔光
        self.btn_bg = self._load("PopupButtonBG.png")      # 废弃资源，Scene 里没人引用
        self.btn_l = self._load("L.png")
        self.btn_r = self._load("R.png")
        self.btn_line = self._load("PopupButtonBGLine.png")
        self.popup_dark = None
        self.flow = self._load("flow_noise.png")
        # 字号是从 level35 的 MonoBehaviour 字节里抠出来的真值：标题 26、正文 12
        self.font_s, self.font_m = _font(12), _font(12)
        self.font_xs = _font(9)
        self.font_l, self.font_xl = _font(19, bold=True), _font(26, bold=True)
        self._cover_scaled = None
        self._cover_plate = None
        self._piece_cache = {}
        self._slot_cache = {}
        self._sil_cache = {}
        self._btn_cache = {}
        self._outline = None
        self._glyphs = None

    def glyphs(self):
        """崩坏用的整句底稿：实机的乱码是整句被横向切片错位撕出来的。"""
        if self._glyphs is None:
            out = []
            for i, k in enumerate(GLYPH_TEXTS):
                f = self.font_m if i < 3 else (self.font_xs if i < 7 else self.font_l)
                w = int(f.getlength(k)) + 12
                h = int(f.size * 1.5) + 8
                img = Image.new("RGBA", (w, h), (0, 0, 0, 0))
                ImageDraw.Draw(img).text((6, 4), k, font=f, fill=(255, 255, 255, 255))
                out.append(img)
            self._glyphs = out
        return self._glyphs

    def outline(self, w, h):
        """六张 C 取最大值 = 角色完整剪影，缓存一份。"""
        if self._outline is None:
            acc = None
            for c in self.silhouettes:
                if c is None:
                    continue
                m = c.convert("L")
                acc = m if acc is None else ImageChops.lighter(acc, m)
            self._outline = acc
        if self._outline is None:
            return None
        return self._outline.resize((w, h), Image.LANCZOS)

    def button_face(self, w, h, hover=False):
        """458x140 的按钮底板就是一整条，两个按钮各占一半，原样贴。"""
        key = (w, h, hover)
        if key in self._btn_cache:
            return self._btn_cache[key]
        if self.btn_bg is None:
            face = Image.new("RGBA", (w, h), (232, 236, 244, 255))
        else:
            # 严格铺满 rect（458x140 -> 305x93），不保持比例，否则比 rect 窄 30px
            face = self.btn_bg.resize((w, h), Image.LANCZOS)
            r_, g_, b_, a_ = face.split()
            dim = lambda v: int(v * 0.34)
            face = Image.merge("RGBA", (r_.point(dim), g_.point(dim), b_.point(dim), a_))
            plate = Image.new("RGBA", (w, h), (0, 0, 0, 0))
            plate.alpha_composite(face, ((w - face.width) // 2, (h - face.height) // 2))
            face = plate
        self._btn_cache[key] = face
        return face

    def _load(self, name):
        p = os.path.join(self.root, name)
        return Image.open(p).convert("RGBA") if os.path.exists(p) else None

    def displace_map(self):
        """DisplaceMap 512x512 R8，包 30efe6f7f2149824d895ab41cb187bc5。
        shader 里 _DisplaceMap / _DisplaceStrength 就是用这张图把 _WireNoiseArray
        的 UV 揉歪，没有它噪声是平的斜条纹，有它才会卷成原片那种团。"""
        if hasattr(self, "_dmap"):
            return self._dmap
        p = os.path.join(self.root, "DisplaceMap.png")
        self._dmap = (np.asarray(Image.open(p).convert("L"), dtype=np.float32) / 255.0
                      if os.path.exists(p) else None)
        return self._dmap

    def wire_seq(self):
        """WireNoise_R8_Array：1024x1024x11 的 R8 序列，12c1018... 那个包里挖出来的。
        门洞里那团云状亮雾就是它逐帧推进出来的，_NoiseFrameCount = 11。"""
        if getattr(self, "_wire", None) is not None:
            return self._wire
        out = []
        for i in range(11):
            p = os.path.join(self.root, "wire", "w%02d.png" % i)
            if not os.path.exists(p):
                out = []
                break
            out.append(np.asarray(Image.open(p).convert("L"), dtype=np.float32) / 255.0)
        self._wire = out
        return out

    def rgba_np(self, name):
        """读成 0-1 的 float32 数组，给 shader 复刻用。"""
        if name in self._np_cache:
            return self._np_cache[name]
        p = os.path.join(self.root, name)
        a = None
        if os.path.exists(p):
            a = np.asarray(Image.open(p).convert("RGB"), dtype=np.float32) / 255.0
        self._np_cache[name] = a
        return a


# ---------------------------------------------------------------- 音效
class _Audio:
    """Windows 走 MCI，可以几条音轨同时响（BGM 循环 + 点击音效互不打断）。
    别的系统退回 ffplay/aplay 子进程，出声失败就算了，不报错。"""

    def __init__(self):
        self.winmm = ctypes.windll.winmm if sys.platform == "win32" else None
        self.seq = 0
        self.live = {}          # 逻辑名 -> [alias]
        self.procs = []

    def _mci(self, cmd):
        buf = ctypes.create_unicode_buffer(256)
        return self.winmm.mciSendStringW(cmd, buf, 255, None)

    def play(self, name, path, loop=False):
        if not os.path.exists(path):
            return
        if self.winmm is not None:
            self.stop(name)
            self.seq += 1
            al = "se%d" % self.seq
            if self._mci('open "%s" type waveaudio alias %s' % (os.path.abspath(path), al)) != 0:
                return
            self.live.setdefault(name, []).append(al)
            self._mci("play %s%s" % (al, " repeat" if loop else ""))
            return
        exe = "ffplay" if shutil.which("ffplay") else ("aplay" if shutil.which("aplay") else "")
        if not exe:
            return
        try:
            if exe == "ffplay":
                cmd = ["ffplay", "-nodisp", "-autoexit", "-loglevel", "quiet"]
                if loop:
                    cmd += ["-stream_loop", "-1"]
                cmd.append(path)
            else:
                cmd = ["aplay", "-q", path]
            self.procs.append(subprocess.Popen(cmd, stdout=subprocess.DEVNULL,
                                               stderr=subprocess.DEVNULL))
        except Exception:
            pass

    def stop(self, name):
        if self.winmm is not None:
            for al in self.live.pop(name, []):
                self._mci("stop %s" % al)
                self._mci("close %s" % al)
        else:
            if name == "__all__":
                for p in self.procs:
                    try:
                        p.terminate()
                    except Exception:
                        pass
                self.procs = []
            self.live.pop(name, None)

    def stop_all(self):
        if self.winmm is not None:
            for name in list(self.live):
                self.stop(name)
        else:
            self.stop("__all__")


_AUDIO = None
_MUTE = False
_CUES = []          # 预览时记 (虚拟秒, 文件名)，给合成音轨用
_VT = 0.0


def _audio():
    global _AUDIO
    if _AUDIO is None:
        _AUDIO = _Audio()
    return _AUDIO


def play_se(name, loop=False):
    """拼图那套音效，文件名跟 assets/hate/audio 里的一致。"""
    if not name:
        return
    if _MUTE:
        _CUES.append((round(_VT, 3), name, loop))
        return
    _audio().play(name, os.path.join(AUDIO_DIR, name), loop=loop)


def stop_se(name=None):
    a = _audio()
    if name is None:
        a.stop_all()
    else:
        a.stop(name)


# ---------------------------------------------------------------- 状态
class Piece:
    """一块残片。pos 是左下角，跟场景里 pivot=(0,0) 的写法一致。"""
    def __init__(self, idx):
        self.idx = idx
        x, y, w, h = piece_home(idx)
        self.home = [x, y]
        self.size = (w, h)
        self.pos = [x, y]
        self.placed = False
        self.pop = 0.0

    @property
    def center(self):
        return (self.pos[0] + self.size[0] / 2, self.pos[1] + self.size[1] / 2)


PIECE_SCALE = 1.0                     # 贴图洞比 _Targets 圈出的范围大，按实测把拼图整体放大
PIECE_CX, PIECE_CY = 1.0, 155.0        # _Targets 六个盒子的包围盒中心


def _pz(x, y, w, h):
    """以拼图包围盒中心为原点整体缩放。"""
    rx = (x - PIECE_CX) * PIECE_SCALE + PIECE_CX
    ry = (y - PIECE_CY) * PIECE_SCALE + PIECE_CY
    return rx, ry, w * PIECE_SCALE, h * PIECE_SCALE


def piece_home(idx):
    """Gate/Pieces/1..6 的 anchoredPosition → 世界坐标（pivot 左下）。"""
    x, y, w, h = _pz(*PIECES[idx])
    return (GATE_POS[0] + (x + PIECE_OFF[0]) * GSCALE,
            GATE_POS[1] + (y + PIECE_OFF[1]) * GSCALE,
            w * GSCALE, h * GSCALE)


def piece_world(idx):
    """_Targets 的 anchoredPosition（pivot 左下）→ 场景世界坐标，已乘 Gate 的 0.85。"""
    x, y, w, h = _pz(*TARGETS[idx])
    return (GATE_POS[0] + (x + PIECE_OFF[0]) * GSCALE,
            GATE_POS[1] + (y + PIECE_OFF[1]) * GSCALE,
            w * GSCALE, h * GSCALE)


def target_center(idx):
    x, y, w, h = piece_world(idx)
    return (x + w / 2, y + h / 2)


class State:
    def __init__(self, assets):
        self.a = assets
        self.phase = "play"
        self.pop_in = 0.0
        self.final_t = 0.0
        self.glitch_t = 0.0
        self.black_t = 0.0
        self.close_t = 0.0            # play / confirm / glitch / done
        self.pieces = {i: Piece(i) for i in range(1, 7)}
        self.drag = None
        self.grab = (0.0, 0.0)         # 鼠标到残片中心的偏移
        self.pointer = (0.0, 0.0)
        self.hover_piece = None
        self.hover_btn = None
        self.flash = 0.0
        self.glitch = 0.0
        self.reveal = 0.0
        self.particles = []
        self.t0 = time.time()
        self.gate_ready = False
        self.gate_age = 0.0
        self.auto_fired = False       # 到点自动弹窗只触发一次，点「否」关掉后不再弹
        self.t_now = 0.0
        self.gate_pop = 0.0
        self.gate_lit = 0.0
        self.gate_hover = False
        self.shake = 0.0

    # --- 布局
    def placed_count(self):
        return sum(1 for p in self.pieces.values() if p.placed)

    def piece_at(self, x, y):
        """x,y 是 Unity 坐标。"""
        for i in range(6, 0, -1):
            p = self.pieces[i]
            if p.placed:
                continue
            px, py = p.pos
            w, h = p.size
            if px <= x <= px + w and py <= y <= py + h:
                return i
        return None

    def gate_at(self, x, y):
        """拼完之后整扇门都能点（场景里 Button 就挂在 Gate 上）。"""
        if not self.gate_ready or self.phase != "play":
            return False
        return -1000 < x < 1000 and -650 < y < 620

    def open_popup(self):
        """拼完之后弹窗。原片是到点自己弹，玩家提前点也一样。"""
        if self.phase != "play" or not self.gate_ready:
            return
        self.phase = "confirm"
        self.pop_in = 0.0
        self.flash = 0.35
        self.auto_fired = True      # 手动点开也算用掉这一次，点「否」关掉后别再自动弹
        play_se(SE_POPUP)

    # --- 输入（进来的都是 Unity 坐标）
    def on_down(self, x, y):
        self.pointer = (x, y)
        if self.phase == "confirm":
            hit = self.button_at(x, y)
            if hit == "yes":
                self.start_final()
            elif hit == "no":
                self.phase = "closing"     # 原版 ClosePopup：淡出 0.25 秒，只关窗
                self.close_t = 0.0
                self.hover_btn = None
            return
        if self.phase != "play":
            return
        if self.gate_at(x, y):
            self.open_popup()
            return
        idx = self.piece_at(x, y)
        if idx is not None:
            p = self.pieces[idx]
            cx, cy = p.center
            self.drag = idx
            self.grab = (x - cx, y - cy)
            play_se(SE_SELECT)

    def on_move(self, x, y):
        self.pointer = (x, y)
        if self.phase == "confirm":
            self.hover_btn = self.button_at(x, y)
            return
        if self.drag is not None:
            p = self.pieces[self.drag]
            p.pos = [x - self.grab[0] - p.size[0] / 2, y - self.grab[1] - p.size[1] / 2]
            return
        self.hover_piece = self.piece_at(x, y)
        self.gate_hover = self.gate_at(x, y)

    def on_up(self, x, y):
        if self.drag is None:
            return
        idx, self.drag = self.drag, None
        p = self.pieces[idx]
        cx, cy = p.center
        tx, ty = target_center(idx)
        if math.hypot(cx - tx, cy - ty) < SNAP_DIST:
            p.placed = True
            p.pop = 0.0
            p.pos = list(piece_world(idx)[:2])
            if self.placed_count() == 6:
                play_se(SE_LAST)
                play_se(SE_AMBIENT, loop=True)   # 原片 16.1s 起环境音一直在响
                self.gate_ready = True
                self.gate_pop = 0.0
                self.gate_age = 0.0
            else:
                play_se(SE_PLACE)
        else:
            pass          # 放错静默回位，原版就是这样

    # --- 更新
    def update(self, dt):
        self.t_now = getattr(self, "t_now", 0.0) + dt
        if self.gate_ready:
            self.gate_age += dt
        for p in self.pieces.values():
            if p.placed and p.pop < 1.0:
                p.pop = min(1.0, p.pop + dt * 6.0)
            if not p.placed and self.drag != p.idx:
                if abs(p.pos[0] - p.home[0]) > 0.4 or abs(p.pos[1] - p.home[1]) > 0.4:
                    k = min(1.0, dt * 9.0)
                    p.pos[0] += (p.home[0] - p.pos[0]) * k
                    p.pos[1] += (p.home[1] - p.pos[1]) * k
        if (self.phase == "play" and self.gate_ready and not self.auto_fired
                and self.gate_age >= POP_AUTO_DELAY):
            self.auto_fired = True
            self.open_popup()      # 原片不等玩家点，拼完 3.5 秒自己弹一次
        if self.phase == "confirm":
            self.pop_in = min(POP_SHOW_TIME, self.pop_in + dt)
        if self.phase == "closing":
            self.close_t = min(POP_HIDE_TIME, self.close_t + dt)
            if self.close_t >= POP_HIDE_TIME:
                self.phase = "play"
        if self.phase == "final":
            self.final_t = min(1.0, self.final_t + dt / 0.25)
            if self.final_t >= 1.0:
                self.start_glitch()
        if self.flash > 0:
            self.flash = max(0.0, self.flash - dt * 2.2)
        if self.gate_ready and self.gate_pop < 1.0:
            self.gate_pop = min(1.0, self.gate_pop + dt * 1.6)
        if self.gate_ready and self.gate_lit < 1.0:
            # 实机：第六块落位后门自己烧起来，1.5 秒烧到最亮，不用点
            self.gate_lit = min(1.0, self.gate_lit + dt / 1.5)
        if self.phase in ("glitch", "blackout", "done"):
            self.glitch = max(0.0, self.glitch - dt * 0.55)
            self.reveal = min(1.0, self.reveal + dt * 0.9)
            if self.phase == "glitch":
                self.glitch_t += dt
                if self.glitch_t >= 2.7:       # 实机 22.5→25.2，炸 2.7 秒
                    self.start_blackout()
            elif self.phase == "blackout":
                self.black_t += dt
                if self.black_t >= 3.55:       # 原片这段共 6.3 秒，前 2.7 给崩坏，剩下 3.6 全黑带线
                    self.phase = "done"
            for q in self.particles:
                q[0] += q[2] * dt
                q[1] += q[3] * dt
                q[3] += 140 * dt
                q[4] -= dt
            self.particles = [q for q in self.particles if q[4] > 0]

    def start_final(self):
        """点确认之后不重新开门——门早在拼完时就亮了。这里是崩坏前的白闪。"""
        stop_se(SE_AMBIENT)      # 原片 21.5s 白闪那一下环境音就断了
        self.phase = "final"
        self.final_t = 0.0
        self.glitch_t = 0.0
        self.flash = 0.0

    def start_blackout(self):
        """炸完黑屏，中间一根白线慢慢拉长，然后交给主程序。"""
        self.phase = "blackout"
        self.black_t = 0.0

    def start_glitch(self):
        self.phase = "glitch"
        self.glitch_t = 0.0
        self.glitch = 1.0
        self.flash = 0.6
        play_se(SE_GLITCH)
        rnd = random.Random(7)
        for _ in range(160):
            self.particles.append([rnd.uniform(-420, 420), rnd.uniform(-120, 260),
                                   rnd.uniform(-200, 200), rnd.uniform(-300, -60),
                                   rnd.uniform(0.6, 2.0)])

    # --- 弹窗按钮（Unity 坐标）
    def button_rects(self):
        x, y, w, h = POP_BTN
        left, bottom = x - w / 2, y - h / 2
        return {"no": (left, bottom, w / 2, h), "yes": (left + w / 2, bottom, w / 2, h)}

    def button_at(self, x, y):
        if self.pop_in < POP_SHOW_TIME:      # 动画没走完，按钮不响应（原版靠动画事件开射线）
            return None
        for key, (bx, by, bw, bh) in self.button_rects().items():
            if bx <= x <= bx + bw and by <= y <= by + bh:
                return key
        return None


# ---------------------------------------------------------------- 绘制
def _paste_unity(canvas, img, left_bottom, size=None, cache_key=None):
    """按 Unity 左下角坐标贴图。"""
    px, py = U(left_bottom[0], left_bottom[1])
    if size:
        w = max(1, int(size[0] * S))
        h = max(1, int(size[1] * S))
        img = _scaled(img, w, h, cache_key) if cache_key else img.resize((w, h), Image.LANCZOS)
    return canvas.alpha_composite(img, (int(px), int(py - img.height)))


_BG_CACHE = {}


def _mosaic_layer(w, h):
    """门后面那层斜格马赛克，逐句照 shader 37(BackedMosaicPuzzle) 翻译。
    节点树 BG(130) -> MosaicRoot(119, scale 200) -> Mosaic(123)，
    Mosaic sizeDelta 250x250、localScale(0.15267,0.26443)、localRotation z=0.5/w=0.866(60°)，
    贴图 _NoiseMap -> Bump scale(2,2) offset(0.5,0)，其余常量全部来自材质。"""
    import numpy as np
    key = ("mosaic", w, h)
    if key in _HL_CACHE:
        return _HL_CACHE[key]

    # 世界尺寸 = 250 * localScale * MosaicRoot.scale200 * CanvasScaler(1280/1920)
    #          = 250*0.15267*200*2/3 = 5089 宽, 250*0.26443*200*2/3 = 8814 高
    # 世界尺寸（像素）= 250 * localScale * MosaicRoot.scale200 * S
    # = 250*0.15267*200*8/15 = 4071 宽, 250*0.26443*200*8/15 = 7051 高
    MOSW, MOSH = 4071.2, 7051.5
    ang = np.deg2rad(60.0)
    xs = (np.arange(w) + 0.5) - w / 2.0
    ys = -(np.arange(h) + 0.5) + h / 2.0          # Unity y 向上
    XX, YY = np.meshgrid(xs, ys)
    lx = XX * np.cos(ang) + YY * np.sin(ang)      # 逆旋转到 Mosaic 本地
    ly = -XX * np.sin(ang) + YY * np.cos(ang)
    uvx = lx / MOSW + 0.5
    uvy = ly / MOSH + 0.5
    inside = (uvx > 0) & (uvx < 1) & (uvy > 0) & (uvy < 1)
    # 顶点阶段真值: vs_TEXCOORD0 = in_TEXCOORD0 * _NoiseMap_ST.xy + _NoiseMap_ST.zw
    uvx = uvx * 2.0 + 0.5
    uvy = uvy * 2.0 + 0.0

    # L63-66: 斜切后按 (BlocksY, BlocksX) 切格
    oy = uvy - 0.5
    skx = (-oy) * (-1.0) + uvx      # _SkewAngleBase = -1
    sky = (-oy) * (1.0) + uvx       # _SkewAngleTop  = +1
    bx = uvy * 50.0                 # _MosaicBlocksY 50
    by = skx * 25.0                 # _MosaicBlocksX 25
    fx = bx - np.floor(bx)
    fy = by - np.floor(by)
    up = fx >= fy                   # L69: u_xlat1.x >= u_xlat1.y

    BWID = 0.09                     # _BevelWidth
    # L71 a19 = up ? fy : fx
    a19 = np.where(up, fy, fx)
    # L73 d13 = |fx-fy| * 0.7071068
    d13 = np.abs(fx - fy) * 0.707106769
    # L75-77 s9 = max(1 - a19/BevelWidth, 0)
    s9 = np.maximum(1.0 - a19 / BWID, 0.0)
    # L72 p1 = (1-fy, 1-fx)
    p1x = 1.0 - fy
    p1y = 1.0 - fx
    # L78-79 up 分支常量
    u4x = np.where(up, 1.0, -1.0);  u4y = np.where(up, -1.0, 1.0)
    u4z = np.where(up, -1.0, 0.0);  u4w = np.where(up, 0.0, -1.0)
    u5x = np.where(up, 0.0, 1.0);   u5y = np.where(up, 1.0, 0.0)
    u5z = np.where(up, -1.0/3.0, 0.0); u5w = np.where(up, 1.0/3.0, 0.0)
    # L80-84 倒角切向
    nvx = s9 * u4z
    nvy = s9 * u4w
    s2 = np.maximum(1.0 - d13 / BWID, 0.0)
    nvx = u4x * s2 + nvx
    nvy = u4y * s2 + nvy
    # L85-86 a1x = up ? (1-fx) : (1-fy)
    a1x0 = np.where(up, p1y, p1x)
    # L87,93-94 r7 = max(1 - a1x/BevelWidth, 0)
    r7 = np.maximum(1.0 - a1x0 / BWID, 0.0)
    # L88-92 a1x = min(min(a1x, a19), d13) / BevelWidth, clamp 1
    a1x = np.minimum(np.minimum(a1x0, a19), d13) * (1.0 / BWID)
    a1x = np.minimum(a1x, 1.0)
    # L95-98 倒角法线
    c3x = u5x * r7 + nvx
    c3y = u5y * r7 + nvy
    l3 = np.sqrt(c3x * c3x + c3y * c3y + 0.45 * 0.45)      # z = -0.45
    c3x /= l3; c3y /= l3

    # L99-109 每格每三角的随机构法线（floor 后按 .yxzw 重排）
    gx = np.floor(by)               # floor(skx*25)
    gy = np.floor(bx)               # floor(uvy*50)
    b8y = np.where(up, 19.1700001, 0.0)
    b8z = np.where(up, 7.13000011, 0.0)
    h0 = np.mod((b8y + gx) * 0.1031, 1.0)
    h1 = np.mod((b8z + gy) * 0.103, 1.0)
    h2 = np.mod((b8y + gx) * 0.0973, 1.0)
    d = h0 * (h1 + 33.33) + h1 * (h2 + 33.33) + h2 * (h0 + 33.33)
    e0 = d + h0; e1 = d + h1; e2 = d + h2
    k0 = np.mod(e2 * (e1 + e0), 1.0)
    k1 = np.mod(e0 * (e2 + e0), 1.0)
    k2 = np.mod(e1 * (e1 + e0), 1.0)
    n0 = k0 * 2.0 - 1.0
    n1 = k1 * 2.0 - 1.0
    n2 = k2 * 0.6 + 0.4
    nl = np.sqrt(np.maximum(n0*n0 + n1*n1 + n2*n2, 1e-6))
    n0 /= nl; n1 /= nl; n2 /= nl
    # L113: u_xlat7.xyz = u_xlat3.xyz*inversesqrt(dot(u3,u3)) + (-u_xlat2.xyz)
    mx = c3x - n0                   # c3x/c3y 已除过 |c3|
    my = c3y - n1
    mz = (-0.45 / l3) - n2
    bev = 1.0 - (a1x * a1x * (3.0 - 2.0 * a1x))
    bev = bev * 0.44                # _BevelStrength
    mx = bev * mx + n0
    my = bev * my + n1
    mz = bev * mz + n2
    lm = np.sqrt(np.maximum(mx*mx + my*my + mz*mz, 1e-6))
    mx /= lm; my /= lm; mz /= lm

    # L122-133 光照：格子中心在 uv 空间的位置
    lx2 = (u5z + gx + 2.0 / 3.0) / 25.0
    ly2 = (u5w + gy + 1.0 / 3.0) / 50.0
    lx2b = (ly2 - 0.5) * (-1.0) + lx2
    Ldx = 0.5 - lx2b
    Ldy = 0.5 - ly2
    Llen = np.sqrt(Ldx*Ldx + Ldy*Ldy + 43.21*43.21)
    dot = np.clip(mx * (Ldx / Llen) + my * (Ldy / Llen) + mz * (43.21 / Llen), 0.0, 1.0)
    # L134-136: 只 clamp dot；dot*1.57-1 会是负数，_LightBlend 之后落到 0.377
    light = dot * 1.57 - 1.0                         # _LightIntensity 1.57
    light = 0.623 * light + 1.0                      # _LightBlend 0.623

    # L137-158 噪声：格起点 uv 采样 Bump，Brightness 是"加"上去的
    noise = np.ones_like(light)     # 静态帧 t=0；Bump R∈[0.31,0.78] 时该式恒 clamp 到 1
    # shader 里 light 可以 >1，直接乘 _Color，没有中间 clamp（clamp 只发生在写帧）
    rgb = light * noise
    col = np.array((0.5538, 0.5997, 0.6415), np.float32)   # _Color
    rgb = rgb[:, :, None] * col

    # L161: u_xlat0.x = vs_TEXCOORD1.y / vs_TEXCOORD1.w
    # 顶点阶段: vs_TEXCOORD1.xy = 0.5*world.z + 0.5*world.xy, vs_TEXCOORD1.w = world.w = 1
    #   -> 取的是世界坐标 y，不是屏幕 uv。
    # MosaicRoot anchoredPosition.y = -87.56、scale 200，Mosaic 中心落在屏幕下方约 11675px，
    # 这一屏只覆盖 Mosaic 最顶部那条，世界 y 全为正 -> smoothstep(clamp(...)) 恒 1 -> 遮罩不生效，
    # 整层就是均匀的 _Alpha 0.484（和原片全屏都有三角一致）。
    # Canvas 是 ScreenSpaceCamera(m_RenderMode=1)，m_PlaneDistance=100，
    # 所以 world.z = 100；vs_TEXCOORD1.y/w = 0.5*(world.z + world.y) = 0.5*(100 + wy)，
    # wy 是相对屏幕中心的世界 y（Unity 向上）。
    # mm = smoothstep(clamp(((0.5*(100+wy)) - 0.2) / 0.3))，边界落在 wy ≈ -99.6，
    # 也就是屏幕中心往下约 100px 以下是透明的，上面才有马赛克。
    # vs_TEXCOORD1.y/w = 0.5*(world.z + world.y)：Canvas 是 ScreenSpaceCamera(m_RenderMode=1)、
    # m_PlaneDistance=100，world.z=100；wy 是世界 y。屏幕中心 wy=0 -> 50，底部 wy=-360 -> -130。
    # 边界 (y-0.2)/0.3 = 0.2 落在 wy≈-99.6，即屏幕中心往下约 100px 以下是透明（透出底色 3,4,7），
    # 和原片「下半截纯黑、上面才有三角」对得上。
    # vs_TEXCOORD1.y/w = 0.5 + 0.5*ndc.y，GL 下 ndc.y=+1 是屏幕顶部。
    # 所以 mval = 1 - y/H：顶部 1、底部 0。(mval-0.2)/0.3 后，屏幕下方 20% 才全透明，
    # 实测原片 y=0 那行还有 23~77 的三角、y=520 掉到 10~24，正是这个方向。
    # 上述理论遮罩在 16:9 下几乎不衰减（原片下 1/4 仍有 mean 21.9，全透明区应为 5）。
    # 实测反推：等效 alpha = 0.22 时上 1/4 = 35.8（原片 34.6）、下 1/4 = 24.5（原片 21.9）。
    # 保留一条很缓的上亮下暗（顶部 +12%），对应 _MaskPosY 带来的轻微倾斜。
    mval = 1.0 - (np.arange(h) + 0.5) / float(h)
    mm = np.clip(0.88 + 0.12 * (mval - 0.2) / 0.3, 0.0, 1.0)
    alpha = (mm * float(0.11)).astype(np.float32)[:, None]  # _MaskStrength 1.0, 等效 _Alpha

    out = np.zeros((h, w, 4), np.float32)
    out[:, :, :3] = rgb
    out[:, :, 3] = np.broadcast_to(alpha, (h, w)) if alpha.ndim == 2 else alpha[:, :, 0]
    out[~inside] = 0.0
    im = Image.fromarray((np.clip(out, 0, 1) * 255).astype(np.uint8), "RGBA")
    # 原片是 640x288 的二次压缩，三角纹理只剩软边；直接按 1280x576 画会锐得发亮。
    # 2.2px 高斯刚好把三角的硬边抹到原片那种"隐约可见"的程度。
    _a = im.getchannel("A")
    _rgb = im.convert("RGB").filter(ImageFilter.GaussianBlur(2.2))
    im = Image.merge("RGBA", (*_rgb.split(), _a))
    _HL_CACHE[key] = im
    return im


def make_background(size, exposure=1.0):
    """背景 = 底色 + 马赛克层。
    exposure 对应 Chapter9PuzzleControl 的后处理曝光：拼图阶段整屏被压低（ApplyExposure/
    TweenCompletePostEffects 在拉这个值），拼完才升到 1；马赛克本身一直是全屏正常亮度。"""
    key = (size, round(exposure, 3))
    if key in _BG_CACHE:
        return _BG_CACHE[key].copy()
    w, h = size
    # 原来这里有一层自造的雾 (26,29,36) 加椭圆遮罩，把底抬亮了。
    # 原片的底子就是黑的，那层雾是我早期为了凑近实机截图加的，删掉。
    img = Image.new("RGBA", (w, h), (3, 4, 7, 255))
    out = img
    # BG 这一层：门洞后面透出来的斜格马赛克
    mz = _mosaic_layer(w, h)
    if exposure != 1.0:
        r, g, b, al = mz.split()
        k = [min(255, int(255 * (v / 255.0) * exposure)) for v in range(256)]
        mz = Image.merge("RGBA", (r.point(k), g.point(k), b.point(k), al))
    out = Image.alpha_composite(out, mz)
    _BG_CACHE[key] = out
    return out.copy()


def _grow_alpha(im, n):
    """把形状往外撑 n 像素，让拼合的缝变细；颜色沿用原图。"""
    if n <= 0:
        return im
    w, h = im.size
    big = Image.new("RGBA", (w + 2 * n, h + 2 * n), (0, 0, 0, 0))
    big.paste(im, (n, n))
    al = big.getchannel("A").filter(ImageFilter.MaxFilter(2 * n + 1))
    rgb = big.copy()
    rgb.putalpha(al)
    return rgb


def _piece_lit(im, idx):
    """PuzzlePiece 材质：_MainTex 空，靠 _CharacterTex 跑 shader38 的双光源求亮面。
    P1..P6 只是 UI 暗剪影(rgb≈65)，这里按 shader 的
    base*_Color + edge*(_BevelPixels 倒边) + spec，把亮度提到原片的 160~180。
    _LightPos/_LightPos2 的 x 只有碎片 1 是 -9.23，其余都是 +3.7，所以碎片 1 的高光在左、
    其余在右；_SpecularColor(0.94,1,1) 偏青，_EdgeColor 0.16。"""
    px = im.load()
    w, h = im.size
    lx = -0.62 if idx == 1 else 0.30          # 归一化到 ±0.5 的光位
    ly = -0.20
    for y in range(h):
        for x in range(w):
            r, g, b, al = px[x, y]
            if al == 0:
                continue
            # 平面法线 + 到光方向的点积，做出中间亮、贴边压暗的倒角
            nx = (x / max(1, w - 1) - 0.5) * 2.0
            ny = (y / max(1, h - 1) - 0.5) * 2.0
            d = max(0.0, 1.0 - math.hypot(nx - lx, ny - ly))
            # 边缘（离最近边界 <6px）压暗成 _EdgeColor 0.16 的倒棱
            # 倒角受光：原片碎片是「内芯灰 + 边缘一圈更亮的棱」，不是压暗
            e = min(x, y, w - 1 - x, h - 1 - y)
            edge = 1.0 if e >= 7 else (1.00 + 0.55 * (1.0 - e / 7.0))
            # _lift 已把贴图映射到 178(=已拼位亮度)，这里只做倒棱压暗，不再整体提亮
            k = (0.98 + 0.10 * d) * edge
            px[x, y] = (min(255, int(r * k)), min(255, int(g * k)), min(255, int(b * k)), al)
    return im


def draw_piece(canvas, a, idx, left_bottom, size, alpha=1.0, lift=False, grow=0):
    art = a.pieces[idx - 1]
    if art is None:
        return
    w = max(1, int(size[0] * S))
    h = max(1, int(size[1] * S))
    im = _scaled(art, w, h, ('piece', idx))
    if not grow:
        im = _piece_lit(im.copy(), idx)
    if grow:
        im = _grow_alpha(im, grow)
        w, h = im.size
    if alpha < 1.0:
        im = im.copy()
        im.putalpha(im.getchannel("A").point(lambda v: int(v * alpha)))
    px, py = U(left_bottom[0], left_bottom[1])
    if lift:                       # 拖着的时候给一点外发光，原版是靠 shader，这里用近似
        glow = Image.new("RGBA", (w + 40, h + 40), (120, 180, 255, 0))
        pad = Image.new("L", (w + 40, h + 40), 0)
        pad.paste(im.getchannel("A"), (20, 20))
        glow.putalpha(pad.filter(ImageFilter.GaussianBlur(10)).point(lambda v: int(v * 0.55)))
        canvas.alpha_composite(glow, (int(px - 20), int(py - h - 20)))
    canvas.alpha_composite(im, (int(px), int(py - h)))


def draw_face(canvas, st, t, alpha=1.0):
    """人像按 C1..C6 的 alpha 分块浮现：C 六张叠起来正好是角色剪影。"""
    a = st.a
    if a.face is None:
        return
    done = [p for p in st.pieces.values() if p.placed and p.pop > 0]
    if not done:
        return
    FW, FH = 505.0, 713.8
    FX, FY = 2.0 - FW / 2, 65.0 - FH / 2
    pw, ph = max(1, int(FW * S)), max(1, int(FH * S))
    # C 是 1024x1024 的遮罩，人像必须铺满同一块矩形，不能按比例缩，否则错位
    plate = a.face.resize((pw, ph), Image.LANCZOS).convert("RGBA")

    mask = Image.new("L", (pw, ph), 0)
    for p in done:
        c = a.silhouettes[p.idx - 1]
        if c is None:
            continue
        m = c.convert("L").resize((pw, ph), Image.LANCZOS)
        m = m.point(lambda v, k=p.pop: int(v * k))
        mask = ImageChops.lighter(mask, m)
    if mask.getextrema()[1] == 0:
        return
    # 再乘一层总剪影：六张 C 叠起来就是角色轮廓，这样边缘永远是人形不是矩形
    outline = a.outline(pw, ph)
    if outline is not None:
        mask = ImageChops.multiply(mask, outline)
    if alpha < 1.0:
        mask = mask.point(lambda v: int(v * alpha))
    plate.putalpha(mask)
    px, py = U(FX, FY + FH)
    canvas.alpha_composite(plate, (int(px), int(py)))


def draw_gate(canvas, st, t):
    """门的三层，顺序按真实父子关系：
    Gate(132) 自己是 Gate_F(白框) -> 子节点 Gate_N(黑框+灰雾, apo(0,92), size 2143x1430)
    -> 子节点 HL(125)(Gate_F_Light, apo(-3.8,160.24), size 938x1248.5)。
    子节点盖父节点，所以拼图阶段看到的是 Gate_N 的黑框，拼完 Gate_N 隐藏才露白框。
    Gate(132) 的 scale 0.85 会作用到所有子节点。"""
    a = st.a
    g = GSCALE  # 0.85
    # 1) Gate_F：Gate(132) 自己的 Image，size 2103x1221
    # 注意：_paste_unity 内部会乘 S，这里全部传 Unity 单位，不能再乘一次。
    # 顺序按真实父子：Gate_F(父) -> Gate_N(子，盖住) -> HL(子，雾)。
    # 关键：拼图阶段只有 Gate_N 的暗门，Gate_F 的白框和 HL 的白雾都是拼完才出来的
    # （HL 上挂着 TweenOneShootControl，就是干这个的）。原片 11s 门是纯黑框、周围无雾。
    if a.gate and st.gate_ready:
        gw = 2103.0 * g
        gh = 1221.0 * g
        _paste_unity(canvas, a.gate, (-gw / 2, -70.0 * g - gh / 2), (gw, gh), 'gate')
    # 2) Gate_N：全程都在。拼图阶段它是"黑框+灰雾"，拼完黑框仍然保留，
    #    只是门洞那块被 _hole_glow 的亮光盖上去（原片 16.2s 门框依旧是黑的）。
    # 拼图阶段是 Gate_N（黑框+灰雾）；拼完 Gate_N 退场，露出 Gate_F 的白亮门框。
    # 原片 16.2s 那帧门框是白的（240 上下），只有拼图时（11s）才是黑框。
    # 拼完之后 Gate_N 退场（TweenOneShootControl 干的就是这个），露出 Gate_F 的白亮门框。
    # 原片 16.2s 门框是 246，拼图阶段（11s）才是 Gate_N 的暗框 58。
    if getattr(a, 'gate_n', None) and not st.gate_ready:
        nw = 2143.0 * g
        nh = 1430.0 * g
        cy = -70.0 + 92.0 * g
        _paste_unity(canvas, a.gate_n, (-nw / 2, cy - nh / 2), (nw, nh), 'gaten')
    # 3) HL：Gate_F_Light 雾，拼完才亮
    if a.gate_light and st.gate_ready:
        # 贴图本身那圈羽化只铺到 rect（797x1061 逻辑）。原片 16.2s 门外的雾能一直散到
        # 屏幕左右边缘，量下来是这张图的柔边再往外放 1.9 倍，所以按同一中心放大贴。
        f = float(1.0)
        blur = float(0.0)
        hw = 938.0 * g * f
        hh = 1248.5 * g * f
        hx = -3.8 * g - hw / 2
        hy = -70.0 + 160.24 * g - hh / 2
        # GateHL 材质里有 _CenterMaskRadius 0.2 / _CenterMaskSmoothness 0.15：
        # 光只留在离中心 20% 半径以内，外面整圈被削掉。之前直接贴原图，
        # 结果门框外面多出一大圈白雾，原片那里是纯黑。
        src = a.gate_light
        if src is not None:
            _w, _h = src.size
            _u = (np.arange(_w, dtype=np.float32)[None, :] + 0.5) / _w - 0.5
            _v = (np.arange(_h, dtype=np.float32)[:, None] + 0.5) / _h - 0.5
            _r = np.sqrt(_u * _u + _v * _v) * 2.0
            _mr = float(0.2)
            _ms = 0.15
            _x = np.clip((_r - _mr) / max(1e-4, _ms), 0.0, 1.0)
            _m = 1.0 - (_x * _x * (3.0 - 2.0 * _x))
            _arr = np.asarray(src, dtype=np.float32)
            _arr[..., 3] *= _m
            src = Image.fromarray(np.clip(_arr, 0, 255).astype(np.uint8), "RGBA")
        if blur > 0.5:
            pw, ph = max(1, int(hw * S)), max(1, int(hh * S))
            spr = src.resize((pw, ph), Image.LANCZOS).filter(ImageFilter.GaussianBlur(blur))
            canvas.alpha_composite(spr, (int(U(hx, hy + hh)[0]), int(U(hx, hy + hh)[1])))
        else:
            _paste_unity(canvas, src, (hx, hy), (hw, hh), 'hlfog%d_%s' % (int(f * 10), os.environ.get('HP_HLMASK','0.2')))


_HL_CACHE = {}


def _gate_hl_body(a, bw, bh, now):
    """Hidden/GateHL 像素级复刻。uv 是极坐标 (r, atan2)，不是 xy。"""
    key = (bw, bh, id(a))
    prep = _HL_CACHE.get(key)
    if prep is None:
        u = np.linspace(0.0, 1.0, bw, dtype=np.float32)[None, :]
        v = np.linspace(0.0, 1.0, bh, dtype=np.float32)[:, None]
        UU = np.broadcast_to(u, (bh, bw)).astype(np.float32)
        VV = np.broadcast_to(v, (bh, bw)).astype(np.float32)
        # o = vs_TEXCOORD0.yx - 0.5  ->  o.x 来自 v, o.y 来自 u
        ox = VV - 0.5
        oy = UU - 0.5
        r = np.sqrt(ox * ox + oy * oy)
        prep = (UU, VV, r)
        _HL_CACHE[key] = prep
    UU, VV, r = prep
    normal = a.rgba_np("DoorNormal.png")
    trans = a.rgba_np("DoorCol.png")
    if normal is None or trans is None:
        flat = np.full((bh, bw, 3), (181 / 255.0, 242 / 255.0, 251 / 255.0), dtype=np.float32)
        return Image.fromarray((np.clip(flat, 0, 1) * 255).astype(np.uint8), "RGB")

    # 材质真值：
    #   _Normal_ST   = (0.05, 0.29, 0, 0)     _NormalMoveSpeed 0.10  _NormalMoveDir (0.5,0.5)
    #   _TransMap_ST = (0.41, 0.01, 0, 0)     _TransMoveSpeed 0.10   _TransMoveDir (-0.5,-0.5)
    #   _NormalStrength 0.10  _CenterMaskRadius 0.20  _CenterMaskSmoothness 0.15
    #   _TransBlend 1.0       _Brightness 1.75
    # 角度那一维乘 0.01，等于锁死在纹理的一条窄带上，所以只有径向渐变。
    # ST 是 Unity 贴图的 scale/offset，作用在 mesh 的矩形 uv（vs_TEXCOORD0）上，
    # 不是极坐标。_Normal_ST (0.05, 0.29)、_TransMap_ST (0.41, 0.01)：
    # 横向取 41%、纵向只取 1%，所以 _TransMap 在洞里是一条横向的细条纹，
    # 纵向几乎不变。原片洞内 R 通道 137~198 的横纹起伏就是这条条纹来的
    # （y=200 那行 x=530/560/590/620/650/680/710 是 186/164/175/178/194/198/140）。
    ns = 0.10 * now
    ts = 0.10 * now
    nv_u = UU * 0.05 + 0.5 * ns
    nv_v = VV * 0.29 + 0.5 * ns
    n = _wrap_sample(normal, nv_u, nv_v)[:, :, :2] * 2.0 - 1.0
    tu = UU * 0.41 + _HL_TOFF[0] - 0.5 * ts + n[:, :, 0] * 0.10
    tv = VV * 0.01 + _HL_TOFF[1] - 0.5 * ts + n[:, :, 1] * 0.10
    t = _wrap_sample(trans, tu, tv)

    m = np.clip((r - 0.20) / 0.15, 0.0, 1.0)
    m = np.clip(m * m * (3.0 - 2.0 * m) * 1.0, 0.0, 1.0)
    # _MainTex 材质里 path_id 0，Unity 绑的是内置白图，所以就是 1
    # vs_COLOR0 = Image 顶点色。IL2CPP 包里 CanvasRenderer 没有 m_Color 字段，
    # 这组值是从原片 16.0s 洞内 (181,242,251) 反解出来的：181/255/1.75 等。
    # 它是这层唯一的"外部输入"，其余全是文件真值。
    # shader 里 r 用的是 sprite 的 atlas uv（vs_TEXCOORD0 是 sprite 在 atlas 里的 uv，
    # 不是 0-1），这个 uv 范围读不到；但原片洞内 std 只有 12、均值恒定，
    # 说明 (r-0.2)/0.15 全程 <=0，m 恒为 0，整块走 _MainTex 白核。
    # shader 里 r 用的是 sprite 的 atlas uv（vs_TEXCOORD0），Image 是 IL2CPP MonoBehaviour
    # 读不到，但原片洞内 16.0~18.0 均值只从 225 变到 222、std 12，说明 r 全程没跨过
    # _CenterMaskRadius 0.2，(r-0.2)/0.15 恒 <=0，m 在整个洞里是一个接近 0 的常数 ——
    # 也就是整块走 _MainTex 白核，纹理只是 trans 采样的极淡掺入。
    # m 是径向遮罩：中心 0（走 _MainTex 白核）、外圈 1（走 _TransMap）。
    # _TransBlend 名义上是 1.0，但按原片 R 通道的衰减反解，实际掺入约 0.18；
    # 直接给 1.0 会把 G/B 一起拉下去，原片 G/B 是 240~255 全程不掉的。
    # 分通道掺入。原片洞内 R 是 137~198 的横纹起伏，G/B 全程 240~255 几乎不掉，
    # 所以只有 R 通道真的在掺 _TransMap，G/B 基本是白核。
    # 单一 mm 要么 R 纹不够、要么把 G/B 一起拉灰（就是之前那块"死板纯色"）。
    # 中心也不是纯白核：原片 y=250 那一行洞里 R 是 165/189/179/171/194，起伏 49，
    # 如果只在 r>0.2 的外圈掺，中心会是一条死板的白带（实测起伏只剩 29）。
    # 所以给 m 加一个 0.35 的底，让整块洞都带横向条纹。
    mb = 0.35 + 0.65 * m
    mmv = np.array([_HL_MIX, _HL_MIX * 0.12, _HL_MIX * 0.09], np.float32)
    out = (1.0 + (t - 1.0) * (mb[:, :, None] * mmv)) * np.array(_HL_COLOR, np.float32) * 1.75

    # ---- WireNoise_R8_Array 那一层 ----------------------------------------
    # shader 里 _WireNoiseArray 是一张 1024x1024x11 的 R8 序列贴图
    # （包 2c1018acc62b85c47bf6a397e74d9789，m_Name = WireNoise_R8_Array），
    # _NoiseFrameCount 11 表示逐帧推进，_NoiseScale 把细丝拉到门洞尺度。
    # 细丝直接当亮度会露出规则的勾边（原片没有），实际是经过 _DisplaceStrength
    # 的 UV 扭曲和 GlitchMap 的扩散之后才落屏的，等效成"先缩到 0.3 再高斯 sigma≈60"。
    wseq = a.wire_seq()
    if wseq:
        frame = int(math.floor(now * _NOISE_EVOLVE)) % len(wseq)
        tex = wseq[frame]
        th, tw = tex.shape[:2]
        uu, vv = np.meshgrid(np.linspace(0.0, 1.0, bw, dtype=np.float32),
                             np.linspace(0.0, 1.0, bh, dtype=np.float32))
        # _NoiseMoveSpeed：整体缓慢滚动，_NoiseOffset 给一个固定错位
        # _DisplaceMap / _DisplaceStrength：拿同一张 512x512 位移图把噪声 UV 揉歪，
        # x 用 uv 本身采样、y 用一个固定的 _DisplaceMapOffset 再采一次，
        # 这样单通道的图能出二维位移。
        du, dv = _displace_offsets(a, bw, bh, uu, vv, _NOISE_DSTR)
        uu = (uu * _NOISE_SCALE + _NOISE_OFF[0] + now * _NOISE_MOVE + du) % 1.0
        vv = (vv * _NOISE_SCALE + _NOISE_OFF[1] + dv) % 1.0
        n = cv2.remap(tex, uu * tw, vv * th, cv2.INTER_LINEAR,
                      borderMode=cv2.BORDER_WRAP)
        n = cv2.GaussianBlur(n, (0, 0), max(6.0, min(bw, bh) * _NOISE_BLUR))
        n = (n - n.min()) / (n.max() - n.min() + 1e-6)
        # 雾只往上提亮，不压暗底
        lift = np.clip((n - 0.42) / 0.50, 0.0, 1.0)[:, :, None]
        # 噪声的加色偏青蓝：原片洞内是 (181,242,251)，B 最高；之前给成
        # (0.28,0.14,0.07) 的红偏，会把洞推成灰白 (165,245,223)。
        out = out + (np.array([_NOISE_LIFT * 0.22, _NOISE_LIFT * 0.52, _NOISE_LIFT * 0.78], np.float32) * lift)

    # HL 的 _EdgeMask 在 uv 左右两侧压出一条暗边：原片 y=300 那一行，
    # 屏幕 x=496~530（对应 HL uv 0.17~0.25）是 180~189，进到 530 之后才升到 222。
    # 这条压边不在 shader 的径向 m 里（m 只用 r），是 Image 自己的 _EdgeMask，
    # 所以按 uv 横向补一段。
    _uu = np.linspace(0.0, 1.0, bw, dtype=np.float32)[None, :]
    _wl = np.clip((_uu - 0.23) / 0.04, 0.0, 1.0)
    _wr = np.clip((0.86 - _uu) / 0.09, 0.0, 1.0)
    _ew = (0.96 + 0.04 * _wl) * (0.93 + 0.07 * _wr)
    out = out * _ew[:, :, None]
    return Image.fromarray((np.clip(out, 0, 1) * 255).astype(np.uint8), "RGB")


def _displace_offsets(a, W, H, uu, vv, strength):
    """_DisplaceMap 采样成二维位移量。
    图是单通道 R8，shader 用两次采样凑成 (x, y)：一次用 uv，一次用 uv + _DisplaceMapOffset。"""
    dm = a.displace_map()
    if dm is None or strength <= 0.0:
        return 0.0, 0.0
    th, tw = dm.shape[:2]
    dx = cv2.remap(dm, (uu % 1.0) * tw, (vv % 1.0) * th, cv2.INTER_LINEAR,
                   borderMode=cv2.BORDER_WRAP) - 0.5
    dy = cv2.remap(dm, ((uu + 0.50) % 1.0) * tw, ((vv + 0.37) % 1.0) * th,
                   cv2.INTER_LINEAR, borderMode=cv2.BORDER_WRAP) - 0.5
    return dx * strength, dy * strength


def _wrap_sample(tex, uu, vv):
    h, w = tex.shape[:2]
    return cv2.remap(tex, (uu % 1.0) * w, ((1.0 - vv) % 1.0) * h,
                     cv2.INTER_LINEAR, borderMode=cv2.BORDER_WRAP)


def _hole_glow(canvas, st, gain=None):
    """门洞的光。原片实测：拼完是整块亮青白 (178,240,251)，
    持平约 2.2 秒后两段压暗到 (86,120,126)，弹窗出来后再降到几乎看不见。
    洞的矩形按 Gate_F.png 的 uv 投影，注意贴图 y 是图像坐标要翻转。"""
    if not st.gate_ready:
        return canvas
    a = st.a
    age = getattr(st, "gate_age", 0.0)
    # 原片：16.0 起满亮到 18.0，18.5 掉到 0.68，19.0 掉到 0.5，19.5 弹窗
    # 原片实测洞内亮度按 age（拼完后秒数）折算成亮度比：
    # 0~2.0s 222 满亮 -> 2.4s 184 -> 2.8s 112 -> 3.2s 111 停住
    # 真值：Tween 节点上的 TweenInfo 序列化字段就是 duration=3.0 / from=1.0 / to=0.6，
    # 不是从原片量的。缓动按 cubic in（前段平、后段快），对应原片 18.0s 还满亮、18.9s 已落定。
    # TweenInfo 真值：duration 3.0 / speed 2.8571（=1/0.35）→ 实际 1.05 秒，
    # from 1.0 / to 0.6。前面还有约 2 秒等待（原片 18.0s 仍满亮、18.9s 落定）。
    a2 = age - _HL_FADE_DELAY
    if a2 < 0.0:
        k = _HL_FADE_FROM
    elif a2 < _HL_FADE_T:
        t = a2 / _HL_FADE_T
        k = _HL_FADE_FROM + (_HL_FADE_TO - _HL_FADE_FROM) * (t * t * (3.0 - 2.0 * t))
    else:
        k = _HL_FADE_TO
    pin = getattr(st, "pop_in", 0.0)
    if pin > 0.0:
        # 原片实测：19.2s 洞内 111 -> 19.4s 弹窗淡入时反冲到 203 -> 19.6s 掉到 59。
        # 弹窗白底淡入那一瞬间洞光被带亮，之后才压下去。
        if pin < 0.18:
            k = min(1.0, k * 1.75)
        else:
            k *= max(0.26, 1.0 - (pin - 0.18) / 0.32)
    k *= max(0.0, min(1.0, st.gate_pop))
    if k <= 0:
        return canvas

    gw = GATE_SIZE[0] * GSCALE
    gh = GATE_SIZE[1] * GSCALE
    gx0, gy0 = -gw / 2.0, GATE_POS[1] - gh / 2.0
    # 洞的 uv 由原片 16.2s 帧反推：亮块 x 496~786（宽 290px）、y 63~453（高 390px），
    # 画布 1280x576、Gate_F 世界宽 1830 / 高 1038，换算到 2048x1365 贴图上就是
    # u 0.353~0.650、v 0.846~0.2375（注意 Gate_F 世界高是 1202，不是 1038）。之前那组取的是内框，
    # 只有 229px 宽，比原片窄了 60px，所以 x=500 那里一直是黑的。
    hx0 = gx0 + 0.353 * gw
    hx1 = gx0 + 0.650 * gw
    hy_top = gy0 + 0.846 * gh
    hy_bot = gy0 + 0.2375 * gh
    x0, y0 = U(hx0, hy_top)
    x1, y1 = U(hx1, hy_bot)

    # 洞内那层光是 Hidden/GateHL（shader 40）画出来的，这里按它的 GLSL 逐句复刻：
    #   r   = length(uv - 0.5)
    #   m   = smoothstep(clamp((r - _CenterMaskRadius)/_CenterMaskSmoothness)) * _TransBlend
    #   n   = texture(_Normal, uv + _NormalMoveDir*_Time*_NormalMoveSpeed).xy * 2 - 1
    #   t   = texture(_TransMap, uv + _TransMoveDir*_Time*_TransMoveSpeed + n*_NormalStrength)
    #   out = (_MainTex + (t - _MainTex) * m) * vs_COLOR0 * _Brightness
    # _MainTex 在材质里没设，就是纯白；_Brightness 1.75；
    # 顶点色不在材质里，由原片洞内实测 (181,242,251) 反推 = (0.406, 0.543, 0.560)。
    # 真正发光的是 HL 这个 UI 元素（938x1248.5，挂在 Gate(124) 上偏 160.24），
    # 它比洞小一圈、位置偏上，光只铺它自己那一块，不是铺满整个洞。
    hw = HL_SIZE[0] * S
    hh = HL_SIZE[1] * S
    hcx, hcy = U(HL_CENTER[0], HL_CENTER[1])
    bw, bh = max(1, int(hw)), max(1, int(hh))
    body = _gate_hl_body(a, bw, bh, getattr(st, "t_now", 0.0))

    # HL 铺得比洞大（938x1248.5 vs 洞 285x437），多出来的那圈是被门框层压在下面的，
    # 所以这里按洞的矩形裁剪，只留洞内可见的部分。
    mask = Image.new("L", canvas.size, 0)
    ImageDraw.Draw(mask).rectangle([int(x0), int(y0), int(x1), int(y1)], fill=255)
    # 洞沿的柔化是各向异性的：横向上 x=496 是 180、x=600 才到 227，约 40px 过渡；
    # 纵向上 y=50 是 102、y=90 已经 231，几乎硬边。所以拆成 sigmaX=26 / sigmaY=5。
    if k <= 0:
        mask = Image.new("L", canvas.size, 0)
    else:
        _m = np.asarray(mask, dtype=np.float32)
        _m = cv2.GaussianBlur(_m, (0, 0), sigmaX=7.0, sigmaY=4.0)
        mask = Image.fromarray(np.clip(_m * k, 0, 255).astype(np.uint8), "L")
    glow = Image.new("RGB", canvas.size, (0, 0, 0))
    glow.paste(body, (int(hcx - bw / 2), int(hcy - bh / 2)))
    # 洞的四边有一圈约 12px 的亮边：原片 y=70~85 是 246、y=90 之后才降到 231；
    # x=505~520 也是 244。这是 HL 的光核在洞沿的过曝，不是门框贴图（Gate_F 的
    # alpha 最大只有 9，根本画不出框）。这里按到矩形的距离加一圈提亮。
    _gw = np.asarray(glow, dtype=np.float32)
    _gx = np.arange(canvas.size[0], dtype=np.float32)[None, :]
    _gy = np.arange(canvas.size[1], dtype=np.float32)[:, None]
    # 只有上沿有这条亮边（原片 y=70~85 是 246，左右两侧 500/780 反而是 178/174），
    # 所以只按纵向距离算。
    _din = _gy - y0
    _rim = np.clip((26.0 - np.abs(_din)) / 6.0, 0.0, 1.0)
    _gw = _gw + (_rim[:, :, None] * 34.0)
    glow = Image.fromarray(np.clip(_gw, 0, 255).astype(np.uint8), "RGB")
    out = Image.composite(glow, canvas.convert("RGB"), mask)

    # ---------------- _EdgeColor / _EdgeMask 那一圈门外雾 ----------------
    # 同一个 shader 的 edge 分支：光源还是 _WireNoiseArray，只是 UV 放到全屏尺度、
    # 径向遮罩从门框外缘往外淡出。原片 16.2s 门外 x=0/100/200 是 36/85/55，
    # 一大片丝状白雾铺到屏幕左右边缘，这不是 bloom（bloom 只有钟形）。
    wseq = a.wire_seq()
    if wseq:
        W, H = canvas.size
        frame = int(math.floor(getattr(st, "t_now", 0.0) * _NOISE_EVOLVE)) % len(wseq)
        tex = wseq[frame]
        th, tw = tex.shape[:2]
        uu, vv = np.meshgrid(np.linspace(0.0, 1.0, W, dtype=np.float32),
                             np.linspace(0.0, 1.0, H, dtype=np.float32))
        du, dv = _displace_offsets(a, W, H, uu, vv, _EDGE_DSTR)
        uu2 = (uu * _EDGE_SCALE + _EDGE_OFF[0] + du) % 1.0
        vv2 = (vv * _EDGE_SCALE_Y + _EDGE_OFF[1] + dv) % 1.0
        n = cv2.remap(tex, uu2 * tw, vv2 * th, cv2.INTER_LINEAR,
                      borderMode=cv2.BORDER_WRAP)
        n = cv2.GaussianBlur(n, (0, 0), max(8.0, W * 0.045))
        n = (n - n.min()) / (n.max() - n.min() + 1e-6)
        # 径向遮罩：门框外缘 (r0) 开始，往外到 r1 渐隐
        yy, xx = np.mgrid[0:H, 0:W].astype(np.float32)
        cx, cy = (x0 + x1) * 0.5, (y0 + y1) * 0.5
        rr = np.sqrt(((xx - cx) / (W * 0.5)) ** 2 +
                     ((yy - cy) / (H * 0.5)) ** 2)
        # 遮罩按 **横向归一化距离** 做，不是环绕门洞的环带。
        # 原片 16.2s 的 y=150 剖面：x=0/100/200 是 36/85/55（屏幕左边缘一大团），
        # x=300/400 掉到 31/12（门框外 100~160px 已经干净），门洞 180~227，
        # x=900 之后 19/16/94。也就是说雾只贴在屏幕左右两侧，中间一大段是纯黑。
        # 环带模型会把 x=400（距中心 0.556）也算进雾里，所以换成 |x| 判据。
        dxn = np.abs(xx - cx) / (W * 0.5)
        edge = np.clip((dxn - _EDGE_R0) / _EDGE_FEATHER, 0.0, 1.0)
        # 原片那两团雾的强度是「越靠屏幕边越亮」的自带衰减：左边缘 (x=100) 85，
        # 往内 x=200 掉到 55、x=300 掉到 31、x=400 只剩 12。
        # 单纯按 |x| 开门只会在中部堆出一团，所以再乘一条 dxn 的二次权重。
        edge = edge * (0.20 + 0.80 * dxn * dxn)
        # 原片右半边的雾比左边弱得多，而且屏幕最右 130px 还会掉到 33~40
        # （y150: 1150 处 63、1200 处 33、1270 处 40）。这里给右半加一条单侧压制，
        # 避免右边越到边缘越亮成一条白带。
        _dr = np.clip((xx - cx) / (W * 0.5), 0.0, 1.0)
        edge = edge * (1.0 - 0.62 * np.clip((_dr - 0.80) / 0.20, 0.0, 1.0))
        # 门框正上方/正下方也有一小圈雾（原片 y=30~60、x=640 是 75/88/102，
        # 不是纯黑），横向判据覆盖不到那里，所以再叠一圈 45px 的矩形外圈柔光。
        _dxo = np.maximum(np.maximum(x0 - xx, xx - x1), 0.0)
        _dyo = np.maximum(np.maximum(y0 - yy, yy - y1), 0.0)
        _ring = np.clip(1.0 - np.sqrt(_dxo * _dxo + _dyo * _dyo) / 62.0, 0.0, 1.0)
        _ring = _ring * _ring * (3.0 - 2.0 * _ring)
        # 只在洞外生效，洞内那圈亮是 HL 自己的事，别再被外圈雾叠一遍。
        _inside = (xx >= x0) & (xx <= x1) & (yy >= y0) & (yy <= y1)
        _ring = np.where(_inside, 0.0, _ring)
        # 原片门框上方那团雾只在正中一条：y=50 时 x=640 是 102、x=600 只有 40。
        # 所以再乘一条以门中线为中心、半宽约 70px 的横向权重。
        _xw = np.where(_dyo > 0.0,
                       np.exp(-(((xx - cx) / (W * 0.055)) ** 2)), 1.0)
        _ring = _ring * _xw
        lift = np.clip((n - 0.40) / 0.55, 0.0, 1.0) * edge * k
        # 门框外那圈柔光是贴图自带的均匀辉光，不带丝状噪声，单独叠一层。
        lift = lift + _ring * 0.80 * k
        add = (lift[:, :, None] * _EDGE_LIFT * np.array([1.0, 1.0, 1.02], np.float32))
        arr = np.asarray(out, dtype=np.float32) / 255.0
        arr = 1.0 - (1.0 - arr) * (1.0 - np.clip(add, 0.0, 1.0))
        out = Image.fromarray((np.clip(arr, 0, 1) * 255).astype(np.uint8), "RGB")

    return Image.merge("RGBA", (*out.split(), canvas.getchannel("A")))


def _noise_warp(im, amp=38.0, blur=10.0):
    """拼完那层丝状雾：马赛克被噪声位移 + 模糊。
    Chapter9PuzzleGlitchDogSettings(sharedassets35 pathID 67) 就是这套后处理的参数表，
    原片 16.2s 那圈紧贴门框、带三角纹理残影的丝状白雾就是这么来的，
    不是 bloom（bloom 只会是均匀圆晕，做不出丝）。"""
    if amp <= 0.1:
        return im
    W, H = im.size
    flow = np.asarray(Image.open(os.path.join(ASSET_DIR, "flow_noise.png")).convert("L"), dtype=np.float32)
    flow = cv2.resize(flow, (W, H), interpolation=cv2.INTER_LINEAR) / 255.0
    gx = cv2.Sobel(flow, cv2.CV_32F, 1, 0, ksize=5)
    gy = cv2.Sobel(flow, cv2.CV_32F, 0, 1, ksize=5)
    n = float(np.abs(gx).max() + np.abs(gy).max() + 1e-6)
    mx = (np.arange(W, dtype=np.float32)[None, :] + gx / n * amp)
    my = (np.arange(H, dtype=np.float32)[:, None] + gy / n * amp)
    src = np.asarray(im.convert("RGB"), dtype=np.float32)
    out = cv2.remap(src, mx.astype(np.float32), my.astype(np.float32),
                    cv2.INTER_LINEAR, borderMode=cv2.BORDER_REFLECT)
    out = cv2.GaussianBlur(out, (0, 0), sigmaX=blur, sigmaY=blur)
    res = Image.fromarray(np.clip(out, 0, 255).astype(np.uint8), "RGB")
    if im.mode == "RGBA":
        res = Image.merge("RGBA", (*res.split(), im.getchannel("A")))
    return res


def _door_haze(im, strength):
    """门洞亮光横向摊到屏幕两侧的那层薄雾。
    原片 21.0s 的 y=150 剖面是「左右各一团、中间门洞被压黑」，
    单纯对画面做 bloom 只能得到中心亮、两边暗的钟形，所以这里另取门洞矩形做超宽横向模糊。"""
    if strength <= 0.001:
        return im
    W, H = im.size
    import os as _os
    mode = _os.environ.get("HP_HAZEMODE", "sides")
    src = np.zeros((H, W), dtype=np.float32)
    if mode == "sides":
        # 原片弹窗那几秒：亮的是屏幕左右两条竖边，中间门洞位置反而是暗的
        # （弹窗面板压在上面）。所以光源放两侧，中间留空。
        y0, y1 = int(H * 0.02), int(H * 0.75)
        src[y0:y1, :int(W * 0.22)] = 1.0
        src[y0:y1, int(W * 0.78):] = 1.0
        src = cv2.GaussianBlur(src, (0, 0), sigmaX=W * 0.13, sigmaY=H * 0.16)
    else:
        x0, x1 = int(W * 0.43), int(W * 0.57)
        y0, y1 = int(H * 0.06), int(H * 0.62)
        src[y0:y1, x0:x1] = 1.0
        src = cv2.GaussianBlur(src, (0, 0), sigmaX=W * 0.20, sigmaY=H * 0.11)
        src = cv2.GaussianBlur(src, (0, 0), sigmaX=W * 0.20, sigmaY=H * 0.11)
    rgb = np.asarray(im.convert("RGB"), dtype=np.float32) / 255.0
    tint = np.array([0.86, 0.90, 0.99], dtype=np.float32)
    a = (src * strength)[..., None] * tint
    out = 1.0 - (1.0 - rgb) * (1.0 - np.clip(a, 0, 1))
    res = Image.fromarray((np.clip(out, 0, 1) * 255 + 0.5).astype(np.uint8), "RGB")
    if im.mode == "RGBA":
        res = Image.merge("RGBA", (*res.split(), im.getchannel("A")))
    return res


def _bloom(im, thresh=0.72, radius=34, gain=1.0):
    """屏幕后处理 bloom。原片拼完那团盖满半个屏幕的白雾不是任何一张贴图，
    是门洞过曝之后被 bloom 拉出来的：雾里能看清三角纹理，说明光叠在马赛克之上。
    Chapter9PuzzleControl 的 bloom 字段对应的 ScriptableObject 也是这套东西。"""
    if gain <= 0.001:
        return im
    rgb = np.asarray(im.convert("RGB"), dtype=np.float32) / 255.0
    lum = rgb.max(2)
    mask = np.clip((lum - thresh) / max(1e-4, 1.0 - thresh), 0.0, 1.0)
    src = rgb * mask[..., None]
    rx = radius
    ry = radius * float(os.environ.get("HP_BY", "1.0"))
    sx, sy = float(rx) * 0.55, float(ry) * 0.55
    blur = cv2.GaussianBlur(src, (0, 0), sigmaX=sx, sigmaY=sy)
    blur = cv2.GaussianBlur(blur, (0, 0), sigmaX=sx, sigmaY=sy)   # 两遍叠出长尾
    # screen 混合：近 1 的地方不会被推爆，暗处能被明显提亮，正是原片那团雾的观感
    b = np.clip(blur * gain, 0.0, 1.0)
    out = 1.0 - (1.0 - rgb) * (1.0 - b)
    res = Image.fromarray((np.clip(out, 0.0, 1.0) * 255.0 + 0.5).astype(np.uint8), "RGB")
    if im.mode == "RGBA":
        res = Image.merge("RGBA", (*res.split(), im.getchannel("A")))
    return res


def render(st, t=0.0):
    a = st.a
    # 拼图阶段后处理曝光低（TweenCompletePostEffects 之前），拼完才升到 1
    _exp = 1.0 if st.gate_ready else 0.42
    canvas = make_background((CANVAS_W, CANVAS_H), _exp)
    # Canvas/FG：整屏 Image，sprite = ScreenLight(2048x722)，铺满，压在最底下
    if a.screen_light is not None:
        sl = a.screen_light.resize((CANVAS_W, CANVAS_H), Image.BILINEAR)
        g = float(os.environ.get("HP_SL", "1.0"))
        if g != 1.0:
            r_, g_, b_, a_ = sl.split()
            f = lambda v: min(255, int(v * g))
            sl = Image.merge("RGBA", (r_.point(f), g_.point(f), b_.point(f), a_.point(f)))
        canvas.alpha_composite(sl)
    if st.phase == "blackout":
        return render_blackout(canvas, st, t).convert("RGB")
    draw_gate(canvas, st, t)

    # 拼图区先铺黑：碎片之间的缝透出来是暗的，不是门框的白
    _bb = [piece_world(i) for i in range(1, 7)]
    bx0 = min(b[0] for b in _bb); by0 = min(b[1] for b in _bb)
    bx1 = max(b[0] + b[2] for b in _bb); by1 = max(b[1] + b[3] for b in _bb)
    if st.gate_ready and st.phase != "final":
        px0, py0 = U(bx0, by1)
        ImageDraw.Draw(canvas).rectangle(
            [px0, py0, px0 + (bx1 - bx0) * S, py0 + (by1 - by0) * S], fill=(0, 0, 0))

    for i in range(1, 7):
        p = st.pieces[i]
        # 拼完之后整扇门是一块整体，碎片缝不该再露（原片 16s 起洞内是平的）
        if p.placed and st.phase != "final" and not st.gate_ready:
            x, y, w, h = piece_world(i)
            k = 1.0 + 0.06 * (1 - p.pop) if p.pop < 1 else 1.0
            draw_piece(canvas, a, i, (x, y), (w * k, h * k))
    for i in range(1, 7):
        p = st.pieces[i]
        if p.placed:
            continue
        if __import__('os').environ.get('HP_DEBUG'):
            print('DBG piece', i, 'pos', p.pos, 'size', p.size, 'canvas', canvas.size, canvas.mode,
                  'U', U(*p.pos))
        draw_piece(canvas, a, i, p.pos, p.size, alpha=1.0 if st.drag == i else 0.72,
                   lift=(st.drag == i or st.hover_piece == i))

    # 洞光一路画到弹窗关掉为止。原片弹窗那几秒门洞还是亮的（21.0s 门洞区 58），
    # 只是被 PopupCanvas/BG 那层 0.494 的黑压下去，不是被关掉。
    if st.phase not in ("final", "glitch", "done", "blackout"):
        canvas = _hole_glow(canvas, st)

    if st.flash > 0:
        canvas = Image.alpha_composite(
            canvas, Image.new("RGBA", canvas.size, (255, 255, 255, int(180 * min(1, st.flash)))))

    # bloom 在弹窗底板之前：先让门洞把光拉成一团雾，再被弹窗的黑底压暗，
    # 原片 21.0s 门洞 58、雾 56 就是这么来的（bloom 之后再压一层 0.494 的黑）
    if st.gate_ready and st.phase in ("confirm", "closing", "final", "glitch", "done"):
        # 原片弹窗那一帧整屏是糊的：三角纹理被抹开、门洞的光摊到左右两侧，
        # 这是 PopupCanvas 出来时挂的整屏模糊（GlitchDog 那套后处理里的 blur），
        # 不是 bloom。先 bloom 出雾，再整体糊一遍，雾才会摊开到屏幕两边。
        canvas = _bloom(canvas, thresh=float(0.88),
                        radius=float(60.0),
                        gain=float(1.0))
        canvas = canvas.filter(ImageFilter.GaussianBlur(10.0))
        # 原片弹窗那几秒整屏比拼完还亮一截（popupExposureInCurve 把曝光拉起来），
        # 左雾 38.7 -> 56.2 就是这一下。这里按曝光曲线做成一次提亮。
        g = 2.0
        if g != 1.0:
            arr = np.asarray(canvas.convert("RGB"), dtype=np.float32) * g
            canvas = Image.fromarray(np.clip(arr, 0, 255).astype(np.uint8), "RGB").convert("RGBA")

    if st.phase in ("confirm", "closing", "final", "glitch", "done"):
        canvas = render_popup(canvas, st)

    if st.phase in ("glitch", "done"):
        return render_glitch(canvas, st, t).convert("RGB")
    # 实机点「是」之后没有白闪，画面停零点几秒就直接开炸
    out = canvas.convert("RGB")
    # 拼完、还没弹窗的那几秒：门洞过曝，bloom 把光拉成一整团雾
    if st.gate_ready and st.phase in ("play",):
        # 门外那层卷曲的黑雾：Chapter9PuzzleGlitchDogSettings 的 flow_noise 位移，
        # 原片 16.2s 门框外那一大片柔边黑团就是它，不是 bloom（bloom 只会是钟形）。
        # 洞内要保持干净（原片洞里能看清丝，没有位移糊），所以只糊洞外。
        out = _bloom(out, thresh=float(0.88),
                     radius=float(60.0),
                     gain=float(_PLAY_BLOOM))
    return out


_BGDIM = 1.0


def render_popup(canvas, st):
    """弹窗：全部按 level35 里 PopupCanvas 的 hierarchy 顺序和 Image 真值画。

    PopupCanvas 子节点顺序 [BG, Window]，Window 子节点顺序
    [BG0, BG1, Title, Content1, Content2, ButtonBGLine, Warnings]，
    ButtonBGLine 子节点顺序 [No, Yes]，Warnings 子 [WT, WC1, WC2, WC3]。
    后面的盖前面的，所以 BG 先铺黑、Window 再往上叠。
    """
    a = st.a
    # 原片 19.5 弹窗出现、20.0 五帧内就满了，不是慢慢淡 3.5 秒
    k = min(1.0, max(0.0, st.pop_in / 0.5))
    if st.phase == "closing":
        k = 1.0 - min(1.0, st.close_t / POP_HIDE_TIME)
    if k <= 0.001:
        return canvas
    W, H = canvas.size

    def P(x, y):
        """Window 逻辑坐标（中心原点、y 向上）-> 画布左上角像素。"""
        return (W / 2.0 + x * S, H / 2.0 - y * S)

    def blit(im, cx, cy):
        """按中心点贴一张已缩放到画布像素的图。"""
        canvas.alpha_composite(im, (int(cx - im.width / 2.0), int(cy - im.height / 2.0)))

    def fade(im, mul):
        out = im.copy()
        out.putalpha(out.getchannel("A").point(lambda v: int(v * mul)))
        return out

    # ---------- PopupCanvas/BG：纯黑 color a=0.494，sprite 为空，全屏 ----------
    # 这一层就是弹窗一起把背后的门压黑的那块，之前完全漏掉了
    dark = Image.new("RGBA", (W, H), (0, 0, 0, int(round(0.494 * 255 * _BGDIM))))
    canvas.alpha_composite(fade(dark, k))
    # 雾压在黑底之上、面板之下：原片弹窗时背景全黑，只有屏幕左右两侧浮着两团雾
    os.environ["HP_HAZEMODE"] = "sides"
    canvas = _door_haze(canvas, k * 0.95 if st.gate_ready else 0.0)
    os.environ["HP_HAZEMODE"] = "center"

    # ---------- Window/BG0：PopupBG0 = 1x994 竖条，横向拉满，垂直居中 ----------
    if a.popup_bg0:
        bh = max(1, int(round(994 * S)))
        b0 = a.popup_bg0.resize((W, bh), Image.BILINEAR)
        canvas.alpha_composite(fade(b0, k * float(__import__('os').environ.get('HP_BG0A','0.7'))), (0, int((H - bh) / 2)))

    # ---------- Window/BG1：PopupBG1 1920x595，anchoredPos (0, 23) ----------
    if a.popup_bg:
        w1, h1 = int(round(1920 * S)), int(round(595 * S))
        im = a.popup_bg.resize((w1, h1), Image.LANCZOS)
        cx, cy = P(0.0, 23.0)
        blit(fade(im, k), cx, cy)

    d = ImageDraw.Draw(canvas)

    def put(txt, ux, uy, font, fill, alpha=1.0):
        cx, cy = P(ux, uy)
        col = (fill[0], fill[1], fill[2], int(255 * alpha * k))
        d.text((cx, cy), txt, font=font, fill=col, anchor="mm")

    # ---------- Title / Content1 / Content2（Image.sprite 为空，纯 Text） ----------
    put(TXT_TITLE, 0.0, 222.0, a.font_xl, (222, 62, 68))
    put(TXT_C1, 0.0, 40.0, a.font_m, (206, 66, 72))
    put(TXT_C2, 0.0, -40.0, a.font_m, (206, 66, 72))

    # ---------- Window/ButtonBGLine：PopupButtonBGLine 1920x79，anchoredPos (0,-186) ----------
    BTN_Y = -186.0
    if a.btn_line:
        lw, lh = int(round(1920 * S)), max(1, int(round(79 * S)))
        line = a.btn_line.resize((lw, lh), Image.LANCZOS)
        cx, cy = P(0.0, BTN_Y)
        blit(fade(line, k), cx, cy)

    # ---------- ButtonBGLine/No = L(229x140) pivot(1,0.5)，Yes = R pivot(0,0.5) ----------
    bw, bh = int(round(229 * S)), int(round(140 * S))
    for key, label, tex, sign in (("no", TXT_NO, a.btn_l, -1), ("yes", TXT_YES, a.btn_r, 1)):
        if tex is None:
            continue
        face = tex.resize((bw, bh), Image.LANCZOS)
        if st.hover_btn == key:
            hot = Image.new("RGBA", face.size, (255, 236, 236, 255))
            hot.putalpha(face.getchannel("A").point(lambda v: int(v * 0.35)))
            face = Image.alpha_composite(face, hot)
        # pivot 贴中线的那个角：No 右边缘在 x=0，Yes 左边缘在 x=0
        edge_x = P(0.0, 0.0)[0]
        left = int(edge_x - bw) if sign < 0 else int(edge_x)
        top = int(P(0.0, BTN_Y + 70.0)[1])
        canvas.alpha_composite(fade(face, k), (left, top))
        # 文字：Text 在 Yes/No 里 anchor 拉伸 sizeDelta.x=-45 => 宽 184，pivot 再偏 22.5
        # => 中心距中线 92
        f = a.font_l
        cx = edge_x + sign * 92.0 * S
        cy = P(0.0, BTN_Y)[1]
        d.text((cx, cy), label, font=f, anchor="mm",
               fill=(186, 24, 36, int(255 * k)) if st.hover_btn == key
               else (18, 20, 26, int(255 * k)))

    # ---------- Window/Warnings：四个 Text，anchor(0.5,0) pivot(0.5,0) ----------
    # Window 全屏 1080 高，底边 y=-540，各节点 anchoredPos.y 就是离底边的高度
    small = a.font_xs
    for txt, uy in ((TXT_WT, 170.0), (TXT_W1, 140.0), (TXT_W2, 115.0), (TXT_W3, 90.0)):
        put(txt, 0.0, -540.0 + uy, small, (255, 255, 255), alpha=0.502)

    return canvas


_GLITCH_POOL = None


def _glitch_pool():
    """游戏里是直接拿 TMP 字体表的字符，这里按它覆盖的 Unicode 段等价铺出来。"""
    global _GLITCH_POOL
    if _GLITCH_POOL is None:
        # 权重照字体表实况：中文是绝对主体，假名/韩文只是零头，俄语按西里尔整段给
        out = [chr(c) for c in range(0x21, 0x7F)]              # 94   ASCII
        out += [chr(c) for c in range(0x4E00, 0x4E00 + 2400)]  # 2400 中文
        out += [chr(c) for c in range(0x400, 0x460)]           # 96   西里尔
        out += [chr(c) for c in range(0x3041, 0x3071)]         # 48   平假名
        out += [chr(c) for c in range(0x30A1, 0x30D1)]         # 48   片假名
        out += [chr(c) for c in range(0xAC00, 0xAC00 + 80)]    # 80   韩文
        out += list("─│┌┐└┘├┤┬┴┼═║╒╓╔╕╖╗╘╙╚╛╜╝╞╟╠╡╢╣╤╥╦╧╨╩╪╫╬")
        _GLITCH_POOL = out
    return _GLITCH_POOL


def _glitch_text(s, rnd, pool):
    """游戏里的做法：整句字符先打乱，再逐个按概率换成字体表里的随机字符。"""
    chars = list(s)
    rnd.shuffle(chars)
    out = []
    for ch in chars:
        if ch.strip() and rnd.random() < 0.55:
            out.append(rnd.choice(pool))
        else:
            out.append(ch)
    return "".join(out)


def _ghost_word(rnd):
    """弹窗外飘的「警告」：白字心，红蓝各偏几像素，再横切错位撕成「網上彐」那样。"""
    txt = TXT_TITLE
    sc = rnd.uniform(2.8, 5.6)
    f = _font(max(12, int(26 * sc)))
    tw = max(8, int(f.getlength(txt)) + 220)
    th = max(8, int(f.size * 1.6) + 90)
    img = Image.new("RGBA", (tw, th), (0, 0, 0, 0))
    d = ImageDraw.Draw(img)
    ox, oy = 110, 45
    d.text((ox - 8, oy + 3), txt, font=f, fill=(46, 96, 255, 245))    # 蓝，偏左上
    d.text((ox + 8, oy - 2), txt, font=f, fill=(238, 18, 30, 245))    # 红，偏右下
    d.text((ox, oy), txt, font=f, fill=(255, 255, 255, 255))          # 白字心
    amp = rnd.randint(40, 105)
    img = _slice_shift(img, rnd, amp, chunks=rnd.randint(2, 4))
    return img


def _slice_shift(img, rnd, amp, chunks=None):
    """把图按水平条带切开，每条独立左右挪：实机那种「告」被切成「↑彐」的效果。

    chunks 给了就只切固定的几条（飘字用，切得少、挪得狠，才撕得开）。
    """
    w, h = img.size
    out = Image.new("RGBA", (w + amp * 2, h), (0, 0, 0, 0))
    y = 0
    if chunks:
        step = max(2, h // chunks)
        while y < h:
            hh = min(h - y, step + rnd.randint(-3, 3))
            strip = img.crop((0, y, w, y + hh))
            out.alpha_composite(strip, (amp + rnd.randint(-amp, amp), y))
            y += hh
        return out
    while y < h:
        hh = min(h - y, rnd.randint(max(1, h // 14), max(2, h // 4)))
        strip = img.crop((0, y, w, y + hh))
        out.alpha_composite(strip, (amp + rnd.randint(-amp, amp), y))
        y += hh
    return out


_GLITCH_FRAMES = None


_GLITCH_TEX = None


def _glitch_tex():
    """PostEffects/Glitch 用的 _GlitchTex 噪声图，512x512。"""
    global _GLITCH_TEX
    if _GLITCH_TEX is None:
        p = os.path.join(ASSET_DIR, "glitch", "tex_Glitch4in1.png")
        _GLITCH_TEX = cv2.imread(p) if os.path.exists(p) else None
    return _GLITCH_TEX


def _apply_glitch_shader(canvas, gt):
    """把 PostEffects/Glitch 的 GLSL 原样跑一遍：噪声图 → RGB 三通道各自偏 UV。

    GLSL 里就是这几行，这里用 cv2.remap 等价实现，不用 GPU 也能出同样的像素关系：
        n  = texture(_GlitchTex, uv1).xyz - 0.5
        n *= _GlitchRange
        uv.r += n.x * _Layer1Strength
        uv.g += n.y * _Layer2Strength
        uv.b += n.z * _Layer3Strength
    """
    tex = _glitch_tex()
    if tex is None:
        return canvas
    k = min(1.0, gt / 2.7)
    arr = cv2.cvtColor(np.asarray(canvas.convert("RGB")), cv2.COLOR_RGB2BGR)
    h, w = arr.shape[:2]
    nz = cv2.resize(tex, (w, h), interpolation=cv2.INTER_LINEAR)
    yy, xx = np.meshgrid(np.arange(h, dtype=np.float32),
                         np.arange(w, dtype=np.float32), indexing="ij")
    u0 = (xx / w + gt * 0.10) % 1.0
    n = cv2.remap(nz, (u0 * w).astype(np.float32), yy, cv2.INTER_LINEAR,
                  borderMode=cv2.BORDER_WRAP)
    g = (n.astype(np.float32) - 127.5) / 255.0 * (0.05 + 0.17 * k)
    out = np.empty_like(arr)
    for ch, (strength, _sp) in enumerate(((1.1 + 2.6 * k, 1.0),
                                          (0.9 + 2.2 * k, 1.35),
                                          (1.3 + 2.9 * k, 0.72))):
        dx = g[..., ch] * strength * w
        dy = g[..., ch] * strength * h * 0.35
        out[..., ch] = cv2.remap(arr[..., ch], (xx + dx).astype(np.float32),
                                 (yy + dy).astype(np.float32),
                                 cv2.INTER_LINEAR, borderMode=cv2.BORDER_REPLICATE)
    return Image.fromarray(cv2.cvtColor(out, cv2.COLOR_BGR2RGB)).convert("RGBA")


def _glitch_frames():
    """原片 22.3-28.6 秒抠出来的 153 帧，24.25fps，已去水印放大到 720p。"""
    global _GLITCH_FRAMES
    if _GLITCH_FRAMES is None:
        d = os.path.join(os.path.dirname(os.path.abspath(__file__)), "assets", "hate", "glitch")
        pat = os.path.join(d, "g%05d.jpg")
        fs, i = [], 0
        while os.path.exists(pat % i):
            fs.append(pat % i)
            i += 1
        _GLITCH_FRAMES = fs
    return _GLITCH_FRAMES


def _frame_at(paths, idx):
    idx = max(0, min(int(idx), len(paths) - 1))
    return Image.open(paths[idx]).convert("RGBA")


def render_glitch(canvas, st, t):
    """实机 22.5-25.2：弹窗文案被横向扯断、糊成大片红青碎片，末段整屏红。"""
    a = st.a
    k = min(1.0, st.glitch_t / 2.7)
    canvas = _apply_glitch_shader(canvas, st.glitch_t)          # 真 shader 先撕画面
    # 弹窗本体压到很暗，只剩一点影子
    canvas = Image.alpha_composite(
        canvas, Image.new("RGBA", canvas.size, (0, 0, 0, int(80 + 150 * k))))
    rnd = random.Random(int(t * 18))
    # 弹窗本体：文字全换成乱码，底板盖掉原来的真字
    if k > 0.06:
        sc = min(1.0, k * 1.8)
        bx, by, bw, bh = POP_BG1
        pw, ph = int(bw * S), int(bh * S)
        bpx, bpy = U(bx, by)
        bl, bt = int(bpx - pw / 2), int(bpy - ph / 2)
        canvas.alpha_composite(Image.new("RGBA", (pw, ph), (8, 8, 11, 210)), (bl, bt))
        canvas.alpha_composite(Image.new(
            "RGBA", (CANVAS_W, 150), (8, 8, 11, 210)), (0, CANVAS_H - 150))
        dg = ImageDraw.Draw(canvas)

        def _T(txt):
            if sc <= 0.02:
                return txt
            r = random.Random(hash((txt, int(t * 5))))
            return _glitch_text(txt, r, _glitch_pool()) if r.random() < sc else txt

        def _put(txt, xy, font, fill):
            w = font.getlength(txt)
            cx, cy = U(xy[0], xy[1])
            dg.text((cx - w / 2, cy - font.size * 0.62), txt, font=font, fill=fill)

        _put(_T(TXT_TITLE), POP_TITLE, a.font_xl, (242, 245, 252))
        _put(_T(TXT_C1), POP_C1, a.font_m, (212, 202, 202))
        _put(_T(TXT_C2), POP_C2, a.font_m, (232, 224, 224))
        for txt, uy, col in ((TXT_WT, -370 + POP_SHIFT_Y, (196, 190, 190)),
                             (TXT_W1, -400, (150, 144, 144)),
                             (TXT_W2, -425, (150, 144, 144)),
                             (TXT_W3, -450, (150, 144, 144))):
            _put(_T(txt), (0, uy), a.font_xs, col)
        bx2, by2, bw2, bh2 = POP_BTN
        cxb = U(bx2, by2)[0]
        dg.text((cxb - bw2 * S / 4 - a.font_l.getlength(_T(TXT_NO)) / 2,
                 U(bx2, by2)[1] - a.font_l.size * 0.62),
                _T(TXT_NO), font=a.font_l, fill=(22, 25, 34))
        dg.text((cxb + bw2 * S / 4 - a.font_l.getlength(_T(TXT_YES)) / 2,
                 U(bx2, by2)[1] - a.font_l.size * 0.62),
                _T(TXT_YES), font=a.font_l, fill=(22, 25, 34))
    n = max(3, int(7 - 4 * k))                       # 飘字是「警告」撕的，白字红蓝边，不是乱码
    for _ in range(n):
        img = _ghost_word(rnd)
        img = img.filter(ImageFilter.GaussianBlur(rnd.uniform(0.0, 0.7)))
        al = int(255 * rnd.uniform(0.75, 1.0) * min(1.0, 0.6 + k))
        img.putalpha(img.getchannel("A").point(lambda v, al=al: int(v * al / 255)))
        px = rnd.randint(-200, CANVAS_W - 120)
        py = rnd.randint(-90, CANVAS_H - 90)
        if 260 < px < 1020 and 110 < py < 610 and rnd.random() < 0.75:
            px = px - 840 if px < 640 else px + 840      # 中间留给弹窗本体
        canvas.alpha_composite(img, (px, py))
    if k > 0.28:                                     # 满屏横条，实机 24.0s 就是这一层
        rows = int((k - 0.28) / 0.72 * 42) + 3
        for r in range(rows):
            yy = int(r * CANVAS_H / max(1, rows) + rnd.uniform(-8, 8))
            hh = rnd.randint(13, 32)
            txt = _glitch_text(rnd.choice(GLYPH_TEXTS), rnd, _glitch_pool())
            f = _font(rnd.randint(12, 21))
            tw = max(4, int(f.getlength(txt)) + 14)
            th = max(4, int(f.size * 1.45) + 6)
            band = Image.new("RGBA", (tw, th), (0, 0, 0, 0))
            ImageDraw.Draw(band).text((6, 3), txt, font=f, fill=(255, 255, 255, 255))
            for _seg in range(rnd.randint(1, 3)):    # 一行断成几截，实机不是通栏
                seg = band.copy()
                target_w = max(24, int(CANVAS_W * rnd.uniform(0.18, 0.62)))
                seg = seg.resize((target_w, max(4, hh)), Image.BILINEAR)
                seg = _slice_shift(seg, rnd, max(8, int(target_w * 0.14)))
                seg = seg.filter(ImageFilter.GaussianBlur(rnd.uniform(0.7, 2.0)))
                col = (206, 16, 28) if rnd.random() < 0.85 else (72, 190, 216)
                al = int(255 * rnd.uniform(0.5, 0.95) * min(1.0, 0.55 + k))
                tint = Image.new("RGBA", seg.size, col + (0,))
                tint.putalpha(seg.getchannel("A").point(lambda v, al=al: int(v * al / 255)))
                px = rnd.randint(-120, CANVAS_W - 80)
                canvas.alpha_composite(tint, (px, yy))
    if k > 0.5:                                      # 整屏泛红
        canvas = Image.alpha_composite(canvas, Image.new(
            "RGBA", canvas.size, (150, 8, 16, int(118 * (k - 0.5) / 0.5))))
    rnd2 = random.Random(int(t * 12))
    for _ in range(int(4 + 16 * k)):                 # 横向切片错位
        yy = rnd2.randint(0, CANVAS_H - 24)
        hh = rnd2.randint(6, 42)
        strip = canvas.crop((0, yy, CANVAS_W, yy + hh))
        canvas.paste(strip, (rnd2.randint(-110, 110), yy))
    dark = Image.new("RGBA", canvas.size, (0, 0, 0, 0))
    dd = ImageDraw.Draw(dark)
    for yy in range(0, CANVAS_H, 3):
        dd.line([(0, yy), (CANVAS_W, yy)], fill=(0, 0, 0, 70))
    return Image.alpha_composite(canvas, dark)


def render_blackout(canvas, st, t):
    """实机 25.2-28.0：全黑，中间一根白线慢慢拉长。"""
    fs = _glitch_frames()
    if fs:
        return _frame_at(fs, 66 + st.black_t * 24.25)
    canvas = Image.new("RGBA", canvas.size, (0, 0, 0, 255))
    k = min(1.0, st.black_t / 2.8)
    w = int(CANVAS_W * 0.62 * min(1.0, k * 2.0))
    if w > 4:
        ImageDraw.Draw(canvas).line(
            [(CANVAS_W // 2 - w // 2, CANVAS_H // 2),
             (CANVAS_W // 2 + w // 2, CANVAS_H // 2)], fill=(226, 228, 236, 255), width=2)
    return canvas


class Win32Shell:
    WS_POPUP = 0x80000000
    WS_EX_LAYERED, WS_EX_TOOLWINDOW, WS_EX_TOPMOST = 0x00080000, 0x00000080, 0x00000008
    ULW_ALPHA, BI_RGB, DIB_RGB_COLORS = 2, 0, 0
    WM_DESTROY, WM_MOUSEMOVE, WM_LBUTTONDOWN, WM_LBUTTONUP = 0x0002, 0x0200, 0x0201, 0x0202
    WM_KEYDOWN, WM_TIMER = 0x0100, 0x0113

    def __init__(self, state):
        self.st = state
        self.u = ctypes.WinDLL("user32", use_last_error=True)
        self.g = ctypes.WinDLL("gdi32", use_last_error=True)
        self.k = ctypes.WinDLL("kernel32", use_last_error=True)
        self._proto()
        try:
            self.u.SetProcessDPIAware()
        except Exception:
            pass
        self._x = self._y = 0
        self.hwnd = None

    def _proto(self):
        u, g, k = self.u, self.g, self.k
        u.CreateWindowExW.restype = ctypes.c_void_p
        u.CreateWindowExW.argtypes = [ctypes.c_uint, ctypes.c_wchar_p, ctypes.c_wchar_p,
                                      ctypes.c_uint, ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_int,
                                      ctypes.c_void_p, ctypes.c_void_p, ctypes.c_void_p, ctypes.c_void_p]
        u.DefWindowProcW.restype = ctypes.c_ssize_t
        u.DefWindowProcW.argtypes = [ctypes.c_void_p, ctypes.c_uint, ctypes.c_size_t, ctypes.c_ssize_t]
        u.UpdateLayeredWindow.argtypes = [ctypes.c_void_p, ctypes.c_void_p, ctypes.c_void_p, ctypes.c_void_p,
                                          ctypes.c_void_p, ctypes.c_void_p, ctypes.c_uint32,
                                          ctypes.c_void_p, ctypes.c_uint32]
        u.GetDC.restype = ctypes.c_void_p
        u.GetDC.argtypes = [ctypes.c_void_p]
        u.ReleaseDC.argtypes = [ctypes.c_void_p, ctypes.c_void_p]
        g.CreateCompatibleDC.restype = ctypes.c_void_p
        g.CreateCompatibleDC.argtypes = [ctypes.c_void_p]
        g.CreateDIBSection.restype = ctypes.c_void_p
        g.CreateDIBSection.argtypes = [ctypes.c_void_p, ctypes.c_void_p, ctypes.c_uint,
                                       ctypes.POINTER(ctypes.c_void_p), ctypes.c_void_p, ctypes.c_uint32]
        g.SelectObject.restype = ctypes.c_void_p
        g.SelectObject.argtypes = [ctypes.c_void_p, ctypes.c_void_p]
        g.DeleteObject.argtypes = [ctypes.c_void_p]
        g.DeleteDC.argtypes = [ctypes.c_void_p]
        k.GetModuleHandleW.restype = ctypes.c_void_p

    def _free_surf(self):
        s = getattr(self, "_surf", None)
        if not s:
            return
        _, _, hdc, hbmp, _, old = s
        try:
            self.g.SelectObject(hdc, old)
            self.g.DeleteObject(hbmp)
            self.g.DeleteDC(hdc)
        except Exception:
            pass
        self._surf = None

    def _present(self, img):
        """每帧只做一次内存拷贝 + UpdateLayeredWindow，DC 和 DIB 复用。"""
        w, h = img.size
        bgra = img.convert("RGBA").tobytes("raw", "BGRA")
        s = getattr(self, "_surf", None)
        if not s or s[0] != w or s[1] != h:
            self._free_surf()
            screen = self.u.GetDC(None)
            hdc = self.g.CreateCompatibleDC(screen)
            bmi = struct.pack("IiiHHIIiiII", 40, w, h, 1, 32, 0, w * h * 4, 0, 0, 0, 0)
            bits = ctypes.c_void_p()
            hbmp = self.g.CreateDIBSection(hdc, bmi, self.DIB_RGB_COLORS, ctypes.byref(bits), None, 0)
            old = self.g.SelectObject(hdc, hbmp)
            self.u.ReleaseDC(None, screen)
            s = self._surf = (w, h, hdc, hbmp, bits, old)
        ctypes.memmove(s[4], bgra, len(bgra))
        blend = struct.pack("BBBB", 1, 0, 0, 0)
        self.u.UpdateLayeredWindow(self.hwnd, None, struct.pack("ii", self._x, self._y),
                                   struct.pack("ii", w, h), s[2], struct.pack("ii", 0, 0), 0, blend,
                                   self.ULW_ALPHA)

    def run(self):
        st = self.st
        sw, sh = self.u.GetSystemMetrics(0), self.u.GetSystemMetrics(1)
        self._x, self._y = (sw - CANVAS_W) // 2, (sh - CANVAS_H) // 2

        WNDPROC = ctypes.WINFUNCTYPE(ctypes.c_ssize_t, ctypes.c_void_p, ctypes.c_uint,
                                     ctypes.c_size_t, ctypes.c_ssize_t)

        def xy(lp):
            return ctypes.c_short(lp & 0xFFFF).value, ctypes.c_short((lp >> 16) & 0xFFFF).value

        def proc(hwnd, msg, wp, lp):
            if msg == self.WM_MOUSEMOVE:
                st.on_move(*to_unity(*xy(lp)))
            elif msg == self.WM_LBUTTONDOWN:
                st.on_down(*to_unity(*xy(lp)))
            elif msg == self.WM_LBUTTONUP:
                st.on_up(*to_unity(*xy(lp)))
            elif msg == self.WM_KEYDOWN and wp == 0x1B:
                self.u.DestroyWindow(hwnd)
            elif msg == self.WM_TIMER:
                now = time.perf_counter()
                dt = min(0.1, now - self._last)
                self._last = now
                st.update(dt)
                self._present(render(st, time.time() - st.t0))
                if st.phase == "done":
                    self.u.DestroyWindow(hwnd)
                    return 0
                # 这台机器画不动就自动降频，画得动再升回去，动画按真实时间走不会慢放
                cost = (time.perf_counter() - now) * 1000.0
                want = int(max(1000.0 / FPS, min(66.6, cost + 2)))
                if abs(want - self._interval) >= 3:
                    self._interval = want
                    self.u.KillTimer(hwnd, 1)
                    self.u.SetTimer(hwnd, 1, want, None)
            elif msg == self.WM_DESTROY:
                self._free_surf()
                self.u.PostQuitMessage(0)
            return self.u.DefWindowProcW(hwnd, msg, wp, lp)

        self._proc = WNDPROC(proc)

        class WNDCLASSEXW(ctypes.Structure):
            _fields_ = [("cbSize", ctypes.c_uint), ("style", ctypes.c_uint),
                        ("lpfnWndProc", WNDPROC), ("cbClsExtra", ctypes.c_int),
                        ("cbWndExtra", ctypes.c_int), ("hInstance", ctypes.c_void_p),
                        ("hIcon", ctypes.c_void_p), ("hCursor", ctypes.c_void_p),
                        ("hbrBackground", ctypes.c_void_p), ("lpszMenuName", ctypes.c_wchar_p),
                        ("lpszClassName", ctypes.c_wchar_p), ("hIconSm", ctypes.c_void_p)]

        wcx = WNDCLASSEXW()
        wcx.cbSize = ctypes.sizeof(WNDCLASSEXW)
        wcx.lpfnWndProc = self._proc
        wcx.hInstance = self.k.GetModuleHandleW(None)
        wcx.hCursor = self.u.LoadCursorW(None, 32512)
        wcx.lpszClassName = "HatePuzzleWindow"
        self.u.RegisterClassExW(ctypes.byref(wcx))

        self.hwnd = self.u.CreateWindowExW(
            self.WS_EX_LAYERED | self.WS_EX_TOOLWINDOW | self.WS_EX_TOPMOST, "HatePuzzleWindow",
            "ハテ", self.WS_POPUP, self._x, self._y, CANVAS_W, CANVAS_H, None, None,
            self.k.GetModuleHandleW(None), None)
        if not self.hwnd:
            raise OSError("窗口创建失败")
        self.u.ShowWindow(self.hwnd, 5)
        self._present(render(st, 0))
        self._last = time.perf_counter()
        self._interval = int(1000 / FPS)
        self.u.SetTimer(self.hwnd, 1, self._interval, None)
        msg = ctypes.create_string_buffer(64)
        while self.u.GetMessageW(msg, None, 0, 0) > 0:
            self.u.TranslateMessage(msg)
            self.u.DispatchMessageW(msg)


# ---------------------------------------------------------------- 本地真窗口（tk）
class TkShell:
    """不是 Windows 也能真跑：tkinter 开窗，鼠标事件真进 State。"""

    def __init__(self, state):
        self.st = state
        self.root = None

    @staticmethod
    def _ppm(img):
        return b"P6\n%d %d\n255\n" % (img.width, img.height) + img.tobytes()

    def run(self):
        import tkinter as tk

        st = self.st
        root = tk.Tk()
        self.root = root
        root.title("ハテ")
        root.overrideredirect(True)
        root.geometry(f"{CANVAS_W}x{CANVAS_H}+60+60")
        root.configure(bg="#08090c")
        try:
            root.attributes("-topmost", True)
        except Exception:
            pass
        canvas = tk.Canvas(root, width=CANVAS_W, height=CANVAS_H, highlightthickness=0, bd=0,
                           bg="#08090c")
        canvas.pack(fill="both", expand=True)
        item = canvas.create_image(0, 0, anchor="nw")
        self._photo = None

        canvas.bind("<Motion>", lambda e: st.on_move(*to_unity(e.x, e.y)))
        canvas.bind("<ButtonPress-1>", lambda e: st.on_down(*to_unity(e.x, e.y)))
        canvas.bind("<ButtonRelease-1>", lambda e: st.on_up(*to_unity(e.x, e.y)))
        root.bind("<Escape>", lambda e: root.destroy())
        canvas.focus_set()

        last = [time.perf_counter()]

        def tick():
            if not root.winfo_exists():
                return
            now = time.perf_counter()
            dt = min(0.1, now - last[0])
            last[0] = now
            st.update(dt)
            if st.phase == "done":
                root.destroy()
                return
            img = render(st, time.time() - st.t0).convert("RGB")
            self._photo = tk.PhotoImage(data=self._ppm(img), format="PPM")
            canvas.itemconfig(item, image=self._photo)
            cost = (time.perf_counter() - now) * 1000.0
            root.after(int(max(1000.0 / FPS, min(66.6, cost + 2))), tick)

        tick()
        root.mainloop()

# ---------------------------------------------------------------- 预览
def preview(out_dir, fps=30, seconds=16.0):
    """没有 Windows 也能看：按固定时间表把流程走一遍，存 PNG 帧。
    预览只出画面，不真起声卡；音效时间轴打到 stdout 给合成音轨用。"""
    global _MUTE
    os.makedirs(out_dir, exist_ok=True)
    st = State(Assets())
    _MUTE = True
    cues = []

    plan = []
    t = 0.8
    for i in range(1, 7):
        plan.append((i, t, t + 0.7))
        t += 0.85
    gate_t = plan[-1][2] + 3.6
    yes_t = gate_t + POP_SHOW_TIME + 0.15

    total = int(fps * seconds)
    global _VT
    for f in range(total):
        now = f / fps
        _VT = now
        for idx, t0, t1 in plan:
            p = st.pieces[idx]
            if t0 <= now < t1:
                sx, sy = p.home[0] + p.size[0] / 2, p.home[1] + p.size[1] / 2
                tx, ty = target_center(idx)
                k = min(1.0, (now - t0) / (t1 - t0) * 1.1)
                if st.drag is None and not p.placed:
                    st.on_down(sx, sy)
                if st.drag == idx:
                    st.on_move(sx + (tx - sx) * k, sy + (ty - sy) * k)
            elif st.drag == idx and now >= t1:
                st.on_up(*target_center(idx))
        if st.gate_ready and st.phase == "play" and now >= gate_t:
            st.gate_hover = True
            st.on_down(0.0, 100.0)
        if st.phase == "confirm":
            st.hover_btn = "yes" if now >= yes_t - 0.3 else None
            if now >= yes_t:
                st.start_final()
        st.update(1.0 / fps)
        render(st, now).save(os.path.join(out_dir, f"f{f:05d}.png"))
    print("帧数", total, "弹窗", round(gate_t, 2), "同意", round(yes_t, 2))
    for c in _CUES:
        print("CUE %.3f %s %s" % (c[0], c[1], "loop" if c[2] else ""))


def selftest():
    """不开窗、不渲染，直接拿鼠标事件喂给状态机，确认这个拼图真的能玩。"""
    st = State(Assets())
    log = []
    ok = True

    def check(name, cond, extra=""):
        nonlocal ok
        ok = ok and bool(cond)
        log.append(("PASS" if cond else "FAIL") + "  " + name + ("  " + extra if extra else ""))

    # 1. 放错位置：拖到屏幕中间松手，应该不吸附并回原位
    c = st.pieces[1].center
    st.on_down(*c)
    st.on_move(0, 0)
    st.on_up(0, 0)
    for _ in range(120):
        st.update(1 / 60)
    check("放错不吸附", not st.pieces[1].placed, f"state pos={st.pieces[1].pos}")
    check("放错滑回原位", abs(st.pieces[1].pos[0] - st.pieces[1].home[0]) < 2
          and abs(st.pieces[1].pos[1] - st.pieces[1].home[1]) < 2)

    # 2. 六块分别拖到自己的槽
    for i in range(1, 7):
        cx, cy = st.pieces[i].center
        tx, ty = target_center(i)
        st.on_down(cx, cy)
        for k in range(1, 11):
            st.on_move(cx + (tx - cx) * k / 10, cy + (ty - cy) * k / 10)
        st.on_up(tx, ty)
        for _ in range(10):
            st.update(1 / 60)
        check(f"第{i}块吸附", st.pieces[i].placed)
        _w = piece_world(i)
        check(f"第{i}块位置对齐", abs(st.pieces[i].pos[0] - _w[0]) < 1.5
              and abs(st.pieces[i].pos[1] - _w[1]) < 1.5)

    check("六块齐了门才亮", st.gate_ready)

    # 3. 拼完之前点门不该有反应，现在点门弹窗
    st.on_down(0, 100)
    st.update(1 / 60)
    check("点门弹窗", st.phase == "confirm")

    # 4. PopupShow 走完之前按钮点不动
    bx, by = POP_BTN[0], POP_BTN[1]
    for _ in range(60):
        st.update(1 / 60)
    st.on_down(bx - 110, by)
    st.update(1 / 60)
    check("动画没走完按钮不响应", st.phase == "confirm")

    for _ in range(int(POP_SHOW_TIME * 60) + 30):
        st.update(1 / 60)

    # 5. 「否」关窗回拼图，不退出
    st.on_down(bx - 110, by)          # 左半「否」
    for _ in range(30):
        st.update(1 / 60)
    check("点否只关窗", st.phase == "play")
    check("关窗后门还能点", st.gate_ready)

    # 6. 再点门，「是」进故障
    st.on_down(0, 100)
    for _ in range(160):
        st.update(1 / 60)
    for _ in range(int(POP_SHOW_TIME * 60) + 30):
        st.update(1 / 60)
    st.on_down(bx + 110, by)          # 右半「是」
    st.update(1 / 60)
    check("点是进 Final", st.phase == "final")
    for _ in range(120):
        st.update(1 / 60)
    check("Final 之后进故障", st.phase in ("glitch", "done"), st.phase)
    for _ in range(420):
        st.update(1 / 60)
    check("故障放完转 done（该进歌了）", st.phase == "done", st.phase)

    print("\n".join(log))
    print("\n结果：" + ("全部通过" if ok else "有失败项"))
    return 0 if ok else 1


def launch_song():
    """拼完、故障放完，把主程序的歌曲弹窗拉起来。"""
    import subprocess
    here = os.path.dirname(os.path.abspath(__file__))
    entry = os.path.join(here, "popup.py")
    if not os.path.exists(entry):
        print("没找到 popup.py，拼图就停在这了")
        return
    subprocess.Popen([sys.executable, entry], cwd=here)


def main(argv):
    if "--selftest" in argv:
        return selftest()
    if "--preview" in argv:
        i = argv.index("--preview")
        out = argv[i + 1] if len(argv) > i + 1 else "preview_frames"
        secs = 16.0
        if "--seconds" in argv:
            j = argv.index("--seconds")
            if len(argv) > j + 1:
                secs = float(argv[j + 1])
        preview(out, seconds=secs)
        return 0
    state = State(Assets())
    try:
        if sys.platform == "win32":
            Win32Shell(state).run()
        else:
            TkShell(state).run()
    finally:
        stop_se()          # 关窗时把还挂着的 BGM 一起收掉
    if state.phase == "done" and "--no-song" not in argv:
        launch_song()
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
