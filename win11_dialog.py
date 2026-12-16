# -*- coding: utf-8 -*-
"""Win11 风格自绘弹窗（替代 MessageBoxW）。

每个弹窗是一个独立的无边框分层窗口：内容用 PIL 画成 Win11 Fluent 风格的卡片，
再经 UpdateLayeredWindow 贴到屏幕上。

- 主题：跟随系统深色/浅色（注册表 AppsUseLightTheme）和强调色（DWM AccentColor）
- 窗口收到 WM_SETTINGCHANGE 时重读主题并重画
- 鼠标：按钮 hover / 按下 / 点击关闭；非按钮区域按住可拖动窗口
- 键盘：Enter 触发主按钮，Esc 关闭
- 纯渲染部分（Dialog / render）不依赖 Windows，可在别的系统上离线出图看效果

对外接口：
    show(title, text, flag, x, y, on_created=None, on_destroyed=None) -> 阻塞到窗口关闭
    Dialog(title, text, flag, scale).render(theme, hover, pressed) -> RGBA PIL.Image
    read_theme() -> Theme
"""

import ctypes
import os
import struct
import sys
import threading

from PIL import Image, ImageChops, ImageDraw, ImageFilter, ImageFont

# ---------------------------------------------------------------- 常量
MB_OK, MB_OKCANCEL, MB_ABORTRETRYIGNORE = 0x0, 0x1, 0x2
MB_YESNOCANCEL, MB_YESNO, MB_RETRYCANCEL = 0x3, 0x4, 0x5
ICON_ERR, ICON_ASK, ICON_WARN, ICON_INFO = 0x10, 0x20, 0x30, 0x40

_ICON_BY_FLAG = {
    ICON_ERR: "error",
    ICON_ASK: "question",
    ICON_WARN: "warning",
    ICON_INFO: "info",
}

_BUTTONS = {
    MB_OK: (["确定"], 0),
    MB_OKCANCEL: (["确定", "取消"], 0),
    MB_ABORTRETRYIGNORE: (["中止", "重试", "忽略"], 1),
    MB_YESNOCANCEL: (["是", "否", "取消"], 0),
    MB_YESNO: (["是", "否"], 0),
    MB_RETRYCANCEL: (["重试", "取消"], 0),
}

DEFAULT_ACCENT = (0, 120, 212)          # Windows 默认蓝
SHADOW = 14                              # 卡片外留给阴影的边（96dpi 下）

# ---------------------------------------------------------------- 主题


class Theme:
    __slots__ = ("light", "accent")

    def __init__(self, light=True, accent=DEFAULT_ACCENT):
        self.light = bool(light)
        self.accent = tuple(int(c) for c in accent)[:3]

    def __eq__(self, other):
        return (isinstance(other, Theme) and self.light == other.light
                and self.accent == other.accent)

    def __repr__(self):
        return f"Theme(light={self.light}, accent={self.accent})"


def read_theme():
    """读系统深浅色和强调色。读不到（非 Windows / 注册表缺失）回默认浅色。"""
    light, accent = True, None
    try:
        import winreg
        k = winreg.OpenKey(winreg.HKEY_CURRENT_USER,
                           r"Software\Microsoft\Windows\CurrentVersion\Themes\Personalize")
        try:
            v, _ = winreg.QueryValueEx(k, "AppsUseLightTheme")
            light = bool(v)
        finally:
            winreg.CloseKey(k)
    except Exception:
        pass
    try:
        import winreg
        k = winreg.OpenKey(winreg.HKEY_CURRENT_USER, r"Software\Microsoft\Windows\DWM")
        try:
            v, _ = winreg.QueryValueEx(k, "AccentColor")      # 0xAABBGGRR
            accent = (v & 0xFF, (v >> 8) & 0xFF, (v >> 16) & 0xFF)
        finally:
            winreg.CloseKey(k)
    except Exception:
        pass
    if accent is None:
        accent = DEFAULT_ACCENT
    # 全黑强调色（没开颜色着色时可能读到）就用默认蓝
    if max(accent) < 24:
        accent = DEFAULT_ACCENT
    return Theme(light, accent)


def _mix(c, other, t):
    return tuple(int(round(a + (b - a) * t)) for a, b in zip(c, other))


def _palette(theme):
    if theme.light:
        p = dict(
            card=(243, 243, 243), border=(222, 222, 222),
            title=(27, 27, 27), body=(84, 84, 84),
            btn_bg=(252, 252, 252), btn_border=(214, 214, 214),
            btn_hover=(245, 245, 245), btn_press=(236, 236, 236),
            btn_text=(27, 27, 27), shadow=64,
        )
    else:
        p = dict(
            card=(43, 43, 43), border=(61, 61, 61),
            title=(255, 255, 255), body=(212, 212, 212),
            btn_bg=(55, 55, 55), btn_border=(81, 81, 81),
            btn_hover=(63, 63, 63), btn_press=(72, 72, 72),
            btn_text=(255, 255, 255), shadow=120,
        )
    acc = theme.accent
    lum = 0.299 * acc[0] + 0.587 * acc[1] + 0.114 * acc[2]
    p["acc"] = acc
    p["acc_hover"] = _mix(acc, (255, 255, 255), 0.12)
    p["acc_press"] = _mix(acc, (255, 255, 255), 0.20)
    p["acc_border"] = _mix(acc, (0, 0, 0), 0.18)
    p["acc_text"] = (255, 255, 255) if lum < 170 else (24, 24, 24)
    return p


