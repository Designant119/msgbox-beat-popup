"""后处理链（真值流程）：
按 level35 / DataAssetPack 里反编译出来的实际 shader + 反汇编出来的 Renderer 流程逐 pass 复刻：
  GlitchDog(初始 glitchMapBrightness=0 → 恒等) → Bloom → LensDistortion → Glitch(glitchRange=0 → 恒等)
  → SimpleVignette → Levels(初始恒等)
全部在「Gamma 空间的 sRGB 数值」上直接算（游戏 m_ActiveColorSpace=0，不线性化）。
"""
import numpy as np
import os

try:
    import cv2
except Exception:
    cv2 = None


def bilinear(img, u, v):
    """Unity 风格双线性采样，clamp 边界；u,v 为归一化坐标（0..1），可为数组。"""
    H, W = img.shape[:2]
    x = u * W - 0.5
    y = v * H - 0.5
    x0 = np.floor(x).astype(np.int64)
    y0 = np.floor(y).astype(np.int64)
    fx = (x - x0).astype(np.float32)
    fy = (y - y0).astype(np.float32)
    x1 = x0 + 1
    y1 = y0 + 1
    x0 = np.clip(x0, 0, W - 1); x1 = np.clip(x1, 0, W - 1)
    y0 = np.clip(y0, 0, H - 1); y1 = np.clip(y1, 0, H - 1)
    if img.ndim == 3:
        fx = fx[..., None]; fy = fy[..., None]
    c00 = img[y0, x0]; c10 = img[y0, x1]; c01 = img[y1, x0]; c11 = img[y1, x1]
    return (c00 * (1 - fx) + c10 * fx) * (1 - fy) + (c01 * (1 - fx) + c11 * fx) * fy


def _grid(h, w):
    xs = (np.arange(w, dtype=np.float32) + 0.5) / w
    ys = (np.arange(h, dtype=np.float32) + 0.5) / h
    return np.meshgrid(xs, ys)


# ------------------------------------------------------------------ Bloom
def _bloom_pass0(src, wo, ho, radius):
    """pass0：src → (wo,ho)，中心 4/8 + 四角 1/8，偏移 d=(radius+1)/2 个源纹素（斜向）。"""
    sh, sw = src.shape[:2]
    u, v = _grid(ho, wo)
    k = radius + 1.0
    dx = k * 0.5 / sw
    dy = k * 0.5 / sh
    acc = bilinear(src, u, v) * 4.0
    acc += bilinear(src, u - dx, v - dy)
    acc += bilinear(src, u + dx, v + dy)
    acc += bilinear(src, u - dx, v + dy)
    acc += bilinear(src, u + dx, v - dy)
    return acc * 0.125


def _bloom_pass1(src, wo, ho, radius):
    """pass1：src → (wo,ho)，8 抽头（轴向 1、对角 2 权重，/12），偏移 d=(radius+1)/2 源纹素。"""
    sh, sw = src.shape[:2]
    u, v = _grid(ho, wo)
    k = radius + 1.0
    dx = k * 0.5 / sw
    dy = k * 0.5 / sh
    acc = bilinear(src, u - 2 * dx, v) * 1.0
    acc += bilinear(src, u - dx, v + dy) * 2.0
    acc += bilinear(src, u, v + 2 * dy) * 1.0
    acc += bilinear(src, u + dx, v + dy) * 2.0
    acc += bilinear(src, u + 2 * dx, v) * 1.0
    acc += bilinear(src, u + dx, v - dy) * 2.0
    acc += bilinear(src, u, v - 2 * dy) * 1.0
    acc += bilinear(src, u - dx, v - dy) * 2.0
    return acc * (1.0 / 12.0)


