# -*- coding: utf-8 -*-
"""点门后的确认弹窗（PopupCanvas）真值复刻。

数据来源：
  level35 场景里的 PopupCanvas（节点/矩形/文本/CanvasGroup 全量）
  sharedassets35 的 PopupAnim.controller（state 0=PopupHide, state 1=PopupShow, 参数 Open）
  PopupShow/PopupHide 的流式曲线（已解码存 hate_truth/data/popup_clip.json）
  Chapter9PuzzlePopupControl / Chapter9PuzzleControl 的 IL2CPP 反汇编：
    ShowPopup: self.blocksRaycasts=true; animator.SetBool(Open,true); PlayShowPopupExposure()
      - 0.8s 后播 showPopupSE
      - 0.9s 等后 0.1s 升曝光(0->0.5, popupExposureInCurve)，再 0.5s 降(0.5->0, popupExposureOutCurve)，结束重置
    ClosePopup: SetBool(Open,false); window.blocksRaycasts=false; 0.25s 后 self.blocksRaycasts=false
    PopupShow 曲线: BG alpha 0..0.5s，Window alpha 1..1.5s，ButtonBGLine alpha 2..2.5s，root alpha 恒 1
    2.5s 动画事件 EnableBlockRaycasts -> window.blocksRaycasts = Open
    Yes: ConfirmNextStage() + StartTextReplacement()
      - 播 confirmGlitchSE，停掉 completeAmbient / placeLastPieceSE
      - PlayNextStage(): 锁输入，hateParticle.Play()，TweenLeavePostEffects 3.3s：
          glitchRange -> 0.5, vignette.radius -> 0.1, Levels.outWhite -> 0,
          三条曲线分别是 leaveGlitchCurve / leaveVignetteCurve / leaveExposureCurve
      - StartTextReplacement: 0.5s 后对 5 个主文本启动 TextReplacement 协程，并播 warningOutTween(警告区 0.5s 淡出)
"""
import json
import math
import os
import random

import cv2
import moderngl
import numpy as np
from PIL import Image, ImageDraw, ImageFont, ImageFilter

from . import glcore
from .glcore import T, GO, CANVASGROUP, xform, node_component

HERE = os.path.dirname(os.path.abspath(__file__))
DATA = os.path.join(HERE, "data")
FONT_PATH = os.path.join(DATA, "PopupFont.otf")
CLIP = json.load(open(os.path.join(DATA, "popup_clip.json"), encoding="utf-8"))
MB = glcore.MB


def curve_eval(keys, x):
    """Unity AnimationCurve.Evaluate：按 weightedMode 选用切线权重，做三次贝塞尔（等价 Hermite）。"""
    if not keys:
        return 0.0
    if x <= keys[0]["t"]:
        return float(keys[0]["v"])
    if x >= keys[-1]["t"]:
        return float(keys[-1]["v"])
    for i in range(len(keys) - 1):
        k0, k1 = keys[i], keys[i + 1]
        t0, t1 = k0["t"], k1["t"]
        if x <= t1:
            if t1 - t0 <= 1e-9:
                return float(k1["v"])
            dt = t1 - t0
            v0, v1 = k0["v"], k1["v"]
            wo = k0["ow"] if (k0["wm"] & 2) else (1.0 / 3.0)
            wi = k1["iw"] if (k1["wm"] & 1) else (1.0 / 3.0)
            c1x, c1y = t0 + wo * dt, v0 + k0["out"] * wo * dt
            c2x, c2y = t1 - wi * dt, v1 - k1["in"] * wi * dt
            lo, hi = 0.0, 1.0
            for _ in range(48):
                u = (lo + hi) * 0.5
                mu = 1.0 - u
                bx = (mu * mu * mu * t0 + 3 * mu * mu * u * c1x +
                      3 * mu * u * u * c2x + u * u * u * t1)
                if bx < x:
                    lo = u
                else:
                    hi = u
            u = (lo + hi) * 0.5
            mu = 1.0 - u
            return float(mu * mu * mu * v0 + 3 * mu * mu * u * c1y +
                         3 * mu * u * u * c2y + u * u * u * v1)
    return float(keys[-1]["v"])


def _clip_rows(clip_name, idx):
    """Unity StreamedClip 原始系数行：每行 [t, c0, c1, c3, c2]（见 popup_clip.json 解码约定）。"""
    return [tuple(float(x) for x in row)
            for row in (CLIP[clip_name]["curves"].get(str(idx)) or [])]


def _sample_clip(rows, t):
    """Unity StreamedClip 逐段三次多项式：value(s)=c0 + c1*s + c2*s^2 + c3*s^3，s=t-帧时间。
    行存的是 [t, c0, c1, c3, c2]，且该多项式在区间 [t_i, t_{i+1}) 有效。"""
    if not rows:
        return 0.0
    if t <= rows[0][0]:
        return float(rows[0][1])
    for i in range(len(rows) - 1):
        t0, c0, c1, c3, c2 = rows[i]
        t1 = rows[i + 1][0]
        if t < t1:
            s = t - t0
            return float(c0 + c1 * s + c2 * s * s + c3 * s * s * s)
    return float(rows[-1][1])