# ---------------------------------------------------------------- 字体
_FONT_CACHE = {}
_FONT_PATHS = {"regular": None, "bold": None}


def _find_font_path(bold):
    if sys.platform == "win32":
        wd = os.environ.get("WINDIR", r"C:\Windows")
        fdir = os.path.join(wd, "Fonts")
        if bold:
            cands = ["msyhbd.ttc", "msyhbd.ttf", "msyh.ttc", "seguisb.ttf"]
        else:
            cands = ["msyh.ttc", "msyh.ttf", "segoeui.ttf", "simsun.ttc"]
        for name in cands:
            p = os.path.join(fdir, name)
            if os.path.exists(p):
                return p
    else:
        if bold:
            cands = ["/usr/share/fonts/opentype/noto/NotoSansCJK-Bold.ttc",
                     "/usr/share/fonts/opentype/noto/NotoSansCJK-Regular.ttc"]
        else:
            cands = ["/usr/share/fonts/opentype/noto/NotoSansCJK-Regular.ttc",
                     "/usr/share/fonts/truetype/SimHei.ttf"]
        for p in cands:
            if os.path.exists(p):
                return p
    return None


def _font(px, bold=False):
    px = max(8, int(round(px)))
    key = (px, bool(bold))
    f = _FONT_CACHE.get(key)
    if f is not None:
        return f
    kind = "bold" if bold else "regular"
    path = _FONT_PATHS[kind]
    if path is None:
        path = _FONT_PATHS[kind] = _find_font_path(bold) or ""
    if path:
        try:
            f = ImageFont.truetype(path, px)
        except Exception:
            f = ImageFont.load_default()
    else:
        f = ImageFont.load_default()
    _FONT_CACHE[key] = f
    return f


# ---------------------------------------------------------------- 排版小工具
_ASCII_WORD = set("abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789"
                  "_-./:%~+#@&")


def _tokens(s):
    """把一行拆成可换行的最小单元：英文单词/数字连一起，中文逐字。"""
    out, cur = [], ""
    for ch in s:
        if ch in _ASCII_WORD:
            cur += ch
        else:
            if cur:
                out.append(cur)
                cur = ""
            out.append(ch)
    if cur:
        out.append(cur)
    return out


def _wrap(text, font, max_w):
    lines = []
    for para in (text or "").split("\n"):
        if para == "":
            lines.append("")
            continue
        cur = ""
        for tok in _tokens(para):
            trial = cur + tok
            if cur and font.getlength(trial) > max_w:
                lines.append(cur.rstrip())
                cur = tok.lstrip() if tok.isspace() else tok
            else:
                cur = trial
        lines.append(cur.rstrip())
    return lines or [""]


# ---------------------------------------------------------------- 图形工具
def _rr_mask(w, h, radius, ss=4):
    """圆角矩形遮罩（L 模式，抗锯齿：4 倍超采样再缩小）。"""
    w, h = max(1, int(round(w))), max(1, int(round(h)))
    big = Image.new("L", (w * ss, h * ss), 0)
    ImageDraw.Draw(big).rounded_rectangle(
        (0, 0, w * ss - 1, h * ss - 1), radius=max(0, min(radius, min(w, h) / 2.0)) * ss, fill=255)
    return big.resize((w, h), Image.LANCZOS)


def _paint_mask(img, mask, color, x=0, y=0):
    layer = Image.new("RGBA", mask.size, tuple(color) + (0,))
    layer.putalpha(mask)
    img.alpha_composite(layer, (int(x), int(y)))


