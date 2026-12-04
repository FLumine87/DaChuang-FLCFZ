# 五、测试与部署 · 核心版

> 技术文档「五、测试与部署」章节的精简正文（5.4 / 5.5 节）。
> 数据与步骤均取自本仓库真实脚本、配置与实测结果。

---

## 5.4 系统测试

5.2、5.3 节验证的是算法本身的有效性，本节补充系统级测试。测试环境与生产环境一致：Python 3.11（FastAPI + Uvicorn）+ Node.js 20，检索语料为真实数据集构建的 5876 条记录 / 16398 个单元，哈希码长 64 位、位带宽度 8、探测比特 2、语义权重 λ=0.6。

### 5.4.1 功能测试

功能测试由 5 组可重复执行的自动化脚本覆盖，所有写库用例均使用隔离的临时 SQLite 实例，不触碰演示库与生产数据。

**表 5.4-1 功能测试用例**

| 用例组 | 覆盖内容 | 执行脚本 |
|---|---|---|
| 核心链路冒烟 | 登录 → 鉴权 → 未授权拦截 → 跨模态检索 | `scripts/smoke_test.py` |
| 管理端工作流 | 个案列表、详情抽屉、状态流转、跟进记录 | `scripts/test_admin_workflow.py` |
| Agent 基础能力 | 证据包构建、引用校验 | `scripts/test_agent_foundation.py` |
| 预警研判 Agent | 研判结论生成、字段契约 | `scripts/test_warning_assessment_agent.py` |
| 端到端验收 | 管理端全流程 + 前端联调 | `scripts/run_admin_acceptance.py` |

端到端验收可完整复现「个人端提交筛查 → 管理端复核 → 预警处置 → 案例跟进」业务闭环。

### 5.4.2 检索性能测试

**表 5.4-2 检索质量与响应效率**

| 指标 | 数值 |
|---|---:|
| 主题相似记录 mAP@10（随机基线 0.1871） | 0.3641（**1.95 倍**） |
| 跨模态标签一致率 | 0.6075（随机先验 0.5237） |
| 平均检索延迟 / 95 分位 | 264.03 ms / 928.25 ms |
| 候选压缩比 / 全量回退率 | 0.7008 / 0.0 |

在三模态全量语料（5876 条记录、653 条查询）上，九格检索矩阵（文/音/图 查询 × 文/音/图 结果）平均精度 **0.5207**，其中「图查文」达 0.7629；同一记录文本↔语音编码后平均汉明距离 **27.48 / 64 位**，表明三模态在共享码空间内形成了实质性语义对齐。

**表 5.4-3 三模态九格检索矩阵（mAP@10）**

| 文搜文 | 文搜音 | 文搜图 | 音搜文 | 音搜音 | 音搜图 | 图搜文 | 图搜音 | 图搜图 | 均值 |
|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| 0.6264 | 0.3859 | 0.4875 | 0.6035 | 0.4043 | 0.4802 | 0.7629 | 0.4185 | 0.5171 | **0.5207** |

### 5.4.3 安全性与鲁棒性测试

**表 5.4-4 安全与鲁棒性测试项**

| 测试项 | 结果 |
|---|---|
| 越权访问拦截 | JWT 中间件统一拦截；口令 Passlib + Bcrypt 加盐哈希；令牌默认 30 分钟过期 |
| 外部模型调用 | `AGENT_ALLOW_EXTERNAL_LLM` 默认关闭，需显式开启并完成数据处理审查 |
| 隐私与审计 | 假名化标识（`AGENT_PSEUDONYM_KEY`），规则版本随记录落库可回溯 |
| 仓库密钥泄露 | 全历史扫描 `ghp_` / `sk-` / `AKIA` **零命中**；`.env` 仅入模板，真实值不入库 |
| 多数据集共存 | 模态集合 / 特征维度 / 图像内容域不同时，通道化后共存于同一监督矩阵，缺失模态按贡献 0 处理 |
| 增量写入 | 新增记录秒级可检索，无需全量重训 |

---

## 5.5 部署方案

### 5.5.1 部署架构

