# 基于动态跨模态哈希检索和 RAG 的心理筛查预警系统

## 项目介绍

面向高校心理健康的筛查与预警平台。学生端用文字、语音、照片、量表四种方式记录近况，
系统把它们编码到同一套哈希空间里做**跨模态相似检索**，再结合规则与大模型给出分析结论；
管理端负责复核、预警处置、案例跟进与智能研判。

- 前端：React 19 + TypeScript + Vite + TailwindCSS 4
- 主后端：Python 3.11 标准库 HTTP 服务（本地 SQLite / 线上 Cloudflare Workers + D1）
- 个人端：FastAPI + Neo4j + OpenAI 兼容大模型接口
- 检索引擎：CMFH + 「时间窗 × 位带」多哈希表 + 跨模态桥接

## 功能一览

### 学生端

- **首次引导与仪表盘**：新用户完成引导后进入工作台；仪表盘汇总近期筛查、预警与待办
- **心理筛查**（`/personal/screening`）：五个标签页
  - 文字记录 / 语音上传 / 照片上传 / 量表填写 / 检索与分析
  - 每次提交后立即返回哈希检索报告：风险档位色条、相似度条、命中模态与依据
- **筛查记录**（`/personal/records`）：按时间回看提交过的内容与当时的结论
- **预警与案例**：查看自己的预警记录、案例档案与关键时间线
- **复核任务**：需要本人确认的筛查复核
- **AI 陪伴对话**：拼接人设、个人知识图谱与最近对话后调用大模型；未配置 Key 时回退本机文案并如实标注
- **个人知识图谱 / 内容推荐**：对话内容抽取三元组写入 Neo4j，图谱随记录生长
- **账号设置**（`/personal/settings`）：改资料、改密码

### 管理端

- **仪表盘**：筛查总量、预警分布、趋势与最新预警
- **筛查管理与数据采集**：问卷模板、筛查记录、多模态数据查看
- **复核**：处理学生提交的复核请求
- **检索与分析**：文字 / 语音 / 图像 / 现场拍照四种查询；命中结果可加载单元媒体并放大查看
- **预警研判与处置**：在一个工作台查看群体筛查、处理预警、核对个案证据与审核随访任务。合成个案可选用 DeepSeek 生成复核草案，账号设置里可开关（默认开启）。
- **案例档案**：表格列表 + 右侧抽屉（筛查记录 / 跟进记录两个页签）

- **Agent 工作台**：个人端 Agent 的调试与验收入口
- **账号设置**：与管理端共用同一套账号接口

## 技术架构：动态跨模态哈希检索

检索模块把文本 / 图像 / 语音映射到同一套 64 位二值码空间，用「时间窗 × 位带」多哈希表做快速匹配，
支持任意模态查询、任意模态结果，并返回可解释信息（命中主题、查询码、候选数、探测桶数）。

### 引擎要点

| 机制 | 说明 |
|---|---|
| CMFH | 协同矩阵分解哈希，共享二值码 + 各模态投影矩阵，目标中含记录级主题/情绪相似度 `λS` |
| **特征通道化** | 把「模态」细分为「特征通道」：每个（模态 × 特征空间）一个投影矩阵（如 `text@531` / `audio@64` / `audio@2048` / `image@1280` / `image@98`），各通道只拟合自己那批样本，但**共享同一个 64 位码空间**。不同数据集的同模态特征因此不会互相拉偏；某通道在某数据集上没有数据时按「缺失视图」处理（Gram 贡献记 0）。实测九格均值 0.3656 → 0.5207 |
| 时间窗模型池 | 每个窗口独立训练一套 CMFH，`WindowModelBank` 按窗口保存；当前 `HASHING_WINDOW_DAYS=122` |
| 多哈希表 | 64 位码切 8 张位带表（每带 8 位），位带内探测 2 比特，汉明半径 16 内不漏召回 |
| 非对称距离 | 库端存二值码、查询端用连续向量，得分 `u·s/(‖u‖√K)` 后归一化，避免查询端量化损失 |
| 多窗口融合 | 相似度 × 表权重 × 查询自适应因子；表权重由 ρ、σ、冗余度、时效衰减、标签覆盖率组成 |
| 弱表淘汰 | 每窗独立评估 σ（编码信息量）与 ρ（语义一致性），低于阈值的表不参与探测 |
| 跨模态桥 | 文-图（λ=20）、音-图（λ=50）各一条独立 CMFH 桥；图像侧用细调 MobileNetV2 CNN 特征 |
| 模态轮转 | 未指定结果模态时各模态各取 top-k 再交错，避免结果页被查询模态占满 |
| 动态增量 | 新记录写入后立即可检索，无需全量重训 |

