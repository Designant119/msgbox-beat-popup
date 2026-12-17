# -*- coding: utf-8 -*-
"""真值渲染核心：直接用游戏 level35 场景数据 + 原版 shader 画画布。

数据全部来自安装包拆出来的东西（hate_truth/data）：
  scene35_raw.json   场景层级/矩形（level35）
  mb_decoded.json    MonoBehaviour 字段（Image/PuzzlePiece/PuzzleControl/TweenInfo…）
  assets35.json      材质、精灵、贴图引用（sharedassets35）
  canvasgroup.json   CanvasGroup 初始值
  textures_index.json 贴图索引
  shaders/           shader 37(底纹) 38(碎片) 40(门洞光) 36(门完成) 39(粒子) 反编译 GLSL
  tex/               用到的贴图（HDR 的转存成半精度 npy，数值不变）

这里只做渲染，不含玩法逻辑（玩法在 game.py）。
"""
import json
import math
import os
import re
import sys

import moderngl
import numpy as np
from PIL import Image

HERE = os.path.dirname(os.path.abspath(__file__))
DATA = os.path.join(HERE, "data")
TEXDIR = os.path.join(DATA, "tex")

SCENE = json.load(open(os.path.join(DATA, "scene35_raw.json"), encoding="utf-8"))
MB = json.load(open(os.path.join(DATA, "mb_decoded.json"), encoding="utf-8"))
ASSETS = json.load(open(os.path.join(DATA, "assets35.json"), encoding="utf-8"))
TEXIDX = json.load(open(os.path.join(DATA, "textures_index.json"), encoding="utf-8"))
CANVASGROUP = json.load(open(os.path.join(DATA, "canvasgroup.json"), encoding="utf-8"))

T = {int(k): v for k, v in SCENE["transforms"].items()}
GO = {int(k): v for k, v in SCENE["gameObjects"].items()}

# 每个 shader 的 rtBlend0 真值（Shader 对象 m_State.rtBlend0）
# 0=Zero 1=One 5=SrcAlpha 10=OneMinusSrcAlpha
SHADER_BLEND0 = {
    36: (5, 10),   # DoorFinished
    37: (5, 1),    # BakedMosaicPuzzle 加色
    38: (1, 10),   # PuzzlePiece 预乘
    39: (5, 10),   # HateParticle
    40: (5, 1),    # GateHL 加色
}
_GL_BLEND = {0: moderngl.ZERO, 1: moderngl.ONE, 5: moderngl.SRC_ALPHA,
             10: moderngl.ONE_MINUS_SRC_ALPHA}

# ---------------------------------------------------------------- GLSL 适配
def _strip_binary(raw: bytes) -> str:
    text = raw.decode("utf-8", "ignore")
    i = text.find("#ifdef VERTEX")
    if i < 0:
        raise ValueError("shader 里找不到 VERTEX 段")
    text = text[i:]
    depth = 0
    seen_frag = False
    keep = []
    for line in text.split("\n"):
        s = line.lstrip()
        if s.startswith(("#if ", "#ifdef", "#ifndef")):
            depth += 1
            if "FRAGMENT" in s:
                seen_frag = True
        elif s.startswith("#endif"):
            depth -= 1
            keep.append(line)
            if depth == 0 and seen_frag:
                break
            continue
        elif depth == 0 and ("\x00" in line or "UNITY_" in line):
            break
        keep.append(line)
    return re.sub(r"[\x00-\x08\x0b\x0c\x0e-\x1f]+", "", "\n".join(keep))


