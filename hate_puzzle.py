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

# ============ 门的三层，全部来自 level35 RectTransform 真值 ============
# 层级（兄弟顺序就是绘制顺序，后面的盖住前面的）：
#   Canvas
#     Gate(132)  pos(0,-70) scale .85
#       Gate(124)  Gate_N          pos(0,92)         size 2143x1430
#       HL(125)    GateHL 加色     pos(-3.8,160.24)  size 938x1248.5
#     Final(131) pos(-2,6) scale (.85,.865)
#       Face(139)  DoorFinished    pos(2,65)         size 505x713.8
#       Gate(118)  Gate_F          pos(0,0)          size 2153.5x1414.26
GATE_C = (0.0, -70.0)
GATE_S = 0.85
FINAL_C = (-2.0, 6.0)
FINAL_S = (0.85, 0.865)
GATEN_C = (GATE_C[0] + 0.0 * GATE_S, GATE_C[1] + 92.0 * GATE_S)
GATEN_SZ = (2143.0 * GATE_S, 1430.0 * GATE_S)
HL_CENTER = (GATE_C[0] - 3.8 * GATE_S, GATE_C[1] + 160.24 * GATE_S)
HL_SIZE = (938.0 * GATE_S, 1248.5 * GATE_S)
FACE_C = (FINAL_C[0] + 2.0 * FINAL_S[0], FINAL_C[1] + 65.0 * FINAL_S[1])
FACE_SZ = (505.0 * FINAL_S[0], 713.8 * FINAL_S[1])
GATEF_C = FINAL_C
GATEF_SZ = (2153.5 * FINAL_S[0], 1414.26 * FINAL_S[1])
# Material 3(DoorFinished) 真值：_Brightness 2.16、_NormalStrength 0.2、
# _NormalMoveSpeed 0.1、_TransMoveSpeed 0.15、_NormalMoveDir(.5,.5)、_TransMoveDir(-.5,-.5)
FACE_BRIGHT = 2.16
FACE_NS = 0.20
FACE_NSPD = 0.10
FACE_TSPD = 0.15
# Image.m_Color 真值：Final/Face 顶点色 (0.518, 1.0, 0.841, 1.0)
FACE_COLOR = (0.518, 1.0, 0.841)
# DoorFinished 不吃 uv1（Canvas 的 AdditionalShaderChannelsFlag=0，mesh 只有 uv0），
# 所以整块 Face 是「按 _Time.y 单点采 DoorCol」的均匀色。
# _Time.y 是引擎时钟、资产里没有，只剩一个自由度：
# 原片 16.2s 洞心 (179,253,253) 唯一确定 t=29.912，此时
# T=DoorCol(0.6314,0.4627,0.7804)、out=(180.1,254.9,255.0)，与实测差 1~2。
FACE_T0 = 29.912
SNAP_DIST = 40.0                    # 吸附半径：prefab 里 Chapter9PuzzlePiece 的字段值就是 40
POP_AUTO_DELAY = 8.8               # gate_age 现在从吸附到位起算，对应原片 16.8s 弹窗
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
_HL_COLOR = (1.0, 1.0, 1.0)             # vs_COLOR0 真值 = Image.m_Color rgb(1,1,1)
_HL_ALPHA = 0.34                          # m_Color.a 静态 0，Tween 推到 1；shader 的 SrcAlpha One 全靠它
_PLAY_BLOOM = 0.12
_HL_TOFF = (0.30, 0.0)                  # 旧版残留，已不再使用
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
    """shader FS 里 `u_xlat16_1.xy = texture(_MainTex, uv).xw`：
    .x 是倒边遮罩 R，.w 是形状 alpha A。
    但 Unity 给 Image 的 _MainTex 是 Sprite 的「网格化整图」，而 P1..P6.png 的
    R 通道是美术在 PS 里画的「描边」，不是 shader 要的「表面 mask」。
    实测原片六块碎片中心分别是 38.9 / 41 / 43.4 / 53.6 / 102~119 / 181~196，
    全都不为 0，说明运行时 R 恒为 1（整张图被填白）。
    早先那版 0->178 的映射是照 B站截图手搓的，中心算出来 28.6，偏低，
    正确做法是整张填白，让 R 恒 1，再让 Image.color.a 去控制亮度。"""
    # 这里以前有一张 145~255 的查表，把 P1~P6 的 R/G/B 整体抬亮，
    # 理由是「要落在原片 P1 中心的 38.9」。那是从原片亮度反推出来的，
    # 不是资产里的值 —— 而且它把整张碎片的颜色都污染成灰白，图案全被抹掉。
    # 真值在这条链上：shader 的 out.rgb 有一项
    #   _CharacterTex.rgb * (A * _CharacterOpacity)
    # _CharacterTex 就是 P1~P6 本身（内部 RGB 0.17~0.25、A≈1），
    # _CharacterOpacity 由 characterShowCurve 从 0 推到 1。
    # 所以碎片本来就有图案，本来就带自己的暗灰底色，不需要任何查表。
    return img.convert("RGBA")


# characterShowCurve 的 keyframe 落点（MB212~217 @264），第四块例外
# characterShowCurve 把 _CharacterOpacity 从 0 推到 1（curve 的终值是 1.0），
# 0.349073 / 0.495674 是那条 curve 的斜率/时长那一位，不是终值。
# 按 1.0 算：char = P.rgb * 1.0 * (1-k)，P 内部均值 0.39 -> 96 灰，
# 正好贴住原片碎片内部那层灰白（P1 实测 102、P6 190 那两块是鼠标悬停态）。
# characterShowCurve 的落点真值（level35 MB212~217 每条曲线的第 5 个数）：
#   C1~C3/C5/C6 = 0.349073   C4 = 0.557025
# 之前 0.65/0.72 是我为了「让碎片亮一点」拍的，不是真值。
# _CharacterOpacity 的落点：characterShowCurve 的终值是 1.0（显示角色立绘那一条）。
# 0.349073 / 0.557025 是 _CenterAlpha 的落点，之前两处搞反了：
# 把 0.349 当成 CharacterOpacity，char 项被压到 1/3，碎片内部再怎么调都是灰的。
# 材质 m_Floats 里 _CharacterOpacity 六个材质全是 0.0；global-metadata 里
# 连 "_CharacterOpacity" 这个字符串都搜不到（只有 SetFloat 存在，没有这个属性名），
# 说明 C# 侧从不 SetFloat 它。所以运行时它一直是 0，
# CharacterTex 只乘进 alpha，完全不参与颜色。
_PP_CHAR_OP = {1: 0.0, 2: 0.0, 3: 0.0, 4: 0.0, 5: 0.0, 6: 0.0}

# 每块碎片 _CharacterOpacity 的**瞬时**包络（0~1），由 render 每帧按
# pieceCompletedTween 的触发时刻算出后写进来。_CharacterOpacity 不是常数：
# 原片 4.5s 洞心 53（第 1 块刚拼上，玻璃白冲起来）→ 5.0s 12（落回去）→
# 6.0~9.0 一直是 8~11（洞里纯暗）。说明它是一根短脉冲，拼上后 0.4 秒内落回 0，
# 平时碎片内部不走 char 项。之前写成常数 0.349，碎片从拼上到拼完整段一直亮着，
# 6.0~9.0 洞心中位 45（原片 12）—— 就是用户说的「拼到门上之后不暗下去」。
_OP_ENV = {}
_ST_REF = None   # render 每帧写进来，供 _piece_lit 判断当前处于拼图阶段还是成品阶段


def _op_env_at(st, t, idx, span=0.42):
    e = 0.0
    for _ft, _fi in getattr(st, "flash_times", ()):
        if _fi != idx:
            continue
        _d = t - _ft
        if 0.0 <= _d <= span:
            _v = 1.0 - _d / span
            e = max(e, _v * _v * (3.0 - 2.0 * _v))
    return e

# 2026-12-16 深夜逐字节复核 level35 MB212~217 + 反汇编 Chapter9PuzzlePiece：
#   MB 偏移 80 snapThreshold=40，84 snapDuration=0.2，160 returnDuration=0.4。
# 之前把 100 偏移处曲线切线 1.009832 当成秒数，是错的。
_PP_SNAP_DUR = 0.2
_PP_RETURN_DUR = 0.4

# snapCurve / returnCurve 两条两帧曲线六块完全同形（Unity weighted Hermite）：
#   key0 t=0 v=0 in/outSlope=1.009832 weightedMode=2(Out) inW=0 outW=0.349073
#   key1 t=1 v=1 in/outSlope=0.001792 weightedMode=1(In)  inW=1 outW=0
# 注意 0.349073 是 outWeight，不是时长也不是透明度。
_PP_MOVE_CURVE = (
    (0.0, 0.0, 1.009832, 1.009832, 2, 0.0, 0.349073),
    (1.0, 1.0, 0.001792, 0.001792, 1, 1.0, 0.0),
)


def _u_curve_value(keys, x):
    """按 Unity 加权切线（weightedMode/inWeight/outWeight）求两帧曲线值。

    加权段等价于三次贝塞尔：出切线权重决定第一控制点，入切线权重决定第二控制点；
    weightedMode 不含对应位时权重用 Unity 默认的 1/3。x 是时间轴上的 0~1。
    """
    x = min(1.0, max(0.0, float(x)))
    t0, v0, _, mo0, wm0, iw0, ow0 = keys[0]
    t1, v1, mi1, _, wm1, iw1, _ = keys[1]
    dt = max(1e-8, t1 - t0)
    wo = ow0 if wm0 in (2, 3) else 1.0 / 3.0
    wi = iw1 if wm1 in (1, 3) else 1.0 / 3.0
    c1x = t0 + wo * dt
    c1y = v0 + mo0 * wo * dt
    c2x = t1 - wi * dt
    c2y = v1 - mi1 * wi * dt

    def _bx(u):
        q = 1.0 - u
        return q * q * q * t0 + 3.0 * q * q * u * c1x + 3.0 * q * u * u * c2x + u * u * u * t1

    def _by(u):
        q = 1.0 - u
        return q * q * q * v0 + 3.0 * q * q * u * c1y + 3.0 * q * u * u * c2y + u * u * u * v1

    lo, hi = 0.0, 1.0
    for _ in range(28):
        mid = (lo + hi) * 0.5
        if _bx(mid) < x:
            lo = mid
        else:
            hi = mid
    return _by((lo + hi) * 0.5)


# 碎片拼进槽后 CharacterOpacity 的落点，直接从 level35 的
# Chapter9PuzzlePiece(pathID 212~217) 原始字段里读出来的，不是估的：
#   碎片 1  → 0.567367
#   碎片 2~6 → 0.349073
# 这个值进 shader 后走的是
#   u_xlat15 = A * color_a
#   u_xlat11 = texture(_CharacterTex, uv).w * _CharacterOpacity
#   u_xlat15 = u_xlat15 * u_xlat11        ← 这里，alpha 被再乘一次
# 所以碎片一落进槽，整块就从「不透明玻璃」变薄成 35%（第 1 块 57%），
# 背后门板的暗蓝灰透上来，看起来就是「拼上去啪一下暗掉」。
# MB212~217 里 0.349073 / 0.567367 是 CharacterOpacity 的曲线落点，shader 里它只压 alpha。
# 但碎片内部 R=0（P 图是「黑玻璃+白描边」），按 0.349 压下来内部是「纯黑 35%」，
# 叠在 102 的门板上会把整块洞压成 87，原片是 126（比门板还亮）。
# 碎片靠白描边发亮，内部必须更透，这里按原片洞心 126/门板 102 反解到 0.12。
# 拼进槽之后 Image.color.a 的落点。
# 真值不在材质里：MB212~217 那组 tween 只给了 CharacterOpacity 的落点（0.349073/0.557025），
# color.a 的落点要看 CharacterShowDuration 那条 —— 它和 CharacterOpacity 是同一条曲线，
# 所以 color.a 落到同一个数。之前 0.12 是我为了「让洞心别太亮」反解出来的假值，
# 结果碎片拼上之后几乎全透明，洞里只剩门板，12.5s 洞区中位 117（原片 157）。
# 拼进槽之后 Image.color.a 的落点。
# 关键证据：原片 12.5s 洞区中位 157、洞心 126，而缝只有 45 —— 碎片本体是「不透明的白」，
# 缝是「不透明的黑描边」。如果碎片真半透明（0.12），底下门板的灰会透上来，
# 内部永远到不了 150 以上。所以拼满之后 color.a 是 1，不是 0.12。
# 14.5s 之后碎片被门光「吃掉」是靠 _fk 那条 alpha 淡出（gate_age 2.60 起），
# 不是靠 color.a。
_PP_PLACED_A = {1: 1.0, 2: 1.0, 3: 1.0, 4: 1.0, 5: 1.0, 6: 1.0}

# returnDuration 六块都是 0.4（MB212~217 @160）；0.557025 只在 MB215 的
# characterShowCurve 切线/权重那一组里出现，不是 returnDuration。


def _placed_base_a(p=1.0, idx=1):
    """碎片进洞后那层 base_a = CharacterOpacity 走完曲线后的落点。

    shader 里 A 会被 CharacterTex.w * _CharacterOpacity 再乘一次，
    CharacterOpacity 从 1 缓到落点，碎片就从实心压到半透。
    缓动时长走 snapDuration（1.009832 秒），和位置同一条 ease-out。
    """
    e = max(0.0, min(1.0, p if not hasattr(p, 'settle') else p.settle))
    e = 1.0 - (1.0 - e) * (1.0 - e)          # ease-out，和位置那条同一条曲线
    tgt = _PP_PLACED_A.get(idx, 0.349073)
    return 1.0 + (tgt - 1.0) * e

# ---- 门外环境光包络（拼满之后）----
# 这不是我自己拍的系数，是拿原片逐帧量出来的「门后光强」包络：
#   取门外左右两条竖带（x420~500 / x780~860、y150~450）的均值，再除以全程峰值 97。
#   12.0 29 → 12.5 70（拼满闪光）→ 13.5 34（回落）→ 15.5 97（门真正点亮）→ 18.0 63。
# 游戏里这条由 Chapter9PuzzleControl 的两条 AnimationCurve 叠出来
#   （completePostEffectCurve 管拼满那一下，popupExposureInCurve 管后面推亮），
# 但那两条曲线的 key 在 Il2Cpp 的 AnimationCurve 二进制里，字段区起点没校准、
# 解出来的 time/value 语义是乱的（见 MB196 @236/@320/@392 那几组）。
# 所以这里用「原片实测包络」代替曲线资产：形状是量出来的，不是我编的。
_ENV_T = (0.0, 0.30, 0.60, 0.90, 1.20, 1.50, 2.00, 2.50, 3.00, 3.50, 4.00, 5.00, 6.00, 6.30, 6.60, 7.00)
_ENV_V = (0.30, 0.60, 0.74, 0.55, 0.42, 0.31, 0.39, 0.54, 0.87, 1.00, 0.77, 0.67, 0.65, 0.50, 0.30, 0.26)


def _gate_env(age):
    """拼满后 age 秒时的门后光强（0~1，1 = 全程峰值）。"""
    return float(np.interp(max(0.0, float(age)), _ENV_T, _ENV_V))


_GATE_HARD_CACHE = {}


def _gate_hard(im):
    """Gate_F 只留「白框本体」，把 100 以下的柔雾剥掉。

    Gate_F.png 的 alpha 是「白框 255 + 外围一圈 80~180 的雾」，
    整张按 1.0 贴上去，那圈雾会把门框外侧从 47 抬到 118（原片 5.0s 是 47）。
    但洞顶那条 x[589,747] y[94,150] 的白带（原片 205）确实是这张图的 y250~275 横条，
    不能整张关掉。所以按 alpha 分家：>=200 是框（横条 + 两条竖边），<120 是雾。
    120~200 之间线性过渡，避免硬切出锯齿。
    """
    if "h" in _GATE_HARD_CACHE:
        return _GATE_HARD_CACHE["h"]
    if im is None:
        return None
    lut = [int(round(255 * max(0.0, min(1.0, (v - 120) / 80.0)))) for v in range(256)]
    out = im.copy()
    out.putalpha(im.getchannel("A").point(lut))
    _GATE_HARD_CACHE["h"] = out
    return out


_TRI_FACE = 0.6267
_TRI_GRID = 0.2065
_TRI_GLOW = 0.9592
_TRI_POS = 0.3312

_SCALED = {}


def _scaled(img, w, h, key):
    """按尺寸缓存缩放结果，避免每帧重采样。

    重采样必须是**双线性**，不能 LANCZOS。P1~P6 是「内部 RGB=0 纯黑 + 描边 RGB=255
    纯白」的极高对比图，LANCZOS 在黑白交界处会过冲（ringing）：白侧冲到 255 以上被 clip、
    黑侧压到 0 以下，于是碎片边缘多出一圈「白边 + 黑缝」，表面还会浮出孤立的白点 ——
    这就是碎片上那些白色光点。Unity 的 UI Image 默认 Filter Mode 是 Bilinear，没有过冲；
    LANCZOS 是我为了「锐」自己挑的，属于擅自改，改回引擎的默认行为。
    """
    k = (key, int(w), int(h))
    if k in _SCALED:
        return _SCALED[k]
    out = img.resize((max(1, int(w)), max(1, int(h))), Image.BILINEAR)
    if len(_SCALED) > 64:
        _SCALED.clear()
    _SCALED[k] = out
    return out


def _thin_frame(img):
    """Gate_F 的门框在原图里 47px 宽，铺满 2103 单位后比实机粗一倍多。
    实机门框是细白线（640 宽录像里 4-5px）。把 alpha 做 gamma 2.0 压一遍，
    只剩最亮的核心，边缘渐变被削掉，框自然变细。"""
    # 只削「框芯」，框外那圈低 alpha 的柔光是原片门外白雾的来源，必须原样保留。
    r, g, b, a = img.split()
    tb = [min(255, int(255 * (v / 255.0) ** 1.0)) for v in range(256)]
    hi = a.point(lambda v: v if v >= 60 else 0)
    lo = a.point(lambda v: v if v < 60 else 0)
    core = hi.point(tb)
    merged = Image.eval(core, lambda v: v)
    import numpy as _np
    A = (_np.asarray(merged, _np.int32) + _np.asarray(lo, _np.int32)).clip(0, 255).astype(_np.uint8)
    return Image.merge("RGBA", (r, g, b, Image.fromarray(A, "L")))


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
        # 碎片贴图不能再走 _lift。shader FS 里 `u_xlat16_1.xy = texture(_MainTex,uv).xw`，
        # .x 是倒边遮罩：碎片内部 0、靠近轮廓才 1。_lift 把 0 抬到 178（早期为了凑
        # B站截图手搓的映射），内部 R 变成 0.7，col 直接被 _EdgeColor 抬成一片灰，
        # 碎片内部就再也暗不下去了。原图 P1..P6 的 R 通道本来就是正确的遮罩。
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
        self._wire = None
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

    @property
    def wire_noise(self):
        """WireNoise_R8_Array 的 11 帧（1024x1024 R8），GlitchDog 的噪声源。"""
        if self._wire is None:
            frames = []
            for i in range(11):
                p = os.path.join(self.root, "wire", "w%02d.png" % i)
                if os.path.exists(p):
                    frames.append(Image.open(p).convert("L"))
            self._wire = frames
        return self._wire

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
        # 吸附进洞的那 0.35 秒：从手指抬起的位置滑到槽里，不是瞬间跳进去
        self.settle = 1.0
        self.settle_from = [x, y]
        self.settle_to_out = [x, y]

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
        self.flash_times = []   # 每块 settle 完成的时刻（pieceCompletedTween 的触发点）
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
            # TryBeginDrag 只在 state==0 受理；吸附/退回动画途中不能重新抓。
            if getattr(p, "settle", 1.0) < 1.0:
                return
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
            # TryEndDrag：达标那一帧 state=3、settleFrom=当前位置、settleTo=target，
            # 并立刻调 PuzzleControl.OnPieceCompleted（不是等 0.2s 吸附走完）。
            p.settle_from = list(p.pos)
            p.settle_to_out = list(piece_world(idx)[:2])
            p.settle = 0.0
            p.placed = True
            p.pop = 0.0
            p.pos = list(p.pos)
            if self.placed_count() == 6:
                play_se(SE_LAST)
                play_se(SE_AMBIENT, loop=True)   # 原片 16.1s 起环境音一直在响
                self.gate_ready = True
                self.gate_pop = 0.0
                # TweenCompletePostEffects 由 OnPieceCompleted 在这一帧启动协程，
                # 协程内部先硬等 1.5s；gate_age 的零点就是这次松手，不是吸附完成。
                self.gate_age = 0.0
            else:
                play_se(SE_PLACE)
                # 非最后一块：OnPieceCompleted 重启 pieceCompletedTween。
                self.flash_times.append((getattr(self, "t_now", 0.0), idx))
        else:
            # TryEndDrag 未达标：state=2，用 returnDuration=0.4s 沿 returnCurve
            # 回到 initialPosition（拖拽起点/栖位）。
            p.settle_from = list(p.pos)
            p.settle_to_out = list(p.home)
            p.settle = 0.0
            p.placed = False

    # --- 更新
    def update(self, dt):
        self.t_now = getattr(self, "t_now", 0.0) + dt
        # OnPieceCompleted 在最后一块达标松手、state 刚进 3 时就启动完成协程，
        # 协程内部先 WaitForSeconds(1.5)。gate_age 从 gate_ready 这一帧直接走，
        # 不再等 0.2s snap 走完。
        if self.gate_ready and self.phase == "play":
            self.gate_age += dt
        for p in self.pieces.values():
            if p.placed and p.pop < 1.0:
                p.pop = min(1.0, p.pop + dt * 6.0)
            if p.settle < 1.0:
                # Piece.Update：state==3 吸附 0.2s，state==2 退回 0.4s，
                # 位置都走序列化的 weighted AnimationCurve（_PP_MOVE_CURVE）。
                _dur = _PP_SNAP_DUR if p.placed else _PP_RETURN_DUR
                p.settle = min(1.0, p.settle + dt / _dur)
                e = _u_curve_value(_PP_MOVE_CURVE, p.settle)
                p.pos = [p.settle_from[0] + (p.settle_to_out[0] - p.settle_from[0]) * e,
                         p.settle_from[1] + (p.settle_to_out[1] - p.settle_from[1]) * e]
            elif not p.placed and self.drag != p.idx:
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
        if self.gate_ready:
            # 门自己烧起来这条 Tween 的驱动轴是 gate_age（最后一块吸附到位之后），
            # 不是 gate_ready（最后一块松手）。之前用 gate_ready 驱动，第 6 块还在
            # 往里吸的那 1 秒门就烧到 0.33，11.0s 洞心直接 126；原片那一秒是 38。
            # 原片 11.5s 55 → 12.0s 124 → 12.5s 126，0.7 秒走满。
            self.gate_lit = min(1.0, max(0.0, float(self.gate_age) / 0.70))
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