def bloom_chain(src, radius=1.0, iteration=3, sample_rate=0.25):
    """按 BloomSettings.Renderer 的流程构建模糊链，返回最终 _BlurTex（尺寸 320x144 级别）。"""
    H, W = src.shape[:2]
    w = int(sample_rate * W); h = int(sample_rate * H)
    buf = _bloom_pass0(src, w, h, radius)
    for _ in range(iteration):
        tmp = _bloom_pass1(buf, w, h, radius)
        w = max(w // 2, 4); h = max(h // 2, 4)
        buf = tmp
    # upsample（iteration>=2 时）：尺寸 = 4*w, 4*h，每步 *2
    cnt = iteration - 1
    uw = w * 4; uh = h * 4
    for _ in range(cnt):
        # pass2 在 radius=1 时退化为「取 _BlurTex」→ 等效纯双线性放大
        if cv2 is not None:
            buf = cv2.resize(buf, (uw, uh), interpolation=cv2.INTER_LINEAR)
        else:
            u, v = _grid(uh, uw)
            buf = bilinear(buf, u, v)
        uw *= 2; uh *= 2
    return buf


def bloom_composite(src, blur, intensity=1.2, bloom_color=(1.0, 1.0, 1.0)):
    """pass3（BloomSettings_35.glsl）：screen(src, b1*color)，b1=lerp(b,b²,clamp(intensity-1,0,1))。"""
    H, W = src.shape[:2]
    if cv2 is not None:
        b = cv2.resize(blur, (W, H), interpolation=cv2.INTER_LINEAR)[..., :3]
    else:
        u, v = _grid(H, W)
        b = bilinear(blur, u, v)[..., :3]
    t = float(np.clip(intensity - 1.0, 0.0, 1.0))
    b1 = b + (b * b - b) * t
    col = np.array(bloom_color[:3], dtype=np.float32)
    a = np.clip(b1 * col, 0.0, 1.0)
    rgb = src[..., :3]
    out = rgb + (1.0 - rgb) * a
    return np.clip(out, 0.0, 1.0)


def bloom(src, radius=1.0, threshold=0.13, iteration=3, brightness=1.0, intensity=1.2,
          bloom_color=(1.0, 1.0, 1.0), sample_rate=0.25):
    # 真值：BloomSettings.threshold=0.13 是真参数（ShaderIDs._Threshold），
    # 进 blur 链前先做高光提取：c' = max(c - threshold, 0)。
    # 之前漏了这步 → 全画面被兜底泛光抬亮 0.06（碎片发灰白、黑位不黑）。
    s = src[..., :3]
    if threshold is not None and threshold > 0:
        s = np.clip(s - threshold, 0.0, None)
    blur = bloom_chain(s, radius, iteration, sample_rate)
    col = tuple(c * brightness for c in bloom_color)
    out = bloom_composite(src, blur, intensity, col)
    return out, blur


# ------------------------------------------------------------------ LensDistortion
def lens_distortion(src, center=(0.5, 0.5), size=1.95, convergence=0.489, aspect=5.0, edge=0.0):
    """LensDistortionSettings：uv'=(uv-c)*(aspect,1); r=|uv'|/(corner*size); f=1-r²*conv; src=uv'*f+c。"""
    H, W = src.shape[:2]
    u, v = _grid(H, W)
    mx = max(1.0 - center[0], center[0])
    my = max(1.0 - center[1], center[1])
    corner = float(np.hypot(mx * aspect, my)) * size
    px = (u - center[0]) * aspect
    py = (v - center[1])
    r = np.sqrt(px * px + py * py) / corner
    f = 1.0 - r * r * convergence
    sx = px * f / aspect + center[0]
    sy = py * f + center[1]
    if cv2 is not None:
        mx_ = (sx * W - 0.5).astype(np.float32)
        my_ = (sy * H - 0.5).astype(np.float32)
        out = cv2.remap(src.astype(np.float32), mx_, my_, cv2.INTER_LINEAR,
                        borderMode=cv2.BORDER_REPLICATE)
    else:
        out = bilinear(src, sx, sy)
    if edge > 1e-6:
        m = np.minimum(np.minimum(sx, 1 - sx), np.minimum(sy, 1 - sy)) / edge
        m = np.clip(m, 0, 1); m = m * m * (3 - 2 * m)
        out = out * m[..., None]
    return out


# ------------------------------------------------------------------ SimpleVignette
def simple_vignette(src, center=(0.5, 0.5), smoothness=0.478, radius=0.55, darkness=1.0, line_opacity=0.0):
    H, W = src.shape[:2]
    u, v = _grid(H, W)
    # 注意：Unity uv 原点在左下，屏幕行 0 在顶部 → y 用 1 翻转
    yy = 1.0 - v
    d = np.sqrt((u - center[0]) ** 2 + (yy - center[1]) ** 2) - radius
    t = np.clip(d / max(smoothness, 1e-6), 0.0, 1.0)
    t = t * t * (3.0 - 2.0 * t)
    vig = 1.0 - t * darkness
    rgb = src[..., :3] * vig[..., None]
    if line_opacity > 0:
        s = np.maximum(np.sin(v * 850.0) * 0.5 - 0.25, 0.0) * 4.0
        s = np.clip(s, 0, 1)
        s = s * s * (3.0 - 2.0 * s)
        rgb = rgb + s[..., None] * line_opacity
    out = src.copy()
    out[..., :3] = rgb
    return out


# ------------------------------------------------------------------ Levels
def levels(src, in_black=0.0, in_white=1.0, gamma=1.0, out_black=0.0, out_white=1.0):
    rgb = src[..., :3]
    d = max(in_white - in_black, 1e-5)
    x = np.clip((rgb - in_black) / d, 0.0, 1.0)
    x = np.exp2(np.log2(np.maximum(x, 1e-30)) / max(gamma, 1e-5))
    rgb = x * (out_white - out_black) + out_black
    out = src.copy(); out[..., :3] = rgb
    return out


# ------------------------------------------------------------------ GlitchDog
# 逐行照 GlitchDogSettings 着色器（shaders/cleanpost_GlitchDogSettings.glsl）写的：
# 极坐标里用 DisplaceMap 轻微扭曲、WireNoiseArray 11 帧噪声 + seam 角度窗 + 中心/边缘 mask
# 得到故障色 col，再按 glitchMapBrightness 把 |main-col|-main 叠回主画面。
_GD_CACHE = {}
_GD_DIR = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "assets", "hate")