def _draw_icon(kind, size):
    """四种系统图标：红圈白叉 / 黄三角叹号 / 蓝圈 i / 蓝圈问号。4 倍超采样。"""
    S = max(8, int(round(size))) * 4
    im = Image.new("RGBA", (S, S), (0, 0, 0, 0))
    d = ImageDraw.Draw(im)
    red = (196, 43, 28)
    blue = (0, 120, 215)
    yellow = (255, 185, 0)
    white = (255, 255, 255)
    black = (20, 20, 20)

    def disc(cx, cy, r, fill):
        d.ellipse((cx - r, cy - r, cx + r, cy + r), fill=fill)

    def rrect(x0, y0, x1, y1, rad, fill):
        d.rounded_rectangle((x0, y0, x1, y1), radius=rad, fill=fill)

    if kind == "error":
        disc(S / 2, S / 2, S * 0.47, red)
        w = S * 0.10
        for a, b in (((0.32, 0.32), (0.68, 0.68)), ((0.68, 0.32), (0.32, 0.68))):
            d.line((a[0] * S, a[1] * S, b[0] * S, b[1] * S), fill=white, width=int(w))
            r = w / 2
            disc(a[0] * S, a[1] * S, r, white)
            disc(b[0] * S, b[1] * S, r, white)
    elif kind == "warning":
        pts = [(0.50 * S, 0.06 * S), (0.97 * S, 0.90 * S), (0.03 * S, 0.90 * S)]
        d.polygon(pts, fill=yellow)
        # 圆一下三个角
        for px, py in pts:
            disc(px, py, S * 0.035, yellow)
        bw = S * 0.085
        rrect(S / 2 - bw / 2, S * 0.31, S / 2 + bw / 2, S * 0.67, bw / 2, black)
        disc(S / 2, S * 0.78, bw * 0.62, black)
    elif kind == "info":
        disc(S / 2, S / 2, S * 0.47, blue)
        disc(S / 2, S * 0.28, S * 0.065, white)
        bw = S * 0.105
        rrect(S / 2 - bw / 2, S * 0.40, S / 2 + bw / 2, S * 0.76, bw / 2, white)
    elif kind == "question":
        disc(S / 2, S / 2, S * 0.47, blue)
        f = _font(int(S * 0.68), True)
        d.text((S / 2, S * 0.53), "?", font=f, fill=white, anchor="mm")
    else:
        return None
    return im.resize((max(8, int(round(size))), max(8, int(round(size)))), Image.LANCZOS)