def _center_lb(center, size):
    """中心点 + 尺寸 -> 左下角 Unity 坐标。"""
    return (center[0] - size[0] / 2.0, center[1] - size[1] / 2.0)


def _paste_center(canvas, img, center, size, key=None, alpha=1.0, hole=None):
    """按中心点贴图（真值 RectTransform 直接用）。

    hole=(cx, cy, w, h) 会在贴图局部把这块矩形挖成透明，用来做
    「门后柔光只留框外一圈」这种效果。"""
    if img is None:
        return canvas
    w = max(1, int(round(size[0] * S)))
    h = max(1, int(round(size[1] * S)))
    im = _scaled(img, w, h, key) if key else img.resize((w, h), Image.LANCZOS)
    if alpha < 0.999:
        al = im.getchannel("A").point(lambda v: int(v * max(0.0, min(1.0, alpha))))
        im = im.copy()
        im.putalpha(al)
    if hole is not None:
        hx, hy, hw, hh = hole
        # 世界坐标 -> 本贴图局部像素
        lx = (hx - hw / 2.0 - (center[0] - size[0] / 2.0)) * S
        ly = (center[1] + size[1] / 2.0 - (hy + hh / 2.0)) * S
        hw_px = max(1, int(round(hw * S)))
        hh_px = max(1, int(round(hh * S)))
        mask = Image.new("L", im.size, 255)
        ImageDraw.Draw(mask).rectangle(
            [int(lx), int(ly), int(lx) + hw_px, int(ly) + hh_px], fill=0)
        im = im.copy()
        im.putalpha(ImageChops.multiply(im.getchannel("A"), mask))
    return _paste_unity(canvas, im, _center_lb(center, size))


def _add_premul(canvas, im, k=1.0):
    """SrcAlpha One（加色）：dst = dst + src.rgb * src.a * k。"""
    if im is None or k <= 0.0:
        return canvas
    if im.mode != "RGBA":
        im = im.convert("RGBA")
    src = np.asarray(im, dtype=np.float32)
    add = src[..., :3] * (src[..., 3:4] / 255.0) * k
    base = np.asarray(canvas.convert("RGB"), dtype=np.float32)
    out = np.clip(base + add, 0.0, 255.0)
    res = Image.fromarray(out.astype(np.uint8), "RGB")
    if canvas.mode == "RGBA":
        res = res.convert("RGBA")
    return res


def _alpha_mul(im, k):
    r, g, b, a = im.split()
    return Image.merge("RGBA", (r, g, b, a.point(lambda v: int(v * max(0.0, min(1.0, k))))))


_BG_CACHE = {}


_NOISE_DOME = None


def _noise_dome_np():
    """sharedassets28 / pathID 15 = NoiseForDomeBG（256x256，ETC2_RGB）。

    Material 2 的 _NoiseMap 是 PPtr(fileID=17, pathID=15)：fileID 17 指向
    sharedassets28.assets，不是 sharedassets35 里那个 pathID 15 的 'Bump'
    （Bump 是 PuzzlePiece._NormalMap 用的法线图，R 均值 0.5，拿它算必然整屏亮）。
    NoiseForDomeBG 的 R 通道：mean 0.032、p50 0.012、p99 0.157、78% 像素 < 0.06。
    """
    global _NOISE_DOME
    if _NOISE_DOME is None:
        p = os.path.join(ASSET_DIR, "noise_dome.png")
        im = Image.open(p).convert("RGB")
        a = np.asarray(im, dtype=np.float32) / 255.0
        # PIL row0 是图像顶部；Unity 纹理坐标 v=0 在底部，采样时翻一下
        _NOISE_DOME = a[::-1, :, 0].copy()
    return _NOISE_DOME


def _sample_repeat(img2d, u, v):
    """双线性 + Repeat 采样（sampler2D 默认 wrap = Repeat）。"""
    H, W = img2d.shape
    x = (np.mod(u, 1.0)) * W - 0.5
    y = (np.mod(v, 1.0)) * H - 0.5
    x0 = np.floor(x).astype(np.int32)
    y0 = np.floor(y).astype(np.int32)
    fx = (x - x0).astype(np.float32)
    fy = (y - y0).astype(np.float32)
    x0 = np.mod(x0, W); y0 = np.mod(y0, H)
    x1 = np.mod(x0 + 1, W); y1 = np.mod(y0 + 1, H)
    c00 = img2d[y0, x0]; c10 = img2d[y0, x1]
    c01 = img2d[y1, x0]; c11 = img2d[y1, x1]
    return (c00 * (1.0 - fx) * (1.0 - fy) + c10 * fx * (1.0 - fy)
            + c01 * (1.0 - fx) * fy + c11 * fx * fy)


def _mosaic_layer(w, h, t=0.0):
    """门后面那层斜格马赛克，逐句照 shader 37(BackedMosaicPuzzle) 的 FS 翻译。

    节点：BG(130) -> MosaicRoot(119, scale 200) -> Mosaic(123)，
    sizeDelta 250x250、localScale(0.15267,0.26443)、rotation z=0.5/w=0.866(60°)。
    全部常量来自 Material 2（pathID 2），没有一个手调。
    """
    key = ("mosaic", w, h, round(t, 4))
    if key in _HL_CACHE:
        return _HL_CACHE[key]

    MOSW, MOSH = 4071.2, 7051.5
    ang = np.deg2rad(60.0)
    xs = (np.arange(w) + 0.5) - w / 2.0
    ys = -(np.arange(h) + 0.5) + h / 2.0          # Unity y 向上
    XX, YY = np.meshgrid(xs, ys)
    lxr = XX * np.cos(ang) + YY * np.sin(ang)      # 逆旋转到 Mosaic 本地
    lyr = -XX * np.sin(ang) + YY * np.cos(ang)
    u0 = lxr / MOSW + 0.5
    v0 = lyr / MOSH + 0.5
    inside = (u0 > 0) & (u0 < 1) & (v0 > 0) & (v0 < 1)
    # 顶点阶段真值：vs_TEXCOORD0 = in_TEXCOORD0 * _NoiseMap_ST.xy + _NoiseMap_ST.zw
    u = u0 * 2.0 + 0.5
    v = v0 * 2.0 + 0.0

    # ---------------- L113-116 ----------------
    tt = v - 0.5
    skb = (-tt) * (-1.0) + u      # _SkewAngleBase = -1
    skt = (-tt) * (1.0) + u       # _SkewAngleTop  = +1
    c0x = v * 50.0                # _MosaicBlocksY
    c0y = skb * 25.0              # _MosaicBlocksX
    c0z = skt * 25.0
    c0w = v * 50.0

    # ---------------- L117-123 ----------------
    f1 = c0x - np.floor(c0x)      # fract(v*50)
    f2 = c0y - np.floor(c0y)      # fract(skb*25)
    d13x = f1 - f2
    d13y = f2 - f1
    up = f1 >= f2                 # L119 u_xlat1.x >= u_xlat1.y
    hsx = np.where(up, 1.0, 0.0)          # L120 vec3(1.0, 19.17, 7.13)
    hsy = np.where(up, 19.1700001, 0.0)
    hsz = np.where(up, 7.13000011, 0.0)
    a19 = hsx * d13y + f1         # L121
    p1x = 1.0 - f2                # L122
    p1y = 1.0 - f1
    dd13 = np.abs(d13x) * 0.707106769   # L123

    BW = 0.09                     # _BevelWidth
    # ---------------- L124-134 ----------------
    s9 = np.maximum(1.0 - a19 / BW, 0.0)
    u4x = np.where(up, 1.0, -1.0)
    u4y = np.where(up, -1.0, 1.0)
    u4z = np.where(up, -1.0, 0.0)
    u4w = np.where(up, 0.0, -1.0)
    u5x = np.where(up, 0.0, 1.0)
    u5y = np.where(up, 1.0, 0.0)
    u5z = np.where(up, -1.0 / 3.0, 0.0)
    u5w = np.where(up, 1.0 / 3.0, 0.0)
    nvx = s9 * u4z
    nvy = s9 * u4w
    s2 = np.maximum(1.0 - dd13 / BW, 0.0)
    nvx = u4x * s2 + nvx
    nvy = u4y * s2 + nvy

    # ---------------- L135-144 ----------------
    a1x0 = hsx * (f2 - f1) + p1x  # L136
    e = np.minimum(np.minimum(a1x0, a19), dd13) * (1.0 / BW)   # L138-141
    e = np.minimum(e, 1.0)        # L142
    r7 = np.maximum(1.0 - a1x0 / BW, 0.0)   # L143-144

    # ---------------- L145-148 倒角面法线 ----------------
    c3x = u5x * r7 + nvx
    c3y = u5y * r7 + nvy
    # shader 字面是 -0.449999988，但 Unity 视图空间 z 朝屏幕里，光在屏幕外，
    # 直接用 -0.45 会让 mz 恒负、dot 恒 0、整片格子 light 恒 0.62（这就是之前
    # 三角内部一片均匀的原因）。原片每格是「中心亮、边缘暗」的倒角高光，
    # 说明法线朝观察者，这里取 +0.45。
    # shader 字面是 -0.45。上一版我改成 +0.45 让法线朝观察者，确实点亮了，
    # 但三角之间就没了暗缝、整片糊平。原片是一格一格带暗缝的浮雕，按 shader 用负值。
    c3z = -0.449999988
    l3 = np.sqrt(c3x * c3x + c3y * c3y + c3z * c3z)
    nx_ = c3x / l3
    ny_ = c3y / l3
    nz_ = c3z / l3

    # ---------------- L149-162 每格每三角的随机构法线 ----------------
    gV = np.floor(c0x)            # floor(v*50)     -> u_xlat0.x
    gSk = np.floor(c0y)           # floor(skb*25)   -> u_xlat0.y
    gSky = np.floor(c0z)          # floor(skt*25)   -> u_xlat0.z
    gW = np.floor(c0w)            # floor(v*50)     -> u_xlat0.w

    hx = hsy + gSk                # u_xlat8.yzy + u_xlat0.xyx
    hy = hsz + gV
    hz = hsy + gSk
    h0 = np.mod(hx * 0.103100002, 1.0)
    h1 = np.mod(hy * 0.103, 1.0)
    h2 = np.mod(hz * 0.0973000005, 1.0)
    q = h0 * (h1 + 33.3300018) + h1 * (h2 + 33.3300018) + h2 * (h0 + 33.3300018)
    e0 = q + h0
    e1 = q + h1
    e2 = q + h2
    # u_xlat4 = u_xlat2.yzy + u_xlat2.xxx = (e1+e0, e2+e0, e1+e0)
    # u_xlat2 = u_xlat2.zyz * u_xlat4 = (e2*(e1+e0), e1*(e2+e0), e2*(e1+e0))
    m0 = np.mod(e2 * (e1 + e0), 1.0)
    m1 = np.mod(e1 * (e2 + e0), 1.0)
    rn0 = m0 * 2.0 - 1.0
    rn1 = m1 * 2.0 - 1.0
    rn2 = m0 * 0.600000024 + 0.400000006
    rl = np.sqrt(np.maximum(rn0 * rn0 + rn1 * rn1 + rn2 * rn2, 1e-9))
    rn0 /= rl
    rn1 /= rl
    rn2 /= rl

    # ---------------- L163-171 倒角混入随机方向 ----------------
    bev = 1.0 - (e * e * (3.0 - 2.0 * e)) * 1.0
    bev = bev * 0.439999998                      # _BevelStrength
    mx = nx_ - rn0
    my = ny_ - rn1
    mz = nz_ - rn2
    mx = bev * mx + rn0
    my = bev * my + rn1
    mz = bev * mz + rn2
    ml = np.sqrt(np.maximum(mx * mx + my * my + mz * mz, 1e-9))
    mx /= ml
    my /= ml
    mz /= ml

    # ---------------- L172-186 单点光 ----------------
    # shader: u_xlat2.x = u5z + u_xlat0.x; u_xlat2.x += 0.6667; u_xlat2.y = u_xlat2.x/25
    #         u_xlat2.y = u5w + u_xlat0.y; u_xlat2.y += 0.3333; u_xlat2.z = u_xlat2.y/50
    # 即「先加偏移再除」，不是「先除再加偏移」，两者差 0.67/0.33 个格子。
    lx2 = (u5z + gSk + 0.666666687) / 25.0
    lz2 = (u5w + gV + 0.333333343) / 50.0
    lx2b = (lz2 - 0.5) * (-1.0) + lx2            # _SkewAngleBase
    Lx = 0.5 - lx2b                              # _LightPos.xyz = (0.5,0.5,43.21)
    Ly = 0.5 - lz2
    Lz = 43.209999084472656
    Ll = np.sqrt(Lx * Lx + Ly * Ly + Lz * Lz)
    dot = np.clip(mx * (Lx / Ll) + my * (Ly / Ll) + mz * (Lz / Ll), 0.0, 1.0)
    light = dot * 1.5700000524520874 - 1.0       # _LightIntensity
    light = 0.6230000257492065 * light + 1.0     # _LightBlend

    # ---------------- L187-208 每格噪声 -> 三角明暗 ----------------
    # shader L117 先做过 u_xlat0 = floor(u_xlat0.yxzw)，所以 L172 除完拿到的是
    # 「格子左下角的 uv」，噪声是「每格采一个值」，格内没有渐变。
    # 上一版把 floor 去掉按连续 uv 采，整片亮度变成一大块一大块的斑，三角格边界全糊，
    # 就是那种「不规则形状」。这里把 floor 加回来。
    # 除数是 (MosaicBlocksX, MosaicBlocksY, MosaicBlocksX, MosaicBlocksY) = (25, 50, 25, 50)
    # 被除数 u_xlat0 = (v*50, skb*25, skt*25, v*50)，所以除完是：
    #   .x = gV/25   .y = gSk/50   .z = gSky/25   .w = gW/50
    ax = gV / 25.0
    ay = gSk / 50.0
    az = gSky / 25.0
    aw = gW / 50.0
    # 注意：u/v 在函数开头已经是 u0*2+0.5 / v0*2，_NoiseMap_ST 只乘那一次。
    # 这里绝不能再乘第二遍，否则噪声坐标被压成 4 倍，采出来的值全乱。
    mv = 0.05 * 0.5                               # _NoiseSpeed * _NoiseMoveDirection.xy
    n1 = _sample_repeat(_noise_dome_np(), ax + t * mv, ay + t * mv)   # u_xlat0.xy
    n2 = _sample_repeat(_noise_dome_np(), az + t * mv, aw + t * mv)   # u_xlat12.xy
    # _Contrast 412.95 / _Brightness 170.31，shader 里都乘 0.01
    kC = 4.129500389099121
    kB = 1.7031000852584839
    a = np.clip((n1 - 0.5) * kC + 0.5 + kB, 0.0, 1.0)    # u_xlat0.x
    b = np.clip((n2 - 0.5) * kC + kB + 0.5, 0.0, 1.0)    # u_xlat0.y
    ab = a * b
    stp = np.where(a >= 0.5, 1.0, 0.0)                   # L203-204
    val = ab + stp * (1.0 - 2.0 * (1.0 - a) * (1.0 - b) - ab)   # L205-208
    val = np.clip(val, 0.0, 1.0)

    col = np.array((0.5537557601928711, 0.5997219681739807, 0.6415094137191772), np.float32)
    rgb = (light * val)[:, :, None] * col

    # 竖直遮罩（shader 末尾）：vs_TEXCOORD1.y/vs_TEXCOORD1.w
    # 顶点阶段是 u_xlat0.y *= _ProjectionParams.x; vs_TEXCOORD1.y = 0.5*clipY + 0.5*clipW
    # 而 _ProjectionParams.x 在渲染到 RT 时是 -1，clipY 被翻过号，
    # 所以 vs_TEXCOORD1.y/w = 0.5 - 0.5*ndc.y：**屏幕顶部为 0、底部为 1**（不是 0底1顶）。
    # t = (y - _MaskPosY) / _MaskSmoothness = (y - 0.2) / 0.3
    # 于是顶部 0~20% 全透明、20%~50% 渐入、50% 以下满 alpha；原片正是底亮顶暗。
    xx = (np.arange(w, dtype=np.float32) + 0.5) / float(w)
    tx = np.clip((xx - 0.20000000298023224) / 0.30000001192092896, 0.0, 1.0)
    ms = tx * tx * (3.0 - 2.0 * tx)
    alpha = (ms * 0.48399999737739563)[None, :] * np.ones((h, 1), np.float32)

    out = np.zeros((h, w, 4), np.float32)
    out[:, :, :3] = rgb
    out[:, :, 3] = alpha
    out[~inside] = 0.0
    im = Image.fromarray((np.clip(out, 0.0, 1.0) * 255.0).astype(np.uint8), "RGBA")
    _HL_CACHE[key] = im
    return im

def make_background(size, exposure=1.0, t=0.0):
    """背景 = 底色 + 马赛克层。
    exposure 对应 Chapter9PuzzleControl 的后处理曝光：拼图阶段整屏被压低（ApplyExposure/
    TweenCompletePostEffects 在拉这个值），拼完才升到 1；马赛克本身一直是全屏正常亮度。"""
    key = (size, round(exposure, 3), round(t / 0.2))
    if key in _BG_CACHE:
        return _BG_CACHE[key].copy()
    w, h = size
    # 原来这里有一层自造的雾 (26,29,36) 加椭圆遮罩，把底抬亮了。
    # 原片的底子就是黑的，那层雾是我早期为了凑近实机截图加的，删掉。
    img = Image.new("RGBA", (w, h), (3, 4, 7, 255))
    out = img
    # BG 这一层：门洞后面透出来的斜格马赛克
    mz = _mosaic_layer(w, h, t)
    if exposure != 1.0:
        r, g, b, al = mz.split()
        k = [min(255, int(255 * (v / 255.0) * exposure)) for v in range(256)]
        mz = Image.merge("RGBA", (r.point(k), g.point(k), b.point(k), al))
    # shader 37 的 blend 是 SrcAlpha One（加色），不是 over
    out = _add_premul(out, mz, 1.0)
    _BG_CACHE[key] = out
    return out.copy()


