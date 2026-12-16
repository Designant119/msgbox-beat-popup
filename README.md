# msgbox-beat-popup

Windows 原生 MessageBox 卡点弹窗。一首歌放多久，屏幕就炸多久：鼓点一响弹一个系统弹窗，位置随机铺开，一直留着，点“确定”才走。

节奏点直接从谱面文件扒，不用手数。整首歌 3263 个窗口，平均每秒 7.8 个，最密的地方一秒二十多个。

## ハテ 拼图解锁（`hate_puzzle.py`）

把 Ch.9 Phase 2 的拼图彩蛋搬成一个独立窗口程序，流程照游戏原版走。
画布按 1280×720 建，所有坐标、尺寸、锚点直接取自 `level35` 里 `Gate` / `_Targets` / `Pieces` / `PopupCanvas` 的 RectTransform 值（Unity 1920×1080 乘 2/3）：

1. 六块残片散在四周，孤零零一块门框立在中间，点残片响 `SelectPieceSE`
2. 拖到自己的凹槽附近松手，吸附，响 `PlacePieceSE`，角色按 `C1..C6` 的遮罩一点点浮现
   （这六张是 Alpha8，叠起来正好是角色剪影，不是按碎片形状切的）
3. 放错不罚，残片自己滑回原位，不弹任何提示、不出声（吸附半径 40，取自 prefab 里
   `Chapter9PuzzlePiece` 的字段，比"看着差不多"要紧得多）
4. 最后一块落位响 `PlaceLastPieceSE`，门框亮度拉满并开始脉动
5. 点门才弹窗（原版 `Gate` 上的按钮绑 `ShowPopup`，不是自动弹），响 `ShowPopupSE`。
   `PopupShow` 这个 clip 里挂了个 2.5 秒的动画事件 `EnableBlockRaycasts`，
   所以窗口是慢慢浮上来的，前 2.5 秒按钮点不动；关窗是 0.25 秒淡出
6. 窗里标题「警告」，正文「迈出这一步，就再也不能反悔了。」「要继续吗？」，
   按钮左「否」右「是」，底部另挂 `Warnings` 三条：内容警告 / 可能令人不适的图像·声音 /
   点「是」后可以选择放置 3 分钟跳过，或不影响后续流程
7. 点「是」走 `ConfirmNextStage`：故障音 + RGB 错位 + 粒子，糊出故障字和整屏曲绘，之后环境音循环
8. 点「否」走 `ClosePopup`：窗关掉，人留在拼图界面，门还能再点，程序不退出

### 怎么玩

**拼完直接进歌**：`python hate_puzzle.py`。拼图那块走完（吸齐六块 → 点门 → 「是」→
3.4 秒故障音）窗口自己关掉，接着把 `popup.py` 拉起来，歌从头放。想只玩拼图不进歌，加
`--no-song`。


```
python hate_puzzle.py            # 开窗，直接拖
python hate_puzzle.py --selftest # 不开窗，把鼠标事件喂给状态机，跑一遍全流程
```

无边框置顶窗口，`Esc` 退出。六块残片从画外拖进门里，松手离槽够近就吸附，不够近自己滑回去；
拼满门才亮，点门弹警告窗，「否」关窗接着拼，「是」进故障段。

### 这几条是怎么验出来的