### 当前语料规模

`backend/data/hashing/real_corpus.db`（本地生成，不入库）现有 **5876 条记录 / 16398 个单元**：

| 数据集 | 文本 | 语音 | 图像 |
|---|---:|---:|---:|
| EATD-Corpus | 486 | 486 | — |
| CSEMOTIONS | 4160 | 4160 | — |
| FER2013 | — | — | 4646 |
| AVDD-TCMI | — | 1230 | 1230 |
| **合计** | **4646** | **5876** | **5876** |

> AVDD-TCMI 含两个子集：**HDS**（华西医院面诊，282 条，临床确诊）与 **SDS**（中学筛查，948 条）。

### AVDD-TCMI 音-图强配对

AVDD-TCMI 的同一受试者同时提供 1024 维帧级音频特征与人脸望诊信息（OpenFace 2.0 的
AU / 头姿 / 眼动），属于**真实同源强配对**——这是本项目唯一「图像 ↔ 音频」的真同源数据，
FER2013 的表情图与任何模态都不同源。

接入方式：**走与其他数据集完全相同的标准适配器**，进入同一份语料、同一次训练、同一个索引，
不新增页面与接口：

```powershell
# 构建语料（--with-avdd 额外接入 AVDD-TCMI）
$env:DACHUANG_ASSETS_ROOT = "D:\DaChuang\dataset"
backend\venv\Scripts\python.exe backend\scripts\build_real_corpus.py `
    --dataset all --with-avdd --queries 280 --out backend\data\hashing\real_corpus.db

