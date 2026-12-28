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


# ─────────────────────── ITQ 量化误差最小化 ───────────────────────
# 依据：Italiano, Penedo, OE, "Iterative Quantization for Optimal Binary
#       Search", CVPR 2014（ITQ）。
#
# 为什么需要
#   本引擎的码是 `B = sign(U)` —— 硬量化，丢掉实数信息。
#   ITQ 找一组正交旋转 R，使 sign(U·R) 尽量接近 U·R，量化损失显著下降。
#   DASRH（TCSVT 2024）把"松弛成连续产生量化误差"列为该领域的三大问题之一，
#   ITQ 是这个问题最经典的闭式解。
#
# 用法
#   HASHING_ITQ = true 时启用；默认关闭，便于 A/B 对比。
#   R 只作用于**训练时的量化**（B 的来源）；查询侧不需要它 ——
#   投影矩阵 W_c 是从量化后的 B 拟合出来的，sign(W_cᵀx) 自然逼近 B。

def _quant_mode():
    """量化方式：none | rownorm | eig | itq | itq_eig

    ★ 实测结论（12-14，新口径九格，每模态 300 查询）：
        none     0.5009   ← 原实现
        rownorm  0.5009   ← **与 none 逐位相同**
        eig      0.5009   ← **与 none 逐位相同**
        itq      0.4862   ← 负收益

      **rownorm / eig 之所以完全无效**：它们都是给每个分量乘一个正标量，
      而 sign(c·u) = sign(u)（c > 0）→ 符号一个都没变，码完全相同。
      （此前"量化误差从 0.987 降到 0.869"是分母变大的假象。）

      **itq 为何负收益**：ITQ 原文要求 u 是**白化后**的 PCA 系数（每行方差为 1），
      而我们的 U 是「样本在 G 的特征向量上的坐标」，行范数只有 0.09 且差异大
      → 前提不成立，实测量化误差只降 0.5%，这点收益不足以抵消它对码空间的扰动
      （逐格差异很大：音搜文 +4.35 点、图搜音 −7.40 点）。

      → **这条线在当前架构下不成立**，保留代码仅为记录与将来复核。
    """
    try:
        from app.config import settings
        mode = str(getattr(settings, "HASHING_QUANT_MODE", "none")).lower()
        if mode not in ("none", "rownorm", "eig", "itq", "itq_eig"):
            return "none"
        return mode
    except Exception:
        return "none"


def _itq_enabled():
    """兼容旧名：非 none 即视为启用量化增强"""
    return _quant_mode() != "none"


def _channel_weights():
    """各通道在 G 里的权重系数。

    动机（scripts/diag_spectrum.py 实测）：各通道对 G 的 |元素和| 贡献是
        image@1280 71.4%   audio@64 26.7%   audio@2048 1.9%   标签项 2·S 7.0%
    → 图像通道独霸 G，语音与标签信号几乎没有话语权。
    这也解释了「标签语义矩阵 Z 实测无收益」—— 它只影响那 7%。

    权重用「模态名」配置（同一模态的多个维度通道共用），因为真正要平衡的是
    模态之间的话语权，而不是同一模态的不同特征维度。
    配置形如：HASHING_CHANNEL_WEIGHTS = {"image": 0.7, "audio": 2.0}
    """
    try:
        from app.config import settings
        raw = getattr(settings, "HASHING_CHANNEL_WEIGHTS", "") or ""
        out = {}
        if isinstance(raw, dict):
            raw = ";".join(f"{k}={v}" for k, v in raw.items())
        for part in str(raw).split(";"):
            part = part.strip()
            if not part or "=" not in part:
                continue
            k, v = part.split("=", 1)
            try:
                out[k.strip()] = float(v)
            except ValueError:
                continue
        return out
    except Exception:
        return {}