def _common(src: str) -> str:
    src = re.sub(r"^\s*#version[^\n]*\n", "", src, flags=re.M)
    src = re.sub(r"^\s*precision\s+\w+\s+\w+\s*;\s*$", "", src, flags=re.M)
    src = re.sub(r"#define\s+UNITY_LOCATION\(x\)[^\n]*", "#define UNITY_LOCATION(x)", src)
    for pfx in ("in ", "out "):
        for q in ("highp ", "mediump ", "lowp "):
            src = src.replace(pfx + q, pfx)
    src = src.replace("highp ", "").replace("mediump ", "").replace("lowp ", "")
    for loc, name in ((0, "in_POSITION0"), (1, "in_TEXCOORD0"), (2, "in_COLOR0")):
        src = src.replace(f"in vec4 {name}", f"layout(location={loc}) in vec4 {name}")
    return src


def prepare_glsl(raw: bytes):
    text = _common(_strip_binary(raw))
    return ("#version 330 core\n#define VERTEX 1\n" + text,
            "#version 330 core\n#define FRAGMENT 1\n" + text)


def compile_shader_file(path):
    return prepare_glsl(open(path, "rb").read())


# ---------------------------------------------------------------- 2D 矩阵
def mm(A, B):
    a1, b1, c1, d1, x1, y1 = A
    a2, b2, c2, d2, x2, y2 = B
    return (a1 * a2 + b1 * c2, a1 * b2 + b1 * d2, c1 * a2 + d1 * c2, c1 * b2 + d1 * d2,
            x1 + a1 * x2 + b1 * y2, y1 + c1 * x2 + d1 * y2)


def tr(x, y):
    return (1.0, 0.0, 0.0, 1.0, x, y)


def rot(th):
    c, s = math.cos(th), math.sin(th)
    return (c, -s, s, c, 0.0, 0.0)


def inv(M):
    a, b, c, d, x, y = M
    det = a * d - b * c
    ia, ib, ic, id_ = d / det, -b / det, -c / det, a / det
    return (ia, ib, ic, id_, -(ia * x + ib * y), -(ic * x + id_ * y))


def xform(M, x, y):
    a, b, c, d, tx, ty = M
    return a * x + b * y + tx, c * x + d * y + ty


def local_matrix(t, pw, ph):
    sd = t["sizeDelta"]
    w = (t["anchorMax"][0] - t["anchorMin"][0]) * pw + sd[0]
    h = (t["anchorMax"][1] - t["anchorMin"][1]) * ph + sd[1]
    px, py = t["pivot"]
    Px = t["anchorMin"][0] * pw + t["anchoredPosition"][0] - px * sd[0] + px * w
    Py = t["anchorMin"][1] * ph + t["anchoredPosition"][1] - py * sd[1] + py * h
    q = t["localRotation"]
    th = 2.0 * math.atan2(q[2], q[3])
    sx, sy = t["localScale"][0], t["localScale"][1]
    M = mm(tr(Px, Py), rot(th))
    M = mm(M, (sx, 0.0, 0.0, sy, 0.0, 0.0))
    M = mm(M, tr(-px * w, -py * h))
    return M, w, h


class Node:
    __slots__ = ("path", "name", "go", "tr", "m", "w", "h", "comps", "children", "parent",
                 "active", "depth", "group_alpha", "own_group_alpha")

    def __repr__(self):
        return f"<Node {self.path}>"


def build_nodes(canvas_w, canvas_h, root_path="Canvas"):
    out = []
    by_path = {}

    def walk(tid, M, pw, ph, depth, parent, pactive=True, pgroup=1.0):
        t = T[tid]
        name = GO[t["go"]]["name"]
        L, w, h = local_matrix(t, pw, ph)
        W = mm(M, L)
        n = Node()
        n.path, n.name, n.go, n.tr = t["path"], name, t["go"], tid
        n.m, n.w, n.h, n.depth = W, w, h, depth
        n.comps = GO[t["go"]]["components"]
        n.active = pactive and GO[t["go"]].get("active", True)
        ga = 1.0
        for cid in n.comps:
            rec = CANVASGROUP.get(str(cid))
            if rec:
                ga *= rec["alpha"]
        n.own_group_alpha = ga
        n.group_alpha = pgroup * ga
        n.children = t["children"]
        n.parent = parent
        out.append(n)
        by_path[n.path] = n
        for c in t["children"]:
            walk(c, W, w, h, depth + 1, n, n.active, n.group_alpha)

    root = next(k for k, v in T.items() if v["path"] == root_path)
    for c in T[root]["children"]:
        walk(c, (1, 0, 0, 1, 0, 0), canvas_w, canvas_h, 1, None)
    return out, by_path