def _fold_tri(p):
    """shader 的镜像折叠：abs(p)*0.5 → fract → 保留符号 → *2-1 → 1-abs。"""
    q = np.abs(p) * 0.5
    q = q - np.floor(q)
    q = np.copysign(q, p)
    q = q * 2.0 - 1.0
    return 1.0 - np.abs(q)


def _sample_wrap(tex, u, v):
    """Unity Repeat 双线性采样；tex 是 HxWxC float32，uv 为屏幕阵列形状。"""
    h, w = tex.shape[:2]
    x = (u % 1.0) * w - 0.5
    y = (v % 1.0) * h - 0.5
    x0 = np.floor(x).astype(np.int64)
    y0 = np.floor(y).astype(np.int64)
    fx = (x - x0).astype(np.float32)
    fy = (y - y0).astype(np.float32)
    x1 = x0 + 1
    y1 = y0 + 1
    x0 %= w; x1 %= w; y0 %= h; y1 %= h
    if tex.ndim == 3:
        fx = fx[..., None]; fy = fy[..., None]
    c00 = tex[y0, x0]; c10 = tex[y0, x1]; c01 = tex[y1, x0]; c11 = tex[y1, x1]
    return (c00 * (1 - fx) + c10 * fx) * (1 - fy) + (c01 * (1 - fx) + c11 * fx) * fy


def _gd_assets():
    if "tex" in _GD_CACHE:
        return _GD_CACHE["tex"]
    from PIL import Image
    def ld(name, gray=False):
        im = Image.open(os.path.join(_GD_DIR, name)).convert("L")
        return (np.asarray(im).astype(np.float32) / 255.0).copy()
    disp = ld("DisplaceMap.png")
    gmap = ld("GlitchMap.png")
    wires = []
    for i in range(11):
        im = Image.open(os.path.join(_GD_DIR, "wire", f"w{i:02d}.png")).convert("L")
        wires.append((np.asarray(im).astype(np.float32) / 255.0).copy())
    _GD_CACHE["tex"] = (disp, gmap, wires)
    return _GD_CACHE["tex"]


def _settings():
    import json
    p = os.path.join(os.path.dirname(os.path.abspath(__file__)), "data", "settings_decoded.json")
    d = json.load(open(p, encoding="utf-8"))
    return d["35:67"]["values"]


_GD_GRID = {}


