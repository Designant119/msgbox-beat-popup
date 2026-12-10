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

from PIL import Image, ImageChops, ImageDraw, ImageFilter, ImageFont

# ============ 可调参数 ============
CANVAS_W, CANVAS_H = 1080, 680
MOSAIC = (210, 118, 660, 336)        # 拼图区 x, y, w, h
GRID_COLS, GRID_ROWS = 3, 2
TRAY_Y = 572
SNAP_DIST = 92
PIECE_SCALE = 0.94
FPS = 60
BG = (8, 9, 12)
INK = (232, 236, 244)
RED = (255, 42, 52)
BLUE = (46, 96, 255)
# ==================================

HERE = os.path.dirname(os.path.abspath(__file__))
ASSET_DIR = os.path.join(HERE, "assets", "hate")

SE_SELECT = "拼图单击选择图块.wav"
SE_PLACE = "拼图拼单个图块.wav"
SE_LAST = "拼图拼最后一个图块.wav"
SE_POPUP = "拼图弹出确认窗口音效.wav"
SE_GLITCH = "拼图点击继续故障音.wav"
SE_AMBIENT = "拼图完成后环境音循环.wav"

# 元数据里的原文
TXT_TITLE = "内容警告"
TXT_BODY = "接下来的内容包含可能令人不适的图像/声音内容。"
TXT_YES = "同意并继续"
TXT_NO = "不同意并退出"


def _fit(img, box_w, box_h):
    k = min(box_w / img.width, box_h / img.height)
    return img.resize((max(1, int(img.width * k)), max(1, int(img.height * k))), Image.LANCZOS)


