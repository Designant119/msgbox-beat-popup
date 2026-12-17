# -*- coding: utf-8 -*-
"""离场粒子段：level35 的 ParticleSystem `hateParticles`（Chapter9PuzzleControl.PlayNextStage 确认瞬间 Play()）。

数据全部来自场景序列化（hate_truth/data/hate_particle.json，由 scene35_raw.json 组件80/81 解码）：
  - Main：lengthInSec=5，looping=true，simulationSpeed=1，scalingMode=Local，maxParticles=30000
  - Emission：rateOverTime 为加权曲线（0s≈0.001 × 5000/s → 5s 时 1 × 5000/s），循环按 duration 归一化
  - Shape：type=5 = Box（Unity 6000 ParticleSystemShapeType.Box=5），体积均匀采样，
           m_Scale=(50.3,13,1)，无旋转；世界坐标中心 (0,0)（相机正交 size=5，视野 10 单位高）
  - Initial：startLifetime 常数 99999；startSpeed 0；startSize 两常数随机 1.5..3；
             startColor mode=RandomColor(4) 在 Gradient(白→黑, alpha=1) 上随机取点并插值：
             vColor=(v,v,v,1)，v∈[0,1)（不是 minColor/maxColor 的黑↔红插值）
  - ColorOverLifetime：白→白（0..0.9735）→透明，寿命极长所以 3.3s 内 alpha≈1
  - Renderer：Billboard，材质 HateParticle（Hidden/HateParticle shader 39），贴图 Hate.png（Clamp/Bilinear）
  - Shader：vertex color 的 R=v 选贴图通道（min(floor(v*4),3)：0=R,1=G,2=B,3=A）；
           saturation = lerp(0.8,1,v)；brightness = max(lerp(-0.5,1,v),0)；
           _Color=(1,0,0,1) 时 HSL 基色=(1,1-sat,1-sat)；
           out.rgb = 基色 * brightness（红色系，v<1/3 时亮度为 0）；
           out.a = selectedChannel * _Color.w * vColor.a
  - UV：v' = v * 2.67 - 0.89，Clamp；横向 u 不变

由于 autoRandomSeed=true，具体随机序列不可复现；这里用固定种子按相同分布重建统计行为。
"""
import json
import math
import os
import random

import moderngl
import numpy as np
from PIL import Image

_HERE = os.path.dirname(os.path.abspath(__file__))
_DATA = os.path.join(_HERE, "data", "hate_particle.json")
_REPO = os.path.dirname(_HERE)
_HATE_PNG = os.path.join(_REPO, "assets", "hate", "Hate.png")


def _curve_eval(keys, x):
    """Unity AnimationCurve.Evaluate（Clamped，加权切线三次贝塞尔）。keys: [{t,v,in,out,iw,ow,wm}]"""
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
            wo = k0["ow"] if (int(k0["wm"]) & 2) else (1.0 / 3.0)
            wi = k1["iw"] if (int(k1["wm"]) & 1) else (1.0 / 3.0)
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