def _gd_grid(h, w, aspect, scale):
    """静态极坐标网格（按输出尺寸缓存；o 与 shader VS 一致：o_x=竖直、o_y=水平×aspect）。"""
    key = (h, w, round(aspect, 6), round(scale, 6))
    g = _GD_GRID.get(key)
    if g is not None:
        return g
    X = (np.arange(w, dtype=np.float32) + 0.5) / w
    Y = (np.arange(h, dtype=np.float32) + 0.5) / h
    U, Vtop = np.meshgrid(X, Y)
    V = 1.0 - Vtop
    sc = max(scale, 1e-5)
    o_x = (V - 0.5) / sc
    o_y = (U - 0.5) * aspect / sc
    r = np.sqrt(o_x * o_x + o_y * o_y).astype(np.float32)
    ang = np.arctan2(o_y, o_x).astype(np.float32)
    g = (U.astype(np.float32), V.astype(np.float32), r, ang)
    _GD_GRID[key] = g
    return g


def _fold_tri(x):
    """shader 的 tri-fold：a=abs(x)*.5; fract(a); 若原x<0取负；再 1-|2*a-1|。"""
    return (1.0 - np.abs(2.0 * x - 1.0)).astype(np.float32)


def _remap(tex, u, v):
    """Texture2D 采样（cv2 双线性，坐标 u/v∈[0,1]，边界 clamp）。"""
    h, w = tex.shape[:2]
    mx = (u * w - 0.5).astype(np.float32)
    my = (v * h - 0.5).astype(np.float32)
    return cv2.remap(tex, mx, my, cv2.INTER_LINEAR, borderMode=cv2.BORDER_REPLICATE)


def glitchdog(rgb, t, brightness, aspect, P=None):
    """GlitchDogSettings 后处理（照 cleanpost_GlitchDogSettings.glsl + Init/SetMaterialData 反汇编）。
    rgb: HxWx3 行0=屏幕顶部；返回同形状。"""
    b = float(brightness)
    if b <= 1e-6:
        return rgb
    if P is None:
        P = _settings()
    disp_tex, gmap_tex, wires = _gd_assets()
    h, w = rgb.shape[:2]
    U, V, r, ang = _gd_grid(h, w, aspect, P["scale"])
    tt = float(t)
    # 极坐标 (r, ang) 先加位移速度/偏移再折回（shader: u_xlat0.x=r, u_xlat0.y=ang）
    tdisp = tt * 0.05 * P["displaceSpeed"]          # Unity _Time.x = t/20
    du = _fold_tri((r + tdisp + P["displaceMapOffset"][0] - 0.5) * P["displaceMapScale"][0] + 0.5)
    dv = _fold_tri((ang + tdisp + P["displaceMapOffset"][1] - 0.5) * P["displaceMapScale"][1] + 0.5)
    disp = _remap(disp_tex, du, dv) - 0.5
    # InitMaterialData：_DisplaceStrength = displaceStrength * 0.1（.rodata 0xc35000+0x21c）
    strength = P["displaceStrength"] * 0.1
    dev = disp * strength
    # WireNoiseArray
    tmove = tt * 0.05 * P["noiseMoveSpeed"]
    nu = _fold_tri((r + P["noiseOffset"][0] + tmove - 0.5) * P["noiseScale"][0] + dev + 0.5)
    nv = _fold_tri((ang + P["noiseOffset"][1] + tmove - 0.5) * P["noiseScale"][1] + dev + 0.5)
    wh, ww = wires[0].shape[:2]
    n = len(wires)
    fpos = ((tt * P["noiseEvolveSpeed"]) / max(P["noiseFrameCount"], 1e-5))   # _Time.y = t
    fpos = (fpos - np.floor(fpos)) * P["noiseFrameCount"]
    f0 = int(np.floor(fpos)); fr = float(fpos - f0)
    f1 = f0 + 1
    if f1 >= P["noiseFrameCount"]:
        f1 -= int(P["noiseFrameCount"])
    f0 %= n; f1 %= n
    # Texture2DArray 采样：xy 各缩半纹素（防跨层串色）
    qu = nu * (1.0 - 1.0 / ww) + 0.5 / ww
    qv = nv * (1.0 - 1.0 / wh) + 0.5 / wh
    n0 = _remap(wires[f0], qu, qv)
    n1 = _remap(wires[f1], qu, qv)
    nz = n0 + (n1 - n0) * fr
    # seam 角度窗：π-|ang|
    wnd = np.clip((np.pi - np.abs(ang)) / max(P["seamBlend"] * np.pi, 1e-5), 0.0, 1.0)
    wnd = wnd * wnd * (3.0 - 2.0 * wnd)
    nz = nz * wnd
    # 径向 mask：rr=|r+dev|
    rr = np.abs(r + dev)
    tc = np.clip((rr - P["centerMaskRadius"]) / max(P["centerMaskSmoothness"], 1e-5), 0.0, 1.0)
    cm = np.minimum(tc * tc * (3.0 - 2.0 * tc), 1.0)
    te = np.clip((rr - P["edgeMaskRadius"]) / max(P["edgeMaskSmoothness"], 1e-5), 0.0, 1.0)
    em = np.minimum(te * te * (3.0 - 2.0 * te), 1.0)
    val = np.clip(nz * cm + em, 0.0, 1.0)
    cb = float(np.clip(P["colorBlend"], 0.0, 1.0))
    cc = np.array(P["centerColor"][:3], np.float32)
    ec = np.array(P["edgeColor"][:3], np.float32)
    C = cc + (ec - cc) * cb
    col = val[..., None] * (cb * (C - 1.0) + 1.0)
    diff = np.abs(rgb - col) - rgb
    gu = (U + P["glitchMapOffset"][0] - 0.5) * P["glitchMapScale"][0] + 0.5
    gv = (V + P["glitchMapOffset"][1] - 0.5) * P["glitchMapScale"][1] + 0.5
    g = _remap(gmap_tex, gu, gv)
    gb = np.clip((g - 0.5) * P["glitchMapContrast"] + 0.5, 0.0, 1.0) * b
    return np.clip(gb[..., None] * diff + rgb, 0.0, 1.0)




