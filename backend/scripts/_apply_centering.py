"""给 speech_encoder 与 refresh_audio_features 加「去共性（中心化）」支持。

背景
----
12-12 实测：emotion2vec 的 768 维特征，其最大主轴占了 Gram 总能量的 60%
（有效秩仅 3.8/70）→ 这个「语音共性方向」独霸共享码空间，把文本/图像的
结构挤掉，九格从 0.4043 掉到 0.3424。

减去语料级全局均值即「去掉共性、保留特有」——正是 OSCMFH 那篇论文
「共享表示 + 模态特有表示」的核心思想，只是用在**特征层**而非损失层。
实测判别间隔从 0.1976 提升到 0.3805，Gram 最大特征值占比从 0.599 降到 0.393。

查询时必须减**同一个**均值，否则查询码与库码不在同一空间。
"""
import io
import os

BK = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))

# ── ① speech_encoder：加载并应用中心向量 ────────────────────────────
P = os.path.join(BK, "app", "engines", "hashing", "speech_encoder.py")
t = io.open(P, encoding="utf-8", newline="").read()
nl = "\r\n" if "\r\n" in t else "\n"
t = t.replace("\r\n", "\n")

if "_CENTER" not in t:
    old = '_HEAD = os.path.join(_BACKEND, "emotion2vec_head.json")'
    new = ('_HEAD = os.path.join(_BACKEND, "emotion2vec_head.json")\n'
           '# 语料级中心向量：查询时必须减同一个均值，否则查询与库码不在同一空间\n'
           '_CENTER = os.path.join(_BACKEND, "audio_feature_center.npy")')
    assert old in t, "encoder: head anchor"
    t = t.replace(old, new, 1)

    old = """        self.max_seconds = float(max_seconds)
        self.head = None"""
    new = """        self.max_seconds = float(max_seconds)
        self.center = None
        self.head = None"""
    assert old in t, "encoder: attr anchor"
    t = t.replace(old, new, 1)

    old = "        self.available = True"
    new = """        # 语料级中心向量（若存在）
        if os.path.exists(_CENTER):
            try:
                self.center = np.load(_CENTER).astype(np.float32)
            except Exception:
                self.center = None
        self.available = True"""
    assert old in t, "encoder: available anchor"
    t = t.replace(old, new, 1)

    old = """        v = fr.mean(axis=0)
        n = float(np.linalg.norm(v))"""
    new = """        v = fr.mean(axis=0)
        # ★ 去全局均值：去掉「语音共性方向」，只留判别成分。
        #   见本文件顶部说明（实测九格 0.4043 → 0.3424 的根因与解法）。
        if self.center is not None and self.center.shape == v.shape:
            v = v - self.center
        n = float(np.linalg.norm(v))"""
    assert old in t, "encoder: feature anchor"
    t = t.replace(old, new, 1)

    io.open(P, "w", encoding="utf-8", newline="").write(t.replace("\n", nl))
    print("  ✓ speech_encoder 已支持中心向量")
else:
    print("  · speech_encoder 已有中心向量支持")

# ── ② refresh_audio_features：--center 两遍法 ───────────────────────
P2 = os.path.join(BK, "scripts", "refresh_audio_features.py")
t2 = io.open(P2, encoding="utf-8", newline="").read()
nl2 = "\r\n" if "\r\n" in t2 else "\n"
t2 = t2.replace("\r\n", "\n")

if "--center" not in t2:
    old = """    ap.add_argument("--limit", type=int, default=0)
    args = ap.parse_args()"""
    new = """    ap.add_argument("--limit", type=int, default=0)
    ap.add_argument("--center", action="store_true",
                    help="去共性：先算语料级均值存到 models/audio_feature_center.npy，"
                         "再刷新特征（查询时减同一均值）")
    args = ap.parse_args()"""
    assert old in t2, "refresh: arg anchor"
    t2 = t2.replace(old, new, 1)

    old = """    conn = sqlite3.connect(args.db)
    cur = conn.cursor()
    rows = cur.execute("""
    new = """    conn = sqlite3.connect(args.db)
    cur = conn.cursor()

    if args.center:
        # ── 第一遍：算语料级均值 ──
        import numpy as np
        from app.engines.hashing.speech_encoder import get_encoder
        enc = get_encoder()
        if enc is None:
            print("  ✗ 编码器不可用")
            return 1
        rows_c = cur.execute(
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
            return 1
        mu = (acc / n_ok).astype(np.float32)
        center_path = os.path.join(
            os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
            "models", "audio_feature_center.npy")
        np.save(center_path, mu)
        print(f"  ✓ 均值已存 {center_path}（{n_ok} 条，"
              f"模长 {float(np.linalg.norm(mu)):.4f}）")

    rows = cur.execute("""
    assert old in t2, "refresh: conn anchor"
    t2 = t2.replace(old, new, 1)

    io.open(P2, "w", encoding="utf-8", newline="").write(t2.replace("\n", nl2))
    print("  ✓ refresh_audio_features 已支持 --center")
else:
    print("  · refresh_audio_features 已有 --center")
