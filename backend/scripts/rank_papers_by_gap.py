"""按「我们缺哪类改动」重新筛 134 篇论文。

12-14 的实证给了筛选标准（比"哪篇新"靠谱得多）：

  ✅ 值得参考的改动类型（实证有效）
     · 结构性：改变码空间怎么构造（通道化 = 九格 +15.5 点）
     · 特征质量/多特征融合（图像换 CNN = 图搜图 +12.8 点）
     · 量化策略 / 码长（直接决定 mAP 的上限）
     · 标签粒度 / 多标签建模（分离度诊断：瓶颈在"同类内不可分"）
     · 跨模态对齐的**机制**（图/流形/稀疏这类结构性对齐，不是换损失）

  ❌ 预期收益低的（12-12/12-13 实测：0 点甚至负）
     · 换损失函数 / 换监督形式（Z 矩阵 0 点、分类损失 −5 倍）
     · 弱配对数据的伪标签 / 子空间对齐

用法：python scripts/rank_papers_by_gap.py
"""
import json
import os
import re
from collections import defaultdict

ABS = r"C:\Users\zwz\Desktop\哈希检索\_abs2.json"

# 每类给出：命中关键词、我们这边的缺口说明
DIMS = {
    "特征融合/多特征": {
        "kw": ["multi-feature", "multi feature", "feature fusion", "feature ensemble",
               "local feature", "patch", "keypoint", "spatial", "descriptor",
               "multi-level", "hierarchical feature", "deep feature", "fine-grained feature"],
        "why": "图像换 CNN 拿到 +12.8 点 —— 特征质量的收益已被验证，这条路最稳",
    },
    "量化/码长/离散化": {
        "kw": ["quantization", "quantization error", "asymmetric", "relaxation",
               "continuous relaxation", "discrete", "bit-wise", "binary code",
               "iterative refinement", "sign function", "binarization", "rotation"],
        "why": "码是 sign() 硬量化的 —— 量化误差直接吃掉精度，是结构性改动",
    },
    "结构性/多分支/多视图": {
        "kw": ["two-step", "two-view", "two-branch", "multi-branch", "multi-view",
               "multi-stage", "ensemble", "multiple projection", "parallel",
               "shared and specific", "common and specific", "private"],
        "why": "通道化落地 = 九格 +15.5 点 —— 改结构比换损失有效得多",
    },
    "标签粒度/多标签建模": {
        "kw": ["multi-label", "label correlation", "hierarchical label", "attribute",
               "fine-grained", "semantic correlation", "label distribution",
               "class prototype", "label embedding", "label-aware"],
        "why": "诊断结论：码空间里几乎没有类别信息（gap_theme 仅 0.4~1.9 位），"
               "瓶颈在同类内不可分 —— 这类论文直接对着这个瓶颈",
    },
    "跨模态对齐机制（图/流形/稀疏）": {
        "kw": ["graph convolution", "graph neural", "manifold", "sparse coding",
               "subspace", "anchor graph", "low-rank", "nuclear norm",
               "correspondence", "alignment", "coupled", "cross-modal attention"],
        "why": "对齐机制是结构性的（不是损失函数）—— 属于已验证有效的那一类",
    },
    "增量/动态结构": {
        "kw": ["incremental", "online", "streaming", "dynamic", "continual",
               "lifelong", "evolving", "update"],
        "why": "改进三（旧码锚定）的直接参考；也让 MMPsy/微博 能接进来",
    },
    "效率/编码长度/压缩": {
        "kw": ["fast", "efficient", "lightweight", "compact", "scalable",
               "low-bit", "memory", "speed up", "real-time"],
        "why": "服务器部署与检索延迟（队长关心的占空间问题）",
    },
}


def main():
    with open(ABS, encoding="utf-8") as f:
        papers = json.load(f)
    papers = [p for p in papers if p.get("text")]
    print(f"  可用摘要 {len(papers)} 篇\n")

    scores = []
    by_dim = defaultdict(list)
    for p in papers:
        t = p["text"].lower()
        name = p["file"].split("/")[-1]
        d = p["file"].split("/")[0] if "/" in p["file"] else "根目录"
        hits = {}
        for dim, spec in DIMS.items():
            n = sum(1 for k in spec["kw"] if k in t)
            if n:
                hits[dim] = n
        if not hits:
            continue
        total = sum(hits.values())
        # 加权：命中越多维度越可能是"综合型"论文
        scores.append((total, len(hits), p, hits))
        for dim in hits:
            by_dim[dim].append((hits[dim], name, d))

    print("=" * 96)
    print("  按缺口维度分组：每类里命中最多的论文")
    print("=" * 96)
    for dim, spec in DIMS.items():
        lst = sorted(by_dim.get(dim, []), reverse=True)[:8]
        if not lst:
            continue
        print(f"\n【{dim}】  {len(by_dim[dim])} 篇命中")
        print(f"  我们的缺口：{spec['why']}")
        for n, name, d in lst:
            print(f"    {n:>2} 次  [{d}] {name[:78]}")
        print()

    scores.sort(reverse=True)
    print("=" * 96)
    print("  综合命中 TOP 20（最值得先读）")
    print("=" * 96)
    for total, ndim, p, hits in scores[:20]:
        name = p["file"].split("/")[-1]
        d = p["file"].split("/")[0] if "/" in p["file"] else "根目录"
        dims = ",".join(k.replace("跨模态对齐机制（图/流形/稀疏）", "对齐机制")
                        .replace("特征融合/多特征", "特征")
                        .replace("量化/码长/离散化", "量化")
                        .replace("结构性/多分支/多视图", "结构")
                        .replace("标签粒度/多标签建模", "标签")
                        .replace("增量/动态结构", "增量")
                        .replace("效率/编码长度/压缩", "效率")
                        for k in sorted(hits, key=lambda k: -hits[k])[:4])
        print(f"  {total:>3} 次 {ndim}维  [{d}] {name[:60]}")
        print(f"        {dims}")

    out = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
                       "data", "hashing", "paper_ranking.json")
    os.makedirs(os.path.dirname(out), exist_ok=True)
    with open(out, "w", encoding="utf-8") as f:
        json.dump([{"file": p["file"], "total": t, "dims": h}
                   for t, _, p, h in scores], f, ensure_ascii=False, indent=1)
    print(f"\n  → {out}")


if __name__ == "__main__":
    main()