# ---------------------------------------------------------------- Dialog
class Dialog:
    """一个对话框的静态排版 + 按主题/交互态出图。"""

    def __init__(self, title, text, flag, scale=1.0):
        s = float(scale)
        self.scale = s
        flag = int(flag or 0)
        self.title = str(title or "")
        self.text = str(text or "")
        self.icon_kind = _ICON_BY_FLAG.get(flag & 0xF0)
        btn_spec = _BUTTONS.get(flag & 0x0F, _BUTTONS[MB_OK])
        self.labels, self.primary = btn_spec

        def px(v):
            return int(round(v * s))

        self.px = px
        pad_x, pad_top, pad_bot = px(24), px(20), px(20)
        icon_sz, gap_icon = px(32), px(16)
        self.pad_x, self.pad_top, self.pad_bot = pad_x, pad_top, pad_bot
        self.icon_sz, self.gap_icon = icon_sz, gap_icon
        self.shadow = px(SHADOW)
        self.radius = px(8)

        self.f_title = _font(px(16), True)
        self.f_body = _font(px(14), False)
        self.f_btn = _font(px(14), False)
        ta, td = self.f_title.getmetrics()
        ba, bd = self.f_body.getmetrics()
        self.title_lh = ta + td + px(2)
        self.body_lh = ba + bd + px(3)

        self.lines = _wrap(self.text, self.f_body, px(360))
        tw = max([self.f_title.getlength(l) for l in self.title.split("\n")] or [0])
        bw = max([self.f_body.getlength(l) for l in self.lines] or [0])

        self.btn_h = px(32)
        self.btn_gap = px(8)
        self.btn_rad = px(4)
        self.btn_ws = []
        for lb in self.labels:
            w = int(self.f_btn.getlength(lb)) + px(32)
            self.btn_ws.append(max(px(88), w))
        btn_total = sum(self.btn_ws) + self.btn_gap * (len(self.labels) - 1)

        inner = max(tw, bw, btn_total)
        content_x = pad_x + (icon_sz + gap_icon if self.icon_kind else 0)
        self.content_x = content_x
        self.card_w = int(max(px(300), content_x + inner + pad_x))
        self.card_w = int(round(self.card_w))

        self.title_y = pad_top
        self.icon_y = pad_top + px(2)
        self.body_y = self.title_y + self.title_lh + px(8)
        body_h = self.body_lh * len(self.lines)
        after_text = self.body_y + body_h
        after_icon = pad_top + icon_sz
        self.btn_top = max(after_text, after_icon) + px(22)
        self.card_h = self.btn_top + self.btn_h + pad_bot

        # 按钮从右往左摆
        self.btns = []
        bx = self.card_w - pad_x - btn_total
        for i, (lb, w) in enumerate(zip(self.labels, self.btn_ws)):
            self.btns.append(dict(x=bx, y=self.btn_top, w=w, h=self.btn_h, label=lb,
                                  primary=(i == self.primary)))
            bx += w + self.btn_gap

        self.w = self.card_w + self.shadow * 2
        self.h = self.card_h + self.shadow * 2

    # ---- 出图
    def render(self, theme, hover=None, pressed=None):
        """渲染整窗 RGBA 图（含阴影），hover/pressed 是按钮下标。"""
        pal = _palette(theme)
        W, H, SH = self.w, self.h, self.shadow
        cw, ch, rad = self.card_w, self.card_h, self.radius
        img = Image.new("RGBA", (W, H), (0, 0, 0, 0))

        # 卡片遮罩 + 阴影
        cmask = _rr_mask(cw, ch, rad)
        full = Image.new("L", (W, H), 0)
        full.paste(cmask, (SH, SH))
        sh = full.filter(ImageFilter.GaussianBlur(max(1.0, SH * 0.42)))
        if SH > 0:
            sh = Image.eval(sh, lambda v: int(v * pal["shadow"] / 255.0))
            layer = Image.new("RGBA", (W, H), (0, 0, 0, 0))
            layer.putalpha(Image.new("L", (W, H), 0))
            # 阴影往下偏一点点：复制后整体下移
            shifted = Image.new("L", (W, H), 0)
            shifted.paste(sh, (0, max(1, int(round(SH * 0.30)))))
            layer.putalpha(shifted)
            img = Image.alpha_composite(img, layer)

        # 卡片底 + 1px 描边
        _paint_mask(img, full, pal["card"])
        inner = Image.new("L", (W, H), 0)
        if cw > 2 and ch > 2:
            inner.paste(_rr_mask(cw - 2, ch - 2, max(0, rad - 1)), (SH + 1, SH + 1))
        _paint_mask(img, ImageChops.subtract(full, inner), pal["border"])

        d = ImageDraw.Draw(img)
        # 图标
        if self.icon_kind:
            ic = _draw_icon(self.icon_kind, self.icon_sz)
            if ic is not None:
                img.alpha_composite(ic, (SH + self.pad_x, SH + self.icon_y))

        # 标题
        ty = SH + self.title_y
        for i, line in enumerate(self.title.split("\n")):
            d.text((SH + self.content_x, ty + i * self.title_lh), line,
                   font=self.f_title, fill=pal["title"])

        # 正文
        by = SH + self.body_y
        for i, line in enumerate(self.lines):
            d.text((SH + self.content_x, by + i * self.body_lh), line,
                   font=self.f_body, fill=pal["body"])

        # 按钮
        for i, b in enumerate(self.btns):
            bx = SH + b["x"]
            byy = SH + b["y"]
            bw, bh, br = b["w"], b["h"], self.btn_rad
            bmask = _rr_mask(bw, bh, br)
            if b["primary"]:
                if i == pressed:
                    fill, border, tcol = pal["acc_press"], pal["acc_border"], pal["acc_text"]
                elif i == hover:
                    fill, border, tcol = pal["acc_hover"], pal["acc_border"], pal["acc_text"]
                else:
                    fill, border, tcol = pal["acc"], pal["acc_border"], pal["acc_text"]
            else:
                if i == pressed:
                    fill, border, tcol = pal["btn_press"], pal["btn_border"], pal["btn_text"]
                elif i == hover:
                    fill, border, tcol = pal["btn_hover"], pal["btn_border"], pal["btn_text"]
                else:
                    fill, border, tcol = pal["btn_bg"], pal["btn_border"], pal["btn_text"]
            _paint_mask(img, bmask, fill, bx, byy)
            # 1px 边框
            ins = Image.new("L", (bw, bh), 0)
            if bw > 2 and bh > 2:
                ins.paste(_rr_mask(bw - 2, bh - 2, max(0, br - 1)), (1, 1))
            _paint_mask(img, ImageChops.subtract(bmask, ins), border, bx, byy)
            # 文字居中
            d.text((bx + bw / 2.0, byy + bh / 2.0), b["label"], font=self.f_btn,
                   fill=tcol, anchor="mm")
        return img

    # ---- 命中
    def button_at(self, x, y):
        """窗口内坐标（像素）→ 按钮下标或 None。"""
        for i, b in enumerate(self.btns):
            if (self.shadow + b["x"] <= x < self.shadow + b["x"] + b["w"]
                    and self.shadow + b["y"] <= y < self.shadow + b["y"] + b["h"]):
                return i
        return None


# ---------------------------------------------------------------- Win32 外壳（仅 Windows）
WS_POPUP = 0x80000000
WS_EX_LAYERED, WS_EX_TOPMOST, WS_EX_TOOLWINDOW = 0x80000, 0x8, 0x80
SW_SHOWNORMAL = 1
SWP_NOSIZE, SWP_NOZORDER, SWP_NOACTIVATE = 0x1, 0x4, 0x10
WM_DESTROY, WM_CLOSE, WM_SETTINGCHANGE = 0x0002, 0x0010, 0x001A
WM_KEYDOWN, WM_MOUSEMOVE, WM_LBUTTONDOWN, WM_LBUTTONUP = 0x0100, 0x0200, 0x0201, 0x0202
WM_CAPTURECHANGED = 0x0215
VK_RETURN, VK_ESCAPE = 0x0D, 0x1B
GWLP_USERDATA = -21
ULW_ALPHA = 2
AC_SRC_OVER, AC_SRC_ALPHA = 0, 1

