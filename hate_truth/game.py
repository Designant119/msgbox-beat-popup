# -*- coding: utf-8 -*-
"""Chapter9 拼图解锁的玩法逻辑（逐条照 IL2CPP 反汇编复原，不是凭观感调的）。

对应游戏脚本：
  Chapter9PuzzlePiece   —— 拖拽 / 吸附 / 弹回 / 揭剪影
  Chapter9PuzzleControl —— 音效调度、落位闪光、全部完成、完成后的后处理过渡
  TweenInfo / TweenOneShootControl / TweenManager —— Fade(Image/CanvasGroup) 与 AnimationCurve 求值
  Chapter9PuzzlePopupControl —— 点门弹窗（本文件只给出点击事件，弹窗在 popup 里另接）
"""
import math
import os

import numpy as np
from PIL import Image

from . import glcore
from .glcore import MB, ASSETS, TEXIDX, TEXDIR, local_matrix, mm, inv, xform, node_component, comp_by_id


# ---------------------------------------------------------------- 镜头畸变坐标反算
# 原版 Canvas / PopupCanvas 都挂了 LensDistortionGraphicRaycaster：
# 画面经 LensDistortionSettings 扭曲后再显示，射线检测和 PuzzlePiece.TryGetLocalPoint
# 都会先调 ScreenToSource(鼠标屏幕坐标)，把“看到的输出坐标”换回“未扭曲的源坐标”。
# 参数与 post.py::lens_distortion 同源：size=1.95, convergence=0.489, aspect=5,
# center=(0.5,0.5)。少了这一步，实际游玩点击/拖拽会与画面错位（左右 10% 处约 40px，越靠边越大）。
LENS_CENTER = (0.5, 0.5)
LENS_SIZE = 1.95
LENS_CONVERGENCE = 0.489
LENS_ASPECT = 5.0


def _lens_params():
    cx, cy = LENS_CENTER
    mx = max(1.0 - cx, cx)
    my = max(1.0 - cy, cy)
    corner = math.hypot(mx * LENS_ASPECT, my) * LENS_SIZE
    return cx, cy, corner


def lens_output_uv_to_source_uv(u, v):
    """LensDistortionSettings.OutputUvToSourceUv（uv 顶部向下/Unity 底部向上等价，中心对称）。"""
    cx, cy, corner = _lens_params()
    dx = u - cx
    dy = v - cy
    px = dx * LENS_ASPECT
    r = math.hypot(px, dy) / corner
    f = 1.0 - r * r * LENS_CONVERGENCE
    return px * f / LENS_ASPECT + cx, dy * f + cy


def lens_output_to_source_px(px, py, w, h):
    """窗口像素（左上原点）→ 未扭曲源像素（左上原点），对应 raycaster.ScreenToSource。"""
    sx, sy = lens_output_uv_to_source_uv(px / w, py / h)
    return sx * w, sy * h


def lens_source_to_output_px(sx, sy, w, h):
    """上式的反函数：未扭曲源像素 → 它最终显示在窗口里的像素（供测试/预览模拟“点看到的位置”）。"""
    cx, cy, corner = _lens_params()
    us, vs = sx / w, sy / h
    pxs = (us - cx) * LENS_ASPECT
    pys = vs - cy
    rs = math.hypot(pxs, pys)
    if rs < 1e-12:
        return sx, sy
    # 径向映射 Rs = Ro * (1 - (Ro/corner)^2 * conv)，在有效显示范围内单调递增。
    rmax = corner / math.sqrt(3.0 * LENS_CONVERGENCE)
    def rs_of(ro):
        rr = ro / corner
        return ro * (1.0 - rr * rr * LENS_CONVERGENCE)
    lo, hi = 0.0, rmax
    if rs_of(hi) < rs:
        ro = hi
    else:
        for _ in range(60):
            mid = 0.5 * (lo + hi)
            if rs_of(mid) < rs:
                lo = mid
            else:
                hi = mid
        ro = 0.5 * (lo + hi)
    scale = ro / rs
    uo = cx + (pxs * scale) / LENS_ASPECT
    vo = cy + pys * scale
    return uo * w, vo * h


