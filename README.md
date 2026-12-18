# msgbox-beat-popup

Windows 原生 MessageBox 卡点弹窗。一首歌放多久，屏幕就炸多久：鼓点一响弹一个系统弹窗，位置随机铺开，一直留着，点“确定”才走。

节奏点直接从谱面文件扒，不用手数。当前配的是《ハテ》AT 官方谱面：1132 个卡点，平均每秒 6.6 个。

## ハテ 拼图解锁（`hate_puzzle.py`）

Ch.9 Phase 2 的拼图彩蛋，独立窗口程序。**画面、动画、交互不再照录屏调参**，全部按游戏本体还原：

- `hate_truth/glcore.py`：读取 `level35` 场景节点 / 材质 / 贴图（含 4 张 HDR 强度图），用 GL 跑游戏原版 5 个 shader
  （`BakedMosaicPuzzle` 拼图底纹、`PuzzlePiece` 碎片、`GateHL` 门洞光、`DoorFinished` 拼完的门、`HateParticle`）。
- `hate_truth/post.py`：照反编译 shader 复刻后处理链：GlitchDog → Bloom → LensDistortion → Glitch → SimpleVignette → Levels；
  GlitchDog 的极坐标 (r, angle) 采样、`_DisplaceStrength×0.1`、`_Time=(t/20,t,2t,3t)` 等按 IL2CPP 反汇编逐项对齐。
- `hate_truth/game.py`：逐条照 `Chapter9PuzzlePiece` / `Chapter9PuzzleControl` / `TweenInfo` / `TweenOneShotControl`
  反汇编写的状态机：拖拽、40 单位吸附阈值、0.2s 吸附 / 0.4s 弹回曲线、ShowCharacter 逐片显影、
  落位闪光（HL 1→0）、最后一块落位后 Final 面板 3.5s 淡入 + HL 3s 曲线 + 1.5s 后开始的故障化后处理过渡
  （glitchMapBrightness 0→1、vignette radius .55→.35、bloom brightness 1→0），3.5s 后 `blocksRaycasts=true` 门才可点。

点门之后的弹窗与故障段暂时由 `hate_puzzle_legacy.py` 的旧流程接下（弹窗是运行时实例化的预制体，
不在 `level35` 里），其余拼图阶段不再使用旧手调渲染。

### 怎么玩

```bash
python hate_puzzle.py            # 开窗，直接拖
python hate_puzzle.py --selftest # 不开窗，把鼠标事件喂给状态机跑全流程
python hate_puzzle.py --preview frames --fps 12 --seconds 17   # 导帧（自动模拟拖拽+点门）
```

无边框置顶窗口，`Esc` 关闭拼图（会照常交接 `popup.py`）。任何地方按 `Ctrl+Alt+Q` 直接全局全退；六块残片拖到凹槽附近松手就吸附；放错自己弹回原位，没有惩罚。
拼满后 Final 面板淡入、门烧起来，3.5 秒后点门弹警告窗；「否」关窗接着留在拼图界面，「是」进故障段并交接主程序。
`--no-song` 可以只玩拼图不拉起 `popup.py`。

说明：`hate_truth/data/` 是 `level35` / 材质 / 贴图 / 音效的真值数据副本（约 68 MB），程序运行不依赖安装包目录。

## 文件

| 文件 | 作用 |
|---|---|
| `popup.py` | 主程序，播音乐、弹窗、换壁纸、整屏特效、曲终黑幕 |
| `tint.py` | 整屏染色层：按音符上色、按鼓点亮 |
| `spark.py` | 冲击波 + 火星 + 暗角层，按鼓点画环和粒子 |
| `fx.py` | 整屏扭曲层（备选，`FX_MODE="warp"`，要 numpy） |
| `hate_puzzle.py` | ハテ 拼图解锁入口：窗口 / 音效 / 预览 / 自测 |
| `hate_truth/` | 拼图阶段真值引擎：场景 GL 渲染、后处理链、玩法状态机与数据 |
| `hate_puzzle_legacy.py` | 旧版入口，仅暂时承接点门后的弹窗/故障段 |
| `extract_beats.py` | 从 `chart.json` 扒节奏点，生成 `beats.py` |
| `beats.py` | 节奏点列表（当前《ハテ》AT 谱面：1132 个时间点 + 音符类型；PUS 旧版备份在 `beats_pus.py`） |
| `hate_music.wav` | 《ハテ》游戏原版音频（4.1.0.1 安装包抽出，174.97 秒） |
| `hate_AT_chart.json` / `hate_AT_chart_rpe.json` | 《ハテ》AT 官方谱面原文件 / RPE 转换版 |
| `subtitles.txt` | 旁白字幕，`秒|正文`，可选 |
| `artwork/hate_illustration.png` | 当前运行时桌面壁纸（ハテ 曲绘，`assets/hate/曲绘.png` 拉满成 16:9 的 1920×1080 黑底图），打包进 exe |
| `artwork/pus_crystal_1920.png` | 旧 PUS 曲绘备份 |
| `.github/workflows/build.yml` | GitHub Actions 打包 exe |