系统提供三级部署形态，共用同一套应用代码。

**图 5.5-1 三级部署架构**

```
本地开发：Vite(5173) ─proxy─► FastAPI(8000) ─► SQLite
私有化  ：docker compose up -d（backend python:3.11-slim / frontend node:20-alpine）
生产    ：GitHub Pages ─HTTPS─► Cloudflare Workers ─► D1 / R2
```

生产环境选用 Cloudflare Workers + D1，受免费计划 3 MiB 代码体积上限约束，后端 Worker 采用 `python_dedicated_snapshot` 标志，以内存快照加载依赖，绕过体积限制并降低冷启动开销。

### 5.5.2 环境准备与部署步骤

依赖清单见 `backend/requirements.txt` 与 `frontend/package.json`，构建真实语料另需 `pyarrow`、`pandas`；环境变量模板见 `backend/.env.example` 与 `frontend/.env.example`，复制为 `.env` 后填写；`SECRET_KEY` 与模型密钥经环境变量注入，生产用 `wrangler secret put` 写入，不落盘。四个真实数据集不入库，需自行放置于仓库外并离线构建语料。

```powershell
# 本地开发
cd backend && python -m venv venv && venv\Scripts\activate
pip install -r requirements.txt && copy .env.example .env && python -m app.main
cd ..\frontend && npm install && npm run dev

# 私有化部署
docker compose up -d && docker compose ps

# 生产部署
cd backend\worker && uv sync
npx wrangler d1 create mental-screening-db      # 创建 D1，填回 wrangler.toml
npx wrangler secret put SECRET_KEY
npx wrangler secret put DEEPSEEK_API_KEY
uv run pywrangler deploy
cd ..\..\frontend && npm run build               # 前端发布至 GitHub Pages

# 检索语料构建
cd backend && python scripts/build_real_corpus.py --dataset all --with-avdd --queries 280
```

Compose 固定项目名 `psych-screening`，避免仓库位于中文目录时因目录名推导为空而报错；上传文件由 `uploads_data` 命名卷持久化。仓库已移除自动部署工作流，`push` 到 `main` 不再触发发布，线上版本按上述命令手动发布以防误推覆盖。

### 5.5.3 部署验证

**表 5.5-1 部署验证清单**

| 序号 | 验证项 | 期望结果 |
|---|---|---|
| 1 | `GET /api/retrieval/index-stats` | 返回索引规模，`source` 为 `corpus-real`（真实语料）或 `corpus-fallback`（兜底） |
| 2 | 未认证令牌调用受保护接口 | 返回 401 / 403，不泄露业务数据 |
| 3 | 任一模态发起跨模态检索 | 返回结果并附命中主题、查询码、候选数、探测桶数等可解释信息 |
| 4 | 新增记录后立即检索 / 重启后复查 | 可命中且无需重训；索引规模一致，模型从 `hashing_state.json` 正确恢复 |

### 5.5.4 数据更新与运维

单条新增筛查记录写入数据库后由引擎即时编码入索引，秒级生效且无需重训；窗口内样本累积超上限时在下一时间窗训练中自动纳入；新增数据集接入则走标准适配器重建语料并重训。

异常处置遵循既定路径：发布后接口异常执行 `git revert` 后重新发布，Worker 运行时异常执行 `wrangler deployments rollback` 回滚，索引或模型异常时删除 `index.db` 与 `hashing_state.json` 由重启后自动重建，语料构建失败时保留上一份可用 `real_corpus.db`、缺失时引擎自动回退随仓库发布的合成语料以保证服务不中断；数据安全事件则将 `AGENT_ALLOW_EXTERNAL_LLM` 置为 `false` 关闭外部调用并轮换 `SECRET_KEY` 与 `AGENT_PSEUDONYM_KEY`。

> 通道化升级后投影矩阵键由模态名变为「模态@特征维度」，旧版 `hashing_state.json` 与 `index.db` 不兼容，须删除以触发重训。另：训练抽样未固定随机种子，同配置两次重训存在约 ±2 个百分点波动，做算法对照实验前应固定种子。