# 重建索引（通道化后 W 的键变为 modality@dim，需重训一次）
# 停掉后端后删除 backend\data\hashing\index.db 与 hashing_state.json，再启动后端
```

> **哪些改动需要重建索引**：语料或特征后端变了、训练抽样上限
> （`HASHING_TRAIN_MAX` / `HASHING_WINDOW_TRAIN_MAX`）变了、标签监督权重
> `HASHING_LAMBDA_S` 变了 —— 这三类都会改变 G 的构造，**旧索引的码与新投影
> 不在同一个码空间，检索结果会失真且不会报错**。
> 而 `HASHING_TOPIC_ROUTE` 只改变检索结果的排序，不改哈希码，**不需要重建**。

通道化后 AVDD 落到两个独立通道：`audio@2048`（声学特征池化）与 `image@98`（OpenFace 人脸行为），
音↔图的同源约束由监督矩阵 `S` 表达为强约束。实测 AVDD 的音↔图同记录汉明距离
**20.53**（随机配对 30.17），对齐强度 **+9.63 位**。

> 数据集本身不随仓库分发，需自行下载解压到仓库外，目录结构与下载说明见
> [offline/datasets/README.md](./offline/datasets/README.md)。

## 数据集与配对关系

三个公开数据集 + AVDD-TCMI 均**不随仓库分发**，需自行放到仓库外（默认 `D:\DaChuang\`），
目录结构与下载说明见 [offline/datasets/README.md](./offline/datasets/README.md)。

| 数据集 | 模态 | 标签 | 在本项目中的角色 |
|---|---|---|---|
| EATD-Corpus（ICASSP 2022，中文） | 语音 + 中文转写 | SDS（≥53 判抑郁，30:132 不平衡） | 真实抑郁主轴 |
| CSEMOTIONS（Apache-2.0，中文） | 语音 + 中文文本 | 7 类情绪 | 语音/文本情绪 |
| FER2013 | 48×48 灰度人脸 | 7 类表情 | 图像模态 |
| AVDD-TCMI | 音频特征 + 人脸望诊信息 | 受试者级（临床确诊 / 筛查） | 音-图**强配对** |

**配对关系（论文/答辩必须如实说明）**

- 文本 ↔ 语音：EATD 的 `.wav` 与同名 `.txt`、CSEMOTIONS 每条音频与其文本，都是**真实同源配对**
- 图像 ↔ 文本/语音：FER2013 是纯图像集，按情绪语义挂接到记录上，属**弱配对**
  （`meta.fer.attach_mode` 已标注）
- 音频 ↔ 图像：只有 AVDD-TCMI 是同一受试者的**真实强配对**（HDS 临床确诊 / SDS 筛查两个子集）

> 同源关系由数据集适配器在构建记录时声明（`records.pairing_type`），引擎据此在监督矩阵里
> 把同源对提到强约束、其余走主题弱监督；`scripts/datasets/avdd_tcmi.py` 是 AVDD 的接入点。

引擎的配对训练要求同组记录模态集合一致，纯图像记录与「文本+语音」记录混在一起会让模态交集为空，
因此 FER2013 图像以弱配对方式挂接，这一点无法用实现绕过。

### 三档体验

| 档位 | 数据源 | 适用场景 |
|---|---|---|
| 开箱即用 | `backend/data/hashing/corpus.db`（随仓库发布，900 单元合成语料） | clone 即跑通链路、演示前端交互 |
| 真实语料 | `backend/data/hashing/real_corpus.db`（离线构建，不入库） | 真实中文语音 / 文本 / 人脸 / 面诊图的跨模态检索 |
| 指标复现 | 同上，跑评测脚本 | 复现 mAP / 跨模态类别一致率 / 效率 |

首次建立索引时，优先读取 `real_corpus.db`，缺失则回退到 `corpus.db`。已有 `index.db` 的环境会复用索引。
若要把已使用合成语料的环境切换到真实语料，先停止该环境的业务后端，把离线构建的 `real_corpus.db` 放到其 `backend/data/hashing/` 目录，再进入 `backend`，用该环境的 Python 运行 `python scripts/switch_to_real_corpus.py`。脚本会备份旧索引，保留本环境的新增单元及审核状态。重启后可在检索页面核对「数据来源 真实数据集」。

## 技术栈

### 前端

| 技术 | 版本 |
|---|---|
| React / React DOM | 19.2 |
| TypeScript | 5.9 |
| Vite | 7.3 |
| TailwindCSS | 4.2 |
| React Router | 7.13 |
| Recharts | 3.8 |
| Lucide React | 0.577 |
| Playwright（测试） | 1.64 |

### 后端

**主后端 `backend/`**：基于标准库 `ThreadingHTTPServer` 的轻量 HTTP 服务（不再使用 FastAPI + uvicorn）。
本地用 SQLite，线上跑 Cloudflare Workers + D1，同一套代码通过双模式数据访问层切换；
表结构变更由启动时的迁移守卫自动补齐，不使用 Alembic 迁移链。

**个人端 Agent `personal-backend/`**：FastAPI + Uvicorn，知识图谱存 Neo4j，
大模型走 OpenAI 兼容接口，无 Key 时降级为内置 Mock。

两个服务共同依赖 Python 3.11+、numpy + Pillow 多模态特征。

## 项目结构

```
DaChuang-FLCFZ/
├── backend/
│   ├── app/
│   │   ├── core/                 # 请求上下文、响应、鉴权
│   │   ├── db/                   # SQLite 访问层与迁移守卫
│   │   ├── engines/
│   │   │   ├── hashing/          # CMFH、特征通道化、同源分组监督、窗口模型池、多哈希表、跨模态桥
│   │   │   ├── multimodal/       # 文本 / 语音 / 图像特征
│   │   │   ├── rag/              # RAG 报告
│   │   │   └── agent/            # 研判与 Agent 能力
│   │   ├── handlers/             # auth / screening / retrieval / alerts / cases ...
│   │   ├── services/
│   │   ├── config.py
│   │   ├── main.py / server.py / router.py
│   ├── data/
│   │   ├── hashing/              # corpus.db 随仓库；real_corpus.db、索引、桥接权重本地生成
│   │   └── avdd_media/           # AVDD 面诊图（本地生成）
│   ├── scripts/                  # 语料构建、数据集下载、桥接训练、九格评测
│   │   └── datasets/             # 各数据集适配器（eatd / csemotions / fer2013 / avdd_tcmi）
│   ├── tests/                    # 冒烟与验收脚本
│   ├── worker/                   # Cloudflare Worker 部署代码与 D1 seed
│   ├── start.bat / start.sh
│   ├── requirements.txt
│   └── Dockerfile
├── personal-backend/             # FastAPI + Neo4j + LLM（对话 / 图谱 / 推理 / 推荐）
│   ├── app/api/v1/  app/services/  app/schemas/
│   └── start.bat
├── frontend/
│   ├── src/
│   │   ├── pages/                # 学生端页面
│   │   ├── admin/pages/          # 管理端页面
│   │   ├── components/           # 公共组件（含 AI 陪伴形象）
│   │   ├── services/             # API 封装
│   │   └── assets/
│   ├── scripts/                  # 单文件演示打包
│   ├── package.json
│   └── Dockerfile
├── docs/                         # PRD / API / 部署 / 开发记录
├── offline/datasets/             # 数据集存放说明（内容不入库）
├── 启动项目.bat / start_project.ps1 / stop_project.ps1
├── 配置大模型API.bat / configure_api.ps1
├── 启动本地环境.command / 启动本地环境-连后端.command   # macOS
├── docker-compose.yml
└── README.md
```

## 快速开始

### 环境要求

- Python 3.11+
- Node.js 18+（推荐 20 LTS）
- npm 9+
- 可选：Docker（Neo4j、容器化部署）

### 获取代码

仓库保留了完整开发历史，历史中包含早期提交的大模型文件，完整 `clone` 约 75MB。
只使用最新代码时建议**浅克隆**（约 5–8MB）：

```bash
git clone --depth 1 git@github.com:FLumine87/DaChuang-FLCFZ.git
```

需要查看历史提交时再执行 `git fetch --unshallow` 补全。

以下大文件不在最新代码中，首次使用前需补齐到 `backend/models/`：

| 文件 | 体积 | 获取方式 |
| --- | --- | --- |
| `bge-small-zh.onnx` | 约 91MB | `python backend/scripts/fetch_bge_model.py`，或从已部署环境拷贝 |
| `mobilenetv2-fer.onnx` | 约 8.5MB | 仅 `HASHING_IMAGE_FEATURE=cnn` 时需要 |

缺失时服务仍可启动：文本特征降级为 TF 275 维，检索精度下降，启动日志会提示。

### 一键启动（Windows，推荐）

双击 `启动项目.bat`，或：

```powershell
.\start_project.ps1             # 启动全部服务并打开浏览器
.\start_project.ps1 -NoBrowser  # 只起服务
.\start_project.ps1 -SkipAgent  # 只起主后端 + 前端
.\stop_project.ps1              # 停止
```

脚本会依次：补齐 Python 依赖、创建 personal-backend 的 venv 与 `.env`、判断 Neo4j 走本机还是 Docker、
首次灌入知识图谱种子、按端口等待服务就绪。已占用的端口会跳过；`:5173` 被占用时前端自动换端口。

| 服务 | 地址 |
|---|---|
| 前端 | http://localhost:5173 |
| 主后端 | http://localhost:8000 |
| 个人端 Agent | http://localhost:8001（自带 `/docs`） |
| Neo4j Browser | http://localhost:7474 |

前端默认连真实后端（`VITE_USE_MOCK=false`），接口失败会直接报错，不会静默回退演示数据。

### macOS

双击 `启动本地环境-连后端.command`（连真实后端）或 `启动本地环境.command`。

### 手动启动

```bash
# 主后端
cd backend
start.bat            # Windows
./start.sh           # Linux/macOS

