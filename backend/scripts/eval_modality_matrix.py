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
    # 历史口径（重排开 + 原始标签），输出与旧版一致
    python scripts/eval_modality_matrix.py --query-source corpus --sample 300

    # 四张表一次跑完：{重排开/关} × {原始标签/统一标签}
    python scripts/eval_modality_matrix.py --query-source corpus --sample 300 \
        --rerank both --relevance both --out data/hashing/eval_c300_matrix.json

两种重排口径：
    重排开（system）= 线上真实行为。文本查询会按情绪关键词把同主题记录提到最前，
                      音频/图像查询没有这一步 → 文字查询三格与媒体查询六格不可比。
    重排关（hash）  = 只看哈希召回的原始顺序，这才是「哈希检索精度」。

两种相关性判据：
    raw      = 两条记录的主题 Jaccard >= 0.5。三个数据集标签词表不相通，
               跨数据集记录永不相关（AVDD 记录没有文本 → 音搜文在定义上得 0）。
    unified  = 统一标签有交集（app/engines/hashing/theme_taxonomy.py），
               非情绪标签（性别、量表名）不参与。

表头「无相关可命中」= 该格里库里根本不存在相关记录的查询数，与算法无关。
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


async def collect(engine, queries, drop_self=False, theme_rerank=True):
    """对每条查询做一次检索，只收集候选（不去重评分），返回原始排序列表。

    cells[(查询模态, 结果模态)] -> [(own, q_themes, ranked_rids)]
    评分与相关性判据解耦，所以同一批候选可以用多种口径重复评分。
    """
    cells = {(qm, rm): []
             for qm in ("text", "audio", "image")
             for rm in ("text", "audio", "image")}
    skipped = 0

    async def ev(q, qmod):
        text = (q.get("text") or "").strip()
        path = q.get("media_path")
        kw = {"query": text, "modality": qmod, "top_k": CANDIDATES, "viewer": None,
              "theme_rerank": theme_rerank}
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
            cells[(qmod, rmod)].append((own, themes, ranked))
    return cells, skipped


def score(cells, record_tags, relevance="raw"):
    """按相关性口径给候选评分。relevance: raw=主题 Jaccard>=0.5 | unified=统一标签有交集。

    record_tags: record_id -> 原始主题列表（语料库里的值，两种口径都由它派生）。
    """
    from app.engines.hashing.theme_taxonomy import unified_overlap

    def rel_factory(themes):
        if relevance == "unified":
            return lambda rid: unified_overlap(themes, record_tags.get(rid))
        return lambda rid: _jaccard(themes, record_tags.get(rid)) >= JACCARD_MIN

    out = {}
    for key, items in cells.items():
        aps = []
        for own, themes, ranked in items:
            rel = rel_factory(themes)
            aps.append(_ap(ranked, lambda rid, own=own, rel=rel: rid != own and rel(rid), TOP_K))
        out[key] = aps
    return out


def unreachable(cells, record_tags, record_mods, relevance="raw"):
    """每个格子里「库里根本不存在相关记录」的查询数。

    相关性只由标签决定，所以有的查询在定义上就不可能命中 ——
    例如 AVDD 记录只有音频/图像，它去搜文本时没有任何文本记录与它同主题。
    这类查询会把该格的指标拉低，却与检索算法无关。
    """
    if relevance == "unified":
        from app.engines.hashing.theme_taxonomy import unify_themes
        sets = {rid: set(unify_themes(t)) for rid, t in record_tags.items()}
    index = {}
    for rid, mods in record_mods.items():
        for m in mods:
            index.setdefault(m, []).append(rid)
    out = {}
    for (qm, rm), items in cells.items():
        pool = index.get(rm, [])
        n = 0
        for own, themes, _ranked in items:
            if relevance == "unified":
                ut = set(unify_themes(themes))
                ok = any(ut & sets[r] for r in pool if r != own and r in sets)
            else:
                ok = any(_jaccard(themes, record_tags.get(r)) >= JACCARD_MIN
                         for r in pool if r != own)
            if not ok:
                n += 1
        out[(qm, rm)] = n
    return out


def summarize(aps):
    """AP 列表 -> 指标字典（沿用历史字段名 map@10 / group_mean）。"""
    labels = {("text", "text"): "文搜文", ("text", "audio"): "文搜音",
              ("text", "image"): "文搜图",
              ("audio", "text"): "音搜文", ("audio", "audio"): "音搜音",
              ("audio", "image"): "音搜图",
              ("image", "text"): "图搜文", ("image", "audio"): "图搜音",
              ("image", "image"): "图搜图"}
    result = {}
    for key, label in labels.items():
        vals = aps.get(key) or []
        m = round(sum(vals) / len(vals), 4) if vals else 0.0
        result[label] = {"map@10": m, "queries": len(vals)}

    def _mean(names):
        vs = [result[n]["map@10"] for n in names if result[n]["queries"]]
        return round(sum(vs) / len(vs), 4) if vs else 0.0

    result["group_mean"] = {
        "text_audio": _mean(["文搜文", "文搜音", "音搜文", "音搜音"]),
        "image_related": _mean(["文搜图", "音搜图", "图搜文", "图搜音", "图搜图"]),
        "all": _mean(list(labels.values())),
    }
    return result


def print_table(title, result, unreach=None):
    print(f"\n── {title} " + "─" * max(0, 60 - len(title) * 2))
    print(f"  {'格子':<8}{'mAP@10':>10}{'查询数':>8}{'无相关可命中':>14}")
    for label in ("文搜文", "文搜音", "文搜图", "音搜文", "音搜音", "音搜图",
                  "图搜文", "图搜音", "图搜图"):
        cell = result[label]
        extra = f"{unreach[label]:>14}" if unreach else ""
        print(f"  {label:<8}{cell['map@10']:>10.4f}{cell['queries']:>8}{extra}")
    g = result["group_mean"]
    print(f"  文-音四格均值 {g['text_audio']:.4f}　图像相关五格均值 "
          f"{g['image_related']:.4f}　九格均值 {g['all']:.4f}")


