# msgbox-beat-popup

Windows 原生 MessageBox 卡点弹窗。一首歌放多久，屏幕就炸多久：鼓点一响弹一个系统弹窗，位置随机铺开，一直留着，点“确定”才走。

节奏点直接从谱面文件扒，不用手数。整首歌 3263 个窗口，平均每秒 7.8 个，最密的地方一秒二十多个。

## 文件

| 文件 | 作用 |
|---|---|
| `popup.py` | 主程序，播音乐、弹窗、换壁纸、曲终黑幕 |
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
3. 窗口越堆越多，系统扛不住就自动减。
4. 曲终渐黑，2.5 秒压到纯黑，黑住了再还原你原来的壁纸，停 1.2 秒，程序退出。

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

## 依赖

Python 3，仅 Windows。可选 `pip install winsdk`，装上通知类就是右下角真通知，不装退回问号弹窗。

谱面是 Phira / RPE 格式（`chart.json` + `audio.mp3`）。BPM 不是 60 的会自动换算成秒。