# ---------------------------------------------------------------- AnimationCurve
def curve_eval(keys, x):
    """Unity AnimationCurve.Evaluate（仅 Clamped 两端 + 加权切线）。"""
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
            # 解三次贝塞尔 x(u) = x（x 单调）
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


# ---------------------------------------------------------------- Tween
class TweenInfo:
    """Unity 侧 TweenInfo 组件（只实现用到的 Fade：Image alpha=5 / CanvasGroup alpha=6）。"""

    def __init__(self, cid):
        v = comp_by_id(cid)
        self.cid = int(cid)
        self.tween_type = v["tweenType"]
        self.target_comp = v["targetComponent"][1]
        self.duration = float(v["duration"])
        self.delay = float(v["delay"])
        self.ease_type = v["easeType"]
        self.keys = v["curve"]["keys"]
        self.target = float(v["target"][0])
        self.start = float(v["start"][0])
        self.on_complete = v.get("onComplete") or []
        self.active = False
        self.pending = False
        self.elapsed = 0.0
        self.done = True
        self._owner = None

    def bind(self, owner, getter, setter):
        self._owner = owner
        self._get = getter
        self._set = setter

    def play(self):
        if self.duration > 0.0 or self.delay > 0.0:
            self.pending = True
            self.active = False
            self.done = False
        else:
            # duration==0 且 delay==0：立即把值写成 target
            self.done = True
            self.pending = False
            self.active = False
            self._set(self.target)

    def over(self):
        # TweenOneShootControl.Over / Play 会把每个 TweenInfo 的 isOver 置 1
        self.pending = False
        self.active = False

    def step_start(self):
        self.start = float(self._get())
        self.elapsed = 0.0
        self.active = True
        self.pending = False
        self.done = False

    def step(self, dt):
        if self.pending:
            self.step_start()
        if not self.active:
            return
        self.elapsed += dt
        if self.delay > 0 and self.elapsed < self.delay:
            return
        t = (self.elapsed - self.delay) / self.duration
        p = min(1.0, max(0.0, t))
        if self.ease_type == 15:
            k = curve_eval(self.keys, p)
        else:
            k = p
        val = self.start + (self.target - self.start) * k
        self._set(val)
        if self.elapsed - self.delay >= self.duration:
            self._set(self.target)
            self.active = False
            self.done = True
            for ev in self.on_complete:
                self._owner.handle_tween_event(self, ev)

    def evaluate_only(self, p):
        return curve_eval(self.keys, p)