# ------------------------------------------------------------------ Glitch (离场故障)
_GLITCH_CACHE = {}


def _glitch_settings():
    import json
    p = os.path.join(os.path.dirname(os.path.abspath(__file__)), "data", "settings_decoded.json")
    d = json.load(open(p, encoding="utf-8"))
    return d["35:68"]["values"]


def _glitch_tex():
    """PostEffects/Glitch 的 _GlitchTex（512x512，来自 assets/hate/glitch/tex_Glitch4in1.png）。
    返回 HxWx3 float32，行0=顶部。"""
    if "tex" in _GLITCH_CACHE:
        return _GLITCH_CACHE["tex"]
    from PIL import Image
    p = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
                     "assets", "hate", "glitch", "tex_Glitch4in1.png")
    im = Image.open(p).convert("RGB")
    arr = np.asarray(im).astype(np.float32) / 255.0
    _GLITCH_CACHE["tex"] = arr
    return arr


def _fract32(x):
    x = np.float32(x)
    return np.float32(x - np.floor(x))


def _glitch_coeffs(t, P):
    """逐行转写 PostEffects_Glitch.glsl 顶点着色器（float32 计算，与 GLSL 精度一致）。

    _Time.yzw = (t, 2t, 3t) 分别乘 Layer1/2/3Speed 作为三层种子：
      layer1 种子 t*s1，layer2 种子 2t*s2，layer3 种子 3t*s3。
    每层：f1=fract(seed*.1031+.546)，f2=fract(seed*.1031+.153)；
      u=[f1+0.224, f1+33.554, f2+0.474, f2+33.804]；
      q=u.yw*u.xz；v=fract(2*q*q)*cos(t)；归一化后乘 Strength。
    """
    f = np.float32
    t = f(t)
    c = f(np.cos(float(t)))      # _CosTime.ww = cos(t)
    s1, s2, s3 = f(P["layer1Speed"]), f(P["layer2Speed"]), f(P["layer3Speed"])
    L1 = np.array(P["layer1Strength"][:2], dtype=np.float32)
    L2 = np.array(P["layer2Strength"][:2], dtype=np.float32)
    L3 = np.array(P["layer3Strength"][:2], dtype=np.float32)
    OFF = np.array([0.224023432, 33.5540237, 0.474389642, 33.80439], dtype=np.float32)

    def layer_seed(seed):
        seed = f(seed)
        a = f(seed * f(0.1031))
        f1 = f(a + f(0.546))
        f2 = f(a + f(0.153))
        f1 = f(f1 - np.floor(f1))
        f2 = f(f2 - np.floor(f2))
        # u_xlat2/u_xlat1: 把 [f1,f2] 按 .xxyy 展开成 4 分量再和偏移相加
        u = np.array([f1, f1, f2, f2], dtype=np.float32) + OFF
        q = np.array([f(u[1] * u[0]), f(u[3] * u[2])], dtype=np.float32)
        # dot(q,q)=2*q^2，fract 后乘 cos，再归一化
        v = np.array([f(f(2.0) * q[0] * q[0]), f(f(2.0) * q[1] * q[1])], dtype=np.float32)
        v = np.array([f(v[0] - np.floor(v[0])), f(v[1] - np.floor(v[1]))], dtype=np.float32)
        v = (v * c).astype(np.float32)
        n = f(np.sqrt(f(v[0] * v[0] + v[1] * v[1])))
        if n == 0.0:
            return np.zeros(2, dtype=np.float32)
        return np.array([f(v[0] / n), f(v[1] / n)], dtype=np.float32)

    layer1 = (layer_seed(f(f(t) * s1)) * L1).astype(np.float32)
    layer2 = (layer_seed(f(f(t) * f(2.0) * s2)) * L2).astype(np.float32)
    layer3 = (layer_seed(f(f(t) * f(3.0) * s3)) * L3).astype(np.float32)

    # vs_TEXCOORD4.xyz：另一套 hash（同样按分量不交叉）
    z = [float(np.float32(x - np.floor(x))) for x in (
        f(f(t) * f(0.1031) + f(0.1919)),
        f(f(t) * f(2.0) * f(0.1031) + f(0.810)),
        f(f(t) * f(3.0) * f(0.1031) + f(0.1145)),
    )]
    z0, z1, z2 = f(z[0]), f(z[1]), f(z[2])
    qx = f(f(z0 + f(33.4939346)) * f(z0 + f(0.16393432)))
    qy = f(f(z1 + f(34.2789078)) * f(z1 + f(0.948907495)))
    qz = f(f(z2 + f(34.0607834)) * f(z2 + f(0.730783105)))
    vs4 = []
    for q in (qx, qy, qz):
        v = f(f(2.0) * q * q)
        vs4.append(float(f(v - np.floor(v))))
    return layer1, layer2, layer3, tuple(vs4)


