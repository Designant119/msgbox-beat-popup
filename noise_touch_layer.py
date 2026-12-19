# -*- coding: utf-8 -*-
"""噪域交互层：桌面上放一块或多块会动的噪域，点进形状里被吃掉并出触摸反馈，形状外 / 矩形外照常穿透。

多块版：同一个进程、同一个线程里建多个独立窗口，一套消息循环统一管理；点击落在任意一块形状里都被吞掉，
重叠处由最上层那块接住并播触摸反馈，其余位置照常穿透。

原理
====
【窗口 / 命中】
- 窗口只占噪域的包围矩形，样式 WS_EX_TOPMOST|LAYERED|TOOLWINDOW|NOACTIVATE，SW_SHOWNA
  显示不激活。不带 WS_EX_TRANSPARENT —— 那是整窗穿透，形状里就吃不到点击了。
- WM_NCHITTEST 把屏幕坐标 ScreenToClient 成窗口像素，查 mask（uint8，按物理像素；
  每帧渲染时先于提交刷新，内容 = 形状 ∪ 1px 描边环）：命中回 HTCLIENT，否则
  HTTRANSPARENT 交给下层窗口。消息回调里只做一次查表，不碰渲染。
- 进程启动第一步设 Per-Monitor-V2 DPI aware。建窗、消息坐标、mask、DIB 全用同一套
  物理像素，不存在逻辑 / 物理混用。
- 像素：CreateDIBSection 拿指针 → numpy 直写预乘 BGRA → UpdateLayeredWindow 提交
  （AlphaFormat = AC_SRC_ALPHA 逐像素 alpha；alpha=0 处的加色就是纯叠加）。

【画面】按 Phigros 4.1.0.1 安装包 sharedassets12 的 BlockRender / 材质 / GLSL 逐条复现
- BlockRender.LateUpdate：BlockCompose(pass0) → EdgeMask(edgeSize=1 直接 pass1) → ActiveBlock(pass0)。
  官方 gameplay 场景没有 PostProcessingManager/Bloom，ActiveBlock 里也没有 RPE 社区皮肤那套 5 轮 glow。
- BlockCompose(pass0, s38)：BlockNoise1（mirror，ST=2.13/1.02）两路位移，第二路 perp 位移 *0.83，
  disp*0.1 后采样 8px 的 NormalBlockRT（只有 ANormal 位；disabled/ready 官方不画）。
- EdgeMask(s32)：4px 网格 3x3 邻域 max 减自身，_DilateTexelSize=1/4屏；结果乘 _EdgeOpacity=0.8。
- ActiveBlock(s36 pass0)：颜色取真实材质 —— EdgeColor=(1,.330189,.330189)、
  FillColor=(.713207,.235493,.235493)、SparkTint=(1,.284906,.284906)；_FillOpacity=.667，
  _FillStrength=.667，_DisplaceBlendIntensity=.411，_SparkMapOpacity=5.69，_SparkDisplaceIntensity=2.39。
  rgb = comp*fill + edge*EdgeColor，alpha = comp*.667 + edge（One/OneMinusSrcAlpha 的源色不预乘）。
- 底图：官方把相机颜色 Blit 到 1/6 屏 sceneColorRT（双线性 = 2x2 四像素均值）；ActiveBlock 先把
  uv 吸附到 6px 格中心 + disp*0.15，再用 Point 采样，所以文字/图像会呈 6px 马赛克块状变形。
- 火花：PointNoise(128, repeat) 按 uv*(3.0,1.2)+disp*2.39 采样；有火花的像素把底图 rgb2hsv，
  按 sparkVec=spark*dispAvg*5.69*SparkTint 偏移 (h+.2*r, s+.2*g, v+.2*b) 再 hsv2rgb，和原底图做
  overlay(按 base 是否>=0.5 选 1-2(1-base)(1-blend) / 2*base*blend)。
- 默认 DX=2 渲染网格（2px 一块）：与安装包 GPU 逐像素结果平均误差 <1/255，肉眼等价；
  DX=1 可做到 mean 0.02~0.03/255、max 1（真正逐像素），但 CPU 耗时约 4 倍，60fps 会吃紧。
- 预分配全部大数组；render() 只写 out。JIT(numba) 覆盖主循环；touch 分支用 numpy 向量化局部算。

【触摸】逐项照官方 main.glsl / touchMask.glsl 的默认值
- 按下 0.1s 内 hover 0→1 线性生长；触摸斑半径 = 0.25 屏高 × hover。
- 按住：噪域 rgb *= 1 + shine，shine = smoothstep(径向)^0.41 × (0.63~1.0 按 sin(t·43)
  脉动) × 2.0，半径 0.5 屏高；取样点再被 6px 块状 BlockNoise 位移扰动，边缘毛糙。
  只在按住时存在，松手即消失（官方如此）。
- 细胞网格光斑：格距 0.11 屏高；格坐标被 FD_Noise 位移最多 1 格；每格圆心每秒
  重定位 9.3 次、两次定位间 smoothstep 插值；SDF = smoothstep((dist-0.34)/0.63)，
  颜色 (2s, s, s) 即纯红→粉白；整层被「位移 0.08 的 hover 膜」开槽并裁在未位移的
  hover 膜内，与纯红 core 做逐通道 Overlay 后加到画面上（不裁形状，可溢出到形状外）。
- 松手 0.1s 内 hover 1→0 线性缩小淡出。
- 触摸的平滑量在半分辨率上算，再 ×2 最近邻放大（都是低频，省 3/4 的量）。
- hover 膜 / 细胞 SDF / Overlay 只在触点周围的局部矩形里算：半宽 = r + 位移上限（16:9 下约
  0.70 × 0.61 屏高）。矩形外这三项恒为 0，所以只算矩形与全画面的算法逐位相同。
- 乘亮是唯一的逐像素项，用低成本近似：每个 6px 抖动块在块心求一次（抖动值与逐像素算法用的是
  同一套块下标和 hash），径向衰减在块内取常量，按块放大后整行连续地乘到画面上。与逐像素算法的
  差：乘数平均 |Δ| ≈ 0.01，圆斑最外沿（斜率趋于无穷处）最大 ≈ 0.2；该效果自身的 6px 块间抖动
  比这大两个数量级。

【输入】
- WM_LBUTTONDOWN（只有落在形状内才收得到）→ 开始按压 + SetCapture；WM_MOUSEMOVE
  更新触点；WM_LBUTTONUP → 进入松手并立刻 ReleaseCapture；WM_CAPTURECHANGED
  （捕获被别人拿走）→ 兜底进入松手。渲染循环每帧再用 GetCursorPos /
  GetAsyncKeyState 轮询一次：万一捕获是受限的（非前台线程），也能跟到窗外并收尾。
- 全程不 SetForegroundWindow、不加子控件；ESC（GetAsyncKeyState 轮询）退出。

【耗时 / 降级】python noise_touch_layer.py --bench N（不开窗，不含 UpdateLayeredWindow）。
实测（Linux / numpy 2.5 / 2 vCPU，10 帧平均；原版数字是同一台机器上的）：
  720×480  1/1  空闲 4.9~5.5 ms/帧（原 15.1）   按住 6.5~7.8（原 38.6）
  1152×648 1/2  空闲 3.6~4.3（原 16.7）         按住 5.4~5.6（原 31.0）
Windows 上的绝对值会不一样，AUTO_DEGRADE 会按实际耗时自己降级：连续超预算半帧以上，先把
渲染分辨率降到 1/2（像素数 1/4），再降到 30fps。mask 始终是物理分辨率（半分辨率渲染时最近邻放大回去）。
"""

import argparse
import base64
import ctypes
import math
import os
import random
import sys
import threading
import time
import zlib

import numpy as np

try:
    from numba import njit as _njit, prange as _prange
    import numba as _numba
    # 并行只开 4 线程：再往上对 60fps 没帮助，反而把整机 CPU 吃满
    _numba.set_num_threads(min(4, _numba.config.NUMBA_NUM_THREADS))
except Exception:  # 没装 numba 也能跑，只是用回 numpy 慢速路径
    def _njit(*a, **k):
        if a and callable(a[0]):
            return a[0]
        return lambda f: f
    _prange = range



# ============ 可调参数 ============
FPS = 60                      # 目标帧率
CELL = 4                      # 形状栅格（物理像素），照 noise_jagged.py
AREA = "-300,-200,300,200"    # 默认包围盒：RPE 绝对坐标 x0,y0,x1,y1（左下 / 右上）
AREAS = [                     # 多块清单：一行一块，想加几块就多写几行，重叠随便叠
    AREA,
    "@win",                   # 最左下角的 Win 开始图标：自动贴着屏幕左下角，大小跟着 DPI 走
]
DEFAULT_SCALE = 1.0           # 官方 NoiseField 管线固定按物理像素渲染（--scale 仅兼容旧命令，已忽略）
PRESS_GROW = 0.10             # 按下后 hover 0→1（秒）
RELEASE_FADE = 0.10           # 松手后 hover 1→0（秒）
AUTO_DEGRADE = True           # 超预算自动降级：2px→4px→8px 渲染网格，再不行降到 30fps
SCENE_SCALE = 6               # 官方 sceneColorRT：整屏缩到 1/6 再采样
SCENE_REFRESH = 0.25          # 底图刷新间隔（秒）：BitBlt 抓一块约 20~40ms，放后台线程 4Hz 刷，文字滚动跟得上也不抢主线程
SCENE_DISP_STRENGTH = 0.15    # 官方 activeDisplaceStrength：噪域里底层文字/图像被推歪的幅度
SCENE_DISP_SPEED = 1.5        # 官方 activeDisplaceSpeed

# ---- 触摸：官方 main.glsl / touchMask.glsl 的默认值 ----
T_RADIUS = 0.25               # touchRadius（屏高）
T_HOVER = 1.0                 # touchHoverStrength
T_BRIGHT = 2.0                # touchPosBrightness：shine 峰值，实际乘数 = 1 + shine
T_LOW = 0.63                  # touchPosLowThreshold：脉动下限
T_POS_R = 0.5                 # touchPosRadius（屏高）
T_POS_SPEED = 43.0            # touchPosShineSpeed
T_POS_FALLOFF = 0.41          # touchPosSDFFalloff
T_DISP_PX, T_DISP_SPEED, T_DISP_ST, T_DISP_STRENGTH = 8, 2.9, (0.55, 0.30), 0.08
NOISE_R, NOISE_S = 0.48, 1.0  # noiseRadius / noiseSmoothness
SDF_CELL, SDF_MOVE, SDF_OFF, SDF_SM = 0.11, 9.3, 0.34, 0.63
FD_ST, FD_EVO, FD_DIR = (1.50, 1.46), 0.03, 60.0
SHINE_PX, SHINE_ST, SHINE_SPEED, SHINE_STRENGTH = 6, (0.80, 0.30), 1.5, 0.15

_SQ2H = 0.7071067811865476
_OFF = 64 * 512               # texel 坐标先加它再取整，保证恒正；等价于 mod 512
_C33 = np.float32(33.3300018)


# ============================== 内嵌贴图 ==============================
def _textures():
    """官方贴图：BlockNoise1 / PointNoise 的 R 通道、FD_Noise 的 R/G 通道（逐行差分 + zlib + base64，无损）。"""
    raw = zlib.decompress(base64.b64decode("".join(_TEX_B64)))
    p = np.cumsum(np.frombuffer(raw, np.uint8).reshape(3, 256, 256), axis=1, dtype=np.uint8)
    rawp = zlib.decompress(base64.b64decode("".join(_POINT_B64)))
    pt = np.cumsum(np.frombuffer(rawp, np.uint8).reshape(128, 128), axis=1, dtype=np.uint8)
    return p[0], p[1], p[2], pt


# ============================== 小工具 ==============================
def _m256(c):
    """uv→texel 下标（镜像 wrap），折回 256 表。"""
    i = np.floor(c % 512.0).astype(np.intp)
    return np.where(i < 256, i, 511 - i)


def _hash(x, y):
    """nfHashScaled：TouchEffect 的 hash21 变体，float32 逐项照抄。"""
    px = (x * np.float32(0.1031)) % np.float32(1.0)
    py = (y * np.float32(0.1031)) % np.float32(1.0)
    d = px * (py + _C33) + py * (px + _C33) + px * (px + _C33)
    qx, qy = px + d, py + d
    return (qx * (qx + qy)) % np.float32(1.0)


def _dirhash(tick, seed):
    """nfDirectionHash。tick 是整数，fract 在 float64 里算，长时间运行不丢精度。"""
    a = np.float32((tick * 0.1031) % 1.0)
    s = np.float32(seed)
    d = a * (s + _C33) + s * (a + _C33) + a * (a + _C33)
    qx, qy = a + d, s + d
    return float((qx * (qx + qy)) % np.float32(1.0))


def _flow(t):
    """nfNoiseFlow(time·60)：每 1/60 秒换一个方向，中间 smoothstep 过渡。"""
    tick = math.floor(t * FD_DIR)
    w = t * FD_DIR - tick
    w = w * w * (3.0 - 2.0 * w)
    b0, b1 = _dirhash(tick, 0.381470025), _dirhash(tick, 0.93821007)
    a0, a1 = _dirhash(tick + 1, 0.381470025), _dirhash(tick + 1, 0.93821007)
    return 2.0 * b0 - 1.0 + (2.0 * a0 - 2.0 * b0) * w, 2.0 * b1 - 1.0 + (2.0 * a1 - 2.0 * b1) * w


class _Layer:
    """BlockNoise 的一个取样层。索引对行列可分离：行方向整行 take，列方向重复 / 跨步。

    列方向每像素跨 dx 个 texel：
      dx < 0.6（texel 比像素宽）  → 先取到 texel 分辨率，再按每 texel 覆盖的像素数展开（精确）
      dx ≥ 0.6（texel 比像素窄）  → 步长取整成 step 个 texel，整行 memcpy（白色噪声，密度差百分之几看不出）
    表是 512 周期（x 镜像后平铺）× 512 行（y 镜像），下标只需 mod 512。
    帧内零分配：行 gather 写进预分配的整宽暂存区（源、目标都连续才走 np.take 的快路径），
    mode A 直接返回暂存区的列切片视图，mode B 再在暂存区上按列下标取到紧凑缓冲。
    """

    def __init__(self, tex, scale, sx, sy, W, H, SW, SH, k):
        Wr = W // k
        self.Wr = Wr
        self.bx = 256.0 * scale[0] * (sx + (np.arange(Wr) + 0.5) * k) / SW
        self.by = 256.0 * scale[1] * (sy + (np.arange(H // k) + 0.5) * k) / SH
        dx = float(self.bx[1] - self.bx[0]) if Wr > 1 else 1.0
        tx = np.concatenate([tex, tex[:, ::-1]], axis=1)
        if dx >= 0.6:
            self.mode, self.step = "A", max(1, int(round(dx)))
            span = (Wr - 1) * self.step + 1
        else:
            self.mode, self.step = "B", 1
            span = int(math.ceil(Wr * dx)) + 3
        tbl = np.concatenate([tx] * int(math.ceil((512 + span + 4) / 512.0)), axis=1)
        tbl = np.ascontiguousarray(np.concatenate([tbl, tbl[::-1]], axis=0))
        if self.mode == "A" and self.step > 1:
            # 跨步取样只有 step 种相位，每种预抽一张，运行时就是整行 memcpy
            self.tbl = [np.ascontiguousarray(tbl[:, p::self.step]) for p in range(self.step)]
        else:
            self.tbl = tbl

        # 每帧复用的暂存区：整宽行 gather 用 _buf，mode B 另有紧凑输出 _out 和列下标 / 中间量
        Hr = H // k
        if self.mode == "B":
            self._buf = np.empty((Hr, self.tbl.shape[1]), tex.dtype)
            self._out = np.empty((Hr, Wr), tex.dtype)
            self._cols = np.empty(Wr, np.intp)
            self._f = np.empty(Wr, np.float64)
        elif self.step > 1:
            self._buf = [np.empty((Hr, tb.shape[1]), tex.dtype) for tb in self.tbl]
        else:
            self._buf = np.empty((Hr, self.tbl.shape[1]), tex.dtype)

    def pull(self, ox, oy):
        """按当前漂移（texel 单位）取出一整层 (Hr, Wr)：mode A 是暂存区的列切片视图，mode B 是紧凑缓冲。"""
        yi = np.floor((self.by + oy + _OFF) % 512.0).astype(np.intp)
        if self.mode == "A":
            p = int(math.floor(self.bx[0] + ox) % 512)
            tbl = self.tbl[p % self.step] if self.step > 1 else self.tbl
            buf = self._buf[p % self.step] if self.step > 1 else self._buf
            np.take(tbl, yi, 0, out=buf, mode="wrap")
            c0 = p // self.step if self.step > 1 else p
            return buf[:, c0:c0 + self.Wr]
        # mode B：第 x 列取第 m[x] 个 texel，m = floor(bx + 漂移) 单调不减，相邻列常共用一个 texel
        f, cols = self._f, self._cols
        np.add(self.bx, ox, out=f)
        np.add(f, _OFF, out=f)
        np.floor(f, out=f)
        np.copyto(cols, f, casting="unsafe")
        m0 = int(cols[0])
        np.take(self.tbl, yi, 0, out=self._buf, mode="wrap")
        np.subtract(cols, m0 - m0 % 512, out=cols)          # 绝对 texel 列 → 表内列（起点 m0 % 512）
        np.take(self._buf, cols, axis=1, out=self._out, mode="wrap")
        return self._out


# ===== 官方 NoiseField 忠实 CPU 渲染核心（RPE-Next NoiseField shader 逐 pass 复刻）=====
# -*- coding: utf-8 -*-
"""Official NoiseField (RPE-Next) faithful CPU renderer for desktop layered windows."""
import math
import numpy as np

_NF_SQ2 = 0.7071067811865476
_NF_T_RADIUS = 0.25
_NF_T_HOVER = 1.0
_NF_T_BRIGHT = 2.0
_NF_T_LOW = 0.63
_NF_T_POS_R = 0.5
_NF_T_POS_SPEED = 43.0
_NF_T_POS_FALLOFF = 0.41
_NF_T_POS_SDF_SM = 0.47
_NF_T_DISP_SPEED = 2.9
_NF_T_DISP_STRENGTH = 0.08
_NF_T_CELL = 0.11
_NF_T_MOVE = 9.3
_NF_T_OFF = 0.34
_NF_T_SM = 0.63
_NF_T_FD_ST = (1.50, 1.46)
_NF_T_FD_EVO = 0.03
_NF_T_FD_DIR = 60.0
_NF_OUTLINE = (0.95, 0.16, 0.14)


def _nf_hsv2rgb(h):
    p = np.clip(np.abs((np.array([h[0], h[0] + 2.0 / 3.0, h[0] + 1.0 / 3.0]) % 1.0) * 6.0 - 3.0) - 1.0, 0.0, 1.0)
    return np.array(h[2] * (1.0 + h[1] * (p - 1.0)), np.float32)


def _nf_rgb2hsv(c):
    r, g, b = c
    hi, lo = max(c), min(c)
    d = hi - lo
    h = 0.0
    if d > 1e-10:
        if hi == r:
            h = ((g - b) / d) % 6.0
        elif hi == g:
            h = (b - r) / d + 2.0
        else:
            h = (r - g) / d + 4.0
        h = (h / 6.0) % 1.0
    return h, (0.0 if hi <= 1e-10 else d / hi), hi


def _nf_variant(s, v):
    h, sa, va = _nf_rgb2hsv(_NF_OUTLINE)
    return _nf_hsv2rgb((h, min(1.0, sa * s), min(1.0, va * v)))


# 以下颜色直接取 Phigros 4.1.0.1 sharedassets12 的 ActiveBlock / DisabledBlock 材质序列化值，
# 不再用 RPE 社区皮肤那套基于 outlineColor(0.95,0.16,0.14) 的 HSV 变体推算。
_NF_C_EDGE = np.array([1.0, 0.330189, 0.330189], np.float32)
_NF_C_FILL = np.array([0.713207, 0.235493, 0.235493], np.float32)
_NF_C_SPARK = np.array([1.0, 0.284906, 0.284906], np.float32)
_NF_C_TOUCH = np.array([1.0, 0.0, 0.0], np.float32)      # _TouchGlowColor
_NF_C_GLOW = np.zeros(3, np.float32)                     # 官方 ActiveBlock shader 没有 glow 通道
_NF_C_DISABLED_FILL = np.array([0.497, 0.137669, 0.137669], np.float32)
_NF_C_DISABLED_SPARK = np.array([0.311321, 0.07783, 0.07783], np.float32)
_NF_C_SCENE = np.array([0.40, 0.23, 0.23], np.float32)
# 桌面适配（官方 shader 本身不改，只在喂 scene 时收一下）：
# 游戏里噪域底下的 sceneColorRT 是深色曲绘/背景，官方 overlay 几乎不改变填充色，所以默认红是深红；
# 桌面层采真实桌面，白色网页/白字亮度超过 0.5 会被官方 overlay 抬成粉白。
# 把送进着色公式的底图亮度上限收到 0.45（亮部归零，暗部原样），颜色观感回到游戏里的默认深红。
_NF_SCENE_CLAMP = 0.45
# 亮底上官方 _FillOpacity=0.667 仍会透出 33% 白底，整块发灰粉；底图越亮就把填充 alpha 往不透明抬一点
#（k=0.8 时纯白底 alpha≈0.933，深色底 alpha 保持官方 0.667 不变），保证亮/暗桌面上都是游戏那种深红。
_NF_SCENE_ALPHA_BOOST = 0.8


def _nf_hash(x, y):
    px = (x * np.float32(0.1031)) % np.float32(1.0)
    py = (y * np.float32(0.1031)) % np.float32(1.0)
    c33 = np.float32(33.3300018)
    d = px * (py + c33) + py * (px + c33) + px * (px + c33)
    qx, qy = px + d, py + d
    return (qx * (qx + qy)) % np.float32(1.0)


def _nf_dirhash(tick, seed):
    a = np.float32((tick * 0.1031) % 1.0)
    s = np.float32(seed)
    c33 = np.float32(33.3300018)
    d = a * (s + c33) + s * (a + c33) + a * (a + c33)
    qx, qy = a + d, s + d
    return float((qx * (qx + qy)) % np.float32(1.0))


def _nf_flow(t):
    tick = math.floor(t * _NF_T_FD_DIR)
    w = t * _NF_T_FD_DIR - tick
    w = w * w * (3.0 - 2.0 * w)
    b0, b1 = _nf_dirhash(tick, 0.381470025), _nf_dirhash(tick, 0.93821007)
    a0, a1 = _nf_dirhash(tick + 1, 0.381470025), _nf_dirhash(tick + 1, 0.93821007)
    return (2.0 * b0 - 1.0 + (2.0 * a0 - 2.0 * b0) * w,
            2.0 * b1 - 1.0 + (2.0 * a1 - 2.0 * b1) * w)


def _nf_smooth(x):
    x = np.clip(x, 0.0, 1.0)
    return x * x * (3.0 - 2.0 * x)


def _nf_build_mask(W, H, rect):
    mw, mh = max(1, W // 8), max(1, H // 8)
    yy, xx = np.mgrid[0:mh, 0:mw]
    px = (xx + 0.5) / mw * W
    py = (yy + 0.5) / mh * H
    x0, y0, x1, y1 = rect
    inside = (px >= x0) & (px < x1) & (py >= y0) & (py < y1)
    word = np.zeros((mh, mw), np.uint8)
    # Phigros 4.1.0.1 BlockRender 只把 activeBlockMaterial 画进相机颜色；桌面这块一直是激活态，
    # 所以只放 ANormal 位（bit0）。RPE 那套 bits 2/4 的 disabled/ready 层在本渲染链里根本不画。
    word[inside] |= 1 << 0
    return word


def _nf_up2(a, axis):
    """Linear 2x upsample one axis (sample at coarse centers, edges clamped)."""
    n = a.shape[axis]
    shp = list(a.shape); shp[axis] = n * 2
    out = np.empty(shp, np.float32)
    se = [slice(None)] * a.ndim; se[axis] = slice(0, None, 2)
    out[tuple(se)] = a
    sm = [slice(None)] * a.ndim; sm[axis] = slice(1, n * 2 - 1, 2)
    s0 = [slice(None)] * a.ndim; s0[axis] = slice(0, n - 1)
    s1 = [slice(None)] * a.ndim; s1[axis] = slice(1, n)
    out[tuple(sm)] = 0.5 * (a[tuple(s0)] + a[tuple(s1)])
    sl = [slice(None)] * a.ndim; sl[axis] = n * 2 - 1
    s_last = [slice(None)] * a.ndim; s_last[axis] = n - 1
    out[tuple(sl)] = a[tuple(s_last)]
    return out


@_njit(cache=False)
def _jit_active_comp(word, block, uA, vA, t):
    """active 遮罩：两路 BlockNoise 位移采样 word，替代逐帧 numpy 索引。"""
    mh, mw = word.shape
    MH = vA.shape[0]
    MW = uA.shape[1]
    comp = np.empty((MH, MW), np.float32)
    t1 = (t / 20.0) * 2.59
    h = 0.7071067811865476
    for y in range(MH):
        va = vA[y, 0]
        for x in range(MW):
            ua = uA[0, x]
            u1 = ua * 2.13 + h * t1
            v1 = va * 1.02 + h * t1
            # GL_MIRRORED_REPEAT：texel 下标先对 512 取欧几里得模再镜像。
            # 以前用 abs(floor)%512 在负坐标处会错 1 个 texel，时间久了位移样本会偏。
            ix = int(math.floor(u1 * 256.0)) % 512
            if ix >= 256:
                ix = 511 - ix
            iy = int(math.floor(v1 * 256.0)) % 512
            if iy >= 256:
                iy = 511 - iy
            d1 = block[iy, ix] - 0.5
            # 官方 BlockCompose pass0：第二路（perp 方向）位移是 perp * t * 0.83
            tp = t1 * 0.83
            u2 = ua * 2.13 - h * tp
            v2 = va * 1.02 + h * tp
            ix = int(math.floor(u2 * 256.0)) % 512
            if ix >= 256:
                ix = 511 - ix
            iy = int(math.floor(v2 * 256.0)) % 512
            if iy >= 256:
                iy = 511 - iy
            d2 = block[iy, ix] - 0.5
            mu = ua + (h * d1 - h * d2) * 0.1
            mv = va + (h * d1 + h * d2) * 0.1
            wx = int(math.floor(mu * mw))
            if wx < 0:
                wx = 0
            elif wx >= mw:
                wx = mw - 1
            wy = int(math.floor(mv * mh))
            if wy < 0:
                wy = 0
            elif wy >= mh:
                wy = mh - 1
            comp[y, x] = word[wy, wx] & 1
    return comp


@_njit(cache=False)
def _jit_edge_mask(comp, eix, eiy, eixm, eixp, eiym, eiyp):
    """EdgeMask pass1（edgeSize=1 时唯一的一趟）：3x3 邻域 max 减自身，4px 输出格子采样。

    真值来自安装包 s32_v3.glsl；官方 ActiveBlock 只吃这一张 edge 图，没有 RPE 的 5 轮 glow。
    """
    EH = eiy.shape[0]
    EW = eix.shape[0]
    edgeC = np.empty((EH, EW), np.float32)
    for y in range(EH):
        cy = eiy[y]
        cym = eiym[y]
        cyp = eiyp[y]
        for x in range(EW):
            cx = eix[x]
            c = comp[cy, cx]
            cxm = eixm[x]
            cxp = eixp[x]
            m = c
            v = comp[cy, cxm]
            if v > m:
                m = v
            v = comp[cy, cxp]
            if v > m:
                m = v
            v = comp[cym, cxm]
            if v > m:
                m = v
            v = comp[cym, cx]
            if v > m:
                m = v
            v = comp[cym, cxp]
            if v > m:
                m = v
            v = comp[cyp, cxm]
            if v > m:
                m = v
            v = comp[cyp, cx]
            if v > m:
                m = v
            v = comp[cyp, cxp]
            if v > m:
                m = v
            v = m - c
            if v < 0.0:
                v = 0.0
            elif v > 1.0:
                v = 1.0
            edgeC[y, x] = v
    return edgeC


@_njit(cache=False, parallel=True)
def _jit_disp_spark(block, point, pc_u, pc_v, SW, SH, tt):
    """位移场 + 火花强度：一次循环按位移采样两张表，替代多份大中间数组。"""
    Hr = pc_v.shape[0]
    Wr = pc_u.shape[1]
    du_d = np.empty((Hr, Wr), np.float32)
    dv_d = np.empty((Hr, Wr), np.float32)
    disp = np.empty((Hr, Wr), np.float32)
    sc = np.empty((Hr, Wr), np.float32)
    h = 0.7071067811865476
    NP = point.shape[0]
    ix1 = np.empty(Wr, np.int32)
    iy1 = np.empty(Hr, np.int32)
    ix2 = np.empty(Wr, np.int32)
    for x in range(Wr):
        u = pc_u[0, x]
        q1u = int(math.floor((u * 0.8 + h * tt) * SW / 6.0)) * 6.0 + 3.0
        q2u = int(math.floor((u * 0.8 - h * tt) * SW / 6.0)) * 6.0 + 3.0
        ix = int(math.floor(q1u / SW * 256.0)) % 512
        ix1[x] = 511 - ix if ix >= 256 else ix
        ix = int(math.floor(q2u / SW * 256.0)) % 512
        ix2[x] = 511 - ix if ix >= 256 else ix
    for y in range(Hr):
        v = pc_v[y, 0]
        q1v = int(math.floor((v * 0.3 + h * tt) * SH / 6.0)) * 6.0 + 3.0
        iy = int(math.floor(q1v / SH * 256.0)) % 512
        iy1[y] = 511 - iy if iy >= 256 else iy
    for y in _prange(Hr):
        vv = pc_v[y, 0]
        for x in range(Wr):
            uu = pc_u[0, x]
            a1 = block[iy1[y], ix1[x]]
            a2 = block[iy1[y], ix2[x]]
            du = h * (a1 - a2)
            dv = h * (a1 + a2 - 1.0)
            davg = (a1 + a2) * 0.5
            sx = int(math.floor((uu * 3.0 + du * 2.39) * NP)) % NP
            if sx < 0:
                sx += NP
            sy = int(math.floor((vv * 1.2 + dv * 2.39) * NP)) % NP
            if sy < 0:
                sy += NP
            du_d[y, x] = du
            dv_d[y, x] = dv
            disp[y, x] = davg
            sc[y, x] = point[sy, sx] * davg * 5.69
    return du_d, dv_d, disp, sc


@_njit(cache=False, parallel=True)
def _jit_scene_sample(scene, pcu6, pcv6, du_d, dv_d, strength):
    """按官方 ActiveBlock 的 sceneColorRT 采样：1/6 屏低分辨率底图 + 最近邻（Point）取样。

    scene 就是整屏抓下来抽成的 1/6 小图（每格 6px）；pcu6/pcv6 是官方先吸附到 6px
    格子中心后的 uv，再加 disp * _DisplaceStrength(0.15)。位移后仍用 Point，保持官方
    那种 6px 马赛克块状文字变形；RPE 的 bilinear 会把块边缘抹平，和安装包不一样。
    """
    Hr, Wr = du_d.shape
    sh, sw, _ = scene.shape
    out = np.empty((Hr, Wr, 3), np.float32)
    for y in _prange(Hr):
        for x in range(Wr):
            su = pcu6[y, x] + du_d[y, x] * strength
            sv = pcv6[y, x] + dv_d[y, x] * strength
            ix = int(math.floor(su * sw))
            iy = int(math.floor(sv * sh))
            if ix < 0:
                ix = 0
            elif ix >= sw:
                ix = sw - 1
            if iy < 0:
                iy = 0
            elif iy >= sh:
                iy = sh - 1
            out[y, x, 0] = scene[iy, ix, 0]
            out[y, x, 1] = scene[iy, ix, 1]
            out[y, x, 2] = scene[iy, ix, 2]
    return out


@_njit(cache=False)
def _jit_disabled(block, point, pcu_b, pcv_b, static_b, dfill, dspark_c, t):
    """静态禁用区底纹 + 火花：在 bh×bw 小网格上循环算完，替代两层 numpy 纹理索引。"""
    bh = pcv_b.shape[0]
    bw = pcu_b.shape[1]
    disR = np.empty((bh, bw), np.float32)
    disG = np.empty((bh, bw), np.float32)
    disB = np.empty((bh, bw), np.float32)
    tdd = (t / 20.0) * 0.3
    h = 0.7071067811865476
    NP = point.shape[0]
    for y in range(bh):
        v = pcv_b[y, 0]
        for x in range(bw):
            if not static_b[y, x]:
                disR[y, x] = 0.0
                disG[y, x] = 0.0
                disB[y, x] = 0.0
                continue
            u = pcu_b[0, x]
            # dPerp
            u1 = u * 0.5 - h * tdd
            v1 = v * 0.2 + h * tdd
            ix = abs(int(math.floor(u1 * 256.0))) % 512
            if ix >= 256:
                ix = 511 - ix
            iy = abs(int(math.floor(v1 * 256.0))) % 512
            if iy >= 256:
                iy = 511 - iy
            dPerp = block[iy, ix]
            # dDir
            u2 = u * 0.5 + h * tdd
            v2 = v * 0.2 + h * tdd
            ix = abs(int(math.floor(u2 * 256.0))) % 512
            if ix >= 256:
                ix = 511 - ix
            iy = abs(int(math.floor(v2 * 256.0))) % 512
            if iy >= 256:
                iy = 511 - iy
            dDir = block[iy, ix]
            davg = (dPerp + dDir) * 0.5
            du2 = h * (dDir - dPerp)
            dv2 = h * (dDir + dPerp - 1.0)
            sx = int(math.floor((u * 3.0 + du2 * 2.29) * NP)) % NP
            if sx < 0:
                sx += NP
            sy = int(math.floor((v * 1.2 + dv2 * 2.29) * NP)) % NP
            if sy < 0:
                sy += NP
            sc_d = point[sy, sx] * davg * 3.5
            disR[y, x] = (dfill[0] * 0.4 + sc_d * dspark_c[0])
            disG[y, x] = (dfill[1] * 0.4 + sc_d * dspark_c[1])
            disB[y, x] = (dfill[2] * 0.4 + sc_d * dspark_c[2])
    return disR, disG, disB


@_njit(cache=False, parallel=True)
def _jit_pack_expand(fB, fG, fR, al, mask_r, out, mask, DX, H, W, Hr, Wr):
    """打包并放大到物理像素，同时填命中遮罩；循环里一次写完，省掉两次 4x4 广播放大。"""
    for y in _prange(Hr):
        y0 = y * DX
        y1 = y0 + DX
        if y1 > H:
            y1 = H
        for x in range(Wr):
            vb = int(fB[y, x] * 255.0 + 0.5)
            if vb < 0:
                vb = 0
            elif vb > 255:
                vb = 255
            vg = int(fG[y, x] * 255.0 + 0.5)
            if vg < 0:
                vg = 0
            elif vg > 255:
                vg = 255
            vr = int(fR[y, x] * 255.0 + 0.5)
            if vr < 0:
                vr = 0
            elif vr > 255:
                vr = 255
            va = int(al[y, x] * 255.0 + 0.5)
            if va < 0:
                va = 0
            elif va > 255:
                va = 255
            mr = mask_r[y, x]
            x0 = x * DX
            x1 = x0 + DX
            if x1 > W:
                x1 = W
            for yy in range(y0, y1):
                for xx in range(x0, x1):
                    out[yy, xx, 0] = vb
                    out[yy, xx, 1] = vg
                    out[yy, xx, 2] = vr
                    out[yy, xx, 3] = va
                    mask[yy, xx] = mr


@_njit(cache=False)
def _jit_fpos(x, y):
    return x % y


@_njit(cache=False, parallel=True)
def _jit_main_touch(comp, edgeG, my, mx, eyc, exc,
                     scene_rgb, dispAvg, sc, static_map,
                     fill_c, edge_c, spark_c,
                     fR, fG, fB, al, mask_r, DX, H, W, Hr, Wr):
    """按住态的主体填充+描边+alpha（不打包），结果写进 fR/fG/fB/al，交给 _touch_effects 叠触摸层。"""
    for y in _prange(Hr):
        for x in range(Wr):
            cF = comp[my[y], mx[x]]
            eF = edgeG[eyc[y], exc[x]] * 0.8
            av = cF * 0.667 + eF
            if av < 0.0:
                av = 0.0
            elif av > 1.0:
                av = 1.0
            sr = scene_rgb[y, x, 0]
            sg = scene_rgb[y, x, 1]
            sb = scene_rgb[y, x, 2]
            raw_m = sr if sr > sg else sg
            if sb > raw_m:
                raw_m = sb
            if raw_m > 0.5:
                t = (raw_m - 0.5) * 2.0
                if t > 1.0:
                    t = 1.0
                av = 1.0 - (1.0 - av) * (1.0 - _NF_SCENE_ALPHA_BOOST * t)
            if sr > _NF_SCENE_CLAMP:
                sr = _NF_SCENE_CLAMP
            if sg > _NF_SCENE_CLAMP:
                sg = _NF_SCENE_CLAMP
            if sb > _NF_SCENE_CLAMP:
                sb = _NF_SCENE_CLAMP
            fb = dispAvg[y, x] * 0.411
            oR = 2.0 * sr - 1.0
            oR = 0.0 if oR < 0.0 else (1.0 if oR > 1.0 else oR)
            oG = 2.0 * sg - 1.0
            oG = 0.0 if oG < 0.0 else (1.0 if oG > 1.0 else oG)
            oB = 2.0 * sb - 1.0
            oB = 0.0 if oB < 0.0 else (1.0 if oB > 1.0 else oB)
            r = (fill_c[0] - fb) * 0.33333334 + 0.6666667 * oR
            g = (fill_c[1] - fb) * 0.33333334 + 0.6666667 * oG
            b = (fill_c[2] - fb) * 0.33333334 + 0.6666667 * oB
            scv = sc[y, x]
            if scv > 1e-7 and cF > 0.0001:
                # rgb2hsv（与官方 HLSLCC 等价的逐像素公式）
                hi = sr if sr > sg else sg
                if sb > hi:
                    hi = sb
                lo = sr if sr < sg else sg
                if sb < lo:
                    lo = sb
                ddv = hi - lo
                denom = ddv if ddv > 1e-10 else 1.0
                if hi == sr:
                    h0 = ((sg - sb) / denom) % 6.0
                elif hi == sg:
                    h0 = (sb - sr) / denom + 2.0
                else:
                    h0 = (sr - sg) / denom + 4.0
                h0 = (h0 / 6.0) % 1.0 if ddv > 1e-10 else 0.0
                s0 = (ddv / hi) if hi > 1e-10 else 0.0
                v0 = hi
                svr = scv * spark_c[0]
                svg = scv * spark_c[1]
                svb = scv * spark_c[2]
                hh = (h0 + 0.2 * svr) % 1.0
                ss = s0 + 0.2 * svg
                vv = v0 + 0.2 * svb
                pR = abs((hh % 1.0) * 6.0 - 3.0) - 1.0
                pR = 0.0 if pR < 0.0 else (1.0 if pR > 1.0 else pR)
                pG = abs(((hh + 0.6666667) % 1.0) * 6.0 - 3.0) - 1.0
                pG = 0.0 if pG < 0.0 else (1.0 if pG > 1.0 else pG)
                pB = abs(((hh + 0.3333333) % 1.0) * 6.0 - 3.0) - 1.0
                pB = 0.0 if pB < 0.0 else (1.0 if pB > 1.0 else pB)
                shR = vv * (1.0 + ss * (pR - 1.0))
                shG = vv * (1.0 + ss * (pG - 1.0))
                shB = vv * (1.0 + ss * (pB - 1.0))
                if shR >= 0.5:
                    pr = 1.0 - 2.0 * (1.0 - shR) * (1.0 - svr)
                else:
                    pr = 2.0 * shR * svr
                pr = 0.0 if pr < 0.0 else (1.0 if pr > 1.0 else pr)
                if shG >= 0.5:
                    pg = 1.0 - 2.0 * (1.0 - shG) * (1.0 - svg)
                else:
                    pg = 2.0 * shG * svg
                pg = 0.0 if pg < 0.0 else (1.0 if pg > 1.0 else pg)
                if shB >= 0.5:
                    pb = 1.0 - 2.0 * (1.0 - shB) * (1.0 - svb)
                else:
                    pb = 2.0 * shB * svb
                pb = 0.0 if pb < 0.0 else (1.0 if pb > 1.0 else pb)
                r += 0.6666667 * (pr - oR)
                g += 0.6666667 * (pg - oG)
                b += 0.6666667 * (pb - oB)
            fR[y, x] = r * cF + eF * edge_c[0]
            fG[y, x] = g * cF + eF * edge_c[1]
            fB[y, x] = b * cF + eF * edge_c[2]
            al[y, x] = av
            mask_r[y, x] = 1 if (cF > 0.5 or eF > 0.5 or static_map[y, x]) else 0


@_njit(cache=False, parallel=True)
def _jit_finish_idle(comp, edgeG, my, mx, eyc, exc,
                      scene_rgb, dispAvg, sc, static_map,
                      fill_c, edge_c, spark_c,
                      out, mask, DX, H, W, Hr, Wr):
    """空闲态一条龙：描边 + 底图位移填充 + 火花 overlay + 合成 + 打包放大。

    公式按 Phigros 4.1.0.1 安装包 s36_v1(s36 pass0) ActiveBlock 真值：
      edge = EffectRT * _EdgeOpacity(0.8)
      rgb  = comp * (fillBase + 0.667*(overlay(shiftedScene, sparkVec) - fillBase))
             + edge * _EdgeColor
      alpha= comp * _FillOpacity(0.667) + edge   （写进 RT 后 clamp 到 1）
    没有 RPE 的 5 轮 glow，也不再有 disabled 底纹（官方 BlockRender 不画 disabled 材质）。
    """
    for y in _prange(Hr):
        yy0 = y * DX
        yy1 = yy0 + DX
        if yy1 > H:
            yy1 = H
        for x in range(Wr):
            cF = comp[my[y], mx[x]]
            eF = edgeG[eyc[y], exc[x]] * 0.8
            al = cF * 0.667 + eF
            if al < 0.0:
                al = 0.0
            elif al > 1.0:
                al = 1.0
            sr = scene_rgb[y, x, 0]
            sg = scene_rgb[y, x, 1]
            sb = scene_rgb[y, x, 2]
            raw_m = sr if sr > sg else sg
            if sb > raw_m:
                raw_m = sb
            if raw_m > 0.5:
                t = (raw_m - 0.5) * 2.0
                if t > 1.0:
                    t = 1.0
                al = 1.0 - (1.0 - al) * (1.0 - _NF_SCENE_ALPHA_BOOST * t)
            if sr > _NF_SCENE_CLAMP:
                sr = _NF_SCENE_CLAMP
            if sg > _NF_SCENE_CLAMP:
                sg = _NF_SCENE_CLAMP
            if sb > _NF_SCENE_CLAMP:
                sb = _NF_SCENE_CLAMP
            fb = dispAvg[y, x] * 0.411
            # 没有火花时 sparkVec=0：官方 overlay(scene, 0) 把 <0.5 的通道压成 0、>=0.5 抬到 2s-1。
            oR = 2.0 * sr - 1.0
            oR = 0.0 if oR < 0.0 else (1.0 if oR > 1.0 else oR)
            oG = 2.0 * sg - 1.0
            oG = 0.0 if oG < 0.0 else (1.0 if oG > 1.0 else oG)
            oB = 2.0 * sb - 1.0
            oB = 0.0 if oB < 0.0 else (1.0 if oB > 1.0 else oB)
            fR = (fill_c[0] - fb) * 0.33333334 + 0.6666667 * oR
            fG = (fill_c[1] - fb) * 0.33333334 + 0.6666667 * oG
            fB = (fill_c[2] - fb) * 0.33333334 + 0.6666667 * oB

            scv = sc[y, x]
            if scv > 1e-7 and cF > 0.0001:
                hi = sr
                if sg > hi:
                    hi = sg
                if sb > hi:
                    hi = sb
                lo = sr
                if sg < lo:
                    lo = sg
                if sb < lo:
                    lo = sb
                ddv = hi - lo
                denom = ddv if ddv > 1e-10 else 1.0
                if hi == sr:
                    h0 = _jit_fpos((sg - sb) / denom, 6.0)
                elif hi == sg:
                    h0 = (sb - sr) / denom + 2.0
                else:
                    h0 = (sr - sg) / denom + 4.0
                if ddv > 1e-10:
                    h0 = _jit_fpos(h0 / 6.0, 1.0)
                else:
                    h0 = 0.0
                if hi > 1e-10:
                    s0 = ddv / hi
                else:
                    s0 = 0.0
                svr = scv * spark_c[0]
                svg = scv * spark_c[1]
                svb = scv * spark_c[2]
                hh = _jit_fpos(h0 + 0.2 * svr, 1.0)
                ss = s0 + 0.2 * svg
                vv = hi + 0.2 * svb
                pR = abs(_jit_fpos(hh, 1.0) * 6.0 - 3.0) - 1.0
                if pR < 0.0:
                    pR = 0.0
                elif pR > 1.0:
                    pR = 1.0
                pG = abs(_jit_fpos(hh + 0.6666667, 1.0) * 6.0 - 3.0) - 1.0
                if pG < 0.0:
                    pG = 0.0
                elif pG > 1.0:
                    pG = 1.0
                pB = abs(_jit_fpos(hh + 0.3333333, 1.0) * 6.0 - 3.0) - 1.0
                if pB < 0.0:
                    pB = 0.0
                elif pB > 1.0:
                    pB = 1.0
                shR = vv * (1.0 + ss * (pR - 1.0))
                shG = vv * (1.0 + ss * (pG - 1.0))
                shB = vv * (1.0 + ss * (pB - 1.0))
                # overlay
                pr = 2.0 * shR * svr if shR < 0.5 else 1.0 - 2.0 * (1.0 - shR) * (1.0 - svr)
                if pr < 0.0:
                    pr = 0.0
                elif pr > 1.0:
                    pr = 1.0
                pg = 2.0 * shG * svg if shG < 0.5 else 1.0 - 2.0 * (1.0 - shG) * (1.0 - svg)
                if pg < 0.0:
                    pg = 0.0
                elif pg > 1.0:
                    pg = 1.0
                pb = 2.0 * shB * svb if shB < 0.5 else 1.0 - 2.0 * (1.0 - shB) * (1.0 - svb)
                if pb < 0.0:
                    pb = 0.0
                elif pb > 1.0:
                    pb = 1.0
                fR += 0.6666667 * (pr - oR)
                fG += 0.6666667 * (pg - oG)
                fB += 0.6666667 * (pb - oB)

            fR = fR * cF + eF * edge_c[0]
            fG = fG * cF + eF * edge_c[1]
            fB = fB * cF + eF * edge_c[2]

            vb = int(fB * 255.0 + 0.5)
            if vb < 0:
                vb = 0
            elif vb > 255:
                vb = 255
            vg = int(fG * 255.0 + 0.5)
            if vg < 0:
                vg = 0
            elif vg > 255:
                vg = 255
            vr = int(fR * 255.0 + 0.5)
            if vr < 0:
                vr = 0
            elif vr > 255:
                vr = 255
            va = int(al * 255.0 + 0.5)
            if va < 0:
                va = 0
            elif va > 255:
                va = 255
            mr = 1 if (cF > 0.5 or eF > 0.5 or static_map[y, x]) else 0
            xx0 = x * DX
            xx1 = xx0 + DX
            if xx1 > W:
                xx1 = W
            for yy in range(yy0, yy1):
                for xx in range(xx0, xx1):
                    out[yy, xx, 0] = vb
                    out[yy, xx, 1] = vg
                    out[yy, xx, 2] = vr
                    out[yy, xx, 3] = va
                    mask[yy, xx] = mr

@_njit(cache=False)
def _jit_hash21(x, y):
    """nfHashScaled 的标量版（float32 运算顺序照抄 _nf_hash）。"""
    c31 = np.float32(0.1031)
    one = np.float32(1.0)
    c33 = np.float32(33.3300018)
    px = np.float32(x) * c31
    px = px % one
    py = np.float32(y) * c31
    py = py % one
    d = px * (py + c33) + py * (px + c33) + px * (px + c33)
    qx = px + d
    qy = py + d
    return (qx * (qx + qy)) % one


@_njit(cache=False, parallel=True)
def _jit_touch_shine_small(pu, pv, du, dv, tu, tv_gl, hs, aspect, t):
    """按住时触点周围的高光乘数，在 8px 小网格上算（与原 numpy 公式逐项一致）。"""
    Hs = pv.shape[0]
    Ws = pu.shape[1]
    out = np.empty((Hs, Ws), np.float32)
    cx = tu * aspect
    cy_td = 1.0 - tv_gl
    r = 0.25 * hs
    if r < 0.0001:
        r = 0.0001
    sdf_sm = 0.47
    strength = (0.63 + (1.0 - 0.63) * (0.5 + 0.5 * math.sin(t * 43.0))) * 2.0
    for y in _prange(Hs):
        v = pv[y, 0]
        for x in range(Ws):
            u = pu[0, x]
            px = (u + du[y, x] * 0.15) * aspect
            py = (1.0 - v) + dv[y, x] * 0.15
            dx = px - cx
            dy = py - cy_td
            e = math.sqrt(dx * dx + dy * dy)
            k = sdf_sm - abs(1.0 - e)
            if k < 0.0:
                k = 0.0
            k = (k / sdf_sm) * (k / sdf_sm) * sdf_sm
            d = (e if e < 1.0 else 1.0) - 0.25 * k
            xx = (d - 0.5) / (-0.5)
            if xx < 0.0:
                xx = 0.0
            elif xx > 1.0:
                xx = 1.0
            xx = xx * xx * (3.0 - 2.0 * xx)
            if xx < 1e-6:
                xx = 1e-6
            xx = xx ** 0.41
            out[y, x] = xx * strength
    return out


@_njit(cache=False, parallel=True)
def _jit_apply_touch_shine(fR, fG, fB, shine_s, ts, Hr, Wr):
    """把 8px 网格的 shine 最近邻放大乘到 2px 渲染网格的主色上。"""
    Hs = shine_s.shape[0]
    Ws = shine_s.shape[1]
    for y in _prange(Hr):
        ys = y // ts
        if ys >= Hs:
            ys = Hs - 1
        for x in range(Wr):
            xs = x // ts
            if xs >= Ws:
                xs = Ws - 1
            m = 1.0 + shine_s[ys, xs]
            fR[y, x] *= m
            fG[y, x] *= m
            fB[y, x] *= m


@_njit(cache=False, parallel=True)
def _jit_touch_effect_grid(block, FR, FG, pu, pv, j0, j1, i0, i1, t, tu, tv_gl, hs,
                           SW, SH, aspect, fx, fy, touch_c):
    """触点细胞光斑 + overlay 覆盖层（8px 网格块），输出 (i1-i0, j1-j0, 3)。"""
    rh = i1 - i0
    rw = j1 - j0
    eff = np.empty((rh, rw, 3), np.float32)
    tt = (t / 20.0) * 2.9
    dx = 0.7071067811865476
    dy = 0.7071067811865476
    cell_px = SH * 0.11
    if cell_px < 1e-5:
        cell_px = 1e-5
    anim = t * 9.3
    tick = math.floor(anim)
    aw = anim - tick
    aw = aw * aw * (3.0 - 2.0 * aw)
    hr = 0.25 * hs
    if hr < 0.0001:
        hr = 0.0001
    for iy in _prange(rh):
        cv = pv[i0 + iy, 0]
        for ix in range(rw):
            cu = pu[0, j0 + ix]
            tuv_u = cu * 0.55
            tuv_v = cv * 0.30
            # 位移膜：两个 BlockNoise 样本
            uu = tuv_u + dx * tt
            vv = tuv_v + dy * tt
            qu = (math.floor(uu * SW / 8.0) * 8.0 + 4.0) / SW
            qv = (math.floor(vv * SH / 8.0) * 8.0 + 4.0) / SH
            bx = int(math.floor(qu * 256.0)) % 512
            if bx >= 256:
                bx = 511 - bx
            by = int(math.floor(qv * 256.0)) % 512
            if by >= 256:
                by = 511 - by
            a = block[by, bx]
            uu = tuv_u - dy * tt
            vv = tuv_v + dx * tt
            qu = (math.floor(uu * SW / 8.0) * 8.0 + 4.0) / SW
            qv = (math.floor(vv * SH / 8.0) * 8.0 + 4.0) / SH
            bx = int(math.floor(qu * 256.0)) % 512
            if bx >= 256:
                bx = 511 - bx
            by = int(math.floor(qv * 256.0)) % 512
            if by >= 256:
                by = 511 - by
            b = block[by, bx]
            disp_u = dx * (a - 0.5) - dy * (b - 0.5)
            disp_v = dy * (a - 0.5) + dx * (b - 0.5)
            # 位移后的 hover 膜
            huu = cu + disp_u * 0.08
            hvv = cv + disp_v * 0.08
            dxh = (huu - tu) * aspect
            dyh = hvv - tv_gl
            d = math.sqrt(dxh * dxh + dyh * dyh)
            xr = d / hr
            if xr < 0.0:
                xr = 0.0
            elif xr > 1.0:
                xr = 1.0
            hv = (1.0 - (xr * xr * (3.0 - 2.0 * xr))) * hs
            g0 = (hv - (0.48 - 1.0)) / 2.0
            if g0 < 0.0:
                g0 = 0.0
            elif g0 > 1.0:
                g0 = 1.0
            gate = g0 * g0 * (3.0 - 2.0 * g0)
            c0 = hv
            if c0 < 0.0:
                c0 = 0.0
            elif c0 > 1.0:
                c0 = 1.0
            core = c0 * c0 * (3.0 - 2.0 * c0)
            # 细胞光斑坐标：FD_Noise 扰动 + hash 定位
            mu = cu * 1.50 + fx * 0.03
            mv = cv * 1.46 + fy * 0.03
            ixm = int(math.floor(mu * 256.0)) % 512
            if ixm >= 256:
                ixm = 511 - ixm
            iym = int(math.floor(mv * 256.0)) % 512
            if iym >= 256:
                iym = 511 - iym
            fd_u = FR[iym, ixm] * 2.0 - 1.0
            fd_v = FG[iym, ixm] * 2.0 - 1.0
            cell_u = cu * SW / cell_px + fd_u
            cell_v = cv * SH / cell_px + fd_v
            cxf = math.floor(cell_u)
            cyf = math.floor(cell_v)
            f_x = cell_u - cxf
            f_y = cell_v - cyf
            kx = cxf + tick
            ky = cyf + tick
            s0x = _jit_hash21(kx, ky)
            s0y = _jit_hash21(kx + 17.1700001, ky + 17.1700001)
            s1x = _jit_hash21(kx + 1.0, ky + 1.0)
            s1y = _jit_hash21(kx + 18.1700001, ky + 18.1700001)
            mx_ = s0x + (s1x - s0x) * aw
            my_ = s0y + (s1y - s0y) * aw
            ddx = f_x - mx_
            ddy = f_y - my_
            dd = math.sqrt(ddx * ddx + ddy * ddy)
            sdfv = (dd - 0.34) / 0.63
            if sdfv < 0.0:
                sdfv = 0.0
            elif sdfv > 1.0:
                sdfv = 1.0
            sdf = sdfv * sdfv * (3.0 - 2.0 * sdfv)
            # base_hv（不位移）闸门
            bxh = (cu - tu) * aspect
            byh = cv - tv_gl
            bd = math.sqrt(bxh * bxh + byh * byh)
            bxr = bd / hr
            if bxr < 0.0:
                bxr = 0.0
            elif bxr > 1.0:
                bxr = 1.0
            base_hv = (1.0 - (bxr * bxr * (3.0 - 2.0 * bxr))) * hs
            for ch in range(3):
                nt = touch_c[ch]
                ccv = sdf * (1.0 + nt)
                if ccv < 0.0:
                    ccv = 0.0
                elif ccv > 1.0:
                    ccv = 1.0
                nvec = gate * ccv
                gvec = core * nt
                if nvec >= 0.5:
                    ov = 1.0 - 2.0 * (1.0 - nvec) * (1.0 - gvec)
                else:
                    ov = 2.0 * nvec * gvec
                if ov < 0.0:
                    ov = 0.0
                elif ov > 1.0:
                    ov = 1.0
                ev = ov + 0.5 * gvec
                if base_hv <= 0.0001:
                    ev = 0.0
                eff[iy, ix, ch] = ev
    return eff


@_njit(cache=False, parallel=True)
def _jit_touch_add_effect(eff, fR, fG, fB, ts, si0, si1, sj0, sj1):
    """把 8px 小网格的触摸光斑按官方 2x 线性上采样规则叠到渲染网格（直接写，不再分配大数组）。"""
    rh = eff.shape[0]
    rw = eff.shape[1]
    eh = si1 - si0
    ew = sj1 - sj0
    inv = 1.0 / ts
    for yy in _prange(eh):
        iy = yy // ts
        ky = yy % ts
        wy = ky * inv
        jy = iy + 1
        if jy >= rh:
            jy = rh - 1
            wy = 0.0
        py = si0 + yy
        for xx in range(ew):
            ix = xx // ts
            kx = xx % ts
            wx = kx * inv
            jx = ix + 1
            if jx >= rw:
                jx = rw - 1
                wx = 0.0
            px = sj0 + xx
            for ch in range(3):
                v00 = eff[iy, ix, ch]
                v10 = eff[jy, ix, ch]
                v01 = eff[iy, jx, ch]
                v11 = eff[jy, jx, ch]
                top = v00 + (v01 - v00) * wx
                bot = v10 + (v11 - v10) * wx
                v = top + (bot - top) * wy
                if ch == 0:
                    fR[py, px] += v
                elif ch == 1:
                    fG[py, px] += v
                else:
                    fB[py, px] += v


class Field:
    """Faithful NoiseField renderer.  render(t, touch, out) writes premultiplied BGRA."""

    def __init__(self, W, H, sx, sy, SW, SH, body=None, S=None, DX=2):
        if body is None:
            body = (0, 0, W, H)
        BLOCK, FR, FG, POINT = _textures()
        self.k = 1
        self.W, self.H, self.SW, self.SH = W, H, SW, SH
        self.aspect = SW / float(SH)
        self.body = tuple(body)
        self.DX = int(DX)
        self.MW, self.MH = SW // 8, SH // 8
        self.EW, self.EH = SW // 4, SH // 4
        self.BLOCK = BLOCK.astype(np.float32) / 255.0
        self.POINT = POINT.astype(np.float32) / 255.0
        self.FR = FR.astype(np.float32) / 255.0
        self.FG = FG.astype(np.float32) / 255.0
        bx, by, bw, bh = body
        self.word = _nf_build_mask(SW, SH, (sx + bx, sy + by, sx + bx + bw, sy + by + bh))
        self.Wr = (W + self.DX - 1) // self.DX
        self.Hr = (H + self.DX - 1) // self.DX
        Wr, Hr = self.Wr, self.Hr
        xs = sx + np.arange(Wr, dtype=np.float32) * self.DX
        ys = sy + np.arange(Hr, dtype=np.float32) * self.DX
        # 取每个 4px 块中心采样：4px 输出格与官方 effectRT(1/4 屏) 一一对应；
        # 同时让 6px 的位移/底图网格在块内取多数块（用块左上角 +0.5 会系统性偏左 2px）。
        pc_u = (xs + self.DX * 0.5) / SW
        pc_v = (ys + self.DX * 0.5) / SH
        self.pc_u = pc_u[None, :].astype(np.float32)
        self.pc_v = pc_v[:, None].astype(np.float32)
        self.mx = np.clip(np.floor(pc_u * self.MW).astype(np.int32), 0, self.MW - 1)
        self.my = np.clip(np.floor(pc_v * self.MH).astype(np.int32), 0, self.MH - 1)
        self.ex = np.clip(np.floor(pc_u * self.EW).astype(np.int32), 0, self.EW - 1)
        self.ey = np.clip(np.floor(pc_v * self.EH).astype(np.int32), 0, self.EH - 1)
        self.ex0 = max(0, int(self.ex.min()) - 7)
        self.ex1 = min(self.EW, int(self.ex.max()) + 8)
        self.ey0 = max(0, int(self.ey.min()) - 7)
        self.ey1 = min(self.EH, int(self.ey.max()) + 8)
        self.CW, self.CH = self.ex1 - self.ex0, self.ey1 - self.ey0
        self.uA = ((np.arange(self.MW) + 0.5) / self.MW)[None, :].astype(np.float32)
        self.vA = ((np.arange(self.MH) + 0.5) / self.MH)[:, None].astype(np.float32)
        self.uE = ((np.arange(self.ex0, self.ex1) + 0.5) / self.EW)[None, :].astype(np.float32)
        self.vE = ((np.arange(self.ey0, self.ey1) + 0.5) / self.EH)[:, None].astype(np.float32)
        mh, mw = self.word.shape
        ix = np.clip(np.floor(self.uA * mw).astype(np.int32), 0, mw - 1)
        iy = np.clip(np.floor(self.vA * mh).astype(np.int32), 0, mh - 1)
        # 命中区几何（整块矩形按 8px 掩码格取整）：只用于鼠标命中 mask 的包围部分，
        # 官方画面里没有 disabled 底层，这里不再拿 bit2 去画任何像素。
        self.cd_r = (self.word[iy, ix] & 1).astype(np.float32)
        self.static = (self.cd_r[self.my[:, None], self.mx[None, :]] > 0.5)
        self.eyc = self.ey - self.ey0
        self.exc = self.ex - self.ex0
        # glow linear sampling (config.json effects.filter = linear)
        gx = pc_u * self.EW - 0.5
        gy = pc_v * self.EH - 0.5
        gx0 = np.floor(gx).astype(np.int32)
        gy0 = np.floor(gy).astype(np.int32)
        self.gfx = (gx - gx0).astype(np.float32)[None, :]
        self.gfy = (gy - gy0).astype(np.float32)[:, None]
        gx0l, gy0l = gx0 - self.ex0, gy0 - self.ey0
        self.gx0c = np.clip(gx0l, 0, self.CW - 1)
        self.gx1c = np.clip(gx0l + 1, 0, self.CW - 1)
        self.gy0c = np.clip(gy0l, 0, self.CH - 1)
        self.gy1c = np.clip(gy0l + 1, 0, self.CH - 1)
        syi = np.where(self.static.any(1))[0]
        sxi = np.where(self.static.any(0))[0]
        if len(syi):
            self.by0, self.by1 = int(syi[0]), int(syi[-1]) + 1
            self.bx0, self.bx1 = int(sxi[0]), int(sxi[-1]) + 1
        else:
            self.by0 = self.by1 = self.bx0 = self.bx1 = 0
        self.static_b = self.static[self.by0:self.by1, self.bx0:self.bx1]
        self.pcu_b = self.pc_u[:, self.bx0:self.bx1]
        self.pcv_b = self.pc_v[self.by0:self.by1, :]
        # work buffers
        Hr, Wr = Hr, Wr
        self.edgeC = np.empty((self.CH, self.CW), np.float32)
        self.glowC = np.empty((self.CH, self.CW), np.float32)
        self.tmpE = np.empty((self.CH, self.CW), np.float32)
        self.curG = np.empty((self.CH, self.CW), np.float32)
        self.maxE = np.empty((self.CH, self.CW), np.float32)
        self.hbuf = np.empty((self.CH, self.CW), np.float32)
        self.pbuf = np.empty((Hr, Wr), np.float32)
        self.compF = np.empty((Hr, Wr), np.float32)
        self.edgeF = np.empty((Hr, Wr), np.float32)
        self.glowF = np.empty((Hr, Wr), np.float32)
        self.alpha = np.empty((Hr, Wr), np.float32)
        self.mask_r = np.empty((Hr, Wr), np.uint8)
        self.fR = np.empty((Hr, Wr), np.float32)
        self.fG = np.empty((Hr, Wr), np.float32)
        self.fB = np.empty((Hr, Wr), np.float32)
        self.abuf = np.empty((Hr, Wr), np.float32)
        self.sbuf = np.empty((Hr, Wr), np.float32)
        self.rowM = np.empty((Hr, self.MW), np.float32)
        self.rowE = np.empty((Hr, self.CW), np.float32)
        self.rowG = np.empty((Hr, self.CW), np.float32)
        self.small = np.empty((Hr, Wr, 4), np.uint8)
        self.mask = np.empty((H, W), np.uint8)
        # numba 快路径用的索引/坐标表（只跟几何有关，初始化时算一次）
        self.eix = np.clip(np.floor(self.uE[0] * self.MW).astype(np.int32),
                           0, self.MW - 1)
        self.eiy = np.clip(np.floor(self.vE[:, 0] * self.MH).astype(np.int32),
                           0, self.MH - 1)
        # 官方 edge.glsl / glow.glsl 的 uv ± targetTexelSize（4px）落在
        # NEAREST 的 1/8 屏 activeCompose 上的真实索引（奇偶格不对称）
        rx = self.MW / float(self.EW)
        ry = self.MH / float(self.EH)
        exs = np.arange(self.ex0, self.ex1, dtype=np.float64) + 0.5
        eys = np.arange(self.ey0, self.ey1, dtype=np.float64) + 0.5
        self.eixm = np.clip(np.floor((exs - 1.0) * rx).astype(np.int32), 0, self.MW - 1)
        self.eixp = np.clip(np.floor((exs + 1.0) * rx).astype(np.int32), 0, self.MW - 1)
        self.eiym = np.clip(np.floor((eys - 1.0) * ry).astype(np.int32), 0, self.MH - 1)
        self.eiyp = np.clip(np.floor((eys + 1.0) * ry).astype(np.int32), 0, self.MH - 1)
        self.eax = np.clip(np.arange(self.ex0, self.ex1) // 2, 0, self.MW - 1).astype(np.int32)
        self.eay = np.clip(np.arange(self.ey0, self.ey1) // 2, 0, self.MH - 1).astype(np.int32)
        pcu6 = np.floor(self.pc_u * (SW / 6.0)) * 6.0 + 3.0
        pcv6 = np.floor(self.pc_v * (SH / 6.0)) * 6.0 + 3.0
        self.pcu6 = np.broadcast_to(pcu6 / SW, (Hr, Wr)).astype(np.float32).copy()
        self.pcv6 = np.broadcast_to(pcv6 / SH, (Hr, Wr)).astype(np.float32).copy()
        self.c_fill = np.array(_NF_C_FILL, np.float32)
        self.c_edge = np.array(_NF_C_EDGE, np.float32)
        self.c_glow = np.array(_NF_C_GLOW, np.float32)
        self.c_spark = np.array(_NF_C_SPARK, np.float32)
        self.dfill_c = np.array(_NF_C_DISABLED_FILL, np.float32)
        self.dspark_c = np.array(_NF_C_DISABLED_SPARK, np.float32)
        self.scene_dummy = np.empty((Hr, Wr, 3), np.float32)
        self.scene_dummy[:] = _NF_C_SCENE
        self.dis_dummy = np.zeros((1, 1), np.float32)

    def _nf_axis(self, vals):
        ix = np.floor(vals * 256.0).astype(np.int32) % 512
        return np.where(ix >= 256, 511 - ix, ix)

    def _tex_mirror(self, tex, uu, vv):
        n = tex.shape[0]
        ix = np.floor(uu * n).astype(np.int32) % (2 * n)
        ix = np.where(ix >= n, 2 * n - 1 - ix, ix)
        iy = np.floor(vv * n).astype(np.int32) % (2 * n)
        iy = np.where(iy >= n, 2 * n - 1 - iy, iy)
        return tex[iy, ix]

    def _nf_texture_block(self, uu, vv):
        # BlockNoise 256x256, mirror, nearest
        return self._tex_mirror(self.BLOCK, uu, vv)

    def _nf_hover_at(self, uu, vv, tu, tv, hs):
        dx = (uu - tu) * self.aspect
        dy = vv - tv
        d = np.sqrt(dx * dx + dy * dy)
        r = max(_NF_T_RADIUS * hs, 0.0001)
        x = np.clip(d / r, 0.0, 1.0)
        fade = 1.0 - (x * x * (3.0 - 2.0 * x))
        return fade * hs

    def _touch_effects(self, t, touch):
        """Add nfTouchShine (while pressed) / nfTouchEffect overlay to fR/G/B.
        Touch fields are low-frequency overlays; they are evaluated on a 4px
        physical grid and nearest-expanded back to the 2px render grid (official
        shader evaluates per pixel; visually identical at this softness)."""
        tu, tv_gl, hs, pressing = touch
        if hs <= 0.0001:
            return
        Wr, Hr = self.Wr, self.Hr
        DX = self.DX
        # touch fields live on an 8px physical grid (soft overlays; keeps press cost low)
        ts = max(1, 8 // DX)
        if not hasattr(self, '_tu_1d') or getattr(self, '_tstep', None) != ts:
            self._tstep = ts
            self._tu_1d = self.pc_u[:, ::ts].copy()
            self._tv_1d = (1.0 - self.pc_v[::ts, :]).copy()
            self._tx_0 = float(self.pc_u[0, 0]) * self.SW - 0.5
            self._ty_0 = float(self.pc_v[0, 0]) * self.SH - 0.5
        pu = self._tu_1d
        pv = self._tv_1d
        Ws, Hs = pu.shape[1], pv.shape[0]
        if pressing:
            du = self._last_du_sub
            dv = self._last_dv_sub
            shine_s = _jit_touch_shine_small(pu, pv, du, dv, tu, tv_gl, hs, self.aspect, t)
            _jit_apply_touch_shine(self.fR, self.fG, self.fB, shine_s, ts, Hr, Wr)
        margin = _NF_T_RADIUS * hs * self.SH + 6.0
        x_td = tu * self.SW
        y_td = (1.0 - tv_gl) * self.SH
        tstep_px = DX * ts
        j0 = max(0, int(math.floor((x_td - margin - self._tx_0) / tstep_px)))
        j1 = min(Ws, int(math.ceil((x_td + margin - self._tx_0) / tstep_px)) + 1)
        i0 = max(0, int(math.floor((y_td - margin - self._ty_0) / tstep_px)))
        i1 = min(Hs, int(math.ceil((y_td + margin - self._ty_0) / tstep_px)) + 1)
        if j1 <= j0 or i1 <= i0:
            return
        fx, fy = _nf_flow(t)
        eff = _jit_touch_effect_grid(self.BLOCK, self.FR, self.FG, pu, pv, j0, j1, i0, i1,
                                     t, tu, tv_gl, hs, self.SW, self.SH, self.aspect,
                                     fx, fy, np.asarray(_NF_C_TOUCH, np.float32))
        si0, si1 = i0 * ts, min(Hr, i1 * ts)
        sj0, sj1 = j0 * ts, min(Wr, j1 * ts)
        _jit_touch_add_effect(eff, self.fR, self.fG, self.fB, ts, si0, si1, sj0, sj1)

    def render(self, t, touch, out, scene=None):
        W, H, SW, SH, MW, MH, DX = self.W, self.H, self.SW, self.SH, self.MW, self.MH, self.DX
        Wr, Hr = self.Wr, self.Hr
        # ---- active comp (MW, MH)：官方 BlockCompose pass0 ----
        comp = _jit_active_comp(self.word, self.BLOCK, self.uA, self.vA, t)
        # ---- EdgeMask pass1（edgeSize=1）：只出 edge，不再算 RPE 那 5 轮 glow ----
        edgeC = _jit_edge_mask(comp, self.eix, self.eiy,
                               self.eixm, self.eixp, self.eiym, self.eiyp)
        # ---- gather to render grid（只有按住触摸时走通用 numpy 合成路径；空闲走 JIT 一条龙） ----
        if touch is not None:
            self.edgeC[:] = edgeC
            compF, edgeF = self.compF, self.edgeF
            np.take(comp, self.my, axis=0, out=self.rowM)
            np.take(self.rowM, self.mx, axis=1, out=compF)
            np.take(self.edgeC, self.eyc, axis=0, out=self.rowE)
            np.take(self.rowE, self.exc, axis=1, out=edgeF)
        # ---- main fill: 官方 sceneColorRT 采样 + 位移 + HSV 火花 + overlay ----
        tt = (t / 20.0) * SCENE_DISP_SPEED
        du_d, dv_d, dispAvg, sc = _jit_disp_spark(
            self.BLOCK, self.POINT, self.pc_u, self.pc_v, SW, SH, tt)
        ts = max(1, 8 // DX)
        self._last_du_sub = du_d[::ts, ::ts].copy()
        self._last_dv_sub = dv_d[::ts, ::ts].copy()
        if touch is None:
            if scene is None:
                scene_rgb = self.scene_dummy
            else:
                scene_rgb = _jit_scene_sample(scene, self.pcu6, self.pcv6,
                                              du_d, dv_d, SCENE_DISP_STRENGTH)
            _jit_finish_idle(comp, edgeC, self.my, self.mx,
                             self.eyc, self.exc,
                             scene_rgb, dispAvg, sc, self.static,
                             self.c_fill, self.c_edge, self.c_spark,
                             out, self.mask, DX, H, W, Hr, Wr)
            return out
        # 按住态：主填充/描边/alpha 走同一套 JIT 公式写到平面缓冲，再叠触摸层、统一打包
        if scene is None:
            scene_rgb = self.scene_dummy
        else:
            scene_rgb = _jit_scene_sample(scene, self.pcu6, self.pcv6,
                                          du_d, dv_d, SCENE_DISP_STRENGTH)
        fR, fG, fB, al = self.fR, self.fG, self.fB, self.alpha
        _jit_main_touch(comp, edgeC, self.my, self.mx, self.eyc, self.exc,
                        scene_rgb, dispAvg, sc, self.static,
                        self.c_fill, self.c_edge, self.c_spark,
                        fR, fG, fB, al, self.mask_r, DX, H, W, Hr, Wr)
        self._touch_effects(t, touch)
        _jit_pack_expand(fB, fG, fR, al, self.mask_r, out, self.mask, DX, H, W, Hr, Wr)
        return out

# ============================== Win32 ==============================
WS_EX_TOPMOST, WS_EX_LAYERED, WS_EX_TOOLWINDOW, WS_EX_NOACTIVATE = 0x8, 0x80000, 0x80, 0x8000000
GWL_EXSTYLE = -20
WDA_EXCLUDEFROMCAPTURE = 0x11   # 抓屏排除：屏幕抓图看不到本窗，只拍得到下面的真实桌面
WS_POPUP, SW_SHOWNA, ULW_ALPHA, AC_SRC_OVER, AC_SRC_ALPHA = 0x80000000, 8, 2, 0, 1
HTCLIENT, HTTRANSPARENT, IDC_ARROW, VK_ESCAPE, VK_LBUTTON = 1, -1, 32512, 0x1B, 0x01
PM_REMOVE = 1
WM_DESTROY, WM_CLOSE, WM_ERASEBKGND = 0x2, 0x10, 0x14
WM_SETCURSOR, WM_NCHITTEST, WM_MOUSEMOVE = 0x20, 0x84, 0x200
WM_LBUTTONDOWN, WM_LBUTTONUP, WM_RBUTTONDOWN, WM_RBUTTONUP = 0x201, 0x202, 0x204, 0x205
WM_MBUTTONDOWN, WM_MBUTTONUP, WM_XBUTTONDOWN, WM_XBUTTONUP = 0x207, 0x208, 0x20B, 0x20C
WM_CAPTURECHANGED, WM_QUIT, WM_DISPLAYCHANGE, WM_DPICHANGED = 0x215, 0x12, 0x7E, 0x2E0
_EAT = (WM_RBUTTONDOWN, WM_RBUTTONUP, WM_MBUTTONDOWN, WM_MBUTTONUP, WM_XBUTTONDOWN, WM_XBUTTONUP)
LRESULT = ctypes.c_ssize_t
WNDCALL = getattr(ctypes, "WINFUNCTYPE", ctypes.CFUNCTYPE)   # 非 Windows 上只为能 import / 编译检查
WNDPROC = WNDCALL(LRESULT, ctypes.c_void_p, ctypes.c_uint, ctypes.c_void_p, ctypes.c_void_p)
WNDENUMPROC = WNDCALL(ctypes.c_bool, ctypes.c_void_p, ctypes.c_void_p)


class BITMAPINFOHEADER(ctypes.Structure):
    _fields_ = [
        ("biSize", ctypes.c_uint32), ("biWidth", ctypes.c_int32), ("biHeight", ctypes.c_int32),
        ("biPlanes", ctypes.c_uint16), ("biBitCount", ctypes.c_uint16),
        ("biCompression", ctypes.c_uint32), ("biSizeImage", ctypes.c_uint32),
        ("biXPelsPerMeter", ctypes.c_int32), ("biYPelsPerMeter", ctypes.c_int32),
        ("biClrUsed", ctypes.c_uint32), ("biClrImportant", ctypes.c_uint32),
    ]


class BITMAPINFO(ctypes.Structure):
    _fields_ = [("bmiHeader", BITMAPINFOHEADER), ("bmiColors", ctypes.c_uint32 * 3)]


class BLENDFUNCTION(ctypes.Structure):
    _fields_ = [("BlendOp", ctypes.c_ubyte), ("BlendFlags", ctypes.c_ubyte),
                ("SourceConstantAlpha", ctypes.c_ubyte), ("AlphaFormat", ctypes.c_ubyte)]


class WNDCLASSW(ctypes.Structure):
    _fields_ = [
        ("style", ctypes.c_uint), ("lpfnWndProc", ctypes.c_void_p), ("cbClsExtra", ctypes.c_int),
        ("cbWndExtra", ctypes.c_int), ("hInstance", ctypes.c_void_p), ("hIcon", ctypes.c_void_p),
        ("hCursor", ctypes.c_void_p), ("hbrBackground", ctypes.c_void_p),
        ("lpszMenuName", ctypes.c_wchar_p), ("lpszClassName", ctypes.c_wchar_p),
    ]


class POINT(ctypes.Structure):
    _fields_ = [("x", ctypes.c_long), ("y", ctypes.c_long)]


class RECT(ctypes.Structure):
    _fields_ = [("left", ctypes.c_long), ("top", ctypes.c_long), ("right", ctypes.c_long), ("bottom", ctypes.c_long)]


class MONITORINFO(ctypes.Structure):
    _fields_ = [("cbSize", ctypes.c_uint32), ("rcMonitor", RECT), ("rcWork", RECT), ("dwFlags", ctypes.c_uint32)]


class MSG(ctypes.Structure):
    _fields_ = [("hwnd", ctypes.c_void_p), ("message", ctypes.c_uint), ("wParam", ctypes.c_void_p),
                ("lParam", ctypes.c_void_p), ("time", ctypes.c_uint), ("pt", POINT)]


def _bmi(w, h):
    bi = BITMAPINFO()
    hdr = bi.bmiHeader
    hdr.biSize = ctypes.sizeof(BITMAPINFOHEADER)
    hdr.biWidth, hdr.biHeight = w, -h            # 负高度 = top-down，numpy 第 0 行就是屏幕顶
    hdr.biPlanes, hdr.biBitCount, hdr.biCompression = 1, 32, 0
    return bi


def _set_dpi_aware():
    """进程设成 Per-Monitor-V2 DPI aware（不行就逐级退）。必须在建窗和取屏幕尺寸之前调。"""
    u = ctypes.windll.user32
    try:
        u.SetProcessDpiAwarenessContext.argtypes = [ctypes.c_void_p]
        u.SetProcessDpiAwarenessContext.restype = ctypes.c_int
        if u.SetProcessDpiAwarenessContext(ctypes.c_void_p(-4)):
            return "per-monitor-v2"
    except Exception:
        pass
    try:
        if ctypes.windll.shcore.SetProcessDpiAwareness(2) == 0:
            return "per-monitor"
    except Exception:
        pass
    try:
        if u.SetProcessDPIAware():
            return "system"
    except Exception:
        pass
    return "unaware"


def _dpi_state():
    """实际生效的 DPI 感知级别（进程可能已被宿主定死，Set 会失败）。"""
    u = ctypes.windll.user32
    try:
        ctx = u.GetThreadDpiAwarenessContext()
        for name, val in (("per-monitor-v2", -4), ("per-monitor", -3), ("system", -2)):
            if u.AreDpiAwarenessContextsEqual(ctx, ctypes.c_void_p(val)):
                return name
        return "unaware"
    except Exception:
        return "unknown"


def _monitors():
    """[(x, y, w, h)]，物理像素，主屏排第一。"""
    user32 = ctypes.windll.user32
    user32.GetMonitorInfoW.argtypes = [ctypes.c_void_p, ctypes.POINTER(MONITORINFO)]
    user32.GetMonitorInfoW.restype = ctypes.c_int
    out = []
    proto = WNDCALL(ctypes.c_int, ctypes.c_void_p, ctypes.c_void_p, ctypes.c_void_p, ctypes.c_ssize_t)

    @proto
    def cb(hmon, hdc, lprc, lparam):
        mi = MONITORINFO()
        mi.cbSize = ctypes.sizeof(MONITORINFO)
        if user32.GetMonitorInfoW(hmon, ctypes.byref(mi)):
            r = mi.rcMonitor
            out.append((r.left, r.top, r.right - r.left, r.bottom - r.top))
        return 1

    user32.EnumDisplayMonitors(None, None, cb, 0)
    out.sort(key=lambda m: m[0] != 0 or m[1] != 0)     # 主屏左上角恒为 (0,0)
    return out


def _lp_xy(lp):
    """lParam 里的两个 16 位有符号数（可能是负的 / 越界的客户区坐标）。"""
    lp = lp or 0
    return ctypes.c_short(lp & 0xFFFF).value, ctypes.c_short((lp >> 16) & 0xFFFF).value


def _parse_area(s):
    p = [float(x) for x in s.replace(",", " ").split()]
    if len(p) != 4 or p[2] <= p[0] or p[3] <= p[1]:
        raise argparse.ArgumentTypeError("要 4 个数 x0,y0,x1,y1 且 x1>x0、y1>y0")
    return p


def _area_px(area, SW, SH):
    """RPE 绝对坐标（画布 1350×900 居中，按屏高等比）→ 屏幕上的包围矩形，宽高取整到 8 的倍数。"""
    x0, y0, x1, y1 = area
    unit = SH / 900.0
    w = max(8, int(round((x1 - x0) * unit / 8.0)) * 8)
    h = max(8, int(round((y1 - y0) * unit / 8.0)) * 8)
    x = int(round(SW / 2.0 + x0 * unit))
    y = int(round(SH / 2.0 - y1 * unit))
    return x, y, w, h


# ---- 特殊区域：贴着屏幕左下角的 Win 开始图标 ----
WIN_ICON_SPECS = ("@win", "win", "win_icon")
WIN_ICON_BASE = 48.0          # Win10/11 开始按钮逻辑尺寸约 48px（96 DPI）


def _is_win_icon_spec(spec):
    return isinstance(spec, str) and spec.strip().lower() in WIN_ICON_SPECS


def _win_icon_side(dpi=96):
    """开始按钮外框边长（物理像素，8 的倍数）：按 DPI 缩放并留 8px 余量，怕边缘没盖住。"""
    dpi = max(96, int(dpi or 96))
    px = WIN_ICON_BASE * dpi / 96.0 + 8.0
    return max(48, int(px / 8.0 + 0.5) * 8)


def _system_dpi():
    """取系统 DPI（96=100%，120=125%，144=150%，192=200%）；拿不到按 96。"""
    try:
        u = ctypes.windll.user32
        if hasattr(u, "GetDpiForSystem"):
            u.GetDpiForSystem.restype = ctypes.c_uint
            d = int(u.GetDpiForSystem())
            if d > 0:
                return d
    except Exception:
        pass
    try:
        u = ctypes.windll.user32
        g = ctypes.windll.gdi32
        u.GetDC.argtypes = [ctypes.c_void_p]
        u.GetDC.restype = ctypes.c_void_p
        u.ReleaseDC.argtypes = [ctypes.c_void_p, ctypes.c_void_p]
        g.GetDeviceCaps.argtypes = [ctypes.c_void_p, ctypes.c_int]
        g.GetDeviceCaps.restype = ctypes.c_int
        hdc = u.GetDC(None)
        d = int(g.GetDeviceCaps(hdc, 88)) if hdc else 0      # 88 = LOGPIXELSX
        if hdc:
            u.ReleaseDC(None, hdc)
        if d > 0:
            return d
    except Exception:
        pass
    return 96


def _resolve_rect(spec, SW, SH, dpi=96):
    """把 AREAS 里的一项转成窗口矩形 + 主体矩形（相对当前显示器左上角，物理像素）。

    官方 NoiseField 的 8px 方块会被位移/描边/辉光推到静态矩形外，窗口必须留出
    四周的“呼吸边”，否则锯齿边和光晕会被窗口裁掉。返回 8 元组：
    (窗口 x, y, w, h, 主体 x, y, w, h)，主体坐标相对窗口左上角。
    """
    if _is_win_icon_spec(spec):
        side = min(SH, _win_icon_side(dpi))
        x0, y0, bw, bh = 0, SH - side, side, side
        pad_l, pad_r, pad_t, pad_b = 0, 44, 28, 0
    else:
        area = spec if isinstance(spec, (list, tuple)) else _parse_area(spec)
        x0, y0, bw, bh = _area_px(area, SW, SH)
        pad_l, pad_r, pad_t, pad_b = 48, 44, 28, 96
    # 对齐到 8 的倍数（与 8px 块掩码、4px 效果网格同相），让 2px 内部采样的块边不歪
    wx0 = max(0, ((x0 - pad_l) // 8) * 8)
    wy0 = max(0, ((y0 - pad_t) // 8) * 8)
    wx1 = min(SW, ((x0 + bw + pad_r + 7) // 8) * 8)
    wy1 = min(SH, ((y0 + bh + pad_b + 7) // 8) * 8)
    ww = max(8, ((wx1 - wx0) // 8) * 8)
    wh = max(8, ((wy1 - wy0) // 8) * 8)
    # 靠屏幕右边/底边被裁时，保持窗口不越界
    if wx0 + ww > SW:
        ww = max(8, ((SW - wx0) // 8) * 8)
    if wy0 + wh > SH:
        wh = max(8, ((SH - wy0) // 8) * 8)
    return wx0, wy0, ww, wh, x0 - wx0, y0 - wy0, bw, bh


def _setup_win32_protos():
    """统一设置 Win32 函数签名（同一进程所有窗口共用，只调一次）。"""
    user32 = ctypes.windll.user32
    gdi32 = ctypes.windll.gdi32
    kernel32 = ctypes.windll.kernel32
    user32.GetDC.restype = ctypes.c_void_p
    user32.GetDC.argtypes = [ctypes.c_void_p]
    user32.ReleaseDC.argtypes = [ctypes.c_void_p, ctypes.c_void_p]
    user32.CreateWindowExW.restype = ctypes.c_void_p
    user32.CreateWindowExW.argtypes = [
        ctypes.c_uint, ctypes.c_wchar_p, ctypes.c_wchar_p, ctypes.c_uint,
        ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_int,
        ctypes.c_void_p, ctypes.c_void_p, ctypes.c_void_p, ctypes.c_void_p]
    user32.DefWindowProcW.argtypes = [ctypes.c_void_p, ctypes.c_uint, ctypes.c_void_p, ctypes.c_void_p]
    user32.DefWindowProcW.restype = LRESULT
    user32.RegisterClassW.argtypes = [ctypes.c_void_p]
    user32.UpdateLayeredWindow.argtypes = [
        ctypes.c_void_p, ctypes.c_void_p, ctypes.c_void_p, ctypes.c_void_p,
        ctypes.c_void_p, ctypes.c_void_p, ctypes.c_uint, ctypes.c_void_p, ctypes.c_uint]
    user32.PeekMessageW.argtypes = [ctypes.c_void_p, ctypes.c_void_p, ctypes.c_uint, ctypes.c_uint, ctypes.c_uint]
    user32.PeekMessageW.restype = ctypes.c_int
    user32.TranslateMessage.argtypes = [ctypes.c_void_p]
    user32.DispatchMessageW.argtypes = [ctypes.c_void_p]
    user32.DispatchMessageW.restype = ctypes.c_ssize_t
    user32.ShowWindow.argtypes = [ctypes.c_void_p, ctypes.c_int]
    user32.DestroyWindow.argtypes = [ctypes.c_void_p]
    user32.PostQuitMessage.argtypes = [ctypes.c_int]
    user32.ScreenToClient.argtypes = [ctypes.c_void_p, ctypes.POINTER(POINT)]
    user32.ScreenToClient.restype = ctypes.c_int
    user32.SetCapture.argtypes = [ctypes.c_void_p]
    user32.ReleaseCapture.restype = ctypes.c_int
    user32.GetCursorPos.argtypes = [ctypes.POINTER(POINT)]
    user32.GetCursorPos.restype = ctypes.c_int
    user32.GetAsyncKeyState.argtypes = [ctypes.c_int]
    user32.GetAsyncKeyState.restype = ctypes.c_short
    user32.LoadCursorW.argtypes = [ctypes.c_void_p, ctypes.c_void_p]
    user32.LoadCursorW.restype = ctypes.c_void_p
    gdi32.CreateCompatibleDC.restype = gdi32.CreateDIBSection.restype = gdi32.SelectObject.restype = ctypes.c_void_p
    gdi32.CreateCompatibleDC.argtypes = [ctypes.c_void_p]
    gdi32.CreateDIBSection.argtypes = [ctypes.c_void_p, ctypes.c_void_p, ctypes.c_uint,
                                       ctypes.c_void_p, ctypes.c_void_p, ctypes.c_uint]
    gdi32.SelectObject.argtypes = [ctypes.c_void_p, ctypes.c_void_p]
    gdi32.DeleteObject.argtypes = gdi32.DeleteDC.argtypes = [ctypes.c_void_p]
    gdi32.BitBlt.restype = ctypes.c_int
    gdi32.BitBlt.argtypes = [ctypes.c_void_p, ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_int,
                             ctypes.c_void_p, ctypes.c_int, ctypes.c_int, ctypes.c_uint]
    kernel32.GetModuleHandleW.restype = ctypes.c_void_p
    kernel32.GetModuleHandleW.argtypes = [ctypes.c_wchar_p]
    user32.EnumWindows.argtypes = [WNDENUMPROC, ctypes.c_void_p]
    user32.EnumWindows.restype = ctypes.c_int
    user32.IsWindowVisible.argtypes = [ctypes.c_void_p]
    user32.IsWindowVisible.restype = ctypes.c_int
    user32.IsIconic.argtypes = [ctypes.c_void_p]
    user32.IsIconic.restype = ctypes.c_int
    user32.GetWindowRect.argtypes = [ctypes.c_void_p, ctypes.POINTER(RECT)]
    user32.GetWindowRect.restype = ctypes.c_int
    user32.SetWindowDisplayAffinity.argtypes = [ctypes.c_void_p, ctypes.c_uint]
    user32.SetWindowDisplayAffinity.restype = ctypes.c_int
    user32.GetWindowDisplayAffinity.argtypes = [ctypes.c_void_p, ctypes.POINTER(ctypes.c_uint)]
    user32.GetWindowDisplayAffinity.restype = ctypes.c_int
    user32.SetWindowLongPtrW.argtypes = [ctypes.c_void_p, ctypes.c_int, ctypes.c_ssize_t]
    user32.SetWindowLongPtrW.restype = ctypes.c_ssize_t


class ScreenScene:
    """用 BitBlt 抓真实桌面底图，生成官方 sceneColorRT 那样的 1/6 低分辨率底图。

    噪域窗口建窗时会先申请 WDA_EXCLUDEFROMCAPTURE（抓屏排除），再切成分层透明窗，
    于是 BitBlt 只会拍到底下真正的桌面，噪域自己不会进底图，也就不需要那套容易在亮底
    饱和/错帧时翻车的“反解叠加层”算法了。
    BitBlt 只读屏幕，不给任何窗口发消息，不会像 PrintWindow 那样把别的窗口戳得闪一下。
    """

    def __init__(self, mx, my, sw, sh):
        self.mx, self.my, self.sw, self.sh = mx, my, sw, sh
        self.dw = max(1, sw // SCENE_SCALE)
        self.dh = max(1, sh // SCENE_SCALE)
        # 1/6 采样格中心，坐标相对显示器左上角（0, 6, 12... + 3）
        self.cx = (np.arange(self.dw) * SCENE_SCALE + SCENE_SCALE // 2).astype(np.int32)
        self.cy = (np.arange(self.dh) * SCENE_SCALE + SCENE_SCALE // 2).astype(np.int32)
        self.scene = np.zeros((self.dh, self.dw, 3), np.float32)
        self._last = -1e9
        self._layers = []
        self._async = False
        self._thread = None
        self._stop = False
        self._pending = None
        self._pending_lock = threading.Lock()

        user32 = ctypes.windll.user32
        gdi32 = ctypes.windll.gdi32
        self._screen_dc = user32.GetDC(None)
        bmi = _bmi(sw, sh)
        ptr = ctypes.c_void_p()
        bmp = gdi32.CreateDIBSection(self._screen_dc, ctypes.byref(bmi), 0,
                                     ctypes.byref(ptr), None, 0)
        mem = gdi32.CreateCompatibleDC(self._screen_dc) if bmp else None
        self._bmp, self._mem_dc = bmp, mem
        if not bmp or not mem or not ptr.value:
            raise RuntimeError("抓屏位图建不出来")
        gdi32.SelectObject(mem, bmp)
        self._keep = (ctypes.c_ubyte * (sw * sh * 4)).from_address(ptr.value)
        self.buf = np.frombuffer(self._keep, np.uint8).reshape(sh, sw, 4)

    def start_async(self, layers):
        """把 BitBlt 抓屏丢到后台线程；主线程每帧只把最新快照贴进底图数组。"""
        if self._async or self._thread is not None:
            return
        self._layers = [b for b in layers if getattr(b, "_hwnd", None)]
        self._async = True
        t = threading.Thread(target=self._worker, daemon=True, name="noise-scene-grab")
        self._thread = t
        t.start()

    def _region(self, layers):
        """需要抓的矩形（相对显示器左上角）：噪域主体 + 最大场景位移余量，对齐到 6px 格。"""
        gw, gh = self.dw * SCENE_SCALE, self.dh * SCENE_SCALE
        if not layers:
            return 0, 0, gw, gh
        mxp = int(math.ceil(self.sw * _NF_SQ2 * SCENE_DISP_STRENGTH)) + SCENE_SCALE
        myp = int(math.ceil(self.sh * _NF_SQ2 * SCENE_DISP_STRENGTH)) + SCENE_SCALE
        x0, y0, x1, y1 = gw, gh, 0, 0
        for layer in layers:
            if not getattr(layer, "_hwnd", None):
                continue
            ax, ay = layer._abs_xy
            bx, by, bw, bh = layer.body
            lx, ly = ax - self.mx, ay - self.my
            x0 = min(x0, lx + bx - mxp)
            y0 = min(y0, ly + by - myp)
            x1 = max(x1, lx + bx + bw + mxp)
            y1 = max(y1, ly + by + bh + myp)
        if x1 <= x0 or y1 <= y0:
            return 0, 0, gw, gh
        rx0 = max(0, int(math.floor(x0 / SCENE_SCALE)) * SCENE_SCALE)
        ry0 = max(0, int(math.floor(y0 / SCENE_SCALE)) * SCENE_SCALE)
        rx1 = min(gw, int(math.ceil(x1 / SCENE_SCALE)) * SCENE_SCALE)
        ry1 = min(gh, int(math.ceil(y1 / SCENE_SCALE)) * SCENE_SCALE)
        return rx0, ry0, max(0, rx1 - rx0), max(0, ry1 - ry0)

    def _grab(self, geo):
        """BitBlt 抓一块并抽成 1/6 小图；返回 (small_rgb, gx0, gy0)。"""
        rx0, ry0, rw, rh = geo
        if rw < SCENE_SCALE or rh < SCENE_SCALE:
            return None
        gdi32 = ctypes.windll.gdi32
        ok = gdi32.BitBlt(self._mem_dc, 0, 0, rw, rh,
                          self._screen_dc, self.mx + rx0, self.my + ry0, 0x00CC0020)
        if not ok:
            return None
        # 官方 Blit 把相机颜色缩到 1/6 屏时，落在 6px 格中心（2.5,2.5）做双线性插值，
        # 等价于每格取 2x2 共 4 个像素的平均；这里照做，文字边缘进 sceneColorRT 的色值才一致。
        b = self.buf
        acc = b[2:rh:SCENE_SCALE, 2:rw:SCENE_SCALE, :3].astype(np.uint16)
        acc += b[2:rh:SCENE_SCALE, 3:rw:SCENE_SCALE, :3]
        acc += b[3:rh:SCENE_SCALE, 2:rw:SCENE_SCALE, :3]
        acc += b[3:rh:SCENE_SCALE, 3:rw:SCENE_SCALE, :3]
        acc += 2
        acc >>= 2
        small = acc.astype(np.uint8)
        return small, rx0 // SCENE_SCALE, ry0 // SCENE_SCALE

    def _apply(self, item):
        small, gx0, gy0 = item
        nh, nw = small.shape[0], small.shape[1]
        j0, i0 = max(0, gx0), max(0, gy0)
        j1, i1 = min(self.dw, gx0 + nw), min(self.dh, gy0 + nh)
        if j1 <= j0 or i1 <= i0:
            return
        rgb = small[i0 - gy0:i1 - gy0, j0 - gx0:j1 - gx0, ::-1].astype(np.float32)
        rgb *= (1.0 / 255.0)
        self.scene[i0:i1, j0:j1, :] = rgb

    def _worker(self):
        while not self._stop:
            t0 = time.perf_counter()
            try:
                item = self._grab(self._region(self._layers))
                if item is not None:
                    with self._pending_lock:
                        self._pending = item
            except Exception:
                pass
            rest = SCENE_REFRESH - (time.perf_counter() - t0)
            while rest > 0.0 and not self._stop:
                time.sleep(min(0.02, rest))
                rest -= 0.02

    def capture(self, now, layers=()):
        if self._async:
            with self._pending_lock:
                item = self._pending
                self._pending = None
            if item is not None:
                self._apply(item)
                self._last = now
            return self.scene
        # 第 0 帧（窗还没建）同步抓一张整屏干净底图；后续同步回退也走同一路
        if now - self._last < SCENE_REFRESH:
            return self.scene
        try:
            item = self._grab(self._region(layers))
            if item is not None:
                self._apply(item)
                self._last = now
        except Exception:
            pass
        return self.scene

    def cleanup(self):
        self._stop = True
        t, self._thread = self._thread, None
        if t is not None:
            try:
                t.join(timeout=0.5)
            except Exception:
                pass
        u = ctypes.windll.user32
        g = ctypes.windll.gdi32
        self.buf = None
        self._keep = None
        mem, self._mem_dc = self._mem_dc, None
        bmp, self._bmp = self._bmp, None
        sdc, self._screen_dc = self._screen_dc, None
        if mem:
            try:
                g.DeleteDC(mem)
            except Exception:
                pass
        if bmp:
            try:
                g.DeleteObject(bmp)
            except Exception:
                pass
        if sdc:
            try:
                u.ReleaseDC(None, sdc)
            except Exception:
                pass


class NoiseTouchLayer:
    """一块噪域的窗口 + 触点 + 渲染提交。多块版里同一进程、同一线程里会建多个本对象。"""
    PRESS, RELEASE = 1, 2

    def __init__(self, mon, rect, scale=1.0, fps=FPS, say=None, app=None):
        self.mon = mon
        self.rect = tuple(rect[:4])
        self.body = tuple(rect[4:8]) if len(rect) >= 8 else (0, 0, self.rect[2], self.rect[3])
        self.scale, self.fps = 1.0, max(1, fps)
        self.say = say or (lambda m: print(m, flush=True))
        self.app = app
        self.index = 0
        self.mask = None
        self._touch = None            # [u, v, 阶段, 起始时刻]
        self._quit = False
        self._hwnd = None
        self._t0 = 0.0
        self.slow = 0
        self._field = None
        self._buf = None
        self._keep = None
        self._mem_dc = None
        self._bmp = None
        self._screen_dc = None
        self._proc = None
        self._abs_xy = (0, 0)
        self._pt_dst = self._pt_src = self._pt_size = None
        self._blend = None

    # ---- 触点 ----
    def _uv(self, x, y):
        """桌面屏幕绝对物理像素 → Field 用的整屏 uv（GL 口径，v 向上）。"""
        _, _, SW, SH = self.mon
        return x / SW, 1.0 - y / SH

    def _client_to_screen(self, x, y):
        """客户区坐标 → 桌面屏幕绝对物理像素（窗口在屏上的左上角 = mon 原点 + rect 偏移）。"""
        return self.mon[0] + self.rect[0] + x + 0.5, self.mon[1] + self.rect[1] + y + 0.5

    def _now(self):
        return time.perf_counter() - self._t0

    def _inside(self, x, y):
        m = self.mask
        return m is not None and 0 <= x < m.shape[1] and 0 <= y < m.shape[0] and bool(m[y, x])

    def _down(self, hwnd, lp):
        x, y = _lp_xy(lp)
        if self._inside(x, y):
            self._touch = [*self._uv(*self._client_to_screen(x, y)), self.PRESS, self._now()]
            ctypes.windll.user32.SetCapture(hwnd)       # 拿到移出窗口后的坐标

    def _move(self, lp):
        s = self._touch
        if s is None or s[2] != self.PRESS:
            return
        x, y = _lp_xy(lp)
        s[0], s[1] = self._uv(*self._client_to_screen(x, y))

    def _up(self):
        s = self._touch
        if s is not None and s[2] == self.PRESS:
            s[2], s[3] = self.RELEASE, self._now()
        ctypes.windll.user32.ReleaseCapture()            # 会同步送来 WM_CAPTURECHANGED，此时已是松手态

    def _lost(self):
        s = self._touch
        if s is not None and s[2] == self.PRESS:         # 捕获被别人拿走：兜底进入松手
            s[2], s[3] = self.RELEASE, self._now()

    def _poll(self, t):
        """每帧兜底：左键已抬起但没收到 UP 就收尾；触点以光标为准（受限捕获也能跟到窗外）。"""
        s = self._touch
        if s is None or s[2] != self.PRESS:
            return
        u = ctypes.windll.user32
        if not (u.GetAsyncKeyState(VK_LBUTTON) & 0x8000):
            s[2], s[3] = self.RELEASE, t
            u.ReleaseCapture()
            return
        pt = POINT()
        if u.GetCursorPos(ctypes.byref(pt)):
            s[0], s[1] = self._uv(pt.x, pt.y)

    def _state(self, t):
        """→ (u, v, hover, 按住中) 或 None。hover：按下 0.1s 线性 0→1，松手 0.1s 线性 1→0。"""
        s = self._touch
        if s is None:
            return None
        if s[2] == self.PRESS:
            return s[0], s[1], min(1.0, (t - s[3]) / PRESS_GROW), True
        hs = 1.0 - (t - s[3]) / RELEASE_FADE
        if hs <= 0.0:
            self._touch = None
            return None
        return s[0], s[1], hs, False

    # ---- 窗口过程 ----
    def _wndproc(self, hwnd, msg, wp, lp):
        u = ctypes.windll.user32
        try:
            if msg == WM_NCHITTEST:
                x, y = _lp_xy(lp)
                pt = POINT(x, y)
                if u.ScreenToClient(hwnd, ctypes.byref(pt)) and self._inside(pt.x, pt.y):
                    return HTCLIENT
                return HTTRANSPARENT
            if msg == WM_ERASEBKGND:
                return 1
            if msg == WM_LBUTTONDOWN:
                self._down(hwnd, lp)
                return 0
            if msg == WM_LBUTTONUP:
                self._up()
                return 0
            if msg == WM_MOUSEMOVE:
                self._move(lp)
                return 0
            if msg == WM_CAPTURECHANGED:
                self._lost()
                return 0
            if msg in _EAT:                    # 右 / 中 / 侧键落在形状内同样吃掉，不给桌面
                return 0
            if msg == WM_DPICHANGED:           # 物理像素自管，不接受系统建议的新矩形
                return 0
            if msg == WM_DISPLAYCHANGE:        # 屏幕尺寸变了，几何全部作废：整组退出重开
                self._quit = True
                if self.app is not None:
                    self.app.request_quit()
                else:
                    u.PostQuitMessage(0)
                return 0
            if msg == WM_CLOSE:
                u.DestroyWindow(hwnd)
                return 0
            if msg == WM_DESTROY:
                self._hwnd = None
                self._quit = True
                if self.app is None:
                    u.PostQuitMessage(0)
                return 0
        except Exception:
            return HTTRANSPARENT if msg == WM_NCHITTEST else 0
        return u.DefWindowProcW(hwnd, msg, wp, lp)

    # ---- 建窗 / 显示 / 清理 ----
    def build(self, scene=None):
        """建这一块的置顶透明窗、DIB、Field，先画好第 0 帧但不显示。"""
        user32 = ctypes.windll.user32
        gdi32 = ctypes.windll.gdi32
        kernel32 = ctypes.windll.kernel32
        MX, MY, SW, SH = self.mon
        x, y, w, h = self.rect
        x_abs, y_abs = MX + x, MY + y
        self._abs_xy = (x_abs, y_abs)
        cls = "NoiseTouchLayer%d" % random.randint(1, 1 << 30)

        @WNDPROC
        def proc(hwnd, msg, wp, lp):
            return self._wndproc(hwnd, msg, wp, lp)

        self._proc = proc            # 回调对象必须留引用，否则被 GC
        try:
            wc = WNDCLASSW()
            wc.lpfnWndProc = ctypes.cast(proc, ctypes.c_void_p)
            wc.hInstance = kernel32.GetModuleHandleW(None)
            wc.hCursor = user32.LoadCursorW(None, IDC_ARROW)
            wc.lpszClassName = cls
            if not user32.RegisterClassW(ctypes.byref(wc)):
                raise OSError(ctypes.GetLastError(), "RegisterClassW 失败")

            # 先不建 WS_EX_LAYERED：Windows 不允许直接给分层窗口设 WDA_EXCLUDEFROMCAPTURE
            # （返回 0/err 8），所以先以普通置顶窗露出来、设好抓屏排除，再切成分层窗。
            # 实测先设排除再加 WS_EX_LAYERED，排除标记会保留；此后 BitBlt 只拍到底下真实桌面。
            # 没有 WS_EX_TRANSPARENT：穿透与否仍由 WM_NCHITTEST 逐像素决定。
            ex_base = WS_EX_TOPMOST | WS_EX_TOOLWINDOW | WS_EX_NOACTIVATE
            hwnd = user32.CreateWindowExW(ex_base, cls, "noise", WS_POPUP, x_abs, y_abs, w, h,
                                          None, None, wc.hInstance, None)
            if not hwnd:
                raise OSError(ctypes.windll.kernel32.GetLastError(), "CreateWindowExW 失败")
            self._hwnd = hwnd

            screen_dc = user32.GetDC(None)
            self._screen_dc = screen_dc
            bmi = _bmi(w, h)
            ptr = ctypes.c_void_p()
            bmp = gdi32.CreateDIBSection(screen_dc, ctypes.byref(bmi), 0,
                                         ctypes.byref(ptr), None, 0)
            self._bmp = bmp
            mem_dc = gdi32.CreateCompatibleDC(screen_dc) if bmp else None
            self._mem_dc = mem_dc
            if not bmp or not mem_dc or not ptr.value:
                raise RuntimeError("输出位图建不出来")
            gdi32.SelectObject(mem_dc, bmp)
            keep = (ctypes.c_ubyte * (w * h * 4)).from_address(ptr.value)
            buf = np.frombuffer(keep, np.uint8).reshape(h, w, 4)
            self._keep = keep
            self._buf = buf

            field = Field(w, h, x_abs, y_abs, SW, SH, self.body)
            self._field = field
            self.mask = field.mask
            self._pt_dst, self._pt_src, self._pt_size = POINT(x_abs, y_abs), POINT(0, 0), POINT(w, h)
            self._blend = BLENDFUNCTION(AC_SRC_OVER, 0, 255, AC_SRC_ALPHA)
            if self.index == 1:
                self.say("正在预编译渲染和触摸效果，首次要十几秒，请稍等...")
            field.render(0.0, None, buf, scene)        # 先画一帧再显示，免得出现一帧空白
            # 预先跑一次按住态：Numba 首次进触摸分支要现场编译十几秒，等用户点下去再编会让窗口无响应
            field.render(0.0, (0.5, 0.5, 1.0, True), buf, scene)
            field.render(0.0, None, buf, scene)        # 预热完恢复成空闲态第一帧
            # 显示出来才能设抓屏排除；紧接着切成分层窗并提交第一帧，中间不抽消息，不会闪白。
            user32.ShowWindow(hwnd, SW_SHOWNA)
            ctypes.set_last_error(0)
            if not user32.SetWindowDisplayAffinity(hwnd, WDA_EXCLUDEFROMCAPTURE):
                self.say("抓屏排除没设上（err=%d），底图可能把噪域自己抓进去" % kernel32.GetLastError())
            user32.SetWindowLongPtrW(hwnd, GWL_EXSTYLE, ex_base | WS_EX_LAYERED)
            if not self._present():
                raise OSError(kernel32.GetLastError(), "UpdateLayeredWindow 失败")
        except Exception:
            self.cleanup()
            raise

    def show(self):
        if self._hwnd:
            ctypes.windll.user32.ShowWindow(self._hwnd, SW_SHOWNA)

    def _present(self):
        if not self._hwnd:
            return 0
        return ctypes.windll.user32.UpdateLayeredWindow(
            self._hwnd, self._screen_dc, ctypes.byref(self._pt_dst), ctypes.byref(self._pt_size),
            self._mem_dc, ctypes.byref(self._pt_src), 0, ctypes.byref(self._blend), ULW_ALPHA)

    def set_scale(self, S):
        """新版官方管线固定按物理像素渲染；保留接口兼容旧调用。"""
        self.scale = 1.0

    def degrade_resolution(self, dx=4):
        """帧耗时压不下来时逐级降渲染网格：2px → 4px → 8px（8px 计算量约为 2px 的 1/16）。"""
        if not self._hwnd or self._field is None:
            return False
        cur = self._field.DX
        if cur <= 2 and dx < 4:
            dx = 4
        if cur >= dx:
            if cur >= 8:
                return False
            dx = 8
        ax, ay = self._abs_xy
        _, _, SW, SH = self.mon
        self._field = Field(self.rect[2], self.rect[3], ax, ay, SW, SH, self.body, DX=dx)
        self.mask = self._field.mask
        return True

    def render_frame(self, t, scene=None):
        """刷新触点兜底、渲染一帧并提交；返回 (是否成功, 本帧耗时秒)。"""
        if not self._hwnd or self._field is None or self._buf is None:
            return False, 0.0
        self._poll(t)
        c0 = time.perf_counter()
        self._field.render(t, self._state(t), self._buf, scene)
        ok = bool(self._present())
        return ok, time.perf_counter() - c0

    def cleanup(self):
        self._quit = True
        u = ctypes.windll.user32
        g = ctypes.windll.gdi32
        hwnd, self._hwnd = self._hwnd, None
        if hwnd:
            try:
                u.DestroyWindow(hwnd)
            except Exception:
                pass
        # numpy 数组指向 DIB 内存，先丢掉引用再删位图
        self._buf = None
        self._keep = None
        mem_dc, self._mem_dc = self._mem_dc, None
        bmp, self._bmp = self._bmp, None
        screen_dc, self._screen_dc = self._screen_dc, None
        if mem_dc:
            try:
                g.DeleteDC(mem_dc)
            except Exception:
                pass
        if bmp:
            try:
                g.DeleteObject(bmp)
            except Exception:
                pass
        if screen_dc:
            try:
                u.ReleaseDC(None, screen_dc)
            except Exception:
                pass
        self._field = None
        self.mask = None
        self._touch = None

    def run(self):
        """单块兼容入口：内部也走统一的多块管理器。"""
        NoiseTouchApp([self], fps=self.fps, say=self.say).run()


class NoiseTouchApp:
    """同一进程、同一线程里管多块噪域：共用一个消息循环、一个时钟、一个 Esc 检查。"""

    def __init__(self, blocks, fps=FPS, say=None):
        self.blocks = list(blocks)
        for b in self.blocks:
            b.app = self
        self.fps = max(1, int(fps))
        self.say = say or (lambda m: print(m, flush=True))
        self._quit = False
        self._t0 = 0.0
        self._lowered_30 = False
        self._lowered_res = False

    def request_quit(self):
        self._quit = True

    def run(self):
        _setup_win32_protos()
        try:
            ctypes.windll.winmm.timeBeginPeriod(1)      # sleep 精度到 1ms，才压得住 60fps
        except Exception:
            pass
        self._t0 = time.perf_counter()
        for b in self.blocks:
            b._t0 = self._t0
        scene_grab = None
        try:
            # 先抓一张还没盖噪域的干净桌面，给第 0 帧做 sceneColorRT 底图
            if self.blocks:
                mx, my, sw, sh = self.blocks[0].mon
                try:
                    scene_grab = ScreenScene(mx, my, sw, sh)
                except Exception as e:
                    self.say("抓屏底图没起来：%r（文字位移先用纯色底）" % (e,))
            scene0 = scene_grab.capture(0.0, ()) if scene_grab is not None else None
            # 先把所有窗建好（隐藏），再一起显示
            for i, b in enumerate(self.blocks):
                b.index = i + 1
                b.build(scene0)
            for b in self.blocks:
                b.show()
                ax, ay = b._abs_xy
                self.say("噪域层开了：第 %d/%d 块，窗口 %d,%d %d×%d（物理像素，官方 NoiseField 管线 + 场景位移）。"
                         "形状内吞点击，形状外 / 矩形外穿透。ESC 全部退出。"
                         % (b.index, len(self.blocks), ax, ay, b.rect[2], b.rect[3]))
            if len(self.blocks) > 1:
                self.say("共 %d 块同进程管理，重叠区由最上层那块接点击并出触摸反馈。" % len(self.blocks))
            if scene_grab is not None:
                scene_grab.start_async([b for b in self.blocks if b._hwnd])

            interval = 1.0 / self.fps
            user32 = ctypes.windll.user32
            msg = MSG()
            pmsg = ctypes.cast(ctypes.byref(msg), ctypes.c_void_p)
            while not self._quit:
                while user32.PeekMessageW(pmsg, None, 0, 0, PM_REMOVE):
                    if msg.message == WM_QUIT:
                        self._quit = True
                        break
                    user32.TranslateMessage(pmsg)
                    user32.DispatchMessageW(pmsg)
                if self._quit:
                    break
                if user32.GetAsyncKeyState(VK_ESCAPE) & 0x8000:
                    break
                active = [b for b in self.blocks if b._hwnd and not b._quit]
                if not active:
                    break
                now = time.perf_counter()
                t = now - self._t0
                scene = scene_grab.capture(t, active) if scene_grab is not None else None
                for b in active:
                    ok, cost = b.render_frame(t, scene)
                    if not ok:
                        self._quit = True
                        break
                    if AUTO_DEGRADE:
                        if b._touch is not None:
                            b.slow = 0
                        else:
                            b.slow = b.slow + 1 if cost > interval * 0.98 else max(0, b.slow - 2)
                            if b.slow >= 30 and not self._lowered_res:
                                done = [bb.degrade_resolution(4) for bb in active]
                                if any(done):
                                    nxt = max(bb._field.DX for bb in active)
                                    if nxt >= 8:
                                        self._lowered_res = True
                                    b.slow = 0
                                    self.say("单帧约 %.1fms 超出 %.0ffps 预算，渲染网格降到 %dpx（外观基本不变）。"
                                             % (cost * 1000.0, self.fps, nxt))
                            if b.slow >= 180:
                                b.slow = 0
                                if not self._lowered_30 and interval < 1.0 / 29.0:
                                    interval = 1.0 / 30.0
                                    self._lowered_30 = True
                                    self.say("连续单帧约 %.1fms 超预算，整组降到 30fps（外观不降级）。"
                                             % (cost * 1000.0))
                rest = interval - (time.perf_counter() - now)
                if rest > 0.0015:
                    time.sleep(rest - 0.001)
        finally:
            # 不管怎么出来的都收摊，否则会留下关不掉的置顶窗
            self._quit = True
            if scene_grab is not None:
                try:
                    scene_grab.cleanup()
                except Exception:
                    pass
            for b in self.blocks:
                try:
                    b.cleanup()
                except Exception:
                    pass
            try:
                ctypes.windll.winmm.timeEndPeriod(1)
            except Exception:
                pass


# ============================== 入口 ==============================
def _bench(frames, rects, S, say):
    """不开窗，在 1080p 虚拟屏上跑渲染器测耗时（任何系统都能跑）。"""
    blocks = []
    for r in rects:
        x, y, w, h = r[:4]
        body = tuple(r[4:8]) if len(r) >= 8 else (0, 0, w, h)
        field = Field(w, h, x, y, 1920, 1080, body)
        out = np.empty((h, w, 4), np.uint8)
        blocks.append((field, out, w, h))

    def run(pressing):
        cost = 0.0
        for i in range(frames):
            touch = (0.5, 0.5, 1.0, True) if pressing else None
            t0 = time.perf_counter()
            for field, out, w, h in blocks:
                field.render(60.0 + i / 60.0, touch, out)
            cost += time.perf_counter() - t0
        return cost / frames * 1000.0

    run(False)                                  # 预热
    a, b = run(False), run(True)
    desc = " + ".join("%dx%d" % (w, h) for _, _, w, h in blocks)
    say("共 %d 块（%s）官方 ActiveBlock 管线（DX=%d）：%d 帧平均  空闲 %.2f ms/帧  按住 %.2f ms/帧（不含 UpdateLayeredWindow）"
        % (len(blocks), desc, blocks[0][0].DX if blocks else 0, frames, a, b))


def main(argv=None):
    ap = argparse.ArgumentParser(description="噪域交互层：桌面上可触摸的噪域，可一次挂多块（同进程多窗口）")
    ap.add_argument("--area", action="append", type=_parse_area, default=None,
                    help="包围盒 x0,y0,x1,y1（RPE 绝对坐标，左下/右上）；可重复写多个 --area=...，"
                         "每写一个多一块；不写就用脚本顶部 AREAS 清单")
    ap.add_argument("--monitor", type=int, default=1, help="放第几块屏（1 起，默认主屏）")
    ap.add_argument("--scale", type=float, default=None,
                    help="旧参数，保留兼容；官方 NoiseField 管线固定按物理像素渲染，传 0.5 会被忽略")
    ap.add_argument("--fps", type=int, default=FPS)
    ap.add_argument("--bench", type=int, default=0, metavar="N", help="不开窗，跑 N 帧测耗时")
    a = ap.parse_args(argv)

    raw_areas = a.area if a.area else AREAS
    specs = []
    for item in raw_areas:
        if _is_win_icon_spec(item):
            specs.append(item)
            continue
        if isinstance(item, str):
            try:
                item = _parse_area(item)
            except Exception as e:
                ap.error("顶部 AREAS 里这一项格式不对（%s）：%s" % (item, e))
        specs.append(item)
    scale = a.scale if a.scale is not None else DEFAULT_SCALE
    if abs(scale - 1.0) > 1e-6 and abs(scale - 0.5) > 1e-6:
        ap.error("--scale 只能是 1 或 0.5")
    if abs(scale - 1.0) > 1e-6:
        print("提示：新版噪域按官方 NoiseField 管线固定物理像素渲染，--scale 参数已忽略。", flush=True)
        scale = 1.0

    if a.bench:
        SW, SH = 1920, 1080
        rects = [_resolve_rect(ar, SW, SH, dpi=96) for ar in specs]
        _bench(a.bench, rects, scale, lambda m: print(m, flush=True))
        return 0
    if os.name != "nt":
        print("这个脚本只能在 Windows 桌面上跑（测耗时用 --bench N）。")
        return 1

    _set_dpi_aware()
    mons = _monitors()
    if not mons:
        print("拿不到显示器信息。")
        return 1
    i = max(0, min(len(mons) - 1, a.monitor - 1))
    MX, MY, SW, SH = mons[i]
    dpi = _system_dpi()
    rects = [_resolve_rect(ar, SW, SH, dpi=dpi) for ar in specs]
    state = _dpi_state()
    print("DPI aware：%s（系统 %d DPI）  屏幕 %d：%d×%d  块数 %d  官方 ActiveBlock 管线(DX=2)"
          % (state, dpi, i + 1, SW, SH, len(rects)), flush=True)
    if state == "unaware":
        print("注意：进程没能设成 DPI aware，全按逻辑像素跑，系统会再拉伸一次（画面发虚，但命中与画面仍一致）。")
    try:
        layers = [NoiseTouchLayer((MX, MY, SW, SH), r, scale, a.fps) for r in rects]
        NoiseTouchApp(layers, a.fps).run()
    except Exception as e:
        print("噪域层没起来：%r" % (e,))
        return 1
    return 0


# ============================== 内嵌贴图数据 ==============================
# 官方 NoiseField/tex 的 BlockNoise1.png（R）与 FD_Noise.png（R、G），各 256×256。
# 逐行差分（Up 预测，模 256）后 zlib，再 base64；_textures() 解回三张 uint8。
# 官方 PointNoise.png 的 R 通道（128×128），同样逐行差分 + zlib + base64。
_POINT_B64 = (
    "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"
    "dPt/Uc60MQ=="
)

_TEX_B64 = (
    "eNokvGuvbUt+3lVVo6rG/TLvc621L+ecbrcvDW/4CrxGQsJCAgGJUHCwMLFid8d220677caxE9v4ErDaISiOiVBCbjKIN0h8AIQiBLKJ+/Q5++zL"
    "Wmvex/0+qopnHHaru/dea645x6j6/5/n99SoWt/5r3/z1//uH/3hH/zOb/7qT//kX/rL/9E3vvtrf+t3fuf3fu4/++lv/c1f+cXv/ta3v/WtX/9v"
    "fu8P/ugf/NH3/t5v/sKvffdnf+G3/ts//mf/0/e+98e//51vf/vbv/zdb//iN775zb/2jZ//uV/6zh/943/8vV/76z/1k//5z/3kj/+Vn/nmr/7e"
    "b3zrd//kX/yjv/3L3/xrP/Gf/Pi/9x/+1Z/6qW/80i/8jV/5+Z/+zm9/5/f/yR/+6rd+6be+96f/5L//re986xvf/Il//8f/nX/73/3Zb/3Kb/93"
    "/+J/+1/+1//9f/6n//xf/rM//I3vfPe3/+6f/A9/8vf/4Ne+9a1f/vbPf/O/+Mlv/I1f+NZ3f/8f/umf/MZ3fv1v/8rP/swvfuuXfuIv/8d/9W9+"
    "+5d/5Vd+93v/6E//5T/4g//qZ/7Kf/CXfu3v//Gf/Mn/+E//yT/8e7/1jW/84jf++n/5E//pz/6t3/g7v/Rz3/y5v/O7v4f7/dXvfusbP+M5vmsL"
    "ZoztWIp5kVRtVRVpXmSNtiihXhL4rvQC33c5Gfv6+ny45Z0yY3o6ZZMltGaO7yzWq3USScPcaLlOXOF6NuXSXy6kJiJZrdfrgA354cPxkubZJWuN"
    "Fa2i0JEu46zL23Fs847WZdsP9a3t8tPper4VTX6+3Jqxx59BU4HL1EPf6Wloy2YkzPJcTvsWF5v1Y9e2hnE19OX5VhlXWgx/9Nh1fT3GL+/dpuiJ"
    "Geq6N3YQeKQ6HtOmqcv0yXOjReDg5yYjpesvVNF2w/WzMTGTUF1bsmjh9oMyemyyqsuu2fnDIS3roT+mo7tYhWXZUT7R5f7VwmkaP1mv4yhWfMEH"
    "ixqZBLZ0V9vtcumx+nYpdV059OncVN3djvJge+dLM/aGquptwfpbP0z5odf5Ob2+u05dczgeVMTJpDV1wihxu7rSJq+0Io6vBiYl7rspTp/VWtfn"
    "XDVt2x6eDw1Zr7kldVfenm59dhndhPdt1yrfxgz6gdBnDFIvSd2mp6EciJoMlcKW3AxE+mE4TWbq+qZuesOkt4yEGcu07hQhTSWE0rS+4oMnjIkW"
    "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"
    "67/+8C//8i8frq/3f5Hj/v3vf//3//zP/yMH/ftf/vKXH3/88V9//Pd//APH+j840j/+v3/84x/48b/Iaf3wg7xE3vR3/PoWZ/n+/d3d9YcP7693"
    "Oznf3X53dXV1fXe9v/b/KXbiv/77v/77v//7v/RLzvP/6jfy/3/+gGP98K//+eNffry7k+Ps5UB481VyWf7zecpLdsu05Ozl7/jlnOevzO9DCK33"
    "3pUv/c57faW+PHi8WP7LEtGVFy3jDBpw453nq/GaOOkLvH64235lnA0+EzEiTirxc/DS1AcJoJ2cY/b64XJe8nbfZP0L3mkHyfUc+fckl7Y4fWPC"
    "RYausX9ydonB84V2KPym98FOu2k2V8+PLde9+fJ++xN7vVx+CFH/6u2068suXi//tL0ZKfEFmZeo3/H3Rc+Lp53K6bvtN/7VeTlcePA9H0jGpyT7"
    "h3gcp+MyTtO0vDkj+RlfvD73XK5+c8Z2CpkP7vVn46aGcul4Tcpy+guuLdktrGso26nzULKaEg6d7KLtpretnE+vzyR7PkJZI/XcL29oOSCfOy4+"
    "j49PJ+9D37ocY+JJz+OYw53s/F1ZOdwC8t5u6PveHkFe5A5NMSeeeCpXz/8Dv20al2LdOvznVs4W/2NZ6ZnKGkw+RIB2vC3yrkYXPE+Up9o0w9Dh"
    "KHqXE94lZyuvlcCh6waP2yfXI1efXWjlfU3f693z9VHZH7msbi+X7H3KfdPsdlf4iEbepQ9Afugvlmy2P+1gaED2dmMCv9YtX62EvduXBV7OgAdJ"
    "KdgdKSsHx8BqCbw9+rZyNDx7+UcJE10rH+Yvd5QvG8WHBvcv5HLHvX9lnNYFoLfGLFnb8jFlvn5Jy5LtK9Ju+VxuAi3Zuqn4BGVLLLIOlrx5xWZb"
    "8G9mA/HteH46n4+n02MOtC6y5kY5RJS1JOaIx4lZX62fhZUiv9HGiUGVS5ziOD+P4+kco31ScBH/vsCGhtVmZDubcj65rGfnlzhOc8TV6bPFrcD0"
    "m7aVT8/H8+RaWRF4i08Tlrr8v8zZbAw2Le6uTw9yjBizmVdxCW3jYaW4lVKSazqfz+N4xn/4ZlySrPB22OnBsVj97hquVtxhhklNS9M5fuIIbqvc"
    "lwkk1+i7Tp2GvLHVy5lo4OUaUhxu9jt89b4Z+gFf1Rznrb0qj20+jy/jGRtJvn064QqGYX9ze329u7nZ8QB93zZyqBZeDjemDVyU2Bo+cJG2fbvd"
    "XOVDsEJtWTfBYYvLbzCd+JojXik7TY4pF2sv1DXtnXymbITsuPLGiFsrqU/kR/KFslTl7ss9kA/DjWiD7TtevgQAh93u+iCxQFP2Wt3//pUfanCJ"
    "QR6So8kxr9o2+Nfp/unhODp+GDy9Kyc/T7LMlimljVctNiLDGYu7TGmRX7xuHNXjWuWGhZDl+U+jfKNeUS0ajUeqXkk+z7YLXIKsexfk8U8RffBc"
    "cl6NSo7LGMfTSZbqxtmpwUj12ssZuotNa6csnzRNz+fz81nW1zjLZY0TXxqwsuVJd4iHaFhbsFrkwEuyAEhtXk60mNxR8pXS5SqDexKL1USx7+K9"
    "kqyhXv4Ti08TA4tTHScWWK++04tD5FXq3aHH4APHysJtcDBKtNhiR+V1Ma9+Xp1b0PWSV5une6EacFmZURzdGGH8plGsXrGiWAoWaG3sZfBhjY14"
    "mnIi632+2F+hmJqEJ9YMES/JSZYq7XMqb3OtvwgfZNcgkkk1iLSfNn7jVxkGpqm6MrlVrRqF1cRhGQf3pXBsPao8BTwE3m5vezZbYBL8xnWMtNbH"
    "x8fPn5/kv89PD0/4enh4fDw9fqYpNFNdjDzdB/fucpabPDn6iBmx08SfY1fHEePnE754FhpTJIub9PKO5+PxGVbzUT7wdH5+fhYjOp54Ao8nOE/G"
    "E/jF3SG2o/H8Xu7A/a/y9cuv/PqIb/8sX3/921/l689//tNJPlbOT2Ie8T2RXgxhGJ2Mh2ELLYOJ4Obx5XiUTxcvdZ7kDI7YL7JTcCrTOIjn4sZZ"
    "4EywEJdpli8Ybeyq4fYwXN/d3tx8J78d9jf7q04Tlevbw83e6W3KOANYjDjP+MuiHmXX4wtOr+37HbbIAIMs9r2XX83tzV4cB4z1/vpmuLqSMKa7"
    "6odO/pR45rpDpLCmLrr6I925fCPOD7F5Uu+exZbK/ZY76abAYDjrVpK1etVjQWDHMD4RayZ/y8xexP+maDsCweOiRg//pGs8yOsaP+NDF3wnW1V+"
    "htXBw4tZafQkdFmMuhgSXZYcQTwlPIWT1KTBuxomGb7Hz7FazOt6jSYtgOKVSoIB2RPxTy0suvyz3Dg5SifvbbuGZh7rtfeMADRk4GbQb3kTvH4C"
    "rDD+1mK+bG8bTZ2hBFu+KdZfbJF6yZwucyKndltCAw1PPD2qvDM0YvN6mtam5JVylB5xnPxUoglxwbB8bWNhBxOUBpfmm+rZGHhUD2nmJJU9jFwr"
    "IHjfv3v3rq0Wq9UoWC4J5r1EsCV5StlLXHAexUTOc8A1SVoQYy/RgGvkPjZqi3HHX2Sx8/nNMwK5ZXxxPbNjnpOzLDfrc83MNRfsdTFhjNdyfn64"
    "f/j06f7+QaPLhAUh9xZ2OLvZHqmemTySVCL5JSJ/kAPJezz+XDSHzjwCMuo4JTrjZcEii4lPkmvbLc8LMuDZhUVj3uzkBO7vP350DSMcSS1wR+XW"
    "edla2Gm7Xe66K+RAw0BvqD7BF+vMrRa4l3z1CXyyHgkJrJIcOtcMJJeVARwBD7Qx717j+k0oy3WjD9O9kxDt5la2v6fl42pQWyHnVpYj38xnj02w"
    "Lg4+af68pKEO5kXOT2zJu3f7Wz0lvKbty4enNaPJJZG4cFJrhs5NuAYb+ipzKsxd7E7hGGV3aMK4CSCrO1szoJT9RSbtL3L5/CrVXV/rNdIpEZa4"
    "PYs1uYThP2HxcfDWAjLY4ITlLutDlszzWR2W06De0BOkv0uTDH+ojzTOL27Z3BY5FhxJzHpGaROK6avEhDJOZNCnvjFiUeMjZeliQXsNSDRWSAaB"
    "uLiNeNbMPiEnsnuRLRhaaOoQR8uHJQ03sYOR/sIQxzPSE0mis2JJNOIIorgdD7vGbpezFeG5+UI/KADjzQTyicoxQ4PBmbIoZQc1nfzrbnfTd3qi"
    "cnR5uDDg2Gbq9Hom/71Y7L7xm6DVYy9hYyLujtwLWZEu3XC2wVrv7Y5qoErYjbulsYiJiJh5p1yCY2Q38D9isWVn33y4k2+aoUXw1WpwS3uVvauR"
    "ny95jS2teLFENWPnq/E2eIKafCW6KGyF2CS4JAkvApCKzVJpl7IvbFde5GvJLpevyLbkCxKQ3QXGR2tp2FNxAsF17yRyKDaeyb5ES/DWPiCI6Hl/"
    "7egGJIopw+Kt8apXTCzD3i/ISbmFsytbUz17KrvRTKIhCYEHqvCpBn74F3EaYmUlPtb9taJesuVproMhCa4t5nBzn2RJxMtI15crNOzB10h9A29O"
    "WPALjSRPJsK+AHhwUZYqBr/KZw5uJ6n4UsADA/4aLviw5BULzZscOLm85oV9tRhY+8xei+E0g1yA22QJqPlx7CVbvFji3ZUigFs8I6v3yfkCpzLj"
    "j39rvNsiUWrqYexl9YeuVUPvGUrhXmcAaKF9lnj75WUcJdpueseUTTYsdwpAtai2CeHyAnivrEWDMnPewGVyzesyxgUiO841+9ToYMVO19OUSBgI"
    "iMQUcULeII9GA1lf7GC91vI3ICWMuMWY4fTFQANuAYbC/89zSeTkxgW3ZjgKnQeFhcTKvesHibWH3eFwaO+Gbn+9Gw57idwPw3BNo0Hg+yCRUHsz"
    "OEQJsHQwjw33EFyyY2YjR5Z7jeQAjkSBtob4qvwAhl5iaRyrH+R/+MZ26PHudJacnNdzPp/G88vTZ8aokquPZ8nYHUNfA9ftjjeKEjMrHngCDR6U"
    "L4CcOPPxUQK1tvG6ijtZCLvDzS1Qk64AKOOwu95jvPn+Sq5yvxu6YdgVPBK/i08S26r5L2x4t+tbs15d1+Fqmsbg/MyTxBlykfQ3cj9h3jNNb93J"
    "SL+BKmtIz4Q0EHwaDsNuwBK+8ooIe+SM8xRfJoULZQE2PTGv6+vrXmOuRu2tQk9e8ZDGbHM3yBkybIbHahUpB1rWylGGrs+EMX1r519Rfo1XdFkv"
    "FsfwMt5k1ylfgq5bI+5XDFaXId+cXtnu4F7BCDVaqgu2LluCGFyNgciQBoj+lfMocFE9KF/r32LDBU9gqDHNjnnoehzZ98yzgpsWny4QdVfe5t5C"
    "THHyTFRCgYADd7f4fbxanEIpejg+jyQ5kUauCO3lI2W3vGgU40pw7zU59loUsxgyz/RSIay3eJp5iwjxarjNOIPZpYOgmA/lyAUawmfOTUXz5ZWh"
    "9VtYRULpVA2eu/Apfvvoq6vOjoh9RYrMNVVDneq7IlJUTTPFhDjbpnjAduH1w4ZuXR61vNR4C1m2lTnuqTWcSOv6SltIrBST1vyxdYTU4K5YwlQn"
    "Jd8vcldzAdGzVRi5POAUvBUASkDskYXyzgbubTX2fFdbio0SnSLg3RZNJjGZyCdlpfkMg8L/alXDwfsssPXzmi9Z6rq5TcFd5FmMPZOGGGazNI6y"
    "E2xoGgHZS0w6NZLodQxn1brrNpweX2bE9HNEODnSFCe/TUOq/4uMwyWgbBECi2GCv3QK5eGoE2p1eLSoXkqiijMcx14RvZh7yWblVMNh/27nLbvA"
    "bsB6mE64Oy8jACtNd9H9rrWaEmzREIgLGHYGi+88Y/cAwKHNmk0uDe9AlCdPWEPWXa/oO5xSb3uylvXkxaFp7Eqbi6pnXiH2dQtg4w99ZtDiW11A"
    "iFgzgYHVuhpqLS8HPpJ9uwIbPlud0KoJ3sG7EfxoaPD0MAEB/1pcywX06nq/OZdywo1XENsFt6kNBrdJIq0uFi9rJuWEPe+b5M9IFoJFvhdF61xx"
    "3VQWn6/FGLuDdbtdugbiCq8r/24bK/JB8aVhUwh2X6jybk6pbHvbLwWFyFZMyG7F7hWxGaetkahXSHMadb+lUKrufs1JNtaN+C+RF3tznKZ6Yqjo"
    "1T1T6315bphmb2ACXx0aPkyiO3kRlrtVCd0mHPS1CBIji0jLZmsSmBTrHedFg09vB63LRQPmjB0C8CMGW/8I2EaYnCyR2fQsYdgxKT+CiJ752LXK"
    "lnWzKL7YoG7bwWjFCFvRBnUCPq/I4OI0qJbLbrJuIvFCLcpJOWgq2/hau0ThSgKWTvaUIhM0AOUGXkS2RLO98U9kwfcDjJlErnmK8yxBttikJanV"
    "Dj1oBLhH8M85xSVJACrhp+JquOGSvXbN0CCRRLG8me7vz1PcFpex03rEWZWmwfOIDHmnrKkljsc1Z/sXr8Ty0zPJG15HPJ+XRULurm0HfSkupN3J"
    "DTi823V+Ukcwz4XdwgS0Kaiyk8uUz2YZlTEkLh3oRIfLTPqWVot7zo/xrHlQji8z1s58npnUbCgjIErsuqZv+RVT3OzpsuEAErdWsEGWwBNvUZVt"
    "tewl4W6rq6XFgZwluFq2ILAjd1pM+uQ1tW1Dm9JF5Adfa38lUgdghi9uGkURxU4HhsOG5URiuhfUmlBiG/77LI87yQNipGJrELGw5pzVoKmHl/Th"
    "qkkF5NdIw/KoL9Qaaxwr19taOKpxT05mbhoegfsoNxZVyF3MsnGmaG/sN17AnD1Ozgxso7nFK5uHm4L9bPcqVTtir2jDheFE7hU21jNtLGr2Wzuv"
    "uzG8Kqp/mWuUvlR/uyAo+bfMp+y+VL/L+cuHyl889hff9gUUdYuayiNHuT2u8EnlcemT0Xj65Twxty+MgFzQkTVH8UrG0kypxREjsRS8vQA0kkp6"
    "Bkvia3ncOTZ2QV5icVaOyvkv2xC7eOsa0kZa/OoGQiFO+eaC9JKWSupC0MRLaHSltBLdIN6ARcHJI4Bj6k7kEC5A4i75pz6iXK7YJAs1G+oabw6J"
    "Hhp0ihEdJxo7VAhRtRVrMh6P53GZCVfgt1n5JQvgZge6g8JpuYCPC4ruasRzsxsaK/M7IwsFBkRJoz94mVnuRSrBmJgXIhFmOLQym7N8qFUpAQFH"
    "1ELGKCc+TXx7Vt5ji6D9Sc5wPj2dHx4ez6j8JPF5EcEp7lB4TTQqWGhd1hqzJK1RsQDQw329Q9JPylUvf9v1g1YvOkAOvS8Ar0JW7wbU+pELXe3o"
    "+uR6cSYtf6bxdctAfNIvOkVEuoAVUCSGwWahDXBWU4rox/P5dHoZp/MUxBuez0d/ki8cdIm8q1xH8jEdPqonI6bPIQ5hN7RytsNOPvunnz9++vTx"
    "4y8///TzL7/88ut/fPz46eOvv/zy89/+Kj/6j/j0+HQ6PT19fjjd3//2eHw4Pj7ixs2K8fssDwBcNmf+O5JRh2UxR5TV6H6Wza1e7UZum7YDMwLY"
    "kYQYg2/IaOmHtpNH1DwDRTo/Pj0fH4/z8/M4np8eX4CIgfZwYiqWjGQUz4joJkCxyQFAkgchPlccedcNN/ubm9u7u9u7D3fvb+9uv/0ehN7vPsgP"
    "8HW+3kuOIU9lf31zuLk5XO93u2tgMjc3+/1eEtrAQoAEBUEeQmhwX3F4tRUz0USAynEhnxA1cNkzsjS5GWAvuNSUYhiUElMsQtsxDMFD7pX01PXG"
    "XOr7MSKKiax6sDadYyJAqUmSRAkdvG/QMhTMhC6THVBvrK2+o49vmmZd2psoy5cyTFbOAi5DN3Q0byF/TuOZRLUxK0ouVwHKATZkBJim6XFeqVoK"
    "orZitmSpyRnuJFx9ATA1j2tMNz48/C678TjWAkSBRYMroCqTCIuQDRvyIX8+Ph+fHx8enhRPmcQGwrAROJWzZzlVyWzjPJW9reG7V4KAp/lA8ouq"
    "qiwaWaUjQjuLNoERINOPlSqHoH5usrFac/Aa6q5mHBnwosEj47dlOoJNsYD3JXnIkrgYMjNqGCwQIfqmb9fwZePUU4khG8vWzCkxX5GLfRlfYhyf"
    "FxS6GH00zCg1ZgLZ79kByIyetFJcipoyjdQ0vYDHAI6GIs9w1YCy4ZSXIf939GTOI/MewER1vtvvCTmi5I46w24na4rxoK9gqd8P5HqQF9eDehhC"
    "1yEb8LKdI6jKAzEMoix2bXmTdWvczFqyOeLo7IU48V7MheyUOaGAjgTA6foO/W7gfY/t0O53KEohQE8NIUWER5qL+eg2vGWQuZY19VrJ5xra+ZqG"
    "yEpB6i8r2rkVyXShsNO2UQrDCzEFodEosVkjlyYkA6Cct7Jb+gqvyfI6qxjwlMQQBPP0a3KfbVMoy4usIW/IH/Hy7TFLlplq2pxq3FbWcqWeuOqf"
    "FW5yTgGuPC2eiDz/wb+OFvMWls3EGLIS7VA7kyhYQh3ZZny0CdhmypcVkFSxkhKk+3JXgT96t1IPuIZ5NbJ1n56ULEb+Xkq51v/4BHx9o98SKmtJ"
    "LBtzWMvNqGWETRzevRuwbCSoxq5VQ0cALhQchDUT1wO4j8yYcBUdspdIGIWUCXkVH12L+lRA8dToK0aI1FgopfJXza1oH+R8uH4CEzE5hcz1sTDv"
    "40WJD+924BT6XpK0fIEhOr/WefOXgvv8OuQ2d1BgpBoYBYYcG6pA5U9nLQ3aYRjlxsvCgYRrSVe8VQaTIjmvsPbwpaxA89dYsFZdGSV21qNFEIkT"
    "V7I6EtgviQ/jZEvJ2BPJiIm2GEBdXlxCQdshyZYviXPuP0XdMBJZjFg7QwsWdCaDtHZRSBjN/grcKyWQZXFApxMNVhyPT+ez80rFAwrMDJclY2y8"
    "aVlxLwa8Riir/pkkCtQpcO4RCw/Q4vN5PGc9s04Mkro1luBBuWBZIo1z64b99fXNriGg3HD7IPoA3hjaxle6l9Zu8LhaRfwYU1zt9l4xF7MLev8B"
    "airZuymFZCUJOGObkre/2/FtqLjLCTXgh4GplhF/tkvhP6Gisq3vrPgYM/rNSswsWAAagFkm4Up2IIrtDZnbyCtahJcShwS1ZctS7WqKs8XSW2TV"
    "kP+tcXQrK2atelQCnFcPUrdqTqkgPPzFVUXUs9nmzEqEibFCKyETPC78EOY4F9suWZ5DMyhrTiEv2GrGP+j18aWTIm+g6kXudlSDzh9MSm9ZQO+U"
    "XEjCIiQP+uSV2pSYa9TCCkB5/KW7GnpZISjxblOhwKfuwVrswcrnKS7EamDcWuYpLTGj6JTVB2aGVm/k3nVDH5Twp+F934o5WMzybgFaLEfUmVNO"
    "WudihIl6VwvTNuBAGurKJyyEobCiDojUd1h7FkcBoIwLQpDstsEv7UixHMXq2mpAhN+61spNfmseG8ZNdq+UwQlLbovAr9zlBeCbEQ7gKppwQQCT"
    "w4SCkOf8GglJuszCFszBDQylX8aHXFpRGPwiO8i6m+sCjwx0HsSMkQkt9yHkLT6vof+i6L1fu3u4gUEkc8tktlvNxKJ8pVAKOI2un0uGz4bj51bD"
    "XsHxwmSprFJfQt5XVHuEL8loIsFg4xYnEtEPtiSk0HrCgydAWxz9Ms/MQGWzS3Te3N7e3nVeC1hT1FxHmwCwmtg0SCQ9ax+Kr6h7ix2XUouELLKR"
    "i55BXEM0Qz3T0Aba7TUSg5PXje1BD8s+ERZ6WbQ6CAqn+q6Ut8Wm2oNlQBCJ30YI9x4g7Y41ZsAucmt2gySnjWKxe8mZ+RzCcGDPDNGeAESzvUAQ"
    "s9JwVqy1fjbplb497Ab9r38nv+8Pnm1IkgyWqsYgSfLt7QHtqdd4xfsd4nrcHa3Ey5WeSU+ZkaGfTvfn8Z6kK7/MYmeUHe6QsrN/iKSQcWwIqK/p"
    "6BLInZPjdrQUfT+cJM+7fyRL/3R8BlkLbVI4nuTYDra1rTw6Ky+4WhrVfUwEQG0Pg66m4oe6ZuV5DJp5axbe2FZm+ulbLWT0RHUkqWrJEekrRUmL"
    "wzjUu3fvxALJb9fie/f72x5rGBFvuyhPEXtT14vChMpvDTUelWeppGp46UAgHUminDNRmx6pvZFWrIqgJeVoMRAiH8aoblkuYqj86rv6J2uveUv1"
    "VJ7L2jCLZZAlq14m7fJR5mZ9WQXkSh/Hgtjb4xG5iTzpN7jthlK3Wo1cjaF1h7C1kIkmH2Ipyqkj11uXNeH1VrTLUZOFQG6PUdDyhmRW2Sc1hGNi"
    "vEYfCuHbt0TZ8LzgFqM8gkX3kqz3luh6tnyc8GRryLHiOfA9YGyjEYxpt1UV2l5cTB528nMusV7S13z5iOS6w0V9g+u61KG0mwrjUvb7gzYC6KU2"
    "ftCqgyzORKD60++/fzpq+RKbRfmTZI9a763y+gvLKWtRZy6NB+hPlY+a2GFBfpi3AMQiJGvODspLFZvzAiA6aq9lMWgLgKtFczVGuNpkUaLec855"
    "dQheiYEEXpwRXcfn4+OYAe6M3JgBPTQPs4K/Ly8v0VZ+JH++YMMst+BBdVcafpQeTMDjeH4IHMmAalu1sygnYoNiawPqQ3wS5xdPnLXpw5YRIvev"
    "b2Q/or+wl2wzsgApJxln9NIcJ0SiZC8uowMuvCzNcpaAN4/H0ZHaJ+bsTAQmK6NFOYXaalYhBe1YDD0LZUqrBWN7AcC1PD6cUOAcz9N5jPOSzyfY"
    "0vHM9yHiB+rZFV5baSjDw0+OxGYEch2bSYarwQ80fECEWFglLtywVwaLf9epLVxqT9Ptt9d7dADtB4CmuBOH9/juRlwEmD8Dmy+9QQQ5t0C8gYrD"
    "wbHwKJ/ZEF7EJg2185pOPxgFFTekieriEkDlbBR21FgWNCM2bbb6OHIKdBi+Tipf97hvE8z8le8MKfxiJfCtssHXsunX/7S1ff+0q22rMWCdBOm1"
    "NfcmI5C+ci1la1sX+xpghbcVN66qvBFXoHOZGPQZZ8ga89Uz+jdxWzWrpSuQVZ4arhooWhhTahroexQ7duniCsj/Mmh1YaPt0qaWqa2+kuEciP1G"
    "XCGajhYFh2JAHg1SVovMjidt+EVhQpJ2S7Zz3gStGxjQqC5ahRdr1sgxX2iNossrf91snBL0lU7pSLrwhnyhk288SsKufkeCH/lxh3gCW1O7QjOd"
    "d6JnXaZUeP21Lq4XnOFwmij2zsqOvJsohkRyZiNw72G/s3y5aXZ7PhJUKdhw37aXC3Tr9CqwXvtztMcN1wWb0Ge0NIRN6rBdaHJ4kjtMLEGipG4w"
    "NJeNWRIutfpXRliNV/rTAKqra3THM9pBFVBXUNrW3MUcD521TWnng3zXtVZaNBkLtkCo0RwOh5t3N7e3FynlsqxPuqZ8202w0rvrU82FtiSrDsWQ"
    "rGxOePW8XS61Hqst7Kl61LqYkkPKkLVCPBtfiABYrI0Ma15UCQra2gxYjUIrS0m3ZJHMozP+0lIxt3A+nQOhZTmURGvtJqlkIu4uW8gviL8oLq56"
    "Cgq4NrlANJlteLVv/Y1tS0YNzS5vKYvZUrMaZ3i7IF04LQJPbQfW7qam8W/NIDPrYH2NpHIAv7LQEbdpdzjQYXDZDOBap2DXFnxecenwVRv7iuVh"
    "mjHtpvC7Zce+eqe/7OAySM20ZZL2ar16abkbqJNcMlbzV7gPCA6ouOLzq9svn9gAx8kW4hYWlIPsAHuCM4H7JS8WmBWknzFWbdVCqYpMI9LSI0ro"
    "lczmajcLmhMtjjgv7A1GAoacb5ynCcjVjMI9jsBKaECv9LgQgfGLfIeTFM99ekLFenSaIpTCPqr4a1+ZMagAXkW9MklHR+JlwdIlQu0ScynLlJBz"
    "lrxSXjXN59Pj49P943kZWX+eTyrYoW3gD/cPj2dJK3/5jV+/fnJPo1w/IrOnz2iSfj7/x6fT8eFhfHz4dH86NWjphjGQcIMPID59+vx4+vz588PT"
    "CHrZtJzHh/N8Pj7K14QThNWb0tDvYOj27eHmBhTWoUvnaWkhrCDPPkDw5uGnn/7Hn//689/+1//8Xz/9zz99xNfPv/z66y+/8Nc9imjd4bA73LA+"
    "3CHTR8Qlf9zJAUmHVTJsh8JxjJIzd0tcvv3w3Xcfvvtwiw5LSUYHZHBFrGYGHjqqCoQuA4nOCfiL3WgQGYrVJs44cSU3uQGNT8yB3vmmkE3gVvuA"
    "aBndDi2UETy4uWDnSb76rsW57u5uD/urASd+2POXnD5/Xe8kXBzQD45qoQSriEthzNH3rF+5l0QHsMNuuDnc7IcbHFAOcSMH6vZyc9nLwvJLVCos"
    "PrptWrNxRfbJ1ZoR7VWriSNFfELvl4+44bIa/uM/frtHD69kMtOkJBPdJsv5GQwIibrlj/P5fHLT+YSC8wx4FSRqJCS6D0BKRCbgG1LgtYSd132e"
    "tOyaaMUCy/TEvUDbP4HMcTzKUhVzfjqdSKdRVgy6DNPEXsOiIKVuo1XnywC+MTSkC2SiAPpo7GW8Wpqk/qojH7zbXV2hn7wFvIHU43DdDKj20lxi"
    "0/aD+IVGMp12RAOTZBsULcra2x9n+mT0d6ISFQv3IylXZtjJmgcRZne1Y3pRLKPxlBi/sfNDe+2xlpcZ+B2wA2s3EpMX0PouGUrIqwpYDdbiBHJG"
    "J08c4IgP4JIMXdtf1lb9l8PtS1GvldTsLwJ24/d9Obgv6H++YNulfxrckw2zjXN8bbyJaXLeXfKBX/Pl8qZwXHOK1z03CEYd+alaD2P4pIlNqz2+"
    "UaPb2hbBzwX8LY85i9FGWEgCVc9WhgkYpMqUib2d0cDu9f1YOw4hB3y4D30nGf+SVFYuv4o0AiKhBanBjPY2uJ15ZhsCxLNQdfSIAmN9zLhVdF+y"
    "rJT9YYHFslaefWTL78t5nhMV4XAYrCzsLSXxWt+ubCXZa1MpK2+DbZzsgghFtoObyp2FDUpis65vel5MxE3qdsP1bSgqNm1uoeylycSwu96hBpKD"
    "EVgM7a+xoLGQ5bZ2HdnHHleXFPix7pesMBQvVGXGoGiBKKuF4BeBTuuTAt1DSRIqudKyK2jTWBper9ZtYeMCgPdvKfh2OilUsHNdi41/Vfh3F+Jc"
    "m3/Lb1+WLj8kXYY0kJTZnOgqH1ZPL5RI0i6LRjaFqnlRA/saVreFxY0lveZX1oBFMht2S5NK8JFZiq/FaqQQveXCrjYdSAgfFdcv6AXjrYnAZ9Yd"
    "UzIOjYS1Yld6RxwEi2pWzoJ+aV1uNNYzNGxZC5Kys0KqDEXd0oqzLI21gPi6O+SMUO717TBEbDiQPueoNFPi0DHHtOnuzZlUTkmTF+KGsFKtNh1k"
    "dCoO1kisTLD+SnbFy5naXlM5DTsj0k8Won8ZFFQJrh6Ppyd9DI2tvCwH5G5IFPfob64HcllSJLmehcXKErXcJGj/X9Vj8KZ7JotfXO4gqTBYkAxt"
    "k4aLXK6sq4UBN0/MAPihLLcq9mkMB/kWFLLkSiGVl9GIz384M8eSHfuulyBLwkjPenszSGxFjZNd8ZrO2lUnhKtyaPmsF8rssPgRq0lglcflIqLl"
    "Te6CmUHbSDLvtVfcKMAuVeY77jLKwUCd0RoQG2MnG6yaVIdR/pioDJRZAnNXEgrMRpovm4J4fsqFWqsgcGiHd22hoLToH8pBPoSlMLkDihUhGDm/"
    "YAf1BTLORU2QBwPAqPSC5mpoh1Jf815Sk/OUI6NHtBBTVMbTzp8eR2Zxw0Hrz5nEZXR8oApCE80eZHhQgsUj60TuPftyuyHnobva71rTMwyhyi/S"
    "rF+2FWHBNUEB+qZDxgvoQjskEZEiMn33Tm6PRFKOTeQ18uiJtSA4Ie3BdZ1tN22zc5vqktceL4eeCwCvhXzSFFKb6jugvt+inb30n1jrr7VqNWTy"
    "FcFWRzfG9oiw8tYoybPk15DG2tGUrRcuFITTYXlo5BN1CVqNF1B+ns0It9t0l+y8BNTWXRQqshHmeJgGuzeVxoKqg3kBGxpFKVXngNrShkNatEG2"
    "MiNE+lC8zaR96KbQ20SGikJjtJjY5ClddCj44kio8OarDEkIJmxgCpiyIyc61EXfL3EvREXMFBOixr+uXXGwo4VaoEyeTcgTNUa1nt+40XSF0Vli"
    "KEKXSzI0zOX8Wu8u4oZbwY+9zxsPqqVEf9H/jGCiSBddyiw6CffXfjIXdodBPY5Ezwsrm33otflwYWLYs2XTMxRSVqRJolaHrFpcwUBEyVicyTbi"
    "cYbE+g/FQgvrhr3sJMuLcwLsk8oKCE0i/cenJfuyf+D9GmUj6E72VXbWtVqUiaACRG3rcNaHpMJfypwhc4j9VUaxSlsEp5HsofdIITzbZyWlW2Lj"
    "mEoBn2WxM4NYHM6EAnPKW6yGAYAWcCawEJiIUUuryJSIu/HFYTeNEnfYNCGXG4NSLNHVdgUFtQTBhPNIgktnqniRAAgdcVPsN6lCEZiMR+J5GpGZ"
    "iv96np02eG+EM5AZMaoESgnVFiUrUOVL2WAogykI5MA6gqhDC6nHIgfQgucrsQf57NbqSx2awjYIjRXhG5CcgoZHTEWSRmu87KzQODZoxC4znNwH"
    "DXkma6okZ1QbmlmikzB5jmb8GHeT9wgtwm4HOqScqLdAXxOPYKphuf4RXSn2Ssorj6QBsVl21ux1YQMlmowR20n+OMgJLWzmYytncuJX5J73kEuS"
    "OAPIQWB80rdK6s1F2zdFvQwwUtNa14U6sXgcCJBQUAJSsSyDRFc7BcEumWE9G8fSt6cSli9s3IR7hJjK9FVkGeOzwAZcAqkNLKdV6qoYrfH89PTw"
    "dP/pcQSsdUbXjoRszxBO5ddZMntfbXHWzYD6XWs6lxROAQ8Bd5UArOR4/TAej89QNXw+Aw+Rb3YNtYjk6qh6Mo1Pnx/v5evxCdSN09PxuGg1hiRy"
    "LhQxfzOVUdgwoa33hE3XgNQXtpTfiBiXKhZrNOya5BqR3B+icp7UEuV7oBxj0hfoUCSxSWI8Sc/aNGonJ5Y7rgsqeBJS7bp+t2t2h74BOrLT1vNB"
    "rJRs2G4vPx8otOyvb24BTBFi4YsactOGXUeCIy6hu/n+D39Aj8ntDcCuQbLDHWTXIOK3I1E+K6mwVb1nBXFggvusDSZ9X9kehOTFMveqkLujtMvN"
    "9fUdeoiaHcIOtPeAk2/8FSN9qTznOD1OU0JrvE8So/jleZQ0BU2xy/iMromFnXETHVYuTEsThSmIQ0SjraIANXUkpystReRrYZvs0xgH1cZVNp4a"
    "FtkskQ1iKoYM8EBbA+SoS/P8KNFfq/WtCet4IuwAjwqJ49l84vJKnCfNKBJhD0v63iDymKbzoqoarjbm0tB48wrwMOFwsz/IIx8aym2ygqRJ2rYK"
    "AR2aQf0Jqlc7cWdtYrUPh2u6IjKp9yFtWk0kLqE6iy/uV6OVZqsURJ+mWUBm1Eu/idcRp9PuW6NLZFelEv2WNEvyru9wLr6eiA/tSsqLsTyqwKbo"
    "RRkW2owlj42imWKNJDdB7XQuOh1IiQM/XNUenDYULGtcox30rtZwmElZKqF1rkWJhpWHptlW3EjdoWG3lOOKeC3/eeV1W56eo7+knbMK3FY4UE9Z"
    "1YTS89rAqYEDaYVInSv7B4z5d330hcA5UBOeDFkcldKaYm9xbFDqe5Yzu1BibaSwPVjNiIQTq1KQsO+L9madYrBFIJGGtCaDqa0FnRWc+1Y5nlHs"
    "bLHu4LZW2ib8KrfyNnIBjNqjB6LF0rHV7i2jyBcSChYMY71ieSSvty2VfFXdpFXMdMPUJZRrHWvlE8RcgtCwlVjIpaGnyDj7lYDQGihlPDa+qt0S"
    "HZhdZAQSaI1oguklXkCg/oIsXtiUK2NbXGxVoyddU8zTDI+pOp60hRLVuFH8FkJTVLwo1j4tKVYR1LLy6JVklzxrUyn5oYFRJntUJY2dlWuXIKvu"
    "8lKJLIjJxqV0CbOIMGl+lAxb0S4BSMZXulNUNkNmxW5K0IYpSBbBGNiWVQsX5IGFvWtZnFkwPTwPJe3kQeYEbScD0od16RSnJd4mNxkaCpL19SQI"
    "NPtrhA67vTinllEHG42aSBAe19uLrwaVUSXfsXIHiDfgglF4CQz/IIoi9qyTZBlurgiro0dxMKI4DAgjix4OS5W+XOl2mLNa65aE8tDud2zIp3BN"
    "x4ZOW621K05HLURkVnBuu8HjeK7tCRTEOeatqo3c+pSR52V00ZjEiQRuUyjRuadm/Yi2S8ubPVU4MioT4wyFVbCQnZEusxZBYFETa/wTqWAmKscG"
    "APo5v8I4zr+Su5RdrSwYYNjLzNbRrIW2UAyvJcGxGtwNohoMUZhZHkK+WsQSVewcWUYijXPr1Hp/hZY5NEtJLDS9zODuq5IxwRjt+mlqDqFMCxRk"
    "JyPzFpjUmiLciTp1uHmAv/mQ2HsRJzZAkNmF5oCgzaiYd5s847W7b75BE+433/gZkQhggKud8sV2KyFpikUPFAupY9iDgI1pMwZoYFHhkigDO1Lu"
    "ZEQd7eHx/BR7FKI6ZucU02WqGGUxMgpr9uRUk5LkUTErNCZSe9gIg4+N3nrEKv9D80sszHDFMqaKw6KmxSkHYs0bWTbjmR3LkGbj9kaQMh6nl5Nq"
    "CkjYojrRq/xxwRHPj0+Pjyg4PkkAjcKgRNsvcwT3UX6XbN5z+AJubddFmpkGhpmOHireEXehDFLxyrJcifvBigAIVhqruTIFCC09FdvNWr9VqnSb"
    "0qOacwTJh9273bsDYtP9Hq3W19c37xgWH84NJ3pwF6MmE6z2ioqdhNxTVvyZ/mmJsZCJyVVAqppClUgqTaFVpCGHKgrmthpkAYLv5+Ok2tZQhJlO"
    "D8+SGMM5LpQTwFKA6Rdf0HYhZnbaTaoH2iiWkVRGw6cy9aihPqM9HxIneGqBjdKJoR374ZVApriHV63s0KszktXNKRw5tWg2GSGNmHQACwWRJJSz"
    "/gvbg6w64H50YTs0hWRNXrA8q4jZHGU8k/bGourXB/HnsRnc6ObD7Z5JezYVK21e4LPooUXA1UcKE4QNgeu3mWwfZE7snwF8YpQeVfrOkiZL0lch"
    "TTYNWpsQ4IReUdEqJOWRYLRMxGg/fdtdMct1hEW1I7CNNBJoMy0qY3tUkburUB78hTYQVQ/lnEvnD3kMcu/LUCr2XDV5Q9Rpg7uYLBO2FB5TBg6X"
    "+lNcZd3rerHpS9d1d8HgSq1/yxTaztZ5C9OubPptYfdtVe41ZelCG9Vv/B374F0eHTVAigzYopJVoBYqBVP3my/yhYjPrUUl2+ishExm3qhcOdXD"
    "XFTYxyv53bJyijFzokPtJ06mEV34Udq/6rSPs9lSfuzxblpznY9LTKlCppd9e1rWhnegdFwV4AugJb2MM/5lUR8K3bq+by0UBWmCLRYFcIc8fNMW"
    "Df3j0+n4eDyKsT0+no5PD/l4fMCsiKP8f39///HT/cPj8fHp/kFecxwn7I1283AzlfWDR30Xhq6XZEOW6VmH58Ae6x+xEhrKlCTfd/3Nza4pm0au"
    "Q0wEVE50/ET0RR9au585xYbtKEoAERuySFqCKjhcL1RZTDJGGeXimMLu/fvr6+v3d+8/fLgTz3vb358hQmi1zgZaFRGAn61yaDi4P8jXt3/47ptv"
    "v/nm2+8xBu/777775u7768PN7a1sUCAlEBuU366YyHJLEx9rMKOzacWZX2FxqVgGZGPFRNyIr9jfQqu2B6npphFTFdm/AD4ssLFhv5OXwKm0Kimw"
    "89aEjC+UKmfSThFrQtY/UGkxxuHm5voWFHPTxI2ZHUBIwHYIjUBam6HqIf5/uN0PAPnjuLAwCEWZRRcJWfydnL3P63wwBrk2NyCxJQXNpwiTkRBE"
    "I0tTmURu564Dt0xhi7zQJTPEG4Z3ctsw3OEoa+zxeDqdIWabmgAE4+H4Ms/T/OCykVLForQNG9bSdDqjkCsJe5AAEwKOeN4ItCZGAOdjmhqdz6Bt"
    "veTdQiYE0rxNtspHKmJHjUqgZyI9jQ1WaDivrGmurlrdhqFQhUMVtvFUDzTWXlaJFK5BX6pbfJGp1BqjD0g5KjgqSCPLvSduwDLB7tCwNUYuZWaP"
    "9GSzHbR7j5U6Jbz1OItUYIWUq8RH1gFjxUYsJiFPnGTJtf88V6VbGKuwaWFaOdKVzKsqi1txRf9FHaqV35O/pmG44j/WcxrWXuP1dc2mKSsq07VU"
    "0XLRL1xblTcnkfzF+RF9YrDji74IcZBXniWRVrwBV7JLLl82+GuXRXJrdFZQwfBWpstfcmLX47T1tucqNFApTdn60fTeRK23uaocm7fcr7TRs7XA"
    "p94eOVXZyxL/t7wTTcsCP8IJgI+SyckLNAoQX4XBSbMktqHrFmfzuOAo1NmsPbN64kFF1ZOO21KmHPum5Tg5XyrcJm3041DM2XLAZFwVVuRRz2GO"
    "Z+18IJpTCFGLqL5gihrqhUarnNq67dIqiYtq8sCPR+DqUFIPhO+0iKbtgRwHwKjgPC6mKuxI5aRRLuOrwOfEz+Kovj7wfk5jFbnDKBGkOUnlQ2rQ"
    "oS46bLlGvoQzrAvSpuguwuUu7KhVAZCsOCUD8on+vEh+B+uxdbyuyYZM6GAAKnGZwJgyekxgN1JmzRdd5BQGSrA2iv+a0oeKtrPGZNAWS+ChbKaq"
    "rstOyKby7RYNTH2YGG+EUBc8BSDda5C2aCCvArQIM2ukxEpl6/1m1zAq8RURLQvdZlzp3LpQuPxW4g7LVAYJLKWqKYYT8jji8TNaRyF4jtEJDBYW"
    "1Szn5kqoHi1JFRtLq7w3RdTF5I2KJjWyk4AiJiZeJkzJMM0ezU3C5sVq2HzVTmauOAwQXJpkw+mqBhYFmFh8hM7rU7xdvOIy525ocpEZVcYR84vg"
    "N2KdaTRKTKPIr6IeF9xI/zUepiuixK97wnwR9jctnTKOJGf35Z4r515NjbuU999S0kqB2n3txMoAOvs9VGpd0AlWr1rIfJnesvbSaqu7Woqo7DHZ"
    "eQgJCeKtw2/sVawWK6c4slPcAnyTQkqX6QlNZ+5fOcBcs/i1eXplqWYTm0hko5J3DWEM84GaCyizWIeOaC01VnlzHeOlZd28XM7DtYqBdTYASxOz"
    "0eGyOon+mfdw/oq8eRqT8gHAv0YcMp6Ox2U5szbLVoQ0ndlyIHE4YZkF2i8gPJBRkQDQ5ZEOiVHgELxvVukjU69eyhniMqeMMlEzQEcNfPp+wLjX"
    "bodsYDqPp8dJfWmnUdw0jdSWx0hXdhM3XgvEEOvrPMsDylsBXmjuN3oKZAPj4gQGVQ/Af9irBN7Qyro7APmz4Q6kvfBeBkSIkkG/G94dAKE1uHFd"
    "qwVK9YaDjn0KSlVctOkKc2slhAtNe6FuvBVQBF8MKB1OCthx37RNQZmokciUj5VOxHSqxECag2ff3mZeJJMJVPoA8AHqOxyGQ4/indOIEBqMVy3r"
    "oE0HCVjtj9SZRxOK0i+Tdf0hPUUETLg+c1qb11hRvVX0cLGxKpEvtZaUVIukqF8bJ2ll4rjXDXJ57ewuPQllPCAo/bV6VTk8aNg2/mSuhTD+GYwL"
    "XY6ZgMnrp7qVGbhyatVB6lGHAdJD/dBSiBAIf1DmEZy5Dglsa+c7OoiGtjKaqgiT63qq9PZ1HKtfpz4WnWbnt6HjyvwO6z0rKjeXFOLSpFjkQlLq"
    "tRbmq9Y2gmJQCRWEDc5V62TPJRtOWFTQyKPbUI3f8I/9Jmav3bCOlKdUaWOW4/Da1tLq2jaaX63+7RSFVbTc2NeJ1Ll2w47OVZmqmnS1MI2/4FNn"
    "V5raVCwC0Bby24s7HYJ2LaaknVW5ymYhvELBP+ZxJh9VxVPREfssGSfYHPK/5KKnk0SID08vkmCiXH+WdDXo8JmZU19GqMECkz7Ja9HKTq1Yto5x"
    "TA2VqudZB+BGqD5O6MlSgkfNos+n6eWcJ51byYJXgXa0BRXiHiO76klYZriI9vrHhxPoUSPabZ7PD5+n+0/3vz+wXUZO4+G339F+sLD/hZV92N6u"
    "b3dXd3d7DgMGDqMzdp5VjGPc/wFjLQ/y/8313Ye7uztMo7wSI30lP5R/ur4eoFcyPY4jBw0/iR0ByarJ5+Pp8SG32rE0hEzThtYWMSYoZKS0gOBN"
    "wH9qeghoU8dDfOB+f9j3Mxrv84xGIj6e3e3t7fXQDze3qCZk04JFL508t8DsS8djN2ztD1d9N4jdP3CaJtrq0R+AS79s0CxRR1U2jnkFq9K271NT"
    "y9pniMpHXblRXU/Wzl2Qu7zqhORVD6MIrL0SsK4c0ctJ8sVQwCYAuXWG9CXGi0YTqQr66fVcDMuVN20GiuYml18pWa86T2Ht8FHEOpre+lp2udDI"
    "NqKh824dsaITbmORJM/raAUM4wrrKOUL6qka8ZXapCPU63V0eg6BkN48L25NVSiaoTNWC7iQCjEthIIkrN1R4us43FXCC14eKtWT9Yvsdj0ohhSp"
    "9eQ4qgJRHVeuJgeVg6z67AFVGWXyLIUlf/9wPKHFksO1GhQRScvlOAhMFVQFOMms5whF5nFadBL2ixmIaVx8WwefLijJjHNe5wnYnEyUZBQxhfYs"
    "pya4F1qUGd5A7zQc/ngPRPb+/vczA47snzn283l2KmwAjZ+B9SgEQKHVyZ5ho6WWVH3tYqKMinF4Q7fFU+7sC9MzydPqNytPSW06hxIjLLt2Y/mL"
    "F1BpanD82q7ru6v+SqKWG4iXHfa7ZSNSwfF6EpjdXN/wa3/74Q/ffifG6cNuZt8teIBt2111/XDV76BxjJEFCT2icpEgOZyzhJo73evLCRC5bk8O"
    "AJTXeG+GOytFCCGub+p+lctYzphODzrCKGFw32UacQ12UAyXGz3FRKUoTQ10EKRKHc2cNA/t2NLSRu8ji6Pb77oGnKMcJCabdAwLRxj7GWMQxGRf"
    "2XjZbV+86sOQaSvvHRksz9G6xEwJgDMiKWWLUKVHh0mjRbi04V2jtVX7IkByYHsyZ22rWKzvte7MWvKUtbffGz2LkwnkA7trYNFga9IL1/kv8roM"
    "sdtabgWVFKF0dB2qqoTkmIFwtE5/1bYkU8dQzbYVMWkeOMeJoGrSBGXR/MwrE4S1ZmW95o7ljaKjnPPlKB9TRM5agIZqDdUssMtSnWFBNBhqiygG"
    "DygEo5eWjNci4hnWmpjxh/I4ShgAQBpNPpAAm5cX2XvjzKo32885bH7W3qIJ38yMReDUOhQI5GM6KmtRrBskSe6vhoRBtJpH5RKQWscnj8L2XOZh"
    "rZ0CJofqbq9v319To+Za9tZ171RlnS1FbE+2blmQWwdfRtcCwda5iH3XY+a7JJKtcbrs+WoHvGTTTMogKDw/YL63BE0TbdvxOJ2f4NAhBoT+YOuZ"
    "f3lh4Tfq1i0zIxevyjiSDF1JtPFOfr2joA46vHfvGiqoJ+4Oy/OnGV32GPEUUadxNt1Z8UDWGRBmoTREZqHNdkomiSIWGvI7ZmimPOWkLQeljqju"
    "bqEPRnQddFBPnWdKR6FojplvnQaM6bMFLcf3jSaAygtV0G4ymHZRSqOvwfM2XqiOTA0vUaJQSt/MCK1+7bjarb+VCI2v+Ra1eXOdZaBlLPbZVT0L"
    "urfeN+vM2cIS0vKH6lAHY/Bp6lXVjbWmjSYZL6aCfKaCzjfW/GUdLgR0EWxnKkgO8BvxEVMIJl3PSwHUL3hBeZ3o5X3HZpbNnCeIlsdKNFQuvPMS"
    "hp+m0pk58rjzpGYuKuSXSqzXWu/qpK1hGw0uVda0okpcozZvUl02ngUNqaO4MdkP5ww4o1Gx0kwWFMhr0QYZcqwdypc8Sr/vZXmDHKbPflprCTj+"
    "spm7wB8B6pOwmmB2kbSmmlTrRwoAdn1DcTKxgkMLzllhRRBHW/qdN8nsjbR6pi4tBa7MBZRINJc2V38B6WmWq0RoFrRaHRsPJTD4lxDCKlfiMnNO"
    "O5xy3pJ1pLTEqRF2sImpVVu+Dtrzqxh06V0KmRuMEZhVfBj6tb32c5F/RzCX6HqyPnYkAiDw5JrzPn3+fP/5JL9BLUO8z+IV6XDrEG+Nus0UZFPW"
    "wouLUOZAJULx3VGbB+bJS06DPFVWFIXTOhtyr9IkZLuDm0W6StOqmifKsJKljuPxjP7XMkELhCzaL36uPgS/PD48nT7fY6r5p/tPDw/y3Zmvb0of"
    "CNmy4O2I4zmPAR04srdILNNatgEK8Bn0JCbGzlFzhZag2r21e18HIBWSYtL4GixINEiJo6LIodYeG+J5VxBRUGALXQ3RxsjitRSWbKh5plMYUqx0"
    "h2StMdVTJ0UyNlNtdjdX3e56f73Xiv5czh9s0mVVMre4jfnaot2zWTs9G4AoGQxMzoyzD5YUdYw64ABsjFBred7OMJcKitH/JJk4jWp6ae5pcBsY"
    "GMo9x4YjWrxqtdVFFAqAQ9vRIoATUwBEFFrlsrKaKhivq2/NWBVRGqMTx0lmT1b2IdY8pGB01pkJ48G0Q4dlKiPQskFZTRsQs8r6OGeW6mGc0HrD"
    "rpOqCJxsbDn+TRYSAL+glUWTJNTbrqOWF1likwdDUUU6KUISN94rXCo0AIfD9mw6bVWke0xq/qYy2a/TWsg8KWmVdAIJu7PJtrgiQQihBQI5jkkW"
    "A/IFrFaJmYchaMq4u96QpHZ3d7fffffhw7fffiO/ff+H7+72wAt2u8PBhp4sitEAFDkdQVKZysAv1dZq24nVWLD1qYIm5wCu3yCB/NWO00p2XWV9"
    "e1U0yw3DKiXadp6oxzr1mFMgOeYnl9mlHCqmsV8xGxwSWuScONMsN+TRIYnKk0qe4sMqvVW+319fHw4s3XLqpwd55BZNODfvJY863NyS8dZJgHXF"
    "klPfQtE36KDzlFdApGIN1itX/C+cvbi3DmmeM7FCxFptMSBNE+ihnUpq05AB2Zin2sSBuZbWmJHhOLXtRhLMK56U0qd7dh2k2n4DRzaTaaHRGAcp"
    "ELaV9byiDcNAO/N2jm14Ndc1vC6jfEm5wQYDhm3jySuMs7yqsbKP8rTzZgtkK6VVqCS2pW1/K3Ti30zjLDvJrxKCflNJNYblWu0La+XWf0Hkq3YT"
    "hHZbsvMqFRsuVBeLBTTgx6/oLteu9b2WPm/d+QsIjo6jt4oUgo24zxsige9tcOB2ymZFiFJp3cjKOrQhOBBU9KQhNzaw0lUmY+6pzlvHUXtlIpNq"
    "upTxyyaVC1l0yFmxOFDaLqguhDph8MZ72gRmKD4NHjPAOPWG9wIx2XiKOnOIphQQJ64d7VvMeZqG3bnoMUpkXSNTxgllr+AWYES0GGfU/Rdj69Qx"
    "w3ppc7kecaE6DdN6lzIDCa1gsVlqGY8v4+gxNWo5nWa41hlnxIJws1akuJFbZ3KnuMXyOzWbEBxQPI57ipIg2bQ4UJxy/UIs6jSNwM3E73fGwSXa"
    "5WGXWkyXDJZrb5gtzWa0vM5fRGennAEoVq6DThinBRYRxlq8bmCbKHo3eB3Pro9S3vxOg8w2W06PxBvMj8VCdfZiRZ2csk7gNv0HTQCydvKQM6yj"
    "hcFKEyPUDzog3is3HL18zb6fHk+P0OJ+iFpkQVlxURuOMVHybCX7R72ASTsHLjLjlYx1URQukTxS8y0rWGzGzVj2oUrHwHJO4EnOltpsrTJyB+iI"
    "n/Dshitk+mLo3aj9GC1FKX17MV3Bvm2bKkzkNHtwXiEPH5wWLM33aZdqmT/kDSON0DwqncyqNYCTNe4/9Wwd+xLKHCev44C9YU/sP9Cxt1mVf0sK"
    "eKHQuBbDdLCo1rbI5NIhQ6aQwa6l1tNzQqspv9FmvUTkV8EFow+bhapjCEMZTFkHJdXYBtl8tOkhvlAPLtyIrG6j0Wwkzyz3QdZSED3dtOgCyb7S"
    "5Bpen707VKq7TxRGVguWCybbrs7UKLRFhBsa2sgHdKwoJfdj3pYWDUK/nI6US/k0vZJY9FrkL2PXqrQcewiUKkpNEsj68ZfjDIgS+loyNWWDWdH0"
    "xZoWNKvPY5xcES83xrSRvFLpNQyxAgKlQ5X0aQY94TXXRKUgPSI7pdUH/1anEn0YWm/VQfLUduZUO+arwTYizwBigDuxPiGherAb+lWNY0Hy47wB"
    "4b1Vy3HqDR93Amrcc+ggb1oHVIlSVdAPI3RDewBQl3BcJoROb6HQi0SWvU+tuBIJKw63oPszyJUYZ6ZIR+0KqC2AYMMNvs6A8ZUTU/Ua/Dr8qjDS"
    "PcdgqxbUJg2pnYSuiWnl7muLZQ7rPHdKk61FWB9H1WCSC0I3rzdRmKKjmU0W0JcpjpfRmqKalstkZauAwnJO2iBo1bYpfXWUxpsprnlbO/POr41G"
    "EOmwdja3ER2+kE31OkGiaqIWeWaf1iAumaqWX8OdVxTQCy6o6vn4fzYGzeAa/S2bzfL+nyjrrd9xjAj6g6uAVJmVbeN5k4k+2DgvCQiXJb79+M0d"
    "bjmJq9cppizgg78R+tIAAxobZ5ViJjBMVizLKSi7uvGmnY+CMeeh9mwbTpZ3bzu7LTaDAsBkaFAez0kDVXbmiOtCFDvgJgafDQd4Y/z9mxG5C9va"
    "dA4cM7GkZZ+VH3FB6WVsocF87fNW4iEx52RFOx5usfTb22ALG3qZWBdNctoLpWxIM4yuqF9tOjRzpYWEwkgFxINqCeoUcUqa6VH8pbWdYEzwxtYm"
    "SJCMetBPZnyZrOAZkfJgxrOAJ3BN1FbBVYwjSg1xoapIfJlfXubpdATB4HgErRhFDhQxQypDo8BdlCcJcbBWJ3qSgoUgyk8S/M6YdHCaSHt/BvNC"
    "4qMpTuvIC4nbRoroTnO2Ki8xaFYiEqmxyXrtG0y3ncVY46lnkNGWEcPBTxKVPUlw9rgEjYqx3DAvdIpn1h9S0iNS7MSETR2wKXZNsuNxcZyfCxUA"
    "aMIFwwAk+N29+2a/u7298wQetPlrKgx1WTts9ZUXXO8/fLiV62ZP2Y4zLiiFQD0UFveyBLw7LHv11A1l4xoMVhlw11JpTDNCV3voVE1uztav7lle"
    "kMzGNS9jvtbmkG4HrHs8cb8n+iMN9FFBzR9/+umnP/0/f/rp559//glf/+/94yM6Lk4Px/F8fH4+PifvtqrgwK8iCUUqciDBLKRFMAKmH3bv5Mpk"
    "UWLI7hPUYI+4Z5LVkJ3GmhWYI+BbQRsFHJkjJuLIr7mE39lZqxyvEdS4YNVOzLp5OB8fz+MzqkeSz9RZ1LlwDMDyDhRp71nBXqZ5VK2MCbjY/Pjp"
    "/v6hJMgUEcLghWHH2hpRlZvbm9vrm/2NONPD4d3NYTvuzKBnW53UynNEMsWH7zFj6wotnrsrthDdvr+9g8jrFS7XQvcWkhZsttG0krUqDAgmqIvW"
    "YF4CsPc8sMWk9yZe2/gd5vDio6BC3Kl4rdGZddmxG7zTSWtNGZHYqdQtcA9M8ADQ5uZYKdW8XYHTavkD7pBoeoxFtjHbcPd8MX7L1dw9t9oREJVq"
    "G1YBtFlVFBedPWdPq7DycsmhXIymbwFlsXFx2xbaMnZAU6FY2TlaI0tuYKzWkmAaWraEqLZSE4KaYnYNTNNciLDBmplDUMpVrwCOdvkxztLIhCBG"
    "h0it1dlTpPQU0NwzjQJwqmwyDcAbckboiql6RIrSzDl7eNKzQn6y6J9Gpav3QdwYa77strcWCExV6qzH3UIvtxkFqw5LlvYoKfo1x3XTIXYc6jow"
    "jfQc8qbKk0RZ9aZNp5FwxqSSrSBT7G/3txDDxliw/f7wfo9pcYdB55Ts/P3T0+MZiuH38ifqGgvIZE8PqOGeHhMLDSE0qqpcpk1ZCy6UBcE0AyG4"
    "5+AU5JI9OtcgD+T2+5sPt7eHDxg1DWt1ewM5b/m6vRmGfXp6ejg9yb1CW+Hf7lHgwFDkEf1d5zMq3D2aIJzCPhjqrdRAc4+UKezFQoPdst/rAGnZ"
    "P/VuGouxv97f3FzvD3Ldd2LB3h1Qax6UE0NwB6jKeEbxAKV1gMoSQSu2kwPqalQZAn+t6ws6SaYLOL2ok1jiDsC4JGtQ9G4c6u87uA+5Cx8+3N3d"
    "frjTLz4JODKtuvN+ek7pGlaCPOUCxmO0CRsqXyEetyN+iOp9T/IyUF7INcmH4aIqGSy7uslXZC+/ijmV6dSEJge/7aOdl9IKpiBhaC4CKS2ONH6F"
    "MS6aCHT4X67ZR4l21pBHxyqynSPrZCI2LDVxUz5gcw5Imn2yERttziaKj/dPrtI3VCZnzpcdx1+Jl8MrRCBvUdgvviint51qX56mkN8CuG4jwP4V"
    "Vez0qmF6OyiQHcVVGSi5uHmZv+hUq7jbguZXKPhQtWold3mlxuoYQNVJAHNvgkpCM+nNljfiti/H4+k0afsfNdgLZK867MrGtp8pdx+IlHI25S/L"
    "OJH/qsqDOshsji6vEgdQ0xunx8cTe3zjRIBQdvjy8nICn/VhasSpYdTUToWd0dCAXSmZR9dEgnDcCOBbUQnNtF/RczppFAV5+dbGYAfLvCCvolVr"
    "EvolTV9VQrPSbLDSxErs9xLtmA/0NccoSq+w5B4q/D07nnUWt84ClcNHqAj2vrSWr2PWLF1Pqmqot6bxFZaDfr/W3iaO5tPLcEkbhvIArhwMym5n"
    "ky/RM9KQmMe8KXDKeKlsh80gV50uVRxNCnUgks9vKgXlffCv1tBalle7afv3vpQLQtiMwX6zfZqv9iEZ+FkouHnDHtVaRqdX2av+Xj2w969E4LUa"
    "Ydp4bIlamek6/zjV6nKuU/GQXS+jN4iyoAmRSp5adtJMdnP+aamNUxSUROXXb/ARJXPonALvLyT7t1WcYImKDc2Mpi5BaVeAIkzeEARgeUg8Hael"
    "tdaAYP2s0aqJC7rSADNrMxMLBW346qCtvEl0tYIHHa1i+i8ghrCpj7XevZI010nmFaj0fqtTVeQZqnCh34xKLUIWELH0W+kA7ZDYDkfWowcdqBSa"
    "qknh63CtwkuqbWWsEfrWf1HZ/RWEksr8c2o9u40CXkHhytmrEciXi/zysG9G2q7kplqEyBdzfzflnmAzFVunKHpw6zbW84rKXtJumrypU75q4SPR"
    "YnlmVVtHNnHhB/eFgQrwww240uPCGCQarj5DQkK+4jwlpZKBxbjkCtFzCGkmvQm01vN5PI9kOq5a3bXUQiU/Y3V6Y3WzG36cFZxGAKTjSjJog6MO"
    "wdTSUq6jMG2eYSQd+jTl2qjolNNNOQwOcmiZKBQEytfhbzZvydeVg00sFh6BnJc8vqUEjA5JbSyu09r4Chq2IWw6Btj2H3TeCJq5Qt1WoWoFOCVY"
    "8mg1zC/rcL9DuQmTY1DG0NpowGjZkJqmLu9CqKUkLoaF5JQv0K26w6zMtm7F5C4jvlwaU+uYLUqLl7FxIHwo38Lnr6CSaaUaGorpt8swXJQX8jrk"
    "M395+qAO5U6xdnuqlLULkcPe84XkHZdNLCMBwuWuVn/u2DMyR466wNQ7ppXk0UKXXrkeTNgWiEbQVATw53rHodwPD8fz4/n8CODi/Onh/vGI0UYn"
    "skPA8j2dCrOYxFSe4TIq4RVjesfxeQzsY1xMAi3Gtcuiigo4xZjkPBDITvH9/e+//vrpCUnQ53t86Kg8W1RamPbJioa2l2xM9PBwGtMyytlM6F6a"
    "VXGPo5s1wGLtGznKrisTgjVPWQWlrCli0MFCV/vrm7u794c//PEPH27fv797L1933969J2XWivnZWXpftCoVTutZmwBJXKUmg2bvOhC+Ybej4lLG"
    "NIbSq+RHu32x59Ai+eN339x9+PDd3YdvkSR9992H3lbtkvvdDQRf5Tw78pQxQ1PlnhYbYzDRPPYZ+zDKs59VNGArNvfaC+Za4dffA0XhubHAbYo2"
    "tHUjK1TCtVz18RzIQdFhZSnakSpybq3FBdgFTydbw00dPRvLZNLSpxTW3qDaDmHohaxlTPTylnnXcRBbPbxcd2hyw1UPYEpWQN6091xMRLGOF9qO"
    "SIE3LRxJPAmd//0AgXQE9xYCNqY24Sj7TH1ksuTB07It3+7kUVG9riHbmZQOnciQX2VmuQwmELMGqabYINJfChC3LB0qzTSfnQS1fQSPSvtlFeVM"
    "VErHLsocNGDdpRdTWLRd6wsTj1a9Va97yyknX29otIeBlcDOqbZMzKwybOTOps2zYrnSFfpRbtvLSUb+CyswmHlPjU0DzDZzu8aLRa4keUajKZum"
    "McG/oArp9LN52Xxa218OU/xyr713G17OGgBe2Hn31ZmuayTkL4ft1CpzXtXp3qbJ/lKHpX1LwwpraB9exS15KwTg3xw45CkUkRk0npfrzdvW3FLP"
    "9kYXpeyt7gaNYOS2FgIiZ+Ah2rdEDSPPfBlcosL75KhnQ0Hx4KapSsa+Dr9V0IbVzN5ps7PxDy5OkeMz4F7ikgCmaXVRJ4wpvge9pHlJZbpI0HNQ"
    "CrVask1RKV+QKzYBua9zKhaLCAgYcBiZwbamMeJ9W0e6QbcorhrvZS3BsVqPx5rtmNbHGgUXfTVOrtVtuCh5x609EDV4ICnFDreAmYSOwLmqroTy"
    "1G1foBo1yNHiK9glvw5+fQ2hSd/LHDAVvNXzcJctp2ShDGBcaKqiSY7Gv/JppVEsaHJjZFG4GiHUlCVXLYyNhFKqMzFBBZu2LdsgDxUSDKMkztZG"
    "XAH71ykITMy/pZdA+5smcjBCbS4ey31ltOZ2PAiX/Vz6vzdJDlLRSHWRBOUbCscb35STX52JQjooDbPTJoWqk9ja2NOoFNpspYECJySOWrLmPB05"
    "kVKBmfISJxN7GGOCMqVc4uJV6q7rmsFasmwipg5bQHSSUU/DHEZ/Bsl+PMbsvpz6mCy116I+7r9EVyohZO36RW4X7W/I9JW36i9CCJiRme3hcQat"
    "F0RqFFjFU3XIGlgcQNy2nY2rvXwbuagyw7C1wbNeOyQUjUFDeAqNxe6NTl2gI2U9LDSas1j7LTsVdrudQ4NIV0CojWneTFihTNMqIM2TSqtVpuXV"
    "5R6I1Woyo4FkM5QvKjgnSqxoZi+PHoIdg5KgWU5tGstmy0B6BsFr1ycUMsjJXqWzLUEJ7GqU/GCpqM1q0rchUJmZgmiDNEnnCw7+mgmyISlO7MlK"
    "1q5C2DmtouFcPBFjUaaUN5N+jSnpTBC0qhdUQclsGpF+ZZEUe5s3Q6PKP6cSbtoGSVU+2xvkFGRLT7nOoQ7bVmq7n0qUJkdcTx1DRDZZeCGpbAGZ"
    "zGYhsvzzlIKrhHSq0iyFnoOVrXMO+B/4grXvQmwWlVVa09GIbGPhsI5Ll940bsNiDjYFSqdt2D3SrLxvAyRW0asMJ+hGwtlssOG5SSp2JN0+o/vl"
    "PIPH4cCVnK2YYpMbWjbCKAIQNlO/izLTRYwki254f3t96O2y0koC9Bb/2+MJ4RWvxOvort1QNGJ11dkG92vEbRQqloidLzPOus73XXk8WnZMbHkK"
    "icXKQERjGN69s3OzaQKF2SPh9mFofBkFXKe75yKRkrcSG/mCaOn5BPBXCGyGXNKQ4PIX4rZcJ71Aoki7D0kW1t61VJjqfpXq9n5VgMql36jSrZbU"
    "vsIG3Bo3NEkFqFIdq1AnDGgABRFIID+mF7CdoWxKmU1zMZrRv6ZQoYMPTQuUjeNYGntii2svRFLYrlNy91f8/zJLoPjMvL1wd6Ga/SobyUXR7a2a"
    "Vgly0QJHwaZyedSJqs11OhAwr7CbCRJTjInyrMfPgBQ+yxe6yPTr6el0QkfZp0+ctXs6no5nFHzO4/nx84P8+NP9p98/4euXB4qLHPEa1mVPZxXs"
    "XyYbESzbcXx5mSEwOHMq8DS/zC8AYdwnCsb+9um3X3/77dNHzJv+9dNvH+VsPn385aefP376JL9+/fT7w/3Tw5nncXo8Pn1+Oj4+Pn3WOYYLGNVW"
    "f0rP4/kJY6YxVOf8cP/x4YSXsm1H3v4ol/X7/cOD6YagAjWNxzHf//LzL//286+//fJvv/zy+emzvEqu5fHjx88f7yVCkLDpdr+/uT10u931XhsM"
    "GkyrAam4393+7d9+/OGHH/741x9++NuPf/zLjz/+5S9/+fABtVyopey4oqZ08/56T02swwFQxVUDFxLjcHtAR/PN/pYjsG8Ou+vd1a5DbLDf76++"
    "//u//fvf/v73f/ubHP+PWp/HYb/9Fr993/Xvr+WDvnkvf+PncQzLt999B/XZm1uxe2ujhVzHeekxTmA6n+cXMvojjSs6ExYMmp1QZkPXK6vKYPwt"
    "siswJyGz/Rwzd1oGQNNO+/111Jc2L3I2T9s3ZVKL4whHM0Q6P2wi8yyB79kC2af8qr/CrVRB1U7sVH949+7QksXNwrpq2W+ac0LotdGZ0AKGe+OT"
    "EEI0CQ4FNIOBPUmOtbGAhgKDLXY7TFsYjs+Pj8+yLjznN0wKzTS5w28WrAcfWUletrEQZA6uhitU0lzzSrfF9DDamsAo1sDpn9MIAWC2snudI4VK"
    "LRC5F0j89P2Vci02zFSvPXbbQgvb8ojYmzwHx6+kTVuOjRHzm8KLadZSj63tikh6AI6Pn56fzpPGFS76WKwNieGJEzmUMZ9Vt0Y8rkoPcPiBiqOp"
    "g0z/BEWgBdCpao1jLiCLTWzvefSq5uTZHEoSvFYTlHu6vKoRpujiRlFGR0fopAq31FaBOvcV04H9wmq0Vp8aP5+Pi5YrOXSy7bYVK8N56t0MQ3cx"
    "iVfV7P0bHxHCGzbA1vK3r/lShDkdH3betpFV56ARThnJWcQla5PUa/9k0sMl4FgDqqZrcoHcTPHd5iFkq9zGwhCFpxx8eWvaFABDXsdy1NOx8c+F"
    "FbZphfNv00idmFVvUFgjKiMv+C1Pu/LLwwY1CF9EhS7HOqYCIFy4yiAxot8iWCYA4jhPXQfYybrcQc7FKcGLYbnEieKoxKl2HMl2NroRe4HAG40v"
    "Ly+O00zJM7fAVklusSS8FgpoO4Jlqtmz/0s2Zb8z/Gkq60CBUKiP5YoZOG2DZqxfetTqBY6xsOHg+5cNJsKLfCFtIIfMfmDFetomz6OOmaPCXYc1"
    "0Q/s5YZBNdNRUdIe/VcYAwYqA0fTsHshK4Mp9E3VfGi+xp4xrcfyaNvWZmZ56D00G2wxlElUF7pcKzXJuo6Moq95HBa53+jJmRIH8oWWvUDBRsWS"
    "I7liRllzCz9rYwvBkyplqjpYHN04sd6lAlfLJVhbpQlfYSfpLWM/V92mqrRXKNc18g1vAtytoGr6ClTLbvMK4cUL8U9WgYuoVtZW/iruxen1iVpF"
    "L0V9OmFDhKBMwQ28uqE+LUvZqUxNyw3btg6F/JZNkLYtOOgUT4SxKBqSkyUNoFqYxJk1oeb0pnZd9U80FdKZNRs5MPscxd6UjUR5tly7tcrAN66V"
    "BkKoxDUX0L3ZU73SikMwFJL954EznAC2gGKVO998ud/Cbyzdtje2EEoSZ2gBKew70xhTEl5mYypNeVOPtDGBasM3nRBBWSv2iWaNSwmZKbO3qbkM"
    "Wk3pA2GPONOWswtwvGmUGB88bTEUC5tdjWJh9RKfdMQvqpfPGJR51uhZIhgbvclg36L+dapnIvWFpggjeTCXxxbB/HI6zouZryP7JuUr57rto44f"
    "T6tAqPUBctgsq7PTU2ZbrnV0WmITKlQ9UYbxzFkzSQVXokqnH7755u797vr6en8gS9ONPeihwwGaq2L7Y2aTAvSAFBkho7dHEQjqkKcZwoe3EkhC"
    "qktJUyr5F76AonLdLUuyfmNEYTpeesnIXiXYjvSQhAQd8zZQ0r0KsNVh3dvyCYy3fHUsbVGKlo0KPahwXZkzIPEVBWRmeb5TC5XHNqqZ04ZD9LjV"
    "TiVnLRTMEytoVJZu1AYSHUBWZ9dBpoHzr9nIGWpBKF+WdGy/mlGprCEvgTomyvgSIW6KbjYU4XJz6ZjltzvOV7ZGY+vcV8aRdqOFOtCl6TDAJ9Rx"
    "Hv5CZbW04ofqRS8bxcq4ym3jXGkZ+4Jq6lY0MThTJrW2rlxIdOkrqtiw3iG8VuR+y7V4w1dyG7rUBa4bNiI8KgYtO6ShwpvWJNGmwYKiTqRI7MiI"
    "CzqYJY5QKSmXTSwpGhS5KNxjK/Xt8g/qWxeYYSMD6Bym7EvH9+UdwEawpMP0IjeEXc6Pe8U/yzVWiWXwWimjaKWWHHi282MSHsthEwspma3Kjs1S"
    "bFRHfad/txt2zdV+3xMl78Ljkc0mki+ezuencTyO6NKFvo+k0DPDrsq4DQyXtcNd+9sShB1lC56eTiBu3N//Lr9+/+1TEeTyypxTxWhWasAXJWm+"
    "1GvNJersZustdyXtUnmAxZk6uM78o9hiwNhu89Tw2xRDQTXQnj81fhK6DEAOvbnptc/7+v31zc3hsBv21/i6vc6HPWeYHXZQ/BEjKd6ARJc0UfVA"
    "zo/RVmvlCch9xTrMPZNK429219Rs2w3mxcYeGtdXO62nhTYM8qEHfApY+PhAb7FFshAYcG+v6pEdKB6oWwQACyjBN9q+01DCEkJEcv7fvr8lIjLA"
    "EarqEPDSAsFhVWMgOSpU1o3std2aqMBSIbrlBfqziPvHCSMBOXdBzXXDGZzreJSqZlp3Xhxd1NHqZnixLMXwTqrPmbnhtBN+lQPRP9Kmxp5cmQi1"
    "mf5MTbDgTIFZIU6/aebPFxUNBSYMseEtYJ/+YmYNmg2IwBpmMslqpp7KnW3NYwk8rGMQWqU2XyoIrKmLwkBpKxfrQdiVM9VpUrnQE5O7nMhO5n/T"
    "vCHk1AKx3/I2DdWoKYhxSNtmHYrWlLmzvBAT9kracKZ1cH/BwK24imXEUTs2lSFsJXzU3Eqj5+UUgIt4r6pranabSOcuoW0uSU6+FER328z6S+SK"
    "XMQLXNiKY1/ozFvh1tJLnUcGojiUGMUgHD/Pz8cZY6RlJyzz6WmM0xhNPFdrZ1lLS1l1Go1rOeGJ6kyNbaJa55+Fbc9BYK6VdfRnnHQM6IjXzOgk"
    "zapwdjlGgWpnmFtKI5kvqrFFiVc8yWhyb4HzYlQ4NqtWE1Btg5F80eTKkglnpfAgeYXq1P5G7MXNzW1YXs6j2BDJ/GGOgw5hlUiBLV6uDq9VYhvb"
    "ygIGwddelnyJ+Vh9B4zW7iCWySd2dcq+e+4xhUDCsYZS1T2z7o6NQlaWKn9A+7ZrtfclBN3vVQ3N+HZg/nfAI4POrub0gcKwtNkwoNd1NhVtd5Wp"
    "xXRzc4PiL9ofmO6DMJn9mmxvWd6tu6yP6D5i5xxsZ/PFoHetiqCPzlOuC31gJXUjAIdx5F/qk6l8TtUQ2E5QLqHpZq/oHAcliFQcMqS1jGLRzoaE"
    "Qk6gElqVqIHZus3MgcIVjYoruSW5VTy/1XWl5wCop9nSRfxF52Iu4nGMexB4+IIxAHMGT7EW4tJ2ldd7ZxgSSf9bVsE2t8a/JgVPXsFs66ZxOtp1"
    "nv0ywUyCuYRouNCNpqplEN8+jYZkOht5tPho9A3QWKpY6mW4ntcxhX6d6IXpnwSMGijvUDqt8Soxsx6kuegg26o++qqqUj1g+UiOLqdmglqSpPar"
    "qK3nLa3Cjq5COxv2VXbuC1IR/hVHLn19Ys5bwGczIfMLNNO0FTX4yhTLf9YT9pavUinOK+vK6r3p8qxfxumcEJjoADXM3RsXHfmROYiYGnpVoBR5"
    "a9Hx7iHwaIO/l3Z1uWu/zQqxqIqSW5WpuOWjmH/MW8DYgtnN8ZKCFStzvna1+xLuWDtTZSbXh1tb1XLeoG9rM5NTQWmO2sUb4AADJzKrDF1PUbhU"
    "JHU3aV+2ecU1tIHjC12jSgvUqriodHBqWFjbX1yarIm3MQgSyT0Ct+z3YoU7XRXK2W11iEZdkWpwQs3cGuMFsPeggXa40nMIZ3OwYOvDhTUqXSl8"
    "QyBP1nZ5riVyKM+slt6GA64N0RRSbdfIsigcNxd9iPmLBM6ytv2FkGsJ9cIXFu/FAYpHCl+JgjLjdb8pk6TSxbbFHyoEV1dmY/0RshSn02k8gXnN"
    "kT8RgK8CdOIlIgdXynt6zFpuOQyGZ7U4CJdDLeLspof7R/16eniU/yTN+/3h6UnyPVSrZ5TQksQ8Eluhd1r1mln9VCG5ZRpPT8inZo4Oiaryypke"
    "4/j7L//7r3/+05/+/Kc///TTT3/+5eP9/aePH3/99eNvH1F4f+iqYVUglc1mrnTY5DOac7DU5RI5QEOiIsiAjt9+8+133//xu2++ufvm2w/ffWib"
    "AQKYHz58c/cBOR6VzdEDSSykyx++/f6Hf/n+++//+K389u0f/vbDH//4w99+/AtK3X/98fvx/Pl0enr6fD4/n0AVYFcEpo+czmj3BDMlNMOeY0r3"
    "u11/dXXFAeaQmey8NmNBNdIRbC8qLBgBfj6f3NXt7d37a3SnQ3CWc9h7KjZImnf7jiG4zpLWzgXHGSKqEFmkJJv+/TUbuYdM8cjDAeOPtnWmUsja"
    "8DHKMmteafDUafVhU5cwcqfpZzev49miDoO7uZlgvM6u91WA8qKwqBxkHcS35kLZhlPVcnhtJ6gqfqvuU9oolZWrS8rizclEXtnexUkGwDuztucC"
    "q0yI1M/zo03X0NjTJhUnG9Q0z0/nUqxYVHlRvAqlPdhFc54QbL1M2jWGnprzKHvjDF7nGUxYlGr6dhrPj4/cMcd76hnfP0b0rowU71gwLCO1x4ff"
    "f/9ddtjzCDGXhwfAmxyCBdhFAf8l10HMsNSTeJuZN+x8fnmJKK0tVVwvqyAHdAZ3A0lSMN2Y6pDjedJhxOPTyc92xLw2Urm1kuVYBsjUCMuGTtGY"
    "S2oszgyQfjtAJowzw4Zdiyk7knTIYoaQB0ZrdtAqmmzwIu+S7NsXfys78u5mfzjc3kIV4cYPKvsyQDqaDWW+jDq3WZW+NqEAzZ1eXsaWCQFD/AXT"
    "dsRwgWewIgMKlmlbfP5yP0B18SUevlDldLUkn1dCdiyMfP3ZtLhX+gIuXbQ3mr+v8auWH3T45eXYNEQUIae0TXKzsSq5LguNulSdvJUQ2na7wbe7"
    "OTOPL1N6wNYZF51f49723OfKTTQCaCKSDy4w2WSOhV6vAbYRlmlrQE8VCydJQGotlStPQTnDrFHUW0JgtTTPaqxRGYlp7RG8CAELduQLfZYYaOsh"
    "M2mT7dGmon3QYROveeKWFlYpDdJzEJ6r3T/r1HFLm1SAz6qYyeyT77x5X5BUoHG6FAhPv2tl1e/Wy/SFCa6InNdSLYnFNvBn0ywI0hC7bNi0b7HW"
    "mgt5HX+87VEJgeMM0YTUoh6kA0B1zMIquxBBI3dF4xryU2rPMIw65o04aCTm54v5DyryQsl23u+4sGwFAAVtYhilGwOKXi8mKHuJk9lDYoOsqv+o"
    "XmJIm9IJBlQY5QJj93QaScvUxq2qMLnI6W7mHEGlieNJUS3La4KWweJsUf0nok6mDL0+WgVUNZVQP0SzKcum9BCT3a/UzFJs7G45NWjJIeuq4bro"
    "Bx9aMaWauHVBBYrU5WnBofWFG+IpzI/1My2lr6bHw4w5asOUKuOH3PDpMxYFxB2n2XS21GrpyMztpkUUxwhIH7cfWo5nfS3voSo99Fc6HBbXKE5B"
    "PiRpl43609aXLpmgs2K4KrQJGE6gVxpEwJ3kjBAdHrvkJlr4vBTGqzUzaAmE6D12iDg88CzPL4VBllDsFGcZpzER47IZIVYLhxdl3lZFQvKG+I5x"
    "aBhz6cYTo9EnH9OzuLVTKMqbFoNzAXP5x1I/8dka8MnRXyvuhgwlFUwAsevKRHVSyy4cCSavDtAOuiJD0Naiz5vsmWvBKx5fuxEXNjuauCejNnTz"
    "U5SNKmDb1MCXNstehwq07ReIJ76KR2gTn0kkQsVzo4yiSvOxTm7SeWAv84vEALJwOEJmS7rKFzqN6ggIorMRSy5ipDCY3khrMWgphMJAyAzOywyy"
    "aqoe0JrQMydyybmA251Kl8BiY+V8U8WgLrHhCozltE5R1tsh8dXkaF94y8Yj5fxNQ3E7r1du+MjRhcRGvQoet36DOdb6O8cUxCKlC0pirGGBbnOU"
    "6OM6NA4P1Q+91Uj8FlxcHxJE7HQ0rOS1IUaImtape2Rd55aTDqLl+Rfdh748ZrdFkxIkdd1GALUbkg5nsGnWBiQqYwWlKFm8w7AnTNkT2m58fyl5"
    "VsQWfB0EnFUXWw4OBqzyORDpaT9/7W834V6tU2/Z3ZCnJNsBew4DCps+DVc6sVBsFccvqT1HAa2ngPQWzSyDIVlGfFUwt3Evpi+TVwNJwTC/Mv0x"
    "s1EHIcmZzDbiXpdN4T1d1qktgEkubtr1OCnb1zgv+CqOkaa59vdmFasrkApmJkwRUsc93R3QyknLYtrcjeWDOVcFOK0pVelW8bnW1a3b0vSjErx+"
    "Vml0xwFotQVoo5fqe1VQIjuWzZaqA6r8nlSVcw0w9duejw0tg2NVicUMxTtq0wpnQi/JrBTClyG3q+iHjvnQnMFj3CxpawiHMY0K3EJtvNKrpQRY"
    "W7OPCtVD9AvWrR6VpilVoNyLT82Diqq6+ZKhOVWdhTI0liFHu6pf+Q23ytpTV7JwieJKUboKeZFPZsUj7QYkF8Yto1qqLbHs/+fr/UMjya400fvH"
    "TbgJkRAJkRAJmZAJmSCBBNJSgtJQBV3GtWyZ6WF7oP+wwQP7Hv5jdvE++i29Q3tpD+5Hv0d78Aw9xtP0NH7NPOMtmAYXTJktM2qsxmqsYlVYYiRG"
    "YiUmk8nEGUwGkwEZkBfy/vHOd86NyFR1z2R3qVRS/ogf957znXO+8x2xwNXVLEguVtoVAa1aNJbadV5G+W3mKUNrUlqzRalfhJdeJhkzYny3fNUs"
    "VgMnRat1YWcr0+EnbBbdnUxVTl7WBFsrXYpSuNdBEPckY+RK6RfJx7EgfLlKVdn9j+05WwwmhUAXDyOHOtdaLldGTUnTMdirmR9CvJYRX48ESi8V"
    "F+w92pwLBoOQdue5rKzEMCG3tdmN6wvRIIBKKPrCIE+NYfaFLnCx/ouil28q800+g5kQ/IU2Ppn4ZbhZh0CmLEe6ER1fjuXURTWsYloVHjFaNgH8"
    "kHzgoWADS+a42cysXwaoHPJSLRZmQYhA2A6KxmxV9/ZYpRpzP2KzzkJKmKLXrGacAhXGoSRGsV+7IUtlNi0seJMOpSOrLauGTWPXxLn86Wc8d5d+"
    "PTj8zfGvT38zGCwIvPGw38tf0zfHp6eHp9wZeMr5PNbFTYZJwvntGTrpBixLWmjrGu7srMdWRAOx2nn8L54EHztYqMlgeIkp3RnPJh4OZ1woBO+h"
    "We5zO/AiJJe8NgZ+Ko4n3JL7iGeSV2a3Ehf5e4gMQhUAqml1Lnw2M+AOce5FcZptqOnuQ0ywePyb//K//6evPPjaV+g/fPmdb3zja1/ZlLCXi49x"
    "6D0Ppuiw4gkqtWg4GaIxb/Dr3yALlAxw9uhxQ0IGY3t3Q1Ar6CnMHMRkCZlBysADpTOMEJVWuzr3f2J/8WCGbidk1dzN3X/TqX7la9/4/d/5na9B"
    "X/IrX/mdr+0zaUJkpZHY9zMrLVeQxGOJsA8o4pCsVMUkSVN2Hyo/kN23tu7v8lziXVZu/Mrvo0mnC29fr4pcI+vLzXgwQX1lPJodSCBjzCgLic48"
    "c61ajTHtgqdvrBjHZX6l6uFTOYSh5Pp7Hna9YGMomXSvpGmW6Y1oW0GZYGUuql8uvSCgIFyslOHtl7PP/hWJwzVhr2pp6Re3eFsvC0eYdf2soq9m"
    "NblmraYiqdKqeaklwKiXcrWrQXG3S9TYu4kfpofSNGqRNgas8nxXrNeBmiwmAyECibCtTCK4JUa+dhx2XVqklHCZeUZ0vcnzrTLLE8DRsQ5LNuBR"
    "iEhGCI8VAHgymBSTk/ECAdZeasyL8UKNGnEHN3EtEGH6RBmTSnwGRiA8tBFkXgt34k9Of0nu2XDOsV41XlPMQht4wEual1cVDKp6Yn3HQzmsZ3Er"
    "Q10UxIvJVWt934xluDe3Hnc6cTxrhh2E0/VuU1YtwFxVXUpbveg6iU4PM9l45Jis+YXd3OSxIzHqCFDnLSXfJDehCukkHLbh7rKwaA5H8OvVuHjO"
    "HMch3WzxkiJaoe9jPCIUWRIrmXzVXBW7qupfLce+tJI9yVz2rKqulZbrYZlZRWmNQue6Ecn/4sJWyzFSqhQFs/8aH+jlKlkpLrgoAYrUJ3zib7EW"
    "OK4CJnLaiI5m2dqGEdnN9QTuv7D3Swqc6GoMZoZzHzwEwWI0LC1zDvyRVLGzQvGBPrK+AI9wLXXlFcD5n8enMtobaHJmV5pePqlVbDtsnsmqI8Mr"
    "WXIMUKACjrcHzLy7fbNu9dPydE+1ri1jigVQ/dLi/0rAz650L0NWLOiWhRpRmmMdirqtdw36+a0fAymgAg6tLql8xRNBwJVQa+111Vv9BeWQjtVW"
    "VOvScRQOkukP1ZpAVVWo+tX4vffff/8H7//VX/30r//qx3/105++++927t29t7NF/+3Evddf//ffeve99z9878MPf/zjD996+62vv/71r371q7/7"
    "77/1xptvv/ejH3zrlbe++db3fvDhh+/++MP3f/TmWz/9+1/9z7/7u7/7zf/81a9+9ctf/o9f0pe//dvf/OaXv/rbv/3lr3/1h2/+1c/+5qcf0hu+"
    "/96Pf/Te++/94Ecf/uj9H/34Z3//v/7+7//+f/3yZz/7Hz/9m7/52c9+9rv37t6No85Wp7O1sbEVx6+80gqDIAjvfP31V16nX371d7/19ttvvvHW"
    "++9/+94rdLh3f/err3yP3uoH77773ns/+tGPfvCDH3zvvQ//+q/pKH7161/Tl5+9+c///M//9E//9Nvf/uNv/1Eev/3tb//hH//xH/5BOaeUrmqF"
    "b5y1eWa1DjR9b5xb0q8Cl6VZntH/Rhuz1PTMPMu11tlwrK0LojBw9FLNr6d7kVvr8ND0I7onGjeWni2fQx9Av8gtvZA+Ag+8H73OOZsvFN7IadPI"
    "XYBPUXQIKnM2SenJeGKwNPPcqcBNbZbb7GaItw41Aia8PR9FZl2xEhyfFH04f5bjn7vVYtX8bxPQ30tVkV85OjDLL1I40qVyucYucDoI6Ze6MjNB"
    "YLQ/I3pFoAM+3dUn0O9w8vQkfIJT/lc4GLtc0jVQRuNjiiN42V7SD43mk9D8UJo+nk/ETRwfYMZf6WMcOLM6UEEYFJdy7fToEjs5X2fk4qx+J1ed"
    "T4MO1Y3T2SxXWU5niFlrdA/4BXTUNh0mYytXkn6E3v9aLaBtpTUtA7rsmifO2SxNHI4Vawh3XMn1kDfhk5HfqbXTxq803ffiCU4WEt8TWolFHYve"
    "GzehPFq+sJrug5bXVXGR8zy3Tk5M4+iwkIqVZReZcuXtkYfz/wrxfiYOcFtDOq80G/KlpjdxrlrV80E6ntCKoE2g6Sl2WtFWVSJ6emDnc1p4Z1cp"
    "/1bpyPHKoSujc+dy/EOKpfS9xuaht69x3IuPtljyOY4j94dSoRfS+ToYqZz2YJ6kmU3HWs6XFkVQqdQ0TrzeiAj0R7QQ89yNp1gxvL1oK5gobjTb"
    "zUDz6fMlNqLup9YuvXPF5SQLKpexgs/QOEcKo/COAX2UoW2xXPqNo7F2sam1ktOs8MXFZsE+DMJb6w9P8UtYyR98SLH2jOF3K45IFz9ZwnhgkdC1"
    "CgL8nJ5Od5reji33UgeGjw0/N3yH+TRoheso1JLMlU9z/s154clfxadrv1X49QvHb7CEScnzlDaUpvuFpYlHtVKpVPNkPBzf3IzHll/tAo8w6VBp"
    "x4h9oS9BHZesNA1O1qOWw8wtmdH5nNap7EQ+JCPGSvM+pSMhkDefzUdXN+M8zbAwnDdg9CZWDykCHL+4SVKLfUdLHl46DmQ3YlnxxYPVxmcvyG6O"
    "JpNRkiWGd6JbM1TO3yPsEm8iLS4ovZHKU9gB2n/hdDKfz7mfbTS4hsAtWYk5gWyyvcMbhN7u4Oj49Ojp0/OTk+Ojs3Rmjdxw+TBa+gHvVr5CtNxx"
    "VZURk6bkrGidps+ePXv67Ml3/+Mff+e//PEf/R//6T/d0EUKoxjnSOsg3ur1Oj1yhPRSIw5iYIfDm+H4+vLUdRvtRqNW60Z03Dmslp252XRBF2c8"
    "mE3JbeXz3I5OsAutP1N/iH7tVjWhDNp6VR32u92NR48e7e3ff/Ta/Vdf/boZj8n7UHyUq3xMAUY6cd6g0wrJkecJtIkKOorza1zsf+FeFDsLvrC0"
    "jOk7bFvayrRbYHPwq8379/fvP9j/5hvf/tZbb73x1ltv36O93Wq1er2ot7XVaoWbXR012ADawGGdB3B7BJ/wlk5WnL+RMDJa16qynYz/ZMZDOuBl"
    "YtgUMTDC6+wcphMcYIcFJffF5RlvdVwmQl5xMIO14t2uyRins9MnT54+zfAB9C5k3Pi6zLyb4gPF5Q6wNMV4YMVa2HSrvH9mi55rYEZXLk+b44JV"
    "gkBcB3nzobEwpmqhrcmvkhurkjRJJqNpmkznMPMGC0JWHHaAJYc1HsFiswnCUpvN0ytxBcU9Kdwi2+Fcs4tip+FURL40DPgceNhyEtbbTZPpUEvs"
    "mLggyK+GYRS1gjAMg9wxhZ7OxlUDwyuA1i0FXvhtFPHWVAIFNF99wCMwYhrNhmZLJ/dOHCD+Iy8U8sHQkXHsTBAjohfRS43eiCnKY88+ndm8gvwM"
    "GRTeX2LU4E4YZJETBZDwxtHdhj5uZf602FhnA/gWQ+uSX4jbVcP+mJgAb9hqxRZXmvxXY4McBANS2qQB21+jwU2QY/B2l3EO53m9sXUriOKsx0Z+"
    "vehbboOvoOatHsAWV20CVMfHSX42tsNcaTGupupg9smPSizG5pZsBsMOsswVf0n8p+lbTpC/gSEZ3tyAmTCdUtTkFwcvAABScln4aJvLuzeiqBH6"
    "9q6oHugo4javag3NC0F2cX56dXV+fnx0dHh0dEzfXl0dn5wfnxwfHxwdTkZnF2dXZy9evLi4uL6+vLzEt/S4HA1G9L/1B1ZCPzoONlm4rMZbFyAd"
    "V3gX/F57yHT0+JNPnvDj8U9oc9Jfnzx7+unBZ5/+4hfPnj3WH3zwwUePHz959tlnn9PPDg4+e/b06Qcf//CjD46Ojw8P6WCPjp58enH14gywJceH"
    "0T3ipCJsMD0aykU62H37T7//7W+9+f13/vS7333ju29+553/+qd/+tabb7xBf956681vZsefvzg+vzh79vjoiIw6feDxycFnF2dnLw4fPz1IhqdH"
    "J0en4IOeDK/ocUwffnx8RI4V98DF7TiOoHHT6m/u9ZubPRj+jY12L4rbzU3lOJ1CWIv8tPE4L5yRZSEUqm177/7+7na32+/2t/rNRre7vbu/ifdr"
    "tbb7m+YnP/nk6ODZp58fn5x8/uzw07PTz549+fjJ48ePHcMzskswAzkQG0AqvlP5gH6hZ+QB6YLM0hwWn00n2zV8JQtuwkD+iZ+EIQAt3Y/x2Yuz"
    "s6vDZ784OlaL64kWerbJDVs4goeX1yenp0osszGyFfyarNbofSz5YAKL7W5NsTfBEs+yOHYFqqH3sXVGvYKcw8CGcSui6xfUEA/ELWND7GXapnEE"
    "PzF0tLeBV0Ij0Y2hTRyFbAAsByXO8dEAbgFzBe1Wp0PmhYI/Bu60jfISNbJ/US/FMPw7RDAWzi28s7HVbrvuZr8V19ioRngKBfeEYGEKHS5dUIAx"
    "xcBF3BWb46q8Pe9pOppmq2Ngm4AZVLUehY3AwWFpRop8PGxzDfsWuEYDQ+Jwlq1IFcEp8JqJ2BVr14nHhJJwr3OVzDlmoPWVpRQFUMxBPoaucjJO"
    "0nSckC0LyN+vmxDvRDzIp1v74vDw2cH56Une6pAVp+A4uD6/Gg+vjw7OQ8JzCWGWlDYY3coZAGtM1oOgAKAzoYIAZ81OHJ+CdTJ3g9GcHG46Ho0m"
    "w4Oho7hb9vzZ6fnZxcmzZzfZyeGzZweHB8/OE7pNMB0ZLxfaJlYTfEnHKQVwqgKDqjJayiOK0+zg8EQ16nEY1MiE0fKI6TisA3DGobBhp68U8yoT"
    "YlnEHTpUinmiyPjVrtcDqSLudaMxHfa4Xgu3wtbGVqfZ1ffv379z58GDh/fliOBnGHplhA7CRqOJtc6xHK3EarVWBQ7jZYQf1eu1WrXGYQI8rGvB"
    "4bR6cU9t9TaQGtmJyVEx4jFyIFjTccRYlt6kRbiRgGNvk7ZAq7XV1HQdqnqhUc5wnRYZi1aLPhdXi96dTlzrl10kboPySx3IXakvCdu1t8wwxXTV"
    "FsomNRxMbGi/UHSOPUFfgojOip0Lhbd5LikXRES0fMvw3HGGgP4Br2sZPbGvqwZFpyl2oY97eU8yfqCXh86HS4ovciBeOCjyLMpynkP78sOCgyh6"
    "asoRBuEzLB+gXflIOCACvikhYMUIbJxYZFRcGTysLoPESo6fGAXp1Xlmp7gH45TWag7gnDqJdC1bWPowOqwkpdBiMUdkkyNsUT5oo30kcQztBj47"
    "gvC2prNhlqdpYuH7NaBIhQEkXQ0LfAMzntFvEWXx8aVW4B1ZvGl6TQ7mYoSPHo2y8/Mpzju9BIgkdOMEJ+s5nt+KYmZl4Z7mMAQ4d0dbpNOS4M6t"
    "FoiR0A6Xiteg2ex1Nh0FimlognZor68TMjfwLXQhHCh8gGr4vGA7pqVcJwSvbTU0QRmPcmBCT2fQyIjdzem4bBBKHlWTWWLkXCMQ0u9HWxuxjlrb"
    "HVOjQMlkuESMwuCYKEwwvAC0RLN8qpyhQKotz2mpTqxhEGpC3kO8JEX9QgC1QaQLY6SDKj0zV18GIcs9QJ8QcmKKdlKFTwYuJTbIJ9D9zQVyw3oE"
    "rGDsaqqCkF/S6I4/1/HnEtagBZ0zv16xwyTbE+GWrK1x+qQIlihU8xpnCBTZU7gZWeNae2irOfRCAEpXGz+jMF3VaNMRvpnS2tPJGE7ZcMACMEGg"
    "M0XdSXYonRRt26qp0cEUqZpbuSRes4DKaKCepozN6LyqMHOF/hVdbhVoIzEIkATdAbVcLJcVLb6jyFRqvVgWZ4i8Cv+8SncWCyNJ8zKlSA4/nVTG"
    "Ca5qPkXoS8sxTzOOL+iOyY1FplFJ5CvoHRdloRnIcGIEidPN7QDbr68Vx2vGrwUE37QhCIMh4BDXsEoyruA0vKysAfIP1rLnk4RO0GrUYPN8voku"
    "APSasWsWkveoV1t9w/jWCL6t6Gqjzn1opkza6PnSzTLERRFSdKpDewdrja7LHAuXzzDAvoUR5K2s+EgkwEE0RtYQcTLFS8Em7gUdRBhWFAfTcHV1"
    "OOAU2P2YHCuheIKo5MaRU0w4lWeXfJKmWH3a/3drMwCOKJUXCWjNYE/5aJPzgjCDHBJWcacrFdrMqjIgUP75Z58/Pz0/Pz99QR9MUDPPkzyfzmaz"
    "6SxLswxXKJTVSzFPRadKLGTONDbHH4ltbjOxobrMdEhIhnwmllGtQuAwQI0XJmdO1v7hq48e9Vob9+/v7S7U+fHFi8+fPX3y+VBwQ0pHkl1cXKRX"
    "Z58/fQq2tOSO4J8NtpQtgnlJ95yfXI1pu8Q6vaRzSR3Ij6Ojw5PT6RyoMwDyc6024Q3sfQekmY4WN+fHFCE9Ozq9urgaX58OL1Ja2ZPFZIadWOO7"
    "utsOwmZkIorOw85ivrVX10miTOvB3vZeJwjicCtPk3EGbKsk45bzTufInBF93NLtqNPptaJGs9mPm3Y8XlqyFXG3399u0cE5nenNXovetNPr7O3u"
    "bWyQK4gCrF7Vuv/w7t177UevxmuJPS0ZLFdmEymq7+zceXD/zgZ7szylNXxxkdQbtVo2RDwb7+7u36H3o5ug9Mz620NvN0wIo6UpxHkJmXClo1Ft"
    "NFx/c7NDyxzpKbq5tf37D+7f33/42uv3w8UIHTkqw2YjvGpNa6NDa542aRSQqwKyBAyCKwXkpstXR96JjGgAB2NVq9Wq1PIkk3WMG4oSLOeZCRKx"
    "sIpWgvPIIkRRs9loxWFVr4XrpQcobUJICC7gDooiQOXMynJpUUYJ8UFkGOEslzBIPoHPNrolS9inpSRw5w+p+PwJvQOSYq240WgU+82xdwp8QgGh"
    "BC9NuE3BqL76otdrlRxX8yEvfckIpQb6Os4m5HiDIEMdRE7A+DBc6rm5Xd7Gfd4RyI7AMxd2DoMacJon4J+7RY5PyHKDhC4dZRUQDp0lYuQJ8xLW"
    "y4dksHOXziczbFdOF0oZidxjDkqTm7OBcX7JiPXhdChHgMMkQ/QAa6CyHOebAyogSKZPV7Yo9jix25y4VpK6L/y3ZmehyxQDMsFyYs6u3/HihG8b"
    "P37UUOBg68BWh01R3TTaLVpbLqjCz5EPyXRlvqg40GV9RYfTlAyH65xukfsY4t7gyCoGYV2Jb/mZXPLiAzeS63FrB+J8Mk0pAWkapTxJgOrivsku"
    "tvPpdMaJU0VRUBS1EFi7xWKxnLteCLfHJWS3nkBzvlTlfAnDOf92jpfcAjVLZGoDjt2nk8Gozgh/OroeXaspfeC8iZXN/sUtjbhm7wa56IZU5mzi"
    "zi9Pz/OibGH8Ipsjra1dnW52Mp5MpkEj5Bxo4Dj05vIXwza28bK8UXDFwkiG44QdvCKvMuWJGYhHkeJRurG5udkPUasK2adYCjfJZMStKPTF/TIz"
    "Vax7y3VeBsV8aS1FUYvKAiUbFEk4Y3p1M0wGBGAp6I6N7sP92vwyG+VTgj+QwnCc76NfRs02OamFc3SJRiMCO6yZTse9tGTicgQ7uLFZlkytntLq"
    "ntCTxvlSwdYRjktz7ICw2W63GU1arpIgdUiWIoeZdPwz/AEMt+HWjl9CAJB8Bkj0BlgzjWaY4wpqrjgp+VpZbX1dFFK1X4QIOGPyaXXxkWyRtFeL"
    "Y7ZDrdbod33tgSuUukpOcMFnr6QEpwmG1Mjp1TXXckyz36RT6raNzW8XLxlzGTZ/dCa1muFoJDD+R8avbr9s6bOruliehJRwhowgak1VlAm5OEvX"
    "UJsC/3PEGbCF4JxwoCV+vL3n9dpXbFY3UxWkww2DRa6/4mIECHLtymWwX5VkgJjvPPPf+6+8kFWOer+5XVnkWNP45+XsNXDQUiMWc+8ZM0Uil/6H"
    "wwnA3M75I1bXU6p/k3HGt4RMHkug0DabIzbi6NSqog63lu0oCndFEgy/IKCWJBXAPESpNk1yQbW07mgVDgbX9F/OCRqxr8ulVPsd+wI7XwDSTQnu"
    "LjyenE7x12Boy09kkyH2BtUBoDC8xsqvUAvwKZmcq9Fi6/LFNOPL4jiNl7Px55LNiEJcis/HGVd+2V904jiqN9uNisppGek2fckOnz07Ojo+H9ry"
    "9hcLX62xKvKTw8PDg6PzS2xXilaSMbteODJrh4QlKeimCJ7LEcjDqWYXb0TrqhXHnEk3uZ3rWnVGHgyrB7Ezkk7AlM1m8OyzA1QKDw6w1jebtIop"
    "3pPj4AVGy5+wPBnI2ZwufaYJv1I8hNp8bvFtyhkcKylavnC1thRlABLz46fPnjxJctNstglBtTpgsqj09ILsl8Wlza4uU19F1UUU4Bc+37+cU4e4"
    "wqFLgZ1X3BNyqBmijiAMcPaOq/8ZgZxaxU6TzG5vbvb6UAAeDVK3mFsptgdMpqht7m70Oq3ehuWglpMYhClzVauTrUDmSiFzYZjCQGcyfv78+ed0"
    "+rnq0UUNgt7GRtBttzpxAMIAZw80M0ycHZ5f+jsIemUCVh2bOexZejaM7tBsbG314pguLHhARbldkIfYGgOIYYsEVtAyOg4IORNsxm2V+jsns8JW"
    "yHlEDtg0uBcqjNswXUoqoYw0eINFIa1HPn14bQocCb5GJqjVa4wDKBLlNLXjSanKla7dMVjlEp4Wq0FGtoo3qIaSDjDFM/nYc3ZdHPCGkQ06LU32"
    "m9cswn76VYSEM93R0Nf0i1yHL1zpW6Qb/iEyRrDvoYtjgHch89BSNQHyeVENzVD0qwgcTIIxgBjL3FYkx04bF+n2HIggd1JRZOMulVumajndajGg"
    "rSw1P6HZjtkaWlVk/DiBpX2BF/92SwYzYWik7m4EYa4nswUPCeJyL+Fcy4bFfBHxvZQILQqNuoyKjIeKnDySxlwnqabC3iNdD3RbEHykGMIUKbeq"
    "CRaZFo893Yo64h3IS6lZoZF4A11yv/zLpTjMKJFBs7jwlhuObYZ2HAANRgk2owPP8LoIBBf9Egx21pVsIvmfQQ+Mb5aZhHuLuCcFpwijaNSLcxCl"
    "aC8hk0n3xQqvpirPYXQC/CbHbZjxwCUDZxnQEFys1+zwRlx0FbDHkhnPC/pYwGl2kyVcKTDAxfCOVtfZPcIgsmtllE/r/Oz52dnZyfHNzdWQLAD8"
    "FmekrBuP+SPsGGX7HCQIMqJD3sggLuXM86P3YW/i1vJhZM5yY+KdvQDFKZfkKRf26RxuLq4uXtCx5MObJCFrPLqeXF8OskAGkhkXcsjDhWUkTenY"
    "67R5Mvp2PL58cXE4JB90cnE2GI1HI8S/0/lkSE4GPeXWuzt4t4z3kS0YDEDO6Zx+jdYJvPD0/PLyfAA8QKBwqnj+1XS2nNMFDsQ2GD49ciYhZx3Z"
    "yJG56mhfIBTHKmw2DjZ9NgCkDsAkR/FKnWtM8Lm4l2jSCIQCQXFZQjh8PE6GV8Orq3He7nJ5hUxsFG/2d1HH3BTg2YgaDWwV0+nFva3Nvf/wza9/"
    "8zXkPGoZvB2yPzq9ScYZkC+bCAormRdkjfjz4thULahfXl5cERg/y5GYqcZh8+v729thUKOAOtIodFmGojDBGcB3ipQbEwHwNmSObXry+1/5t7/3"
    "ta997Rt/QI/f+71/+zu/97/95//6R3/03yCJ8wff+AZfc+Y3kMsbZT4vbpkdgctGy4UOz2Uc71gCQmgYV6MZA2DXierkqzY6vVYcbe/u7e3tboRx"
    "b3en1+v3+5udcKPXg2AOyECwbtUan18gqb7j588/++zzF8dnLz55/OTZk5/85NnR84sXz1+cnT0/PHw2a4R6hnyTFLfAcctRL+31KnxrXaNZ5exu"
    "Hm4gecJM/VZns9/f6G9ubu/t727u73VanY29B3d2tnbubG/v7W4/ePDw4YPdfp+Oqr9NT9rbzCXdCOvqlpZjMBxj2IqZ7hJEnQ4qlJ0wwl/0X8xt"
    "S3W4uM7O7vbG7v7+3jbO/cFDevcH9x/R4/727kar1Wo3oghUgwaFqWGr3+13Wu12v9fa2NnaimLb29rY2aFL1bvz2mt3d7f/3cP9+/foN1tbOzud"
    "1vYe/YLed5sem9ubffraonNstFo94QTV6IqgVB73Yn15fHxyfnN6cpxwAGGdKVLovJJQJnRSsuPmoIDL5xlXolvMGzY62uhSDNYj2ILfiPtHUSAU"
    "rwNfqBG0Gea00Lufnt9cYBXbVdJSfBSegYK/temUw00wBMnGTIFbR6Op8tReh+dIrlsv1WwBF2Npjw3ThL4w60jnudBPhRjK1fta3ThZ2nnUiHHn"
    "G4ppgCPUwcAcdUuCkzbXi+FYMrq1oMY1gU6L4GccxxpsObgqjoWlvyTcpUXc279/v06Rep6mNxfMzAroYnAa12oWJkfJl4tdTYJ/LbI2pkAnEiUy"
    "48pnet0iY7OzkKSrm85m/HO6MKlPStJ7AXbObEGoRvJPXoX7kgEiAlWlKGgnAK1kXhVZng4nSeLNbhfmBjzAELZIE3TACkD9zbaVoqDaLhZ4BxnK"
    "FndoBdC9DNBBE4Fr0aatG3BEE3AWNqAFFu9s9LZop/X7qP7Ty/qErcOIUxRBwBVwXTD2tfeBXK3SHgQYSeVV6S0Xi4Urmg4pFidz6wLcvwbKrHLW"
    "uWrUdE3X4wB3m5F2hGvOa4NWWyvm4rZOsao4GJDslvO8PVtAPPbnC+cz3DpXMq9HKiZSCEDYhkILol1hbSPz54wpKJUUg1j+Z+755YQBtKlRuE7x"
    "DTmYSoWRIs6VV49bKy6WlaayuLBGXKaXVbkCbLioVugT8kLMFytKGSOfXPn6j2cL0caNbpHByPDlC2Zzc7rM13idC+o1OREsfFBhA4lAddFZojk/"
    "QDGvD9xnEpsWGIn+jBPD21fNF56C5YQmbjK6pnQ7rTYFEUyt4utbxUUBo0upMhRn5hbTaTqTUIILaPyBOPgFgUk9G4wlVCnJqGCF0Xa4uhKkUO4y"
    "5rsAhglpP6gb3i34dSMOyswowhXar7XqcrnQDaRaELk26zqMONZhml23zzRkU5N0EJoHFEdSTtUVFOWjDu0cLfm+dp9dJcVUirOXqmghEBKb72dY"
    "Q7T8c1eUiWlhcQoUcV9UJEMpRqJjr7lKu8mVNqG6KOZ1x7GS/g0dG1dSVYWN5ySG1qs2Bk5IWB9TSLBjS5pSUQdGnqIscpW5Fid5UblXRshFaiE/"
    "k0y77zDyC7vijfitgqpbR9quzHpxBax8NvaERE1qdfmcmqGUXxTh/JLUa6Q/KU/4kkWaJCpkUzOa5IMRWEPkx+DQ3GgwrZHRpqfPl3RpJtPE8Sp2"
    "i3w4TLKb8c3VNWFiAlVgoNn05uDgYghvuLCcaojjTtzPxzcXN+bsc/oNoK+7OT4HLyCz1+cchzea5HZ0XhS+nUTVzidZfVRGtxkGRKTn2CGQjZPc"
    "n5TuJWWsbWrJKNRcYzrj6jUXX42YJwI8UUQGRyfDm5SJbHzPkN5iq2s29zvb20yfTFxoEPBZO+ebB3+zXNaaMe44eBeCj5mzBBseWY4P7772+r2e"
    "8wVfOvRmu9eNmVyF/q48inCIQYvgR5i7sLsZclDbanXA2eHwRHmUsaLor6XphPbGFDQy4vOGPNM1+s1azUnJB5thqRd6ruohmKz0kYHfRhahniYn"
    "ZekzyA/A/XKlH/XVdKaF9pWhfC9ld6n+eCtRrXlbbMHSd0uHVBb3b4OPoZdFC4s316CT3gyzjG0KJ10kbnL2dg1BGPgOKe2Um12ETOakh8o3Unnv"
    "LjyV4lEhn1ep6NU2Q34L55K6orHHeazDy8T6RI+0WGm/2KzN4MPw7XQyGif5dDQh70A4zrQ6en97k8Bvv71J5pvQxmKUAuHU6lVVocuVjpJM5UmK"
    "92+AIkGhZ1Yj76rV+PT89PJ8NJsmYoKQrdHZ2QXtiSzFkqMf59MJmMoWAWM6Hs5yXtt5UY7yeU7Fma0AVcHAhQ1UaBph2Gxt7vQ2dnuddhAU/QWj"
    "Ce1fgjZZFQEN3X5aEKgZc3yGE09yOlFycj6FmqZyqZmsvuC84JIWUM6sgUabtpfJJeXB5rax2VYN5GoohF9q7ydR07QlI4rvrgnoDJhEp3kjwKc4"
    "VL1bFFTywdr5gltOOBmpOT5X+VyKcU6yMwSqhRAh0WhgvBteksuv6grzTXxp1jG3x1lXdE/RlZ6Drcz1B0YJzK+RfikAFE69wu/xlpJ4yG+2AETB"
    "SqWCV9bBXyma2CplQqjIe9KfqsuFHMa0GLqU2Ww+y40U3QGEXpwdP30i7DBOTPGtcLyHmfmKjhs7vR4Pb2Z6lb9Z69RyvktDKNH0pVKla4TNJvGx"
    "gDTyoDNHrrlem83UnJBVAw1YjKrmc1pWkZaSAJ1OEJsYMACGMuPsfEyRUUs8pXKj6cxf1pzugco9g0MHUDa0VU621wHgOOlOgcH1DcpkXOCgd0hp"
    "z99YxHRptVHrZqMBuQAXBZEdb5BT6QjrL+HcD8KlEKFclgwotGl0o8BI9x9nW1Zt+pw74XIWIl78qFYPZDw41+2C5WSau6Dbpvit2TRNOiEKaxms"
    "mPFwjNdi+2foiEkJKhguTXCf5IIi9DEdf3Kd0D1IvYpDp9UiiE6xaTfktLnQTFhTpEFRb4u8Gl0zisL7m/0GyjzzOdqaQJrOU9xbOv58OQE0zhzT"
    "dFBdjCKKnmOh9oOuywYdrWdYsY0mhQRCycUj19KSUThum42T5PTzg+Ojo+Mj1BfOMyRm8Njd7dYbzU7fdDY2mBO6sdFpdzqdu5uKor+rm6vhzQ35"
    "Z7DNswA0ViN9GTGisZvrybQTUdRLJ93rRfHWBsLlHXoXpo1uEdTnphDUw2mpNQwYu4gSQxDN6E/sk3CushSyIVZqinWZe7AKgyInVatV8FNhT2vx"
    "4qoqdbwAVoN5S7LluZBngmLGjW8pF5aP9NxJAjyI8VevFYQq6m73WYmk225h9G1L09UBgwXBFkVcrZYOmbUu5tgn7Zk1aaV1w5a5fV1W2TKxLdJT"
    "Mh9NXGHsGMbTNZnNJimeW6F3m2NPe0aHgE/AKOYRWO0W80kCw4bDz/3LFwUg802Q3mmJxyqwZFlqY2hER1M0+0qMqwOs0lzp9U5bter/8bEYX7Zc"
    "oixVhkd0JATeg8CbNOMJnjjmSjUQ9QYmF+A+pZktQgpkMoDhA/qgBcrCgV5SsBwy2CZUGmCXwQoyiTAIyehA9gV3Tblwuw9YQI6yHdVkOTCDyxXI"
    "x8N8oYypVUYcNlvKHgWtRZM/y5mi3RR+hClrnlwVJVPE3coRHVgrxkUNGkFQth8qE50/f/Hi+ZBXYyKqHoqbcik2Y9/ERhshYxhIjZgzPfSpSDJS"
    "fEvvOa8uKQJpNFVrs9Np4SrnOh1PphTsDm1iyD67kNt4A8u903Y2k9bkLLWTsWWqKIpzeEMO2kteuW+nEky1RCYIFF9Cwfh8T8dGhzg9Y8Q/mRNi"
    "ZUCnEtr0SSBMWM/ao0+5uLo4VyWzRzu6pYPBNIVoXZ2CBny+aTebYKbXOYgzlrchqv9ayvjeUwUsxcnCsDWCxMiGaQImbZNzKG8iRycb9QLT2d/b"
    "3gzR1xX2+/3dftCLlG4SqqqnOdA1Dlo8KJNkfXNi4KmPQmxnKFSLRFWws7ET2OHFxRXocsD8Rkl6Q15QWfK2XuR5GUM5UDzsOKEF2oq4f5ZMFKHF"
    "NE0uXA218YWqyd5yBjONqiF6aXPxmkEopAI4HBM1OdNB67NOp9zc6UXV/r1XXrm7u7u/15AdZMn1tJvkdE2jalu9NhJtBFTjWhTH2katWrPZiHsb"
    "rdi+vr/x8LXXXnt4l32Ez6D5ciGnKYwqWMkWFSJp6yCvyeAHICfnJignOJ1uVKUs61eW6Ex0QJSyh31mn/vWojjka8Lgmg21WxRNuauIQ/lktu8g"
    "1qvMBn9X0V+shDnfZirbK/A6FGK4lsI1kF9atyLRlkbvFqVereWCBIO99GnuCzQ0f+a82JdVV0Jpa8rEkl2XCeBQgEw/hoJVgPWEB+98G6djEwcu"
    "g6eTADZNlOTjZCRXyndCm0LdIUd8R8BqsfTE1+GQzVjQqCkkKq3npZj1o5DcAffwFXm34jtT6AjAnFWU7yOuaN77AbaDtIHTdmN+niwEPpqFFOUZ"
    "mDITxXoOXEk2C7g/CI7N+tFMeFOk/AznyrBL4DABZFJOJIbgdTV9YUdVanWQjnHa+XROEVI+nc6UpT1JgAbvPUH+9Pz8/GQwmYzSzA1OLs8HnB20"
    "AUdZOKQgBGNIaHh6BXykC9IT4aTNgC2Rs8Mbiq5Y3oJhCMrESijkSxE80dzogZq446/WDqWpDcuwVjOM/FlZAVICTdqOAWNzDmoaDeRkCxmXgBta"
    "nERMRTBcFZEKuujIAEScrWKUD8+QchuJDmv1eq1doWNG/xjdmJDAj2noesN5fnYcddHtFykGJbeKzZ64v/piJB8nSWHsXLHEXM6JDVKILChU4d5m"
    "bNVlpVI1RTSuHZPa2fdA+sUnRujFrY3ewlLMwisjL/qCRUSHg2PyJWNpx0mTDD15BIlGIwnQlzJGGNgGcbsTEh87zGw0BIbLvUgBXe2US8FzN5ty"
    "m72GcgbSATlHAh4OqSKN6SP+IhCS5rLplJZhJtlOATXoFGG3mVnODi99kXixUMsluncUC1eAP1DKcc1m8yIFl8vbIwmNJHUofVSu6ICVDRiEriAm"
    "SuBIFjQTc7Nks9rqMH7i5dpsN8MQXIl2BzgrwLQYx/SFQBe5a24K5kaRXDG6RkYlCIKSR6bXEuAFmhRrYAN2s6ow8tAXKIQu4KQqcgGXfFLoaXG6"
    "7M8Jwq1eqIUW6Dl/joO+oGiEKlrXfQe/LnKMPiANjc/Eif3XukhMl6xI8HgZgPG7luaXScqcVqCjqNNuXPUPSBu8kWcFL3HWSgtZNAcVXHMnT9R+"
    "1saKkl4cTUUmIbLRY5PBmyCUHs91Ei9M5Ww5my3caDRNUWhLB9fjhNZ67oNUCqJyDtcdG1fsPZ56oZFJmUyu0DmdQYIxAV+A0NRNYpPEnh5dXw+u"
    "ry/nQIOpS6+w1GmpZtMsmwwoSr66Go7tkL4Ox2N6ibMstmVVKdBQtlYKjwMvB1ONjoeAHm137lRDzi4XBknI2x3PX9ICWCyXHFJQsCCkRzrkG07Y"
    "gX8m3AXLpa0aM5F0lTZzkCcpHTy6ME6Oj08uk5Pzo8PDo6enhzkFUN1OZ3OT0G9q06sEPZljiimPDp5cHj558vTxTz7+s49Pj+db2w9ee/Xhw/3N"
    "zf3d3e3N7cbu3quP7r/66MHeg0cP9gMcafrpz58+PXh2eHBw/vFPfvLRR48/eXJ4PZ3Zxc3jx598MqQLkgzoTA8O0UD9k48/Rtf2k7/8/pNLNzw4"
    "Ob08ePb06Gg4HA1Gg+sEoUA+yieTSdzGBuWR02mGnGZycXmUpE5MyyDLxjenV8k4oXA49TEkebUEvL9i+JC7zosUIVcYMwYzNnPk5AkPU1TZa0Vb"
    "nY3NrR0KtHd29+7v3Xn9m9969eGDB/sPHj567dUHD+t/+O677/0AOlRv0ePdt99+73tvv/nmm2+9+e5733vr3Xv1RrvbaHV64IWBVdwC64EcYa1W"
    "q7ragu5uwsw6LOzx1RgF3skomaL9dniZt7Y2ep24t7UBMZA2pBxbKFl3umG333Zz8ezoGg40u4Y6io0EZIFne+++/+Ffv/8jPN5/+1t/+Ma33/je"
    "29/78P33vvfmYDwcX19dXp7d2PTw4Nmzw+Ojg4Onz54d0PfktUAD4GYKCqTiCJ7Mebi+hDCO83JEQvLMRm4Fr1a71/gfkq+k825r9JPVdF34ihQy"
    "tosQhf5eOiZcgK4yy2a0zPJ5Nrs8jzeiThvl2Ua73aUwQh2fnJycnl5dvXhxdTo4PT22nz09OD769NOff3py8PyTp8+ePG0ZIbMwBWMVUbmipux/"
    "lAcBb1GErUOr6BaM0a9JV3yYdHrgPtCfTW68APyB8m/OxJfKgru8HBdyOXeZu5e6IzzYKrLo9VYnilpbey265Z2majRQZm71Wg4lB5hGchzcPmDn"
    "doHVDMYk7EyqHz569PDuvVfu3r371a9+9ZWH94Ju//5mu8uH1cUlidD4rCazJS3hCRmkLOd8o/Lc+nXIqyTEL4i8BYm/5O+pAgG7jCzJ0q2JB9mX"
    "bm7F3Oa+vSwu9vKjxPmO8wKrkpTXfFhVrRTzsASGeTxcUaUOEz4oW5WzULIXQTE0lK5iAuvKVoX1YyibbriOnoJju9VqRTpTJnURrAe3zYsrqpqS"
    "5S541Amnz5f/rE5h/H3ZfCXoVGhU+GK+LAZwNtLxqBo29GA0HY0QNVeFVM4BQZ6VBe46YcsGKrW5yBXoAvPAky2E/I4UOjoiuUh5/Oz46WGazcmm"
    "We21xBguWpem03RdFs3nsAQcoPIbRu2Hrz4IXZCbMKXYEO/M3ay1Gi1QWmLo4ZaOTK6hS7aX/0TFDQHpzkQv3fV1xSl/l3PTMO1Yddu0lTFZtVXL"
    "K74rNvBSKcyWoj1IhixXYXuPPElbaq3GOzlfmQq11I41GvVbYWx0Pr6+TNFpylxAgP9MhXGrvzowXSh/ubIMtSqzWkHboifmExBy6D7+c26tBWRt"
    "TftNUr3dGPoFmqguNTO1YJGCG8ogeRV8C4ZzX2izvbWXVo0opexQicaUK8mjX6JR4dZ+ZpnPoobDVEQ6yF3kXrVLs4oMSqycmlDWYzJOJ1SkLypn"
    "2AgqC/DG/KVDdS9tfEBYdOxhsUC3j+yenSvRV+O3sj4loSraCwG6UWJ9iz2T5stwn4xjmoWiPMZpXOGdIL0OVjN/h5FpXo5xXfduTbxChdwpHsYg"
    "Z9GxoZbLWT+/Z+V2jj/9/MVnn33+/EkmzUVolp+yeHU6TkXsFrcjqKo1/ta6OojceHafTtKWHJGiFJhDVFSUo+jSXKPl6fOzs3NcGJdpm4CybKS/"
    "3gWmpP0Cj+doEDJQNyH/QQczvsldOtTDC9b0GdmTk7Oz49MXZy/y28p0rrRRSvV32+12A53N9ZYNtW4UrXImEttFJisJ79y9s7NzZ+vhRq0BDhWm"
    "rNRYBCiWYetRwFSoeB29lnFLoW045xaR8fn14NKiF2Qyn0PNlfeblCJRQiL8d31+ejWLasHm1u7mTj8LKEJCxZeLf15ojOXxKBTr7HQioKk2FEJb"
    "IEduaIuZ5lxIsgEB8MV0MshuRRIlv0aLSKYB39VBnDYMFrSOVB4wXR1hN4eFPt0Oq7MQTWVnlxWxHJwEVyBk5ib4AgDwnlM2KTPtDMicGreMVsEC"
    "7Y6ILwLuVqPlFytmpQ9Uvkhyd02/HQwpZEVnR9XMFzBtgak3LVL2FqY5Ao9Uiyh7CG0sEKuNilv1qFG3NV1IC8q6NCWvogQDrJmGnEzO/f+5T6FA"
    "TL5UUTR88ggzaoUxV8tqveqDRYXCIveO3WrRWuecgIIbYWN5YcECU5DNDkPm8xvvKyNuDKiGteVcdTUF53OkGkXxAx9oajUlAj3GB6HSNshNUYHa"
    "vXeHLgvYEFXsYohTVdbo/GtRZQFchYO4ANOTm+yyNXZzKaB4q+NTWvVFsNAoyJEKt1J/aX5y7UdIdnDPUy7KUpkkb534cL71SLpyHmzBFU6+XXNR"
    "GKgABAGPLDPNsr6FD2NFEE7qZJ6v5FTqVNHktXRfish4+bLVtb5IjXb3zIoMHkaoO5So+R45aSRw+XzFTXGevGGKd7PJemz9kuCoUvORXFsnmk3S"
    "WYqPzxTEVZwwsBQrsNhJBic/xVtUah4GLheLJQKDGQ5W9E4lpWxFOchL7RHgQVfMgq7afDGfzXRldbovHxMrA4DzaVj9DaFxKllTWqp5kYRxgQ66"
    "ceDdv2IlEVFrQqAlPsUnHv+lzhD8aUTcpmp9qlcFjTbMKZ+HEQUBSaGDFjezlZo1ywWSu03tNSYKFIguB+ta2E1WUEndkGutgGFuEzJm9NNaAwJu"
    "qlpmUpxaxwnr3EI7TkbXQzqGgA16C4Ee4WImcHMY7DjbxdrGbNTcgr5dMlbieaC8W/Tq2mq9kkZaud88Qy/d1fVgwEX+vApNhmab4kvkf4xhfBwg"
    "p2F913qtql06Z9kqmy9yr4dr86llfv4YglIsjqXmuCxT9vW0p/KAU7qcDasI9bJox7cv7QE+apH7MKx9CIQCXgsaMukRebTMNE5fieUlqlkx1gsG"
    "yZU0XwL31jYeE8MWVlrDOZgEVwKuU3FVntsDZKlEvLvJ0JG9rV5fgxmxLJOkkmo1GuAjwNJHxw5aO1Gxuj4bC8dUVmUdVrMRKP1Sq1YR1fh6POgQ"
    "9E61GtTCYIBdCJERepdUcZ3AiroWG0YnIuSSgIuY62PdinKrdcE31LcyedXAr5EwMijbmQXq69JuhUN1UKEIii1WSEMu7JRL9fhnzRTsOIO8H2BP"
    "kdDrt13Oaj/drYil0Oo4LGMniNDD/Atn7is26vry+noyur7O+A7PZ6ltNNvtXtzrdXR+yTKFl9dHnzz5hB5PD3747OcHhwcHh7/4xdmnn51cPueB"
    "jSyTlKapuzgqwKZe13oU5hsZo9FoNJ3kXBHIMsV9QXgkNy+uCfYMhwSMzk9PTk/pBujkZsiSs4NhcJOMP/rogw8eP/n08LPPPv3Fs6dPn+ZAhIbV"
    "NPmR2+kCOyrP7FKXgQFXie18bhP1L0XjOmq3CGk1Gtv7dwhM1JqBe2Vn696rr7/64D5uAb0DMpueivfKq3fv3blzZ+fOvVe2dnZ68QZMXm/3zv17"
    "9+698kok8esqhtdlxzBvIf9rME+4eGFr3AKBJAU6PHtb/WaXTiBQm++8886f//f/9y/+4k///M//4v/7/l9+v5Mi75lNrwejCdJhKZBnqxVAftTr"
    "+GiOBZyFYJcGv3vO1GpUaquyUktUfgsCYBMvoXfgCJ4kg2u67nQ3GRC5sK25mZJ9BKKdVEoHbGLo/o1zJu0h4VqtViq65BSXou63QjAvEmDQaETf"
    "pHZyejrJssH5ybGCfnhKH7O5GVmpmTDjmBXWYco4SENCWt6ywUZDqpQ50rrqKhH1RqDekD5jfHU5GJlGwKG18kyxUjxiFQKZsN6olcQLWPFQuNxl"
    "/CK8nNDR9mxKfa6g53rWvpfuBiBXqwS2NlqvkaxX41m0vKYK6Zlmt4WwK9KSigOxitNWuiCdM9ALN7e1r2bx9Lqyriy3EwZIcQTHXNcghqQdt5nj"
    "9kKIMQq+vGWT2ztMkQwYW3bCmZYucwvkidof8uhZgvNeSG7WFT36gL6WICpsMzeYrHeSrmfV1qjX3HxNN+lacSc4d4TmMiSgfGv3kqR+AeUC7Xk9"
    "5OIhkqZ8vY5dT84lZHLSyVWSO5E4mc9Zbi61q5yU0rehqcj5i1tB5icwZe1NrkLUCU0rEjVwVidkQiqrDsghFqIwga6r4q7pL3g/rjI0m3XeHqDu"
    "G7OUyp5vW/Ysr2JJrYm1K98LVDSwKh2HWhgjJR0zRDYVLb5kGXobPS/xYq1eqX2XgF+tpQCFXlzh9AKtySgoB2mg40sVTHlOhpiKvqV/UThk7apY"
    "7KI8/qWZz7KTo+g8YLVLMAxYBDooO1a8YMa6vsY67VSEmbmQy+m9VQHOLZgcKVuHFmXU4mZn49RKpeC2WIUfDkPmdCrjdXI3YVotlz3AMLi5GRP8"
    "l6IrvWmWLB1LvsPqFYVAqeS5fDafs8j12qOgypU1w5wcLbpMuckX/2EiI+KB1JPW0vTmmt59vBKrZlGJ7OaccadhlVp0mCe5H1FR7pIkGbFqL+O2"
    "qrFp4rwSmZ1MR+maWOft5V/v9TZ24QDjBouycykiZGum7uzvbREWpoMN4/t7u53+ZqSrkKduN1iniYmLcUim36hapcqMHK0K6SflpShW5g8iDZYz"
    "TvR5BsS9bKKCWijyMSjpjQdD14qjgvBQmI9l3toK2l1YMd45yIWytEFvY6vjNURsahp7e/v3H7Q6zU6j18MUN85tmEa7vkp8rDaDV0oThn5g8pll"
    "ZKuOnh18cnDw9Mkn1suDo9jJ5LjpZeYW1kc7/jKST1wsl/PloqDv3cqKrhYwWKRpniZQiBAwYXNyPWjvrYXMnECr5DJDa14Ca8fMgJyLr6D05MVo"
    "S8gKGa74Y4kiDsJtXpBP5Q1QsOKc1PKllCch1pe6gBY4GK1WCNlIrEkIoIexhoBC4BBu5lxDtLPpTOl6oKvC4bG+tZXumrRBZMjNBLpUOteFRFrB"
    "v5RLkCs3BKn4mkIgs3/nzt2tjTt39jNChpeXk9HgzBntM8+eDMFKwFHc6XcMaKP0xVZYLxVDaJhFyU3Bm+To5zxgLEvVZMjaRdX9/b293d1dMt72"
    "dvllJSTlq53o5KwGOmNiEgAw1+ycVO15JZt6nZVwlgAqk8E4zcg2JJhkyJMBoBBMv/jjP/7ogx/+8IcffPzxBx99/NHjx3/y5OM/+eiDP/vgh3/y"
    "f/0//+0wyBzHKRF6AWzIvWDcmhdImqrZjTc6ptvvGS0NZqwyTX9aYSOCFI5WaN02tZxz0D6FExqfoL+5yedqTlGiWy6wmmaZ5SVA0VyaZwLSMckH"
    "TSs5ZzlytmtrImBOdft9iJ/0kaWj//qbW1u72zv0Xau1udnTaKdF67qU4sc3NzdXA/nReDy4jFaayIXbKRr6eNC59qJj3HGmi1ocPXuJ1z24d+/V"
    "R6++9soruyBoo6MUD2Z5P7p3L2cedu458b5F0RtAMiwR9yPXMSg2qNWqyM3WEABxbljNhiw4To+bmwtmhA+TZIgufE34PlVonOU1L5wSJwpRk4RM"
    "P72hruQZSBFglA9TtAPj2qlsMkdDr4kx0iqHEQclKkAjL6ExbvCNOZMeONPbilp1WvwRNDANNLYCUPKdmNyA1ZsQCdOSIJyvCsZNmadjUpoW0gp8"
    "CPOMMnJQacI5AaDGQKcY726S6fUILmyJvlejIwyRDKQjQ/YuCth0/9IcOCyFJVF2ngd+hCY2GcYAaDJMQJYYcNHqtAhExlGW285mPwwtPXth6hXO"
    "iFKo7EC/D1myjkXuMC297ljHD4TnVtwM46jTwUKDonToojAPZAY0tx+BAJCrRrvdaATQby6nohSuNM9laAVPQSDYiHJXrH1gCSNPYZzRo0zEjEHT"
    "C2s1JV1hTdD0IOYQKLEusCysAuCKPsvSS78EXngmzSqYXcvrK7fS69WFMmitAJflO8mvyr4wXlgmKPk/axjRrcCefimNVMyPKN7aFjLrPgNcKLDq"
    "9UQX5yUD/VLWd90KviSqNRoC+dsU8sNSlRC2pZbxB9o3BstF0VlaYaTG+cxcupnctGzczdViaaQ5iSNfIKg8kUtqRdLEWr2KEcvSmXZpfityEPYv"
    "iIxOF61Azqu7cHOfvAGbMgjc1L0uJA9PkCFMKyEZyWyXtHJ6nJ7gcZqNT28MfXIaRIZ2uq81E/Sbz8m6T8noo9acDgaj8Xh4Nb6eOTW5PD1JOYck"
    "yRlTN8yBHKP37wY0iiwZQ9rCD1iB/aLnxt3NRh9ONwyKOSxYp1XOqUq+JDs6fHF29uL54eHBwcHh8fHRFE/Lq9y5DdxjzDXZL7pNMrwC5ixstht1"
    "iigbOgo6m91W244m6Eeix2zmI3W3LDoQZSAMrgHLW/S7rT4Foh0y+2gWgRBE1Or0zHw241KsmU2mkwnribrJ6Px8YpPpPM0ikANzJj9ihoO1dVGA"
    "czy/TVJlHEdZfUP2N2GbqBCObjYbjWYXKhiNRkPwW6VuFgQLLrk30E4Go+tBVmAg0+5297fu7OGx/2B/b79i6b6dYl6moJY8j9C7swu9i919+mt/"
    "azOELiJy2jfDi1NaHugKWC4XbrksJNLwQohUkUWiG0SgOpvMCIKTP2cvmVznXBmxC/LJbcIEkK2lS5pCI+7qKk/H9H2WnR8cHF1OyPKeJ4MMYvuQ"
    "34FeT0Yo/UooblcJUMwmvUtXyRgc7KwXz58/Pz4kvKnOCYCE9WxgWZWGNVCtH0GXcRKLji5z7My4rwSDh7f7hvbU4PL8+vzy8iSTATi5JJjAp6yZ"
    "o+ssGyXnJ8cz7BeeQlwBSRRpcb6umciJkhXJuIkCoo+plXwk3exGI2TOfbUvbVF37wQyIJPFMQgT56C/pmOWUnDZGF4b6h+EtzT8YW4DlgCDZn/e"
    "6W1tbVBk2hZUhR2ZcQ8tGZiYJ3A434HEsvXNNlqs+t1+ixOsTBklqBdx5xVHgM6m0xkGMG9u727uIkWDmJLMKzADUpi2v3d3a5vgy3ZXSA0V/FdV"
    "1QoIJKxdAhfgO3AdZ51X2J1tTgVXdD2LRZ8QlXYp9+ZEVPWsiNT6WWDaFi3qdqUSa6TpRnnOwIx57VIUMtaLy3J2aS0+ZSOG9cLGr8ipgjTM5Byv"
    "7+EnCGvfDu/kpdqb68x30IAWrFfylascjTQIQPrd6WJgDwD1nC/HPBcWJjMnUaiE8Fq6UqIs3kkL0OPF7V0Oi/1pz6flHmT06PggtMrS9GKHjAx+"
    "cz57iEmJCoTGsmGaSea2VDRkwz5XQpgQx4d0jffvbi5TwFkIkexecUErQqKqeLVL/IX6DefqjPZlkIDACUS7giJsAssYcyLwAciuIH3TajGtOQrj"
    "FlIGGY9F5gowecKMUwSSR+Bm0sASSs+g1JJFdXptIBWMRThjAlKqZ452DYuGspfTHNTVhPXsSn1RkahkGDix4KFbgFto9wS6YNUUyR0T1ALuu4f6"
    "Z2B8U4xPHRoe7yfXjhNrrInCrKfA1/3putWk5r2QfCcLF7IEK8FYCrm2WlKpgdoefRASDrj1YIOEGgpHhgkfUhY2oE4hThpkPByM52NhkgVUCcgX"
    "jk8no0SExQuWk3OzUlqckEav0Q6EPYLVNUmv03QKKJHrTKbK0GGjJTPiViYlIhvSgxmautz7Jcq9tAmWzJlnXU/O/xHerdOrgqYYIPphbEyhuOu8"
    "6KX0rLG3y20VQw4MC1Rm3JgRFZVy/CNwceDHpPOBZCl63tGqlldnMp/LoHOEM6cKvUnACKpAJ4UItnLVlRAKF4utM14pn4GDa+IOU1TIUyG4DiZT"
    "v9ZxXeDtD3aUWs7nyvPkPa3Q+nYfphKzQlfmshDTRFyp1+K4Uw78Dh1ZtLGLAnMMkUZWxbM6pZ2B7ccuF71jsogwDCJa1UBb8bJiWMTapZrlGWoh"
    "mN/oPhxzmp+JYdUqhQ+Kh3sL7rTF1E+QmhpNITVBsoMnn0pVk3My2kkzP9bigm0JZtiEC0hLVyrVikJUADu4FK0zn2djAUkhzAudstAJlwTzGp3M"
    "3KI4AtuKoTO32gW8Qq9eIXv+eVAKzhaCRS/NZVVfomO4NmfBqyq6sqxQRi56TZhVktQYdnMr+75cSaS8lJguJR+hR4gxpjynT8PuITC1PE2VXUDo"
    "xuk4BXCtGQeFUwKEiRSRjVesWqFsBiTWFA4SyTuKeedz5cudDFec75Bh/pvx5MzFUs3XyqllQyjhSl4sKwSfSaGC7zRwBSbCOeZ7WI1GSFhT305f"
    "WeIazBe6WvctFJLfQzntZnh5nTjd7hr6p6ZLgOpJJ6xV+5uNWliz42GKkHkY5iCdJS65nCbDlN1X3mpt9O7stu7shXlKkVB6dXGWmITHEbDTxMAl"
    "p+M0SS6fHh5e3RDkjFtaXwCChO0ICiRj1C5AvUDH0XBIsUM2HmQykDEj11MPWcOXPnxIqOf80nbub+5CKnB7Pp0Mrkej61FuxwmGVN6MOo1KtVar"
    "RVF/dH15fnFydHrOPdrMIa7U643IEARC4zIuechBlUiziV5FEEStrTtbOxvodUcNvKJybrfHLeyAbBb1WjEdLm1tiuh1e3tz8/7Og/27MgPHR0RO"
    "82Cuja1WZ2ers7WBqhVm4fAiM6oTbbRaPejTmbjViWTxgbfPfADjNwwobqrZbMaRNHuLiDTFA9t79/fv3r334G6zUTeI8P0yAneBm3E5tqpB0wPk"
    "lSqfXc3PB+AONrKsXM1IRZsSSM9CR1n4UEX5Et8u5jzYkidWO9mgFA5Cx4SciBb2qsz1EXPplzabLMsUTytjQDlrCoRPkZsXjZPiISACoyqtCqEl"
    "mb0uoky+IdZrGQlkhwFjIRBWnhtNMzk1y5NK/MbhxuLUqTSfu0JAWjunb1GUgpRBCiJ5lw2SnIX2LTh+NZ4+NJtWkEIKJKdgCAXBBDsxuS4vir3a"
    "ybgZEXDhoQNKUxzZaGrJJFjJVgjeCyQNpRsNIeWht3JjRxc1au5b9NkMvdICkZqok64xyWLUaK00wka3W3D8ff7JFw/QtY5F2ShbqHiGjzKreffO"
    "zpcccFRVyaUokjW8abK576dnBrDXDmBdunJsV2HvjEwKl+nIESdVl3MOiWmNUFgVxqpQidBFZyszXbQrZ+isKZy5osZbJu8ZAZQZDIkOnDT8ejcS"
    "lIJRwhhlaFRza3Qnt97ljKip0YDQOx0SMqLp9U1CiPh6MLg+v6C4csAnaym8Hw7l7hnPmOF5vljQQsBA/JYzdBUmP2xXxiJ7bARZ1CRl655cnp+e"
    "Hh4eHh9fnZ/eXB2d46XajW+4Nc9P5cXglZADJTOD3IDNhtAoGSbCzwPfoFoxvjUWG//Fp08+efzJ448++eTp4fHh4dHpOM9GZ2cX43E+HgxSqYv4"
    "sTWe4buczeeL3sNXXnm48Wjv3lcfGgI2mGlLKwhyuMNR/wE9Xvv6H3z9zv379x8+3Lr/2v/5/Xe++3+/85133nnn3R/84L2/+MutrbAXERjmOa/9"
    "1x7u3GkFEEhhGUDNnCHHorAIMxZW5pbHTceTCNFsY22zPnWYtOeloeDNgn6XVWD77W63v9uNWibjzkstwzmxuOMIbUlBc4fsa4/M8YOvv/6fv/v2"
    "d975/nff+I+vPXz06qMH3Xhrc+/B/Yevvf7qw0ePKAjvQUS81+lA+bPTov8b9Vq1opZrRVrWyCKMmcsOkNAXrfF6jTO+Wj7I4+l0bYumqpyG4xu5"
    "S3IB6/QnHO1KS16RzRQV/0yGWRs/4VQV4aRk+/XaqJW8wGBlCtMUYs9eN6PQ6BZRO+u+OKigpGeKVVsgQBS2vcpnZU9+OZa+eIulb6kpsqzLZZrJ"
    "7DmRXCjtlM3tinGpVxMCvNzetJgYKGzHldKTXqlTlzO13Kq9QglZyLDBkL0yTmxeZEXlgCu6aFkFRVNWmnNrUxXWwCYYtlVYUadrhgVtespeZpPp"
    "dEJ/RFTd0wPpIGs1U2oD6mpF0w4Eaj49uTq7OD09v6rJ8FzLWhc8516ZIcwJYaEk7EgKRzPZRTjWNgwpih3ZPKQFzSPOlR+AKVRTqXGjSjxdICIP"
    "GHwggXZ+eT4aXA4GMwge5r4NDwno6dy4ZDQYJen0KiMAYKCDrz0b3il3q59Whi6wvo0KN/e/+R+++c1vvr7PwJlNHefRGkE9yE0hpVw2JRPQNCyl"
    "45LxYHRNpmkyX4u6PLrUPAcAWS6MUOK2x9iFjTCoU5CcLaVAS8dP23hrJ4pjI/NmuAbPzRhRGPGsALskvMX6vTtb25vZ1fBmjFkuqe/TKpQNyG1r"
    "g4nEaIyPpHr4LxBzRb83osNPLrOb0+ssB/DCWlwsTK1aq9YluWKqbo08W0x9dSs2iuMsIDmCmwnmhYlKQb6imOQcMeY8CxLnSuiLRczorC4Ho4yp"
    "SiuWOVeEnAi8aJEG0JzSmY7H83w6W7hsMh+eg6tuOHcj47fdPCOUs1hw+ZNTWXmeZHS9Oy3Mij/N+JYykdbdHg2I9HIQZgmHZDIKgtAI5j1WmIwz"
    "XyyVKShC5QXwrFHmYTCZM2C5XSfld+QVuVEGhTTk022aUrjcD4tZi8v5UrX7dKLNWAhlFVU1BQnNT69CA71hWjej46DXqweE6+ErojbaHXPocSSO"
    "txWopVXeAkvHLZnl1JUQEKeClFXR3r9iqPmtYLiDDB0KXmxGGAqLsoOvCGiZjCYLR/SLWUx6d7O7s7nZ29jZVEkySbkcntC+Hk0oLpmAIppOJ7OE"
    "DAHI0vRlOk9BgZmnWW2OgjT9P8tn+vnzFwfPDg4+//w5oY/L8XA85D7ry8vT559//qK+sYmacNRsN9uYDI0xbR0MiKa/2q2WAwNjxbfmusRczmQ+"
    "z5cEN06vTo6OT09Ojk/JWp2eDG9Ojg6fHeKO5rmMrsFoWMtkNGbl81w9/14+WWh7G1s7kNVGtYG+ffMPv/3Gm3/4xrffeevb3/nOd9/ozSbpBH3q"
    "g2vITl9dJTcXg/FwOhrfXF0OTgcWa6K+rNbCOu8ERfEGjF3Mpc1ROkEtZzoYUQiYzmfzBQTy5uCMXF4Pom1y85Ag3+j19u7v7e/u7u2ySvre7u7G"
    "NkW9Si6AXQrJxUpKX1Kl7pwM1AiVKTqsZIR7MpmOh6c3F0ambPCaq5ShRpkC0MZzjd1aB4h2X97foYOG4QyVktdSyBjFuDGiBZZzzBQuqxSC09Ke"
    "YiiqqQfaN3moaquN8aGACSLRy59YY9UGUw3U7b5CL43q6YJLzf2xsk1ZJikowymmpoFG5YUq5HC86izPw2CRLCQIoBWzTXaTAufLaymoYnmKh/eJ"
    "SVWoY6gVubtwv/TEkPNfZOeDoB2iUHo1vBiCk8u1FHpBMq+O5kG9LWlWJkOwtdQLHtph/EQkvBciezIhaqkhreyjLt8nUbY5FuoYcyeia35IJQ/w"
    "pYV0g9yXN+KaBTeh6Zel8ywZVclcSq4EVnFpMwhEWh1aWlt7u00m9RmeH0Xh5tKszX0u3LMfMeUvAG1jWSVg1IbZzEUsGcEa8JikgeRpRvsyqEE8"
    "qo0gcZ454Xmxhjvez/eXs5I82aYlg2hMs3MF3aMY+6ZWYbo11RqDI0mNyt2pTLLJMONyAZQpUXBm/A8iM0jFjWWj7omnQaR9jK1cte6nfgWiEES3"
    "KSS4U5W86voEUP+dKahEeWLDKqerq0xFwsx2OT36MLr/AbN1m+22KvQ5jYyAr9Vr7SaoS4QneMYrhMTpXTw7qWqKE3UFL8H3RK90oZfLCvQxRd+G"
    "FzI3Ti+5+8cE1m8WzYNhIObmCCh4HRmV6XxwTob3+YuLVC9480PFmOUfEJ0RwpmMBmTCV2x2HwvYFaW2HIeJEmCj3my1uhGYnRlKB2pAIeQF/ckb"
    "9BLogvBsLO45y9V0cpnlw8GAx86JsU3SbHxNdpCrApIQSligN2XBe6fUrVZkzSRkIPQZCGmzKcWKLp/Q2pnzKCzlNw9PuYBCY0r46fry0nf45eS2"
    "MJ3r+jqBIWXN3mqr0eAwC+1AmKy7uNU8pb2zXtHcTcSjPMJQd+CWtrc3akXLtNR7mKQzk6Iy7pCpgXBMzjtJ8tEoBa+qKFspFgeyrM4sOY/VSJ21"
    "kTbFTq8YVph3i/VOPyOUdMjk57f0xCS6saOhbxwT3jGP2MVUWBdaoCeZh+77K+jzo2xmXxpCZ11p/zj7BcUfPD1NeGy2WyAJCqcHEi2L4+g8mcwG"
    "+YSu9YhuU5LmptMyKouHY2RUolZAcIk1g1AThvXQISfZnSf+ap//KZil0upDz54XKvDLxUK0KVStWqVVUWtA4optnE+4cwnaLDGQ6hwDZCATOkx8"
    "aggLnvDKdGJ5bhuh7PGQa+oXV9lIrHBhi20p0uyKEb8hwf1slPoBaawK4JBT461H+CXI8jFy6EJsgGUMu/2Y1VYcC3bkUaTTwRC5k/Prm3R8c3l1"
    "OS2mVRrjOc8sHJVy6MfZl8nnn336/PnFxcXZxec///kvfv6Lz7JpJlUTO80JbVb1BNjn6PjkGBN1bg7OXtggajbHl9dAaqfno9mjVx/ev79/B3NH"
    "9u7ff/TwrgKFBJ0553TIyfj0/JNDZMvlkUEcS5cUJwliDcp/Qei1TaKw2YE6PXoKRFkA9R3kaFsRGu1arSZtroaO9nbv9HY27sa7u514o93Mj8/O"
    "Caadfvbi+ODy8PPD52d5Mp4WdgcmgiMzAFCm9+HmgMdzTlDx/Pzw6ATqKIc3dGbzSUZAbKKSy8H4JvATRTCEGuXPMZxu3KjV+93m/l672ZLkNouK"
    "YOA7JpOBFAeqMVecVDbMi1bRwvYaKXgJA4zT05zpDLgfgCcoKgqsOqzaKYVq1+m2QlqS7XajZtrNbpwFZmcfXejdIOp26ZLknCVWQYvcZy7Wii51"
    "wIKt0pmrcYA8QQYZTorcu5sbu/0upq50CZZu9TZ2NQVjQQUIRCUvrsYEvfb39/cePNh/uLO71dq4v7ETyHHiti3D0Kxm+ZVDUlVZwBILrL+M1L9G"
    "ry+rUtoU5WjeBtK3X0TeFfg1Fcg4Qim7Y/wos/W4L0LzVCWvwnCrceM2k21NYwcpcc9GMFItDThZWWXwx0gyKBO1crOcHB9DZIeOWbdKKknMZf0g"
    "ean7ct76JR0BVYo5lnhwVfwSyQh2kinU5YwQeiJ2I9w1L5nkJUQGlAv95FdeX7mvyvqUPZlkVeruFjMtbisaWF9wDri+bmeQvczmM5nXwCNduJkI"
    "DYY8tYGlaAmezDFj3E4GidWF3izfCbhKevBO1tcUgAxMpAphQJ+lLuUKJVx1yXgC5k8+5aCfpxYg8Z+PoeLANRjd3Ajq3E6Gbi8e7Sc6+p5dwtLA"
    "Jowt+cKxg/cg70Uu2EBWmvX4Mj+xYq0EyyNQbDab0SUOw3qFnwFl3OGLi+GNC7izlJt0oUKryd7f5AQzr14MP3mSi+StDhdLbRBBuyqC8Sq5jmUK"
    "jiycYA1c+3xz/8GDcNVJ52Vw/CqVXtjZeILL0melSybLeBERcBzisEGYrNsENVlDtgY050jSpIARHrfCqil2/ZLeBn+qZXhqiJGt5Na6+IrMT003"
    "coiLQIi/zuO6aOEHrU4cK7TZcucVkADbZS7tml6coThggqpp1AD1GOBoAiV1tqouGVDkClr7UiR4SoXUUttHmiHKYZBRowWJ/sBcI86k2GO45NoX"
    "irOVag2iymqqMcOrtdHZUJxCCKM23V3n+xu8GDRwCfgWCL10XEP2os3EI72SoVS3tDZUe9muBXwnArKYdTotxxMe6HACTs8ypgI7BcKEkfLU8Jqu"
    "1iPC5hbNtbAJFU+0wUB0Cg+gliiK+y/JKHEUpn2xR/K1JqLTR3KEfxjMs8k8zwqyl4I0meR7g5ACeSjsyidxcY2rhgDmvkIXcC0cSTBl5hib4afQ"
    "SRHMfMEWRnHTxyAEIZnmFBDYMDpoRmqt57ucKMBnGYjKDACiLdpt9MqU0ToMatrPlNZ+w+v1sTzlFNiyr8wIVBceqPA2dGlYJNzBNasar2OotRcz"
    "KrRhOTcpaT8gZrp7TBIrWjHK/o2XxCagZChrkTmUqLDx4JNqqROhy6bc0EcvTG90mP0qkb7oAipJ+ICbAJsxoceMITCyV4zL3erMS+WkYk945an5"
    "LEshWyFcZ2WHw9FktEDBKZsA9U2zLJ+JyqJllqkk4y0ZQr5BtmihhjBimmQ+fnES+5lbCsFOiBCOz4C7YpSVIAKtKhNkwFnMVKj/OCAWy82TEWhQ"
    "cazReaurvrWwTBHS4czm+RQjqgB/o+YIvUtZMYxcyHKSordyU1evbtbtgjWzaKmLlDBwHjs8W6MdonlQsd/KoqCKRWjAreD+PZhDil97xoFIFnDJ"
    "uFiFZDW0VaW0pw/FrKsZppHyJDuME+fb04T3D3ETCqep/cRyR2jOOJYSxs5bLjh9VLlN/9duooOKk0b8lVKcLsvA621efoQtxwWGPHC1xkx4ZX3V"
    "VXs7UdZ3vQnxKXWAPSXzTIzUhfRQ5D0QTK0LzOn1BnvvBAJP7OPkUVasQzXH8KnU0ytKbXjnD3+lDVWcmp9ks9bAwMJFvFnX5p6usfNvtbwXRTVu"
    "z1w9lbs9i0l2rhCwLXClDnQpU+f8HC/tJAzWK7O7Gp3j1Bf62aS+y3UHOa6gYETYdQZWeXxF/6gWSVolnfDG8fQ0zaNP2ChiFmjm73jg0/4vjSIv"
    "pRWFUIZ1tpjJhjWeIYFqxoQlVLN8nnMzsx/gjSfxXAikWXiYdRhCVhdTLXMQoniIhjZ6XVyv6GJfX6osIMfzklnwkbFE0I4oYENIFkemx/pZVnjW"
    "Mv1HhS3R+fECy2tkNGwFP7q9KOIWE1bXlP70eklRvICzxQQzCGSW5C1h+fpJdwVvolxHnkaSy6LOnBfmY+zKrC7flS0NBfYLS4LbQeWNjKitSwU2"
    "qrGQfM4+VoQgVy2KmLAdCr+CLlnN+ZrrfG7tlCBxuvSinWGDqYG1Wjab2LJsK1N0ZNN7PokdX51eHZ8eHtpqYOoNU6v1LY+lJ9Btx9lwfHV2MbQE"
    "bYcXaNvQqBSMx+PrNIUeeICsC91BDIdNEDuGzK3IU/AesoSQte+GAPnI+fxDMQUhp4jBqOl0NJ2wfB/qr2Y8zk4tfcYZ7wq2rDa1HLynhKl3NzDe"
    "mLvyrMPgWGavVFHmZTha72CaSH+bntduVCu0Typ21QrlGztXQypYJaLb6dY3t0e60YziOhk0r1NGNnt/b59bNx5Aen9KPtXV59PZdEQYKdegJICf"
    "EKGtLguh3GzDbcwwIQcQE4oNO31p5mM1CBmHbWSeJD96Gcpg7S7FwCM8oxX3m7sPHnQe7d7f799X+TDhmM7awHs302xu7XVsdp1mk+trJNovP/6T"
    "H/7Zn/zk8SePH//3jz/++PGTTxI/dQUOl1z3LJfpZGsPMWClK9Kmk+ej3A1p9eS0iCYDL3nPNZUl2NdLldPHoRNxMrm6urgZpjfh+fE5/fvi4vz0"
    "+Pjo8OgoYHZ0HdkRaM8SngRJx0/4ZRhoh2NeO0OUl9GsMjy9GV+enCKFeXF5fn5+M+YuuDxbLpZqgXBMqSc/+fijjz95+sEHn3z8+Ce/ODxC/BFs"
    "duLudp8uWzNms2FV5Fui//+6vie0kezctxZHcAQlKEEJSiCBBBJIYIMNbeiGNMSQhjS8XvSiF7PIgyyyuYvAC2TgDrw8bi4kcB+8QBYJ3LvIYhaz"
    "6MUsvHCgAx1wwA1usMEGGySQQAUqUIEKVKADOov3/b7vnJJ6yO3MTHfctlSqOuc735/fHxZmsGLwVzi4hlYH+qIH3fAK9EHpdjcJB13QlFrdbrvr"
    "75h4M2upcVlhCzbEtGaZXV8YpqRCI7qAYUMY1oHWi5r4Y6OBeULkpSj5nZgXijZNLE0gKPA1QSdqqk673WhAA5FlUaBL0kBdqIuSdwulQbC0phrY"
    "xP3jsZ5nAhjjyEifeJ3LHGmzKbWojphivlihkgPv0qFP/4kQpiQFVMnnBfD2ReGOZOc+F1BRqVFdOvSUnWcY7dDrpJk0YdmyyrI4Goe5jLZypbig"
    "v2i4CNTe++KwuJDGmKBJ74tCXomGmcmLrTcRKRmNFcxTNu0uuCFC50wY48igPHFd8mpGH3ULva16i0kBoUMllYENK80R7+heshwVci5JWnIWLeXv"
    "cf7T/Adu8wfS/g2Z7d9Dr9Xg9oassqSXy9V6gWvq0PEHoXAoD6ETLx0GTiz3B5QTXjvg9EMzgk3BdrQ5qFpMWJBPJ0mf5cqUbJukx9IbuPzp7e00"
    "g1yGhvPTycnZ6fjFm9evTjrd9qBPgaTfS6DJczI6ORodnQ6Px/1ht985/+aXv/r66199882//PKXv/zVb37/hz/8/v/8+9dff/3v//WXP//59394"
    "MkIq2AJvBgE5s4FKV56nrO7ZA+4qbie0u589f/78R0nnmEIe6OtwrKsHTfxVr3f0/Lgfwmmq22/Hbe5v0nac//k3v/vNb3/3u9/+3z/84et/ef/+"
    "u++/e//9xT8+49fd3dSwOIbxc1Mbsv69MYH3m3J4LG7F01ZIiwzKojY5GdFVJX1M0un3oE3BtgPudaSjeq3eZJ8rboiiMRq++ert29dvz8+/evfV"
    "V+/e/vj5sx/95CdfffU/37w6f/Xq9euY+/WU8y7BTEGfsgGFCErreSIM7EAc91r9brtP/7a7rUGj3ujCcIfeBdYsTWguhrTro2az0Qqh6NVua7oJ"
    "gYVVzLt3b9+8+elPfvKzX9Bhwv+MevIr4ihtlytOV1hnkGMYH+0l0ikVRwzLsnJmGUSekvkgnNs2/FQb2UBQYfoDRhpyHaac3kiFRlPOkCKoB1sZ"
    "Rki/HToIubAVtrShUDRGbtnS4lQOAi3Rgup2zdmLU3HigpwK3xpLmrmeaxTpgz6nAGqtV6jdj0Nt2Wo3JB1BooVOkMKFgJMR834UtUiJGVQodiC9"
    "/YNW6s6T2Gzlu8X6ifq/E5AIfmCuiu+s+bBVc83RH0rheoSUqDaqigJtD7OLqsD4MtVV/53EJA85OY2s5DWFlsA0DuvkfqW3qxxxDtJ/JWVFj2uT"
    "9FDg1E2EtY7hRLBcrTbBhopgrOowcEbbIuhOKzmUxjiMY+1yuVhs1hmlNQuKXNu10VAjN+G6DFLuKujNZsET7HReLpdBzL6sURgzGHl7dzdPZ0/3"
    "jxOci7QxC8Vtf1i0qLK4v6ETq9yAQEarKStYH4StCQ3UafGV+9nH66vrxWRJBfR98bh6nEw+fvvdx6sPULL/0KGkko4ZKqeDjMtdBEdbZnNI0lNl"
    "3k0STbsxDnWjo9gRBvxcLYLX2Es4bHsB0jgKVKAQtPAdLSgtKGxr6Zs0omaLtRNMiOGEaceqDuMXCgGAain8qTRJ1G6xK2HQOzkZDZLR6Kg1GIwG"
    "49NxP6FFOjw9Gw0YlhGOOgPcqEa04zcIORiFHM6ZleS8oSylD8iHCjUc01+Po2FbAxf58vz8/OWLV2/fjI8ogA16IU/0uRMNMQMklNEXmoXatXW0"
    "y2zdtNA7bQbmy7Pe/bHOe9HaA3UlV5AzlYxCTeScN+wPmIxKVyQXvoxOk9WjQua1V84jB4JNQa2q/H9A43cmz3u1ARXpKm9wQC/LzCstsHWH5aBI"
    "E2yZS7BclsoZE5Ye56LAL2OpH1dQ1VyDcIseWSkywBvvW4O7UBOXXsqZHuxyttyVdAg+fZIVG4RYBBQNmfNFWUGWls7U0NDe2m7mm1qdyzDAooSG"
    "oUrv5cx+XltWo7El186q8udyZn52NoNWD8cCjNItg2sp0lNK4Tw+lYbVbjq1Gar6IqtJHKkp7+x30PuovLgdzdceKihbvtuMsff5vw3djQ4pB45j"
    "95zgOAlisWpHombD+NYD7QMPkabPXnMqP5GqNPaDCqGt/pmmqrMXc2BW600Y6lHkpaIdMc6l6Vraok7HDkQSvEaDVkPNHgjjKSF8OvW7g5rfQbZr"
    "3IVu6Eqpyy3tKPAqe3Ih9Qh+barUcZWqRR7OLNDJavGr3c5L0ztBZ7qh6oB05/J/84UwhvBSZeeK/2EFyeKJqwvzQawP+XRCcsbH5Cm8oULUOn1R"
    "af3LpJbfjmoSlcLnBvDV9WpDheDG4L9rSCoEsD6V5hx3Mrcoec36+nE2ieZp+ninDfRlyjwwy3laFLkqyul0s1gA+YDjD7xbFkCzthnR7w1K1NO0"
    "ZK0IcB7oRFrndrcuWGjWHHYcqVby9GfswE4Hnk8AR8/g4sM8CoShPFsWYUoXY1iqCGi/MjTQAipDB5VSsADlh6ljNtFiMph27S3N9obikgT3W+6X"
    "1Wp1NhyTfUOpWxMKdEEt6re7fWkt0tHSG0Tx0bMTJGLwxkIzoHfy/KhRr7vyIGD7JRl9hdwCCAMnq89UWuyVZtRo92M4P3noXQWGEdp2zKbD3b5G"
    "zEgSStZjVuOGnqrQZoPOYMD+T3QdvdEANI1OJw5chebFUB0gf08C8mALZ9JhKs0Wa4VOa/a9KHXgAF53sZdJUWVeKPmToNpoNyhnM1oGzl60GuQF"
    "7MXi7AZtaT01t/TSJ+KZXenCBM4g3PjjxTjfQmFSOH0/9DIhvmcVtCEx2XU96OAz3HEf0qfpwx387O+n3FNiwzFauBj+oSBHGo3DktbPdDaB29P0"
    "aT55nM/p6GBYRa3mxFvu7xaL5WTxNJ1Oqb6fPxTKFYLA+RqGbnA7EnzzMEnYUIwSN5SDAkqiDZEUBQgI9M9ssX58zCY5/GthxsHoEgqnvfv7q6vr"
    "+/t7tpmaPN7PB6PeZhWMx4NOv0tv0R1SaIG27c3VzWRhirycT+kQKjtUCDDYQCexvf74eC/ophyCYfgkivHSlmGL+TGVGC9evnxx1uslTC0H/ZFB"
    "/B38HlO5BO9zSoWaQOrzp6R90u12o07vaHB2/IKy+85w2GofjWLKtDTP3VDwDKCn0UvalHjFlE/F7FTUplegImt0hJZDKUg45naUutPpUY1EWwzJ"
    "F71hnXth6Hn0u/1ut9XttU9Pj49Pnz0/PoO0TES3I4jn9LRAnCoDaJHQaQd/i1gAMzGVX8fPjs+cCmggHreoDDa73TbPV6uV3filxkJVxpUOB4NQ"
    "1tTgupKxTIvPtx/T4unx/l70TaCGks4fbx4fC9F8Ry6pNhjUM4aKD127pkBaSnsoRUfLMiSCtwuDkGVmUG48ct1FfTdzdlMFKd1kGcm5mkMrTSSv"
    "DAdO1iJg/3cw0crFcrUWtKIQzRAqok5bhAJgMdAWk3L5D5dnbKPKs0kK1c0mf/wNA05C2FmFGrU9770cyqaPi2Un6cWaqbORpgANVGB6t+a7KrbO"
    "lE4HjITE/0eITw2g4nMTdiM2n7ReQxFzWol2Cp2oeDjs2jzfOLQkClnF8u3KiEQlEh4q3HlTMttUQlWeh+zoSUUDLcUyP0gLcAyJrXyN47GqKW9m"
    "6vkSGhSTmvKJoCeVu/yjJrbyHC5NGQYgfwa++eKAOV9gGL20FYMENOOQ2QM3FJPjwrihVmjtQecHCH2BmWrd5IECwrFlZVlIqbnONMv+arFGqmC6"
    "/sjAcFsyI723YKIf3KkvtLuUOviZgwSs6srVgkO5FuUUt1jDwn4pNH6oIaYOnQ4PHEn2eRYlZgezmAMbWZ/41/yFuvl7TTHEN7T2UKPAXX7odFP5"
    "K8buVXoFh1yyfQxtHkpQKM3f7TYs2+FA3jzpsKUILZlK1xTNdDYsENqOkQ0CpiIiEwvWRWjA0MKkjNymRgQ1NEuyUhJRa0QeOiIZKs6BUO4bzyFw"
    "OGesDAwpIXswYgK+XDyczZqRqRbNSY5gYgHLGWuemXxesD58zt2osowjOgApILKybVHpbSmfE4faCURz4NV7amRdZJJwG7cBJEC3u+2OybBuwsV3"
    "Zme9pHKrJTGJwQJAfODK25ohyExAR9e6gUhU8A4KuRPs2vuSyW9Zk6Ii7dmgcmFi3u92s906hxVO4ej4EeugPUAjQEM2K91o2DrF4oJFNBxq2TiF"
    "NhwIsAvXSKXgbcJpyb4iYPmyvYo4VwC1ytxGsTJ3KW6mGNxZJ3wOza0cX7S6xw8HeAfFcqT8GLeURksCJQpP0GGNks64i6vQ9TodpBHngAyxVAf4"
    "/wIs5dLDYgX0H7LdeRiIMi24Qmxk4DeE9ZKZyYgqkrgXt7sboMs1G6fwL1qoOc9x65x87fyAlw4QxZ8Pt2AbNNj/eAtdu23gfU+EmkHfDl3Q2QJ1"
    "/9UNihHMnJDVmck8NbbIc1UGG8ptIETmUd2AtVmRwMK5udO6UW8uZ+uNdu64VmD8YNEgmtXDoBDVLZ4CAuNZWLECwxHH6qyhLk0nZHYsSHi0A8os"
    "Z04gfWcW1FvKsVktp2FS7bDTLZ3+6+Vyqe9mnF7NJqwdqazz3Ko5KWwEX/q1WZd0opfr9U55sz0WFjVMFosi8BB1WGgHbBJ+RwkeCKus5bkojttA"
    "yHkQxudRwSZQAudQbvDEVClRgRRRPQpaoZvb2Ji1MrAKtUf7Q2QHouhRZKkap1OekitOwzFdpLRjVeSLpY+T0uLVdQ+QwIM7wThxPOwPxaWVJyY4"
    "+bY1lnyHrn69Tq+4oe2xMfJzXGubQlHoMaLqLZNKOx6PezHweCHCDBoAsr3waZzMtql4FSCseCV0qY60SDNFjHoW4CGURaHqBs6jSFZU8yjRV0iS"
    "Eg4btCTgECLuuXGSQO8+AfSL3ZSArXJsTZDHrAn0gfS2qvRcFQvTgbi5q+sGFsMG7YqqP6vYAECAH2GAI7pI5zmkRepsExy5PrCoy9MHXq8c7VnK"
    "Z1oHfFvEGhkMAgUesRLvaQHKGEdj0KtUeOFGyqPd1rhCct8ps8KXlxQOlVRE1XFWKmcBJd2rQGDGDBZlDlyNcQZB2MIHq6NS8DdVh7V6WAtq241x"
    "sqF1JBhho9nghwyhFDYKGB0NEl1YKIaFwjijUBoOE6EWMIhR2RYg8r7FrZzIFf3EoGOzfJuVkGTuattohsgObaVr5nLg/jHK8UTpwFMhcJtCcC/L"
    "qGSuAbxFMesHrJfVMUFJ4yYYPcd6J3t6mKZRf6jEb8AqMRUMjcQzEGn2QEtZlJDN4lnADo37nZPh1LBJZKYDp8p2fHr64mXIMuqx4L53SlAsTglE"
    "qNRhs9k4lLjgX5Gcg1AFazQ0z97zimvs8IPST0NXKXYGLnXXpuBroaXHkpSOCcdUWMsqyVZ8RlUD1G3WqlYSW+HHZ51JhAR8ltHzaDlJPdksGHEO"
    "wZRqI5xeW5/j2SbGANb3DtAbZG0ETJalcNerDA1ZJDO+kucHydYFTmIWEqmUqkvXTut2FITbhXdT+YJ0ZYslUiAKd7bGjF/ulRRCpGRLa8RBztnD"
    "grNl7pvRO+s0XSFHwkiL7nY5l5khFQUmYBEbPtOL0vxAhMqhdTSqHo7kurZTDgiMJlijgYykan8zqC5IlW7HipsY0JQ1vkEqCbk7u53xFQ+DjQv0"
    "2ivzZsztF8jcnpfAUjobabntlOjUMrHDDXvKoPCcHFM4OTsuuZK4cAhR5EFWN6y9uvoIsffLy8uLDx8+flw8Xl1fXz/c8Vh1cnNze/NI/35/+be/"
    "X1x8//3N0/3t3R3/7d3jw93D/dPlJXyaL/764cN33333/vqKXZLoIMpEZtuuAxtU8FeWkM3v8QP3t7c315eXHy7obTPwcudpvmJSzWqxBIiddaOj"
    "RNAt+fXnTzcfr25u6df10zx9mtCb02Vc39BvELV+Km6+v4BFD13Ft9+9f3/x/tK61E70sUKp6JwxCe90ihaL1er1q9ev3/7i1+/e/fznZ2fHx60C"
    "r0y34Pr2cZLP59MUZoqf7m4md3dP8/zj5cXNzTUEVi4/ogFTmtnj4+NsOfn4cTrNTTwITzb0hdsBBjqDBIYkMUDNAG/EBauqZGlKhT68rr9/+Dx9"
    "uMuyj5PH+3u678Xy5vb+Zl7k4fh4gATubDwcH5+9OH6ppzezi+/ef/j73z7//R/0Of/0X5eX7/9yefXpbzfTR7on6byIOr2TZ6Oz8+fPnj07Oho9"
    "exGHMBzudMDqGcSno04Utvut4+GwTakQK6Ak4263z2dqmIxGvQSj+DhlMjCOaFs8zhbLxXJZrBSrLNpOHCeMImJKDraVFuvNvHCDdhU2u8N2exjE"
    "iP7otYDsAEEJrWjBbcD7D1EaSS8RYaeYzlOBa5qszCggJUkTANeCaysKoHEUdRKNaUZJN3q5mk3uoYXBZ7cK1lg0gdq1uvUWRbm4rnQTs7mIspMt"
    "t6SRMRZrPpzpjEtiG+R0ncenxy9POiq2oZ9ryzRN2Qi9DPSjBnOous/TRal8i7bucpIAEJJCGjrWS2H79BzHncYKxgB+TUVAvi5zPaMLz2idL0LX"
    "qqQVEVHJ0YsUR2HgF8JgODw+Pj6io0o6yzqMHYq0DCIFwBMrzefcoLd0gk4f8Otx8oQ6sI7pd81bLgWNuggXwG+02NCVbnbbkA5W5P9x6DUgbFUK"
    "W+5iocuCOoIOydNTbqoN29BRoMSp3UVwSTPFspH0VMxiFfKVMC+P7VaWy1IIAVulG0169YYJIvamEdAnBYEIBSHGx4rLkyiORLwROzU3IAmCvIAL"
    "i0R1UoTA0jwejQadXm90pB01H2Y/lFHGaDDTslpvlpM1cqL1epGu4MrZaPFWt7Ll6TzNygLFKJu2cRbt5vxUzWmHXnWd72Yr5OFVaCuibRju9c3p"
    "ouNmxZiK2HqI1ryVnMp6Aqpu+UkWh2ntaWT8/TJSCERmRlRt+Iy3fDzhRegFUdCFPAqgF2ux/WbNgaTlpbT0CwRv0KixloXk3M76kQMfNygow4hh"
    "jelc1zyiWgnumWscLnLqmECo4NAuzwMiIEGvqywTauOuicJXXNuTJ5AS0SOnMpE9JKUboAA41Q5f76RXJVvVIrgUeq/VCmTuqGvcuBGvIbsttTRl"
    "rVyJcuqvnL0auykh5KEP0m0vrBt65QbrX1NaRVpt6FJzZMC8Gtf0o8tZKfRhmVJT7Igmk8UUDeQwhutTkc5MvnRPRkdxJ8zSWWFaiFfthgIRAYdP"
    "6nQ74cmDFnkPhTnoN3gjdKySuNXsRpzUOVpNAYdLloKBripVknkgaAnGAqNOhvkhRdEEwhnSTJjMsPPMCpYlW7MqF/NsuRbjUBEQxUzZMqOIRyuU"
    "8KcyFMZT1DKUZy/CRrPVbbXpVoUDdPhRcCnOHFuh7h+dsUEkZfgRfwoUpBCobvf7fdyViHs5YSdut1sCsVdxO+rCgjuwQD116YqbTdWHcGFdUx5b"
    "H487o07/eHg85pxnb/qAjpizAWF7h6jOTz90envMq0SnNMJTG/bbQZMusNvgpRI2ecDbRF5ERYTSXXrDpkcvciOOO2aCqNvVlJe6YoxQKfG5VA4r"
    "A1vdgHKZGkO0mWQUGBaLCRo1y6iZTHLMooKF88+FXCjbLTrQPpuEUFZtCU3FBY/DZERlqsJtb1HvrLDMvpOKgaORo8ruVbygsLspN+GOwiytSHaN"
    "3XA7cOvGcB6+UEl7B55dycZl+VY6eAVl3+WmKHfrVSn3g3WcraqQdWaTgYSY2xw6pniHHXwTKVKJrBxrcZv86XG5XRWbTROfgHVZVobRpJIgb7aN"
    "2i5gCINy/EmvL+xQ6E5P2wte8y01UM6usf0YLYnS2Mq2jspk5kev1+z1yZ8uCpzoai1YC3TS4VlcTUMXLQWzEIwDkdvYUbkecPqsDum88k41NKVh"
    "WgPt9oyNBQGjolC+Ucw80IzSFTs7BsYhh9l6sksr1tw94ryclpx2576DAGjlGP2GFToDL61Ah8tY+0ajVTXdbIR8dFhxqaLErNViOTGefYD4G8Ar"
    "wgL+BkdPKOrFEVrjkBV0wAfA62EfK8Nkrv+RIdXK4v7xEQ43aTq5ur69moFYLqpIxXqD9c12ckzNW6MHlfEKgldlzr3g+6vrzxeTPJvmxXzyWOTB"
    "voKb31Keu+ODd5YuZnOF7vYSTPe5sORidXX54ebq08PDLSi1NmdXRPpYNWggZndP0Kl9WlI+akT3NihpOU6fJvTeTo2eziBo84YNCvDNBn16Hcf9"
    "MK5DI3Zig+z6+gYiQw8PaTrLIHbL5qUtcaKgyE6hNi+CuEP5dEaFRprPUzThAV0LpkWuW8wZpHv8+uX52ds3r18nptkfJt12knD53R/2u8nxq5fn"
    "5y/PXr+iiqLbqFMASvqtaHGP0iul3VnPsOmy7vjsxVm7nbT6WlPSmZyenr9+8+rsJSXwp0eJCPRDksIUCljvAUJvYAb9YaTT3Dl8QEo8EY0irZoN"
    "dBVaPQqznfH4bATprTh6/ux0COvtqNttx622Go2OjmLAwIpURAIpWjhxTdoEJQtTcyu6yEruVji+rUmKUs/o+iENE0cV+nCzWtG5XG9oNe5GAWV3"
    "Zg+HByI52HGTuxVFFZdeyWDVFvBwrWnPI2XghZNDMm7JC/MHW7ZkCY2wRcdhyEiKEg1r7qAVEOswDt1KSR1sO7kjFlbcG2wbDJiBqaevbyPdFEp4"
    "NY6q3LQFTFYPvOC4tU6hJwFSVSBzB06ioqbE/sGScCnfMuAXqnGSE+4HXqqxc0bCPPhT+qDXoPdi1XvVOfedSlr52tFjtaOxaWZN1auRmhsRuyRU"
    "H5yn1kmS6+CAxuUsnb1HWq5iNOtrVLlwslcwLMFIel/a9Im+u4hi2pru2jTPDnaYWBfXk7QouEXPAC/Rj9tRcl0Gi83SxfnILhF6WckRDZ/Vhtdg"
    "GIqLAF6tXm/wlQIDV0jTTWCyrE3CAI5C7KmBbi5iqi42qqk8/4yi2TzLhOQpL4gW63q5nIHRv2ZtvYDyI24tupmDLUMW2oJIV1BMJ08PT0XYgZ8H"
    "by7cp7hDqV/UavX7x8dwqoLwRCfqD7sAjLYimLSNo3K5mM0WbKsgPTIQOTDvQzEkYgKcZUXI/3Aqxw27gswIBVyOwjA1SJKwqbkGhcutjhozumQq"
    "lemjUUCaUG4H+AWloVhylEB2BjEPq6FlgDbcRqBPivnwgLAGcbNWWt2KLMXw6fT6+jafLfiUpTr4dNxvd4fdsDkcH//4zcng6OTZ6YuTk6OTf/3j"
    "H//zP//0x//3xz/97pvf/sd/fPOrdDwe09efj3rHx50OxOjanZPnz589+9HJ0dHoxdnRyVCJkzkXB2zzynVT8xn9GkatZiNpN+i92sfjs7MXo2Qw"
    "GsHGyuqM7kDKzFYVBXOokIy7faqF8U+/26ObRZFrQBd70mPDlV989e7t27eAw789f/Py/NXpsNPrK7qL2Zp+mU2Z2zgJk2FnPEKavYEWmxhw14ej"
    "o9PjLi0nCvpAsCin2ltlSJS5r2fGMy+tJ+azZj8LaVIJbAV8ubU1mSBLWCtzHE1Yk7nABqCoAP6x0y8KtjuhclgtTT5u/tugaShfg2gP1mHODhiB"
    "rEpJIylR13Y5C1Yr9JLpmWKK6NI3HHwM7MgcJIQDDrwA6Tt2asv86xqDhGmzbdUOcudUanAXQmuvIVuN0zkBbo+bqtE4nPazdA23SiTqONsYzKk9"
    "ARc1vRFimkjERFLkYAQtSA7QBCTIa3Fw0FKT6U6n7qC91ZjfT3JQv3QCKhnoAmqAWaFECwGu0wysQvMG5bfhSh92CN6F1Sq2aHfKspT7mK23zJWJ"
    "KuqKvcK+2vlszxWw+sDzzDNAjePsan9k8BRazrKiLD1oQEzORDX9C7k8JHaQ8C1sJYzFxtjgX1eKviY44Lczsjx0wFxvf+O0Aa3jm0h57JEltZZY"
    "TTvBc3z6dS6tdm/iw9mT8pAZuFqted2oOjcj1HKyaZYbp8THY9aC+/Yh3IeiEHpAyKKenu6nuQheFlmK74E+UpaVt483N7eP1zcTrlQ097xlvLcp"
    "gYfhIV6Yguo5n9zdXX77lw+fPv3jCrLYH64+3tILlspbxGHs16at3Coho0kJ5+c7gPizzEgbQ4iQRjl9v/xphjCfr7Ppp4fbh7u7T58/F5L2q5qq"
    "VBxR68DbXFZD1G8lbTQmt3FTmC31zbpWenUthJ+QMsKfP+/FTGkPMUvjBjdrx0eI2IlIiiIzLeN+hIpIIaBz/yKdzqcFpSANtcRQJETIwI1bLNgQ"
    "lwlruFOhZjit0FyqdRhByULn+XQ6z0o6OdyiRluL9TwCE1PAst3+6YvjmMXCDHv0MuiL0dYyP8NqaM4e7q7TQI3pBEnCiBmkcp8Z9BjAlJU2zlb8"
    "I74A++u42Rb3RNgJhm78IXboqJUZtooSiKrvVpcPb9FXtAoap5s67dgmj3H3HIOawxkJ+BboKa33UpdW5phwlxFNDefT4Wi32glqWA3pxXIjaHU0"
    "D7WDSllTCe9zPQVcNgjOFKSbOqxMYJRXiKYfQS1crFiPzLumq2oKtHMCqTKPEllkHkiV3NQ0XJEZegvhHUYY08QuWDhdUAeRpeWxXq5l6q6ctibT"
    "jkurD/XplVdioBMsdCdHFEsEFeU3L6a/M+vJ47JB6YKPek5oX4V1WjN03atNs8ZSa4+PTgfAOAPYCtsfKieJLsAxtuc2+2NAGnzOVpopdtbuPU7Z"
    "uj7H/K3e4A+RQ+qKCQkl/CecgDBOiogSs3qzaXa6EYDnxtNnNP3p9GtqfUiuEhFXlRdwIqbkX5tcoCa8t4LQSP9QsY6Q3Wq7BnICnHdAdnmaqUOh"
    "0tu1VqIgL81c7220p1IZrvOrnqdrkR7IPNgDYtaXttpVA2ePoNM/sNxGk9sN1F1Er9tdxP4DgRBEsTHWwQ8Fq533pOsle/EB632y+cTcClCrppQ3"
    "bBLPGV1dmHLcPXOwp2WL6KCSubHbzcY6U3P0P00lr06xdbnkLi6rDFgbQz9LDJZ9P9roEn4fwWa2yLE7inXAr5Gvl5pylGWxbGkcEiUvq41qbBuA"
    "R8HZ1lBIpRMBJTIiTOhFxIyIt+B8L0UWErMQXeR5AGlUaWxzKczbeY3hKxqLrpfE48hVDmvjiE7axZIdhRG/oaxYofk4dIRho2T8t5h8MhpDiziu"
    "YCQh24L9F4nc5WA0iGUSwXLQmp9vQddC9QutynYrandxfkWqQyWD1tsGn1dGlKwi1Y8AuOFOLnSTLEhbweBI84DpQOgSQRGr5sXZ6AXw29AwRQko"
    "gDNEr6LTbjaZqMTwGsBOuEGAppSTTi2QvhoGmEfNiHUPqtxhTw2JDc8PWk11KLjiwFGHgjuSFR6SsgULoyLmW0JHSzgpLlNR1Ri9gsFC+zvY8vRC"
    "zAGNr1/tnlvv/hRxZy1s+OwMqjYH5lK8Vxu6oRo1w66s0oKLZY/wfxkYp1xoqYTw1/mSHSbLfPYIL8nprrSFKjfbQ21XqubAr8uuM3GBEWMbIMpk"
    "wsZfKVJcNcTew2ByTc94tZhNl0tKzcH1f5jOyqgfx12NWpT1bUIbdTq94ZB9IUdHYczajvbpwYjKYykweFrw8/vJw/0tKhNgnehiUxAbSlGHYWA3"
    "TIHBjqPNEKOZFKk6q77hH+Tli+ViPkX/7OHu4e4JedHFxUeMzotNAfjWejN7upum80x3z1+ev3x5evbyfNAO2ZE5jCDbD4T/q9JahzdjtGrU7cru"
    "kHFTJ477vd5gPDZZCrvbIjNOUCqw26Qbn//sZz/7xc/fvH796tU5/e/Nz968fvf23btfffOb33z99ddnVE2rn371k5c/OqP3Mg7pg3K+mH7+9PET"
    "9DrjRh3v2xvFUQf6B7En6tkWld+DTmcwoOKO/nd6ejQ4eXn+gj4KGAyvzs7OXtLbvsRwZtChz3V0cgKFbu0szhhRzYHR+c95a+S9C5difSJVoaLt"
    "nipj5IiUv6spTq/hABdEe9aVCb9giv1AxcttFE6OGnovKONNj61oGhRmW2KKpA8ckZkHvbPeCwmU7735QIVOFxQGfeKO8lgizWG0LPL57BFa7Wij"
    "GRZeLMB2Uunlt99+e3H5/ffvL+BWc31/n0yeKK+//XDx14frm9v7iw+Xf/zuwxX9+cPF9x+uLiiF39REaY8xtyxfO7m/n9xPFvPJbc5UWncEiXCr"
    "nB6uGRXyAAXU7I9XV+8vLi7h/3v5/cXFxToEhcGay4/XU4PpUmt6d8cWwVcfP15efvh0XSr3+fBYCrbckVbAarW2uy19RnSb8XFzSfrThwewNmxZ"
    "ZHQLMkEf0VvEcQ8lPHQ41/f4sLf0b5pn03ma25jpwDyZ6/e7yk4fW93j4bOzM6gjDE+TTqcb1AF7CCIJqgZaDjalgyY3uTdtd+DgPSYX6MxQRe3T"
    "syM6MZJk/fnz3c0tUCb0+WmfXj4xBA6ysfb0vBs2mnEOUlu+AM8om94tMtNJog7ckTUT38MQnasGg2dV1Gxi2G57g9HR+XiM7XF+/uLoqMDhxqPR"
    "iuvJwAa1Tx5AskPkdKBBWUx86TtHjleCohXpO16NnHDAmBW6i/iaBVhXeK5O0codOfaQUSogpkNrFifkHhZVg4IttywA6AFLuovopNkfYEaIDG6X"
    "eSNEV0jwp7FqbxbIJmNi7Vfk6600QJ33r0DJHP/SsHKmcA85Lm+DdLlk60n2/2CTp3Lldiqk8mCDSivNCaYIcXGykpJEWfuF/aDvNG03POorCiDr"
    "kA27iQYmvKj5UFvq29s1UKoMWd+W4lASFmkBg+zSVfwoIgqxkjK++cCjKaQvoYj+b2uQtYPUgVKdTuQaLahgvFgbCimBAzOikE0QAzh9RPSu8bBr"
    "WaAzqLoinOdT0YjhSUgHEjRgIP3Ha15TrblHHPCydw6jNqi+aNZGeacN8WUQZW6s6ygQNQ/uLdV8g9xJn2CNcbNeleJiFEBYtBJmYhZ6EndK6z16"
    "8eHqaGr3lA/mInyJF6LzBXTXKTwFBC0mUZyK+WxVMnM2T5d5ahzYzgSsZJr0RazeOiYya9ZpxyozgfKqbZVka5UQVRzKQv6yJgYU7PELRSLMFo3X"
    "Q6Srbii1KYpiVXpuRCGMxZA5rfB7zMX2yDWGWM+RwarlZrVcc/0bOBNqqJrQi0cxHaAomAqg1cIOna4hqnY0ypqhggJ0iCI3CONWuxsHi7t7hoNr"
    "KGsoMBmTHtKEDiUEBXqNUNKJ4IHIWhtBr9Pqa6bAK+unOsbZQHklfRY95rybnkKRlqJYD0qGpZuNHnwk9oIRi/Jt5Wlq9s5Czi79UCxQkM14DUOI"
    "yG5WEFjK5qJJoloNVeZZu8eq5OVexRiti5j2VCHuO3nJtvSNho4byzmF//nt9ccgz+f3t5P5fA6oDyp13P0sY1UyBXRjvrx9vFeMaIp6aG0zSMwE"
    "0fpxzn7udi8QzS0x3ln4pnQ+T/mZlEtjlx1A62DCHkRZxuQAnnowRaLcZBmgiXPgyzGiV076Q/NDxpOF6ko5nU5w3XM6Kspy8Tinzd7qdqPekD06"
    "YuX8gcX0WtgnusFK33wys7mtDgHFlPNZRQJl0U5EQUiLcJ4fQNMWrSuzwepDRwy9nliJ+5bxPV1P1g8OJAa4Z0SLbgQfczzyrWFNYn4gqDLZbYb+"
    "YdlyKNRuIYMAT7yirHTYlNKeJKHkxspsW55QuV7nBYz0YhBPT549e5ZIT97VB9xD4cyFcXxiiF3jxpZdTVY1tGtNPQKEWPr2LDVoI4bru3IevaVi"
    "BdcZjbYLxd8JpLSE2GQAEKm0H8XkL6hEWvhWGlb0ALMITyXHOIgeAQSrxFumzkEBSWqtbnI8d+lC84SnQG7I/WeIqJYCrbLsOeqkqmDImGbOIl1x"
    "uxqHjfDImIfCQmoxZ4F7lQezZjnH1XK13olNQhSB4AksF6/hJWhIBYCJBe2XEgrVULmQVcQzPkZrFHxThbqhnZuD1YJj9MQ+6Y1EQpfO+SGIDLDz"
    "3tQeGiYwGDHLAtyiN4jYxFN7sq7w5wM2O5ESKdAR+Pqhl03mHoS05Cj9A8sqYDwn+gpZ6dXb68EGPIg6e6SWhoVX6tCYhUoSawzGZxjLY9CI0172"
    "d2H27gxYwJSxG9wXhsQ6uR8nlfqlsg+7kMtOMehN0O5L3PnNRhi8lAoI8iTQvu+oWMQHIkgnivCkUjHVks9iL6rh4TUAikSNEUwPwVsSVKlAwmxR"
    "SKsLuzUFkUog6toTYDZrxwsAODO/ybQDEyo2pcGq4G6F2rD8lMwLrFv29HfzohQ2nhh5eV5PJb16cBPK0plOoaGsxY1KFI2tXc4t1zbgvrHAKy3e"
    "nCdfKp1mDFYKgr0pC5Z1Ps/d4NgRoWXbbeXxlgx5Cb0AM0z3AhMpJxdCp2ADwlbKE2b5MyRgrMNTZDCMw3YAcVnN9T/PILjZHrDuFDpptFyOj+j5"
    "I7kHfz4MgkMpZsGJauUflUoSX1Qi8ug4rL5dt/vtdsTpkgBimRIlEHdKOY46CKDWK5eEaJeA0WjZTYAKgyBqOGJTlW53IjaCsNxTKysSb1EKUtIR"
    "JGt74VPLJaODc3JWvI4buK0YZgTKQeM47LghG7i0rKHDeW0pmMYDH02hiBr7JR0aqR0mbBCCUA69GqyXaybcqEIqbeG4uAra1CCKUnr9XyTrTFOx"
    "Qen8VF1r/7D4xsLKjd1bbFddWelo0n7dbnc7X0nLxaYPTzm7aZtsaVl1f48oZQ9gwMqCUrAPdOnlwwNmjMydhDB5UKkq+bC/Z7VQwZ19Ia1E4dwN"
    "WUTGV8nMF7vBGI9KY2Hh+9QK3MBDZdgmWYgqcq/KrfJmdoq1KlQhBmclrc0kFu8OZN0JijXaCfPSRoz9s3vJFeQx8hVOa0NhonvMo46Y2IehbMST"
    "KdobydFJyTUgnVJJJy/zRR5WbB7K3IUgJjTecN2JKXRSwhGxcruO1XzO5lfYpzwDpNSu1zEwrIHFXoaiKEmi2EhPNmRoRWjSMk+LgA2KRbUFHyCj"
    "J7WmMLndbAK21AIUiG4exTuIfOTGTdtKVM/0lXWBcM+kZwqYTfhXRa04tsh04zg+7nS7dZ4fq3JONXhGP2KaAdDivPUlnbCRKEwbFllgOXk+cBjl"
    "UVa2SRzdLR88qNw7w3F/CN1TI9RceuknKOcEmop8ZsQkHYxhQRzoDUeD5GQwOBFWgnJqj7xphHsaAyeyKVm9eZVP//q3v159/vD3y0dgO2d5xhld"
    "aWW8jw9c5OV6MSuLye2iyzpozbiRJN1u3G4nw7g3SPqd3nFv0IoAGTcvf3r+4vz8/NWPf/Tqzbv/8eZNlxnQLNwBrba8sK9fvHj16tXL4xdnp12Y"
    "tiiGlDJzoqSzhtJtyX/zx5yBMxQ1e69fv/tf//a/f/2vv/7qq1/8+t/+9Kefv3r96nxQsiIrUN90j3qDXkxPNx6Mxy/PxqdnAfvtxL2YidSQX0U7"
    "FJo7UYuFg4sGdDXoBi0nZW2HDaQen2YT3rq4Y1acpgBlqoVmC8VETDDCKBn1ALdk3m2zVW+E9YaiO5JEdVq/nW7SgRxKF7/3+32M5pAoRBzBkd2z"
    "lw7LzIH5GoZ671rBpxKvEMjTwCwVezvpqMFo9OLsjG7smzevX70YHUE20rE0kIAFpt3WMvaT8pytE1jqp7R7a127ZZUEjtv0+3KLN8Jen2wbEIAM"
    "PdJgTwPg32uiKVGB0QR4VmmvWydcqH9oh+zjmHWaAOpLmYf/Rj1xLyqPtf5PJL5++H9tpQNg97buX6Dc9k48MABGG+hgwiECcbBf5eN1l6bplOU5"
    "2Z0Mef16kQdcjDpAM84Ry9pJmOtu1vR6m+v3Fx+XWTotxQVMccMHR0w6BxmddrKBhBVMxTgrp82Ndk5Zutmb6EsI19TJ4NUVTuzA3j1kophsnS4G"
    "rj2dI71n+7cizexs22zH2EpBKEZpwtXk9El6hdjIqBVDZ/wWsPRAUM5noJtvtma3LfgW0CHHnrUKsLNOIrrwOG4a7ZPRaKB41Mw4SDctBo2r2T8a"
    "HkeJuDHJYeOn+DZjNA4+LW1RSs5DiW9cCIrXJJeb9nBq5CggxnB7IPKq6cqrqamIFVFOjyCnCu8QM3p2dtaNIi4BNFMnnGyFMwlh/VeQbJtBsxn3"
    "tfg82vWKHavB72k6PwMgmLTyICC1NRXmUh0olfCAiqU72pyu1b4QQ1GHk1rjl3VT+wE+/+jeUapy9w4qerFT6RQqVGVAoL4w7mAugVf/P5Bf9ix6"
    "Lxeq9wO66rI6idNY1nv1Is3Cf5bWNGPXvRFelrF546J0T9aIigNrCVrxVgjKzabMMiWNP3swF3T2mxxV1jm3MxSjc7Tx+l1fKr4YyQCtFKkZL+Jq"
    "sxqf04bcqWbesewcLGfUym4+Co8PbgEpqRZYDaEKQnRNsIoOHGoP32dXa3aj2tVYPMYjDpQTo6XCGV6CzipQQMgMWtJ2FzSauFs7K7xAVQnbuGZs"
    "5flCizFqMgROFOkrO+Gg8jjeW1rSGokjoNqc4KLau0eAfhMa4afsNaD961SZNJ58JLYyEpttTSAylEmgFEZZErbaolbZ7na7WPL/H8QD7jA="
)


if __name__ == "__main__":
    sys.exit(main())