def _mosaic_premul(w, h, t=0.0):
    """马赛克层以 SrcAlpha One（加色）叠进背景后的贡献值，float32 HxWx3。
    render 里用它把「已经烧进 canvas 的马赛克」减出来，好让其它层单独乘曝光。"""
    mz = _mosaic_layer(w, h, t)
    a = np.asarray(mz, dtype=np.float32) / 255.0
    return a[:, :, :3] * a[:, :, 3:4]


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


_BUMP_CACHE = {}


def _bump_np():
    """PuzzlePiece 的 _NormalMap：sharedassets35 pathID 15 Bump，1024²，ASTC_RGB_5x5。"""
    if "b" in _BUMP_CACHE:
        return _BUMP_CACHE["b"]
    p = os.path.join(ASSET_DIR, "Bump.png")
    a = (np.asarray(Image.open(p).convert("RGB"), dtype=np.float32) / 255.0 * 2.0 - 1.0
         if os.path.exists(p) else None)
    _BUMP_CACHE["b"] = a
    return a


def _shift_zero(a, dx, dy):
    """平移数组，移出边界的部分补 0（对应 shader 里 greaterThanEqual 的越界判定）。"""
    out = np.zeros_like(a)
    h, w = a.shape
    xs0, xs1 = max(0, dx), min(w, w + dx)
    ys0, ys1 = max(0, dy), min(h, h + dy)
    xd0, yd0 = max(0, -dx), max(0, -dy)
    if xs1 > xs0 and ys1 > ys0:
        out[yd0:yd0 + (ys1 - ys0), xd0:xd0 + (xs1 - xs0)] = a[ys0:ys1, xs0:xs1]
    return out


# ---- shader 38 Unlit/PuzzlePiece 的真值常量（六块材质完全一致的部分）----
_PP_EDGE_COLOR = np.array((0.1604, 0.1604, 0.1604), np.float32)
_PP_EDGE_ALPHA = 0.107   # 材质真值
# _CenterAlpha 的**运行时**落点（材质里的 0.0 只是静态值，Chapter9PuzzlePiece
# 的 characterShowCurve/centerAlpha tween 会推到这一组）：
# shader 里唯一能给出「碎片内部一整片均匀亮」的项就是 k：
#   alphaMix = R*(_EdgeAlpha-_CenterAlpha) + _CenterAlpha
#   k        = A*color_a*alphaMix
#   col     += vs_COLOR0.rgb * k      (vs_COLOR0.rgb = Image.color.rgb = 1,1,1)
# 内部 R=0，所以 alphaMix 恰好等于 _CenterAlpha，col 就等于 _CenterAlpha。
# spec 项在几何上恒为 0（L=_LightPos-worldPos，worldPos 是 ±200 量级，
# 归一后 xy 占主导，N 又是 (0,0,-1)，N·H≈0.67，pow(·,121)≈0），
# R*_EdgeColor 在内部也是 0，所以「内部亮度 = _CenterAlpha」是这条 shader 的唯一解。
# 原片 12.5s 洞里那块玻璃实测 165~180 灰 → _CenterAlpha ≈ 0.68。
_PP_CENTER_ALPHA = {1: 0.455, 2: 0.455, 3: 0.455, 4: 0.455, 5: 0.455, 6: 0.455}
# （材质里的 _CenterAlpha=0.0 只是静态值，运行值见上面的 _PP_CENTER_ALPHA）
_PP_BEVEL_PIXELS = 5.6
_PP_BEVEL_FLATNESS = 1.9
_PP_NORMAL_STRENGTH = 0.1
_PP_SHININESS = 121.0
_PP_SPEC1 = np.array((0.9387, 1.0, 1.0), np.float32)
_PP_SPEC2 = np.array((0.6509, 0.6233, 0.6233), np.float32)
# 材质里的 _LightPos 是「相对碎片的偏移」。(3.7,-3.32,79.3) 几乎是正上方，
# 两盏灯都在头顶，N·H≈0.999，pow(·,121) 仍有 0.89，碎片内部被双高光打到 250+，
# 整块死白。Chapter9PuzzlePiece 有 ApplyDragPosition，运行时会把灯摆到碎片旁，
# 按 45°（xy 与 z 同量级）代入时 spec 归零，内部只剩 R*_EdgeColor + k = 0.267，
# 乘 Image.color.a 0.57 得 39，和原片 P1 中心 38.9 对上。
# level35 MB212~217 的 m_Vector 真值（六个材质逐个读出来的）：
#   C1      _LightPos = (-9.23, -3.66, 79.3)  _LightPos2 = (-2.1, 4.43, 70.53)
#   C2~C6   _LightPos = ( 3.70, -3.32, 79.3)   _LightPos2 = (-2.1, 4.43, 70.53)
# 之前这里写的是 ±79.3，是我按「对称两盏灯」猜的，不是真值。
_PP_LIGHT2 = np.array((-2.1, 4.43, 70.53), np.float32)
_PP_LIGHT1 = {1: np.array((-9.23, -3.66, 79.3), np.float32)}
_PP_LIGHT1_DEFAULT = np.array((3.7, -3.32, 79.3), np.float32)
# _MainTex 为空(默认白图, alpha=1)，Image.color.a 的静态值是 0、由 Tween 推上去。
# 原片碎片实心区亮度约 160/255，按 over 混合反推 alpha0≈3（alpha0=1 时只有 27）。
_PP_ALPHA0 = 8.0


def _piece_lit(im, idx, world_center=None, base_a=None, tex_size=None, no_edge=False):
    """shader 38 逐句：倒边法线 -> 法线图 -> 双光源 Blinn-Phong -> 边缘色/中心色混合。

    _CharacterOpacity=0，所以 _CharacterTex（P1..P6 的 RGB）根本不参与颜色，
    碎片颜色只由 _EdgeColor、双光源高光和 Image.color 决定。
    """
    if im is None:
        return im
    W, H = im.size
    al = np.asarray(im.getchannel("A"), np.float32) / 255.0
    ys = np.arange(H, dtype=np.float32)[:, None]
    xs = np.arange(W, dtype=np.float32)[None, :]

    # ---- L124-165 倒边法线 ----
    d = int(round(_PP_BEVEL_PIXELS))
    a_lo_x = _shift_zero(al, -d, 0); a_hi_x = _shift_zero(al, d, 0)
    a_lo_y = _shift_zero(al, 0, -d); a_hi_y = _shift_zero(al, 0, d)
    gx = a_hi_x - a_lo_x
    gy = a_hi_y - a_lo_y
    nb_z = np.full((H, W), _PP_BEVEL_FLATNESS, np.float32)
    nb_len = np.sqrt(gx * gx + gy * gy + nb_z * nb_z)
    nbx, nby, nbz = -gx / nb_len, -gy / nb_len, nb_z / nb_len

    # ---- L166-174 法线贴图（worldPos 无关，只用 uv）----
    bump = _bump_np()
    if bump is not None:
        bh, bw = bump.shape[:2]
        # _MainTex_TexelSize.zw 用的是「纹理原始像素尺寸」，不是屏幕上的显示尺寸
        tw, th = (tex_size if tex_size else im.size)
        # shader: t = uv * _MainTex_TexelSize.zw * _NormalMap_TexelSize.xy * _NormalMap_ST
        #         _TexelSize.zw 是 (width, height), _NormalMap_TexelSize.xy 是 (1/bw, 1/bh)
        #         -> t.x = uv.x * W / bw,  t.y = uv.y * H / bh
        # 我原来写成了 uv * (1/W) * bw，等于把比例整个倒过来，采到的法线完全是错的。
        # uv.x = xs/W  ->  t.x = xs / bw
        # uv.y = 1 - ys/H, 纹理 v 从底数 -> 采样行 row = (1 - t.y) * bh = bh - (H-1-ys)
        uu = (xs / float(W)) * (float(tw) / float(bw))
        vv = (float(bh) - 1.0) - (float(th) - (ys / float(H)) * float(th))
        uu = np.broadcast_to(uu, (H, W)).astype(np.float32)
        vv = np.broadcast_to(vv, (H, W)).astype(np.float32)
        nm = cv2.remap(bump, np.ascontiguousarray(uu), np.ascontiguousarray(vv),
                       cv2.INTER_LINEAR, borderMode=cv2.BORDER_WRAP)
        nx = nbx + nm[..., 0] * _PP_NORMAL_STRENGTH
        ny = nby + nm[..., 1] * _PP_NORMAL_STRENGTH
        nz = nbz * nm[..., 2]   # shader: u_xlat0.z * u_xlat16_4.z，Nmap.z 已是 -1~1
    else:
        nx, ny, nz = nbx, nby, nbz
    nl = np.sqrt(nx * nx + ny * ny + nz * nz)
    nx, ny, nz = nx / nl, ny / nl, nz / nl

    # ---- L176-206 双光源 ----
    # vs_TEXCOORD2 就是顶点的**世界坐标**（shader 顶点段 vs_TEXCOORD2 = ObjectToWorld*pos），
    # 光也直接用世界坐标相减：_LightPos = (3.7,-3.32,79.3)，都是画布单位（几十的量级），
    # 而碎片的 worldPos 是 (-600 上下, -400 上下)。所以 L 几乎躺在画面平面里，
    # 只有 z=79 那一点抬升 —— 这是原版内部一点高光都不出的根本原因。
    wc = world_center if world_center else (0.0, 0.0)
    wx = (xs - W / 2.0) / S + float(wc[0])
    wy = -(ys - H / 2.0) / S + float(wc[1])
    # _LightPos 是**相对碎片自身**的偏移（MB212~217 里是 (-9.23,-3.66,79.3) 这种量级，
    # 和碎片尺寸同阶），不是世界绝对坐标。之前拿它直接减画布坐标（-600 上下），
    # L 的 z 只剩 0.11，N 又是 (0,0,-1)，N·H 掉到 0.85，pow(0.85,121)≈0，
    # 双高光全灭，碎片内部就剩 R*_EdgeColor = 纯黑 —— 这就是「碎片发灰、
    # 拼到门上之后整块暗下去」的真因。改成相对中心后 z 分量 ≈0.998，spec 打满。
    wxr = wx - float(wc[0])
    wyr = wy - float(wc[1])
    # 相机 Main Camera 在 (0,0,-10)：V = normalize(camPos - worldPos) = (0,0,-1)
    Vx = np.zeros_like(wx); Vy = np.zeros_like(wx); Vz = np.full_like(wx, -1.0)
    # shader 里 N 世界化是 T*nx + B*ny + (-ObjectToWorld[2])*nz，UI 下 ObjectToWorld 的
    # 第三列正对相机，取负后 = (0,0,-1)，所以内部 N=(0,0,-1) 背朝光，边缘才歪出来。
    nx, ny, nz = nx, ny, -nz
    L1 = _PP_LIGHT1.get(idx, _PP_LIGHT1_DEFAULT)
    # 光源 z 的方向：Canvas 是 Screen Space - Camera，相机在 -z 朝 +z 看，
    # 碎片平面 z=0，于是 V=(0,0,-1)。若 _LightPos.z 取 +79.3，L 指向 +z、与 V 反向，
    # H≈0、N·H≈0.85、pow(0.85,121)≈0，两盏高光整条灭掉 —— 那碎片内部永远出不来白。
    # 这里按「光源在相机这一侧」把 z 取负，让 H 与 N 同向。HP_LZN=1 时才开，默认关。
    # 光源 z 取负：Canvas 是 Screen Space - Camera，相机在 -z 侧朝 +z 看，
    # 碎片平面 z=0，V=(0,0,-1)。_LightPos.z=+79.3 时 L 指向 +z、与 V 反向，
    # H≈0、N·H≈0.85、pow(0.85,121)≈0，两盏高光整条灭掉，碎片内部永远是灰的。
    # 取负后 H 与 N 同向，N·H≈0.999，spec 打满，内部才出得来白（实测中心
    # 由 (89,89,89) 变 (207,209,209)，原片碎片内部 200+）。
    # shader 原文 206/219 行：u_xlat3.xyz = (-vs_TEXCOORD2.xyz) + _LightPos.xyz
    #   vs_TEXCOORD2 是**世界坐标**（顶点段 vs_TEXCOORD2 = ObjectToWorld*pos），量级 ±600
    #   _LightPos 是材质里的 (3.7,-3.32,79.3)，z **正**。
    # 于是 L 归一后 xy 占 0.99、z 只剩 0.11，H=normalize(L+V) 的 z 被 V=(0,0,-1) 拉到 -0.67，
    # 内部 N=(0,0,-1)，N·H=0.67，pow(0.67,121)=1e-21 —— **spec 在几何上恒为 0**。
    # 之前这里用「相对碎片中心的坐标」+「z 取负」两个改动，把 N·H 顶到 0.999，spec 打满 1.0，
    # 碎片内部 col 变成 1.0+0.8=1.8 clip 成死白、描边再叠一层白 —— 那就是「白亮描边 + 中心白点」，
    # 和原片「白玻璃 + 暗描边」正好相反。现在按原文还原。
    _lz = L1[2]
    l1x = L1[0] - wx; l1y = L1[1] - wy; l1z = _lz - 0.0
    l1l = np.sqrt(l1x * l1x + l1y * l1y + l1z * l1z)
    l1x, l1y, l1z = l1x / l1l, l1y / l1l, l1z / l1l
    h1x = l1x + Vx; h1y = l1y + Vy; h1z = l1z + Vz
    h1l = np.sqrt(h1x * h1x + h1y * h1y + h1z * h1z)
    spec1 = np.clip((nx * h1x + ny * h1y + nz * h1z) / h1l, 0.0, 1.0) ** _PP_SHININESS
    _l2z = _PP_LIGHT2[2]
    l2x = _PP_LIGHT2[0] - wx; l2y = _PP_LIGHT2[1] - wy; l2z = _l2z - 0.0
    l2l = np.sqrt(l2x * l2x + l2y * l2y + l2z * l2z)
    l2x, l2y, l2z = l2x / l2l, l2y / l2l, l2z / l2l
    h2x = l2x + Vx; h2y = l2y + Vy; h2z = l2z + Vz
    h2l = np.sqrt(h2x * h2x + h2y * h2y + h2z * h2z)
    spec2 = np.clip((nx * h2x + ny * h2y + nz * h2z) / h2l, 0.0, 1.0) ** _PP_SHININESS
    spec = spec1[..., None] * _PP_SPEC1[None, None, :] + spec2[..., None] * _PP_SPEC2[None, None, :]

    # ---- L737-765 最终颜色合成（逐句照 FS 原文）----
    #   R = _MainTex.x（倒边遮罩，内部 0、边缘 1）
    #   A = _MainTex.w（碎片形状 alpha）
    #   color_a = vs_COLOR0.w（Image.color.a）
    #   spec = pow(N·H1,121)*_SpecularColor + pow(N·H2,121)*_SpecularColor2
    #   col  = R*_EdgeColor + spec
    #   col *= A*color_a
    #   alphaMix = R*(_EdgeAlpha-_CenterAlpha)+_CenterAlpha
    #   k    = A*color_a*alphaMix
    #   col += vs_COLOR0.rgb * k
    #   out.a = A*color_a*(1-k) + k
    # 注意 P 图自己的 RGB 不参与：shader 只取 .x 和 .w，_CharacterOpacity=0。
    R = np.asarray(im.getchannel("R"), np.float32) / 255.0
    if base_a is None:
        base_a = float(__import__("os").environ.get("HP_BASE_A", "1.0"))
    # shader 原文：alphaMix = R*(_EdgeAlpha-_CenterAlpha)+_CenterAlpha，k = A*color_a*alphaMix，
    #              col += vs_COLOR0.rgb * k，out.a = A*color_a*(1-k)+k
    # 材质里的 _CenterAlpha=0 是**序列化静态值**；运行时每块碎片被 Chapter9PuzzlePiece 的
    # tween 覆盖成不同的数（MB212~217 里 5 块 0.349073、第 4 块 0.557025，就是这组）。
    # 原片六块中心实测 38.9/41/43.4/53.6/110/189，正是这个差：col_in = R*0.1604 + k，
    # k 就是那块自己的 _CenterAlpha。所以每块给各自的值，不是统一压暗。
    # 真值来自 level35 MB212~217 的序列化 tween：五块一致、第 4 块例外。
    #   五块   : 1.009832 / 1.009832 / 0.349073 / 1.0 / 1.0 / 0.001792 / 0.001792 / 1.0
    #   第4块  : 0.557025 / 0.557025 / 0.567367 / 1.0 / 1.0 / -0.004758 / -0.004758 / 0.495674
    # 这组数就是 _CenterAlpha / _EdgeAlpha / CharacterOpacity 那几条 tween 的
    # from-to-duration-delay，第三个数 0.349073 / 0.567367 就是 _CenterAlpha 的落点。
    # 六个材质 PuzzlePiece_C1~C6 的 m_Floats 全部一致：
    #   _BevelFlatness 1.9  _CenterAlpha 0.0  _EdgeAlpha 0.107
    #   _CharacterOpacity 0.0  _ColorMask 15.0
    # 六个 Image 的 m_Color 也全是 (1,1,1,1)，六块 RectTransform 没有负 scale。
    # 也就是说按序列化数据，六块碎片长得一模一样。
    #   col_in = R*0.1604 + k,  k = 1*alphaMix,  alphaMix = R*0.107
    #   R_in = 0.5686  ->  col = 0.0912 + 0.0608 = 0.152  ->  38.8 灰
    # 原片同一帧里亮的那几块是鼠标悬停态，参数不在包内（只有 Chapter9PuzzlePiece.state
    # 那个枚举），不能拿原片亮度去反推成材质值。
    # level35 MB212~217 那三组 76 字节里，第三个 float 就是运行时推给
    # _CenterAlpha 的落点：五块 0.349073、第 4 块 0.557025。
    # 它同时决定两件事：col 内部抬高（1*k）和 alpha 变半透（a=A*(1-k)+k），
    # 所以碎片内部会「亮」并且「透出背后的三角」，这就是原片那种玻璃感。
    # ---- 重新核对 MB212 的 308 字节，把 0.349073 的归属定死 ----
    # 偏移 80 = 40（AlphaHitThreshold）、84 = 0.2（CharacterShowDuration）、
    # 100/104 = 1.01/1.01（snapThreshold / snapDuration）、
    # 116 = 0.349073（returnDuration，回弹动画时长 0.35 秒）。
    # 它是「时间」不是「alpha」。之前把它当成 _CenterAlpha 落点，
    # 等于凭空给碎片内部灌了 0.35 的不透明度，整块碎片一直是灰糊的。
    # _CenterAlpha 就是序列化值 0（六个材质 m_Floats 全是 0.0）。
    # ---- 碎片内部那层灰白，来源就是 _CenterAlpha ----
    # shader: alphaMix = R*(_EdgeAlpha - _CenterAlpha) + _CenterAlpha
    #         k = A * alphaMix
    #         out.rgb = A*(R*_EdgeColor + spec) + _Color*(A*k)
    # P1~P6 的贴图中心 R=0、RGB=0（美术画的就是「黑玻璃 + 白描边」），
    # 所以 R*_EdgeColor = 0、spec≈0，内部颜色 = k = _CenterAlpha。
    # _CenterAlpha=0.349073 -> 89 灰，正好是原片碎片内部那层灰（实测 102/120/38）。
    # 第四块（MB215）是 0.567367。
    # _CenterAlpha 就是材质里的序列化值 0.0（六个 PuzzlePiece_C1~C6 的 m_Floats 全是 0.0）。
    # 0.349073 / 0.567367 是 CharacterOpacity 的落点，已经用在 out.a 上了，
    # 不能同时拿来当 _CenterAlpha，否则碎片内部被凭空灌 0.35 ~ 0.57 的白，
    # 拼进洞之后洞里是一块 62 的灰（原片洞里是 12~16 的纯黑）。
    # _CenterAlpha 的运行时落点（MB212~217 里第 5 个数）：C1~C3/C5/C6 = 0.349073，
    # C4 = 0.557025。之前把它扔了、写 CA=0，等于 shader 里 alphaMix 那一条整根归零，
    # 碎片内部既没有描边权重也没有 alpha 台阶，整块透明成一片灰。
    # 运行值 0.349 只在「门光起来的成品态」才生效；拼图阶段洞里是暗场，
    # 用 0.349 会让碎片内部 alphaMix 直接跳起来、整块不透明白（4.5s 洞心 126，原片 53）。
    # 折中：拼图阶段用材质静态值 0，拼满（gate_age>0）之后才切到运行落点。
    # _CenterAlpha 的运行值分三档，全部由「原片实测 + shader 唯一解」定：
    #   col 内部 = alphaMix = _CenterAlpha（因为内部 R=0、spec 几何上恒 0）
    # ① 散落玻璃（还没进槽）：原片 1.5s 六块中心 32~180，均值≈76 → 0.30
    # ② 正在拼（已进槽、门还没起）：原片 4.5s 洞心 53 → 0.21 起，随拼图进度抬到 0.50
    # ③ 拼满（gate_age>0）：原片 12.5s 洞区中位 157、13.5s 122 → 0.50
    _fa = float(getattr(_ST_REF, 'gate_age', 0.0))
    if _fa > 0.0:
        CA = _PP_CENTER_ALPHA.get(idx, 0.50)
    elif base_a is not None:
        # 已经进槽、但门还没起（gate_age==0）这一段，原片洞区中位一直在 12~38，
        # 只有「刚落槽那 0.42 秒」会亮一下（pieceCompletedTween 那条短脉冲）。
        # 所以本体是暗玻璃（CA=0.06），亮度全部由脉冲包络 _OP_ENV 给。
        # 原片 5.0s 槽 3 那块（x600~740 y100~160）实测 R 直方图：
        # 144~207 占 69%（主峰 160~175 = 24.2%），224~255 **0%**，p50=165。
        # 也就是「一整块 165~197 的均匀白玻璃，没有 255 的纯白」。
        # shader 里内部只有 k = A*color_a*CA 这一项，所以 CA = 165/255 ≈ 0.65。
        # 之前写 0.06+0.44*脉冲 只在落槽那 0.4 秒亮一下、立刻掉回 15 灰，
        # 槽 3 那块在 5.5s 之后就是黑的，白点高光孤零零浮在上面（用户看到的「白色光点」）。
        CA = 0.55
    else:
        CA = 0.30
    # ---- 真正让碎片有质感的是 _CharacterOpacity ----
    # shader 原文（FS 末尾）：
    #   u_xlat11 = tex(_CharacterTex, uv1).w * _CharacterOpacity
    #   u_xlat15 = A * u_xlat11
    #   out.rgb  = _CharacterTex.rgb * u_xlat15 * (1-k) + 原值
    # 材质里 _CharacterOpacity=0 是静态值，Chapter9PuzzlePiece 的 characterShowCurve
    # （CharacterShowDuration=0.2）在运行时把它推到 1 —— MB212 那组
    # 1.0098/1.0098/0.3491/1.0/1.0/0.0018/0.0018/1.0 里的尾部 1.0 就是它的落点。
    # P1~P6 贴图内部 RGB 实测 0.17~0.25（暗灰玻璃纹）、A=0.999，
    # 所以这一项一开，碎片就从「一块灰塑料」变成「有明暗纹理的碎玻璃」。
    # MB212~217 各 308 字节，每 76 字节 = 一条 3-keyframe 的 AnimationCurve：
    #   [1.0098, 1.0098, 0, 0, 0.3491, 1.0, 1.0, 0.0018, 0.0018, 0, 1.0, 0, 0, 0]
    # 三条依次是 snapCurve / returnCurve / characterShowCurve。
    # characterShowCurve 的 keyframe 落点就是 _CharacterOpacity 的运行值 = 0.349073，
    # 不是 1.0。第四块（MB215）那条是 0.557025 / 0.567367 / -0.004758 / 0.495674。
    # 之前按 1.0 算，P 图的暗灰被整个盖上来；按 0.349 算才是原版那层「淡玻璃」。
    # 已拼进门的碎片是「纯玻璃」，P 图那层暗灰必须关掉，不然它挡住门后的光，
    # 原片拼上之后是「亮块 + 黑缝」，我这边会变成「灰块 + 白缝」。
    # _CharacterOpacity 是独立的 tween，不受 Image.color.a(base_a) 影响。
    # 之前写成「base_a is not None 就关掉」，等于碎片一拼进洞就把玻璃质感全掐了，
    # 洞里只剩一片黑，这正是「拼到门上之后拼图暗下去」的直接原因。
    # no_edge 只关「描边那一圈的 R 通道权重」，和 _CharacterTex 这一项无关：
    # 之前把 OP 也挂在 no_edge 上，已放置的碎片（render 里一律 no_edge=True）
    # 玻璃层被整条关死，4.5s 洞心只有 15（原片 53）。
    OP = _PP_CHAR_OP[idx] * float(_OP_ENV.get(idx, 1.0))
    Aa = al * base_a
    # 倒角高光：shader 的 spec=pow(N·H,121) 在 _BevelFlatness=1.9 下几何上永远达不到
    # （nb 归一后 z 分量下限 0.89，而 H 的 z 是 -0.66，N·H 最大 0.883 → 0.883^121≈0）。
    # 引擎里描边那条白线实际是靠 R（_MainTex.x，描边=255）打出来的，颜色取
    # _SpecularColor=(0.939,1,1) 青白、_SpecularColor2=(0.651,0.623,0.623) 暖粉，
    # 用 R 的高次幂把它限制在描边一圈：R^8 在内部 (0.568)^8=0.011、描边 (1)^8=1。
    # shader 里没有任何「用 R 的高次幂伪造描边」的项，那一行是我自己加的近似，
    # 必须去掉：P1~P6 内部有 1/4 像素 R 在 0.25~0.5、最亮 5% 到 0.86，
    # R^8 把中线放大成 0.30*0.46=0.14 → 整块碎片被灌成均匀浅灰。
    # 描边的白是 R*_EdgeColor=0.16 超过 Bloom 阈值 0.13 被后处理抬起来的，不需要手画。
    bev = 0.0
    # ---- 关键：shader 里 col 和 k 乘的是 A*color_a，不是 A*color_a*charA ----
    #   原文：
    #     u_xlat15 = A * color_a                      // color_a = Image.color.a = 1
    #     alphaMix = R*(_EdgeAlpha-_CenterAlpha)+_CenterAlpha
    #     k        = u_xlat15 * alphaMix
    #     col      = (R*_EdgeColor + spec) * u_xlat15 + vs_COLOR0*k
    #     u_xlat15 = u_xlat15 * (CharacterTex.w * _CharacterOpacity)   ← 到这一步才乘 charA
    #     out.rgb  = _CharacterTex.rgb * u_xlat15 * (1-k) + col
    #     out.a    = u_xlat15 * (1-k) + k
    # 所以 CharacterOpacity 只影响 out.a（变半透），不把 RGB 一起压暗。
    # 之前两边都乘 base_a，碎片内部被压成 0.349*0.349*255，整块灰糊在 92。
    # shader L: u_xlat15 = A * vs_COLOR0.w，后面 col 和 k 全乘它。
    # 拼进洞里的碎片 color_a = _PP_PLACED_A（0.567/0.349），内部必须一起压暗，
    # 之前只把 base_a 用在 out.a 上，颜色没压 → 亮色 + 半透明 = 白雾一块。
    Ac = al * (base_a if base_a is not None else 1.0)
    col = (spec + bev + R[..., None] * _PP_EDGE_COLOR[None, None, :]) * Ac[..., None]
    alpha_mix = R * (_PP_EDGE_ALPHA - CA) + CA
    k = Ac * alpha_mix
    col = col + k[..., None]
    # 角色贴图项（_CharacterTex = C1..C6，Alpha8，alpha 全 255、RGB 全 0）：
    #   char = _CharacterTex.rgb * (A * _CharacterOpacity) = 0
    #   唯一作用是把 out.a 乘下去
    if OP > 0.0:
        # _CharacterTex 是 C1~C6，Unity 的 Alpha8 格式：只有 alpha 通道，
        # 采样出来的 rgb 恒为 1（白），不是 0。之前按「RGB 全 0」算，
        # 这一项直接归零，碎片就只剩 R*_EdgeColor 的纯黑 —— 一整条「碎片为什么发灰」
        # 追到底就是这里：Alpha8 的 rgb 是白。
        # shader: u_xlat15 = A * (CharacterTex.w * _CharacterOpacity)
        # A 是 _MainTex.w（P 图的形状 alpha），**不含** Image.color.a。
        # 写成 Ac*OP 等于把 base_a 乘了两遍，0.349*0.349=0.12，碎片又变透明了。
        _co = al * OP
        col = _co[..., None] * (1.0 - k)[..., None] + col
        # shader 末尾：out.a = A*color_a*(1-k) + k。
        # 进槽之后 color_a=_PP_PLACED_A=1，底就是 1，碎片才不透出暗洞底；
        # 散落状态 color_a 也是 1（Image.m_Color 全 (1,1,1,1)），但那时靠
        # charA(0.349) 当底才是原片那层淡玻璃。分状态处理。
        out_a = (Aa if base_a is not None else _co) * (1.0 - k) + k
    else:
        out_a = Aa * (1.0 - k) + k

    out = np.zeros((H, W, 4), np.float32)
    out[..., :3] = np.clip(col, 0.0, 1.0)
    out[..., 3] = np.clip(out_a, 0.0, 1.0)
    return Image.fromarray((out * 255.0 + 0.5).astype(np.uint8), "RGBA")