if sys.platform == "win32":
    _user32 = ctypes.WinDLL("user32", use_last_error=True)
    _gdi32 = ctypes.WinDLL("gdi32", use_last_error=True)
    _kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
else:
    _user32 = _gdi32 = _kernel32 = None

WNDPROC = getattr(ctypes, "WINFUNCTYPE", ctypes.CFUNCTYPE)(
    ctypes.c_ssize_t, ctypes.c_void_p, ctypes.c_uint, ctypes.c_size_t, ctypes.c_ssize_t)


class _POINT(ctypes.Structure):
    _fields_ = [("x", ctypes.c_long), ("y", ctypes.c_long)]


class _SIZE(ctypes.Structure):
    _fields_ = [("cx", ctypes.c_long), ("cy", ctypes.c_long)]


class _BLENDFUNCTION(ctypes.Structure):
    _fields_ = [("BlendOp", ctypes.c_ubyte), ("BlendFlags", ctypes.c_ubyte),
                ("SourceConstantAlpha", ctypes.c_ubyte), ("AlphaFormat", ctypes.c_ubyte)]


class _WNDCLASSEXW(ctypes.Structure):
    _fields_ = [("cbSize", ctypes.c_uint), ("style", ctypes.c_uint),
                ("lpfnWndProc", WNDPROC), ("cbClsExtra", ctypes.c_int),
                ("cbWndExtra", ctypes.c_int), ("hInstance", ctypes.c_void_p),
                ("hIcon", ctypes.c_void_p), ("hCursor", ctypes.c_void_p),
                ("hbrBackground", ctypes.c_void_p), ("lpszMenuName", ctypes.c_wchar_p),
                ("lpszClassName", ctypes.c_wchar_p), ("hIconSm", ctypes.c_void_p)]


_CLASS_NAME = "Win11FluentDialog"
_PROTO_DONE = False
_CLASS_ATOM = 0
_WNDPROC_REF = None
_CLS_LOCK = threading.Lock()
_CTXS = {}
_KEY_SEQ = [0]


def _proto():
    global _PROTO_DONE
    if _PROTO_DONE or _user32 is None:
        return
    u, g, k = _user32, _gdi32, _kernel32
    u.CreateWindowExW.restype = ctypes.c_void_p
    u.CreateWindowExW.argtypes = [ctypes.c_uint, ctypes.c_wchar_p, ctypes.c_wchar_p,
                                  ctypes.c_uint, ctypes.c_int, ctypes.c_int, ctypes.c_int,
                                  ctypes.c_int, ctypes.c_void_p, ctypes.c_void_p,
                                  ctypes.c_void_p, ctypes.c_void_p]
    u.DefWindowProcW.restype = ctypes.c_ssize_t
    u.DefWindowProcW.argtypes = [ctypes.c_void_p, ctypes.c_uint, ctypes.c_size_t, ctypes.c_ssize_t]
    u.RegisterClassExW.restype = ctypes.c_ushort
    u.RegisterClassExW.argtypes = [ctypes.POINTER(_WNDCLASSEXW)]
    u.ShowWindow.argtypes = [ctypes.c_void_p, ctypes.c_int]
    u.UpdateWindow.argtypes = [ctypes.c_void_p]
    u.DestroyWindow.argtypes = [ctypes.c_void_p]
    u.DestroyWindow.restype = ctypes.c_int
    u.PostQuitMessage.argtypes = [ctypes.c_int]
    u.GetMessageW.argtypes = [ctypes.c_void_p, ctypes.c_void_p, ctypes.c_uint, ctypes.c_uint]
    u.GetMessageW.restype = ctypes.c_int
    u.TranslateMessage.argtypes = [ctypes.c_void_p]
    u.DispatchMessageW.argtypes = [ctypes.c_void_p]
    u.DispatchMessageW.restype = ctypes.c_ssize_t
    u.UpdateLayeredWindow.argtypes = [ctypes.c_void_p, ctypes.c_void_p, ctypes.c_void_p,
                                      ctypes.c_void_p, ctypes.c_void_p, ctypes.c_void_p,
                                      ctypes.c_void_p, ctypes.c_uint, ctypes.c_void_p,
                                      ctypes.c_uint32]
    u.UpdateLayeredWindow.restype = ctypes.c_int
    u.GetDC.restype = ctypes.c_void_p
    u.GetDC.argtypes = [ctypes.c_void_p]
    u.ReleaseDC.argtypes = [ctypes.c_void_p, ctypes.c_void_p]
    u.GetCursorPos.argtypes = [ctypes.c_void_p]
    u.SetCapture.argtypes = [ctypes.c_void_p]
    u.SetCapture.restype = ctypes.c_void_p
    u.ReleaseCapture.restype = ctypes.c_int
    u.LoadCursorW.argtypes = [ctypes.c_void_p, ctypes.c_void_p]
    u.LoadCursorW.restype = ctypes.c_void_p
    u.SetCursor.argtypes = [ctypes.c_void_p]
    u.SetCursor.restype = ctypes.c_void_p
    u.SetWindowPos.argtypes = [ctypes.c_void_p, ctypes.c_void_p, ctypes.c_int, ctypes.c_int,
                               ctypes.c_int, ctypes.c_int, ctypes.c_uint]
    u.SetForegroundWindow.argtypes = [ctypes.c_void_p]
    # 64 位才有 SetWindowLongPtrW，32 位回退到 SetWindowLongW
    setp = getattr(u, "SetWindowLongPtrW", None)
    if setp is not None:
        setp.restype = ctypes.c_ssize_t
        setp.argtypes = [ctypes.c_void_p, ctypes.c_int, ctypes.c_ssize_t]
        getp = getattr(u, "GetWindowLongPtrW")
        getp.restype = ctypes.c_ssize_t
        getp.argtypes = [ctypes.c_void_p, ctypes.c_int]
    else:
        u.SetWindowLongW.restype = ctypes.c_long
        u.SetWindowLongW.argtypes = [ctypes.c_void_p, ctypes.c_int, ctypes.c_long]
        u.GetWindowLongW.restype = ctypes.c_long
        u.GetWindowLongW.argtypes = [ctypes.c_void_p, ctypes.c_int]
    try:
        u.SetProcessDPIAware()
    except Exception:
        pass
    g.CreateCompatibleDC.restype = ctypes.c_void_p
    g.CreateCompatibleDC.argtypes = [ctypes.c_void_p]
    g.CreateDIBSection.restype = ctypes.c_void_p
    g.CreateDIBSection.argtypes = [ctypes.c_void_p, ctypes.c_void_p, ctypes.c_uint,
                                   ctypes.POINTER(ctypes.c_void_p), ctypes.c_void_p, ctypes.c_uint32]
    g.SelectObject.restype = ctypes.c_void_p
    g.SelectObject.argtypes = [ctypes.c_void_p, ctypes.c_void_p]
    g.DeleteObject.argtypes = [ctypes.c_void_p]
    g.DeleteDC.argtypes = [ctypes.c_void_p]
    g.GetDeviceCaps.argtypes = [ctypes.c_void_p, ctypes.c_int]
    g.GetDeviceCaps.restype = ctypes.c_int
    k.GetModuleHandleW.restype = ctypes.c_void_p
    k.GetModuleHandleW.argtypes = [ctypes.c_wchar_p]
    _PROTO_DONE = True