# ---------------------------------------------------------------- 碎片
class Piece:
    def __init__(self, game, idx):
        self.game = game
        self.idx = idx
        self.path = f"Canvas/Gate/Pieces/{idx}"
        self.node = game.r.by_path[self.path]
        self.parent = self.node.parent
        cfg_id, cfg = glcore.node_component_with_id(self.node, "Chapter9PuzzlePiece")
        self.cfg_id = cfg_id
        self.cfg = cfg
        self.snap_threshold = float(cfg["snapThreshold"])
        self.snap_duration = float(cfg["snapDuration"])
        self.snap_keys = cfg["snapCurve"]["keys"]
        self.return_duration = float(cfg["returnDuration"])
        self.return_keys = cfg["returnCurve"]["keys"]
        self.char_keys = cfg["characterShowCurve"]["keys"]
        # target（_Targets/i）的 anchoredPosition 直接从变换读
        tid_target = int(cfg["target"][1])
        self.target_node = None
        for n in game.r.nodes:
            if int(n.tr) == tid_target:
                self.target_node = n
                break
        self.target_path = self.target_node.path if self.target_node else None
        self.target_ap = list(glcore.T[self.target_node.tr]["anchoredPosition"]) if self.target_node else [0.0, 0.0]
        # Image
        img = node_component(self.node, "Image")
        self.mat_id = img["material"][1]
        self.sprite_id = img["sprite"][1]
        self.color = list(img["color"])
        self.raycast_target = True
        self.enabled = True
        self.alpha_threshold = 0.2            # Awake: set_alphaHitTestMinimumThreshold(0.2)
        # 状态
        self.initial_pos = list(glcore.T[self.node.tr]["anchoredPosition"])
        self.ap = list(self.initial_pos)      # anchoredPosition 当前值
        self.state = 0                        # 0空闲 1拖拽 2弹回 3吸附
        self.anim_time = 0.0
        self.drag_start = list(self.initial_pos)
        self.pointer_local_at_start = [0.0, 0.0]
        self.pointer_local = [0.0, 0.0]
        self.settle_from = list(self.initial_pos)
        self.settle_to = list(self.initial_pos)
        self.char_active = False
        self.char_elapsed = 0.0
        self.char_opacity = 0.0
        # 命中测试用的贴图 alpha（原图，行 0 = 顶部）
        self._alpha = None
        sp = ASSETS["sprites"].get(str(self.sprite_id)) or {}
        tex_id = sp.get("texture")
        info = TEXIDX.get("35:" + str(tex_id)) if tex_id is not None else None
        if info and info.get("file"):
            im = Image.open(os.path.join(TEXDIR, info["file"])).convert("RGBA")
            self._alpha = np.asarray(im)[:, :, 3]

    # ---- 矩阵
    def matrix(self):
        t2 = dict(glcore.T[self.node.tr])
        t2["anchoredPosition"] = [self.ap[0], self.ap[1]]
        L, w, h = local_matrix(t2, self.parent.w, self.parent.h)
        return mm(self.parent.m, L)

    def completed(self):
        return self.state == 3

    # ---- 坐标
    def parent_local(self, cx, cy):
        return xform(inv(self.parent.m), cx, cy)

    def try_get_local_point(self, cx, cy):
        self.pointer_local = list(self.parent_local(cx, cy))
        return True

    def apply_drag_position(self):
        self.ap[0] = self.drag_start[0] + (self.pointer_local[0] - self.pointer_local_at_start[0])
        self.ap[1] = self.drag_start[1] + (self.pointer_local[1] - self.pointer_local_at_start[1])

    # ---- 事件
    def try_begin_drag(self, cx, cy):
        if self.state != 0:
            return False
        if not self.try_get_local_point(cx, cy):
            return False
        if self.state == 1:
            self.pointer_local = list(self.pointer_local)
            return False
        self.pointer_local_at_start = list(self.pointer_local)
        self.drag_start = list(self.ap)
        self.anim_time = 0.0
        self.state = 1
        self.game.bring_to_front(self.idx)
        self.apply_drag_position()
        self.game.cue("select")
        return True

    def try_end_drag(self, cx, cy):
        if self.state != 1:
            return
        # 原版 OnPointerUp -> TryEndDrag：直接用最后一次 OnDrag/PointerDown 记录的
        # pointerLocal 做 ApplyDragPosition，不会拿抬起事件的坐标再算一次。
        self.apply_drag_position()
        self.settle_from = list(self.ap)
        dx = self.ap[0] - self.target_ap[0]
        dy = self.ap[1] - self.target_ap[1]
        dist = math.hypot(dx, dy)
        if dist < self.snap_threshold:
            # 吸附
            self.settle_to = list(self.target_ap)
            self.state = 3
            self.raycast_target = False   # Image 虚调用(0)：落位后不再吃射线
            self.anim_time = 0.0
            self.game.on_piece_completed(self)
            self.char_active = True
            self.char_elapsed = 0.0
            self.game.start_coroutine(("showchar", self.idx))
        else:
            dx0 = self.settle_from[0] - self.initial_pos[0]
            dy0 = self.settle_from[1] - self.initial_pos[1]
            if math.hypot(dx0, dy0) <= 1.0:
                self.ap = list(self.initial_pos)
                self.state = 0
            else:
                self.state = 2
                self.settle_to = list(self.initial_pos)
            self.anim_time = 0.0

    # ---- 每帧
    def update(self, dt):
        if self.state == 0:
            return
        self.anim_time += dt
        if self.state == 1:
            self.apply_drag_position()
            return
        dur = self.snap_duration if self.state == 3 else self.return_duration
        keys = self.snap_keys if self.state == 3 else self.return_keys
        t = self.anim_time / dur
        p = min(t, 1.0)
        if t < 0.0:
            p = 0.0
        k = curve_eval(keys, p)
        self.ap[0] = self.settle_from[0] + (self.settle_to[0] - self.settle_from[0]) * k
        self.ap[1] = self.settle_from[1] + (self.settle_to[1] - self.settle_from[1]) * k
        if p >= 1.0:
            if self.state == 3:
                self.enabled = False          # Behaviour.set_enabled(false)
            else:
                self.state = 0

    def set_character_opacity(self, p):
        self.char_opacity = curve_eval(self.char_keys, p)

    def step_showchar(self, dt):
        # ShowCharacter.MoveNext
        self.char_elapsed += dt
        if self.char_elapsed < 0.5:
            p = min(1.0, max(0.0, self.char_elapsed * 2.0))
            self.set_character_opacity(p)
            return False
        self.char_opacity = 1.0        # 收尾直接 setOpacity(1)：curve.Evaluate 之后 SetFloat
        # 注意 MoveNext 收尾调 SetCharacterOpacity(1.0)，curve.Evaluate(1.0)=1
        return True

    # ---- 命中
    def hit_test(self, cx, cy):
        if not self.node.active or self.game.piece_hidden(self.idx):
            return False
        if not self.raycast_target:
            return False
        M = self.matrix()
        lx, ly = xform(inv(M), cx, cy)
        if not (0 <= lx <= self.node.w and 0 <= ly <= self.node.h):
            return False
        if self._alpha is not None:
            h, w = self._alpha.shape
            ix = min(w - 1, max(0, int(lx / self.node.w * w)))
            iy = min(h - 1, max(0, int((1.0 - ly / self.node.h) * h)))
            if self._alpha[iy, ix] / 255.0 < self.alpha_threshold:
                return False
        return True