# 个人端 Agent（可选）
cd personal-backend
uvicorn app.main:app --host 0.0.0.0 --port 8001

# 前端
cd frontend
npm install
npm run dev          # http://127.0.0.1:5173/
```

### 纯前端演示（不需要后端）

```bash
cd frontend
npm run dev:demo     # 内置演示数据
```

单文件演示版：`npm run build:single`。

### 演示账号

| 角色 | 账号 |
|---|---|
| 学生端 | `xiaoyu / 123456` |
| 管理端 | `adminer / admin`、`admin / admin123` |

## 配置

### 大模型 API（可选）

RAG 报告、AI 陪伴、推荐语、日常问询共用同一个 OpenAI 兼容接口。双击 `配置大模型API.bat`
（或 `.\configure_api.ps1`），按提示粘贴 Key 即可，内置 DeepSeek / 通义千问 / 智谱 GLM / OpenAI 预设。

- Key 只写入 `backend/.env` 与 `personal-backend/.env`，两个文件均已被 `.gitignore` 忽略
- 不配置也能跑通：相关功能自动降级为内置 Mock
- 还原离线模式：`.\configure_api.ps1 -RestoreOffline`

「我的档案 → 档案摘要」由主后端模型综合近 30 天量表与多模态记录、预警及近 30 天综合风险生成，相同证据会命中缓存。该功能有独立开关，不会开启其他个人端 RAG 外发：

```env
PERSONAL_ARCHIVE_SUMMARY_ENABLED=True
PERSONAL_ARCHIVE_SUMMARY_TIMEOUT=90
```

本地配置已开启；示例与生产模板默认关闭，完成授权和数据处理审查后再开启。模型不可用时会明确显示「规则摘要」，不会伪装成 AI 输出。

### 哈希引擎参数（`backend/.env`）

| 变量 | 默认值 | 说明 |
|---|---|---|
| `HASHING_USE_MOCK` | False | False = 真实 CMFH + 多哈希表 |
| `HASHING_USE_CORPUS` | True | 使用预构建语料库作为检索数据源 |
| `HASHING_CODE_LENGTH` | 64 | 哈希码长度 |
| `HASHING_BAND_BITS` | 8 | 每条位带的比特数 |
| `HASHING_PROBE_BITS` | 2 | 位带内探测翻转的比特数 |
| `HASHING_LAMBDA_S` | 0.6 | CMFH 中记录级相似度权重 |
| `HASHING_LAMBDA_STRONG` | 1.0 | 同源对（文↔音、音↔图）的强约束权重 |
| `HASHING_WINDOW_DAYS` | 122 | 时间窗跨度（天） |
| `HASHING_EPOCH` | 2025-08-01 | 时间窗起点 |
| `HASHING_TABLE_RHO_MIN` | 0.10 | 表的语义一致性下限 |
| `HASHING_TABLE_SIGMA_MIN` | 0.02 | 表的编码信息量下限 |
| `HASHING_BALANCE_MODALITIES` | True | 混合视图按模态轮转交错 |

完整参数见 [backend/.env.example](./backend/.env.example)。

## 语料构建与评测

```bash
cd backend

