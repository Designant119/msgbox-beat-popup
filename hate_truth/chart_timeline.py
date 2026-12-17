# -*- coding: utf-8 -*-
"""《ハテ》谱面段后处理时间轴 —— 真值，自动从 7f9f74dd...bundle 的 HateLevelEffects prefab 导出。

所有 AnimationDirector 均为 separated=0 / easeType=0（线性）；
早于首关键帧取首帧值，晚于末帧保持末帧值（AnimationDirector.Evaluate 的反汇编行为）。
"""

END_TIME = 174.0

# 每条曲线: [(谱面时间秒, 值), ...]
CURVES = {
    'conv':                       [(98.8000, 0.0), (104.3800, -8.0)],
    'edgeSmoothness':             [(98.8000, 0.0), (104.3800, 0.025)],
    'vignetteRadius':             [(114.5900, 0.2), (170.8900, 0.2), (170.9000, -2.0)],
    'vignetteDarkness':           [(77.8300, 0.0), (98.8000, 0.5), (104.3800, 0.8), (170.8900, 0.8), (170.9000, 1.0)],
    'vignetteNoiseBrightness':    [(0.0000, 0.36), (121.6300, 0.36), (159.7200, 0.8), (165.4300, 1.5)],
    'vignetteLineOpacity':        [(0.0000, 0.0), (2.5000, 0.02), (110.1800, 0.02), (114.0000, 0.1)],
    'glitchRange':                [(81.6200, 0.0), (98.8000, 0.025), (104.3800, 0.05), (104.3900, 0.0), (105.6000, 0.0), (106.3270, 0.025), (106.9400, 0.013), (119.7000, 0.013), (119.7100, 0.3), (120.2000, 0.015), (127.3300, 0.015), (127.3400, 0.25), (128.0000, 0.017), (134.9400, 0.017), (134.9500, 0.25), (135.5000, 0.018), (142.5700, 0.018), (142.5800, 0.25), (143.2000, 0.019), (150.1800, 0.019), (150.1900, 0.25), (150.8000, 0.02), (157.8000, 0.02), (157.8100, 0.25), (158.3000, 0.021), (165.4300, 0.021), (166.6500, 0.0)],
    'shiftRadius':                [(81.6200, 10.0), (98.8000, 3.5), (104.3700, 2.0), (104.3800, 10.0), (113.9000, 10.0), (114.0000, 3.0), (114.5000, 10.0), (121.6200, 10.0), (121.6300, 3.0), (122.2000, 10.0), (129.2300, 10.0), (129.2400, 3.0), (129.8000, 4.5), (136.8500, 4.5), (136.8600, 3.0), (137.3000, 4.2), (144.4800, 4.2), (144.4900, 3.0), (145.0000, 4.0), (152.0900, 4.0), (152.1000, 2.8), (152.6000, 3.8), (159.7100, 3.8), (159.7200, 2.5), (160.5000, 3.5), (165.4300, 3.5), (168.0000, 10.0)],
    'exposure':                   [(0.0000, 1.0)],
    'saturate':                   [(0.0000, 1.0)],
    'contrast':                   [(121.6300, 1.0), (159.7200, 1.3), (165.4300, 1.8)],
    'bgAlpha':                    [(98.8000, 0.0), (104.3800, 0.8)],
}

# 组件 prefab 固定参数（HateGlitchSettings / HateRGBShiftSettings / HateVignettePlusSettings /
# HateLensDistortionSettings / HateExposure_Saturate_ContrastSettings）
GLITCH = dict(layer1Strength=(1.0, 2.0), layer2Strength=(0.5, 0.5), layer3Strength=(1.0, 2.0),
              layer1Speed=0.2, layer2Speed=0.1, layer3Speed=0.1, rgbChannelOffset=False)
RGB_SHIFT = dict(deform=0.45, center=(0.5, 0.5))
VIGNETTE = dict(center=(0.5, 0.5), smoothness=0.8, noiseSaturation=1.0, noiseSampleRate=0.5)
LENS = dict(center=(0.5, 0.5), size=80.0, useScreenAspect=False, manualAspect=1.12, scale=0.01)
COLOR_BALANCE = dict(brightness=1.0, saturation=1.0, averageColor=(0.5, 0.5, 0.5))


def evaluate(name, t):
    ks = CURVES[name]
    if t <= ks[0][0]:
        return ks[0][1]
    if t >= ks[-1][0]:
        return ks[-1][1]
    lo, hi = 0, len(ks) - 1
    while hi - lo > 1:
        mid = (lo + hi) // 2
        if ks[mid][0] <= t:
            lo = mid
        else:
            hi = mid
    t0, v0 = ks[lo]; t1, v1 = ks[hi]
    u = (t - t0) / (t1 - t0) if t1 > t0 else 1.0
    return v0 + (v1 - v0) * u


def params_at(t):
    """返回谱面时间 t（秒）处五个后处理组件 + 背景黑幕的全部参数。"""
    return dict(
        conv=evaluate("conv", t),
        edge=evaluate("edgeSmoothness", t),
        vignetteRadius=evaluate("vignetteRadius", t),
        vignetteDarkness=evaluate("vignetteDarkness", t),
        noiseBrightness=evaluate("vignetteNoiseBrightness", t),
        lineOpacity=evaluate("vignetteLineOpacity", t),
        glitchRange=evaluate("glitchRange", t),
        shiftRadius=evaluate("shiftRadius", t),
        brightness=evaluate("exposure", t),
        saturation=evaluate("saturate", t),
        contrast=evaluate("contrast", t),
        bgAlpha=evaluate("bgAlpha", t),
    )