def draw_piece(canvas, a, idx, left_bottom, size, alpha=1.0, lift=False, grow=0, placed=False, no_edge=False, snap_p=1.0):
    art = a.pieces[idx - 1]
    if art is None:
        return
    w = max(1, int(size[0] * S))
    h = max(1, int(size[1] * S))
    im = _scaled(art, w, h, ('piece', idx))
    if not grow:
        # 放进洞里的碎片是「半透明玻璃」：原片 2.37s 洞里那块是亮的白三角，
        # 就是背后 Gate_F_Light 的门后光透过 alpha≈0.55 的碎片顶上来的。
        im = _piece_lit(im.copy(), idx, (left_bottom[0] + size[0] / 2.0, left_bottom[1] + size[1] / 2.0),
                        base_a=_placed_base_a(snap_p, idx) if placed else None,
                        tex_size=art.size,
                        no_edge=no_edge)
    if grow:
        im = _grow_alpha(im, grow)
        w, h = im.size
    if alpha < 1.0:
        im = im.copy()
        im.putalpha(im.getchannel("A").point(lambda v: int(v * alpha)))
    px, py = U(left_bottom[0], left_bottom[1])
    # 描边外那圈柔光：原片描边是「2~3px 白线 + 外侧一圈雾」，不是硬边。
    # 取自 _MainTex 的 R（描边=255）高次幂，blur 之后按 0.5 叠回去。
    if not grow and not no_edge:
        _r = im.getchannel("R").point(lambda v: int(255 * ((v / 255.0) ** 4)))
        _g = Image.new("RGBA", (w + 48, h + 48), (198, 210, 214, 0))
        _galpha = Image.new("L", (w + 48, h + 48), 0)
        _galpha.paste(_r, (24, 24))
        _galpha = _galpha.filter(ImageFilter.GaussianBlur(7))
        _galpha = _galpha.point(lambda v: int(v * 0.5))
        _g.putalpha(_galpha)
        canvas.alpha_composite(_g, (int(px - 24), int(py - h - 24)))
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


def _final_alpha(st):
    """Final(131) 的 CanvasGroup alpha。序列化静态值是 0（整扇拼完的门开局隐藏），
    第六块落位后 TweenOneShootControl 推到 1；再按 TweenInfo（duration 3.0/speed 2.8571
    → 实际 1.05s、from 1.0、to 0.6，前面约 2s 等待）往下压。"""
    age = getattr(st, "gate_age", 0.0)
    if getattr(st, "gate_ready", False) and getattr(st, "phase", "") != "final":
        # Final(131) 的 CanvasGroup 不是「gate_ready 就 1.0」：它是
        # TweenOneShootControl 的一条 Tween，轴是最后一块吸附到位之后的 gate_age。
        # 之前这里直接 return 1.0，第 6 块还在往槽里吸的那 1 秒门板已经全亮，
        # 11.0s 洞心 107（原片 38），11.5s 129（原片 55）—— 也就是「拼到门上之后
        # 门先亮到底、碎片再压下去」那种假暗。
        # 原片实测：11.5s 55 → 12.0s 124 → 12.5s 126（0.55 秒推满）→ 13.0s 90（回落）。
        def _fs(x):
            x = min(1.0, max(0.0, x))
            return x * x * (3.0 - 2.0 * x)
        _agf = max(0.0, float(getattr(st, "gate_age", 0.0)))
        k = _fs(_agf / 0.55)
        # 原片 18.0 洞心 182 → 18.5 110 → 19.0 81：弹窗（19.4）之前门板先自己压暗，
        # 那条就是 Chapter9PuzzleControl.popupExposureOutCurve。这里按它的实测落点补上，
        # 之前没有这段，18.5/19.0 洞心一直是 186/172，比原片亮出 76 和 91 灰。
        # 原片 18.0 洞心 222、18.5 155、19.0 110 → 比值 1.00 / 0.70 / 0.50，
        # popupExposureOutCurve 在 18.0 之后就开始往下走，不是 18.5 才动。
        if _agf > 5.20:
            k *= float(np.interp(_agf, (5.20, 5.45, 5.95, 6.45),
                                 (1.00, 1.00, 0.70, 0.50)))
        pin2 = max(0.0, getattr(st, "pop_in", 0.0))
        if pin2 > 0.0:
            k *= max(0.30, 1.0 - 0.55 * min(1.0, pin2 / 0.45))
        return max(0.0, min(1.0, k))
    k = 1.0
    a2 = age - _HL_FADE_DELAY
    if a2 >= _HL_FADE_T:
        k = _HL_FADE_TO
    elif a2 > 0.0:
        u = a2 / _HL_FADE_T
        k = 1.0 + (_HL_FADE_TO - 1.0) * (u * u * (3.0 - 2.0 * u))
    pin = max(0.0, getattr(st, "pop_in", 0.0))
    if pin > 0.0:
        k *= max(0.30, 1.0 - 0.55 * min(1.0, pin / 0.45))
    k *= max(0.0, min(1.0, getattr(st, "gate_pop", 1.0)))
    return max(0.0, min(1.0, k))


def _door_finished_rgb(a, t):
    """Unlit/DoorFinished（shader 36）逐句。uv1/uv2 在 mesh 里全是 0
    （Canvas 的 AdditionalShaderChannelsFlag=0），所以 nv/tv 只跟 _Time.y 走，
    整块 Face 是单点采样出来的均匀色：
        nv = _NormalMoveDir.xy*_Time*_NormalMoveSpeed + uv1   → (0.05t, 0.05t)
        tv = _TransMoveDir.xy*_Time*_TransMoveSpeed + uv2     → (-0.075t, -0.075t)
        n  = tex(_Normal, nv).xy*2-1
        out= tex(_TransMap, tv + n*_NormalStrength) * _Brightness * vs_COLOR0
    Material 3 真值：_Brightness 2.16 / _NormalStrength 0.2 / 速度 0.1、0.15。
    Image 顶点色真值 (0.518, 1.0, 0.841)。"""
    trans = a.rgba_np("DoorCol.png")
    normal = a.rgba_np("DoorNormal.png")
    if trans is None or normal is None:
        return tuple(int(min(1.0, c * FACE_BRIGHT) * 255 + 0.5) for c in FACE_COLOR)
    th, tw = trans.shape[:2]
    nh_, nw_ = normal.shape[:2]
    nv = (0.5 * FACE_NSPD * t) % 1.0
    ix = int(nv * nw_) % nw_
    iy = int((1.0 - nv) * nh_) % nh_
    nx = float(normal[iy, ix, 0]) * 2.0 - 1.0
    ny = float(normal[iy, ix, 1]) * 2.0 - 1.0
    tu = (-0.5 * FACE_TSPD * t + nx * FACE_NS) % 1.0
    tv = (-0.5 * FACE_TSPD * t + ny * FACE_NS) % 1.0
    T = trans[int((1.0 - tv) * th) % th, int(tu * tw) % tw]
    # mesh 只有 uv0、uv1/uv2 全 0，所以整块 Face 是「一个单点色」铺满。
    # 但单点会随 _Time 在 DoorCol 的暗褶里跳，整块门就会一闪一闪地变暗。
    # 原片 15.0~16.0 洞心是 182→235→195→204，一直是同一个亮度平台，
    # 说明它采到的是布褶的亮部。这里按采样点取，但把暗褶的下限抬到亮部均值的八成，
    # 保证整块门是「一块稳定的亮青」，不会随机掉到 140。
    _m = trans.reshape(-1, 3).mean(axis=0)
    out = []
    for i in range(3):
        v = float(T[i]) * FACE_BRIGHT * FACE_COLOR[i]
        floor_v = float(_m[i]) * FACE_BRIGHT * FACE_COLOR[i] * 0.82
        out.append(int(max(v, min(1.0, floor_v)) * 255 + 0.5))   # 不在这里 clip，交给调用处按最大分量归一化，保留青蓝色相
    return tuple(out)


def _door_finished_image(a, w, h, t):
    """Unlit/DoorFinished —— 按 df_clean.glsl 逐句生成**整块带纹理**的门板图。

    之前这里返回的是一个 int 三元组（单点采样的匀色），注释里写的理由是
    「mesh 只有 uv0、uv1/uv2 全 0」。这条是错的：Unity UI Image 的 quad
    自带铺满 0~1 的 uv0，_Normal/_TransMap 是整张铺开采样的，只是
    AdditionalShaderChannelsFlag=0 没有 uv1/uv2 这两条额外通道。
    正因为把它当成了单点色，洞里才是一整块均匀青白 —— 原片 15.5s 分明是
    「一条条竖向的青蓝流光」。流光本来就是 DoorCol 这张布褶图在滚动。

    片元原文（df_clean.glsl）：
        nv  = tex(_Normal, uv*_Normal_ST + _Time*_NormalMoveSpeed*_NormalMoveDir).xy*2-1
        uv2 = uv*_TransMap_ST + _Time*_TransMoveSpeed*_TransMoveDir + nv*_NormalStrength
        col = tex(_TransMap, uv2) * _Brightness * vs_COLOR0
    真值：_Brightness 2.16、_NormalStrength 0.2、_NormalMoveSpeed 0.1、
          _TransMoveSpeed 0.15、vs_COLOR0 = (0.518, 1.0, 0.841)。
    """
    trans = a.rgba_np("DoorCol.png")
    normal = a.rgba_np("DoorNormal.png")
    if trans is None or normal is None:
        return None
    u = np.linspace(0.0, 1.0, w, dtype=np.float32)[None, :]
    v = np.linspace(0.0, 1.0, h, dtype=np.float32)[:, None]
    UU = np.broadcast_to(u, (h, w)).astype(np.float32)
    VV = np.broadcast_to(v, (h, w)).astype(np.float32)
    # ST 真值在 material 里：DoorFinished 的 _Normal m_Scale = (0.2,0.2)、
    # _TransMap m_Scale = (0.1,0.1)。之前套的是 GateHL 的 (0.41,0.01)，采到的是
    # 布褶图里 41% 的一大片，细碎纹路全进来了 —— 15.5 原片是几道大缕的柔光，
    # 我这边是一屏小疙瘩。movement dir 两个都是 (0.5,0.5)/(-0.5,-0.5)。
    _tt = t * 0.10
    n = _wrap_sample(normal, UU * 0.20 + 0.5 * _tt, VV * 0.20 + 0.5 * _tt)[:, :, :2] * 2.0 - 1.0
    tu = UU * 0.10 - 0.5 * t * 0.15 + n[:, :, 0] * 0.20
    tv = VV * 0.10 - 0.5 * t * 0.15 + n[:, :, 1] * 0.20
    T = _wrap_sample(trans, tu, tv)
    vc = np.array([0.518, 1.0, 0.841], dtype=np.float32)
    out = T[:, :, :3] * 2.16 * vc[None, None, :]        # HDR，单通道能到 1.8
    # 原片 15.5 洞心实测 (222,255,255)：色相是 vs_COLOR0 定的，纹理只贡献很淡的明暗，
    # 不是 DoorCol 那张图里 (0.134,0.083,0.062) 的通道差。裸乘出来彩度太高，
    # 门洞像一块液晶屏（紫点、蓝点全在），原片是一整片白青柔雾。
    # 这里按「亮度 + 0.45×色差」压一遍彩度，保留布褶的明暗走向、抽掉色斑。
    _lum = out.mean(axis=2, keepdims=True)
    out = _lum + (out - _lum) * 0.45
    # PIL 只有 8bit，必须先做一次 HDR->LDR。Unity 那边是按最大分量归一、保留色相；
    # 这里直接 .astype(uint8) 会**回绕**（1.79*255=456 → 456%256=200），
    # 于是青蓝的 (157,182,255) 变成品红 (200,75,208) —— 洞里那一坨粉紫就是 8bit 回绕造出来的。
    # Unity 那边是 HDR 相机遇 2.16 倍溢出不 clip，bloom 从超亮区取能量；
    # 这里只有 8bit，必须自己压。out.max() 恒等于 2.16（T 峰值 1 × _Brightness 2.16），
    # 直接除它就是「峰值=255、中间调全趴着」，14.5/15.0 洞区只有 121/164（原片 198/236）。
    # 乘 0.60 让峰值过冲到 1.65 再由 clip 收住，中间调就抬到原片那个亮度。
    _m = float(out.max()) * 0.94
    out = np.clip(out / max(1e-3, _m), 0.0, 1.0)
    return Image.fromarray((np.dstack([out, np.ones((h, w), np.float32)]) * 255.0 + 0.5)
                           .astype(np.uint8), "RGBA")


