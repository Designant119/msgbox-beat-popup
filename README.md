# msgbox-beat-popup

Windows 原生 msgbox 背景音乐卡点弹窗。鼓点一响就弹一个系统弹窗，位置随机铺满屏幕，弹出来就一直留着，点“确定”才消失。

节奏点不用手动数，直接从一个谱面文件里扒。

## 文件

| 文件 | 作用 |
|---|---|
| `popup.py` | 主程序，负责播音乐和弹窗 |
| `extract_beats.py` | 从 `chart.json` 扒节奏点，生成 `beats.py` |
| `beats.py` | 节奏点列表，`popup.py` 直接读 |

## 用法

1. 把谱面 zip 解压，拿到 `chart.json` 和 `audio.mp3`，和这几个脚本放同一个目录。
2. 用谱面生成节奏点（默认就是最炸的 3:00 到 3:30 那一段）：

```bash
python extract_beats.py --chart chart.json --start 180 --end 210 --gap 0.3
```

3. 运行：

```bash
python popup.py
```

音乐走系统 MCI，mp3 直接能放，不需要转 wav。播放会自动跳到第一个节奏点前 2 秒，省得干等前奏。

## 换一段节奏

`extract_beats.py` 的参数：

| 参数 | 意思 |
|---|---|
| `--start` | 从第几秒开始扒 |
| `--end` | 到第几秒结束 |
| `--gap` | 两个弹窗最少隔几秒，太小会一坨挤在一起 |
| `--limit` | 最多要几个 |
| `--only-normal` | 只要点击音符，不要长按 |

几个现成的手感参考：

```bash
# 整首，一秒一个，341 个
python extract_beats.py --chart chart.json --gap 1.0

# 开头一分钟，0.5 秒一个，93 个
python extract_beats.py --chart chart.json --start 0 --end 60 --gap 0.5

# 最密的 30 秒，0.3 秒一个，85 个
python extract_beats.py --chart chart.json --start 180 --end 210 --gap 0.3
```

## 音符类型对应哪种弹窗

`extract_beats.py` 会把每个节奏点的音符类型一起存进 `beats.py` 的 `TYPES`，`popup.py` 根据类型切换弹窗长相：

| 类型 | 含义 | 弹窗 |
|---|---|---|
| 1 | 点击 Tap | 信息图标，确定按钮，写“咚！” |
| 2 | 长按 Hold | 警告图标，确定按钮，写“按住了” |
| 3 | 滑动 Flick | 问号图标，是 / 否按钮 |
| 4 | 拖拽 Drag | 错误图标，重试 / 取消按钮 |

要换长相就改 `popup.py` 里那张 `STYLES` 表，图标和按钮都是 Windows 内置的那几种，随便配。

## 关掉弹窗

- 单个：点每个弹窗的“确定”。
- 全部清干净：`Ctrl+C`，或者任务管理器结束 `python.exe`。

## 说明

- 弹窗是**原生**的，颜色、字体、按钮都是 Windows 定的，改不动。
- 位置能自己定：弹窗前装一个 `WH_CBT` 钩子，在窗口还没上屏时就把坐标改掉，所以不会先闪中间再跳过去。
- 每个弹窗跑在单独线程里，所以能排着一起弹，不会被第一个弹窗卡住。
- 卡点用 MCI 查到的播放位置，误差在几十毫秒，听不出来。
- 一首歌十几个到几十个就够炸了。上百个内存没问题，但窗口句柄会先顶到上限。

## 依赖

Python 3，纯标准库，不用装第三方包。仅支持 Windows。

谱面是 Phira / RPE 格式（`chart.json` + `audio.mp3`）。BPM 不是 60 的谱面，`extract_beats.py` 会自动换算成秒。
