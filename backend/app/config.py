"""轻量配置（纯标准库）：本地读取环境变量与 .env，Worker 由入口注入 vars/secrets。

去掉了 pydantic-settings：Cloudflare Python Worker 打包体积敏感，
改用普通类 + 简单 .env 解析，字段与旧配置完全一致。
"""
import os
from functools import lru_cache


def _coerce(current, value):
    """按字段当前类型把字符串值转换为 bool/int/float/str/tuple。"""
    if isinstance(current, bool):
        return str(value).lower() in ("1", "true", "yes", "on")
    if isinstance(current, int):
        try:
            return int(value)
        except (TypeError, ValueError):
            return current
    if isinstance(current, float):
        try:
            return float(value)
        except (TypeError, ValueError):
            return current
    if isinstance(current, tuple):
        # 逗号分隔的字符串 -> 元组；空值表示不限制
        raw = str(value).strip()
        if not raw:
            return current
        return tuple(p.strip() for p in raw.split(",") if p.strip())
    return value


class Settings:
    APP_NAME: str = "心理筛查预警系统API"
    APP_VERSION: str = "1.0.0"
    DEBUG: bool = True

    DATABASE_URL: str = "sqlite:///./data/dev.db"

    SECRET_KEY: str = "your-secret-key-change-in-production"
    ALGORITHM: str = "HS256"
    ACCESS_TOKEN_EXPIRE_MINUTES: int = 30

    UPLOAD_DIR: str = "./uploads"
    MAX_UPLOAD_SIZE: int = 50 * 1024 * 1024

    # Cloudflare R2（上传文件存储；仅 Worker 环境下使用，本地仍写磁盘）
    R2_BUCKET_NAME: str = "uploads"
    # 可选：R2 绑定的公开访问域名（开启 public bucket 后填）
    R2_PUBLIC_BASE_URL: str = ""

    ENABLE_MOCK_ENGINES: bool = True
    # Enable ordinary automated review tasks only after the campus pilot has been reviewed.
    RISK_ROUTINE_ALERTS_ENABLED: bool = False

    # 用户端 RAG 报告是否允许外部模型；管理端「预警研判与处置」不看这个开关，
    # 以账号设置页里存库的模型开关（agent_model_settings）为准。
    AGENT_ALLOW_EXTERNAL_LLM: bool = False
    # 个人档案 AI 摘要单独开关；不向其他 RAG 外发功能扩散。
    PERSONAL_ARCHIVE_SUMMARY_ENABLED: bool = False
    PERSONAL_ARCHIVE_SUMMARY_TIMEOUT: int = 90
    # 管理端 AI 研判开关的首次运行默认值，之后以账号设置页里的开关（存库）为准。
    AGENT_DEMO_DEEPSEEK_ENABLED: bool = True
    AGENT_PSEUDONYM_KEY: str = ""
    AGENT_RULESET_VERSION: str = "1.0"

    # 管理端 AI 研判（个案 + 群体）调用参数
    AGENT_AI_TIMEOUT_SECONDS: int = 35      # 单次模型调用上限
    AGENT_AI_MAX_SUBJECTS: int = 60         # 群体输入里最多带多少个匿名主体
    AGENT_AI_MIN_DEPT_SIZE: int = 3         # 小于该人数的院系折叠为“其他”
    AGENT_AI_MAX_MATERIALS: int = 6         # 个案输入里最多带多少条多模态材料

    # 动态跨模态哈希引擎配置
    HASHING_USE_MOCK: bool = False
    HASHING_DATA_DIR: str = "./data/hashing"
    HASHING_CODE_LENGTH: int = 64          # 哈希码位长
    # 语义监督项权重（标签相似度 S 在 G = ΣGram + λ_s·S 里的权重）。
    # 0.6 → 1.2：分离度诊断发现码空间里几乎没有类别信息（同主题只比异类近
    # 0.4~1.9 位），说明标签项被 Gram 淹没 → 提高权重后语音通道受益最大
    # （文-音四格 +1.1 点、图像五格 +3.6 点、九格 0.4001 → 0.4250）。
    # ★ 该值在**确定性训练**下测得（σ=0），两次复跑逐位相同。
    # ★ 响应面不平滑（区间 [0.3881, 0.4270]），调它之后必须重建索引。
    HASHING_LAMBDA_S: float = 2.0

    # 量化方式：none（sign(U) 硬量化，原实现）| rownorm（先按行归一化）
    # | eig（按 1/√λ 白化，ITQ 原文的前提）| itq（归一化后 ITQ 旋转）
    # | itq_eig（白化+归一化+ITQ）
    # 背景：实测本引擎的连续码行范数只有 0.09 量级 → sign() 近乎在掷骰子，
    # 量化误差 0.987 几乎达理论上限 1.0。默认 none，便于 A/B 对比。
    HASHING_QUANT_MODE: str = "none"

    # 是否对各通道特征做**中心化**（减去通道均值向量）再去算 Gram。
    # 动机：实测 G 的第 1 个特征值占总能量 13.4%、前 8 个占 74.5% → 码空间被
    # 全局常数方向主导，剩下 63 个方向才有区分度；同主题/异主题的差别被淹没
    # （gap_theme 仅 0.4~1.9 位）。中心化 = 去掉共享的全局分量、保留特有分量
    # —— OSCMFH 那篇「共享表示 + 模态特有表示」的思想，用在矩阵层。
    HASHING_CENTER_X: bool = False

    # 各模态在 G 里的权重（如 "image=0.7;audio=2.0"）。
    # 动机：实测各通道对 G 的贡献是 image 71.4% / audio 26.7% / 标签项 7.0%
    # → 图像独霸，语音与标签没有话语权。默认空 = 全部等权（保持原行为）。
    HASHING_CHANNEL_WEIGHTS: str = ""
    HASHING_ITQ: bool = False          # 旧名，等价于 QUANT_MODE != none
    HASHING_ITQ_ITERS: int = 50

    # 训练抽样方式：deterministic（默认，均匀间隔取样，同输入必得同结果）
    # / random（旧行为，随机抽子集 —— 会让换一个随机种子等于换一个实验条件，
    #   实测同语料同代码能差 6 个点，配置对比被噪声淹没）
    HASHING_TRAIN_SAMPLING: str = "deterministic"
    HASHING_BAND_BITS: int = 8             # 位带宽度（K=64 → 8 张位带表）
    HASHING_PROBE_BITS: int = 2            # 位带内可翻转比特数：保证半径 = 8×2 = 16 位内不漏召回
    # 时间窗表"语义一致性"下限，低于则不再参与探测。
    # 换成 bge 531 维特征后各窗口 ρ 实测 0.11~0.13，原 0.10 的余量只有一成，
    # 新数据进来稍一波动就会整窗退出检索，因此降到 0.07 留出缓冲。
    HASHING_TABLE_RHO_MIN: float = 0.07
    HASHING_TABLE_SIGMA_MIN: float = 0.02  # 时间窗表"编码信息量"下限
    # 时间窗划分：必须与语料构建脚本一致（scripts/datasets/base.py 的 EPOCH / WINDOW_DAYS），
    # 否则运行时新增数据会算进历史窗口，与旧数据混在同一张表里。
    HASHING_WINDOW_DAYS: int = 30          # 时间窗长度（与语料 30 天窗口对齐）
    HASHING_EPOCH: str = "2025-01-01"      # 时间窗起算日（与语料一致）
    HASHING_TRAIN_MAX: int = 400           # 训练抽样上限（全局兜底模型的配对记录数）
    HASHING_WINDOW_TRAIN_MAX: int = 400    # 每个时间窗独立训练时的抽样上限
    # ↑ 2026-12-26 由 150/300 调到 400：留出 20% 记录的样本外评测，纯哈希九格 0.5045 → 0.5240
    #   （文本/图像查询变好，语音查询变差；全量训练 0.5183，不如 400）。改动后须重建索引。
    HASHING_HOLDOUT_RATIO: float = 0.0     # 留出不参与训练的记录比例（评测样本外精度用，默认关）
    HASHING_TOPIC_ROUTE: bool = True       # 语音/图像查询按码空间近邻的标签估计主题并重排
    # ↑ 2026-12-26 打开：系统口径九格 0.5216 → 0.5919（基线索引上测得），只改变排序，不改哈希码。
    HASHING_TOPIC_ROUTE_NEIGHBORS: int = 10   # 参与投票的近邻条数
    HASHING_TOPIC_ROUTE_MIN_SHARE: float = 0.4  # 最高票主题占比达到该值才路由
    HASHING_TOPIC_ROUTE_SOURCE: str = "neighbors"  # 主题来源：neighbors=码空间近邻的标签投票 | emotion2vec=模型的情绪分类
    HASHING_DECAY_TAU_DAYS: int = 365      # 表权重的时效衰减常数（天，约一学年）
    HASHING_MAX_TABLES: int = 0            # 活跃时间窗表上限；0 表示不淘汰（淘汰需先迁移该窗数据）
    # 审核通过的数据攒到这个数量就自动后台重训；0 表示只手动触发
    HASHING_AUTO_RETRAIN_MIN: int = 10
    # 查询自适应重排序：按查询与各窗口的适配度微调融合权重
    HASHING_QUERY_ADAPTIVE: bool = True
    # 错误哈希样本校正：把映射冲突样本重复纳入下一轮训练
    HASHING_ERROR_CORRECTION: bool = True
    # 双指标表权重：交叉熵（语义-汉明一致性）与余弦冗余度共同决定权重
    HASHING_DUAL_METRIC_WEIGHT: bool = True
    # Hadamard 正交化：训练后对码做正交旋转，提升位独立性
    HASHING_HADAMARD: bool = False
    # 训练采样的有标签比例；0 表示不裁剪，保留全部无标签样本参与重构。
    # 仅评测复现项目书实验口径（70%）时才设成 0.7。
    HASHING_LABELED_RATIO: float = 0
    # 参与「配对训练」的模态集合。共享码空间要求各模态视图真同源
    # （同一对象的文字/语音/图像），弱配对的视图会污染共享码空间：
    # FER2013 是纯图像集，与文本/语音没有任何同源关系，仅按情绪语义对齐挂接。
    #
    # 但默认仍保持 ("text","image","audio")（队长原行为），实测理由：
    # 排除 image 后图像单元没有自己的投影矩阵，查询侧只能退回文本编码器
    # （实测图像码与同记录文本码 100% 相同，图搜文实为文本查询的镜像，
    #  指标虚高而图像模态没有独立检索能力）。
    # → 图像要用弱监督桥接另建通道，而不是在共享码空间里「摘出去」。
    # 置为 ("text","audio") 仅供对照实验，须同时把图像查询路由到独立图像库。
    HASHING_TRAIN_MODALITIES: tuple = ("text", "image", "audio")
    # 同源对（同一记录的两个模态视图，如 EATD 的 文↔音、AVDD-TCMI 的 音↔图）
    # 在监督矩阵里的强度。异源对用 HASHING_LAMBDA_S 的弱监督（主题 Jaccard）。
    # 实测（4646 条记录，同一批 85 条查询）：
    #   仅通道化            音搜文 0.5136
    #   通道化 + 分组监督   音搜文 0.5332（+2.0）
    HASHING_LAMBDA_STRONG: float = 1.0
    # 主引擎的图像特征来源：cnn 为 MobileNetV2-FER 1280 维，hand 为 HOG 192 维。
    # 切换后端时应更新语料中的预存图像特征，并重新训练投影、编码索引。
    HASHING_IMAGE_FEATURE: str = "cnn"

    # 语音特征后端：mfcc = 64 维手工统计量（默认，零依赖）；
    # emotion2vec = 768 维深度情绪表征（需先跑 scripts/download_speech_model.py）。
    # 换后端必须重建索引（码的来源变了），语料里的特征也要用
    # scripts/refresh_audio_features.py 刷新。
    HASHING_AUDIO_FEATURE: str = "mfcc"
    # 无标签窗口的表权重下限：覆盖率 0 时打这个折扣，避免无监督模型与有监督同权
    HASHING_LABEL_COVERAGE_FLOOR: float = 0.55
    # 混合视图（未指定结果模态）是否按模态轮转交错排序：
    # 真实语料下同模态码更相近，纯全局排序会让 top-k 被查询模态占满，
    # 跨模态命中被挤出结果页；置 False 回到纯相似度排序（做对照实验用）
    HASHING_BALANCE_MODALITIES: bool = True

    # 检索语料库（存在时优先作为检索库；缺失则回退主库业务表 / retrieval_seed.db / demo）
    HASHING_USE_CORPUS: bool = True
    # 真实语料：scripts/build_real_corpus.py 依据仓库外真实数据集离线构建（不入库）
    # 含真实面部图像 / 语音 / 自述文本三模态，是跨模态检索的主数据源
    HASHING_CORPUS_DB: str = os.path.join(
        os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
        "data", "hashing", "real_corpus.db",
    )
    # 合成语料兜底：scripts/generate_retrieval_corpus.py 生成，随仓库发布
    # 真实语料缺失时自动回退，保证开箱即用
    HASHING_FALLBACK_CORPUS_DB: str = os.path.join(
        os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
        "data", "hashing", "corpus.db",
    )

    # 随项目发布的检索语料种子库（本地开发用；Worker 下检索走 Mock 降级）
    RETRIEVAL_SEED_DB: str = os.path.join(
        os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "data", "retrieval_seed.db"
    )

    # 智谱 AI（预留，未启用时走 Mock）
    ZHIPUAI_API_KEY: str = ""
    ZHIPUAI_MODEL: str = "glm-4.7"
    ZHIPUAI_MAX_TOKENS: int = 65536
    ZHIPUAI_TEMPERATURE: float = 1.0
    ZHIPUAI_ENABLE_THINKING: bool = False

    # RAG 引擎提供方：deepseek(默认) | zhipu（ENABLE_MOCK_ENGINES=True 时强制 Mock）
    RAG_PROVIDER: str = "deepseek"

    # DeepSeek（报告及可选的合成个案复核草案；密钥从后端环境读取）
    DEEPSEEK_API_KEY: str = ""
    DEEPSEEK_MODEL: str = "deepseek-flash"
    DEEPSEEK_BASE_URL: str = "https://api.deepseek.com/v1"
    DEEPSEEK_MAX_TOKENS: int = 4096
    DEEPSEEK_TEMPERATURE: float = 0.7

    def __init__(self) -> None:
        # 环境变量优先（便于对照实验临时覆盖，如 HASHING_TRAIN_MODALITIES）
        for key in ("HASHING_TRAIN_MODALITIES", "HASHING_DATA_DIR",
                    "HASHING_TEXT_BACKEND", "HASHING_IMAGE_FEATURE", "HASHING_LAMBDA_S",
                    "HASHING_CODE_LENGTH", "HASHING_BAND_BITS",
                    "HASHING_PROBE_BITS", "HASHING_WINDOW_TRAIN_MAX",
                    "HASHING_ITQ", "HASHING_ITQ_ITERS", "HASHING_QUANT_MODE",
                    "HASHING_CENTER_X", "HASHING_CHANNEL_WEIGHTS",
                    "HASHING_HOLDOUT_RATIO", "HASHING_TOPIC_ROUTE",
                    "HASHING_TOPIC_ROUTE_NEIGHBORS", "HASHING_TOPIC_ROUTE_MIN_SHARE",
                    "HASHING_TOPIC_ROUTE_SOURCE",
                    "HASHING_TRAIN_MAX"):
            raw = os.environ.get(key)
            if raw and hasattr(self, key):
                setattr(self, key, _coerce(getattr(self, key), raw))
        # 从 backend/.env 加载（简单 KEY=VALUE 解析；环境变量优先）
        env_file = os.path.join(
            os.path.dirname(os.path.dirname(os.path.abspath(__file__))), ".env"
        )
        if os.path.exists(env_file):
            with open(env_file, "r", encoding="utf-8") as f:
                for line in f:
                    line = line.strip()
                    if not line or line.startswith("#") or "=" not in line:
                        continue
                    k, v = line.split("=", 1)
                    k = k.strip()
                    v = v.strip().strip('"').strip("'")
                    if v and hasattr(self, k):
                        # 环境变量已覆盖过的字段不再被 .env 覆盖
                        if k in os.environ:
                            continue
                        setattr(self, k, _coerce(getattr(self, k), v))
        # 环境变量优先：容器/云平台只注入环境变量、镜像里没有 .env 文件时，
        # 上面的白名单和 .env 解析都不会生效，SECRET_KEY、DATABASE_URL、
        # DEEPSEEK_* 等部署参数会被类默认值静默忽略。这里统一按字段类型覆盖。
        for key in dir(self):
            if not key.isupper() or key not in os.environ:
                continue
            if hasattr(self, key):
                setattr(self, key, _coerce(getattr(self, key), os.environ[key]))

    def apply_worker_overrides(self, env) -> None:
        """Worker 环境下由入口调用：把 Cloudflare vars/secrets 覆盖到配置。

        vars/secrets 在 Worker env 上以同名字段暴露（纯字符串）；
        D1/R2 等非字符串绑定不经此处理（见 app.core.runtime）。
        """
        bool_keys = {"DEBUG", "ENABLE_MOCK_ENGINES", "ZHIPUAI_ENABLE_THINKING", "RISK_ROUTINE_ALERTS_ENABLED",
                     "AGENT_ALLOW_EXTERNAL_LLM", "AGENT_DEMO_DEEPSEEK_ENABLED", "PERSONAL_ARCHIVE_SUMMARY_ENABLED"}
        for key in (
            "SECRET_KEY", "DEBUG", "ENABLE_MOCK_ENGINES", "AGENT_ALLOW_EXTERNAL_LLM",
            "PERSONAL_ARCHIVE_SUMMARY_ENABLED", "PERSONAL_ARCHIVE_SUMMARY_TIMEOUT",
            "RISK_ROUTINE_ALERTS_ENABLED",
            "AGENT_DEMO_DEEPSEEK_ENABLED",
            "AGENT_PSEUDONYM_KEY", "AGENT_RULESET_VERSION",
            "DEEPSEEK_API_KEY", "DEEPSEEK_MODEL", "DEEPSEEK_BASE_URL",
            "DEEPSEEK_MAX_TOKENS", "DEEPSEEK_TEMPERATURE",
            "AGENT_AI_TIMEOUT_SECONDS", "AGENT_AI_MAX_SUBJECTS",
            "AGENT_AI_MIN_DEPT_SIZE", "AGENT_AI_MAX_MATERIALS",
            "ZHIPUAI_API_KEY", "ZHIPUAI_MODEL", "ZHIPUAI_ENABLE_THINKING",
            "RAG_PROVIDER", "R2_BUCKET_NAME", "R2_PUBLIC_BASE_URL",
            "ACCESS_TOKEN_EXPIRE_MINUTES",
        ):
            val = getattr(env, key, None)
            if val is None or val == "":
                continue
            if key in bool_keys:
                val = str(val).lower() in ("1", "true", "yes", "on")
            setattr(self, key, val)


@lru_cache()
def get_settings() -> Settings:
    return Settings()


settings = get_settings()