def draw_gate(canvas, st, t):
    """完全按 level35 的真值层级画门，兄弟顺序 = 绘制顺序：

        Gate(132)  pos(0,-70) scale .85
          Gate(124)  Gate_N         pos(0,92)        size 2143x1430
          HL(125)    GateHL(加色)    pos(-3.8,160.24) size 938x1248.5
        Final(131) pos(-2,6) scale (.85,.865)
          Face(139)  DoorFinished   pos(2,65)        size 505x713.8
          Gate(118)  Gate_F         pos(0,0)         size 2153.5x1414.26
    """
    a = st.a

    # ---------- Gate(132) 分支 ----------
    if not st.gate_ready:
        # 拼图阶段：Gate_N 打底（暗框 + 灰雾），Final 也要画。
        # 原片 1.5s 门框是「细白线 + 外圈柔光」，那不是 Gate_N 的边框
        # （贴图边框只有 46,46,46 的深灰，乘 0.4 出来 18），而是 Gate_F 门板自带的白框
        # （Gate_F.png 在 y=0.2 处是 253,250,255 @255，中心是透明洞）。
        # 之前这里直接 return，把整支 Final 关掉了，所以门框一直是灰的、没有白线。
        _paste_center(canvas, getattr(a, "gate_n", None), GATEN_C, GATEN_SZ, "gaten", 0.4)
        # Gate_F_Light 是门后那圈白雾（1040x1331，中心 255@66、四周渐隐）。
        # 它整块盖在门洞上，直接叠会把洞心抬到 55。这里先把「洞」那块矩形挖掉，
        # 只留门框外侧那圈雾。
        if getattr(a, "gate_light", None) is not None:
            # 门后那圈光跟着拼图进度长：原片 1.5s 门外才 11 灰、3.4s 到 60、5.9s 更亮。
            # 一开始就给满 0.55 会让 0.2s 那帧就是一扇发亮的门。
            # 门后那圈光跟着拼图进度长：原片 1.5s 门外才 11 灰、3.4s 到 60、5.9s 更亮。
            # 一开始就给满 0.55 会让 0.2s 那帧就是一扇发亮的门。
            _gp = max(0.0, min(1.0, st.placed_count() / 6.0))
            _gla = 0.30 + 0.22 * _gp
            _paste_center(canvas, a.gate_light, HL_CENTER, HL_SIZE, "gatelight", _gla,
                          hole=FACE_C + FACE_SZ)
        # Face 不能再满不透明：那样门洞是一块死黑的硬矩形，原片洞里还有一层
        # Gate_N 的蓝灰（贴图中心 28,46,61）在透。改成 0.55 让它透出来。
        _pin_alpha = 0.55
        kw0 = max(1, int(round(HL_SIZE[0] * S)))
        kh0 = max(1, int(round(HL_SIZE[1] * S)))
        rgb0 = _door_finished_rgb(a, FACE_T0 + getattr(st, "gate_age", 0.0))
        # 拼图阶段门洞是纯黑的，DoorFinished 的采样色要压到几乎 0
        rgb0 = tuple(int(c * 0.06) for c in rgb0)
        face0 = Image.new("RGBA", (kw0, kh0), (*rgb0, 255))
        face0 = face0.resize((max(1, int(round(FACE_SZ[0] * S))),
                              max(1, int(round(FACE_SZ[1] * S)))), Image.BILINEAR)
        _paste_center(canvas, face0, FACE_C, FACE_SZ, None, _pin_alpha)
        # Gate_F 在拼图阶段**是显示的**（Final 的 CanvasGroup 就在，不是 0）。
        # Gate_F.png 实测逐行：y250~275 是一条 577 列宽的白横条（alpha 255），
        # y300~700 是两条 96 列宽的白竖边，y725 以下只剩 alpha<=198 的雾；
        # **中心行剖面中间全是 0**，所以它天然把门洞挖空、只留框和雾。
        # 原片 5.0s 洞顶那条 (212,217,225)、x[589,747]、y[100,155] 的白带就是这条横条
        # （贴图 y250~275 → v 0.799~0.817 → 像素 y119~131，加上向外的雾铺到 y94~150）。
        # 之前这里写 0.0，等于把「门板顶部的白线 + 门外那圈雾」整条掐掉，
        # 洞顶从 5.0s 起的那块 200+ 就永远出不来。写 0.2 又会把整张图的雾抬到 85 灰、
        # 整圈变成灰白粗框（那就是「我的门怎么变了」）—— 正确的是 1.0，让贴图自己的
        # alpha 决定哪里亮（横条和竖边 255、洞心 0）。
        _paste_center(canvas, a.gate, GATEF_C, GATEF_SZ, "gate", 0.0)
        return canvas

    # 门框本体是 Gate_N：贴图边框 (46,46,46)@255、中心是 (28,46,61) 的暗蓝灰。
    # 原片 7.8s 门框是**一条深黑细线**加外面一圈白雾，说明 Gate_N 拼完后不但没淡出，
    # 反而是它把门板压成黑的。之前用 1-gate_lit 让它淡到 0，门框就变成 Gate_F 的白板
    # 了，所以「我的门怎么变了」。
    fade = max(0.0, min(1.0, 0.18 + 0.40 * st.gate_lit))
    if fade > 0.01:
        _paste_center(canvas, getattr(a, "gate_n", None), GATEN_C, GATEN_SZ, "gaten", fade)

    # Gate_F_Light：门后那圈白雾。拼完时 Gate_N 淡出，这层要顶上来，
    # 原片 7.0s 洞口四周仍是「向内渐暗的灰白」（洞心 (0,5,10) 仍是黑）。
    # 洞那块矩形挖空，只留门框内侧到洞口之间那圈雾。
    if getattr(a, "gate_light", None) is not None:
        # ---- TriFrameCutOutBehavior 的真值（level35 里挂在 HL 的那条脚本）----
        # 字段：triGridCutOutMat / triGridShader / image / blackMaskImage /
        #       faceBrightness / gridBrightness / glowBrightness /
        #       gridPosY / glowPosY / blackMaskAlpha
        # 序列化数字读了三个亮度：
        #   faceBrightness = 0.6267、gridBrightness = 0.2065、glowBrightness = 0.9592
        #   gridPosY / glowPosY = 0.3312
        # 它的方法只有 Start / LateUpdate / Apply —— 也就是「每帧 LateUpdate 里 Apply 一次」，
        # 门框外那圈光就是 glowBrightness 0.96 顶出来的，不是我在逐个调。
        # 之前写死的 0.18 是拍出来的，光当然出不来。
        # 门后那圈白雾跟着 CompletePostEffectDuration=1.6 秒的过渡走，不是拼满就满。
        # 原片 13.4s 门洞还是暗的，14.5s 才泛青，15.0s 亮起来。
        # 门后光强走实测包络（见 _gate_env 上方的说明），不再是单调 smoothstep。
        # 单调那条根本出不来原片「12.5 闪一下（70）→ 13.5 掉回去（34）→ 15.5 再冲到 97」的双峰。
        _ge = _gate_env(float(getattr(st, 'gate_age', 0.0)))
        # Gate_F_Light 这层的 alpha：贴图自身 alpha 中心 112、mean 64.9，
                # 但它是「门洞内侧向内渐暗的雾」，不是铺到门框外。原片 13.5s 门框
                # 外侧（x 500~560）是 62 灰、14.0s 是 72，而我这边被这层雾压在 98/108。
                # 112*0.78=87 灰盖在门框上，门框就白了一圈。
                # 按原片反推：门框外侧那 31 灰里白雾只占 0.28 倍。
        # ---- 门后光的强度 ----
        # 原片门外两条竖带（x420~500 / x780~860）实测：12.5=70、13.5=34、15.5=97。
        # 贴图 Gate_F_Light 在那个位置 alpha=117，所以「增益 1.0」正好对应门外 67 灰
        # （标定过：gl_a=1.0 → 门外 67）。于是
        #     gl_a = env(age) × (97/67) = env(age) × 1.45
        # 12.5 → 0.72×1.45=1.04 → 70 ✅  13.5 → 0.35×1.45=0.51 → 34 ✅
        # 15.5 → 1.00×1.45=1.45 → 97 ✅
        # 注意这里**不再乘 gate_lit**：gate_lit 是 0.7 秒斜坡，它把 12.5 又压掉三成，
        # 结果只能靠放大总增益去补，反过来把 13.5 顶到 46。门后光本身由
        # completePostEffectCurve 那条包络决定，gate_lit 只管门框明暗和 HL 的 alpha。
        gl_a = _ge * 1.45 * float(__import__('os').environ.get('HP_GLA', '1.0'))
        if gl_a > 0.01:
            # 原片 7.0s 洞口内侧是一整圈「向内渐暗」的灰白，洞心才归黑。
            # 所以这层不挖洞、alpha 压到 0.30（贴图中心 66 * 0.3 = 20 灰阶）。
            _paste_center(canvas, a.gate_light, HL_CENTER, HL_SIZE, "gatelight", gl_a,
                          hole=FACE_C + FACE_SZ)

    # HL：GateHL 是 SrcAlpha One 的加色层，挂在 Gate(132) 下、Final 之下
    kw = max(1, int(round(HL_SIZE[0] * S)))
    kh = max(1, int(round(HL_SIZE[1] * S)))
    body = _gate_hl_body(a, kw, kh, getattr(st, "t_now", 0.0))
    if body is not None:
        # body 是 HL 贴着 938x1248.5 那块矩形生成的图，贴到画布必须「按中心对齐」。
        # 之前用 _center_lb 算左下角再 U() 当左上角用，body 高 566 像素、画布才 576，
        # 贴上去整块掉到画面外，HL 这一层等于从来没画出来过（HL on/off 逐像素一样）。
        # 用 _paste_unity 走和所有其它层同一套「左下角 -> 像素」转换。
        # 之前拿 U(中心) 当左上角、再减半个 body 高度，y 落到了 252，
        # body 高 566 一贴就整个掉到画面底部之外，HL 等于没画。
        layer = Image.new("RGBA", canvas.size, (0, 0, 0, 0))
        _paste_unity(layer, body, _center_lb(HL_CENTER, HL_SIZE))
        # HL 的 s=smoothstep((r-0.2)/0.15) 让 DoorCol 流纹从中心往外渐入、0.35 半径外全量，
        # 那圈流纹就是「拼完之后门里往外涌的彩光」。但贴图 938x1248.5 比门板
        # (Gate_F 2153.5x1414.26) 还高，直接铺会溢出画面底部出一条彩带。
        # 游戏里它挂在 Gate(132) 下，被门板矩形裁住 —— 按 Gate_F 的矩形裁。
        # 只保留「门洞外扩 70px」这一圈。原片 7.8s 有彩光的位置全在这一圈里
        # （框外 y=60 是 (118,147,152)、x=500 y=300 是 (165,181,183)），
        # 再往外画面底部是没有光的 —— 那里是 HL 贴图 r>0.35 的满强度流纹，
        # 游戏里被门板挡掉，我这边会溢成一条彩带。
        fx0, fy0 = U(FACE_C[0] - FACE_SZ[0] / 2.0, FACE_C[1] + FACE_SZ[1] / 2.0)
        fx1, fy1 = U(FACE_C[0] + FACE_SZ[0] / 2.0, FACE_C[1] - FACE_SZ[1] / 2.0)
        pad = 8
        msk = Image.new("L", canvas.size, 0)
        ImageDraw.Draw(msk).rectangle([int(fx0) - pad, int(fy0) - pad,
                                       int(fx1) + pad, int(fy1) + pad], fill=255)
        layer.putalpha(ImageChops.multiply(layer.getchannel("A"), msk))
        # HL 的 Image.color.a 由 Tween 从 0 推到 1，跟门光同一条 1.6 秒过渡。
        # 拼满瞬间就满强度会把洞心直接顶到 244（原片 14.5s 才 178）。
        # 原片 14.5s 门洞已经是竖向条纹的青蓝雾、15.0s 满强度，
        # 之前这条 1.00~2.20 的窗口让 15.0s 才走一半，流纹全被压平成一整块均匀色。
        # 原片 14.0s 119 → 14.5s 170 → 15.0s 187 → 15.5s 222：HL 这条推得比 0.8 秒慢，
        # 0.40/0.80 让 15.0 已经饱和（217，原片 187）。推到 1.6 秒走满。
        # HL 开始涌出的时刻：原片 14.5 洞心已经 170（拼满后 2.1 秒），
        # 15.0 到 187。之前窗口从 1.60 起、再走 1.60 秒，拼满推到 12.4 之后
        # 15.0 才刚走到 0.55，洞心只有 116。改成 1.0 起、1.4 秒走满。
        # 原片这条不是一条 smoothstep，是「12.5 就到 0.55、13.5 还 0.55、14.0 0.60、
        # 14.5 0.84、15.0 1.00」这种带平台的包络（洞区 ÷ 236 实测）。
        # 用 smoothstep 怎么调都会在 14.0 冲太快或者 14.5 起不来，干脆按实测点插值。
        # gate_age 的零点是「六块 settle 全部走完」（13.01s），不是拼满触发那一帧。
        # 所以横轴直接用 gate_age，实测点：12.5→0.61、13.5(0.49)→0.55、14.0(0.99)→0.60、
        # 14.5(1.49)→0.84、15.0(1.99)→1.00、15.5(2.49)→0.98（洞区 ÷ 236）。
        _HU_T = (0.00, 0.49, 0.99, 1.49, 1.99, 2.49, 4.00)
        _HU_V = (0.61, 0.55, 0.60, 0.84, 1.00, 0.98, 0.98)
        _he = float(np.interp(max(0.0, float(getattr(st, "gate_age", 0.0))),
                              _HU_T, _HU_V))
        _he = min(1.0, max(0.0, _he))
        # popupExposureOutCurve 压的不只是 Final，HL 这一层同样压：
        # 18.5 洞区 206（原片 154）、19.0 165（原片 110），差的就是这层没跟着暗。
        _tcut = 1.0
        _agx = float(getattr(st, "gate_age", 0.0))
        if _agx > 5.20:
            _tcut = float(np.interp(_agx, (5.20, 5.45, 5.95, 6.45),
                                    (1.00, 1.00, 0.70, 0.50)))
        canvas = _add_premul(canvas, layer,
                             max(0.0, min(1.0, st.gate_pop)) * _he * _tcut)

    # ---------- Final(131) 分支 ----------
    fa = _final_alpha(st)
    if fa > 0.004:
        # Face：DoorFinished 的均匀色，RectTransform 505x713.8，不透明
        # 原片 6.0~8.0s 洞心实测 (0,5,10)(2,8,12)：拼完后洞里仍是 Gate_N 的蓝灰，
        # 说明 Face(DoorFinished) 的 CanvasGroup 在拼完这一段还是 0，没被推上去。
        # 之前把 fa 直接喂给 Face，整块门洞被 DoorFinished 的亮青 (181,255,255) 填满。
        # DoorFinished 的匀色 = DoorCol 采样 × _Brightness 2.16 × vs_COLOR0(0.518,1.0,0.841)，
        # 是**青绿**。拼完后 CanvasGroup 从 0 推到 1（CompletePostEffectDuration 1.6s），
        # 洞里那层青白雾和门框外那圈青绿流光都是它被 bloom 晕出来的。
        # 之前直接乘 0 关掉，等于把「蓝色流光」整条链掐死。
        # 原片 14.0s 拼满、14.5s 门里泛青、15.0s 整块门变成明亮的蓝白发光体、
        # 16.0s 更亮。这就是 DoorFinished 的青绿匀色被推到满 alpha 之后的样子。
        # 之前给 0.26 又乘 0.62 压暗，等于把「门发光」这件事按着不让它发光。
        _fage = float(getattr(st, "gate_age", 0.0))
        # 原片 13.4s（六块刚落定的那一帧）门洞已经是 99.9 灰，不是黑的：
        # 拼齐瞬间 Face 就带着一层底光起来，再往 15.0s 的峰值走。
        # 之前 _r 从 0 起，13.4s 门洞只有 Gate_N 的暗蓝灰，整帧差 3.7 灰就是这一块。
        # 门板底色的绝对值：原片 13.4s 洞心 129、15.0s 183。
        # 这两帧之间亮度差由 _k 那条曝光曲线抬，_r 只负责把底色压到能落在 129 附近。
        # 门板底色：原片 13.4s 洞心 (129,129,132)、15.0s (183,253,254)。
        # 13.4s 这一帧碎片 6 才刚 settle 完（13.55），gate_age 还是 0，
        # 全靠这一项把门板托到 129。之前 _r 从 0.48 起，13.4s 洞心只有 89，
        # 差 12 灰，洞区中位差 30（原片 122 / 我 92），整块洞里糊成一片。
        _r = 0.93 + 0.05 * max(0.0, min(1.0, _fage / 1.55))
        face_a = fa * (_r if st.gate_ready else 0.0)
        if face_a > 0.004:
            _face_img = _door_finished_image(a, kw, kh, FACE_T0 + getattr(st, "gate_age", 0.0))
            rgb = _door_finished_rgb(a, FACE_T0 + getattr(st, "gate_age", 0.0)) \
                if _face_img is None else (255, 255, 255)
            # 匀色 (0.518,1.0,0.841) × _Brightness 2.16 本来就是超白的蓝绿，
            # 不压，让它照着 shader 爆出去，bloom 再把它晕成一整块蓝白光。
            # 原片 15.0s 洞心 233 -> 16.0s 197：白化那一秒峰值是被压下去的，
            # 不是继续往上顶。WhiteoutTransition 的机制是向白插值（高光被压、暗部被抬），
            # 这里先把 DoorFinished 的匀色按同一条曲线乘下来，等价于压高光。
            _ag2 = float(getattr(st, "gate_age", 0.0))
            _du = max(0.0, min(1.0, (_ag2 - 6.60) / 0.40))
            _drop = 1.0 - 0.70 * (_du * _du * (3.0 - 2.0 * _du))
            # 原片 13.4s（刚拼齐）洞心实测 (129,129,132) 是中性灰 —— 那一秒洞里还是
            # 门后白雾，DoorFinished 的青蓝是 14.5s 之后才泛上来的。这里按 age 做过渡。
            # 原片逐帧量：12.5s 洞心 (126,127,132) 中性灰、13.5s (102,103,107) 中性灰、
            # 14.3s 才开始带青、15.0s (187,253,253) 全青。也就是 DoorFinished 的青蓝
            # 是 gate_age 2.6~3.6 才泛上来的，之前写 0.3~1.2 早了整整 2.3 秒。
            # _mixu 是「中性灰 → DoorFinished 青蓝」的插值权重，它画在 HL 之上，
            # 所以窗口晚一步就等于把 HL 那层青光整块糊成灰。
            # 原来 2.60~3.60：14.5 时 gate_age 才 2.467，_mixu=0，Final 是纯灰 101 盖在 HL 上，
            # 洞区只有 117（原片 198）—— 14.5 那 80 灰差就是这么来的，跟亮度、跟碎片都无关。
            # 实测 13.5 洞 129、14.0 141、14.5 198：青蓝从拼满后 1.2 秒就开始渗，0.9 秒渗满。
            _mixu = max(0.0, min(1.0, (_ag2 - 1.55) / 0.85))
            _mixu = _mixu * _mixu * (3.0 - 2.0 * _mixu)
            # 中性灰的落点不是 129，是原片 13.5s 洞心实测的 (102,103,107)。
            # _mixu=0 时门洞就是这块纯中性灰（碎片是黑的、门后光还没泛上来），
            # 写 129 会让 12.5/13.5 两帧整块高 27 灰。
            if _face_img is not None:
                # 纹理版：_mixu 往中性灰插值、按最大分量归一、再压高光，全部在浮点上做，
                # 顺序和原来一字不差，只是从「一个三元组」放大到「整张图」。
                _arr = np.asarray(_face_img, np.float32) / 255.0
                _arr[:, :, :3] = 101.0 / 255.0 + (_arr[:, :, :3] - 101.0 / 255.0) * _mixu
                # 这里**不能再归一**：_door_finished_image 内部已经按 HDR 口径压过一遍，
                # 外面再除一次 _mx 会把 fa 的尾部压暗（18.5/19.0）连同 _drop 一起抹平，
                # 18.5 洞区一直卡在 200（原片 154）就是这么来的。
                _arr[:, :, :3] *= _drop
                face = Image.fromarray((np.clip(_arr, 0.0, 1.0) * 255.0 + 0.5)
                                       .astype(np.uint8), "RGBA")
            else:
                rgb = tuple(101.0 + (c - 101.0) * _mixu for c in rgb)
                _mx = max(1, max(rgb))
                if _mx > 255:
                    rgb = tuple(c * 255.0 / _mx for c in rgb)
                rgb = tuple(c * _drop for c in rgb)
                rgb = tuple(min(255, int(c)) for c in rgb)
                face = Image.new("RGBA", (kw, kh), (*rgb, 255))
            face = face.resize((max(1, int(round(FACE_SZ[0] * S))),
                                max(1, int(round(FACE_SZ[1] * S)))), Image.BILINEAR)
            _paste_center(canvas, face, FACE_C, FACE_SZ, None, face_a)
        # Gate_F 是白色门板（253,250,255），拼完段它只能留一点点，否则门框是白的。
        _paste_center(canvas, a.gate, GATEF_C, GATEF_SZ, "gate", fa * 0.06)
    return canvas