def _get_userdata(hwnd):
    if hasattr(_user32, "GetWindowLongPtrW"):
        return _user32.GetWindowLongPtrW(hwnd, GWLP_USERDATA)
    return _user32.GetWindowLongW(hwnd, GWLP_USERDATA)


def _set_userdata(hwnd, val):
    if hasattr(_user32, "SetWindowLongPtrW"):
        return _user32.SetWindowLongPtrW(hwnd, GWLP_USERDATA, val)
    return _user32.SetWindowLongW(hwnd, GWLP_USERDATA, val)


def _xy(lp):
    return ctypes.c_short(lp & 0xFFFF).value, ctypes.c_short((lp >> 16) & 0xFFFF).value


def _wndproc(hwnd, msg, wp, lp):
    try:
        ctx = _CTXS.get(_get_userdata(hwnd))
        if ctx is not None:
            return ctx.on_msg(msg, wp, lp)
    except Exception:
        pass
    return _user32.DefWindowProcW(hwnd, msg, wp, lp)


def _ensure_class():
    global _CLASS_ATOM, _WNDPROC_REF
    if _CLASS_ATOM:
        return
    with _CLS_LOCK:
        if _CLASS_ATOM:
            return
        proc = WNDPROC(_wndproc)
        wcx = _WNDCLASSEXW()
        wcx.cbSize = ctypes.sizeof(_WNDCLASSEXW)
        wcx.lpfnWndProc = proc
        wcx.hInstance = _kernel32.GetModuleHandleW(None)
        wcx.lpszClassName = _CLASS_NAME
        atom = _user32.RegisterClassExW(ctypes.byref(wcx))
        if not atom:
            err = ctypes.get_last_error()
            if err != 1410:          # ERROR_CLASS_ALREADY_EXISTS
                raise OSError(f"RegisterClassExW 失败：{err}")
            atom = 1
        _WNDPROC_REF = proc
        _CLASS_ATOM = atom


def _dpi_scale():
    try:
        hdc = _user32.GetDC(None)
        dpi = _gdi32.GetDeviceCaps(hdc, 88)      # LOGPIXELSX
        _user32.ReleaseDC(None, hdc)
        if dpi > 0:
            return dpi / 96.0
    except Exception:
        pass
    return 1.0


