"""单模态 / 跨模态检索的矩阵评测。

现有 eval_dynamic 只给混合检索的 mAP，看不出"文搜文"和"文搜音"各自水平。
这里用 queries 表（280 条人工查询）按「查询模态 × 结果模态」拆成四个格子：

             结果文本    结果语音
    文本查询   文搜文      文搜音
    语音查询   音搜文      音搜音

相关性判据与 eval_dynamic 一致：两条记录的主题集合 Jaccard >= 0.5 视为相关，
排除查询自身。同时统计同记录「文本码 vs 语音码」的平均汉明距离，作为共享码
空间对齐紧密度的直接指标（越小说明对齐越紧）。

用法：
    python scripts/eval_modality_matrix.py
    python scripts/eval_modality_matrix.py --out data/hashing/eval_matrix.json
"""
import argparse
import asyncio
import json
import os
import random
import sqlite3
import sys

BACKEND = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, BACKEND)

CORPUS = os.path.join(BACKEND, "data", "hashing", "real_corpus.db")
TOP_K = 10
CANDIDATES = 30          # 先取大候选，再按结果模态过滤后取前 K
JACCARD_MIN = 0.5


def _jaccard(a, b):
    a, b = set(a or []), set(b or [])
    union = a | b
    return len(a & b) / len(union) if union else 0.0


def _ap(ranked, rel, k):
    """ranked: 记录级、已去重、已按分数排序；rel(rid) -> bool"""
    hits = 0
    total = 0
    for i, rid in enumerate(ranked[:k], 1):
        if rel(rid):
            hits += 1
            total += hits / i
    n_rel = sum(1 for rid in ranked if rel(rid))
    return total / min(n_rel, k) if n_rel else 0.0


def load_queries():
    conn = sqlite3.connect(CORPUS)
    conn.row_factory = sqlite3.Row
    rows = [dict(r) for r in conn.execute(
        "SELECT query_id, record_id, text, themes, modality, media_path FROM queries")]
    conn.close()
    return rows


def load_corpus_queries(sample=0, seed=42):
    """用语料里的记录当查询（每条记录用自己那个模态的真实输入）。

    sample=0 表示全量；否则按数据集分层抽样（保证各数据集都被覆盖）。
    """
    conn = sqlite3.connect(CORPUS)
    conn.row_factory = sqlite3.Row
    themes = {}
    for r in conn.execute("select record_id, themes from records"):
        themes[r["record_id"]] = json.loads(r["themes"] or "[]")
    # 单元侧的 content / media_path
    text_of, media_of = {}, {}
    for r in conn.execute(
            "select record_id, modality, content, media_path from units"):
        rid, mod = r["record_id"], r["modality"]
        if mod == "text" and r["content"]:
            text_of.setdefault(rid, r["content"])
        elif mod in ("audio", "image") and r["media_path"]:
            media_of.setdefault((rid, mod), r["media_path"])
    conn.close()

    # 分组：模态 → [(record_id, text, media_path)]
    buckets = {"text": [], "audio": [], "image": []}
    for rid, th in themes.items():
        if not th:
            continue
        if rid in text_of:
            buckets["text"].append((rid, text_of[rid], None))
        for mod in ("audio", "image"):
            p = media_of.get((rid, mod))
            if p and os.path.exists(p):
                buckets[mod].append((rid, None, p))

    rng = random.Random(seed)
    out = []
    for mod, rows in buckets.items():
        if sample and len(rows) > sample:
            rows = rng.sample(rows, sample)
        for i, (rid, txt, mp) in enumerate(rows):
            out.append({
                "query_id": f"corpus-{mod}-{i}",
                "record_id": rid,
                "text": txt or "",
                "themes": themes[rid],
                "modality": mod,
                "media_path": mp,
            })
    return out