用 [REA](https://github.com/morluto/rea)（`rea inspect-il2cpp-metadata`）把
`global-metadata.dat` 加 `libil2cpp.so` 链起来，8.8 万个方法里 74921 个拿到了代码地址，
拼图那三个类的方法全有名字有地址；再用场景里 `Button` 的 UnityEvent 反查绑定：

- `Gate` → `Chapter9PuzzlePopupControl.ShowPopup`（所以是点门才弹）
- `Yes` → `Chapter9PuzzleControl.ConfirmNextStage`
- `No` → `Chapter9PuzzlePopupControl.ClosePopup`，它最后只调 `CanvasGroup.set_blocksRaycasts(false)`
- `Chapter9PuzzlePiece.TryEndDrag` 里，距离超了吸附半径就直接把位置写回托盘原位，没有任何音效和提示

文案、按钮文字、六个音效、弹窗底板、按钮底板、按钮描边、拼图遮罩、剪影、故障字、曲绘，
全部是游戏里的原件，一个字没编。

```bash
python hate_puzzle.py                    # Windows：真窗，可以真拖
python hate_puzzle.py --preview frames   # 任何系统：整段流程渲成帧，配 ffmpeg 就能出视频
```

`--preview` 不用 Windows，也不弹窗，只出图，方便先看效果。


## 文件

| 文件 | 作用 |
|---|---|
| `popup.py` | 主程序，播音乐、弹窗、换壁纸、整屏特效、曲终黑幕 |
| `tint.py` | 整屏染色层：按音符上色、按鼓点亮 |
| `spark.py` | 冲击波 + 火星 + 暗角层，按鼓点画环和粒子 |
| `fx.py` | 整屏扭曲层（备选，`FX_MODE="warp"`，要 numpy） |
| `hate_puzzle.py` | ハテ 拼图解锁弹窗，流程照游戏原版复刻 |
| `extract_beats.py` | 从 `chart.json` 扒节奏点，生成 `beats.py` |
| `beats.py` | 节奏点列表（3366 个时间点 + 每个点的音符类型） |
| `subtitles.txt` | 旁白字幕，`秒|正文`，可选 |
| `artwork/pus_crystal_1920.png` | 运行时用的桌面壁纸，打包进 exe |
| `.github/workflows/build.yml` | GitHub Actions 打包 exe |

## 直接用 exe

从 Release 下 `CardPopup.exe`，和 `subtitles.txt`、你的 mp3 放同一个文件夹，双击。

- 音乐最好命名成 `audio.mp3`；叫别的也行，程序会在同目录抓第一个 mp3。
- 字幕是可选的，没有就纯按节奏点弹。
- `beats.py` 已经打进 exe 了，不用单独放。

## 跑源码

```bash
python popup.py
```

需要 `popup.py`、`beats.py`、`audio.mp3` 在同一目录，字幕可选。

## 运行时会做什么

1. 先把桌面壁纸换成曲绘，全屏填充。
2. 从头播歌，按节奏点弹窗口。
3. 同时开一层全屏特效：整块屏幕跟着鼓点上色，重音从中心荡出一圈环、溅一堆火星。
4. 窗口越堆越多，系统扛不住就自动减。
5. 曲终先关掉特效层，再渐黑，2.5 秒压到纯黑，黑住了还原你原来的壁纸，停 1.2 秒，退出。

中途按 `Ctrl+C`，壁纸也会还原。

## 配置项

都在 `popup.py` 顶部，改完要重新打包。

| 配置 | 默认 | 说明 |
|---|---|---|
| `MUSIC` | `audio.mp3` | 音乐路径，相对 exe 目录 |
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
| `WALLPAPER` | `artwork/pus_crystal_1920.png` | 运行时换的壁纸，`None` = 不碰桌面 |
| `DESKTOP_FX` | `True` | 整屏特效层开关 |
| `FX_MODE` | `"full"` | `"full"` 染色+粒子（默认）/`"tint"` 只染色/`"spark"` 只粒子/`"warp"` 整屏扭曲 |
| `FX_FPS` | `60` | 特效目标帧率 |
| `FX_OVER_POPUPS` | `True` | 连弹窗一起染色；改 `False` 弹窗就清楚好点 |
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

分两层，都不抓屏。

**染色层（`tint.py`）**：整屏一直淡淡染着当前音符的颜色（约 6%），重音冲到 40% 再回落。颜色：Tap 红、Hold 紫、Flick 蓝、Drag 琥珀、旁白白。

**粒子层（`spark.py`）**：在 960 宽的小画布上画东西，再放大铺满。

- 每一下鼓点从屏幕中心荡出一圈冲击波，边扩散边变细变淡。
- 同时溅十几颗火星，往外飞、带一点重力、1 秒内消失。
- 叠一张固定的暗角，四周压暗，中间亮，像舞台打灯。

画布是带透明通道的，只有环、火星和暗角的地方盖住桌面，其余透过去，所以你能一边看特效一边操作。

`FX_MODE` 可以切：`"full"` 染色+粒子、`"tint"` 只染色、`"spark"` 只粒子、`"warp"` 换回整屏扭曲。

## 整屏扭曲（备选）

整屏跟着音符变色，不抓屏、不搬像素，开销可以忽略。

一层全屏纯色窗贴在最上面，点击穿透、不抢焦点：

- **底色**：一直淡淡染着当前音符的颜色，大概 6% 浓度，不影响看清东西。
- **重音**：同一颜色猛地冲到 40% 左右，再按时间常数自己退回去。
- **颜色**：Tap 红、Hold 紫、Flick 蓝、Drag 琥珀、字幕 白。

换颜色才重刷背景（一首歌也就几千次），平时每帧只调透明度，所以基本不占性能，也不吃分辨率。

**弹窗也一起染**：这层每两帧顶到最上层，新弹的原生 msgbox 也会被染上去。想留一版清楚的弹窗就把 `FX_OVER_POPUPS` 改成 `False`。

想换回整屏扭曲（抓屏那种，字和图标会真的变形），把 `FX_MODE` 改成 `"warp"`，另外得 `pip install numpy`，并且把 `build.yml` 里的 `--hidden-import tint` / `--hidden-import spark` 换成 `--hidden-import fx`。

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
- 全部：`Ctrl+C`，或者任务管理器结束进程。
- 曲终会自动收场，不用管。

## 调试

启动前把环境变量 `BEAT_DEBUG` 设成 `1`，每条弹窗会打印“#编号 晚 xx 毫秒”，能直接看有没有拖后。

```cmd
set BEAT_DEBUG=1
CardPopup.exe
```

## 已知问题

- `LOOP_MUSIC = True` 时第二圈只有音乐不弹窗：指针走完不会归零。默认关着，不影响。
- 曲终那个点如果时间正好压在歌尾，可能等不到。现在这份最后一个点在 417.24 秒，歌长 429 秒，够得着。
- 程序被任务管理器强杀时来不及还原壁纸，桌面会停在曲绘上，手动改回即可。
- 特效层只铺主屏，多显示器副屏没有。
- 全屏独占游戏会盖住特效层，看不见。
- 染色是整块纯色叠上去，画面整体偏那个色，不是局部上色。
- 粒子层的画布封在 960 宽，4K 屏也只是画得少一点、放大看，会有点糊。
- 特效跟弹窗抢 CPU 是可能的：粒子层自己一帧超过 1.2 倍帧时间、连续 20 帧，就自动降到 30 帧、再降到 20 帧，把 CPU 让回去。机器实在弱，直接把 `FX_MODE` 改成 `"tint"`。

## 依赖

Python 3，仅 Windows。需要 `pip install numpy`（粒子层用），可选 `pip install winsdk`，装上通知类就是右下角真通知，不装退回问号弹窗。

谱面是 Phira / RPE 格式（`chart.json` + `audio.mp3`）。BPM 不是 60 的会自动换算成秒。