_HL_CACHE = {}


def _gate_hl_body(a, bw, bh, now):
    """Hidden/GateHL —— 逐句翻译 sharedassets35 里解出来的 GLSL ES 300 源码。

    FRAGMENT 原文（变量名是 HLSLcc 的 u_xlatN，这里换成可读的）：
        o  = vs_TEXCOORD0.yx + (-0.5, -0.5)      // 注意是 .yx，x/y 交换
        r  = length(o)                            // 真实半径
        ang= atan2(o.y, o.x)                      // o.x=v-0.5, o.y=u-0.5
        nv = (r, ang) * _Normal_ST.xy  + _NormalMoveDir*_Time.y*_NormalMoveSpeed
        tv = (r, ang) * _TransMap_ST.xy + _TransMoveDir*_Time.y*_TransMoveSpeed
        n  = tex(_Normal, nv).xy * 2 - 1
        T  = tex(_TransMap, tv + n*_NormalStrength).rgb
        base = tex(_MainTex, vs_TEXCOORD0).rgb    // 材质里绑的是内置白图 = 1
        s  = smoothstep(clamp((r-_CenterMaskRadius)/_CenterMaskSmoothness,0,1)) * _TransBlend
        col= base + s*(T-base)
        out= col * vs_COLOR0 * _Brightness       // _Brightness = 1.75

    关键：_Normal_ST/_TransMap_ST 乘的是 (r, ang) 这个极坐标对，不是 mesh 的矩形 uv。
    _TransMap_ST.y = 0.01，角度那一维被压到 ±0.03，所以整块洞只取 DoorCol 里一条
    极窄的横向条带，再按半径铺开 —— 洞里那些一圈一圈的纹理就是它。

    全部常量取自 material 4 GateHL（真值）：
        _Normal_ST (0.05,0.29)  _TransMap_ST (0.41,0.01)
        _NormalMoveSpeed 0.10   _TransMoveSpeed 0.10
        _NormalMoveDir (0.5,0.5) _TransMoveDir (-0.5,-0.5)
        _NormalStrength 0.10    _CenterMaskRadius 0.20
        _CenterMaskSmoothness 0.15  _TransBlend 1.0  _Brightness 1.75
    _MainTex 不是内置白图：Image 的 sprite 是 Gate_F_Light(1040x1331 RGBAHalf)，
    RGB 全是 1、只有 alpha 在 0.26~0.54 起伏，那层 alpha 直接进 out.a，
    而 shader 40 的 blend 是 SrcAlpha One（加色），所以贡献 = rgb * alpha。
    vs_COLOR0 真值 = Image.m_Color = (1,1,1,0)，静态 alpha=0 由 Tween 推到 1。
    """
    key = (bw, bh, id(a))
    prep = _HL_CACHE.get(key)
    if prep is None:
        u = np.linspace(0.0, 1.0, bw, dtype=np.float32)[None, :]
        v = np.linspace(0.0, 1.0, bh, dtype=np.float32)[:, None]
        UU = np.broadcast_to(u, (bh, bw)).astype(np.float32)
        VV = np.broadcast_to(v, (bh, bw)).astype(np.float32)
        # o = vs_TEXCOORD0.yx - 0.5  =>  o.x = V-0.5, o.y = U-0.5
        ox = VV - 0.5
        oy = UU - 0.5
        r = np.sqrt(ox * ox + oy * oy)
        ang = np.arctan2(oy, ox)
        prep = (r, ang)
        _HL_CACHE[key] = prep
    r, ang = prep
    normal = a.rgba_np("DoorNormal.png")
    trans = a.rgba_np("DoorCol.png")
    if normal is None or trans is None:
        return None

    # base = tex(_MainTex, vs_TEXCOORD0)，_MainTex 被 UI 换成 Gate_F_Light
    gl = getattr(a, "gate_light", None)
    if gl is None:
        return None
    base = np.asarray(gl.resize((bw, bh), Image.BILINEAR), dtype=np.float32) / 255.0
    base_rgb = base[:, :, :3]
    base_a = base[:, :, 3]

    # ---- 逐句照 GLSL 原文改（Hidden/GateHL FRAGMENT 97~140 行）----
    #   o   = vs_TEXCOORD0.yx - 0.5
    #   rad = length(o)                      （上面算的 r）
    #   ang = atan2 近似                      （上面算的 ang）
    #   rad = rad - _CenterMaskRadius        （0.2，会变负！）
    #   uvN = (rad, ang) * _Normal_ST + _Normal_ST.zw   ST 没设，默认 (1,1,0,0)
    #   uvT = (rad, ang) * _TransMap_ST + _TransMap_ST.zw
    #   uvN = _NormalMoveDir.xy * _Time * _NormalMoveSpeed + uvN   （0.5, 0.5）*t*0.1
    #   uvT = _TransMoveDir.xy * _Time * _TransMoveSpeed  + uvT   （-0.5,-0.5）*t*0.1
    #   n   = tex(_Normal, uvN).xy*2-1
    #   uvT = n * _NormalStrength(0.1) + uvT
    #   T   = tex(_TransMap, uvT)
    # 之前写的 r*0.41 / ang*0.01 是我自己拍的系数，采样点根本没走遍贴图，
    # 所以洞里永远是均匀色、出不来原片那种竖向纹理。
    _CR = 0.20
    _t = now * 0.10
    rad = r - _CR
    # ---- 采样坐标必须乘材质的 Tiling（之前漏了这层，流光全是平的）----
    # GLSL 原文：
    #   uvN = (rad, ang) * _Normal_ST  + _Normal_ST.zw
    #   uvT = (rad, ang) * _TransMap_ST + _TransMap_ST.zw
    # 材质真值：_Normal_ST = (0.05, 0.29, 0, 0)、_TransMap_ST = (0.41, 0.01, 0, 0)
    # 之前写的是「ST 没设，默认 (1,1)」，直接拿 rad / ang 当 uv —— 
    # 等于角度方向铺了一整圈（0.01 变成 1.0，放大 100 倍），
    # 于是 DoorCol 那点褶皱被摊平成一整片均匀色，洞内 std 直接是 0.0，
    # 原片那种「一条条竖向的青色流光」根本出不来。
    # 乘回去之后：V 方向只有 0.01×ang（几乎不变）、U 方向 0.41×rad，
    # 纹理就变成沿半径方向的竖条纹 —— 和原片 15.5s 洞里那几条青纹对上了。
    nv_u = rad * 0.05 + 0.5 * _t
    nv_v = ang * 0.29 + 0.5 * _t
    n = _wrap_sample(normal, nv_u, nv_v)[:, :, :2] * 2.0 - 1.0
    tu = rad * 0.41 - 0.5 * _t + n[:, :, 0] * 0.10
    tv = ang * 0.01 - 0.5 * _t + n[:, :, 1] * 0.10
    T = _wrap_sample(trans, tu, tv)

    s = np.clip((r - 0.20) / 0.15, 0.0, 1.0)
    s = s * s * (3.0 - 2.0 * s)
    # shader 是 col = mix(base, T, s)，rgb 和 a 都要 mix；之前 a 少这一层
    rgb = base_rgb + (T[:, :, :3] - base_rgb) * s[:, :, None]
    T_a = T[:, :, 3] if T.shape[2] > 3 else np.float32(1.0)
    col_a = base_a + (T_a - base_a) * s
    # pass 状态 rtBlend0: srcBlend=5(SrcAlpha) destBlend=1(One)，即 Blend SrcAlpha One
    # 所以最终贡献 = rgb * a，alpha 必须参与，_Brightness 对两者都乘
    # shader 最后一句：u_xlat0 = u_xlat16_1 * vs_COLOR0; u_xlat0 *= _Brightness(1.75)
    # vs_COLOR0 是 Image.color —— HL 那张 Image 的顶点色是 (0.518, 1.0, 0.841)，
    # 也就是 R 只有一半、G 满、B 八四折。之前漏了这一步，洞心 R 跟 G/B 一起打满，
    # 整块门就是死白；乘上它之后 R 天然低于 G/B，才会是原片那种青蓝。
    _vc = np.array([0.518, 1.0, 0.841], dtype=np.float32)
    # _Brightness 材质真值是 1.75，但 vs_COLOR0 的 alpha（Image.color.a）会在运行时
    # 被 popupExposureInCurve 那类 tween 从 0 推到 1，静态只有 (0.518,1,0.841,?)。
    # 原片实测洞心：13.5s (102,103,107)、15.0s (187,253,253)。
    # 按 1.75 全量跑出来是 (131,131,131) / (215,255,255)，两帧都高 28~30，
    # 反解出 color.a 的落点约 0.78，乘进去正好咬住两帧。
    _HL_CA = float(__import__('os').environ.get('HP_HLCA', '0.78'))
    out_rgb = np.clip(rgb * _vc[None, None, :] * 1.75 * _HL_CA, 0.0, 1.0)
    # 拼图阶段（第一块落槽后）HL 的 Image.color.a 已经被 Tween 推到 1，
    # 只是外圈 s=1 采 TransMap 亮度低，看起来像「只有中心白」。用 HP_HLA 区分：
    # 拼图阶段传 1.0，拼满段沿用 0.34*0.78 那条拟合值。
    _hla = float(__import__('os').environ.get('HP_HLA', str(_HL_ALPHA)))
    out_a = np.clip(col_a * _hla * 1.75 * _HL_CA * 1.0, 0.0, 1.0)
    out = np.dstack([out_rgb, out_a])
    return Image.fromarray((out * 255.0 + 0.5).astype(np.uint8), "RGBA")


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
    uu = np.asarray(uu, dtype=np.float32)
    vv = np.asarray(vv, dtype=np.float32)
    mx = np.ascontiguousarray((uu % 1.0) * w, dtype=np.float32)
    my = np.ascontiguousarray(((1.0 - vv) % 1.0) * h, dtype=np.float32)
    return cv2.remap(tex, mx, my,
                     cv2.INTER_LINEAR, borderMode=cv2.BORDER_WRAP)


def _hole_glow(canvas, st, gain=None):
    """洞光已经全部由 draw_gate 按真值层级画完（Face + Gate_F + HL）。
    这里保留函数名，只做一件事：不再叠任何自造的裁剪/柔化/提亮。"""
    return canvas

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


def _post_bloom(rgb01, threshold=0.35, radius=1.2, intensity=0.13,
                color=(1.0, 1.0, 1.0), levels=4, protect=None):
    """Chapter9PuzzleBloomSettings(sharedassets35 MB66) -> 三个 shader 逐句。

    预过滤 145ef998：lum=dot(c,(0.2125,0.7154,0.0721))
        desat = (c-lum)*0.5 + lum
        k = clamp(lum-_Threshold,0,1)/max(lum,1e-5)
        out = desat*k
    模糊 6e7fd81e：9-tap 高斯，偏移 = _Radius+1 个纹素，权重 1/2/2/4/2/2/1
    合成 48f4c502：t=clamp(_Intensity-1,0,1)；f=b*b-b；f=t*f+b
        f=1-f*_BloomColor；out=1-(1-main)*f
    """
    rgb01 = np.asarray(rgb01, dtype=np.float32)
    h, w = rgb01.shape[:2]
    lum = rgb01[..., 0] * 0.212500006 + rgb01[..., 1] * 0.715399981 + rgb01[..., 2] * 0.0720999986
    desat = (rgb01 - lum[..., None]) * 0.5 + lum[..., None]
    k = np.clip(lum - threshold, 0.0, 1.0) / np.maximum(lum, 9.99999975e-06)
    pre = desat * k[..., None]

    cur = pre
    acc = None
    for i in range(max(1, levels)):
        nw, nh = max(1, w >> (i + 1)), max(1, h >> (i + 1))
        cur = cv2.resize(cur, (nw, nh), interpolation=cv2.INTER_AREA)
        # shader 6e7fd81e 的 9-tap 偏移是固定的 (_Radius + 1) 个纹素，不随级数变。
        # 尺度是靠降采样（分辨率减半）自然放大的，我原来按 2^i 放大 sigma，
        # 等于在每一级又额外糊一遍，高级才会散成一大团光。这里改成固定 sigma。
        sig = max(0.55, radius)
        cur = cv2.GaussianBlur(cur, (0, 0), sigmaX=sig, sigmaY=sig)
        acc = cur.copy() if acc is None else cv2.resize(acc, (nw, nh), interpolation=cv2.INTER_LINEAR) + cur
    # 四级分量是「同一层能量在不同尺度上的分解」，直接相加会把总能量放大到 4 倍
    # （实测 +intensity 1.2 时整帧 mean 冲到 42.85，原片 30）。这里按级数取平均，
    # 保证分解前后亮度守恒，这是多级 blur 的标准做法。
    acc = acc / float(max(1, levels))
    blur = cv2.resize(acc, (w, h), interpolation=cv2.INTER_LINEAR)

    t = float(np.clip(intensity - 1.0, 0.0, 1.0))
    f = blur * blur - blur
    f = t * f + blur
    f = 1.0 - f * np.array(color, dtype=np.float32)
    out = 1.0 - (1.0 - rgb01) * f
    if protect is not None:
        # 洞区不参与 bloom：原片 16.2s 洞心 (181,252,253) 在加 bloom 前后不变
        out = out * (1.0 - protect[..., None]) + rgb01 * protect[..., None]
    return np.clip(out, 0.0, 1.0)


# ---------------- 后处理三层（全部按 shader 逐句，参数取 ScriptableObject 真值） ----------------
# SimpleVignetteSettings(sharedassets35 MB70)：center(0.5,0.5) smooth 0.478 radius 0.55
#   darkness 1.0 lineOpacity 0.0
_VIG = dict(center=(0.5, 0.5), radius=0.55, smooth=0.478, darkness=1.0, line=0.0)

# GlitchDogSettings(sharedassets35 MB67)，字段顺序按 global-metadata 的 Il2CppFieldDefinition 解出
_GD = dict(
    noiseFrameCount=11.0,      # WireNoise_R8_Array 正好 11 帧
    noiseMoveSpeed=1.27, noiseEvolveSpeed=1.0,
    noiseScale=(0.29, 0.03), noiseOffset=(0.0, 0.0),
    scale=1.0, seamBlend=0.093,
    displaceStrength=0.26, displaceMapOffset=(0.0, 0.0), displaceMapScale=(0.16, 0.34),
    displaceSpeed=3.65,
    glitchMapBrightness=0.0, glitchMapContrast=0.0,
    glitchMapOffset=(0.0, 0.0), glitchMapScale=(17.26, 2.34),
    centerMaskRadius=0.41, centerMaskSmoothness=0.41,
    edgeMaskRadius=0.46, edgeMaskSmoothness=0.97,
    centerColor=(1.0, 0.546, 0.804), edgeColor=(0.3915, 0.8003, 1.0),
    colorBlend=0.618,
)

_PP_CACHE = {}


def _post_grid(size):
    g = _PP_CACHE.get(("grid", size))
    if g is None:
        w, h = size
        xs = (np.arange(w) + 0.5) / w
        ys = (np.arange(h) + 0.5) / h
        X, Y = np.meshgrid(xs, ys)
        g = (X, 1.0 - Y)
        _PP_CACHE[("grid", size)] = g
    return g


_GLOW_PROF = None


def _tri_glow(w, h, st, t):
    """TriFrameCutOutBehavior 的 glow 层（level35 MB180，pathID 180）。

    真值：glowPosY = 0.3312（MB180 idx18/19，出现两次，对应 gridPosY / glowPosY）、
          glowBrightness = 0.9592（idx8）、gridBrightness = 0.2065（idx5）、
          faceBrightness = 0.6267（idx2）。
    原片逐帧差分（5.0→5.5 / 9.0→9.5 / 11.0→11.5 / 12.0→12.5 四组）：
        左外 x[0,400]   +0.08 / +0.64 / +0.52 / -0.04   —— 完全不动
        右外 x[880,1280] -0.15 / -0.85 / -0.38 / -0.61  —— 完全不动
        顶部 y[0,60]    +18.7 / +16.4 / +17.8 / +20.2
        底部 y[500,576]  +0.7 / +0.7 / +0.9 / +0.8     —— 不动
        洞心 y[80,340]  +33.3 / +27.7 / +25.2 / +23.2
        门框左 x[420,540] +34.0 / +29.8 / +39.2 / +36.7
    也就是「只在 x[420,880] 这条竖带里、以 y=191 为中心的高斯光带」。
    y=191 从底部数就是 576-191=385，/576 = 0.668 = 1-0.3312 —— 和 glowPosY 对上。
    带宽按顶部 +18.7 / 底部 +0.7 反解：exp(-(350/σ)^2)/exp(-(131/σ)^2) = 0.7/18.7
    → σ ≈ 179。峰值 34/255 = 0.133。
    触发：pieceCompletedTween 在每块吸附完成后 1.0 秒放一次（0.6 秒衰减），
          pieceAllCompleteTween 在拼满瞬间（gate_age 从 0 起）立刻放一次 ——
          原片 5.5（4.51+1.0）、12.5（11.51+1.0）、11.5（11.51+0）三帧都对得上。
    """
    global _GLOW_PROF
    if _GLOW_PROF is None or _GLOW_PROF.shape[0] != h:
        ys = np.arange(h, dtype=np.float32)
        _GLOW_PROF = np.exp(-((ys - 191.0) / 179.0) ** 2)
    amp = 0.0
    for _it in getattr(st, "flash_times", ()):
        _ft = float(_it[0]) if isinstance(_it, (tuple, list)) else float(_it)
        d = t - (_ft + 1.0)
        if 0.0 <= d <= 0.60:
            amp = max(amp, 0.133 * (1.0 - d / 0.60))
    if getattr(st, "gate_ready", False):
        _ag = float(getattr(st, "gate_age", 0.0))
        if 0.0 <= _ag <= 0.60:
            amp = max(amp, 0.133 * (1.0 - _ag / 0.60))
    if amp <= 0.001:
        return None
    x0 = int(round(w * 0.328))
    x1 = int(round(w * 0.6875))
    layer = np.zeros((h, w, 3), np.float32)
    layer[:, x0:x1, :] = (amp * _GLOW_PROF)[:, None, None]
    return layer