def _font(size, bold=False):
    cands = [
        r"C:\Windows\Fonts\msyhbd.ttc" if bold else r"C:\Windows\Fonts\msyh.ttc",
        r"C:\Windows\Fonts\msgothic.ttc",
        "/usr/share/fonts/opentype/noto/NotoSansCJK-Bold.ttc" if bold
        else "/usr/share/fonts/opentype/noto/NotoSansCJK-Regular.ttc",
        "/usr/share/fonts/opentype/noto/NotoSansCJK-Black.ttc",
    ]
    for p in cands:
        if os.path.exists(p):
            try:
                return ImageFont.truetype(p, size)
            except Exception:
                continue
    return ImageFont.load_default()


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
        self.root = root
        self.pieces = [self._load(f"P{i}.png") for i in range(1, 7)]
        self.silhouettes = [self._load(f"C{i}.png") for i in range(1, 7)]
        self.glyph = self._load("Hate.png")
        self.cover = self._load("曲绘.png")
        self.popup_bg = self._load("PopupBG1.png")
        self.btn_bg = self._load("PopupButtonBG.png")
        self.font_s, self.font_m = _font(15), _font(19)
        self.font_l, self.font_xl = _font(30, bold=True), _font(46, bold=True)
        self._cover_scaled = None
        self._cover_plate = None
        self._piece_cache = {}
        self._slot_cache = {}
        self._sil_cache = {}
        self._btn_cache = {}

    def button_face(self, w, h, hover=False):
        """把 458x140 的按钮底板对半镜像拼成一整条，去掉中间那道缝。"""
        key = (w, h, hover)
        if key in self._btn_cache:
            return self._btn_cache[key]
        if self.btn_bg is None:
            face = Image.new("RGBA", (w, h), (232, 236, 244, 255))
        else:
            # 底板 458x140，中间 225~232 是那道竖缝，只取到 224 再镜像
            cut = self.btn_bg.width * 224 // 458
            half = self.btn_bg.crop((0, 0, cut, self.btn_bg.height))
            half = half.resize((max(1, w // 2), h), Image.LANCZOS)
            face = Image.new("RGBA", (w, h), (0, 0, 0, 0))
            face.alpha_composite(half, (0, 0))
            face.alpha_composite(half.transpose(Image.FLIP_LEFT_RIGHT), (w - half.width, 0))
            if hover:
                face = Image.composite(Image.new("RGBA", (w, h), (255, 240, 240, 255)),
                                       face, face.getchannel("A").point(lambda v: 90 if v else 0))
        self._btn_cache[key] = face
        return face

    def _load(self, name):
        p = os.path.join(self.root, name)
        return Image.open(p).convert("RGBA") if os.path.exists(p) else None


# ---------------------------------------------------------------- 音效
_PLAYER = None


def _player():
    global _PLAYER
    if _PLAYER is None:
        _PLAYER = "ffplay" if shutil.which("ffplay") else ("aplay" if shutil.which("aplay") else "")
    return _PLAYER


def play_se(name, loop=False, volume=0.85):
    """Win 上走 winsound，别的系统借 ffplay/aplay 顶着，出声失败就算了。"""
    path = os.path.join(ASSET_DIR, name)
    if not os.path.exists(path):
        return
    if sys.platform == "win32":
        try:
            import winsound
            flags = winsound.SND_FILENAME | winsound.SND_ASYNC | winsound.SND_NODEFAULT
            if loop:
                flags |= winsound.SND_LOOP
            winsound.PlaySound(path, flags)
        except Exception:
            pass
        return
    p = _player()
    if not p:
        return
    try:
        if p == "ffplay":
            cmd = ["ffplay", "-nodisp", "-autoexit", "-loglevel", "quiet",
                   "-volume", str(int(volume * 100))]
            if loop:
                cmd += ["-stream_loop", "-1"]
            cmd.append(path)
        else:
            cmd = ["aplay", "-q", path]
        subprocess.Popen(cmd, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    except Exception:
        pass


# ---------------------------------------------------------------- 状态
class Slot:
    def __init__(self, idx, box):
        self.idx = idx
        self.box = box                  # (cx, cy, w, h)
        self.placed = False
        self.pop = 0.0


SLOT_BOXES = []


class State:
    def __init__(self, assets):
        self.a = assets
        self.phase = "play"             # play / confirm / glitch / done / exit
        self.slots = []
        mx, my, mw, mh = MOSAIC
        cw, ch = mw / GRID_COLS, mh / GRID_ROWS
        for i in range(6):
            col, row = i % GRID_COLS, i // GRID_COLS
            self.slots.append(Slot(i, (mx + cw * (col + 0.5), my + ch * (row + 0.5),
                                       cw * PIECE_SCALE, ch * PIECE_SCALE)))
        global SLOT_BOXES
        SLOT_BOXES = [s.box for s in self.slots]
        self.tray = list(range(6))
        self.drag = None
        self.pointer = (0, 0)
        self.hover_slot = None
        self.hover_btn = None
        self.flash = 0.0
        self.glitch = 0.0
        self.reveal = 0.0
        self.particles = []
        self.t0 = time.time()
        self.msg = "把残片拖进凹槽"
        self.shake = 0.0
        # 原版里弹窗不是拼完自动弹的：拼完最后一块，门亮起来，玩家点门才弹
        self.gate_ready = False
        self.gate_hover = False
        self.gate_pop = 0.0
        self.popup_at = None

    # --- 布局
    def tray_layout(self):
        if not self.tray:
            return []
        raw = [self._tray_size(i) for i in self.tray]
        gap = 22
        total = sum(w for w, _ in raw) + gap * (len(raw) - 1)
        scale = min(1.0, 900.0 / total) if total > 0 else 1.0
        widths = [w * scale for w, _ in raw]
        heights = [h * scale for _, h in raw]
        total = sum(widths) + gap * (len(widths) - 1)
        x = CANVAS_W / 2 - total / 2
        out = []
        for idx, w, h in zip(self.tray, widths, heights):
            out.append((idx, (x + w / 2, TRAY_Y), (w, h)))
            x += w + gap
        return out

    def tray_pos(self, idx):
        for i, pos, _ in self.tray_layout():
            if i == idx:
                return pos
        return None

    def _tray_size(self, idx):
        img = self.a.pieces[idx]
        return _fit(img, 250, 92).size if img else (120, 90)

    def piece_at(self, x, y):
        for idx, (cx, cy), (w, h) in self.tray_layout():
            if abs(x - cx) <= w / 2 and abs(y - cy) <= h / 2:
                return idx
        return None

    # 门：拼完之后才出现，点了才弹窗
    def gate_rect(self):
        return (CANVAS_W / 2, 296, 156, 272)

    def gate_at(self, x, y):
        if not self.gate_ready:
            return False
        cx, cy, w, h = self.gate_rect()
        return abs(x - cx) <= w / 2 + 12 and abs(y - cy) <= h / 2 + 12

    # --- 输入
    def on_down(self, x, y):
        self.pointer = (x, y)
        if self.phase == "confirm":
            hit = self.button_at(x, y)
            if hit == "yes":
                self.start_glitch()
            elif hit == "no":
                # 原版 ClosePopup 只关窗：遮罩收掉，人还在拼图界面
                self.phase = "play"
                self.hover_btn = None
                self.flash = 0.12
            return
        if self.phase != "play":
            return
        if self.gate_at(x, y):
            self.phase = "confirm"
            self.popup_at = time.time()
            self.flash = 0.4
            play_se(SE_POPUP)
            return
        idx = self.piece_at(x, y)
        if idx is not None:
            self.drag = idx
            play_se(SE_SELECT)
            self.msg = ""

    def on_move(self, x, y):
        self.pointer = (x, y)
        if self.phase == "confirm":
            self.hover_btn = self.button_at(x, y)
            return
        self.gate_hover = self.gate_at(x, y)
        self.hover_slot = None
        if self.drag is not None or self.phase != "play":
            return
        for s in self.slots:
            if s.placed:
                continue
            cx, cy, w, h = s.box
            if abs(x - cx) < w / 2 and abs(y - cy) < h / 2:
                self.hover_slot = s
                break

    def on_up(self, x, y):
        if self.drag is None:
            return
        idx, self.drag = self.drag, None
        best, bestd = None, 1e9
        for s in self.slots:
            if s.placed:
                continue
            d = math.hypot(x - s.box[0], y - s.box[1])
            if d < bestd:
                best, bestd = s, d
        if best and bestd < SNAP_DIST and best.idx == idx:
            best.placed = True
            best.pop = 0.0
            if idx in self.tray:
                self.tray.remove(idx)
            self.msg = ""
            if not self.tray:
                play_se(SE_LAST)
                self.gate_ready = True
                self.gate_pop = 0.0
            else:
                play_se(SE_PLACE)
        else:
            self.shake = 0.22       # 放错不罚，残片回托盘

    # --- 更新
    def update(self, dt):
        for s in self.slots:
            if s.placed and s.pop < 1.0:
                s.pop = min(1.0, s.pop + dt * 6.0)
        if self.flash > 0:
            self.flash = max(0.0, self.flash - dt * 2.2)
        if self.shake > 0:
            self.shake = max(0.0, self.shake - dt)
        if self.gate_ready and self.gate_pop < 1.0:
            self.gate_pop = min(1.0, self.gate_pop + dt * 1.6)
        if self.phase in ("glitch", "done"):
            self.glitch = max(0.0, self.glitch - dt * 0.55)
            self.reveal = min(1.0, self.reveal + dt * 0.9)
            for p in self.particles:
                p[0] += p[2] * dt
                p[1] += p[3] * dt
                p[3] += 120 * dt
                p[4] -= dt
            self.particles = [p for p in self.particles if p[4] > 0]

    def start_glitch(self):
        self.phase = "glitch"
        self.glitch = 1.0
        self.flash = 0.6
        play_se(SE_GLITCH)
        rnd = random.Random(7)
        for _ in range(140):
            self.particles.append([rnd.uniform(240, 840), rnd.uniform(280, 430),
                                   rnd.uniform(-170, 170), rnd.uniform(-280, -40),
                                   rnd.uniform(0.6, 1.9)])

    # --- 弹窗
    def panel_rect(self):
        w, h = 900, 344
        return (CANVAS_W - w) // 2, (CANVAS_H - h) // 2 + 6, w, h

    def button_rects(self):
        px, py, pw, ph = self.panel_rect()
        bw, bh, gap = 300, 84, 36
        y = py + ph - bh - 34
        return {"no": (px + pw / 2 - bw - gap / 2, y, bw, bh),
                "yes": (px + pw / 2 + gap / 2, y, bw, bh)}

    def button_at(self, x, y):
        for key, (bx, by, bw, bh) in self.button_rects().items():
            if bx <= x <= bx + bw and by <= y <= by + bh:
                return key
        return None


# ---------------------------------------------------------------- 绘制
_BG_CACHE = {}


def make_background(size):
    if size in _BG_CACHE:
        return _BG_CACHE[size].copy()
    w, h = size
    img = Image.new("RGB", (w, h), BG)
    grad = Image.new("L", (1, h))
    for y in range(h):
        grad.putpixel((0, y), int(26 * (1 - y / h) ** 2))
    img = Image.composite(Image.new("RGB", (w, h), (20, 24, 38)), img, grad.resize((w, h)))
    rnd = random.Random(3)
    noise = Image.new("L", (w // 2, h // 2))
    noise.putdata([rnd.randint(0, 255) for _ in range((w // 2) * (h // 2))])
    noise = noise.resize((w, h), Image.BILINEAR)
    out = ImageChops.add(img, Image.merge("RGB", (noise.point(lambda v: v // 22),) * 3)).convert("RGBA")
    _BG_CACHE[size] = out
    return out.copy()


def _art_fragment(assets, idx, size):
    mx, my, mw, mh = MOSAIC
    if assets.cover is None:
        return None
    if assets._cover_scaled is None:
        assets._cover_scaled = _fit(assets.cover, mw, mh)
    cx, cy, w, h = SLOT_BOXES[idx]
    left = (cx - w / 2 - mx) / mw * assets._cover_scaled.width
    top = (cy - h / 2 - my) / mh * assets._cover_scaled.height
    box = (int(left), int(top),
           int(left + w / mw * assets._cover_scaled.width),
           int(top + h / mh * assets._cover_scaled.height))
    return assets._cover_scaled.crop(box).resize((max(1, size[0]), max(1, size[1])), Image.LANCZOS)


def draw_piece(canvas, assets, idx, center, size, alpha=1.0, glow=True, bright=1.0):
    src = assets.pieces[idx]
    if src is None:
        return
    w, h = int(size[0]), int(size[1])
    key = (idx, w, h)
    if key not in assets._piece_cache:
        scaled = _fit(src, w, h)
        mask = scaled.getchannel("A")
        rim = scaled.convert("L").point(lambda v: int((v / 255.0) ** 2 * 255))
        base = Image.new("RGBA", scaled.size, (12, 16, 24, 255))
        frag = _art_fragment(assets, idx, scaled.size)
        fill = frag.convert("RGBA") if frag else Image.new("RGBA", scaled.size, (208, 220, 240, 255))
        base = Image.composite(fill, base, mask)
        white = Image.new("RGBA", scaled.size, (245, 248, 255, 255))
        white.putalpha(rim)
        base = Image.alpha_composite(base, white)
        base.putalpha(mask)          # 只留残片形状，外面必须透掉
        assets._piece_cache[key] = (base, mask)
    base, mask = assets._piece_cache[key]
    if bright < 1.0:
        base = Image.alpha_composite(base, Image.new("RGBA", base.size, (0, 0, 0, int(255 * (1 - bright)))))
    if alpha < 1.0:
        base = base.copy()
        base.putalpha(base.getchannel("A").point(lambda v: int(v * alpha)))
    if glow:
        halo = Image.new("RGBA", base.size, (130, 180, 255, 0))
        halo.putalpha(mask.filter(ImageFilter.GaussianBlur(7)).point(lambda v: int(v * 0.5 * alpha)))
        canvas.alpha_composite(halo, (int(center[0] - halo.width / 2), int(center[1] - halo.height / 2)))
    canvas.alpha_composite(base, (int(center[0] - base.width / 2), int(center[1] - base.height / 2)))


def draw_slot(canvas, assets, idx, box, highlight=False):
    src = assets.pieces[idx]
    if src is None:
        return
    cx, cy, w, h = box
    key = (idx, int(w), int(h))
    if key not in assets._slot_cache:
        scaled = _fit(src, int(w), int(h))
        edge = scaled.getchannel("A").point(lambda v: 255 if v > 60 else 0)
        edge = edge.filter(ImageFilter.FIND_EDGES).filter(ImageFilter.GaussianBlur(0.7))
        assets._slot_cache[key] = edge
    edge = assets._slot_cache[key]
    color = (150, 210, 255, 235) if highlight else (104, 118, 146, 120)
    line = Image.new("RGBA", edge.size, color)
    line.putalpha(edge.point(lambda v: int(v * (1.0 if highlight else 0.5))))
    canvas.alpha_composite(line, (int(cx - line.width / 2), int(cy - line.height / 2)))


def draw_reveal(canvas, st):
    """拼上的区域用 C 剪影把真曲绘慢慢显出来。"""
    a = st.a
    if a.cover is None or not any(s.placed for s in st.slots):
        return
    mx, my, mw, mh = MOSAIC
    if a._cover_plate is None:
        cov = _fit(a.cover, mw, mh)
        plate = Image.new("RGBA", (mw, mh), (0, 0, 0, 0))
        plate.alpha_composite(cov, ((mw - cov.width) // 2, (mh - cov.height) // 2))
        a._cover_plate = plate
    layer = Image.new("RGBA", (mw, mh), (0, 0, 0, 0))
    for s in st.slots:
        if not s.placed or s.pop <= 0:
            continue
        sil = a.silhouettes[s.idx]
        if sil is None:
            continue
        if s.idx not in a._sil_cache:
            a._sil_cache[s.idx] = sil.resize((mw, mh), Image.LANCZOS).getchannel("A")
        amt = a._sil_cache[s.idx].point(lambda v, k=s.pop: int(v * 0.5 * k))
        frag = a._cover_plate.copy()
        frag.putalpha(amt)
        layer = Image.alpha_composite(layer, frag)
    canvas.alpha_composite(layer, (mx, my))


def draw_gate(canvas, st, t):
    """拼完之后浮出来的门，点它才弹窗。"""
    cx, cy, w, h = st.gate_rect()
    k = st.gate_pop
    pulse = 0.5 + 0.5 * math.sin(t * 2.4)
    lit = 1.0 if st.gate_hover else 0.34 + 0.22 * pulse
    w *= 0.92 + 0.08 * k
    h *= 0.92 + 0.08 * k

    # 拼好的图压暗，把注意力让给门
    scrim = Image.new("RGBA", canvas.size, (0, 0, 0, 0))
    d0 = ImageDraw.Draw(scrim)
    a = int(150 * k)
    d0.rectangle([MOSAIC[0] - 6, MOSAIC[1] - 6, MOSAIC[0] + MOSAIC[2] + 6, MOSAIC[1] + MOSAIC[3] + 6],
                 fill=(4, 5, 8, a))
    canvas.alpha_composite(scrim)

    x0, y0, x1, y1 = cx - w / 2, cy - h / 2, cx + w / 2, cy + h / 2
    glow = Image.new("RGBA", canvas.size, (0, 0, 0, 0))
    dg = ImageDraw.Draw(glow)
    dg.rectangle([x0, y0, x1, y1], fill=(150, 200, 255, int(26 + 40 * lit * k)))
    glow = glow.filter(ImageFilter.GaussianBlur(26))
    canvas.alpha_composite(glow)

    d = ImageDraw.Draw(canvas)
    line = (200, 226, 255, int(120 + 120 * lit))
    d.rectangle([x0, y0, x1, y1], outline=line, width=2)
    d.line([(cx, y0 + 6), (cx, y1 - 6)], fill=(255, 255, 255, int(90 + 130 * lit)), width=2)
    d.arc([x0 + 40, cy - 30, x1 - 40, cy + 30], 200, 340, fill=(190, 214, 255, int(90 * lit)), width=2)
    if st.gate_hover:
        d.text((cx - 30, y1 + 14), "点击 · 开", font=st.a.font_s, fill=(210, 226, 255))


def draw_mosaic_frame(canvas):
    mx, my, mw, mh = MOSAIC
    d = ImageDraw.Draw(canvas)
    c = (96, 108, 132, 140)
    L = 22
    for (x, y, dx, dy) in [(mx, my, 1, 1), (mx + mw, my, -1, 1),
                           (mx, my + mh, 1, -1), (mx + mw, my + mh, -1, -1)]:
        d.line([(x, y), (x + dx * L, y)], fill=c, width=1)
        d.line([(x, y), (x, y + dy * L)], fill=c, width=1)


def render(st, t=0.0):
    a = st.a
    canvas = make_background((CANVAS_W, CANVAS_H))
    shake_x = int(math.sin(st.shake * 90) * 6 * st.shake / 0.22) if st.shake > 0 else 0

    draw_mosaic_frame(canvas)
    draw_reveal(canvas, st)
    for s in st.slots:
        if s.placed:
            cx, cy, w, h = s.box
            k = 1.0 + 0.12 * (1 - s.pop) if s.pop < 1 else 1.0
            draw_piece(canvas, a, s.idx, (cx + shake_x, cy), (w * k, h * k))
        else:
            draw_slot(canvas, a, s.idx, s.box, highlight=(st.hover_slot is s))

    if st.gate_ready:
        draw_gate(canvas, st, t)

    for idx, pos, size in st.tray_layout():
        if st.drag == idx:
            continue
        draw_piece(canvas, a, idx, pos, size, alpha=0.9, bright=0.55)

    if st.drag is not None:
        s = st.slots[st.drag]
        draw_piece(canvas, a, st.drag, (st.pointer[0], st.pointer[1] - 10), (s.box[2], s.box[3]))

    draw_hud(canvas, st)

    if st.flash > 0:
        canvas = Image.alpha_composite(
            canvas, Image.new("RGBA", canvas.size, (255, 255, 255, int(220 * min(1, st.flash)))))

    if st.phase == "confirm":
        canvas = render_popup(canvas, st)
    if st.phase in ("glitch", "done"):
        canvas = render_glitch(canvas, st, t)
    return canvas.convert("RGB")


def draw_hud(canvas, st):
    d = ImageDraw.Draw(canvas)
    a = st.a
    d.text((44, 34), "CHAPTER 9 / PHASE 2", font=a.font_s, fill=(128, 140, 165))
    d.text((CANVAS_W - 132, 30), "009", font=a.font_l, fill=(38, 44, 58))
    d.text((44, 58), "残片 · 拼合", font=a.font_l, fill=INK)
    tip = st.msg or ("门开了，点它" if st.gate_ready and st.phase == "play" else "")
    if tip:
        d.text((44, 100), tip, font=a.font_s, fill=(150, 162, 188))
    total = len(st.slots)
    done = sum(1 for s in st.slots if s.placed)
    for i in range(total):
        x = CANVAS_W - 44 - (total - i) * 14
        d.ellipse([x, 92, x + 7, 99], fill=(150, 210, 255) if i < done else (54, 60, 78))
    d.text((44, CANVAS_H - 34), "ESC 关闭", font=a.font_s, fill=(70, 78, 96))


def render_popup(canvas, st):
    """内容警告窗：底板和按钮都用的游戏原图。"""
    a = st.a
    canvas = Image.alpha_composite(canvas, Image.new("RGBA", canvas.size, (0, 0, 0, 176)))
    px, py, pw, ph = st.panel_rect()
    if a.popup_bg:
        panel = _fit(a.popup_bg, pw - 8, ph - 8)
        plate = Image.new("RGBA", (pw, ph), (9, 11, 17, 242))
        plate.alpha_composite(panel, ((pw - panel.width) // 2, (ph - panel.height) // 2))
    else:
        plate = Image.new("RGBA", (pw, ph), (16, 18, 26, 235))
    canvas.alpha_composite(plate, (px, py))

    d = ImageDraw.Draw(canvas)
    d.line([(px + 34, py + 96), (px + pw - 34, py + 96)], fill=(120, 140, 180, 110), width=1)
    d.text((px + 34, py + 30), TXT_TITLE, font=a.font_xl, fill=(238, 242, 250))
    d.text((px + pw - 260, py + 46), "CONTENT WARNING", font=a.font_s, fill=(96, 110, 140))
    y = py + 124
    for line in _wrap(TXT_BODY, a.font_m, pw - 84):
        d.text((px + 40, y), line, font=a.font_m, fill=(196, 206, 226))
        y += 31

    for key, label in (("no", TXT_NO), ("yes", TXT_YES)):
        bx, by, bw, bh = st.button_rects()[key]
        hover = st.hover_btn == key
        face = a.button_face(int(bw), int(bh), hover)
        canvas.alpha_composite(face, (int(bx), int(by)))
        tw = a.font_m.getlength(label)
        d.text((bx + (bw - tw) / 2, by + bh / 2 - 13), label, font=a.font_m,
               fill=(214, 32, 44) if hover else (24, 27, 36))
        if (st.hover_btn or "no") == key:      # 默认停在「不同意并退出」
            d.line([(bx + bw * 0.28, by + bh - 9), (bx + bw * 0.72, by + bh - 9)],
                   fill=(214, 32, 44, 220), width=2)
    return canvas


def render_glitch(canvas, st, t):
    a = st.a
    g = st.glitch
    if a.cover:
        cov = _fit(a.cover, CANVAS_W - 260, CANVAS_H - 240)
        alpha = int(255 * (0.25 + 0.75 * st.reveal))
        cov.putalpha(cov.getchannel("A").point(lambda v: int(v * alpha / 255)))
        canvas = Image.alpha_composite(canvas, Image.new("RGBA", canvas.size, (0, 0, 0, int(150 * (1 - st.reveal)))))
        canvas.alpha_composite(cov, ((CANVAS_W - cov.width) // 2, (CANVAS_H - cov.height) // 2 - 10))

    if a.glyph:
        gl = _fit(a.glyph, 620, 200)
        amp = int(14 * g) + 2
        rnd = random.Random(int(t * 30))
        dx, dy = rnd.randint(-amp, amp), rnd.randint(-amp // 2, amp // 2)
        scrim = Image.new("L", (CANVAS_W, CANVAS_H), 0)
        ImageDraw.Draw(scrim).ellipse([CANVAS_W / 2 - 400, CANVAS_H / 2 - 120,
                                       CANVAS_W / 2 + 400, CANVAS_H / 2 + 150], fill=150)
        scrim = scrim.filter(ImageFilter.GaussianBlur(70))
        canvas = Image.alpha_composite(canvas, Image.merge(
            "RGBA", (Image.new("L", canvas.size, 0),) * 3 + (scrim,)))
        layer = Image.new("RGBA", canvas.size, (0, 0, 0, 0))
        for img, col, ox, oy in [(gl, BLUE + (255,), dx * 2, dy),
                                 (gl, RED + (255,), -dx * 2, -dy),
                                 (gl, (240, 244, 255, 255), 0, 0)]:
            tint = Image.new("RGBA", img.size, col)
            tint.putalpha(img.getchannel("A"))
            layer.alpha_composite(tint, (int((CANVAS_W - img.width) / 2 + ox),
                                        int(CANVAS_H / 2 - img.height / 2 + 46 + oy)))
        canvas = Image.alpha_composite(canvas, layer)

    for x, y, vx, vy, life in st.particles:
        s = max(1, int(3 * min(1, life)))
        c = RED if (int(x + y) % 3) else BLUE
        ImageDraw.Draw(canvas).rectangle([x, y, x + s, y + s], fill=c + (200,))

    if g > 0.05:
        rnd = random.Random(int(t * 24))
        for _ in range(int(6 * g)):
            y = rnd.randint(0, CANVAS_H - 8)
            h = rnd.randint(1, 5)
            strip = canvas.crop((0, y, CANVAS_W, y + h))
            canvas.paste(strip, (rnd.randint(-30, 30), y))

    if st.phase == "done":
        d = ImageDraw.Draw(canvas)
        d.text((CANVAS_W / 2 - 78, CANVAS_H - 108), "已解锁 · ハテ", font=st.a.font_m, fill=(236, 240, 250))
    return canvas


# ---------------------------------------------------------------- Windows 外壳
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

    def _present(self, img):
        w, h = img.size
        bgra = img.convert("RGBA").tobytes("raw", "BGRA")
        bmi = struct.pack("IiiHHIIiiII", 40, w, h, 1, 32, 0, len(bgra), 0, 0, 0, 0)
        bits = ctypes.c_void_p()
        screen = self.u.GetDC(None)
        hdc = self.g.CreateCompatibleDC(screen)
        hbmp = self.g.CreateDIBSection(hdc, bmi, self.DIB_RGB_COLORS, ctypes.byref(bits), None, 0)
        ctypes.memmove(bits, bgra, len(bgra))
        old = self.g.SelectObject(hdc, hbmp)
        blend = struct.pack("BBBB", 1, 0, 0, 0)
        self.u.UpdateLayeredWindow(self.hwnd, screen, struct.pack("ii", self._x, self._y),
                                   struct.pack("ii", w, h), hdc, struct.pack("ii", 0, 0), 0, blend,
                                   self.ULW_ALPHA)
        self.g.SelectObject(hdc, old)
        self.g.DeleteObject(hbmp)
        self.g.DeleteDC(hdc)
        self.u.ReleaseDC(None, screen)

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
                st.on_move(*xy(lp))
            elif msg == self.WM_LBUTTONDOWN:
                st.on_down(*xy(lp))
            elif msg == self.WM_LBUTTONUP:
                st.on_up(*xy(lp))
            elif msg == self.WM_KEYDOWN and wp == 0x1B:
                self.u.DestroyWindow(hwnd)
            elif msg == self.WM_TIMER:
                st.update(1.0 / FPS)
                if st.phase == "exit":
                    self.u.DestroyWindow(hwnd)
                    return 0
                self._present(render(st, time.time() - st.t0))
            elif msg == self.WM_DESTROY:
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
        self.u.SetTimer(self.hwnd, 1, int(1000 / FPS), None)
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

        canvas.bind("<Motion>", lambda e: st.on_move(e.x, e.y))
        canvas.bind("<ButtonPress-1>", lambda e: st.on_down(e.x, e.y))
        canvas.bind("<ButtonRelease-1>", lambda e: st.on_up(e.x, e.y))
        root.bind("<Escape>", lambda e: root.destroy())
        canvas.focus_set()

        def tick():
            if not root.winfo_exists():
                return
            st.update(1.0 / FPS)
            if st.phase == "exit":
                root.destroy()
                return
            img = render(st, time.time() - st.t0).convert("RGB")
            self._photo = tk.PhotoImage(data=self._ppm(img), format="PPM")
            canvas.itemconfig(item, image=self._photo)
            root.after(max(1, int(1000 / FPS)), tick)

        tick()
        root.mainloop()

# ---------------------------------------------------------------- 预览
def preview(out_dir, fps=30, seconds=11.0):
    """没有 Windows 也能看：按固定时间表把流程走一遍，存 PNG 帧。"""
    os.makedirs(out_dir, exist_ok=True)
    st = State(Assets())

    # 每块：按下时刻、松手时刻；中间指针从托盘线性拖到对应凹槽
    plan = []
    t = 0.7
    for i in range(6):
        plan.append((i, t, t + 0.62))
        t += 0.78
    gate_t = plan[-1][2] + 0.85        # 拼完，门浮出来，等一下再点
    popup_t = gate_t
    yes_t = gate_t + 1.15

    total = int(fps * seconds)
    for f in range(total):
        now = f / fps
        for idx, t0, t1 in plan:
            if t0 <= now < t1:
                a0 = st.tray_pos(idx) or (CANVAS_W / 2, TRAY_Y)
                tgt = st.slots[idx].box
                k = (now - t0) / (t1 - t0)
                k = min(1.0, k * 1.15)
                if st.drag is None and not st.slots[idx].placed:
                    st.on_down(*a0)
                if st.drag == idx:
                    st.pointer = (a0[0] + (tgt[0] - a0[0]) * k,
                                  a0[1] + (tgt[1] - a0[1]) * k)
            elif st.drag == idx and now >= t1:
                st.on_up(st.slots[idx].box[0], st.slots[idx].box[1])
        if st.gate_ready and st.phase == "play" and now >= gate_t:
            cx, cy = st.gate_rect()[:2]
            st.pointer = (cx, cy)
            st.gate_hover = True
            st.on_down(cx, cy)
        if st.phase == "confirm":
            st.hover_btn = "yes" if now >= yes_t - 0.25 else None
            if now >= yes_t:
                st.start_glitch()
        if st.phase == "glitch" and now > yes_t + 2.2:
            st.phase = "done"
        st.update(1.0 / fps)
        render(st, now).save(os.path.join(out_dir, f"f{f:05d}.png"))
    print("帧数", total, "弹窗", round(popup_t, 2), "同意", round(yes_t, 2))


def main(argv):
    if "--preview" in argv:
        i = argv.index("--preview")
        out = argv[i + 1] if len(argv) > i + 1 else "preview_frames"
        preview(out)
        return 0
    state = State(Assets())
    if sys.platform == "win32":
        Win32Shell(state).run()
    else:
        TkShell(state).run()
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