def _sample_channel(ch, u, v_up, wrap=False):
    """按 top-down 单通道图采样（u,v_up 是 Unity 的 uv，v 朝上）。"""
    h, w = ch.shape[:2]
    x = (u * w - 0.5).astype(np.float32)
    y = ((1.0 - v_up) * h - 0.5).astype(np.float32)
    bm = cv2.BORDER_WRAP if wrap else cv2.BORDER_REPLICATE
    return cv2.remap(ch, x, y, cv2.INTER_LINEAR, borderMode=bm)


def glitch(rgb, t, glitch_range, P=None):
    """PostEffects/Glitch 的 rgbChannelOffset=true 分支（cleanpost_GlitchSettings.glsl 第二份片段）。"""
    rng = float(glitch_range)
    if rng <= 1e-6:
        return rgb
    if P is None:
        P = _glitch_settings()
    layer1, layer2, layer3, vs4 = _glitch_coeffs(t, P)
    tex = _glitch_tex()
    H, W = rgb.shape[:2]
    xs = (np.arange(W, dtype=np.float32) + 0.5) / W
    ys = (np.arange(H, dtype=np.float32) + 0.5) / H
    U, Ytop = np.meshgrid(xs, ys)
    Vup = 1.0 - Ytop
    # _GlitchTex 采样（shader: texture(_GlitchTex, vs_TEXCOORD1.xy)，uv 与屏幕同）
    n = np.empty((H, W, 3), dtype=np.float32)
    for c in range(3):
        # glitch tex 也按 Unity uv 朝上采样 -> 内部转 top-down
        n[..., c] = _sample_channel(tex[..., c], U, Vup, wrap=True)
    n = (n - 0.5) * rng
    # R/G/B 各自 UV 累积偏移
    uR = U + n[..., 0] * np.float32(layer1[0]) * np.float32(vs4[0])
    vR = Vup + n[..., 0] * np.float32(layer1[1]) * np.float32(vs4[0])
    uG = uR + n[..., 1] * np.float32(layer2[0]) * np.float32(vs4[1])
    vG = vR + n[..., 1] * np.float32(layer2[1]) * np.float32(vs4[1])
    uB = uG + n[..., 2] * np.float32(layer3[0]) * np.float32(vs4[2])
    vB = vG + n[..., 2] * np.float32(layer3[1]) * np.float32(vs4[2])
    out = np.empty_like(rgb)
    out[..., 0] = _sample_channel(rgb[..., 0], uR, vR, wrap=False)
    out[..., 1] = _sample_channel(rgb[..., 1], uG, vG, wrap=False)
    out[..., 2] = _sample_channel(rgb[..., 2], uB, vB, wrap=False)
    return np.clip(out, 0.0, 1.0)