# PopupShow 流式曲线：0=Window alpha, 1=BG alpha, 2=Window/ButtonBGLine alpha
_BG_KEYS = _clip_rows("PopupShow", 1)
_WIN_KEYS = _clip_rows("PopupShow", 0)
_LINE_KEYS = _clip_rows("PopupShow", 2)


class _Scramble:
    """TextReplacement 协程（Chapter9PuzzlePopupControl.<TextReplacement>d__32 MoveNext 的逐状态移植）。

    TextToReplace 是 static readonly string[4]，由 .cctor 从 libil2cpp 元数据字符串表初始化：
      [0] = "繝上ユ"  (metadata string literal #16415)
      [1] = "銉忋儐"  (literal #16472)
      [2] = "莋荿"    (literal #16429)
      [3] = "πâÅπâå"  (literal #15899)
    这些本身就是游戏里刻意放的乱码串（不是解码失败）。
    状态机：
      0 初始化：chars=text.ToCharArray()，orders 洗牌，replaceIndex 全 -1；
        立刻替换 orders[0] 并 yield(state1)
      1 等 timeout 到期 -> 替换下一字符；全替换完后进入长度检查
      2 文本长度<150：追加一个随机池串，等 timeout；>=150 转追加/删除循环
      3 追加 next=随机池串 后等 timeout；到期后用 Substring(0, len-next.Length) 删掉它
      4 删完后等 timeout；到期后回到 3 再追加一个新串
    timeout 累加规则：timeout += textReplacementIntervalCurve.Evaluate(协程经过时间)。
    """

    def __init__(self, text, seed=0):
        self.pool = ["繝上ユ", "銉忋儐", "莋荿", "πâÅπâå"]
        self.orig = text
        self.chars = list(text)
        self.orders = list(range(len(self.chars)))
        rng = random.Random(seed)
        rng.shuffle(self.orders)
        self.replace = [-1] * len(self.chars)
        self.sb = ""
        self.i = 0
        self.next = ""
        self.timeout = 0.0
        self.elapsed = 0.0
        self.state = 0           # 协程 <>1__state
        self.started = False
        self.rng = rng

    def _setup_timeout(self, curve_keys):
        self.timeout += curve_eval(curve_keys, self.elapsed)

    def _rebuild(self):
        out = []
        for j, ch in enumerate(self.chars):
            idx = self.replace[j]
            if idx >= 0:
                out.append(self.pool[idx % len(self.pool)])
            else:
                out.append(ch)
        self.sb = "".join(out)

    def _enter_grow_or_cycle(self, curve_keys):
        if len(self.sb) < 150:
            self.sb += self.pool[self.rng.randrange(len(self.pool))]
            self._setup_timeout(curve_keys)
            if self.timeout > 0.0:
                self.state = 2
                return True
            # timeout<=0 则同一帧继续追加
            return self._enter_grow_or_cycle(curve_keys)
        self.next = self.pool[self.rng.randrange(len(self.pool))]
        self.sb += self.next
        self._setup_timeout(curve_keys)
        if self.timeout > 0.0:
            self.state = 3
            return True
        # 理论上不会走到（曲线值恒正），仍按同一帧继续推进
        self.sb = self.sb[:-len(self.next)]
        self._setup_timeout(curve_keys)
        self.next = ""
        return self._enter_grow_or_cycle(curve_keys)

    def update(self, dt, curve_keys):
        """推进一帧；返回 True 表示显示文本发生变化。"""
        if self.state == 4 and not self.started:
            pass
        self.elapsed += dt
        changed = False
        if self.state == 0:
            # 初始化后立刻替换第一个字符并 yield
            if self.chars:
                self._replace_one(curve_keys)
                changed = True
            else:
                self._enter_grow_or_cycle(curve_keys)
            return changed
        # 协程被恢复（先执行 yield 后面的等待判断：timeout -= deadline? 实际是 timeout -= Time.deltaTime）
        if self.state == 1:
            self.timeout -= dt
            if self.timeout > 0.0:
                return False
            # 换下一个字符
            while self.i < len(self.chars):
                self._replace_one(curve_keys)
                changed = True
                if self.timeout > 0.0:
                    return changed
            # 全部替换完
            self._enter_grow_or_cycle(curve_keys)
            return True
        if self.state == 2:
            self.timeout -= dt
            if self.timeout > 0.0:
                return False
            # 继续长度检查：<150 再追加一个
            while len(self.sb) < 150:
                self.sb += self.pool[self.rng.randrange(len(self.pool))]
                self._setup_timeout(curve_keys)
                changed = True
                if self.timeout > 0.0:
                    self.state = 2
                    return changed
            # >=150 转追加 next / 删除循环
            self.next = self.pool[self.rng.randrange(len(self.pool))]
            self.sb += self.next
            self._setup_timeout(curve_keys)
            self.state = 3 if self.timeout > 0.0 else 4
            return True
        if self.state == 3:
            self.timeout -= dt
            if self.timeout > 0.0:
                return False
            # Substring(0, Length - next.Length)
            if self.next:
                self.sb = self.sb[:-len(self.next)]
            self._setup_timeout(curve_keys)
            self.next = "" if self.timeout <= 0.0 else self.next
            if self.timeout > 0.0:
                self.state = 4
            else:
                # 直接回到追加
                self._append_next(curve_keys)
            return True
        if self.state == 4:
            self.timeout -= dt
            if self.timeout > 0.0:
                return False
            self.next = ""
            self._append_next(curve_keys)
            return True
        return changed

    def _replace_one(self, curve_keys):
        pos = self.orders[self.i]
        self.i += 1
        self.replace[pos] = self.rng.randrange(len(self.pool))
        self._rebuild()
        self._setup_timeout(curve_keys)
        self.state = 1

    def _append_next(self, curve_keys):
        self.next = self.pool[self.rng.randrange(len(self.pool))]
        self.sb += self.next
        self._setup_timeout(curve_keys)
        self.state = 3 if self.timeout > 0.0 else 4