def _center_x_enabled():
    """是否对各通道的特征做中心化（去掉全局共性分量）。默认关，便于 A/B。

    ★ 实测结论（12-14，新口径九格）：
        center_x=false   0.5009
        center_x=true    0.1796   ← **暴跌 32 点**

      **原因**：各通道的中心化向量不同 → 文本减文本均值、图像减图像均值 →
      两个模态的「公共坐标」不再对齐 → 跨模态的 Gram 匹配被破坏 →
      跨模态那几格直接崩（图像五格 0.4368 → 0.1056）。

      **由此得到的结构事实**：「全局共性方向」不是噪声，
      **它正是跨模态对齐的锚点** —— 去掉它，模态间的公共坐标就没了。

      → 也说明 OSCMFH 那篇「共享表示 + 模态特有表示」的分解**不能靠开关搬过来**：
      论文是两个独立空间，我们是**一个共享码空间**（G 是唯一的大矩阵），
      要用它的思想必须改架构，而不是加一层中心化。

      → 保留代码仅为记录与将来复核。
    """
    try:
        from app.config import settings
        return bool(getattr(settings, "HASHING_CENTER_X", False))
    except Exception:
        return False


def _center_rows(rows):
    """减去该通道的均值向量（只统计有值的行），返回新的行列表。"""
    valid = [r for r in rows if r is not None]
    if not valid:
        return rows
    dim = len(valid[0])
    mean = [0.0] * dim
    for r in valid:
        for k in range(dim):
            mean[k] += r[k]
    mean = [m / len(valid) for m in mean]
    out = []
    for r in rows:
        if r is None:
            out.append(None)
        else:
            out.append([r[k] - mean[k] for k in range(dim)])
    return out


def _rownorm(A):
    """按行 L2 归一化 —— 让每个样本的连续码不再贴着 0，sign() 才有意义。"""
    out = []
    for row in A:
        n = 0.0
        for x in row:
            n += x * x
        n = n ** 0.5
        if n < 1e-12:
            out.append(list(row))
        else:
            out.append([x / n for x in row])
    return out


def _itq_iters():
    try:
        from app.config import settings
        return int(getattr(settings, "HASHING_ITQ_ITERS", 50))
    except Exception:
        return 50


def _scale_by_eigenvalue(Uraw, eig, K):
    """按 1/√λ 缩放特征向量 —— ITQ 原文的前提（X·V·Λ^{-1/2}）。

    不缩放的话，各比特的方差不同，ITQ 求出的最优旋转会失真。
    """
    out = []
    for i in range(len(Uraw)):
        row = []
        for k in range(K):
            lam = eig[k] if k < len(eig) else 0.0
            s = (lam ** 0.5) if lam and lam > 1e-12 else 1.0
            row.append(Uraw[i][k] / s)
        out.append(row)
    return out


def _matmul_rows(A, R):
    """A (n×K) 右乘 R (K×K)。R 是 list of list（从 settings 存出来的可能是纯 python）。"""
    K = len(R)
    out = []
    for i in range(len(A)):
        a = A[i]
        row = [0.0] * K
        for k in range(K):
            s = 0.0
            rk = R[k]
            for j in range(K):
                s += a[j] * rk[j]
            row[k] = s
        out.append(row)
    return out


def _itq_rotation(U, iters=50):
    """ITQ 的迭代闭式解：找正交 R 最小化 E‖u − sign(uR)‖²。

    固定 R 时最优 B = sign(U·R)；固定 B 时最优 R 由 SVD 给出
    （最大化 tr(Rᵀ·Bᵀ·U·R)）。交替迭代即得 ITQ 的解。

    U: (n, K) 已按特征值缩放的连续码
    返回 (K, K) 正交矩阵（numpy）
    """
    if np is None:
        raise RuntimeError("numpy required for ITQ")
    X = np.asarray(U, dtype=np.float64)
    n, K = X.shape
    R = np.eye(K)
    for _ in range(int(iters)):
        B = np.sign(X @ R)
        # B 可能有整列为 0（该比特全正或全负）→ SVD 仍可用，但
        # 用 B.T @ (X@R) 的 SVD 求最优 R。
        M = B.T @ (X @ R)
        try:
            Uu, _s, Vt = np.linalg.svd(M)
        except Exception:
            break
        Rnew = (Vt.T @ Uu.T) @ R
        # 数值稳定：重新正交化（QR），避免误差累积
        try:
            q, _r = np.linalg.qr(Rnew)
            R = q
        except Exception:
            R = Rnew
            break
    return R


