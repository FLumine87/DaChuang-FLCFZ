"""
在线监督集体矩阵分解跨模态哈希（Online Supervised Collective Matrix
Factorization Hashing, CMFH）。

对应申报书创新点②「动态跨模态哈希检索技术的应用」：
    把图像 / 文本 / 语音三个模态映射进同一个 K 位二值哈希码空间，
    并借助「监督相似度矩阵 S」使语义相近的样本在哈希空间里也相近，
    从而实现跨模态检索（例如用文本查到图像 / 语音案例）。

模型
----
给定 M 个模态，每个模态 m 有特征矩阵 X_m (n×d_m)。学习：
  * 公共二值码矩阵 B (n×K)，各样本共享；
  * 每模态投影 W_m (d_m×K)，使 X_m ≈ B W_m^T。

目标（受 CMFH / 监督哈希启发）：
    max_{B,W_m}  Σ_m ||X_m - B W_m^T||^2  +  λ·<B, S B>    (s.t. B∈{0,1}^{n×K})
其中 S 是监督相似度（来自案例标签 / 共现）。实现上：
  1) 构造 G = Σ_m (X_m X_m^T)/g_scale  +  λ·S        （对称 n×n）
  2) 取 G 的前 K 大特征向量 -> 连续公共表示 -> 符号化得 B
  3) 闭式求 W_m = (B^T B + εI)^{-1} B^T X_m
样本外编码（新查询）：score = x_m · W_m  ->  二值码 = sign(score)
"""
from . import linalg

try:
    import numpy as np
except Exception:                                   # pragma: no cover
    np = None