def code_distance(engine):
    """同记录文本码与语音码的平均汉明距离。"""
    by_rec = {}
    for meta in engine.units.values():
        rid = meta.get("record_id")
        mod = meta.get("modality")
        code = meta.get("code")
        if rid and code and mod in ("text", "audio"):
            by_rec.setdefault(rid, {})[mod] = list(code)
    dists = []
    for views in by_rec.values():
        t, a = views.get("text"), views.get("audio")
        if t and a and len(t) == len(a):
            dists.append(sum(1 for x, y in zip(t, a) if x != y))
    return round(sum(dists) / len(dists), 2) if dists else None, len(dists)


async def run(engine, queries, drop_self=False):
    # 九个格子：查询模态 × 结果模态。
    # 原版只有 text/audio 四格，图像查询（queries 表里有 93 条 image 查询）
    # 被 `if not text: return None` 直接跳过 —— 图像侧的效果从未被评测过，
    # 导致「图像特征换 CNN」「图像是否参与配对」这类改动无法验证。
    cells = {(qm, rm): []
             for qm in ("text", "audio", "image")
             for rm in ("text", "audio", "image")}
    skipped = 0

    async def ev(q, qmod):
        text = (q.get("text") or "").strip()
        path = q.get("media_path")
        kw = {"query": text, "modality": qmod, "top_k": CANDIDATES, "viewer": None}
        if qmod in ("audio", "image"):
            # 媒体查询必须给 media_path，且文件得在
            if not path or not os.path.exists(path):
                return None
            kw["media_path"] = path
        elif not text:
            return None
        hits, _info = await engine.search_with_info(**kw)
        own = q.get("record_id")
        themes = q.get("themes") or []
        if isinstance(themes, str):
            try:
                themes = json.loads(themes)
            except Exception:
                themes = []
        return hits, own, themes

    for q in queries:
        qmod = q.get("modality")
        if qmod not in ("text", "audio", "image"):
            continue
        res = await ev(q, qmod)
        if res is None:
            skipped += 1
            continue
        hits, own, themes = res

        def rel(rid, own=own, themes=themes):
            if rid == own:
                return False
            other = engine.records.get(rid) or {}
            return _jaccard(themes, other.get("tags")) >= JACCARD_MIN

        # 按结果模态过滤，记录级去重（保留最高分）
        for rmod in ("text", "audio", "image"):
            seen, ranked = set(), []
            for h in hits:
                if h.get("modality") != rmod:
                    continue
                rid = h.get("record_id") or h.get("id")
                if rid in seen:
                    continue
                # ★ corpus 模式下查询记录自身就在库里：它不算命中，却仍会占着
                #   top-K 的坑位 → 指标被高估。这里直接把它从候选里剔除。
                if drop_self and rid == own:
                    continue
                seen.add(rid)
                ranked.append(rid)
            cells[(qmod, rmod)].append(_ap(ranked, rel, TOP_K))
    return cells, skipped


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", default="")
    ap.add_argument("--exclude-dataset", default="",
                    help="检索时排除该数据集的单元（训练不变）。用于验证"
                         "新通道是否只进不出：排除后九格若回到基线，"
                         "说明问题在查询侧覆盖而非对齐本身")
    ap.add_argument("--query-source", default="table",
                    choices=("table", "corpus"),
                    help="table=用 queries 表的 280 条人工查询（默认，"
                         "口径与历史评测一致）；corpus=用语料记录当查询")
    ap.add_argument("--sample", type=int, default=0,
                    help="corpus 模式下每个模态取多少条查询（0=全量）")
    ap.add_argument("--seed", type=int, default=42,
                    help="随机种子（0=不固定）。训练侧有 random.sample 抽样，"
                         "不固定种子时同一份语料重建会有约 ±2 个百分点的波动，"
                         "做 A/B 对比时必须固定。")
    args = ap.parse_args()

    # ★ PYTHONHASHSEED 必须在**进程启动前**由环境变量给定，进程内再设无效
    #   （hash 随机化在解释器初始化时就已定下）。
    #   不固定它 → 每次进程的 set/dict 迭代顺序不同 → 训练与索引路径不同
    #   → 同一份语料同一个 random seed 仍会得到不同结果（实测九格差 6 个点）。
    #   这里检测到未固定就用带该环境变量的命令重启自己。
    if args.seed and os.environ.get("PYTHONHASHSEED") != str(args.seed):
        os.environ["PYTHONHASHSEED"] = str(args.seed)
        os.execv(sys.executable, [sys.executable] + sys.argv)

    if args.seed:
        import random
        random.seed(args.seed)

    from app.engines import get_hashing_engine
    engine = get_hashing_engine()
    engine._do_initialize()
    if args.exclude_dataset:
        # 只从检索侧移除，投影矩阵仍是训练时那份
        targets = {uid for uid, meta in engine.units.items()
                   if (meta.get("dataset") or "") == args.exclude_dataset}
        for uid in targets:
            try:
                engine.index.remove(uid)
            except Exception:
                pass
            engine.units.pop(uid, None)
        print(f"已从检索侧排除 {args.exclude_dataset} 的 {len(targets)} 个单元")

    if args.query_source == "corpus":
        queries = load_corpus_queries(sample=args.sample, seed=args.seed)
        print(f"  ★ 用语料记录当查询：{len(queries)} 条"
              f"（每模态上限 {args.sample or '全量'}）")
    else:
        queries = load_queries()
    print(f"查询 {len(queries)} 条（文 {sum(1 for q in queries if q['modality']=='text')} / "
          f"音 {sum(1 for q in queries if q['modality']=='audio')} / "
          f"图 {sum(1 for q in queries if q['modality']=='image')}）")

    cells, skipped = asyncio.run(
        run(engine, queries, drop_self=(args.query_source == "corpus")))
    print(f"跳过 {skipped} 条（缺文本或媒体文件）\n")

    labels = {("text", "text"): "文搜文", ("text", "audio"): "文搜音",
              ("text", "image"): "文搜图",
              ("audio", "text"): "音搜文", ("audio", "audio"): "音搜音",
              ("audio", "image"): "音搜图",
              ("image", "text"): "图搜文", ("image", "audio"): "图搜音",
              ("image", "image"): "图搜图"}
    print(f"{'格子':<8}{'mAP@10':>10}{'查询数':>8}")
    result = {}
    for key, label in labels.items():
        aps = cells[key]
        m = round(sum(aps) / len(aps), 4) if aps else 0.0
        result[label] = {"map@10": m, "queries": len(aps)}
        print(f"{label:<8}{m:>10.4f}{len(aps):>8}")

    # 分组均值：文-音 / 图像相关 / 全体
    def _mean(names):
        vs = [result[n]["map@10"] for n in names if result[n]["queries"]]
        return round(sum(vs) / len(vs), 4) if vs else 0.0

    ta = _mean(["文搜文", "文搜音", "音搜文", "音搜音"])
    im = _mean(["文搜图", "音搜图", "图搜文", "图搜音", "图搜图"])
    allm = _mean(list(labels.values()))
    result["group_mean"] = {"text_audio": ta, "image_related": im, "all": allm}
    print(f"\n文-音四格均值 {ta:.4f}　图像相关五格均值 {im:.4f}　九格均值 {allm:.4f}")

    dist, n = code_distance(engine)
    result["alignment"] = {"text_audio_hamming": dist, "records": n}
    print(f"同记录文本-语音码平均汉明距离 {dist} / 64 位（{n} 条记录）")
    print(f"索引：{len(engine.units)} 单元 / {len(engine.records)} 记录")

    if args.out:
        with open(args.out, "w", encoding="utf-8") as f:
            json.dump(result, f, ensure_ascii=False, indent=1)
        print(f"已写入 {args.out}")


if __name__ == "__main__":
    main()
