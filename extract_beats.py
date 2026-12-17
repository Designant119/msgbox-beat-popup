# -*- coding: utf-8 -*-
"""
从 Phira / RPE 谱面（chart.json）里把音符时间和类型扒出来，生成 beats.py 给 popup.py 用。

音符类型（RPE 标准）：
    1 = Tap   点击
    2 = Hold  长按
    3 = Flick 滑动
    4 = Drag  拖拽

举例：
    python extract_beats.py --chart chart.json
    python extract_beats.py --chart chart.json --start 180 --end 210 --gap 0.3
    python extract_beats.py --chart chart.json --gap 1.0 --limit 120
"""

import argparse
import json
import os


def frac(x):
    """RPE 的时间是 [整数, 分子, 分母] 这种分数写法，转成秒。"""
    if isinstance(x, list):
        if len(x) >= 3 and x[2]:
            return float(x[0]) + float(x[1]) / float(x[2])
        return float(x[0]) if x else 0.0
    return float(x)


def load_notes(chart_path):
    with open(chart_path, encoding="utf-8") as f:
        data = json.load(f)
    notes = []
    for line in data.get("judgeLineList", []):
        for n in line.get("notes", []):
            notes.append(n)
    return notes, data


def extract(chart_path, start=0.0, end=None, gap=0.15, limit=None,
            drop_fake=True, only_normal=False):
    """返回 [(秒, 类型), ...]"""
    notes, data = load_notes(chart_path)

    bpm_list = data.get("BPMList", [])
    base_bpm = bpm_list[0].get("bpm", 60.0) if bpm_list else 60.0
    # RPE 里音符时间是"拍"，秒 = 拍 * 60 / BPM。本谱 BPM 是 60，拍数就是秒数。
    scale = 60.0 / base_bpm

    items = []
    for n in notes:
        if drop_fake and n.get("isFake"):
            continue
        ntype = int(n.get("type", 1))
        if only_normal and ntype != 1:
            continue
        t = frac(n["startTime"]) * scale
        if t < start:
            continue
        if end is not None and t > end:
            continue
        items.append((t, ntype))

    items.sort(key=lambda x: x[0])

    # 同一个瞬间可能好几个音符，按 gap 筛掉挤在一起的，只留第一个
    keep = []
    last = -1e9
    for t, ntype in items:
        if t - last >= gap:
            keep.append((round(t, 2), ntype))
            last = t
            if limit and len(keep) >= limit:
                break
    return keep


def main():
    p = argparse.ArgumentParser()
    p.add_argument("--chart", required=True, help="谱面 chart.json 路径")
    p.add_argument("--start", type=float, default=0.0, help="从第几秒开始")
    p.add_argument("--end", type=float, default=None, help="到第几秒结束")
    p.add_argument("--gap", type=float, default=0.15, help="两个弹窗最小间隔秒数")
    p.add_argument("--limit", type=int, default=None, help="最多取几个")
    p.add_argument("--only-normal", action="store_true", help="只要点击音符，不要长按")
    p.add_argument("--out", default="beats.py", help="输出文件名")
    args = p.parse_args()

    keep = extract(args.chart, args.start, args.end, args.gap, args.limit,
                   drop_fake=True, only_normal=args.only_normal)
    beats = [b for b, _ in keep]
    types = [t for _, t in keep]

    with open(args.out, "w", encoding="utf-8") as f:
        f.write("# -*- coding: utf-8 -*-\n")
        f.write("# 由 extract_beats.py 自动生成\n")
        f.write(f"# 来源: {os.path.basename(args.chart)}  区间 {args.start}~{'末尾' if args.end is None else str(args.end) + 's'}  "
                f"间隔 {args.gap}s\n")
        f.write("# 类型: 1=点击 2=长按 3=滑动 4=拖拽\n\n")

        def dump(name, seq):
            f.write(f"{name} = [\n")
            line = "    "
            for v in seq:
                piece = f"{v}, "
                if len(line) + len(piece) > 100:
                    f.write(line.rstrip() + "\n")
                    line = "    "
                line += piece
            if line.strip():
                f.write(line.rstrip() + "\n")
            f.write("]\n\n")

        dump("BEATS", beats)
        dump("TYPES", types)

    stats = {}
    for t in types:
        stats[t] = stats.get(t, 0) + 1
    name_map = {1: "点击", 2: "长按", 3: "滑动", 4: "拖拽"}
    detail = " / ".join(f"{name_map.get(k, k)} {v}" for k, v in sorted(stats.items()))

    print(f"取到 {len(beats)} 个节奏点，已写入 {args.out}")
    print(f"类型分布: {detail}")
    if beats:
        print(f"时间范围 {beats[0]}s ~ {beats[-1]}s")


if __name__ == "__main__":
    main()