def _premul_bgra(img):
    """RGBA(PIL) → UpdateLayeredWindow 要的预乘 alpha 的 BGRA 字节。"""
    im = img.convert("RGBA")
    r, g, b, a = im.split()
    rgb = Image.merge("RGB", (r, g, b))
    pre = Image.composite(rgb, Image.new("RGB", im.size, (0, 0, 0)), a)
    pr, pg, pb = pre.split()
    return Image.merge("RGBA", (pb, pg, pr, a)).tobytes("raw", "BGRA")


class _Ctx:
    def __init__(self, hwnd, dlg, theme, x, y):
        self.hwnd = hwnd
        self.dlg = dlg
        self.theme = theme
        self.x, self.y = int(x), int(y)
        self.hover = None
        self.pressed = None
        self.dragging = False
        self.drag_dx = self.drag_dy = 0
        self.surf = None
        self._hand = None
        self._arrow = None

    # ---- GDI 表面（DIB）
    def _free_surf(self):
        s = self.surf
        if not s:
            return
        try:
            _gdi32.SelectObject(s[2], s[5])
            _gdi32.DeleteObject(s[3])
            _gdi32.DeleteDC(s[2])
        except Exception:
            pass
        self.surf = None

    def _ensure_surf(self):
        w, h = self.dlg.w, self.dlg.h
        s = self.surf
        if s and s[0] == w and s[1] == h:
            return s
        self._free_surf()
        screen = _user32.GetDC(None)
        hdc = _gdi32.CreateCompatibleDC(screen)
        # 负高度 = top-down DIB，和 PIL 的行序一致
        bmi = struct.pack("IiiHHIIiiII", 40, w, -h, 1, 32, 0, 0, 0, 0, 0, 0)
        bits = ctypes.c_void_p()
        hbmp = _gdi32.CreateDIBSection(hdc, bmi, 0, ctypes.byref(bits), None, 0)
        old = _gdi32.SelectObject(hdc, hbmp)
        _user32.ReleaseDC(None, screen)
        self.surf = (w, h, hdc, hbmp, bits, old)
        return self.surf

    # ---- 贴图
    def _present(self):
        img = self.dlg.render(self.theme, self.hover, self.pressed)
        data = _premul_bgra(img)
        s = self._ensure_surf()
        ctypes.memmove(s[4], data, len(data))
        blend = _BLENDFUNCTION(AC_SRC_OVER, 0, 255, AC_SRC_ALPHA)
        pt = _POINT(self.x, self.y)
        sz = _SIZE(s[0], s[1])
        _user32.UpdateLayeredWindow(self.hwnd, None, ctypes.byref(pt), ctypes.byref(sz),
                                    s[2], ctypes.byref(_POINT(0, 0)), 0,
                                    ctypes.byref(blend), ULW_ALPHA)

    def _set_cursor(self, hand):
        if self._hand is None:
            self._hand = _user32.LoadCursorW(None, 32649)     # IDC_HAND
            self._arrow = _user32.LoadCursorW(None, 32512)    # IDC_ARROW
        _user32.SetCursor(self._hand if hand else self._arrow)

    def _finish(self):
        _user32.DestroyWindow(self.hwnd)

    def _in_card(self, x, y):
        sh = self.dlg.shadow
        return (sh <= x < sh + self.dlg.card_w) and (sh <= y < sh + self.dlg.card_h)

    # ---- 窗口消息
    def on_msg(self, msg, wp, lp):
        if msg == WM_MOUSEMOVE:
            x, y = _xy(lp)
            if self.dragging:
                pt = _POINT()
                _user32.GetCursorPos(ctypes.byref(pt))
                nx, ny = pt.x - self.drag_dx, pt.y - self.drag_dy
                if (nx, ny) != (self.x, self.y):
                    self.x, self.y = nx, ny
                    _user32.SetWindowPos(self.hwnd, None, nx, ny, 0, 0,
                                         SWP_NOSIZE | SWP_NOZORDER | SWP_NOACTIVATE)
                return 0
            b = self.dlg.button_at(x, y)
            if b != self.hover:
                self.hover = b
                self._set_cursor(b is not None)
                self._present()
            return 0

        if msg == WM_LBUTTONDOWN:
            x, y = _xy(lp)
            b = self.dlg.button_at(x, y)
            self.hover = b
            if b is not None:
                self.pressed = b
                self._present()
            elif self._in_card(x, y):
                self.pressed = None
                pt = _POINT()
                _user32.GetCursorPos(ctypes.byref(pt))
                self.drag_dx, self.drag_dy = pt.x - self.x, pt.y - self.y
                self.dragging = True
                _user32.SetCapture(self.hwnd)
                self._present()
            return 0

        if msg == WM_LBUTTONUP:
            x, y = _xy(lp)
            if self.dragging:
                self.dragging = False
                _user32.ReleaseCapture()
                return 0
            b = self.dlg.button_at(x, y)
            if self.pressed is not None and b == self.pressed:
                self._finish()
                return 0
            if self.pressed is not None:
                self.pressed = None
                self._present()
            return 0

        if msg == WM_SETTINGCHANGE:
            th = read_theme()
            if th != self.theme:
                self.theme = th
                self._present()
            return 0

        if msg == WM_KEYDOWN:
            if wp in (VK_RETURN, VK_ESCAPE):
                self._finish()
            return 0

        if msg == WM_CAPTURECHANGED:
            self.dragging = False
            return 0

        if msg == WM_CLOSE:
            self._finish()
            return 0

        if msg == WM_DESTROY:
            _user32.PostQuitMessage(0)
            return 0

        return _user32.DefWindowProcW(self.hwnd, msg, wp, lp)