class Popup:
    """挂在 PuzzleGame 上的弹窗/离场控制器；draw() 往同一个 TruthRenderer 的 FBO 上叠 UI。"""

    DUMMY = None

    def __init__(self, game):
        self.game = game
        self.r = game.r
        self.nodes, self.by_path = glcore.build_nodes(self.r.cw, self.r.ch, "PopupCanvas")
        self.bg = self.by_path["PopupCanvas/BG"]
        self.window = self.by_path["PopupCanvas/Window"]
        self.btn_line_node = self.by_path["PopupCanvas/Window/ButtonBGLine"]
        self.no_node = self.by_path["PopupCanvas/Window/ButtonBGLine/No"]
        self.yes_node = self.by_path["PopupCanvas/Window/ButtonBGLine/Yes"]
        self.warn_node = self.by_path["PopupCanvas/Window/Warnings"]
        # 直接子节点顺序（就是场景 children 顺序）
        self.win_children = [self.by_path[self._path_of(c)] for c in T[self.window.tr]["children"]]
        self._text_cache = {}
        self._font_cache = {}
        # 文本组件 -> 当前显示串
        self.texts = {}
        for n in self.nodes:
            txt = node_component(n, "Text")
            if txt:
                self.texts[n] = str(txt["text"])
        self.orig_texts = dict(self.texts)
        # TextReplacement 涉及的 5 个文本（StartTextReplacement 回调 0x1d411e0 读字段 +0x40..0x60）
        self.scramble_nodes = [
            self.by_path["PopupCanvas/Window/Title"],
            self.by_path["PopupCanvas/Window/Content1"],
            self.by_path["PopupCanvas/Window/Content2"],
            self.by_path["PopupCanvas/Window/ButtonBGLine/No/Text"],
            self.by_path["PopupCanvas/Window/ButtonBGLine/Yes/Text"],
        ]
        self.scrambles = {}
        # 控件配置
        self.no_tint = (1.0, 1.0, 1.0, 1.0)
        self.yes_tint = (1.0, 1.0, 1.0, 1.0)
        self.hover_node = None
        self.pressed_node = None
        self.pointer = None
        self._setup_static()
        self.reset()

    # ---------------------------------------------------------------- 静态数据
    def _path_of(self, tid):
        return T[tid]["path"]

    def _setup_static(self):
        # 交互按钮/文本引用
        self.no_img_cid = None
        self.yes_img_cid = None
        for n in self.nodes:
            img = node_component(n, "Image")
            if n is self.no_node:
                self.no_img_cid = next(c for c in n.comps if MB.get(str(c), {}).get("class") == "Image")
            if n is self.yes_node:
                self.yes_img_cid = next(c for c in n.comps if MB.get(str(c), {}).get("class") == "Image")
        # Button 组件 221=否 / 225=是：transition=ColorTint，targetGraphic 就是自身 Image，
        # colors normal/highlighted/pressed，colorMultiplier=1，fadeDuration=0.1s。
        # Selectable.StartColorTween -> Graphic.CrossFadeColor -> CanvasRenderer 颜色按 fadeDuration 线性渐变。
        self._btn = {}
        for which, cid in (("no", 221), ("yes", 225)):
            btn = MB.get(str(cid), {}).get("values", {})
            cols = btn.get("colors", {})
            mult = float(cols.get("colorMultiplier", 1.0))
            norm = tuple(float(x) * mult for x in cols.get("normal", [1, 1, 1, 1]))
            high = tuple(float(x) * mult for x in cols.get("highlighted", norm))
            press = tuple(float(x) * mult for x in cols.get("pressed", norm))
            self._btn[which] = {
                "normal": norm, "highlighted": high, "pressed": press,
                "fade": float(cols.get("fadeDuration", 0.1)),
                "transition": int(btn.get("transition", 1)),
                "cur": list(norm), "from": list(norm), "to": list(norm),
                "elapsed": 0.0, "dur": 0.0, "active": False,
            }

    def reset(self):
        self.visible = False
        self.done = False
        self.state = "hidden"     # hidden / show / closing / leaving
        self.anim_t = 0.0
        self.close_t = 0.0
        self.root_alpha = 0.0
        self.bg_alpha = 0.0
        self.win_alpha = 0.0
        self.line_alpha = 0.0
        self.window_blocks = False
        self.exp_active = False
        self.exp_t = 0.0
        self.exposure = 0.0
        self.confirmed = False
        self.leave_t = 0.0
        self.glitch_range = 0.0
        self.vig_radius = None
        self.levels_out_white = 1.0
        self.warn_alpha = 1.0
        self.warn_out_active = False
        self.warn_out_t = 0.0
        self.replace_delay = -1.0
        self.scrambles = {}
        self.texts = dict(self.orig_texts)
        # Button 初始在 OnEnable/弹窗显示时为 normal（Selectable 即时切到 normal）
        for st in self._btn.values():
            st["cur"] = list(st["normal"]); st["from"] = list(st["normal"])
            st["to"] = list(st["normal"]); st["elapsed"] = 0.0
            st["dur"] = 0.0; st["active"] = False
        self._sync_tint_attrs()
        self.hover_node = None
        self.pressed_node = None
        self.pointer = None
        self.leave_start_vig = None
        self.leave_start_glitch = 0.0
        self.leave_start_outwhite = 1.0

    # ---------------------------------------------------------------- 动作
    def show(self):
        self.reset()
        self.visible = True
        self.state = "show"
        self.anim_t = 0.0
        self.root_alpha = 1.0
        self.bg_alpha = 0.0
        self.win_alpha = 0.0
        self.line_alpha = 0.0
        self.window_blocks = False
        # PlayShowPopupExposure: 0.8s 后播 showPopupSE
        self.game.cues.append(("popup_show", self.game.time + 0.8))
        self.exp_active = True
        self.exp_t = 0.0
        self.exposure = 0.0
        self.game.phase = "popup"

    def close(self):
        if self.state != "show":
            return
        # ClosePopup: SetBool(Open,false)，0.25s 过渡到 PopupHide(root alpha 0)
        self.state = "closing"
        self.close_t = 0.0
        self.window_blocks = False
        self.pressed_node = None
        self.hover_node = None

    def confirm(self):
        if self.state != "show" or self.confirmed:
            return
        self.confirmed = True
        self.state = "leaving"
        self.window_blocks = False
        self.pressed_node = None
        self.hover_node = None
        self.leave_t = 0.0
        self.glitch_range = 0.0
        self.leave_start_vig = 0.35 if self.game.post_done else float(self.game.vig_radius)
        self.leave_start_outwhite = 1.0
        self.vig_radius = self.leave_start_vig
        self.levels_out_white = 1.0
        # PlayNextStage：确认瞬间 hateParticles.Play()
        if getattr(self.game, "hate_particles", None) is not None:
            self.game.hate_particles.play()
        # ConfirmNextStage：播 confirmGlitchSE，停 completeAmbient / placeLastPieceSE
        self.game.cues.append(("confirm_glitch", self.game.time))
        self.game.cues.append(("stop_ambient", self.game.time))
        self.game.cues.append(("stop_last", self.game.time))
        # StartTextReplacement 是在延迟 0.5s 后回调
        self.replace_delay = 0.5
        self.warn_out_active = False
        self.warn_out_t = 0.0

    # ---------------------------------------------------------------- 输入
    def handle_down(self, lx, ly):
        if not self.visible:
            return False
        self.pointer = (float(lx), float(ly))
        if self.state == "show" and self.window_blocks:
            hit = self._hit_button(lx, ly)
            if hit is not None:
                self.pressed_node = hit
            self._update_tints(lx, ly)
        return True

    def handle_move(self, lx, ly):
        if not self.visible:
            return False
        self.pointer = (float(lx), float(ly))
        if self.state == "show" and self.window_blocks:
            self._update_tints(lx, ly)
        return True

    def handle_up(self, lx, ly):
        if not self.visible:
            return False
        self.pointer = (float(lx), float(ly))
        if self.state == "show" and self.window_blocks:
            p = self.pressed_node
            self.pressed_node = None
            hit = self._hit_button(lx, ly)
            self._update_tints(lx, ly)
            if p is not None and hit is p:
                if hit is self.no_node:
                    self.close()
                elif hit is self.yes_node:
                    self.confirm()
        return True

    def _hit_button(self, lx, ly):
        for node in (self.no_node, self.yes_node):
            # 按钮 RectTransform 局部 0..w, 0..h
            from .glcore import inv
            qx, qy = xform(inv(node.m), lx, ly)
            if 0 <= qx <= node.w and 0 <= qy <= node.h:
                return node
        return None

    def _sync_tint_attrs(self):
        self.no_tint = tuple(self._btn["no"]["cur"])
        self.yes_tint = tuple(self._btn["yes"]["cur"])

    def _set_tint_target(self, which, target):
        """Selectable.DoStateTransition -> targetGraphic.CrossFadeColor(target, fadeDuration,
        ignoreTimeScale=true, useAlpha=true)：从当前渲染色线性插值到目标色。"""
        st = self._btn[which]
        target = list(target)
        if st["active"] and all(abs(a - b) <= 1e-7 for a, b in zip(st["to"], target)):
            return
        if not st["active"] and all(abs(a - b) <= 1e-7 for a, b in zip(st["cur"], target)):
            return
        if st["transition"] == 0:
            st["cur"] = target; st["to"] = target
            st["from"] = list(target); st["active"] = False
            return
        st["from"] = list(st["cur"])
        st["to"] = target
        st["elapsed"] = 0.0
        st["dur"] = max(0.0, st["fade"])
        if st["dur"] <= 1e-9:
            st["cur"] = target
            st["active"] = False
        else:
            st["active"] = True

    def _update_tints(self, lx, ly):
        self.pointer = (float(lx), float(ly))
        hover = self._hit_button(lx, ly)
        self.hover_node = hover
        # Selectable.currentSelectionState：pressed 优先，其次 pointerInside -> highlighted，否则 normal
        # （selected 颜色与 highlighted 相同：0.960784）
        for node, which in ((self.no_node, "no"), (self.yes_node, "yes")):
            st = self._btn[which]
            if node is self.pressed_node:
                target = st["pressed"]
            elif node is hover:
                target = st["highlighted"]
            else:
                target = st["normal"]
            self._set_tint_target(which, target)
        self._sync_tint_attrs()

    def _step_tints(self, dt):
        for st in self._btn.values():
            if not st["active"]:
                continue
            st["elapsed"] += dt
            if st["dur"] <= 1e-9:
                p = 1.0
            else:
                p = min(1.0, max(0.0, st["elapsed"] / st["dur"]))
            st["cur"] = [a + (b - a) * p for a, b in zip(st["from"], st["to"])]
            if p >= 1.0:
                st["cur"] = list(st["to"])
                st["active"] = False
        self._sync_tint_attrs()

    # ---------------------------------------------------------------- 更新
    def update(self, dt):
        if not self.visible:
            return
        self._step_tints(dt)
        if self.state == "show":
            self.anim_t += dt
            self.bg_alpha = _sample_clip(_BG_KEYS, self.anim_t)
            self.win_alpha = _sample_clip(_WIN_KEYS, self.anim_t)
            self.line_alpha = _sample_clip(_LINE_KEYS, self.anim_t)
            self.root_alpha = 1.0
            # EnableBlockRaycasts 在 PopupShow 2.5s 处（动画事件）
            self.window_blocks = self.anim_t >= 2.5
            if self.window_blocks and not self.confirmed and self.pointer is not None:
                # Unity EventSystem 每帧做 GraphicRaycaster，指针不动时也会更新 pointerEnter/Exit
                self._update_tints(self.pointer[0], self.pointer[1])
        elif self.state == "closing":
            self.close_t += dt
            p = min(1.0, self.close_t / 0.25)
            # Animator: PopupShow -> PopupHide 过渡 m_TransitionDuration=0.25s，线性混合；
            # PopupHide clip 对根 CanvasGroup alpha 绑定常值 0（其余组到最后都已是1，保持不变）
            self.root_alpha = 1.0 - p
            if self.close_t >= 0.25:
                self.visible = False
                self.state = "hidden"
                self.root_alpha = 0.0
                self.game.phase = "complete"
                return
        elif self.state == "leaving":
            self.leave_t += dt
            # TweenLeavePostEffects
            dur = 3.3   # leavePostEffectDuration
            p = min(1.0, max(0.0, self.leave_t / dur))
            gk = self.game.glitch_range_keys() if hasattr(self.game, "glitch_range_keys") else None
            # 曲线从 PuzzleControl 196 读
            ctrl = glcore.comp_by_id(196)
            if gk is None:
                v_g = curve_eval(ctrl["leaveGlitchCurve"]["keys"], p)
                v_v = curve_eval(ctrl["leaveVignetteCurve"]["keys"], p)
                v_e = curve_eval(ctrl["leaveExposureCurve"]["keys"], p)
            self.glitch_range = self.leave_start_glitch + (0.5 - self.leave_start_glitch) * v_g
            self.vig_radius = self.leave_start_vig + (0.1 - self.leave_start_vig) * v_v
            self.levels_out_white = self.leave_start_outwhite + (0.0 - self.leave_start_outwhite) * v_e
            if self.leave_t >= dur:
                self.done = True
                self.levels_out_white = 0.0

        # ShowPopupExposure 协程
        if self.exp_active:
            self.exp_t += dt
            ctrl = glcore.comp_by_id(196)
            if self.exp_t < 0.9:
                self.exposure = 0.0
            elif self.exp_t < 1.0:
                u = (self.exp_t - 0.9) / 0.1
                k = curve_eval(ctrl["popupExposureInCurve"]["keys"], min(1.0, u))
                self.exposure = 0.0 + (0.5 - 0.0) * k
            elif self.exp_t < 1.5:
                u = (self.exp_t - 1.0) / 0.5
                k = curve_eval(ctrl["popupExposureOutCurve"]["keys"], min(1.0, u))
                self.exposure = 0.5 + (0.0 - 0.5) * k
            else:
                self.exposure = 0.0
                self.exp_active = False

        # StartTextReplacement 延迟 0.5s 后启动 5 条替换协程 + warningOutTween
        if self.replace_delay >= 0.0:
            self.replace_delay -= dt
            if self.replace_delay <= 0.0:
                self.replace_delay = -1.0
                self.warn_out_active = True
                self.warn_out_t = 0.0
                ctrl = glcore.comp_by_id(198)
                ikeys = ctrl["textReplacementIntervalCurve"]["keys"]
                for k, n in enumerate(self.scramble_nodes):
                    sc = _Scramble(self.texts.get(n, ""), seed=100 + k)
                    # Unity StartCoroutine 在本帧同步执行到第一个 yield：立刻替换第一个字符
                    sc.update(0.0, ikeys)
                    self.texts[n] = sc.sb
                    self.scrambles[n] = (sc, ikeys)
                # warningOutTween（TweenInfo 191 GroupFade）：CanvasGroup 164 alpha 1 -> 0，0.5s，线性
                self.warn_alpha = 1.0
        if self.warn_out_active:
            self.warn_out_t += dt
            p = min(1.0, self.warn_out_t / 0.5)
            self.warn_alpha = 1.0 - p
            if p >= 1.0:
                self.warn_out_active = False

        # 文本乱码协程
        for n, (sc, keys) in list(self.scrambles.items()):
            if sc.update(dt, keys):
                self.texts[n] = sc.sb

    # ---------------------------------------------------------------- 文字绘制
    def _font(self, px):
        px = max(1, int(px))
        f = self._font_cache.get(px)
        if f is None:
            f = ImageFont.truetype(FONT_PATH, px)
            self._font_cache[px] = f
        return f

    # ---------------------------------------------------------------- TrueShadow 真值
    # 以下常量/流程来自 libil2cpp.so 反汇编与 shader：
    #   ScalableBlurConfig.ctor: radius=4, iteration=4, maxDepth=6 (strength 由请求传入后调用 SetAdvancedFieldFromSimple 重算)
    #   ScalableBlurConfig.SetAdvancedFieldFromSimple (0x32BC010)：
    #     UV=1.7071068286895752
    #     x=(sqrt(12*strength*UV+1)+5)/6
    #     iteration=ceil(log2(x))，radius=strength*UV/(3*2^iteration-2)
    #   ScalableBlur.Blur/BlurAtDepth (0x32B6334/0x32BBDA8)：
    #     临时 RT 分辨率依次为 target>>1, >>2, ... >>iteration, ... >>1，最后再放回原尺寸；
    #     每次绘制都用 Hidden/EfficientBlur（2×2 四角双线性采样，半径 _Radius，源纹理 texel 单位，
    #     权重各 0.25）。反汇编里循环深度 1..2*iteration-2，级别回程镜像。
    #   Hidden/TrueShadow/PostProcess：
    #     shadowA = clamp(blur.a * (1/(1-spread)), 0, 1)
    #     out.a = (1 - caster.a) * shadowA，out.rgb = blur.rgb
    #   ShadowRenderer.Initialize：RawImage.color = shadow.color（useCasterAlpha 时 alpha 再乘 Graphic.color.a）
    #   ShadowRenderer.ReLayout: 阴影贴图最终乘 shadow.color 输出到 UI，顺序在文字之下。
    _TS_UV = 1.7071068286895752

    @classmethod
    def _ts_params(cls, size):
        s9 = float(size) * cls._TS_UV
        x = (math.sqrt(12.0 * s9 + 1.0) + 5.0) / 6.0
        it = int(math.ceil(math.log2(x))) if x > 1.0 else 0
        rad = s9 / (3.0 * (1 << it) - 2.0)
        return it, rad

    @staticmethod
    def _blur_pass(src, dw, dh, radius_src):
        """Hidden/EfficientBlur 单次 blit：目标每个像素中心做 2×2 双线性采样，半径 radius_src 源 texel。"""
        sh, sw = src.shape[:2]
        rw = 0.5 * float(radius_src) / float(sw)
        rh = 0.5 * float(radius_src) / float(sh)
        xs = (np.arange(dw, dtype=np.float32) + 0.5) / float(dw)
        ys = (np.arange(dh, dtype=np.float32) + 0.5) / float(dh)
        gx, gy = np.meshgrid(xs, ys)
        acc = np.zeros((dh, dw), dtype=np.float32)
        for ox, oy in ((-rw, -rh), (rw, -rh), (-rw, rh), (rw, rh)):
            mx = (gx + ox) * sw - 0.5
            my = (gy + oy) * sh - 0.5
            acc += cv2.remap(src, mx, my, cv2.INTER_LINEAR,
                             borderMode=cv2.BORDER_REPLICATE)
        return acc * 0.25

    @classmethod
    def _trueshadow_alpha(cls, mask, size_logical, spread, scale):
        """输入 caster glyph alpha（0..255 float 数组，已按屏幕像素渲染），返回最终阴影 alpha 0..1。"""
        a = mask.astype(np.float32) / 255.0
        ph, pw = a.shape
        it, rad_logical = cls._ts_params(size_logical)
        rad = rad_logical * float(scale)
        # 初始 blit：源=完整 target，临时 RT = target >> 1
        if it > 0:
            cur = cls._blur_pass(a, max(1, pw >> 1), max(1, ph >> 1), rad)
            w22 = 2 * it - 1
            for depth in range(1, w22):
                # BlurAtDepth 里 level=min(depth, 2*(iter-1)-depth)，factor=min(level+1, maxDepth)
                level = depth if depth <= it - 1 else 2 * (it - 1) - depth
                factor = min(level + 1, 6)
                cur = cls._blur_pass(cur, max(1, pw >> factor), max(1, ph >> factor), rad)
            blurred = cls._blur_pass(cur, pw, ph, rad)
        else:
            blurred = cls._blur_pass(cls._blur_pass(a, pw, ph, rad), pw, ph, rad)
        alpha_mult = 1.0 / max(1e-4, (1.0 - float(spread)))
        sh_a = np.clip(blurred * alpha_mult, 0.0, 1.0)
        # PostProcess：cutout = (1 - caster alpha)（offset=0，overflow 不走）
        sh_a *= np.clip(1.0 - a, 0.0, 1.0)
        return sh_a

    def _text_patch(self, node, text, alpha, group_alpha):
        txt = node_component(node, "Text")
        fd = txt["fontData"]
        color = txt["color"]
        # TrueShadow 参数（挂同一 GameObject）
        sh = node_component(node, "TrueShadow")
        align = int(fd["alignment"])
        scale = self.r.scale
        px = max(1, int(round(fd["fontSize"] * scale)))
        font = self._font(px)
        # 先量文本包围盒（PIL anchor 相对锚点）
        anchor = "mm" if align == 4 else "ms"
        l, t, r, b = font.getbbox(text, anchor=anchor)
        spx = 0.0
        if sh:
            spx = float(sh["size"]) * scale
        pad = int(math.ceil(spx * 1.4)) + 5
        pw = max(1, r - l + 2 * pad)
        ph = max(1, b - t + 2 * pad)
        ax = pad - l          # 锚点在 patch 里的像素位置
        ay = pad - t
        key = (text, px, tuple(round(float(c), 4) for c in color), align,
               round(float(sh["size"]), 2) if sh else 0,
               round(float(sh["spread"]), 2) if sh else 0,
               tuple(round(float(c), 3) for c in sh["color"]) if sh else None)
        ent = self._text_cache.get(key)
        if ent is not None:
            return ent, ax, ay
        # 文本颜色
        rgb = tuple(int(min(255, max(0, round(float(c) * 255)))) for c in color[:3])
        txt_img = Image.new("RGBA", (pw, ph), (0, 0, 0, 0))
        dr = ImageDraw.Draw(txt_img)
        dr.text((ax, ay), text, font=font, fill=rgb + (255,), anchor=anchor)
        txt_arr = np.asarray(txt_img).astype(np.float32) / 255.0
        text_a = txt_arr[:, :, 3]
        if sh:
            # TrueShadow 真值：caster mask -> ScalableBlur 多级 2×2 双线性 -> PostProcess cutout
            sh_a = self._trueshadow_alpha(text_a * 255.0, float(sh["size"]),
                                          float(sh["spread"]), scale)
            sc = sh["color"]
            # 纹理 RGB = 文字颜色（ClearColor=Graphic.color）；RawImage.color = shadow.color
            sh_rgb = np.array([float(sc[0]) * (rgb[0] / 255.0),
                               float(sc[1]) * (rgb[1] / 255.0),
                               float(sc[2]) * (rgb[2] / 255.0)], dtype=np.float32)
            sh_a = sh_a * float(sc[3])
            # 阴影在文字之下做 Normal blend：outA = ta + sa*(1-ta)
            out_a = text_a + sh_a * (1.0 - text_a)
            out_rgb = np.zeros((ph, pw, 3), dtype=np.float32)
            denom = np.maximum(out_a, 1e-8)
            for ch in range(3):
                out_rgb[:, :, ch] = (txt_arr[:, :, ch] * text_a +
                                     sh_rgb[ch] * sh_a * (1.0 - text_a)) / denom
            patch_arr = np.zeros((ph, pw, 4), dtype=np.uint8)
            patch_arr[:, :, :3] = np.clip(np.rint(out_rgb * 255.0), 0, 255).astype(np.uint8)
            patch_arr[:, :, 3] = np.clip(np.rint(out_a * 255.0), 0, 255).astype(np.uint8)
            patch = Image.fromarray(patch_arr, "RGBA")
        else:
            patch = txt_img
        arr = np.asarray(patch)[::-1].copy()   # GL 行0=底部
        tex = self.r.ctx.texture((pw, ph), 4, arr.tobytes())
        tex.filter = (moderngl.LINEAR, moderngl.LINEAR)
        tex.repeat_x = tex.repeat_y = False
        ent = (tex, pw, ph)
        if len(self._text_cache) > 160:
            oldk = next(iter(self._text_cache))
            try:
                self._text_cache.pop(oldk)[0].release()
            except Exception:
                self._text_cache.pop(oldk, None)
        self._text_cache[key] = ent
        return ent, ax, ay

    def _draw_text(self, node, alpha):
        if alpha <= 1e-4:
            return
        txt = node_component(node, "Text")
        text = self.texts.get(node, txt["text"])
        col = txt["color"]
        a = alpha * float(col[3])
        if a <= 1e-4:
            return
        patch, ax, ay = self._text_patch(node, text, a, alpha)
        tex, pw, ph = patch
        fd = txt["fontData"]
        align = int(fd["alignment"])
        scale = self.r.scale
        px_size = max(1, int(round(fd["fontSize"] * scale)))
        font = self._font(px_size)
        if align == 4:
            # MiddleCenter：锚点=矩形中心
            cx, cy = xform(node.m, node.w * 0.5, node.h * 0.5)
            tx, ty = cx * scale, self.r.h - cy * scale
        else:
            # LowerCenter（7）：水平矩形中心，底部=矩形底边；基线向上留 descent
            cx, _ = xform(node.m, node.w * 0.5, node.h * 0.5)
            _, by = xform(node.m, node.w * 0.5, 0.0)
            _, descent = font.getmetrics()
            tx, ty = cx * scale, (self.r.h - by * scale) - descent * 0.6
        left = tx - ax
        top = ty - ay
        # 画到 logical 坐标
        x0 = left / scale
        y0 = (self.r.h - (top + ph)) / scale
        prog = self.r.ui_program()
        tex.use(0)
        prog["_MainTex"].value = 0
        prog["_Color"].value = (1.0, 1.0, 1.0, min(1.0, max(0.0, a)))
        M = (1.0 / scale, 0.0, 0.0, 1.0 / scale, x0, y0)
        prog["_MVP"].write(self.r.mvp(M).T.tobytes())
        ctx = self.r.ctx
        ctx.enable(moderngl.BLEND)
        ctx.blend_func = moderngl.SRC_ALPHA, moderngl.ONE_MINUS_SRC_ALPHA
        self.r.quad(prog, M, pw, ph).render()

    # ---------------------------------------------------------------- 绘制
    def _draw_image(self, node, group_alpha, color_override=None):
        img = node_component(node, "Image")
        if not img:
            return
        if img.get("sprite") and img["sprite"][1]:
            self.r.draw_node(node, time=self.game.time if hasattr(self.game, "time") else 0.0,
                             color=color_override, group_alpha=group_alpha)
        else:
            # 纯色 Image（BG 的全屏黑遮罩，sprite=0，UI/Default）
            col = color_override or img["color"]
            c = (float(col[0]), float(col[1]), float(col[2]), float(col[3]) * group_alpha)
            if c[3] <= 1e-4:
                return
            prog = self.r.ui_program()
            r = self.r
            tex = r.white_texture()
            tex.use(0)
            prog["_MainTex"].value = 0
            prog["_Color"].value = (1.0, 1.0, 1.0, 1.0)
            prog["_MVP"].write(r.mvp(node.m).T.tobytes())
            r.ctx.enable(moderngl.BLEND)
            r.ctx.blend_func = moderngl.SRC_ALPHA, moderngl.ONE_MINUS_SRC_ALPHA
            r.quad(prog, node.m, node.w, node.h, color=c).render()

    def _draw_node_recursive(self, node, base_alpha, extra_alpha=1.0):
        """绘制 Window 的一个子树（按 Image -> Text -> children 顺序）。"""
        # 自身 Image（ButtonBGLine/No/Yes/BG0/BG1）
        img = node_component(node, "Image")
        if img:
            a = base_alpha * extra_alpha
            tint = None
            if node is self.no_node:
                t = self.no_tint
                tint = (t[0], t[1], t[2], t[3])
            elif node is self.yes_node:
                t = self.yes_tint
                tint = (t[0], t[1], t[2], t[3])
            self._draw_image(node, a, color_override=tint)
        txt = node_component(node, "Text")
        if txt:
            self._draw_text(node, base_alpha * extra_alpha)
        for c in T[node.tr]["children"]:
            ch = self.by_path[T[c]["path"]]
            ex = extra_alpha
            if node is self.window and ch is self.btn_line_node:
                ex = self.line_alpha
            self._draw_node_recursive(ch, base_alpha, ex)

    def draw(self, r, t):
        if not self.visible or self.root_alpha <= 1e-4:
            return
        # 1) 全屏黑遮罩 BG
        self._draw_image(self.bg, self.root_alpha * self.bg_alpha)
        # 2) Window 子树（Window CanvasGroup alpha + 各自 CanvasGroup）
        # 按场景 children 顺序精确画：BG0,BG1,Title,Content1,Content2,ButtonBGLine,Warnings
        base = self.root_alpha * self.win_alpha
        for ch in self.win_children:
            if ch is self.btn_line_node:
                # ButtonBGLine 的 CanvasGroup 168 alpha 由曲线2驱动
                self._draw_node_recursive(ch, base * self.line_alpha, 1.0)
            elif ch is self.warn_node:
                self._draw_node_recursive(ch, base * self.warn_alpha, 1.0)
            else:
                self._draw_node_recursive(ch, base, 1.0)