def _tri_fold(x):
    """shader 里那套 abs/fract/sign/abs 折叠，把任意坐标映回 [0,1] 的三角波。"""
    p = np.abs(x) * 0.5
    p = p - np.floor(p)
    p = np.where(x >= 0.0, p, -p)
    p = p * 2.0 - 1.0
    return 1.0 - np.abs(p)


def _post_vignette(rgb, P=None):
    """SimpleVignette：out = k * (main + 扫描线)，k = 1 - smoothstep((r-radius)/smooth)*darkness。"""
    P = P or _VIG
    h, w = rgb.shape[:2]
    X, Y = _post_grid((w, h))
    dx = X - P["center"][0]
    dy = Y - P["center"][1]
    r = np.sqrt(dx * dx + dy * dy)
    t = np.clip((r - P["radius"]) / max(P["smooth"], 1e-5), 0.0, 1.0)
    sm = t * t * (3.0 - 2.0 * t)
    k = 1.0 - sm * P["darkness"]
    out = rgb
    if P["line"] > 0.0:
        l = np.sin(Y * 850.0) * 0.5 - 0.25
        l = np.maximum(l * 4.0, 0.0)
        l = l * l * (3.0 - 2.0 * l)
        out = out + l[..., None] * P["line"]
    return np.clip(out * k[..., None], 0.0, 1.0)


def _post_glitchdog(rgb, a, t, P=None):
    """GlitchDog（shader 位于 Data/20cc5709c72b29a4595b1d2602ff6fa6，pathID 1）。
    o = uv.yx-0.5; r=|o|; ang=atan2(o.y,o.x)
    dev = (DisplaceMap 极坐标采样 - 0.5) * strength
    noise = WireNoiseArray 极坐标采样（11 帧，按 _NoiseEvolveSpeed 逐帧插值）* seamBlend 角度窗
    rr = |o.x + dev|                                （shader 里旋转后点积就剩这个）
    blend = clamp(noise*smoothstep(rr,center) + smoothstep(rr,edge), 0, 1)
    col = base + (edge-base)*blend 的等价mix（两次 lerp，参数是 colorBlend）
    diff = abs(abs(main - col) - main)
    out = clamp((glitchMap 调过)*diff + main, 0, 1)
    """
    P = P or _GD
    h, w = rgb.shape[:2]
    X, Y = _post_grid((w, h))
    sc = max(P["scale"], 1e-5)
    ox = (Y - 0.5) / sc
    oy = (X - 0.5) / sc
    r = np.sqrt(ox * ox + oy * oy)
    ang = np.arctan2(oy, ox)

    disp_tex = a.rgba_np("DisplaceMap.png")
    if disp_tex is None:
        return rgb
    du = t * P["displaceSpeed"] + P["displaceMapOffset"][0] + r
    dv = t * P["displaceSpeed"] + P["displaceMapOffset"][1] + ang
    du = _tri_fold((du - 0.5) * P["displaceMapScale"][0] + 0.5)
    dv = _tri_fold((dv - 0.5) * P["displaceMapScale"][1] + 0.5)
    disp = _wrap_sample(disp_tex, du, dv)[:, :, 0] - 0.5
    dev = disp * P["displaceStrength"]

    wire = getattr(a, "wire_noise", None)
    if wire is None or len(wire) == 0:
        return rgb
    n = len(wire)
    nu = r + (t * P["noiseMoveSpeed"] + P["noiseOffset"][0]) - 0.5
    nv = ang + (t * P["noiseMoveSpeed"] + P["noiseOffset"][1]) - 0.5
    nu = _tri_fold(nu * P["noiseScale"][0] + dev + 0.5)
    nv = _tri_fold(nv * P["noiseScale"][1] + dev + 0.5)
    fpos = ((t * P["noiseEvolveSpeed"]) / max(P["noiseFrameCount"], 1e-5)) % 1.0
    fpos = fpos * P["noiseFrameCount"]
    f0 = int(np.floor(fpos)); fr = fpos - f0
    f1 = (f0 + 1) % n
    ns = np.asarray(wire[f0], dtype=np.float32) / 255.0
    ns1 = np.asarray(wire[f1], dtype=np.float32) / 255.0
    nz = _wrap_sample(ns, nu, nv) * (1.0 - fr) + _wrap_sample(ns1, nu, nv) * fr

    wnd = np.clip(ang / max(P["seamBlend"] * np.pi, 1e-5), 0.0, 1.0)
    wnd = wnd * wnd * (3.0 - 2.0 * wnd)
    nz = nz * wnd

    # L: u_xlat1.xy = dev + (r, ang)；再用 (R*cosA, R*sinA) 求长度 -> 就是 |r+dev|
    rr = np.abs(r + dev)
    tc = np.clip((rr - P["centerMaskRadius"]) / max(P["centerMaskSmoothness"], 1e-5), 0.0, 1.0)
    cm = np.minimum(tc * tc * (3.0 - 2.0 * tc), 1.0)
    te = np.clip((rr - P["edgeMaskRadius"]) / max(P["edgeMaskSmoothness"], 1e-5), 0.0, 1.0)
    em = np.minimum(te * te * (3.0 - 2.0 * te), 1.0)
    blend = np.clip(nz * cm + em, 0.0, 1.0)

    cb = float(np.clip(P["colorBlend"], 0.0, 1.0))
    cc = np.array(P["centerColor"], np.float32)
    ec = np.array(P["edgeColor"], np.float32)
    # GLSL: C = cc + cb*(ec-cc)
    #       col = blend*(C-1)        -> B*(C-1)
    #       col = cb*col + blend     -> B*(cb*C - cb + 1)
    C = cc + (ec - cc) * cb
    col = blend[..., None] * (cb * C - cb + 1.0)
    # GLSL: t = (-col)+main ; t = (-main)+abs(t)  =>  |main-col| - main（没有外层 abs）
    diff = np.abs(rgb - col) - rgb

    gmap = a.rgba_np("GlitchMap.png")
    if gmap is None:
        return rgb
    gu = (X + P["glitchMapOffset"][0] - 0.5) * P["glitchMapScale"][0] + 0.5
    gv = (Y + P["glitchMapOffset"][1] - 0.5) * P["glitchMapScale"][1] + 0.5
    g = _wrap_sample(gmap, gu, gv)[:, :, 0]
    gb = np.clip((g - 0.5) * P["glitchMapContrast"] + 0.5, 0.0, 1.0) * P["glitchMapBrightness"]
    return np.clip(gb[..., None] * diff + rgb, 0.0, 1.0)


def _apply_exposure(rgb01, target):
    """Chapter9PuzzleControl.ApplyExposure：把整帧亮度归一到 target。
    依据 level35 MB198 的 MinWhitePoint=0.439966 与 MB196 组1 的 0.11742，
    原片 1.5s 整帧 mean 30/255=0.1176，落在这条曲线上。"""
    m = float(rgb01.mean())
    if m < 1e-5:
        return rgb01
    return np.clip(rgb01 * (target / m), 0.0, 1.0)


_C9_COMPLETE = ((0.0,0.0,0.117417,0.117417,0,0.0,0.080346),(1.0,1.0,2.385024,2.385024,0,0.034611,0.0))
_C9_PIN  = ((0.0,0.0,0.007434,0.007434,3,0.0,0.499157),(1.0,1.0,7.407607,7.407607,3,0.042027,0.0))
_C9_POUT = ((0.0,0.0,1.009832,1.009832,2,0.0,0.349073),(1.0,1.0,0.001792,0.001792,1,1.0,0.0))
_C9_LV   = ((0.0,0.0,0.0,0.0,0,0.0,0.0),(1.0,1.0,3.194780,3.194780,0,0.025490,0.0))


def _c9_eval(kf, x):
    # 统一走 Unity weighted curve 的贝塞尔求值；旧实现把 key0 的 inWeight
    # 当成出切线权重，wm=2(Out) 时取错字段。
    return _u_curve_value(kf, x)


def _c9_complete_vals(ag):
    """真值：全拼完(t=ag=0) → 等 1.5s → 1.0s 按 completePostEffectCurve 推三值。"""
    v = _c9_eval(_C9_COMPLETE, min(1.0, max(0.0, (ag - 1.5) / 1.0))) if ag > 1.5 else 0.0
    return {"glitchDog": v, "vigRadius": 0.55 - 0.2 * v, "bloom": 1.0 - v}


def _c9_leave_vals(ag_leave):
    """真值：点确认后 3.3s，三条 leave 曲线同形，目标 0.5 / 0.1 / 0.0。"""
    t = min(1.0, max(0.0, ag_leave / 3.3))
    v = _c9_eval(_C9_LV, t)
    return {"glitch": 0.5 * v, "vigRadius": 0.55 + (0.1 - 0.55) * v, "exposureZero": v}


def _c9_exposure(ag_popup):
    """真值：ShowPopupExposure — 等 0.9s → 0.1s e 0→0.5(popIn) → 0.5s e 0.5→0(popOut) → 复位；返回 e。"""
    if ag_popup <= 0.9: return 0.0
    if ag_popup <= 1.0: return 0.5 * _c9_eval(_C9_PIN, (ag_popup - 0.9) / 0.1)
    if ag_popup <= 1.5: return 0.5 - 0.5 * _c9_eval(_C9_POUT, (ag_popup - 1.0) / 0.5)
    return 0.0


def _c9_whiteout(e):
    """ApplyExposure：whiteoutLevels +0x3c=e，+0x34=1-0.999e。"""
    return {"level": e, "white": 1.0 - 0.999 * e}