class HateParticles:
    MASK_H = 512  # 烘焙贴图采样缓冲高度（原图 436×139，仅做 ST 变换 + 双线性 + Clamp）

    def __init__(self, game):
        self.game = game
        self.r = game.r
        with open(_DATA, "r", encoding="utf-8") as f:
            self.cfg = json.load(f)
        em = self.cfg["emission"]["rateOverTime"]
        self.rate_keys = [{
            "t": float(k["time"]), "v": float(k["value"]),
            "in": float(k["inSlope"]), "out": float(k["outSlope"]),
            "iw": float(k["inWeight"]), "ow": float(k["outWeight"]),
            "wm": int(k["weightedMode"]),
        } for k in em["keys"]]
        self.rate_mult = float(em["scalar"])
        self.duration = float(self.cfg["main"]["lengthInSec"])
        self.max_particles = int(self.cfg["main"]["maxParticles"])
        ini = self.cfg["initial"]
        self.size_min = float(ini["startSize"]["minScalar"])
        self.size_max = float(ini["startSize"]["scalar"])
        self.gravity = float(ini["gravityModifier"]["scalar"])
        sh = self.cfg["shape"]
        self.sx, self.sy = float(sh["scale"][0]), float(sh["scale"][1])
        self.base_x, self.base_y = 0.0, 0.0
        self.active = False
        self.sim_t = 0.0
        self.spawn_acc = 0.0
        self.rng = random.Random(0x9E3779B9)
        mat = self.cfg["renderer"]["material"]
        self._color = tuple(float(x) for x in mat.get("color", [1.0, 0.0, 0.0, 1.0]))
        self._sat = tuple(float(x) for x in mat.get("saturationRange", [0.8, 1.0]))
        self._br = tuple(float(x) for x in mat.get("brightnessRange", [-0.5, 1.0]))
        self.particles = []  # [x_world, y_world, size_world, channel, r, g, b]
        self.started_at = None
        self._ready = False
        self._tex = []
        self._vao = []
        self._vbo = []
        self._prog = None
        self._mvp = None

    # ---------- GPU 资源
    def _bake_masks(self):
        im = np.asarray(Image.open(_HATE_PNG).convert("RGBA"), dtype=np.float32) / 255.0
        H, W = im.shape[:2]
        m = self.cfg["renderer"]["material"]
        stx, sty = m["hateText_ST"]["scale"]
        ofx, ofy = m["hateText_ST"]["offset"]
        n = self.MASK_H
        # 输出数组行 j=0 对应 v=0（GL 底部）；直接匹配纹理上传首行=v0
        v = (np.arange(n, dtype=np.float32) + 0.5) / n
        u = (np.arange(n, dtype=np.float32) + 0.5) / n
        uu, vv = np.meshgrid(u, v)  # (row j=v, col i=u)
        tx = uu * stx + ofx
        ty = vv * sty + ofy
        # Unity 纹理 v=0 是图像底行 → 图像行索引 y_top = (1 - t_y) * H - 0.5
        map_x = (tx * W - 0.5).astype(np.float32)
        map_y = ((1.0 - ty) * H - 0.5).astype(np.float32)
        import cv2
        chans = []
        for ci in range(4):
            src = im[:, :, ci]
            # 手动 clamp（贴图 WrapMode=Clamp；BORDER_REPLICATE 即 clamp）
            map_x_c = np.clip(map_x, 0.0, W - 1.0)
            map_y_c = np.clip(map_y, 0.0, H - 1.0)
            a = cv2.remap(src, map_x_c, map_y_c, cv2.INTER_LINEAR,
                          borderMode=cv2.BORDER_REPLICATE)
            # 烘焙 RGBA=(白, selectedChannel)：绘制时 UI shader 用 vertex color 乘出红色 RGB，
            # alpha 由选定通道遮罩决定（等价于原 shader 的 out.a = selectedChannel）。
            rgba = np.empty((n, n, 4), dtype=np.uint8)
            rgba[:, :, :3] = 255
            rgba[:, :, 3] = np.clip(a * 255.0 + 0.5, 0, 255).astype(np.uint8)
            chans.append(rgba)
        self._baked = chans

    def _ensure_gl(self):
        if self._ready:
            return
        r = self.r
        ctx = r.ctx
        self._bake_masks()
        for rgba in self._baked:
            tex = ctx.texture((self.MASK_H, self.MASK_H), 4, rgba.tobytes())
            tex.filter = (moderngl.LINEAR, moderngl.LINEAR)
            # 已经 clamp 烘焙好；设 clamp 防止采样越界
            tex.repeat_x = False
            tex.repeat_y = False
            self._tex.append(tex)
        self._prog = r.ui_program()
        self._mvp = r.mvp((1.0, 0.0, 0.0, 1.0, 0.0, 0.0))
        # 预留缓冲：30000 粒子 → 每通道最多 30000*6 顶点；用动态 buffer 每次写所需前缀
        for _ in range(4):
            vbo = ctx.buffer(reserve=self.max_particles * 6 * 9 * 4, dynamic=True)
            vao = ctx.vertex_array(self._prog, [(vbo, "3f 2f 4f",
                                                "in_POSITION0", "in_TEXCOORD0", "in_COLOR0")])
            self._vbo.append(vbo)
            self._vao.append(vao)
        self._ready = True

    # ---------- 控制
    def play(self):
        self._ensure_gl()
        self.active = True
        self.sim_t = 0.0
        self.spawn_acc = 0.0
        self.particles = []
        self.rng = random.Random(0x9E3779B9)
        self.started_at = float(self.game.time)

    def stop(self):
        self.active = False
        self.particles = []
        self.sim_t = 0.0

    # ---------- 模拟
    def _spawn_one(self):
        sh = self.cfg["shape"]
        # Box=5 体积均匀：单位盒经 m_Scale 缩放（无旋转、无位置偏移）
        x = (self.rng.random() - 0.5) * self.sx + self.base_x
        y = (self.rng.random() - 0.5) * self.sy + self.base_y
        size = self.size_min + self.rng.random() * (self.size_max - self.size_min)
        # RandomColor 模式：Unity 在 maxGradient（白→黑）上均匀随机取一点，按渐变
        # 做线性插值得到 vColor=(v,v,v,1)，v∈[0,1)。原片可直接看到四种通道的结果：
        #   v<0.25 → R 通道（brightness=0，全黑不可见）
        #   0.25~0.5 → G 通道碎片，暗红；0.5~0.75 → B 通道碎片，中亮红
        #   0.75~1 → A 通道完整「縄上ユ」字，bright=0.625~1，最亮
        # 原片 22.8s 左下是分段的红碎片、右侧才是完整亮字，且整帧红色峰值长期在
        # 150~200 而非 255，正对应 v 连续分布；若取不插值白键会所有粒子都是 A 通道
        # 满亮整字（密度和亮度都翻数倍），与原片不符。
        grad = self.cfg["initial"]["startColor"].get("gradient", {})
        g_times = grad.get("times", [0.0, 1.0])
        g_cols = grad.get("colors", [[1.0, 1.0, 1.0, 1.0], [0.0, 0.0, 0.0, 1.0]])
        gt = self.rng.random()
        col = g_cols[-1]
        if gt <= float(g_times[0]):
            col = g_cols[0]
        else:
            for k in range(len(g_times) - 1):
                t0, t1 = float(g_times[k]), float(g_times[k + 1])
                if gt <= t1:
                    f = (gt - t0) / max(1e-9, t1 - t0)
                    c0, c1 = g_cols[k], g_cols[k + 1]
                    col = [float(c0[j]) + (float(c1[j]) - float(c0[j])) * f for j in range(4)]
                    break
        v = float(col[0])
        chan = min(int(math.floor(v * 4.0)), 3)
        sat = self._sat[0] + (self._sat[1] - self._sat[0]) * v
        bright = max(self._br[0] + (self._br[1] - self._br[0]) * v, 0.0)
        # 当前材质 _Color=(1,0,0,1)，shader 中 HSL 基色为 (1, 1-sat, 1-sat)
        if self._color[:3] == (1.0, 0.0, 0.0):
            base_r, base_g, base_b = 1.0, 1.0 - sat, 1.0 - sat
        else:
            base_r, base_g, base_b = self._color[:3]
        self.particles.append([x, y, size, chan,
                               base_r * bright, base_g * bright, base_b * bright])

    def update(self, dt):
        if not self.active:
            return
        # 固定小步积分更贴近 Unity 逐帧发射累计；dt 本身即帧步长
        self.sim_t += dt * float(self.cfg["main"]["simulationSpeed"])
        u = (self.sim_t % self.duration) / self.duration
        rate = _curve_eval(self.rate_keys, u) * self.rate_mult
        self.spawn_acc += max(rate, 0.0) * dt
        k = int(self.spawn_acc)
        if k > 0:
            self.spawn_acc -= k
            room = self.max_particles - len(self.particles)
            k = min(k, room)
            for _ in range(k):
                self._spawn_one()
        # 无速度、无重力（startSpeed=0, gravityModifier=0），粒子静止；lifetime 99999 不会死

    # ---------- 渲染
    def draw(self, r):
        if not self.active or not self._ready or not self.particles:
            return
        ctx = r.ctx
        f = r.ch / 10.0  # 相机正交 size=5 → 全高 10 世界单位对应 ch 逻辑单位
        cw, ch = r.cw, r.ch
        # 每通道收集可见粒子的三角形
        arrays = [None, None, None, None]
        buckets = [[], [], [], []]
        for (wx, wy, sz, chan, cr, cg, cb) in self.particles:
            cx = cw * 0.5 + wx * f
            cy = ch * 0.5 + wy * f
            h = sz * f
            x0, y0, x1, y1 = cx - h * 0.5, cy - h * 0.5, cx + h * 0.5, cy + h * 0.5
            if x1 < 0 or y1 < 0 or x0 > cw or y0 > ch:
                continue
            buckets[chan].append((x0, y0, x1, y1, cr, cg, cb))
        any_draw = False
        ctx.enable(moderngl.BLEND)
        ctx.blend_func = moderngl.SRC_ALPHA, moderngl.ONE_MINUS_SRC_ALPHA
        prog = self._prog
        prog["_MVP"].write(self._mvp.T.tobytes())
        prog["_MainTex"].value = 0
        prog["_Color"].value = (1.0, 1.0, 1.0, 1.0)
        for ci in range(4):
            lst = buckets[ci]
            if not lst:
                continue
            n = len(lst)
            arr = np.empty((n, 6, 9), dtype=np.float32)
            # 两三角形：p0(x0,y0) p1(x1,y0) p2(x0,y1) / p2 p1 p3(x1,y1)
            qx = np.array([0.0, 1.0, 0.0, 0.0, 1.0, 1.0], dtype=np.float32)
            qy = np.array([0.0, 0.0, 1.0, 1.0, 0.0, 1.0], dtype=np.float32)
            xs = np.array([[a[0], a[2]] for a in lst], dtype=np.float32)
            ys = np.array([[a[1], a[3]] for a in lst], dtype=np.float32)
            arr[:, :, 0] = xs[:, 0:1] + qx[None, :] * (xs[:, 1:2] - xs[:, 0:1])
            arr[:, :, 1] = ys[:, 0:1] + qy[None, :] * (ys[:, 1:2] - ys[:, 0:1])
            arr[:, :, 2] = 0.0
            arr[:, :, 3] = qx[None, :]
            arr[:, :, 4] = qy[None, :]
            cols = np.array([[a[4], a[5], a[6]] for a in lst], dtype=np.float32)
            arr[:, :, 5] = cols[:, 0:1]
            arr[:, :, 6] = cols[:, 1:2]
            arr[:, :, 7] = cols[:, 2:3]
            arr[:, :, 8] = 1.0
            buf = arr.reshape(-1).tobytes()
            self._vbo[ci].write(buf)
            self._tex[ci].use(0)
            self._vao[ci].render(mode=moderngl.TRIANGLES, vertices=n * 6)
            any_draw = True
        if any_draw:
            ctx.blend_func = moderngl.SRC_ALPHA, moderngl.ONE_MINUS_SRC_ALPHA