CELL_OF = {("text", "text"): "文搜文", ("text", "audio"): "文搜音",
           ("text", "image"): "文搜图", ("audio", "text"): "音搜文",
           ("audio", "audio"): "音搜音", ("audio", "image"): "音搜图",
           ("image", "text"): "图搜文", ("image", "audio"): "图搜音",
           ("image", "image"): "图搜图"}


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
    ap.add_argument("--rerank", default="on", choices=("on", "off", "both"),
                    help="on=文本查询的关键词主题重排开启（默认，历史口径）；"
                         "off=关闭重排，只看哈希召回；both=两种都跑并分别输出")
    ap.add_argument("--relevance", default="raw", choices=("raw", "unified", "both"),
                    help="raw=主题 Jaccard>=0.5（默认，历史口径）；"
                         "unified=统一标签有交集（跨数据集可相关，见 theme_taxonomy）；"
                         "both=两种都算")
    ap.add_argument("--holdout-only", action="store_true",
                    help="只用留出记录（见 app/engines/hashing/holdout.py）当查询，"
                         "需与 HASHING_HOLDOUT_RATIO>0 的重建配套使用，得到的是样本外指标")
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

    # 相关性只看语料库里的原始主题（两种口径都由它派生），不依赖引擎内存里的副本
    _conn = sqlite3.connect(CORPUS)
    record_tags = {r[0]: json.loads(r[1] or "[]") for r in
                    _conn.execute("select record_id, themes from records")}
    _conn.close()
    record_mods = {}
    for meta in engine.units.values():
        rid, mod = meta.get("record_id"), meta.get("modality")
        if rid and mod:
            record_mods.setdefault(rid, set()).add(mod)

    def _unreach(aps_cells, relevance):
        raw = unreachable(aps_cells, record_tags, record_mods, relevance)
        return {CELL_OF[k]: v for k, v in raw.items()}

    if args.holdout_only:
        # 先在全量里筛出留出记录，再按模态各抽 sample 条 —— 否则「先抽 300 再筛」
        # 每个模态只剩几十条查询，指标噪声很大。
        from app.engines.hashing.holdout import holdout_ratio, is_holdout
        import random as _random
        pool = load_corpus_queries(sample=0, seed=args.seed) if args.query_source == "corpus" \
            else load_queries()
        pool = [q for q in pool if is_holdout(q.get("record_id"), holdout_ratio())]
        if not pool:
            print("  没有留出记录可作查询：请先用 HASHING_HOLDOUT_RATIO>0 重建索引")
            return
        if args.sample:
            rng = _random.Random(args.seed)
            by_mod = {}
            for q in pool:
                by_mod.setdefault(q["modality"], []).append(q)
            pool = [q for m in sorted(by_mod)
                    for q in (rng.sample(by_mod[m], args.sample)
                              if len(by_mod[m]) > args.sample else by_mod[m])]
        queries = pool
        print(f"  ★ 只用留出记录当查询：{len(queries)} 条"
              f"（每模态上限 {args.sample or '全量'}）")

    rerank_modes = ["on", "off"] if args.rerank == "both" else [args.rerank]
    rel_modes = ["raw", "unified"] if args.relevance == "both" else [args.relevance]

    tables = {}
    for rm in rerank_modes:
        cells, skipped = asyncio.run(
            collect(engine, queries, drop_self=(args.query_source == "corpus"),
                    theme_rerank=(rm == "on")))
        print(f"\n[重排={'开' if rm == 'on' else '关'}] 检索完成，跳过 {skipped} 条（缺文本或媒体文件）")
        for rl in rel_modes:
            name = f"{'system' if rm == 'on' else 'hash'}_{rl}"
            tables[name] = {"result": summarize(score(cells, record_tags, rl)),
                            "unreachable": _unreach(cells, rl)}

    legacy = args.rerank == "on" and args.relevance == "raw"
    if legacy:
        # 历史口径：输出结构与旧版完全一致，便于和 eval_c300_*.json 逐格对比
        print_table("系统指标 · 原始标签（历史口径）", tables["system_raw"]["result"],
                    tables["system_raw"]["unreachable"])
        result = dict(tables["system_raw"]["result"])
    else:
        titles = {"system_raw": "系统指标（关键词重排开）· 原始标签",
                  "hash_raw": "纯哈希指标（关键词重排关）· 原始标签",
                  "system_unified": "系统指标（关键词重排开）· 统一标签",
                  "hash_unified": "纯哈希指标（关键词重排关）· 统一标签"}
        result = {"meta": {"query_source": args.query_source, "sample": args.sample,
                           "seed": args.seed, "rerank": rerank_modes,
                           "relevance": rel_modes, "jaccard_min": JACCARD_MIN,
                           "holdout_only": bool(args.holdout_only)}}
        for name, tb in tables.items():
            print_table(titles[name], tb["result"], tb["unreachable"])
            result[name] = {"result": tb["result"], "unreachable": tb["unreachable"]}

    dist, n = code_distance(engine)
    result["alignment"] = {"text_audio_hamming": dist, "records": n}
    print(f"\n同记录文本-语音码平均汉明距离 {dist} / 64 位（{n} 条记录）")
    print(f"索引：{len(engine.units)} 单元 / {len(engine.records)} 记录")

    if args.out:
        with open(args.out, "w", encoding="utf-8") as f:
            json.dump(result, f, ensure_ascii=False, indent=1)
        print(f"已写入 {args.out}")


if __name__ == "__main__":
    main()
