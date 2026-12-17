# 《ハテ》谱面段后处理 shader（真值）

全部来自 `7f9f74dd91ec79e582770b7dfa55b21f.bundle` 里的 5 个 Shader 对象，公式逐行未改：

- `glitch.frag`：`PostEffects/Glitch`，`rgbChannelOffset=false` 使用的单次采样程序；在 GLSL 里补了 `mirUV()`，等价替代 Unity 贴图采样器的 **Mirror** 环绕（`Glitch4in1` 资产为 Point + Mirror）。
- `rgb_shift.frag`：`PostEffects/RGBShift`
- `vignette_pass0.frag` / `vignette_noise.frag`：`PostEffects/VignettePlus` 主 pass 与半分辨率噪声 pass
- `lens_distortion.frag`：`PostEffects/LensDistortion`（程序里 `_Size`、`_Convergence` 传的是 prefab 值 × 0.01，见 `LensDistortionSettings.SetMaterialData`）
- `esc_control.frag`：`PostEffects/ESCContol`（对比度/亮度/饱和度）
- `blit.vert`、`mask.frag`、`present.frag`：桌面渲染适配（背景黑幕、桌面抓屏通道转换、最终 alpha）

时间轴和参数来自 `HateLevelEffects` 及其五个 Settings 组件的 prefab 真值，固化在 `hate_truth/chart_timeline.py`。