## 直接用 exe

从 Release 下 `CardPopup.exe`，双击就会先进入《ハテ》拼图解锁流程；拼图确认并走完离场故障后，会自动接上《ハテ》卡点弹窗歌曲流程（同一个 exe 自带 `--song` 模式，不用另放源码）。

- `CardPopup.exe --song`：跳过拼图，直接只跑卡点弹窗歌曲。
- `CardPopup.exe --no-song`：只跑拼图，结束后不接歌曲。
- 音乐默认是打包进去的 `hate_music.wav`（《ハテ》原版音频）；想换歌改 `MUSIC`。
- 字幕是可选的，没有就纯按节奏点弹；放在 exe 同目录即可。
- 拼图的真值数据、shader、贴图、原版音效和 `beats.py` 都打进 exe 了，不用单独放。

## 跑源码

```bash
python popup.py
```

需要 `popup.py`、`beats.py`、`hate_music.wav`、`artwork/hate_illustration.png` 在同目录结构，字幕可选。

## 运行时会做什么

1. 先把桌面壁纸换成曲绘，全屏填充。
2. 从头播歌，按节奏点弹窗口。
3. 同时开一层全屏特效：整块屏幕跟着鼓点上色，重音从中心荡出一圈环、溅一堆火星。
4. 窗口越堆越多，系统扛不住就自动减。
5. 曲终先关掉特效层，再渐黑，2.5 秒压到纯黑，黑住了还原你原来的壁纸，停 1.2 秒，退出。

中途按 `Ctrl+C`（控制台要有焦点），或者在任意界面按全局热键 `Ctrl+Alt+Q`，壁纸都会还原、音乐立刻停、窗口和滤镜一起收掉。全局热键写在 `popup.py` 和 `hate_puzzle.py` 顶部的 `GLOBAL_QUIT_KEY`，改 `""` 可以关掉。不直接占用全局 `Ctrl+C`，免得把所有软件的复制键都抢了。

## 配置项

都在 `popup.py` 顶部，改完要重新打包。

| 配置 | 默认 | 说明 |
|---|---|---|
| `MUSIC` | `hate_music.wav` | 音乐路径，相对 exe 目录（PUS 旧曲 `audio.mp3` 还在） |
| `LOOP_MUSIC` | `False` | 播完要不要循环。开着有已知问题，见文末 |
| `USE_TOAST` | `True` | 通知类走真 Toast，要装 winsdk |
| `STYLE_MODE` | `"type"` | 图标跟音符类型走，还是全体轮换 |
| `SUBTITLE_FILE` | `subtitles.txt` | 字幕文件名 |
| `SKIP_INTRO` | `False` | 从头播；改成 `True` 跳到第一个点前 2 秒 |
| `MAX_WINDOWS` | `0` | `0` = 不设死上限，完全按运行速度调 |
| `START_WINDOWS` | `60` | 开场先开这么多个 |
| `QUIET` | `True` | 控制台一句不吭；调试改成 `False` |
| `FADE_SECS` | `2.5` | 曲终暗下来的时长 |
| `FADE_HOLD` | `1.2` | 黑屏停留多久 |
| `WALLPAPER` | `artwork/hate_illustration.png` | 运行时换的壁纸（ハテ 曲绘），`None` = 不碰桌面 |
| `DESKTOP_FX` | `True` | 整屏特效层开关 |
| `FX_MODE` | `"hate"` | `"hate"`《ハテ》谱面原版滤镜（默认）/`"full"` 染色+粒子/`"tint"` 只染色/`"spark"` 只粒子/`"warp"` 整屏扭曲 |
| `FX_FPS` | `60` | 特效目标帧率 |
| `FX_OVER_POPUPS` | `False` | 桌面滤镜层的层级：`False` 留在弹窗下面，只过滤桌面、弹窗保持清晰；`True` 连弹窗一起罩进滤镜 |
| `GLOBAL_QUIT_KEY` | `"Ctrl+Alt+Q"` | 全局退出热键，不挑焦点；`""` 关闭。拼图阶段的同名配置在 `hate_puzzle.py` 顶部 |
| `DIALOG_MODE` | `"win11"` | 弹窗样式：`"win11"` = 自绘 Win11 卡片（跟系统深浅色/强调色，`win11_dialog.py`）；`"native"` = 系统 MessageBoxW |