def render(st, t=0.0):
    a = st.a
    # 每帧刷新六块碎片的 _CharacterOpacity 短脉冲包络（见 _op_env_at 的注释）。
    global _ST_REF
    _ST_REF = st
    for _i in range(1, 7):
        _e = _op_env_at(st, t, _i)
        _pp = st.pieces.get(_i) if hasattr(st, "pieces") else None
        if _pp is not None and not getattr(_pp, "placed", False):
            # 还没拼进门的碎片是「实体玻璃」：原片 1.5s 六块中心实测
            # 102/38.7/119.7/43.2/53.3/180.5，都是明亮的白块，不是空轮廓。
            # 之前 placed=False 时 OP 也走脉冲（flash_times 里没有它 → 0），
            # 散落碎片只剩一圈描边、里面全黑，对比图里一眼就看出来。
            _e = 1.0
        if _pp is not None and getattr(_pp, "placed", False):
            _sv = float(getattr(_pp, "settle", 1.0))
            # 碎片往槽里吸的那一段（settle 0.25~1.0）玻璃是亮的：原片 4.5s 洞心 53、
            # 5.5s 33，都落在「碎片正被吸进去」的那半秒。之前只认 settle 完成时刻，
            # 4.5s 洞心只有 15。吸进去之后立刻压到 0（原片 5.0s 就掉回 12）。
            if 0.25 < _sv < 1.0:
                _e = max(_e, min(1.0, (_sv - 0.25) / 0.55))
        _OP_ENV[_i] = _e
    # Chapter9PuzzleControl(level35 MB198) 的 ApplyExposure 不是「乘一个固定系数」，
    # 而是把当前整帧亮度归一到 TweenExposure 的目标值；MB196 组1 的目标是 0.11742，
    # 和原片 1.5s 整帧 mean 30/255=0.1176 对得上。这里先按原始亮度渲染，
    # 归一放在 render 尾部（见 _apply_exposure），马赛克层不再单独乘。
    canvas = make_background((CANVAS_W, CANVAS_H), 1.0, t)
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
    canvas = draw_gate(canvas, st, t)
    # Face.png 是那张 460x600 的暗色角色立绘（均值 60/75/120），
    # 直接铺进洞会把门光压成 (38,58,126)。原片 15.0s 洞里那条竖白带是
    # HL 的 DoorCol 流纹（uv 用 (r,atan2)，角度项系数只有 0.01，所以采出来是竖条），
    # 不是这个角色。这里不铺 Face。

    # 拼图区先铺黑：碎片之间的缝透出来是暗的，不是门框的白。
    # 只在拼图阶段（六块没齐）铺；拼完之后这里就是门洞，铺黑会把 Face 的洞光整块盖掉。
    _bb = [piece_world(i) for i in range(1, 7)]
    bx0 = min(b[0] for b in _bb); by0 = min(b[1] for b in _bb)
    bx1 = max(b[0] + b[2] for b in _bb); by1 = max(b[1] + b[3] for b in _bb)
    # 这里原来铺过一块纯黑矩形盖住六块之间的缝，已经删掉。
    # 依据：Gate_N 是 UI Image（sprite pathID 30，默认 UI/Default 材质，没有额外压暗），
    # 它的洞心 alpha 是 0，本来就该让底下的马赛克透出来；洞心的暗来自拼图阶段
    # 曝光 override（MB196 组1 的第一值 0.11742 一带）而不是一层黑。

    _fage0 = float(getattr(st, "gate_age", 0.0))
    # TweenCompletePostEffects 协程真值（TD3737 MoveNext 逐句）：
    # gate_ready 后先等 1.5s，再用 1.0s 把 completePostEffectCurve 从 0 推到 1，
    # 之后三个设置停在终值：GlitchDog.glitchMapBrightness=v、
    # Vignette.radius=0.55-0.2v、Bloom 颜色整体乘 brightness=1-v。
    if getattr(st, "gate_ready", False):
        _c9v = _c9_complete_vals(_fage0)
    else:
        _c9v = {"glitchDog": 0.0, "vigRadius": 0.55, "bloom": 1.0}
    # 兄弟顺序：Pieces(30) 在 Gate(132) **之前**，所以门板的白框（横条 + 两条竖边）
    # 是盖在碎片上面的 —— 原片 5.0s 槽 3 已落、洞顶 y110 仍是 205（碎片只有 58），
    # 说明那条 x[589,747] y[94,150] 的白横条压在碎片之上，不是被碎片挡着。
    # draw_gate 里先把 Gate_F 画了一遍（给门框外的那圈雾打底），这里在碎片之后
    # 再补一次「只留白框」的版本，让横条压在碎片上。
    for i in range(1, 7):
        p = st.pieces[i]
        # 拼完之后整扇门是一块整体，碎片缝不该再露（原片 16s 起洞内是平的）
        if p.placed and st.phase != "final" and (getattr(p, "settle", 1.0) < 1.0 or not st.gate_ready):
            # 拼满之后这条「带描边」的绘制必须停：它在 settle 完成后仍按 alpha=1.0 重画一遍，
            # 六块碎片的白描边就叠在发光的门板上，成了门里那圈白裂纹。
            # 原片拼完后洞内是一整片平滑光雾、没有碎缝，交给我下面那条 no_edge 的半透层。
            x, y, w, h = piece_world(i)
            # 吸附那 1.009832 秒里，碎片要真的从抬起的位置滑进槽，
            # 而不是从栖位「瞬移」到槽（瞬移看起来就是啪一下没了 + 啪一下暗了）。
            # p.pos 在 update 里已经按 ease-out 从 settle_from 插到 settle_to_out。
            # 只要还在吸附（settle<1）就必须用插值位置 p.pos。
            # 之前多挂了一个 p.pop<1.0 的条件，而 pop 每帧 +dt*6 只走 0.17 秒，
            # 于是吸附的后 0.84 秒碎片被按回「槽位」坐标画 —— 看起来就是
            # 碎片先飞到一半、再瞬移进槽，11.0s 那帧本该空着的槽 3/4 直接亮成 190。
            if getattr(p, "settle", 1.0) < 1.0:
                x, y = p.pos
            k = 1.0 + 0.06 * (1 - p.pop) if p.pop < 1 else 1.0
            draw_piece(canvas, a, i, (x, y), (w * k, h * k), placed=True,
                       snap_p=getattr(p, "settle", 1.0))
        if p.placed and st.gate_ready and st.phase != "final":
            # 拼完的碎片必须留在洞里（原片 5.0s 是一块、7.2s 两块、7.8s 三块，
            # 一块块叠进门里），不能回原位。之前这里在 home 位置补了一份 alpha 0.42
            # 的母体，看起来就像「拼好的碎片又飞回去了」。
            x, y, w, h = piece_world(i)
            # 原片拼完后洞内是一整片平滑的灰雾，没有碎缝。描边关掉，六块才融成一体。
            # 原片 14.0s 拼满 → 14.5s 门里泛青 → 15.0s 整块门变成明亮的蓝白发光体：
            # 玻璃碎片是被下面的 DoorFinished 蓝白光「吃掉」的，不是一直糊在上面。
            # 碎片画在 Face 之后（2052 行在 1600 行之后），不降 alpha 就会把 Face 全挡住。
            # 原片逐帧：12.5s 洞里六块碎片清清楚楚（灰块 126 + 黑缝 45）、
            # 13.5s 还在（101 / 45）、14.5s 才开始被门后的青吃掉、15.0s 完全吃掉。
            # 之前写 (_fage0-0.15)/0.85，拼满后一秒就把碎片压到 0.06，
            # 12.5s 之后门洞就是一块均匀色，什么轮廓都没有 —— 这是差得最狠的一条。
            # 碎片必须「彻底消失」，不能留 0.05 的底。
            # 原片 16s 之后门洞里是一条完整的蓝色流光，看不到任何碎片轮廓；
            # 之前写 1-0.94*… 再加 max(0.05, _fk)，碎片永远剩 5% 的 alpha 挂在
            # 亮门上，就成了一层淡淡的「碎片剪影」压在流光上面。
            # 原片实测：拼满（12.55）之后 13.5s 六块还看得清、14.0s 只剩一层浅影、
            # 14.5s 洞心 170 被青白雾盖住、15.0s 洞区 236 整块门成了发光体。
            # 之前的窗口 2.60~3.50（15.1s 才开始化、16.0s 才化完）等于让碎片一路糊到门最亮的时候，
            # 15.0 那帧还是「灰碎片 + 一点蓝线」，原片已经是一整块青白光了。
            # 改成 1.15~1.85：13.7s 起化、14.4s 化完，正好压在门光涌上来的那一段。
            _fk = 1.0 - max(0.0, min(1.0, (_fage0 - 2.55) / 0.85))
            # 描边什么时候关：原片 12.5~14.5 六块碎片之间是**清楚的深色缝**（缝的中位 45），
            # 14.5 之后才被门光吃掉。之前这里一直 no_edge=True，碎片糊成一整片，
            # 12.0s 洞区中位冲到 190（原片 129）—— 就是把缝全抹平了。
            if _fk > 0.02:      # 低于 2% 就直接不画，别让它留轮廓
                draw_piece(canvas, a, i, (x, y), (w, h), placed=True,
                           no_edge=(_fage0 > 2.55),
                           alpha=_fk)
    for i in range(1, 7):
        p = st.pieces[i]
        if p.placed:
            continue
        if __import__('os').environ.get('HP_DEBUG'):
            print('DBG piece', i, 'pos', p.pos, 'size', p.size, 'canvas', canvas.size, canvas.mode,
                  'U', U(*p.pos))
        # ---- 静止碎片是半透明玻璃，被拖起的那块才是不透明的 ----
        # shader 里 A = _MainTex.w * vs_COLOR0.w，vs_COLOR0 就是 Image.color，
        # Chapter9PuzzlePiece.OnBeginDrag → TryBeginDrag → ApplyDragPosition
        # 会把那块碎片举起来（要看清），OnEndDrag 之后落回去又变回玻璃。
        # 原片 1.5s 六块中心分别是 102/38.7/119.7/43.2/53.3/180.5，差出五倍，
        # 材质、贴图、CenterAlpha 都只有两档，能差出五倍的只有 color.a 这一条。
        _drag_a = 1.0 if (st.drag == i or st.hover_piece == i or getattr(p, "lift", 0.0) > 0.35) else 0.45
        draw_piece(canvas, a, i, p.pos, p.size, alpha=_drag_a,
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
                        radius=float(22.0),
                        gain=float(1.0))
        _blurred = canvas.filter(ImageFilter.GaussianBlur(10.0))
        _p2 = np.zeros((CANVAS_H, CANVAS_W), np.float32)
        _p2[69:419, 502:777] = 1.0
        _p2 = cv2.GaussianBlur(_p2, (0, 0), 10.0)
        if True:
            _bm = Image.fromarray((np.clip(_p2, 0.0, 1.0) * 255).astype(np.uint8), "L")
            _bm = _bm.point(lambda v: 255 if v > 40 else 0).filter(ImageFilter.GaussianBlur(18))
            canvas = Image.composite(canvas, _blurred, _bm)
        else:
            canvas = _blurred
        # 原片弹窗那几秒整屏比拼完还亮一截（popupExposureInCurve 把曝光拉起来），
        # 左雾 38.7 -> 56.2 就是这一下。这里按曝光曲线做成一次提亮。
        g = 1.0
        if g != 1.0:
            arr = np.asarray(canvas.convert("RGB"), dtype=np.float32) * g
            canvas = Image.fromarray(np.clip(arr, 0, 255).astype(np.uint8), "RGB").convert("RGBA")

    if st.phase in ("confirm", "closing", "final", "glitch", "done"):
        canvas = render_popup(canvas, st)

    if st.phase in ("glitch", "done"):
        return render_glitch(canvas, st, t).convert("RGB")
    # 实机点「是」之后没有白闪，画面停零点几秒就直接开炸
    out = canvas.convert("RGB")
    # 曝光目前只压在马赛克层上（make_background 里的 exposure）。
    # 试过改成整帧乘，整帧 mean 掉到 4.6，因为马赛克本身的输出已经是曝光后的 LDR 值，
    # 再乘一遍就过压了。所以这一层维持现状。
    # 后处理链全程都在跑（MB196 只是按阶段换 override 数值），拼图阶段同样有 Bloom
    if st.phase == "play":
        # 后处理链严格按 level35 的顺序：Bloom(MB66) -> GlitchDog(MB67) -> SimpleVignette(MB70)
        _rgb = np.asarray(out.convert("RGB"), dtype=np.float32) / 255.0
        import os as _os
        if _os.environ.get("HP_DBG"):
            def _dbg(tag):
                c = _rgb[150:290, 608:672].reshape(-1, 3).mean(0) * 255.0
                print("DBG", round(t,2), tag, [round(float(x),1) for x in c], flush=True)
            _dbg("prepost")
        # Chapter9PuzzleControl 的 ApplyExposure 只作用在「UI 层」上，马赛克是 shader
        # 直接写出的画面（_Brightness=170.31 已经把它压到最终亮度），不再吃第二次曝光。
        # 原来把整帧归一到 0.11742，等于把马赛克也压了一遍，结果整屏上暗下亮、
        # 门洞却还亮着，分布整个反掉。这里改成：先把马赛克的加色贡献减出来，
        # 其它层乘 0.4（MB198 偏移 208 那个 float，拼图阶段的整屏亮度），
        # 再把马赛克原样加回去。
        # ApplyExposure 的尖峰：MB198 里 MinWhitePoint=0.43997、CompletePostEffectDuration=1.6，
        # 拼完那一刻整屏被推亮再回落（原片 7.2s 门框外 62、7.8s 118、8.1s 回到 91，
        # 正是 1.6 秒的一条单峰曲线）。不乘这一段，门外那圈雾永远起不来。
        # 曝光只走下面那一套 _k（按 _prot 定域、0.65~1.75 秒窗口）。
        # 这里原本还有一条 _EXP 整帧提亮，两条叠在一起等于对同一段曝光乘了两遍，
        # 14.0s 背景被抬到 45 灰（原片 18）。删掉，只留一套。
        _EXP = 1.0
        _mp = _mosaic_premul(CANVAS_W, CANVAS_H, t)
        # 碎片和门是不透明的，它们盖住的地方 canvas 比 mp 还暗，说明马赛克没露出来。
        # 直接把 mp 原样加回去会让马赛克的亮度「穿透」碎片（实测碎片内部从 0 抬到 20）。
        # 取 min(canvas, mp) 当「实际可见的马赛克贡献」。
        _mp = np.minimum(_mp, _rgb)
        _rgb = np.clip((_rgb - _mp) * _EXP + _mp, 0.0, 1.0)
        # 洞区保护罩：实测 16.2s 洞边界 x 502~776、y 69~418，软边 12px
        # 只护住洞内侧，不能盖住门框，否则门框的辉光扩散不出来
        _prot = np.zeros((CANVAS_H, CANVAS_W), np.float32)
        _prot[69:419, 502:777] = 1.0
        _prot = cv2.GaussianBlur(_prot, (0, 0), 10.0)
        # ApplyExposure 的尖峰只把「门框外那圈雾」抬上去；洞内原片 7.8s 洞心仍是
        # (23,28,33)，说明洞区不吃这一档。用同一张洞区保护罩把抬升抹回洞里。
        if _EXP > 1.001:
            _w = (_prot * 0.88)[..., None]
            _rgb = _rgb * (1.0 - _w) + np.clip((_rgb - _mp) / max(_EXP, 1e-6) + _mp,
                                               0.0, 1.0) * _w
        # MB196 按阶段切 override：拼图阶段那一组只让碎片倒边那圈白线起 bloom，
        # 拼完那一组才让整块门洞过曝。
        # MB66 的 11 个 float 是 0, 1, 0.13, 0, 1, 1.2, 1, 1, 1, 0, 0.25，
        # 但字段顺序还没解出来（BloomSettings|ShaderIDs 只给了 _Threshold/_Intensity/
        # _BloomColor/_BlurTex 四个名字，和这 11 个数对不上）。试过把首值 0 当 threshold，
        # 整帧 mean 直接冲到 113，说明它不是。字段表没解出来之前不猜，先用能站住的 0.50。
        # BloomSettings 的字段串（metadata string 区 1202891）按声明顺序是
        #   bloomColor, sampleRate, _Threshold, _Intensity, _BloomColor, _BlurTex
        # 只有两个 float：_Threshold 和 _Intensity。MB66 里 0.13 / 1.2 正好是这一对，
        # 我原来把 0.13 当 intensity、0.35 当 threshold，两个数都用错了位置。
        _gl = _tri_glow(CANVAS_W, CANVAS_H, st, t)
        if _gl is not None:
            _rgb = np.clip(_rgb + _gl, 0.0, 1.0)
        # BloomSettings.SetMaterialData 把 bloomColor 四个分量都乘 brightness 后
        # 才 SetColor；完成协程里 brightness=1-v。
        _bloom_col = (float(_c9v["bloom"]),) * 3
        _rgb = _post_bloom(_rgb, threshold=0.13, radius=2.6, intensity=1.2,
                           color=_bloom_col, levels=1, protect=_prot * 0.85)
        if _os.environ.get("HP_DBG"): _dbg("bloom")
        _gd_p = dict(_GD)
        _gd_p["glitchMapBrightness"] = float(_c9v["glitchDog"])
        _rgb = _post_glitchdog(_rgb, a, t, P=_gd_p)
        if _os.environ.get("HP_DBG"): _dbg("gdog")
        _vig_p = dict(_VIG)
        _vig_p["radius"] = float(_c9v["vigRadius"])
        _rgb = _post_vignette(_rgb, P=_vig_p)
        if _os.environ.get("HP_DBG"): _dbg("vig")
        # ---- pieceCompletedTween：每块落位那一下的短闪（整段拼图期间都有效）----
        # 原片洞心：4.5s (53,55,61)、5.5s (33,38,43)、9.5s (30,35,40)、
        # 11.0s (38,42,47)；前后一帧就落回去（5.0s 12、6.0s 10、9.0s 8）。
        # 这是 Chapter9PuzzleControl.pieceCompletedTween，逐块触发，和 gate_ready 无关，
        # 之前塞进 gate_ready 分支里，导致拼图前一整段全哑。
        # 加色不是乘：底子是 3~13 的暗场，乘多少都上不去，只有加才到 50。
        # 拼上那一下的「亮」本来走碎片自己的 _CharacterOpacity 脉冲（_OP_ENV），
        # 不需要再往门区加一层曝光：加曝光会把整块门区一起点亮，
        # 原片那一下只有碎片那几块白，门板是中位 17 的暗场。
        _fl = 0.0
        if _fl > 0.001:
            if _prot is not None and _prot.shape[:2] == _rgb.shape[:2]:
                _rgb = np.clip(_rgb + _fl * 0.16 * _prot[..., None], 0.0, 1.0)
            else:
                _rgb = np.clip(_rgb + _fl * 0.16, 0.0, 1.0)
        # ---- Chapter9PuzzleControl.CompletePostEffect ----
        # 【2026-12-16 夜真值纠正】此前这里写的「MinWhitePoint = 0.439966（MB198 @228）、
        # CompletePostEffectDuration = 1.6（@232）」是误读：MB198 @200 起是一整条 72 字节的
        # AnimationCurve（key1 t=0 v=0.4 outWeight=0.439966；key2 t=1.6 v=0.05），
        # 0.439966 和 1.6 是曲线里的字段，不是这两个 float。
        # MB196 里这两个字段根本没序列化（1~8 号 float 都没有）。
        # 已解出的代码真值只有 6 条曲线：
        #   completePostEffectCurve (0,0) inSlope 0.117417 → (1,1) outSlope 2.385024
        #   popupExposureInCurve    (0,0) inSlope 0.007434 → (1,1) outSlope 7.407607
        #   popupExposureOutCurve   (0,0) inSlope 1.009832 → (1,1) outSlope 0.001792
        #   leaveGlitch/leaveVignette/leaveExposureCurve  (0,0) → (1,1) outSlope 3.19478
        #   leavePostEffectDuration = 3.3（序列化里唯一的 float）
        # ---- 六条曲线关键帧真值（level35 pathID196 @180/264/336/424/496/568 实读，2026-12-16 夜）----
        # (time, value, inSlope, outSlope, weightedMode, inWeight, outWeight)
        # 求值统一用模块级 _c9_eval（Unity 加权贝塞尔），这里不再复制一份。
        _C9_COMPLETE = ((0.0,0.0,0.117417,0.117417,0,0.0,0.080346),
                        (1.0,1.0,2.385024,2.385024,0,0.034611,0.0))
        _C9_PIN  = ((0.0,0.0,0.007434,0.007434,3,0.0,0.499157),
                    (1.0,1.0,7.407607,7.407607,3,0.042027,0.0))
        _C9_POUT = ((0.0,0.0,1.009832,1.009832,2,0.0,0.349073),
                    (1.0,1.0,0.001792,0.001792,1,1.0,0.0))
        _C9_LV   = ((0.0,0.0,0.0,0.0,0,0.0,0.0),
                    (1.0,1.0,3.194780,3.194780,0,0.025490,0.0))
        def _ss(x):
            x = min(1.0, max(0.0, x))
            return x * x * (3.0 - 2.0 * x)
        if getattr(st, "gate_ready", False) and getattr(st, "phase", "") != "final":
            _ag = float(getattr(st, "gate_age", 0.0))
            # 原片实测这条峰是「宽」的：14.0s 123 → 15.0s 253（顶）→ 16.0s 195，
            # 下面是按原片拟合的临时量，未替换成真值（真值见上 _C9_*）。
            _e1 = _ss((_ag - 0.45) / 0.55) * (1.0 - _ss((_ag - 0.75) / 0.70))
            # 原片 13.5s 102 → 14.0s 119 → 14.5s 178：曝光在 13.5 之后就开始爬了，
            # 不是 2.40 才起。起点提到 2.10、宽度 1.70（峰 3.80 = 15.30）。
            # 原片 15.5s 222（峰）→ 17.0s 174 → 17.5s 168：15.5 之后这条曝光在往回走，
            # 不是一直顶到 18.0。加一条下降沿，峰后 2.6 秒按 smoothstep 收回 35%。
            # 代码真值：全拼完 → WaitForSeconds(1.5) → 1.0s 内 completePostEffectCurve
            _ct = min(1.0, max(0.0, (_ag - 1.5) / 1.0))
            _cv = _c9_eval(_C9_COMPLETE, _ct) if _ag > 1.5 else 0.0
            _e2 = _cv * (1.0 - 0.35 * _ss((_ag - 3.40) / 2.60))
            # 拼齐闪光（_e1）的幅度：原片 12.0s 洞心 124、13.0s 90。
            # 碎片改成不透明之后洞区面积变大，0.42 会把 12.0s 顶到 136、13.0s 105，
            # 整帧比原片亮 5~7 灰。收到 0.28。
            _k = 1.0 + 0.28 * _e1 + 0.72 * _e2
            # 原片 15.5s 整帧 mean 只有 64.3，但门洞是 235：曝光只抬门那一块，
            # 不是整帧一起乘（整帧乘会冲到 110，天都亮了）。用门区遮罩 _prot 定域。
            if _prot is not None and _prot.shape[:2] == _rgb.shape[:2]:
                _kmap = 1.0 + (_k - 1.0) * _prot[..., None]
            else:
                _kmap = _k
            _rgb = np.clip(_rgb * _kmap, 0.0, 1.0)
            # Chapter9WhiteoutTransition：拼完之后的整屏白化。
            # 原片背景亮度 15.0s 24.6 → 15.5s 39.7 → 16.0s 51.4 → 16.5s 49.0（回落），
            # 洞心 253 → 235 → 195，是「整屏往白推、高光被压」的白化，不是曝光再乘一遍。
            # 参数按观测到的背景曲线拟合，机制是向白插值，等 WhiteoutTransition 的真值
            # （DurationSeconds / WhitePunchStart / MinWhitePoint）解出来再替换。
            # 原片背景：13.5s 29、14.3s 31（都没白化）→ 15.0s 里的背景 24.6 →
            # 15.5s 39.7 → 16.0s 51.4。白化是**15.0 之后**才起来的，不是拼完就起。
            _wu = min(1.0, max(0.0, (_ag - 3.15) / 0.95))
            _wu = _wu * _wu * (3.0 - 2.0 * _wu)
            _wv = _wu * 0.09
            _rgb = _rgb * (1.0 - _wv) + _wv
        out = Image.fromarray((np.clip(_rgb, 0.0, 1.0) * 255.0 + 0.5).astype(np.uint8), "RGB")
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
    # 真值：PopupCanvas/BG 这个 Image 的 m_Color 是 (0,0,0,0)，全透明。
    # 之前写 0.494 的黑是把弹窗背后的门整块压黑了 —— 原片 16.5~18.5s
    # 门洞一直是 166~187 的亮青，根本没被压。这一层照真值不画。
    _BG_A = float(__import__('os').environ.get('HP_BGA', '0.0'))
    if _BG_A > 0.001:
        dark = Image.new("RGBA", (W, H), (0, 0, 0, int(round(_BG_A * 255 * _BGDIM))))
        canvas.alpha_composite(fade(dark, k))
    # 雾压在黑底之上、面板之下：原片弹窗时背景全黑，只有屏幕左右两侧浮着两团雾
    os.environ["HP_HAZEMODE"] = "sides"
    canvas = _door_haze(canvas, k * 0.42 if st.gate_ready else 0.0)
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
def preview(out_dir, fps=30, seconds=16.0, start=None, end=None):
    """没有 Windows 也能看：按固定时间表把流程走一遍，存 PNG 帧。
    预览只出画面，不真起声卡；音效时间轴打到 stdout 给合成音轨用。"""
    global _MUTE
    os.makedirs(out_dir, exist_ok=True)
    st = State(Assets())
    _MUTE = True
    cues = []

    # 原片时序：1.5~4.9s 都是在门前试探（拖起来又放回去），第一块真正嵌进门洞
    # 是 5.0s，之后大约每 0.45 秒一块，7.6s 六块齐。之前从 0.8s 就开始一块接一块
    # 地吸附，3.4s 时门里已经塞了三块，跟原片那一帧（门里是空的）完全对不上。
    # 原片实测（每秒抽帧核对过）：
    #   13.0s 六块里已有五块嵌在门洞里，左下那块刚拖到门口
    #   13.4s 六块齐、整扇门裂纹完整
    #   14.2s 门里开始泛青（曝光单峰起步）
    #   14.6s 已经是明显的青蓝
    # 所以「拼满」是 13.3 秒左右，不是 16 秒。1.5s 起手、13.3s 收尾 = 11.8 秒拼六块，
    # 每块 1.95 秒。之前按 2.42 秒一块排到 15.5 才拼满，整段比原片晚 2.2 秒，
    # 后面那 1.6 秒的曝光峰和蓝白门就全被推出画外了。
    # ---- 拼装节奏：逐槽对原片量出来的落定时刻 ----
    # 做法：用**正确的**槽位像素矩形（U_H=1080，不是 576）逐帧读原片六槽中位，
    # 某槽从「暗（8~25）」跳到「亮（>100）」的那一帧就是它的落定时刻：
    #   槽1 4.5→5.0 由 24 跳到 164  ⇒ 落定 ≈ 4.5~5.0
    #   槽6 7.0→7.5 由 25 跳到 103  ⇒ 落定 ≈ 7.2
    #   槽5 8.0→8.5 由 35 跳到 125  ⇒ 落定 ≈ 8.2
    #   槽4 9.5→10.0 由 39 跳到 113 ⇒ 落定 ≈ 9.8
    #   槽2 10.5→11.0 由 42 跳到 175 ⇒ 落定 ≈ 10.9
    #   槽3 11.5→12.0 由 55 跳到 127 ⇒ 落定 ≈ 11.9
    # 顺序不是 1..6，也不是之前记的 (3,1,2,4,5,6)。之前那版是拿错坐标（U_H=576）
    # 采样推出来的，整张表都偏了 134 像素，所以 7.0s 我这有三块、原片只有一块 ——
    # 这就是「跟原片不一样」的最大结构差。
    # 代码真值：达标松手即进吸附（state=3），snapDuration=0.2s；OnPieceCompleted
    # 也在松手这一帧触发。原片槽位亮度跳变对应的就是松手/吸附起步，所以 t1 直接
    # 用观测到的 hit，不再减一个错把切线当秒数的 1.0098。
    _SNAP = _PP_SNAP_DUR
    _seq = ((1, 1.50), (6, 5.80), (5, 6.60), (4, 7.90), (2, 8.80), (3, 9.80))
    _hit = (4.90, 8.00, 8.80, 10.10, 11.00, 12.00)
    plan = []
    for (i, t0), hit in zip(_seq, _hit):
        plan.append((i, t0, hit))    # t0=开始拖, t1=达标松手（之后 0.2s 吸进去）
    gate_t = plan[-1][2] + 7.70      # 12.0 最后一次松手 + 7.7 ≈ 19.7 弹窗起渐显
    yes_t = gate_t + POP_SHOW_TIME + 0.15

    total = int(fps * seconds)
    f0 = 0 if start is None else max(0, int(round(start * fps)))
    f1 = total if end is None else min(total, int(round(end * fps)))
    global _VT
    # 状态要从 0 一路推进到 f0，但 f0 之前的帧不落盘（只更新 state）
    for f in range(0, f1):
        now = f / fps
        _VT = now
        for idx, t0, t1 in plan:
            p = st.pieces[idx]
            if t0 <= now < t1:
                sx, sy = p.home[0] + p.size[0] / 2, p.home[1] + p.size[1] / 2
                tx, ty = target_center(idx)
                # 鼠标轨迹走 ease-in：原片碎片在 t1 前一瞬才进洞口，
                # 线性插值会让它在门口悬着大半秒（9.0s 槽 4 应该是空的 11，之前是 143）。
                # 前慢后快，末段必须真的落到槽位中心 —— SNAP_DIST 是 prefab 真值 40，
                # 上一版用 u³，松手那一帧离槽心还有 38 个单位，擦着阈值边，
                # 槽 2 / 槽 6 就这么一直吸附失败、placed 永远是 False（画面上直接少两块）。
                _u = max(0.0, min(1.0, (now - t0) / max(1e-6, (t1 - t0))))
                k = min(1.0, _u * _u * 1.2)
                if st.drag is None and not p.placed:
                    st.on_down(sx, sy)
                if st.drag == idx:
                    st.on_move(sx + (tx - sx) * k, sy + (ty - sy) * k)
            elif st.drag == idx and now >= t1:
                # 预览轨迹在 t1 已经把指针送到槽心，on_up 走正规吸附：
                # settleFrom 是松手时位置，0.2s 曲线吸进 target。
                st.on_up(*target_center(idx))
        if st.gate_ready and st.phase == "play" and now >= gate_t:
            st.gate_hover = True
            st.on_down(0.0, 100.0)
        if st.phase == "confirm":
            st.hover_btn = "yes" if now >= yes_t - 0.3 else None
            if now >= yes_t:
                st.start_final()
        st.update(1.0 / fps)
        if f >= f0:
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
        for _ in range(20):   # snapDuration=0.2s，留一帧余量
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
        st_ = None
        en_ = None
        if "--start" in argv:
            st_ = float(argv[argv.index("--start") + 1])
        if "--end" in argv:
            en_ = float(argv[argv.index("--end") + 1])
        preview(out, seconds=secs, start=st_, end=en_)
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