# 三模态真实语料（EATD + CSEMOTIONS + FER2013）
python scripts/build_real_corpus.py
python scripts/build_real_corpus.py --dataset eatd   # 其他取值：csemotions | fer | all

# 额外接入 AVDD-TCMI（音↔图真同源；需先下载解压到仓库外）
python scripts/build_real_corpus.py --dataset all --with-avdd
python scripts/download_datasets.py --dataset avdd    # 约 14.5 GB，走国内镜像

# 语料已存在、但要把图像特征换成 CNN 1280 维时刷新（约 35 秒，GPU）
# 图像特征后端默认 cnn；语料库不入版本库，首次拉取代码后必须刷一次，
# 否则重建索引得到的是旧特征（HOG 192 维），结果与本文档不一致。
python scripts/refresh_corpus_media_features.py --modality image

# 跨模态桥（文-图 / 音-图）
python scripts/build_bridges.py --pair text  --lambda-s 20
python scripts/build_bridges.py --pair audio --lambda-s 50

# 演示与评测
python scripts/demo_hashing.py        # 索引概览 + 三模态查询 + 动态增量
python scripts/eval_retrieval.py      # mAP / 跨模态类别一致率 / 效率 → data/hashing/eval_report.json
python scripts/eval_dynamic.py        # 动态增量与窗口融合
python scripts/eval_bridge_audio.py   # 音-图桥接
python scripts/eval_modality_matrix.py  # 九格（文/音/图 × 文/音/图）mAP@10
```

### 九格检索矩阵

`scripts/eval_modality_matrix.py` 在 4646 条记录上给出九个格子的 mAP@10。
当前评测口径：**每模态 300 条语料记录作查询、共 900 条**（`--query-source corpus
--sample 300`），相关性判据为主题集合 Jaccard ≥ 0.5。

引擎提供两套相关性判据，二者含义不同、不可混用：

- **原始标签**：直接用语料里记录的主题标签判相关；
- **统一标签**：先把跨数据集的主题归一到同一套标签（`app/engines/hashing/theme_taxonomy.py`）
  再判相关 —— CSEMOTIONS 与 EATD 等数据集的主题命名口径不同，不归一会把
  同语义的不同写法判成不相关。

**当前配置下的九格结果**（训练抽样上限 400 + 语音/图像查询主题路由）：

| 格子 | 统一标签 | 原始标签 | 纯哈希·统一标签 |
|---|---:|---:|---:|
| 文搜文 | 0.9575 | 0.9318 | 0.9739 |
| 文搜音 | 0.7414 | 0.5902 | 0.6503 |
| 文搜图 | 0.8261 | 0.6465 | 0.8026 |
| 音搜文 | 0.7386 | 0.5956 | 0.6651 |
| 音搜音 | 0.7334 | 0.5859 | 0.6899 |
| 音搜图 | 0.6767 | 0.5125 | 0.6026 |
| 图搜文 | 0.6573 | 0.4682 | 0.6306 |
| 图搜音 | 0.7937 | 0.5312 | 0.6049 |
| 图搜图 | 0.7635 | 0.5204 | 0.7446 |
| **九格均值** | **0.7654** | **0.5980** | **0.7072** |
| 文-音四格 | 0.7927 | 0.6759 | 0.7448 |
| 图像相关五格 | 0.7435 | 0.5358 | 0.6771 |

> 「纯哈希」列是关闭关键词重排、只用哈希码排序的结果，可与系统口径对照看重排的贡献。
> **图搜文有 69 条查询不可达**（这些记录来自 AVDD，没有文本视图，按标签永远找不到相关记录），
> 该格上限本身偏低。
> 评测产物：`backend/data/hashing/eval_c300_final_4ways.json`。

**通道化本身的效果**（更早一轮 653 条查询口径的评测，与上表口径不同、不可直接相加）：
九格均值 **0.3656 → 0.5207**（+42.4%）。提升主要来自**图像终于有了自己的投影矩阵**：
此前图像退出配对训练、单元的码是借来的，图像检索实为文本检索的镜像。
产物：`backend/data/hashing/eval_nine_grid_unified.json`。

> 训练抽样已改为**确定性**（同一份语料必然产出同一份索引），做 A/B 对比不再有
> ±2 点的随机波动，单次实验即可采信。

### 检索效率

单次检索平均 **43.8 ms**（P95 126.6 ms），候选占比 0.714，无全量回退。
产物：`backend/data/hashing/eval_report.json`。

> ⚠️ **`scripts/eval_retrieval.py` 是早期评测实现**，它直连 `engine.index.search()`
> 取候选，**不经过引擎当前的时间窗 / 探测桶 / 模态轮转逻辑**，因此它的
> T1/T2/T3 数字**不代表线上系统的真实检索路径**（实测同一索引下它报 T1 = 0.000，
> 而走引擎完整路径的 `eval_modality_matrix.py` 测得音搜文 0.5956、文搜音 0.5902）。
> **当前系统基线以上面的九格检索矩阵为准。**

## 部署

### 本地 / Docker

```bash
docker compose up -d
```

容器名固定为 `psych-screening-*`（见 `docker-compose.yml` 的 `name`），避免中文目录下 project name 为空。

### 线上

- 前端：构建后发布到 GitHub Pages（`npm run build`，产物在 `frontend/dist`）
- 后端：Cloudflare Workers + D1，使用 `uv build --wheel` 与 `pywrangler deploy`

自动部署工作流已移除，需手动执行；步骤与前置配置见 [DEVELOP.md](./DEVELOP.md) 与
[docs/DEPLOYMENT.md](./docs/DEPLOYMENT.md)。

## 文档

| 文档 | 内容 |
|---|---|
| [docs/PRD.md](./docs/PRD.md) | 产品需求 |
| [docs/API.md](./docs/API.md) | 接口说明 |
| [docs/DEPLOYMENT.md](./docs/DEPLOYMENT.md) | 本地 / Docker / 生产部署 |
| [docs/部署与模型准备.md](./docs/部署与模型准备.md) | **服务器要带哪些文件、各模型体积、换特征后端后的重建步骤、部署自检清单** |
| [docs/增量学习与旧码锚定_设计.md](./docs/增量学习与旧码锚定_设计.md) | 增量训练 + 旧码锚定 + backward 一致性体检的设计（让 MMPsy / 微博这类弱配对数据可用） |
| [DEVELOP.md](./DEVELOP.md) | 长期开发记录、决策与部署迁移 |
| [README-个人端部署指南.md](./README-个人端部署指南.md) | 个人端 Agent 部署 |
| [演示用户README.md](./演示用户README.md) | 演示账号与数据 |
| [offline/datasets/README.md](./offline/datasets/README.md) | 数据集目录与构建说明 |
| [docs/答辩演示方案.md](./docs/答辩演示方案.md) | 答辩演示流程 |

## 团队信息

### 参赛队伍

参赛队伍 **腾龙队** —— 范永鑫、张文震、黄婉琳

### 项目贡献者与开发历程

本项目由多人协作完成。下表按**代码变更量**降序排列，同一人若使用过多个 Git 身份
（如换机器、GitHub / Gitee 各注册一个）已归并为一行；参赛成员标注真实姓名。

| Git 作者 | 姓名 | 提交数 | 代码变更量 | 主要模块 |
|---|---|---:|---:|---|
| `drinkbeerbest` | **范永鑫** | 66 | +80,436 | 后端与业务接口 |
| `FLumine87` | — | 32 | +75,632 | 其他、前端 |
| `frontend-dev` | — | 150 | +68,718 | 其他、前端 |
| `gong` | — | 37 | +21,169 | 其他、前端 |
| `zwz` | **张文震** | 43 | +18,208 | 跨模态哈希检索（特征通道化、AVDD-TCMI 接入） |
| `epohopes` + `HWL` | **黄婉琳** | 2 | +14,262 | 个人端 Agent（personal-backend 后端 + AI 陪伴 + 3D 星空知识图谱） |
| `Star299662` | — | 2 | +4,182 | 前端、前端组件 |
| `ianmy7chen-hub` | — | 6 | +3,313 | 前端、后端 |
| `Destination08` | — | 2 | +1,826 | 前端、前端组件 |
| `frontend` | — | 1 | +1,041 | 前端、其他 |
| `gongjiaxuan885` | — | 3 | +176 | 个人端、前端 |

> **统计口径**：数据取自 `git log --all --no-merges --numstat`（含所有分支的非合并提交），
> 按作者邮箱归并同一人的多身份，统计文本行数、不含二进制文件。
> 由 `backend/scripts/collect_contributions.py` 生成，可随时重跑刷新
> （`python scripts/collect_contributions.py --check ../README.md` 可校验 README 是否过期）。
> **行数反映代码体量，不等于投入工时** —— 一次性生成的大文件、文档写作、调试排错
> 都不会体现为行数；提交次数反映的则是协作粒度。两者需一并阅读。

仓库完整历史保留了从「个人端 Agent」到「管理端工作台」再到
「动态跨模态哈希通道化」的演进过程，各阶段的技术决策与踩坑记录见 [DEVELOP.md](./DEVELOP.md)。

## 许可证

本项目仅供学习和研究使用。