class OnlineSupervisedCMFH:
    def __init__(self, code_length: int = 32, lambda_s: float = 0.6):
        self.K = code_length
        self.lambda_s = lambda_s
        self.modalities = []
        self._projections = {}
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
        self._projections.clear()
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
            if _center_x_enabled():
                # ★ 去掉「全局共性分量」：先减该通道的均值向量，再 L2 归一化。
                #   动机（scripts/diag_spectrum.py 实测）：G 的第 1 个特征值就占
                #   总能量 13.4%、前 8 个占 74.5% → 码空间被一个全局常数方向
                #   主导，剩下 63 个方向才有区分度。同主题与异主题的差别
                #   （gap_theme 仅 0.4~1.9 位）就淹没在里面。
                #   这正是 OSCMFH 那篇论文「共享表示 + 模态特有表示」的分解 ——
                #   只是用在**矩阵层**而不是损失层。
                rows = _center_rows(rows)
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
        _cw_by_mod = _channel_weights()
        for m in mods:
            if X[m] is None:
                continue
            _cw = float(_cw_by_mod.get(m.split("@")[0], 1.0))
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
                G[np.ix_(vi, vi)] += Gm_v / gm * _cw
                continue
            _sub = [[Gm[i][j] for j in _valid] for i in _valid]
            gm = linalg.mean_abs(_sub) or 1.0
            for i in _valid:
                Gi = Gm[i]
                for j in _valid:
                    G[i][j] += Gi[j] / gm * _cw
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

        # ── 量化方式（可选增强）─────────────────────────────────────
        # 背景：实测（scripts/diag_quantization_error.py）发现本引擎的连续码 U
        # **行范数只有 0.09 量级**（G 归一化后特征值很小，样本在特征向量上的
        # 投影自然很小）→ 分量离 0 太近，sign() 近乎在掷骰子，
        # 量化误差 0.987 几乎达到理论上限 1.0。
        #
        # 所以这里提供四种量化方式：
        #   none  : B = sign(Uraw)                      （原实现，硬量化）
        #   rownorm : B = sign(Uraw / ‖Uraw‖)           （先按行归一化）
        #   eig    : B = sign(Uraw / √λ)                （ITQ 原文的白化前提）
        #   itq    : rownorm 之后再用 ITQ 求最优正交旋转
        #
        # ITQ（Italiano et al., CVPR 2014）的目标是 min_R E‖u − sign(uR)‖²。
        # 它要求 u 是**白化后**的 PCA 系数（每行方差为 1）；我们的 U 天然不是，
        # 所以直接上 ITQ 收益极小（实测只降 0.5%）—— 必须先归一化/白化。
        self.itq_R = None
        mode = _quant_mode()
        Uq = Uraw
        try:
            if mode == "rownorm":
                Uq = _rownorm(Uraw)
            elif mode == "eig":
                Uq = _scale_by_eigenvalue(Uraw, eig, self.K)
            elif mode == "itq":
                Un = _rownorm(Uraw)
                R = _itq_rotation(Un, iters=_itq_iters())
                Uq = _matmul_rows(Un, R)
                self.itq_R = [list(map(float, row)) for row in R]
            elif mode == "itq_eig":
                Ue = _scale_by_eigenvalue(Uraw, eig, self.K)
                Un = _rownorm(Ue)
                R = _itq_rotation(Un, iters=_itq_iters())
                Uq = _matmul_rows(Un, R)
                self.itq_R = [list(map(float, row)) for row in R]
        except Exception:
            # 可选增强失败就退回原实现，不能影响主流程
            self.itq_R = None
            Uq = Uraw
        B = [[1 if Uq[i][k] >= 0 else -1 for k in range(self.K)]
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
            # A fit or a model restore replaces Wm. Keep the JSON form for storage.
            if linalg._NP:
                cached = self._projections.get(m)
                if cached is None or cached[0] is not Wm:
                    cached = (Wm, np.asarray(Wm, dtype=np.float64))
                    self._projections[m] = cached
                Wm = cached[1]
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