## 窗口数量怎么定

不设死上限，全靠跑起来的快慢自己找平衡。

主循环每 2 毫秒转一圈。某一圈被拖慢到 40 毫秒以上，就记一次卡；连着卡 10 次，判定系统扛不住，上限砍到 75%（最低 40），立刻随机关掉多余窗口。顺畅跑够 250 帧就加 5 个，一直往上加。

另外还有一道保险：查进程占用的 GDI / USER 对象，超过 7000 就不再往上加，反过来砍。否则句柄会先见底，新窗口弹不出来。

**关窗口是随机的**，从名单里随机挑一个发关闭消息；发之前会确认这个句柄还在、且确实属于本进程，避免打偏到别的软件窗口。

## 弹窗样式

正文是系统提示那种正式口吻，图标、按钮覆盖 Windows 常见形态。

| 音符类型 | 图标 |
|---|---|
| Tap | 错误（红叉） |
| Hold | 通知（问号 / Toast） |
| Flick | 信息（蓝 i） |
| Drag | 警告（黄三角） |

六种按钮轮换：确定、确定/取消、是/否、是/否/取消、重试/取消、中止/重试/忽略。

文案池按图标分组，随机抽。要改就动 `TEXTS`、`ICONS`、`BUTTONS`。

图标和按钮取的时候是“洗牌袋”：一轮之内不重复，顺序随机，也不会和上一条撞。

## 整屏特效

### 默认：《ハテ》谱面原版滤镜（`chart_fx.py`）

整套滤镜和关键帧都是从 4.1.0.1 安装包的 `HateLevelEffects` 资源里原样搬出来的，不是照视频手调：

- **关键帧**（`hate_truth/chart_timeline.py`，谱面自己的时间）：77.83s 暗角开始压暗；98.8s 背景黑幕 + 镜头畸变 + 红蓝分离启动；104.38s 第一波峰值（黑幕 80%、畸变拉满）；119.7 / 127.33 / 134.94 / 142.57 / 150.18 / 157.8s 每隔约 7.3 秒一次故障跳变；159.72s 对比度 1.3；165.43s 对比度 1.8、噪点拉到最亮；170.9s 暗角半径跳 -2、全屏收黑；174s 保持末帧。
- **渲染链路**（`hate_truth/chart_gl.py` + `assets/hate/chart/*.glsl`）：黑幕 → Glitch → RGBShift → VignettePlus → LensDistortion → 对比度（ESCContol），全部 GPU 上跑，逐 pass RGBA8 量化，和游戏里 ARGB32 临时 RT 一致。
- **怎么铺到桌面上**：全屏点击穿透透明覆盖窗 + GDI 抓屏（用 `WDA_EXCLUDEFROMCAPTURE` 把自己摘出去）→ OpenGL 跑完滤镜 → `UpdateLayeredWindow` 贴回屏幕。支持 Win10 2004 以上，需要 OpenGL 3.3。
- **只主屏、只过滤桌面**（不抓别的显示器）。它是垫在桌面和弹窗之间的桌面滤镜层，弹窗压在它上面保持清晰；把 `FX_OVER_POPUPS` 改成 `True` 才会连弹窗一起压进滤镜。
- 跑一帧的耗时决定帧率；机器吃力可以把 `FX_FPS` 降到 30，或者把 `FX_MODE` 改回 `"tint"`。

想看纯滤镜效果可以跑 `render_chart_filter_demo.py`：拿官方 AT 曲绘做底图、配 `hate_music.wav` 渲染完整 174 秒演示（底图不是游戏谱面原片，滤镜链是真值）。

### 染色 + 粒子（`full`）

这两层都不抓屏。

**染色层（`tint.py`）**：整屏一直淡淡染着当前音符的颜色（约 6%），重音冲到 40% 再回落。颜色：Tap 红、Hold 紫、Flick 蓝、Drag 琥珀、旁白白。

**粒子层（`spark.py`）**：在 960 宽的小画布上画东西，再放大铺满。