def node_component(node, cls):
    for cid in node.comps:
        rec = MB.get(str(cid))
        if rec and rec["class"] == cls:
            return rec["values"]
    return None


def node_component_with_id(node, cls):
    for cid in node.comps:
        rec = MB.get(str(cid))
        if rec and rec["class"] == cls:
            return cid, rec["values"]
    return None, None


def comp_by_id(cid):
    rec = MB.get(str(cid))
    return rec["values"] if rec else None


# ---------------------------------------------------------------- 渲染器
UI_VS = """#version 330 core
layout(location=0) in vec3 in_POSITION0;
layout(location=1) in vec2 in_TEXCOORD0;
layout(location=2) in vec4 in_COLOR0;
uniform mat4 _MVP;
out vec2 vUV;
out vec4 vColor;
void main(){ vUV = in_TEXCOORD0; vColor = in_COLOR0; gl_Position = _MVP * vec4(in_POSITION0, 1.0); }
"""
UI_FS = """#version 330 core
in vec2 vUV;
in vec4 vColor;
uniform sampler2D _MainTex;
uniform vec4 _Color;
out vec4 fragColor;
void main(){ fragColor = texture(_MainTex, vUV) * vColor * _Color; }
"""


class TruthRenderer:
    """把 level35 的 Canvas 画到 (W,H) 的帧缓冲里；后处理在 post.py。"""

    def __init__(self, width=1280, height=576):
        self.w, self.h = int(width), int(height)
        # CanvasScaler: ScaleWithScreenSize / Expand → scaleFactor = min(w/1920,h/1080)
        self.scale = min(self.w / 1920.0, self.h / 1080.0)
        self.cw = self.w / self.scale
        self.ch = self.h / self.scale
        if sys.platform.startswith("linux"):
            self.ctx = moderngl.create_standalone_context(backend="egl")
        else:
            self.ctx = moderngl.create_standalone_context()
        self.fbo = self.ctx.simple_framebuffer((self.w, self.h), components=4)
        self.fbo.use()
        self.progs = {}
        self.textures = {}
        self.nodes, self.by_path = build_nodes(self.cw, self.ch)
        self._tex_arrays = {}
        self._quad_cache = {}

    # ---- 贴图
    def texture(self, pid, tag="35"):
        k = (tag, int(pid))
        if k in self.textures:
            return self.textures[k]
        info = TEXIDX.get(f"{tag}:{pid}")
        if info is None:
            for alt in ("35", "28"):
                info = TEXIDX.get(f"{alt}:{pid}")
                if info is not None:
                    tag = alt
                    k = (alt, int(pid))
                    break
        if not info:
            return None
        if info.get("hdr"):
            # HDR 贴图行 0 = 贴图底部（Unity 自底向上），和 GL 上传方向一致，不能再翻转
            arr = np.load(os.path.join(TEXDIR, info["npy"])).astype("f4")
            h, w = arr.shape[:2]
            tex = self.ctx.texture((w, h), 4, arr.tobytes(), dtype="f4")
            tex.filter = (moderngl.LINEAR, moderngl.LINEAR)
            tex.repeat_x = tex.repeat_y = True
        else:
            path = os.path.join(TEXDIR, info["file"])
            img = Image.open(path).convert("RGBA").transpose(Image.FLIP_TOP_BOTTOM)
            tex = self.ctx.texture(img.size, 4, img.tobytes())
            tex.filter = (moderngl.LINEAR, moderngl.LINEAR)
            tex.repeat_x = tex.repeat_y = True
        self.textures[k] = tex
        return tex

    def program(self, shader_pid):
        if shader_pid in self.progs:
            return self.progs[shader_pid]
        path = os.path.join(DATA, "shaders", f"s35_{shader_pid}_p9_s0.glsl")
        vs, fs = compile_shader_file(path)
        prog = self.ctx.program(vertex_shader=vs, fragment_shader=fs)
        self.progs[shader_pid] = prog
        return prog

    def ui_program(self):
        if "ui" not in self.progs:
            self.progs["ui"] = self.ctx.program(vertex_shader=UI_VS, fragment_shader=UI_FS)
        return self.progs["ui"]

    def white_texture(self):
        if "_white" not in self.textures:
            self.textures["_white"] = self.ctx.texture(
                (1, 1), 4, bytes([255, 255, 255, 255]))
        return self.textures["_white"]

    # ---- 几何
    def quad(self, prog, matrix, w, h, uv=(0, 0, 1, 1), color=(1, 1, 1, 1)):
        # VAO/VBO 缓存：每帧重建缓冲在软件 GL 下非常慢，同尺寸颜色写回即可
        key = (id(prog), float(w), float(h), tuple(float(v) for v in uv))
        col_t = tuple(float(v) for v in color)
        ent = self._quad_cache.get(key)
        if ent is None:
            pts = np.array([[0, 0], [w, 0], [0, h], [w, h]], dtype="f4")
            pos = np.zeros((4, 3), dtype="f4")
            pos[:, 0], pos[:, 1] = pts[:, 0], pts[:, 1]
            u0, v0, u1, v1 = uv
            tex = np.array([[u0, v0], [u1, v0], [u0, v1], [u1, v1]], dtype="f4")
            parts = {"in_POSITION0": pos, "in_TEXCOORD0": tex,
                     "in_COLOR0": np.tile(np.array(col_t, dtype="f4"), (4, 1))}
            names = [n for n in ("in_POSITION0", "in_TEXCOORD0", "in_COLOR0") if n in prog]
            data = np.hstack([parts[n] for n in names]).astype("f4").tobytes()
            ibo = self.ctx.buffer(np.array([0, 1, 2, 2, 1, 3], dtype="i4").tobytes())
            vbo = self.ctx.buffer(data)
            fmt = " ".join({"in_POSITION0": "3f", "in_TEXCOORD0": "2f", "in_COLOR0": "4f"}[n]
                           for n in names)
            vao = self.ctx.vertex_array(prog, [(vbo, fmt, *names)],
                                        index_buffer=ibo, index_element_size=4)
            ent = self._quad_cache[key] = [vao, vbo, col_t, names, None]
            # 保留生成顶点数据的函数参数供颜色更新
            ent[4] = (pos, tex, names)
        elif ent[2] != col_t:
            pos, tex, names = ent[4]
            parts = {"in_POSITION0": pos, "in_TEXCOORD0": tex,
                     "in_COLOR0": np.tile(np.array(col_t, dtype="f4"), (4, 1))}
            ent[1].write(np.hstack([parts[n] for n in names]).astype("f4").tobytes())
            ent[2] = col_t
        return ent[0]

    def set_common(self, prog, matrix, time=0.0):
        # 画布在相机前 100 单位、相机正交半高 5：画布全高(ch) = 10 世界单位
        s = 10.0 / self.ch
        a, b, c, d, tx, ty = matrix
        m2 = np.array([[a, b, 0, tx], [c, d, 0, ty], [0, 0, 1, 0], [0, 0, 0, 1]], dtype="f4")
        base = np.eye(4, dtype="f4")
        base[0, 0] = base[1, 1] = s
        base[0, 3] = -(self.cw * 0.5) * s
        base[1, 3] = -(self.ch * 0.5) * s
        base[2, 3] = 90.0
        o2w = base @ m2
        hw = 5.0 * (self.cw / self.ch)
        vp = np.eye(4, dtype="f4")
        vp[0, 0] = 1.0 / hw
        vp[1, 1] = 1.0 / 5.0
        vp[2, 2] = 0.0
        vp[2, 3] = -0.8
        for name, mat in (("hlslcc_mtx4x4unity_ObjectToWorld", o2w),
                          ("hlslcc_mtx4x4unity_MatrixVP", vp)):
            if name in prog:
                prog[name].value = tuple(tuple(float(v) for v in col) for col in mat.T)
        if "_Time" in prog:
            prog["_Time"].value = (time / 20.0, time, time * 2.0, time * 3.0)
        if "_ProjectionParams" in prog:
            prog["_ProjectionParams"].value = (1.0, 0.3, 1000.0, 0.001)
        if "_WorldSpaceCameraPos" in prog:
            prog["_WorldSpaceCameraPos"].value = (0.0, 0.0, -10.0)

    def mvp(self, matrix):
        a, b, c, d, tx, ty = matrix
        o2w = np.array([[a, b, 0, tx], [c, d, 0, ty], [0, 0, 1, 0], [0, 0, 0, 1]], dtype="f4")
        vp = np.eye(4, dtype="f4")
        vp[0, 0] = 2.0 / self.cw
        vp[1, 1] = 2.0 / self.ch
        vp[0, 3] = -1.0
        vp[1, 3] = -1.0
        return (vp @ o2w).astype("f4")

    # ---- 材质绑定
    def bind_material(self, prog, mat_id, start_unit=1, extra_floats=None):
        mat = ASSETS["materials"].get(str(mat_id))
        if not mat:
            return
        for k, v in mat["floats"].items():
            try:
                prog[k].value = float(v)
            except Exception:
                pass
        if extra_floats:
            for k, v in extra_floats.items():
                try:
                    prog[k].value = float(v)
                except Exception:
                    pass
        for k, v in mat["colors"].items():
            try:
                u = prog[k]
                # 材质 colors 里可能存 vec2/vec3（如 _NormalMoveDir/_TransMoveDir），
                # 必须按 shader uniform 的真实维度上传，塞 4 个分量会抛异常被吞掉变全 0。
                dim = getattr(u, "dimension", 4)
                vals = (v["r"], v["g"], v["b"], v["a"])
                u.value = vals[0] if dim == 1 else vals[:dim]
            except Exception:
                pass
        unit = start_unit
        for k, te in mat["texEnvs"].items():
            tag = "28" if (k == "_NoiseMap" and mat.get("name") == "BackedMosaicPuzzle") else "35"
            tex = self.texture(te["texture"], tag)
            if tex is not None:
                try:
                    tex.use(unit)
                    prog[k].value = unit
                    unit += 1
                except Exception:
                    pass
            try:
                prog[k + "_ST"].value = (te["scale"]["x"], te["scale"]["y"],
                                         te["offset"]["x"], te["offset"]["y"])
            except Exception:
                pass

    def _apply_defaults(self, prog, sprite_tex, extra_textures, time):
        members = getattr(prog, "_members", {})
        for name, u in list(members.items()):
            if type(u).__name__ != "Uniform":
                continue
            try:
                if name.endswith("_ST"):
                    cur = u.value
                    if not any(abs(v) > 1e-6 for v in cur):
                        u.value = (1.0, 1.0, 0.0, 0.0)
                elif name.endswith("_TexelSize"):
                    base = "_" + name[1:-len("_TexelSize")]
                    tex = extra_textures.get(base) or extra_textures.get(base + "Map") or sprite_tex
                    if tex is not None:
                        w, h = tex.size
                        u.value = (1.0 / w, 1.0 / h, float(w), float(h))
                elif name == "_ClipRect":
                    u.value = (0.0, 0.0, self.cw, self.ch)
            except Exception:
                pass

    def sprite_texture(self, sprite_id):
        sp = ASSETS["sprites"].get(str(sprite_id))
        if not sp:
            return None
        return sp.get("texture")

    def sprite_uv(self, sprite_id):
        # Unity Sprite 可能只是贴图里的一块矩形（例如 PopupButtonBG 的 L/R 两半）。
        # 贴图上传时已上下翻转，rect 的 y 从原图底部起算，正好对应 GL 的 v。
        sp = ASSETS["sprites"].get(str(sprite_id))
        if not sp:
            return (0.0, 0.0, 1.0, 1.0)
        rc = sp.get("rect") or {}
        rw, rh = rc.get("w"), rc.get("h")
        tex = ASSETS["textures"].get(str(sp.get("texture")), {})
        tw, th = tex.get("w"), tex.get("h")
        if not rw or not rh or not tw or not th:
            return (0.0, 0.0, 1.0, 1.0)
        x, y = rc.get("x", 0.0), rc.get("y", 0.0)
        return (x / tw, y / th, (x + rw) / tw, (y + rh) / th)

    # 节点绘制
    def draw_node(self, node, time=0.0, matrix=None, color=None, extra_floats=None,
                  group_alpha=None):
        img = node_component(node, "Image")
        raw = None if img else node_component(node, "RawImage")
        graphic = img or raw
        if not graphic:
            return False
        if img:
            sprite = img["sprite"][1] if img.get("sprite") else 0
            tex_id = self.sprite_texture(sprite) if sprite else None
        else:
            sprite, tex_id = 0, None
        mat_id = graphic["material"][1] if graphic.get("material") else 0
        if sprite == 0 and not mat_id:
            return False
        c = tuple(color) if color is not None else tuple(graphic["color"])
        ga = node.group_alpha if group_alpha is None else group_alpha
        if ga != 1.0:
            c = (c[0], c[1], c[2], c[3] * ga)
        M = matrix or node.m
        ctx = self.ctx
        ctx.enable(moderngl.BLEND)
        ctx.blend_func = moderngl.SRC_ALPHA, moderngl.ONE_MINUS_SRC_ALPHA

        if mat_id in (0, None):
            if tex_id is None:
                return False
            prog = self.ui_program()
            tex = self.texture(tex_id)
            if tex is None:
                return False
            tex.use(0)
            prog["_MainTex"].value = 0
            prog["_Color"].value = (1.0, 1.0, 1.0, 1.0)
            prog["_MVP"].write(self.mvp(M).T.tobytes())
            self.quad(prog, M, node.w, node.h, uv=self.sprite_uv(sprite), color=c).render()
            return True

        shader_pid = ASSETS["materials"][str(mat_id)]["shader"]
        bs, bd = SHADER_BLEND0.get(shader_pid, (5, 10))
        ctx.blend_func = _GL_BLEND[bs], _GL_BLEND[bd]
        prog = self.program(shader_pid)
        self.set_common(prog, M, time)
        self.bind_material(prog, mat_id, 1, extra_floats=extra_floats)
        tex = self.texture(tex_id) if tex_id else self.white_texture()
        if tex is not None and "_MainTex" in prog:
            tex.use(0)
            prog["_MainTex"].value = 0
        mats = {}
        for k, te in ASSETS["materials"].get(str(mat_id), {}).get("texEnvs", {}).items():
            tag = "28" if (k == "_NoiseMap" and
                           ASSETS["materials"][str(mat_id)].get("name") == "BackedMosaicPuzzle") else "35"
            t = self.texture(te["texture"], tag)
            if t is not None:
                mats[k] = t
        self._apply_defaults(prog, tex, mats, time)
        self.quad(prog, M, node.w, node.h, color=c).render()
        return True

    # 整帧
    def begin(self):
        self.fbo.use()
        self.ctx.clear(0.0, 0.0, 0.0, 1.0)

    def read(self):
        raw = np.frombuffer(self.fbo.read(components=4, dtype="f1"), dtype=np.uint8)
        arr = raw.reshape(self.h, self.w, 4).astype(np.float32)[::-1] / 255.0
        return arr  # 行 0 = 屏幕顶部