class OnlineSupervisedCMFH:
    def __init__(self, code_length: int = 32, lambda_s: float = 0.6):
        self.K = code_length
        self.lambda_s = lambda_s
        self.modalities = []
        self.W = {}          # modality -> (d_m × K) 投影矩阵
        self.B = None        # 训练样本符号码 (n×K)，取值 ±1
        self.continuous = None   # 训练样本符号化之前的连续码 (n×K)
        self.trained = False

    def fit(self, features, similarity):
        """
        features   : dict[channel] -> list[vector]   (n 个样本)
                     channel 名为「模态@数据集」或直接模态名；不同 channel
                     可以有不同特征维度（各自的 d_c），但样本位置必须对齐。
                     **允许缺失视图**：某个 channel 若只覆盖部分样本，
                     传 None 或长度不足的列表即可 —— 该样本在这个 channel
                     上的 Gram 贡献记为 0（它只是没有这个模态的视图）。
                     这是「统一引擎」能同时容纳不同规模数据集的关键：
                     EATD 3393 条、AVDD 1230 条、FER2013 若干条可以共存
                     于同一个 n×n 的监督矩阵与码空间里。
        similarity : n×n 监督相似度矩阵（对称，元素∈[0,1] 或含负）
        返回训练样本二值码 B (n×K)
        """
        mods = list(features.keys())
        self.modalities = mods
        n = len(similarity)

        # 行 L2 归一化；缺失视图保留为 None
        X = {}
        for m in mods:
            rows = features[m]
            if rows is None:
                X[m] = None
                continue
            X[m] = [linalg.normalize_row(r) if r is not None else None
                    for r in rows]
            if len(X[m]) != n:
                raise ValueError(
                    f"channel {m!r} 的样本数 {len(X[m])} 与监督矩阵 {n} 不一致")

        # 构造 G = Σ_c Gram(X_c) + λ·S，并平衡两部分的尺度
        # 逐通道先按各自的平均幅值归一化，避免"高能量"通道（如图像 HOG 全正
        # 强度块）在求和后主导共享码空间，把文本/语音的语义结构挤掉。
        # 缺失视图的行在 Gram 里记 0（该模态上看不到这条样本）。
        use_np = bool(linalg._NP)
        G = (np.zeros((n, n), dtype=np.float64) if use_np
             else [[0.0] * n for _ in range(n)])
        for m in mods:
            if X[m] is None:
                continue
            Gm = linalg.gram_masked(X[m])
            # 尺度归一化必须只用**有效行**的子矩阵：
            # gram_masked 的缺失行全是 0，若用全矩阵的 mean_abs 当分母，
            # 缺失比例越大的通道被放大得越多 → 各通道尺度失衡 → G 被某个通道主导
            # → 码空间歪掉（实测九格 0.3656 → 0.2532，文搜文几乎归零）。
            _valid = [i for i in range(n) if X[m][i] is not None]
            if not _valid:
                continue
            if use_np:
                # ★ 向量化：原先是 |valid|² 的两次 Python 双重循环
                #   （n=14063 时上亿次迭代）→ 现在一次花式索引 + 一次矩阵加。
                #   运算顺序与原实现一致，数值不变。
                vi = np.asarray(_valid, dtype=np.int64)
                Gm_v = (Gm[np.ix_(vi, vi)] if isinstance(Gm, np.ndarray)
                        else np.asarray([[Gm[i][j] for j in _valid]
                                         for i in _valid], dtype=np.float64))
                gm = linalg.mean_abs(Gm_v) or 1.0
                G[np.ix_(vi, vi)] += Gm_v / gm
                continue
            _sub = [[Gm[i][j] for j in _valid] for i in _valid]
            gm = linalg.mean_abs(_sub) or 1.0
            for i in _valid:
                Gi = Gm[i]
                for j in _valid:
                    G[i][j] += Gi[j] / gm
        g_mean = linalg.mean_abs(G) or 1.0
        s_mean = linalg.mean_abs(similarity) or 1.0
        if use_np:
            # 与原逐元素式 G[i][j]/g_mean*s_mean + λ·S[i][j] 等价
            G = G / g_mean * s_mean + self.lambda_s * np.asarray(
                similarity, dtype=np.float64)
        else:
            for i in range(n):
                for j in range(n):
                    G[i][j] = G[i][j] / g_mean * s_mean + self.lambda_s * similarity[i][j]

        # 前 K 大特征向量 -> 连续公共表示 -> 符号码（±1 约定）
        # 注意：这里用 ±1 而非 {0,1}，与非对称距离打分 u·s 的符号约定保持一致；
        # 写入索引时再映射成 0/1 位串（bit=1 对应 +1），两者完全等价。
        eig, vecs = linalg.symmetric_eig_largest(G, self.K)
        Uraw = [[vecs[k][i] for k in range(self.K)] for i in range(n)]   # n×K
        B = [[1 if Uraw[i][k] >= 0 else -1 for k in range(self.K)]
             for i in range(n)]
        self.continuous = Uraw     # 训练样本的连续码（诊断/非对称检索可复用）

        # 闭式求各通道投影 W_c（**编码器**：岭回归 特征 → 共享码）
        # 原实现用重构式 W_m=(BᵀB)^{-1}BᵀX_m，即把解码器的转置当编码器用；
        # 在真实稠密特征（多样文本 / HOG 图像）上它退化成"训练样本码的相似度加权混
        # 合"，样本自身三个模态的码都对不上（实测同源与异源汉明距离无差异、
        # T1≈0）。这里改为直接对共享码 B 做岭回归，编码方向正确、条件数可控：
        #     W_c = (X_cᵀX_c + εI)^{-1} X_cᵀ B          （K×d_c）
        # 缺失视图的行不参与拟合。
        for m in mods:
            if X[m] is None:
                continue
            W = linalg.ridge_fit(X[m], B, ridge=0.1)
            if W is None:
                continue
            self.W[m] = W

        self.B = B
        self.trained = True
        return B

    def encode(self, feature_by_modality):
        """
        样本外编码。feature_by_modality: dict[modality] -> vector(已/未归一化均可)
        返回长度 K 的 0/1 二值码。
        """
        return [1 if v >= 0 else 0 for v in self.encode_continuous(feature_by_modality)]

    def encode_continuous(self, feature_by_modality):
        """样本外编码的**连续形式**（符号化之前的实数向量），长度 K。

        用于非对称距离检索：查询端保留这个连续向量，库端用 ±1 二值码，
        得分 = u · s（s = 1-2b）。相比"两边都二值化再比汉明"，
        非对称距离保留了投影幅值信息，在低位长/噪声位较多时明显更准。
        """
        if not self.trained:
            return [0.0] * self.K
        acc = [0.0] * self.K
        cnt = 0
        missed = []
        for m, vec in feature_by_modality.items():
            Wm = self.W.get(m)
            if Wm is None or len(vec) != len(Wm[0]):
                missed.append(m)
                continue
            s = linalg.matvec(Wm, linalg.normalize_row(vec))   # 长度 K
            for k in range(self.K):
                acc[k] += s[k]
            cnt += 1
        if cnt == 0:
            # 全部通道都没命中投影矩阵 → 返回全 0 → 符号化后码全是 1，
            # 会让所有命中看起来一样（同分、随机序）。这类失败**必须可见**，
            # 否则症状是「某模态的检索指标莫名接近 0」，极难定位。
            # （真实踩过：text 单元不存 feature → 特征字典键用了模态名而非
            #   通道名 → W[text] 不存在 → 4646 个 text 单元的码全是 1）
            import logging
            logging.getLogger(__name__).warning(
                "编码未命中任何投影矩阵（channels=%s, 已有 W 的键=%s）——"
                "返回全零码，检索结果将退化为随机序",
                list(feature_by_modality.keys()), sorted(self.W.keys()))
            return [0.0] * self.K
        if missed:
            import logging
            logging.getLogger(__name__).warning(
                "编码时部分通道未命中投影矩阵：%s（已用其余 %d 个通道）",
                missed, cnt)
        return acc