- 每一下鼓点从屏幕中心荡出一圈冲击波，边扩散边变细变淡。
- 同时溅十几颗火星，往外飞、带一点重力、1 秒内消失。
- 叠一张固定的暗角，四周压暗，中间亮，像舞台打灯。

画布是带透明通道的，只有环、火星和暗角的地方盖住桌面，其余透过去，所以你能一边看特效一边操作。

`FX_MODE` 可以切：`"full"` 染色+粒子、`"tint"` 只染色、`"spark"` 只粒子、`"warp"` 换回整屏扭曲。

## 整屏扭曲（备选 `warp`）

抓屏 + numpy 做几何扭曲；有 numpy 就能跑。

一层全屏纯色窗贴在最上面，点击穿透、不抢焦点：

- **底色**：一直淡淡染着当前音符的颜色，大概 6% 浓度，不影响看清东西。
- **重音**：同一颜色猛地冲到 40% 左右，再按时间常数自己退回去。
- **颜色**：Tap 红、Hold 紫、Flick 蓝、Drag 琥珀、字幕 白。

换颜色才重刷背景（一首歌也就几千次），平时每帧只调透明度，所以基本不占性能，也不吃分辨率。

**弹窗层**：默认 `FX_OVER_POPUPS=False`，桌面滤镜留在弹窗下面，弹窗保持清晰；改成 `True` 才会每两帧顶到最上层连弹窗一起染。

想换回整屏扭曲（抓屏那种，字和图标会真的变形），把 `FX_MODE` 改成 `"warp"`；打包时 `build.yml` 里加上 `--hidden-import fx`（要 `numpy`）。

## 字幕

`subtitles.txt` 里 `秒|正文`，一行一条，`\n` 会真的换行。

```
232.581|In the boundless expanse of the multiverse
235.134|the allure of travelling through parallel universes\nbeckons intrepid adventures
```

字幕不是替代节奏点，是插进去：字幕区间里暂停弹节奏点，只弹字幕，其余时间照弹。现在这份 11 句，落在 232.6 到 271.7 秒，中间让位了 114 个节奏点。

## 扒节奏

```bash
python extract_beats.py --chart chart.json --gap 0.01
```

| 参数 | 意思 |
|---|---|
| `--start` / `--end` | 扒哪一段，默认整首 |
| `--gap` | 两个点最小间隔，0.01 就是全量 |
| `--limit` | 最多要几个 |
| `--only-normal` | 只要 Tap |

## 关掉

- 单个：点弹窗按钮。
- 全部：全局热键 `Ctrl+Alt+Q`（拼图和弹窗阶段都管用，不挑焦点）；控制台有焦点时 `Ctrl+C` 也可以；任务管理器结束进程不还原壁纸。
- 曲终会自动收场，不用管。

## 调试

启动前把环境变量 `BEAT_DEBUG` 设成 `1`，每条弹窗会打印“#编号 晚 xx 毫秒”，能直接看有没有拖后。

```cmd
set BEAT_DEBUG=1
CardPopup.exe
```

## 已知问题

- `LOOP_MUSIC = True` 时第二圈只有音乐不弹窗：指针走完不会归零。默认关着，不影响。
- 曲终那个点如果时间正好压在歌尾，可能等不到。现在这份最后一个点在 170.92 秒，歌长 174.97 秒，够得着。
- 程序被任务管理器强杀时来不及还原壁纸，桌面会停在曲绘上，手动改回即可。
- 特效层只铺主屏，多显示器副屏没有。
- 全屏独占游戏会盖住特效层，看不见。
- 《ハテ》滤镜要 Win10 2004 以上（窗口排除抓屏 API）和 OpenGL 3.3；拿不到就自动不启用，不影响弹窗本体。
- 染色是整块纯色叠上去，画面整体偏那个色，不是局部上色。
- 粒子层的画布封在 960 宽，4K 屏也只是画得少一点、放大看，会有点糊。
- 特效跟弹窗抢 CPU 是可能的：粒子层自己一帧超过 1.2 倍帧时间、连续 20 帧，就自动降到 30 帧、再降到 20 帧，把 CPU 让回去。机器实在弱，直接把 `FX_MODE` 改成 `"tint"`。

## 依赖

Python 3，仅 Windows。需要 `pip install numpy pillow`；默认《ハテ》滤镜还要 `pip install moderngl`（自带 glcontext）；可选 `pip install winsdk`，装上通知类就是右下角真通知，不装退回问号弹窗。

谱面是 Phira / RPE 格式（`chart.json` + `audio.mp3`）。BPM 不是 60 的会自动换算成秒。