def show(title, text, flag, x, y, on_created=None, on_destroyed=None):
    """弹一个自绘 Win11 弹窗，阻塞到它被关掉（每个弹窗一个线程里调）。

    on_created(hwnd) 在窗口显示后回调，on_destroyed(hwnd) 在销毁后回调。
    返回最后一次按下的按钮下标（被外部关掉是 None）。
    """
    if sys.platform != "win32" or _user32 is None:
        raise OSError("win11_dialog.show 只能在 Windows 上调")
    _proto()
    _ensure_class()
    dlg = Dialog(title, text, flag, _dpi_scale())
    theme = read_theme()
    hinst = _kernel32.GetModuleHandleW(None)
    hwnd = _user32.CreateWindowExW(
        WS_EX_LAYERED | WS_EX_TOPMOST | WS_EX_TOOLWINDOW, _CLASS_NAME, dlg.title or "",
        WS_POPUP, int(x), int(y), dlg.w, dlg.h, None, None, hinst, None)
    if not hwnd:
        raise OSError(f"CreateWindowExW 失败：{ctypes.get_last_error()}")
    ctx = _Ctx(hwnd, dlg, theme, x, y)
    _KEY_SEQ[0] += 1
    key = _KEY_SEQ[0]
    _CTXS[key] = ctx
    _set_userdata(hwnd, key)
    ctx._present()
    _user32.ShowWindow(hwnd, SW_SHOWNORMAL)
    _user32.UpdateWindow(hwnd)
    try:
        _user32.SetForegroundWindow(hwnd)
    except Exception:
        pass
    if on_created:
        try:
            on_created(hwnd)
        except Exception:
            pass
    msg = ctypes.create_string_buffer(128)
    try:
        while _user32.GetMessageW(msg, None, 0, 0) > 0:
            _user32.TranslateMessage(msg)
            _user32.DispatchMessageW(msg)
    finally:
        _CTXS.pop(key, None)
        ctx._free_surf()
        if on_destroyed:
            try:
                on_destroyed(hwnd)
            except Exception:
                pass
    return ctx.pressed


# ---------------------------------------------------------------- 离线预览 / 自测
def _preview(out_dir):
    os.makedirs(out_dir, exist_ok=True)
    os.environ.setdefault("NO_PROXY", "1")
    cases = [
        ("err", "错误", "拒绝访问。", ICON_ERR | MB_OK),
        ("warn", "警告", "该文件正被另一个程序使用。\n请关闭该文件后重试。", ICON_WARN | MB_YESNO),
        ("info", "信息 (12)", "操作已成功完成。", ICON_INFO | MB_OKCANCEL),
        ("ask", "通知", "请确认是否继续。", ICON_ASK | MB_YESNOCANCEL),
        ("long", "警告", "你可以选择点击「是」后将其放置3分钟，仍可跳过内容且不影响接下来的游戏进程。",
         ICON_WARN | MB_RETRYCANCEL),
    ]
    for name, title, text, flag in cases:
        for light in (True, False):
            dlg = Dialog(title, text, flag, 1.0)
            th = Theme(light, DEFAULT_ACCENT)
            im = dlg.render(th)
            p = os.path.join(out_dir, f"{name}_{'light' if light else 'dark'}.png")
            im.save(p)
            print(p, im.size)
    # 自测
    d1 = Dialog("错误", "拒绝访问。", ICON_ERR | MB_OK)
    assert [b["label"] for b in d1.btns] == ["确定"]
    d2 = Dialog("警告", "要继续吗？", ICON_WARN | MB_YESNO)
    assert [b["label"] for b in d2.btns] == ["是", "否"]
    b = d2.btns[0]
    assert d2.button_at(d2.shadow + b["x"] + 2, d2.shadow + b["y"] + 2) == 0
    assert d2.button_at(1, 1) is None
    for name, title, text, flag in cases:
        for light in (True, False):
            im = Dialog(title, text, flag, 1.0).render(Theme(light, DEFAULT_ACCENT))
            assert im.size == (Dialog(title, text, flag, 1.0).w, Dialog(title, text, flag, 1.0).h)
    print("selftest ok")


if __name__ == "__main__":
    if len(sys.argv) > 1 and sys.argv[1] == "--preview":
        _preview(sys.argv[2] if len(sys.argv) > 2 else "win11_preview")
    else:
        print(__doc__)