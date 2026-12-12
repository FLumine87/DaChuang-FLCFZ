"""给 refresh_audio_features 的 --center 加「采样 + 多进程」算均值。

背景
----
原实现第 1 遍是**单进程**逐条抽特征算均值，4646 条 × ~2 秒 = 2.6 小时，
会被超时掐断（实测跑到 2500/4646 就被 83 分钟超时杀掉）。

但**均值只需要捕捉特征空间的主方向**（共性方向），不需要全量精确：
采样 800 条（4 进程约 4~6 分钟）得到的均值，与全量均值方向几乎一致 ——
判别间隔的提升来自「减掉主方向」，不是来自均值的精确值。

用法：
    python scripts/refresh_audio_features.py --backend emotion2vec \\
        --workers 4 --center --center-sample 800
"""
import io
import os

BK = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
P = os.path.join(BK, "scripts", "refresh_audio_features.py")
t = io.open(P, encoding="utf-8", newline="").read()
nl = "\r\n" if "\r\n" in t else "\n"
t = t.replace("\r\n", "\n")

if "--center-sample" not in t:
    old = """    ap.add_argument("--center", action="store_true",
                    help="去共性：先算语料级均值存到 models/audio_feature_center.npy，"
                         "再刷新特征（查询时减同一均值）")"""
    new = """    ap.add_argument("--center", action="store_true",
                    help="去共性：先算语料级均值存到 models/audio_feature_center.npy，"
                         "再刷新特征（查询时减同一均值）")
    ap.add_argument("--center-sample", type=int, default=800,
                    help="算均值时采样多少条（均值只需捕捉主方向，800 条足够；"
                         "0 = 全量，但单进程会跑数小时）")"""
    assert old in t, "arg anchor"
    t = t.replace(old, new, 1)

    # 第 1 遍改为「采样 + 多进程」
    old2 = """        rows_c = cur.execute(
            "select media_path from units where modality='audio' "
            "and media_path is not null and media_path != ''").fetchall()
        print(f"  第 1 遍：算全局均值（{len(rows_c)} 条）…")
        acc, n_ok = None, 0
        for (mp,) in rows_c:
            if not os.path.exists(mp):
                continue
            v = enc.feature(mp)
            if v is None:
                continue
            a = np.asarray(v, dtype=np.float64)
            acc = a.copy() if acc is None else acc + a
            n_ok += 1
            if n_ok % 500 == 0:
                print(f"    {n_ok}/{len(rows_c)}", flush=True)
        if not n_ok:
            print("  ✗ 没能算出均值")
            return 1"""
    new2 = """        rows_c = cur.execute(
            "select media_path from units where modality='audio' "
            "and media_path is not null and media_path != ''").fetchall()
        paths = [r[0] for r in rows_c]
        import random as _random
        if args.center_sample and args.center_sample < len(paths):
            paths = _random.Random(args.seed).sample(paths, args.center_sample)
        print(f"  第 1 遍：算全局均值（采样 {len(paths)} / {len(rows_c)} 条，"
              f"{args.workers} 进程）…")
        acc, n_ok = None, 0
        with Pool(args.workers, initializer=_init_worker,
                  initargs=(args.backend,)) as pool:
            for vec in pool.imap(_feat_only, [(p,) for p in paths], chunksize=4):
                if vec is None:
                    continue
                a = np.asarray(vec, dtype=np.float64)
                acc = a.copy() if acc is None else acc + a
                n_ok += 1
                if n_ok % 200 == 0:
                    print(f"    {n_ok}/{len(paths)}", flush=True)
        if not n_ok:
            print("  ✗ 没能算出均值")
            return 1"""
    assert old2 in t, "pass1 anchor"
    t = t.replace(old2, new2, 1)

    # 需要 seed 参数
    old3 = """    ap.add_argument("--workers", type=int, default=8)"""
    new3 = """    ap.add_argument("--workers", type=int, default=8)
    ap.add_argument("--seed", type=int, default=42)"""
    assert old3 in t, "workers anchor"
    t = t.replace(old3, new3, 1)

    # 模块级：只返回特征的 worker
    old4 = """def _work(item):"""
    new4 = """def _feat_only(item):
    \"\"\"只抽特征、不管路径是否存在（算均值用）。\"\"\"
    path = item[0]
    if not os.path.exists(path):
        return None
    try:
        if _BACKEND == "emotion2vec":
            return _ENC.feature(path) if _ENC else None
        return _ENC.audio_feature(path)
    except Exception:
        return None


def _work(item):"""
    assert old4 in t, "work anchor"
    t = t.replace(old4, new4, 1)

    io.open(P, "w", encoding="utf-8", newline="").write(t.replace("\n", nl))
    print("  ✓ refresh_audio_features 已支持 --center-sample（采样+多进程算均值）")
else:
    print("  · 已有 --center-sample")