# ------------------------------------------------------------------ 总链
# 链序照 Chapter9 的 PostEffect 栈：GlitchDog → Bloom → LensDistortion → SimpleVignette → Levels
# 初始态：GlitchDog.glitchMapBrightness=0（恒等）→ Bloom(threshold .13) → LensDistortion
#        → SimpleVignette(smoothness .478, radius .55, darkness 1) → Levels(恒等)
# 拼完 1.5s 后 TweenCompletePostEffects 1 秒内推：bloom.brightness 1→0、
#   vignette.radius .55→.35、glitchDog.glitchMapBrightness 0→1。
# 弹窗打开时 ApplyExposure(p)：Levels.outBlack=p, inWhite=1-0.999p（曝光白化的那个曲线）。

DEFAULTS = dict(
    bloom_radius=1.0, bloom_threshold=0.13, bloom_iteration=3,
    bloom_brightness=1.0, bloom_intensity=1.2, bloom_sample_rate=0.25,
    ld_size=1.95, ld_convergence=0.489, ld_aspect=5.0,
    vig_smoothness=0.478, vig_radius=0.55, vig_darkness=1.0, vig_line=0.0,
    glitch_brightness=0.0,
    time=0.0,
    exposure=0.0,
    glitch_range=0.0,
    levels_out_white=1.0,
)


def levels_exposure(src, p):
    p = min(1.0, max(0.0, float(p)))
    return levels(src, in_black=0.0, in_white=1.0 - 0.999 * p, gamma=1.0,
                  out_black=p, out_white=1.0)


def process(raw, **kw):
    """raw: HxWx4 float，行0=屏幕顶部；rgb 已经是画布叠在黑底上的合成结果。"""
    c = dict(DEFAULTS)
    c.update(kw)
    img = raw.astype(np.float32)
    ones = np.ones_like(img[..., 3:4])
    base = np.concatenate([img[..., :3], ones], -1)
    gb = float(c.get("glitch_brightness", 0.0))
    if gb > 1e-6:
        hm, wm = base.shape[:2]
        g_rgb = glitchdog(base[..., :3], float(c.get("time", 0.0)), gb, wm / hm)
        base = np.concatenate([g_rgb, ones], -1)
    rgb, blur = bloom(base, radius=c["bloom_radius"], iteration=c["bloom_iteration"],
                      brightness=c["bloom_brightness"], intensity=c["bloom_intensity"],
                      sample_rate=c["bloom_sample_rate"], threshold=c["bloom_threshold"])
    base = np.concatenate([rgb, ones], -1)
    base = lens_distortion(base, center=(0.5, 0.5), size=c["ld_size"],
                           convergence=c["ld_convergence"], aspect=c["ld_aspect"])
    gr = float(c.get("glitch_range", 0.0))
    if gr > 1e-6:
        g_rgb = glitch(base[..., :3], float(c.get("time", 0.0)), gr)
        base = np.concatenate([g_rgb, ones], -1)
    base = simple_vignette(base, center=(0.5, 0.5), smoothness=c["vig_smoothness"],
                           radius=c["vig_radius"], darkness=c["vig_darkness"],
                           line_opacity=c["vig_line"])
    exp = min(1.0, max(0.0, float(c.get("exposure", 0.0))))
    ow = float(c.get("levels_out_white", 1.0))
    if exp > 1e-6 or abs(ow - 1.0) > 1e-6:
        base = levels(base, in_black=0.0, in_white=1.0 - 0.999 * exp,
                      gamma=1.0, out_black=exp, out_white=ow)
    return base, blur