# ---------------------------------------------------------------- 主控
class PuzzleGame:
    """拼图阶段真值状态机 + 画面输出。坐标：UI 画布逻辑单位（原点左下，2400x1080@1280x576）。"""

    HL_PATH = "Canvas/Gate/HL"
    GATE_PATH = "Canvas/Gate/Gate"
    FINAL_GATE_PATH = "Canvas/Final/Gate"

    def __init__(self, width=1280, height=576):
        self.r = glcore.TruthRenderer(width, height)
        self.w, self.h = self.r.w, self.r.h
        self.scale = self.r.scale
        self.cw, self.ch = self.r.cw, self.r.ch
        self.time = 0.0
        self.pieces = {i: Piece(self, i) for i in range(1, 7)}
        self.siblings = [1, 2, 3, 4, 5, 6]
        self.hidden = set()
        self.pointer_screen = None
        self.pointer = (0.0, 0.0)
        self.drag = None
        self.cues = []          # [("select",t),("place",t),...] 供音效层消费
        self.coroutines = []
        self.phase = "puzzle"
        # HL（GateHL 加色）alpha 初值 = Image.color.a = 0
        self.hl_alpha = 0.0
        # CanvasGroup 163（Final 整层）初值 alpha 0 / blocksRaycasts False
        self.final_alpha = 0.0
        self.final_blocks = False
        # 完成后后处理过渡：TweenCompletePostEffects
        self.post_wait = None      # None=没开始；>0 等待；之后 post_t 0..1
        self.post_t = 0.0
        self.post_done = False
        self.bloom_brightness = 1.0
        self.vig_radius = 0.55
        self.glitch_brightness = 0.0
        self.exposure = 0.0
        # Tweens（组件 id → TweenInfo）
        self.tw = {cid: TweenInfo(cid) for cid in (180, 181, 173, 174, 188)}
        for cid, ti in self.tw.items():
            if ti.tween_type == 5:
                ti.bind(self, lambda: self.hl_alpha, lambda v: setattr(self, "hl_alpha", float(v)))
            else:
                ti.bind(self, lambda: self.final_alpha, lambda v: setattr(self, "final_alpha", float(v)))
        self.tweens_pending = []
        self.tweens_active = []
        # 对照视频已知时序用的时间轴（记录事件发生时刻）
        self.log = []
        self.done = False
        # 点门后的确认弹窗（PopupCanvas）+ 确认后的离场故障过渡
        from .popup import Popup
        self.popup = Popup(self)
        # 离场粒子系统 hateParticles（ParticleSystem 组件80/81）
        from .hate_particle import HateParticles
        self.hate_particles = HateParticles(self)

    # ---------- 调度
    def cue(self, name):
        self.cues.append((name, self.time))
        self.log.append((round(self.time, 4), name))

    def start_coroutine(self, co):
        self.coroutines.append([co, 0.0])

    def bring_to_front(self, idx):
        if idx in self.siblings:
            self.siblings.remove(idx)
            self.siblings.append(idx)

    def piece_hidden(self, idx):
        return idx in self.hidden

    def handle_tween_event(self, ti, ev):
        if ev.get("method") == "set_blocksRaycasts":
            self.final_blocks = bool(ev.get("boolArg", True))
            self.log.append((round(self.time, 4), "final_blocks_raycasts"))

    # ---------- 输入（px,py 为窗口像素坐标，左上原点）
    def _to_logical(self, px, py):
        # LensDistortionGraphicRaycaster.ScreenToSource：屏幕显示坐标 → 未扭曲源坐标
        sx, sy = lens_output_to_source_px(px, py, self.w, self.h)
        return sx / self.scale, (self.h - sy) / self.scale

    def logical_to_visible_px(self, lx, ly):
        """未扭曲 UI 逻辑坐标 → 玩家肉眼看到它的窗口像素坐标（测试/自动预览用）。"""
        sx = lx * self.scale
        sy = self.h - ly * self.scale
        return lens_source_to_output_px(sx, sy, self.w, self.h)

    def pointer_down(self, px, py):
        cx, cy = self._to_logical(px, py)
        self.pointer_screen = (px, py)
        self.pointer = (cx, cy)
        # 弹窗可见时拦截所有输入（ScreenSpaceCamera Canvas sortingOrder=1 在最上层）
        if self.popup.visible:
            self.popup.handle_down(cx, cy)
            return True
        # 1) Final 层的 Gate 按钮（CanvasGroup.blocksRaycasts 开了才可点）
        if self.final_blocks and self.phase != "popup":
            ng = self.r.by_path[self.FINAL_GATE_PATH]
            lx, ly = xform(inv(ng.m), cx, cy)
            if 0 <= lx <= ng.w and 0 <= ly <= ng.h:
                self.cue("gate_click")
                self.popup.show()
                return True
        # 2) 碎片（后画的在顶层：拼图子物体顺序倒序）
        if self.phase == "puzzle":
            for idx in reversed(self.siblings):
                p = self.pieces[idx]
                if p.hit_test(cx, cy):
                    if p.state == 0:
                        ok = p.try_begin_drag(cx, cy)
                        if ok:
                            self.drag = idx
                            return True
                    break
        return False

    def pointer_move(self, px, py):
        cx, cy = self._to_logical(px, py)
        self.pointer_screen = (px, py)
        self.pointer = (cx, cy)
        if self.popup.visible:
            self.popup.handle_move(cx, cy)
            return
        if self.phase == "puzzle":
            for idx in range(1, 7):
                p = self.pieces[idx]
                if p.state == 1:
                    p.try_get_local_point(cx, cy)

    def pointer_up(self, px, py):
        cx, cy = self._to_logical(px, py)
        self.pointer_screen = (px, py)
        self.pointer = (cx, cy)
        if self.popup.visible:
            self.popup.handle_up(cx, cy)
            return
        if self.phase == "puzzle":
            for idx in range(1, 7):
                p = self.pieces[idx]
                if p.state == 1:
                    p.try_end_drag(cx, cy)
                    if self.drag == idx:
                        self.drag = None

    # ---------- 玩法回调
    def on_piece_completed(self, piece):
        if all(p.completed() for p in self.pieces.values()):
            # 全部完成：PlayLastPieceSE / CompleteAmbient 调度，showCompletePanelAnim，
            # pieceAllCompleteTween，TweenCompletePostEffects 协程
            self.cue("place_last")
            self.cue("complete_ambient")
            self.phase = "complete"
            # showCompletePanelAnim（TweenInfo 188，挂在 Final 的 TweenOneShootControl 上）
            ti = self.tw[188]
            ti.over()
            ti.play()
            # pieceAllCompleteTween（HL/Tween 上的 174 立即清 0 + 173 三秒曲线）
            for cid in (174, 173):
                t = self.tw[cid]
                t.over()
                t.play()
            self.post_wait = 1.5
            self.post_t = 0.0
            self.post_done = False
        else:
            self.cue("place")
            # pieceCompletedTween：Over() 后 Play() → 181 立即把 HL alpha 置 1，
            # 180 从当前值按曲线 1 秒淡到 0
            for cid in (181, 180):
                t = self.tw[cid]
                t.over()
                t.play()

    # ---------- 每帧
    def update(self, dt):
        self.time += dt
        self._update_tweens(dt)
        for i in range(1, 7):
            self.pieces[i].update(dt)
        # ShowCharacter 协程
        for co in list(self.coroutines):
            kind, idx = co[0]
            if kind == "showchar":
                done = self.pieces[idx].step_showchar(dt)
                if done:
                    self.coroutines.remove(co)
        self.hate_particles.update(dt)
        self.popup.update(dt)
        if self.popup.done:
            self.done = True
        # TweenCompletePostEffects
        if self.post_wait is not None and not self.post_done:
            if self.post_wait > 0:
                self.post_wait -= dt
            else:
                self.post_t += dt
                p = min(1.0, max(0.0, self.post_t))
                c = curve_eval(comp_by_id(196)["completePostEffectCurve"]["keys"], p)
                self.glitch_brightness = 0.0 + c
                self.vig_radius = c * (-0.2) + 0.55
                self.bloom_brightness = 1.0 - c
                if self.post_t >= 1.0:
                    self.post_done = True

    def _update_tweens(self, dt):
        # 待启动的 TweenInfo（TweenManager 从栈里弹出→记录起始值）
        for cid, ti in self.tw.items():
            if ti.pending:
                ti.step_start()
        for cid, ti in self.tw.items():
            if ti.active:
                ti.step(dt)

    # ---------- 渲染
    def render(self, time=None, post=True):
        """把当前状态画到 FBO，过完整后处理链，返回 HxWx4 float（行0=顶部）。"""
        r = self.r
        t = self.time if time is None else time
        r.begin()
        # Canvas 子节点次序：FG(整屏光) → BG(三角底纹) → Gate → Final
        r.draw_node(r.by_path["Canvas/FG/Image"], time=t)
        r.draw_node(r.by_path["Canvas/BG/MosaicRoot/Mosaic"], time=t)
        # Gate 子树：实测画面顺序是 HL → Gate 框 → Pieces（见真值手册；_Targets inactive 不画）
        hl = r.by_path[self.HL_PATH]
        r.draw_node(hl, time=t, color=(1.0, 1.0, 1.0, self.hl_alpha))
        r.draw_node(r.by_path[self.GATE_PATH], time=t)
        for idx in self.siblings:
            p = self.pieces[idx]
            if idx in self.hidden:
                continue
            node = p.node
            img = node_component(node, "Image")
            r.draw_node(node, time=t, matrix=p.matrix(), color=tuple(img["color"]),
                        extra_floats={"_CharacterOpacity": p.char_opacity})
        # Final 层：CanvasGroup alpha 控制整层显隐
        if self.final_alpha > 0.0:
            face = r.by_path["Canvas/Final/Face"]
            gate = r.by_path[self.FINAL_GATE_PATH]
            r.draw_node(face, time=t, group_alpha=self.final_alpha)
            r.draw_node(gate, time=t, group_alpha=self.final_alpha)
        # PopupCanvas 在主 Canvas 之上，但粒子排序层是 Top（sortingLayerID 816144859），
        # 排在 Default 之后，因此先画弹窗、再画离场粒子（粒子叠在弹窗之上），最后过后处理。
        if self.popup.visible:
            self.popup.draw(r, t)
        if self.hate_particles.active:
            self.hate_particles.draw(r)
        raw = r.read()
        if not post:
            return raw
        from . import post as postmod
        kw = dict(bloom_brightness=self.bloom_brightness,
                  vig_radius=self.vig_radius,
                  glitch_brightness=self.glitch_brightness,
                  time=t, exposure=self.exposure)
        if self.popup.visible:
            kw["exposure"] = self.popup.exposure
            kw["glitch_range"] = self.popup.glitch_range
            if self.popup.vig_radius is not None:
                kw["vig_radius"] = self.popup.vig_radius
            kw["levels_out_white"] = self.popup.levels_out_white
        out, _ = postmod.process(raw, **kw)
        return out