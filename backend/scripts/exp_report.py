"""打印 exp_harness.sh 各实验的对比表（纯哈希 · 原始标签，以及可用的系统口径）。

用法: python scripts/exp_report.py name1 name2 ...
"""
import json
import os
import sys

HERE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
ROOT = os.path.join(HERE, "data", "hashing_exp")
LABELS = ["文搜文", "文搜音", "文搜图", "音搜文", "音搜音", "音搜图",
          "图搜文", "图搜音", "图搜图"]


def load(name, key):
    p = os.path.join(ROOT, name, "eval.json")
    if not os.path.exists(p):
        return None
    d = json.load(open(p, encoding="utf-8"))
    tb = d.get(key)
    if tb is None and key == "system_raw" and "文搜文" in d:
        tb = {"result": d}
    return (tb or {}).get("result")


def table(names, key, title):
    data = {n: load(n, key) for n in names}
    data = {n: r for n, r in data.items() if r}
    if not data:
        return
    print(f"\n{title:<10}" + "".join(f"{n[:11]:>12}" for n in data))
    for l in LABELS:
        print(f"{l:<8}" + "".join(f"{data[n][l]['map@10']:>12.4f}" for n in data))
    for k, nm in (("text_audio", "文-音四格"), ("image_related", "图像五格"), ("all", "九格均值")):
        print(f"{nm:<8}" + "".join(f"{data[n]['group_mean'][k]:>12.4f}" for n in data))


if __name__ == "__main__":
    names = sys.argv[1:]
    table(names, "hash_raw", "纯哈希")
    table(names, "system_raw", "系统口径")
