# 项目开发记录（DEV LOG）

> 本文档是「心理筛查预警系统」的**长期开发记录**，不只是当前部署迁移的任务记录：
> 它持续承载项目的调研结论、决策记录、实施计划、代码改动，以及过程想法与预留改进方向。
> 后续所有开发活动（新功能、重构、修复、部署变更等）都统一在此按日期追加，作为项目历史留档。
>
> 当前专项：**部署迁移**（本地/Docker → GitHub Pages 前端 + Cloudflare Workers 后端），详见「三 ~ 四」章节。
>
> **维护约定**：本文档是活文档，长期伴随项目。**每次开发活动**（迁移、新功能、修复、重构、决策变更）都须在「五、开发日志」追加记录（注明日期）；若改动涉及长期方向，同步更新对应章节。

---

## 一、文档状态总览

> 以下为**当前专项（部署迁移）**的进度；其他开发任务的记录统一见「五、开发日志」。

| 阶段 | 状态 |
|------|------|
| 项目现状调研 | ✅ 已完成 |
| Cloudflare 适配可行性调研 | ✅ 已完成 |
| 方案讨论与决策 | ✅ 已确定（2026-08-19；FastAPI → 轻量 Python Worker 方向调整） |
| 后端代码适配 | ✅ 完成（轻量化：去 FastAPI/Pydantic/SQLAlchemy，纯标准库） |
| 后端部署（Cloudflare Worker） | ✅ 已部署 https://mental-screening-api.787249795.workers.dev（gzip ~75 KiB，免费额度；版本 v1.0.1） |
| 后端功能验证 | ✅ 登录/注册/仪表盘/检索/个人端均正常（曾踩 D1 async、datetime 绑定、wheel 版本缓存坑，均已修复） |
| 前端 GitHub Pages 部署 | ✅ 已部署 https://flumine87.github.io/DaChuang-FLCFZ/（HashRouter，深层路由不再 404） |
| 前端功能验证 | ✅ 页面/登录/功能正常 |
| 国内裸连（workers.dev 被墙） | ⏳ 待解决（方案：EdgeOne 免费版 / 自定义域名，需域名） |

---

## 二、项目现状（调研结论）

### 2.1 技术架构

Monorepo，前后端分离：

```
DaChuang-FLCFZ/
├── backend/                     # Python FastAPI 后端
│   ├── app/
│   │   ├── api/v1/             # 9 个 API 模块
│   │   ├── core/               # 异常、统一响应、安全(JWT/bcrypt)
│   │   ├── db/                 # SQLAlchemy ORM + SQLite
│   │   ├── engines/            # 核心引擎（哈希检索 / 多模态 / RAG）
│   │   ├── schemas/            # Pydantic 模型
│   │   ├── services/           # 业务服务层
│   │   ├── config.py           # pydantic-settings 配置
│   │   └── main.py             # FastAPI 入口
│   ├── alembic/                # 数据库迁移
│   ├── data/retrieval_seed.db  # 检索语料种子库（约500条）
│   ├── uploads/                # 上传文件（本地磁盘）
│   ├── Dockerfile / start.sh / start.bat
│   └── requirements.txt
├── frontend/                    # React 19 + Vite 7 + TS 前端
│   ├── src/                    # 页面、组件、服务层、Mock 数据
│   └── vite.config.ts          # 开发代理配置
├── docs/                        # PRD / API / DEPLOYMENT 文档
└── docker-compose.yml           # 本地 Docker 一键部署
```

### 2.2 技术栈明细

| 部分 | 技术 | 版本 | 说明 |
|------|------|------|------|
| 前端 | React / TypeScript / Vite | 19.x / 5.x / 7.x | Tailwind 4、React Router 7（BrowserRouter）、axios、Recharts |
| 后端 | Python / FastAPI | 3.11+ / 0.115.x | SQLAlchemy 2.0、Alembic、Pydantic 2、python-jose、passlib[bcrypt] |
| 数据库 | SQLite | - | 本地文件 `data/dev.db` + 种子库 `data/retrieval_seed.db` |
| 检索 | 本地 TF-IDF | - | 位于 `deepseek_rag_engine.py`，零依赖标准库实现 |
| 哈希引擎 | 纯 Python CMFH + LSH | - | 可选 numpy 加速，状态持久化到本地 JSON |
| 多模态 | Mock 处理器 | - | CLIP/Whisper 未实现，占位 |
| RAG 生成 | DeepSeek（urllib 调用） | - | 已实现；无 Key 时自动降级 Mock 报告 |

### 2.3 前端已有的云化友好设计（调研发现）

- [http.ts](../frontend/src/services/http.ts) 已支持 `VITE_API_BASE_URL`（生产后端地址注入）、`VITE_USE_MOCK`（Mock 开关）、`VITE_DEV_PROXY_TARGET`（开发代理）。
- 存在完整 Mock 数据层（`mockApi.ts` + `mockData.ts` + `mockAuth.ts`），可脱离后端纯静态演示。
- 路由原使用 `BrowserRouter`，GitHub Pages 子路径部署会刷新 404 → 已切换 `HashRouter`（见「五、开发日志」2026-08-20）。

---

## 三、迁移目标与决策记录

### 3.1 迁移目标

- **前端** → GitHub Pages（静态构建，全球 CDN）
- **后端** → Cloudflare Workers（serverless，免运维）
- **原则**：只做适配、**零功能新增**；已实现功能全量搬上云，未实现功能保持占位。

### 3.2 决策记录（2026-08-19 确定，当晚方向调整一次）

| # | 决策点 | 结论 | 理由 |
|---|--------|------|------|
| 1 | 后端计算层 | **A. Python Workers（FastAPI 保留）**（初始方案） | 免费额度（10万请求/天）；FastAPI 代码可保留；无需 TS 重写 |
| 1' | 后端计算层 | **A'. 轻量 Python Worker（去 FastAPI，纯标准库手写 API/数据层）**（最终方案） | 免费计划 3MB(gzip) 体积限制放不下 FastAPI+SQLAlchemy（pydantic-core 单文件 4MB）；保留 Python 引擎/业务，API+数据层标准库手写，gzip 仅 ~75 KiB（详见「五、开发日志」2026-08-19 方向调整条目） |
| 2 | 向量检索 | **本期不做 Vectorize（纯适配）** | 用户明确：当前不做任何功能新增；仅预留改进方向 |
| 3 | 前端部署位置 | **GitHub Pages，前后端分开** | 符合用户最初设想 |
| 4 | 功能范围 | **纯适配，零新增** | 已实现全量改造，未实现保持占位（Mock） |

### 3.3 备选方案留档（讨论过程中评估过，最终未选）

| 方案 | 做法 | 优点 | 缺点 | 结论 |
|------|------|------|------|------|
| B. Cloudflare Containers | 现有 Dockerfile 直接 `wrangler containers deploy` | 代码改动最小，numpy 无压力 | 需付费计划（$5/月起）；磁盘临时仍需 D1/R2 | 备选，后续若 Python Worker 受限可切换 |
| C. Cloudflare Tunnel | cloudflared 隧道暴露本机 FastAPI | 零改动 | 机器需常开，不算真正部署在云 | 仅作应急 |
| D. Mock 演示 | 前端纯静态 + VITE_USE_MOCK | 零后端改动 | 无真实后端 | 前端离线演示可用 |

---

## 四、迁移实施计划（将推进）

> 按执行顺序排列，每个任务完成后更新「五、开发日志」。

### 4.1 后端适配（Cloudflare Python Worker）

**技术选型**
- 运行时：Cloudflare Python Workers（Pyodide，Python 3.12+），`python_workers` 兼容标志
- 工具链：`uv` + `workers-py`（pywrangler），`wrangler` 部署
- 入口：`WorkerEntrypoint` + `asgi.fetch(app, request, env)` 包装现有 FastAPI

**改造清单**

| # | 模块 | 改动 | 类型 |
|---|------|------|------|
| 1 | 新增 Worker 项目骨架 | `pyproject.toml`、`wrangler.toml`、`src/entry.py` | 适配 |
| 2 | 数据层 [session.py](backend/app/db/session.py) | SQLite engine → D1（`sqlalchemy-cloudflare-d1` dialect `create_engine_from_binding`）；ORM 模型不动 | 适配 |
| 3 | 种子数据 | `retrieval_seed.db` → D1（`wrangler d1 execute --file`） | 适配 |
| 4 | 上传 [upload.py](backend/app/api/v1/upload.py) | 本地磁盘 → R2 对象存储（multipart 流式） | 适配 |
| 5 | 检索 [deepseek_rag_engine.py](backend/app/engines/rag/deepseek_rag_engine.py) | 保留现有 TF-IDF 检索，原样适配 | 适配 |
| 6 | RAG 生成 | DeepSeek urllib 调用 → 适配 Worker 网络环境（验证 urllib 或改用 fetch） | 适配 |
| 7 | 认证 [security.py](backend/app/core/security.py) | bcrypt/JWT 验证 Pyodide 兼容性，不兼容换等效纯 Python 实现 | 适配 |
| 8 | 哈希引擎 | 代码保留；验证免费额度 10ms CPU 限额，超限走 Mock/降级路径 | 适配/降级 |
| 9 | CORS [main.py](backend/app/main.py) | 放行 GitHub Pages 来源 | 适配 |
| 10 | 密钥 | DeepSeek Key、JWT Secret 放 Cloudflare Secrets / vars | 配置 |

### 4.2 前端适配（GitHub Pages）

| # | 改动 | 说明 |
|---|------|------|
| 1 | `vite.config.ts` | 配置 `base`（计划用相对路径 `./`，实现仓库无关） |
| 2 | SPA 路由兜底 | 新增 `public/404.html`（复制 index.html），解决 BrowserRouter 刷新 404 |
| 3 | API 地址 | 构建时注入 `VITE_API_BASE_URL=https://<worker>.workers.dev` |
| 4 | GitHub Actions | 新增 workflow：`npm ci && npm run build` → `actions/deploy-pages` 发布 |

### 4.3 部署配置

- GitHub Actions 中后端部署：`cloudflare/wrangler-action`（需 `CLOUDFLARE_API_TOKEN` + `CLOUDFLARE_ACCOUNT_ID` secrets）
- D1 / R2 / Vectorize（预留）资源在 Cloudflare Dashboard 或 wrangler CLI 创建
- 域名：暂按 `*.workers.dev` 默认域名，后续可绑自定义域名（改进方向）

### 4.4 里程碑

> 全部完成（2026-08-20）。实际落地按「方向调整」走轻量 Python Worker（去 FastAPI，见「五、开发日志」2026-08-19/20 记录），原 M1 的 asgi 桥接与 M3 的 R2 上传适配已被取代（上传为 503 占位，待 R2 激活）。

- [x] M1：Worker 最小骨架跑通（轻量路由 + D1 binding，替代 asgi/FastAPI 验证）
- [x] M2：D1 数据层适配（database.py 双模式）+ 建表 SQL 执行（wrangler d1 execute）
- [x] M3：检索/RAG 适配（TF-IDF 保留；上传 503 占位，R2 激活后恢复）
- [x] M4：前端 GitHub Pages 适配（HashRouter + VITE_BASE_PATH）+ Actions
- [x] M5：联调 + 上线验证（云端全功能通过，v1.0.1）

---

## 五、开发日志（长期改动记录）

### 2026-11-13 · 修复解压目录中的大模型配置向导

- Windows PowerShell 5.1 中，Git 在解压目录探测工作树时写入 stderr，原脚本会在显示服务商选择前退出。现在按 Git 退出码处理；普通解压目录检查根目录的 `.gitignore`，Git 工作树仍由 Git 核对 `.env` 是否可安全写入。
- 团队的移动云网关默认会把思考过程计入输出额度，原额度可能截断个案草案的 JSON。该网关现在显式关闭思考并提高草案输出上限，证据引用校验保持不变。

### 2026-11-12 · 管理端研判与处置整合

- 侧栏统一为「预警研判与处置」，含群体研判、预警队列、随访处置和协作记录。旧研判和预警链接保留参数并跳转至预警队列；关联已完成筛查的预警可打开个案档案。
- 群体统计、预警等级和任务草案沿用原规则。内置合成个案可按需生成 DeepSeek 复核摘要、核对要点与可追溯的证据引用；失败时仍保存规则研判。业务个案不调用外部模型。
- 本地运行根目录的 `配置大模型API.bat`，选择 DeepSeek 并输入团队 Key，重启主后端；确认 `ENABLE_MOCK_ENGINES=False` 和 `DEEPSEEK_MODEL`。第三方网关按其模型 ID 配置。
- 开关在「账号设置 → 智能研判模型」（仅管理端）：默认开启，状态存 `agent_model_settings` 表，`AGENT_DEMO_DEEPSEEK_ENABLED` 只作为首次运行的默认值。关闭后个案研判只走规则。
- 验收：预警研判与处置 → 合成演示数据 → 启动群体研判 → 查看档案 → 运行个案研判。成功后会显示「DeepSeek 复核草案」，重新打开个案可回看。未配置、超时或输出校验失败时保留规则结果。

> **所有开发活动**（含部署迁移专项）在此按日期追加，长期累积；新记录加在表格末尾。
> 建议每次记录包含：日期、变更内容、涉及文件、备注（含决策理由与回退路径）。

| 日期 | 变更内容 | 涉及文件 | 备注 |
|------|---------|---------|------|
| 2026-08-19 | 完成项目调研与 Cloudflare 适配可行性分析 | - | 未改代码，仅文档与决策 |
| 2026-08-19 | 创建本文档（前身为 MIGRATION.md 项目迁移文档，并入后定位为长期开发记录） | DEVELOP.md | 建立开发记录基线 |
| 2026-08-19 | 文档定位扩展为长期开发记录：迁移仅为当前专项，后续所有开发活动统一按日期记录 | DEVELOP.md | 「五、改动记录」更名「五、开发日志」，更新引言与维护约定 |
| 2026-08-19 | 双模式运行时层：新增 `runtime.py`（is_worker/绑定注入）；`config.py` 支持 Worker vars/secrets 注入与 R2 配置 | app/core/runtime.py（新增）、app/config.py | 本地行为完全不变，Worker 走适配路径 |
| 2026-08-19 | 数据层 D1/SQLite 双模式：engine/session 工厂懒加载，Worker 下经 `sqlalchemy-cloudflare-d1` 走 D1 binding | app/db/session.py | `SessionLocal()` 调用方式保持兼容 |
| 2026-08-19 | main.py 适配：Worker 下跳过 uploads 目录创建与哈希引擎预热、不挂载 /uploads 静态目录 | app/main.py | CORS 保持不变 |
| 2026-08-19 | 密码哈希统一 `pbkdf2_sha256`（passlib 纯 Python，Pyodide 可用），verify 兼容旧 bcrypt 哈希 | app/core/security.py | 新哈希格式 `$pbkdf2-sha256$`；云端/本地凭据均可验证 |
| 2026-08-19 | 上传接口 R2 双模式：Worker 写入 R2（binding UPLOADS），本地仍写磁盘；返回路径兼容 | app/api/v1/upload.py | 多模态 Mock 处理器保持原调用 |
| 2026-08-19 | RAG 网络调用去线程化：移除 `asyncio.to_thread`（Pyodide 无线程），Worker 下改用 JS fetch | app/engines/rag/deepseek_rag_engine.py | payload 与本地 urllib 完全一致 |
| 2026-08-19 | 哈希引擎 Worker 下降级 Mock（免费 CPU 限额 + 状态无法持久化），留改进方向注释 | app/engines/__init__.py | 本地真实引擎不受影响 |
| 2026-08-19 | Cloudflare Worker 骨架：pyproject.toml（Pyodide 最小依赖集）、wrangler.toml（D1/R2/vars/secrets）、src/entry.py（asgi 桥接 + 引导） | backend/pyproject.toml、backend/wrangler.toml、backend/src/entry.py（均新增） | D1/R2 资源 ID 待创建后填入 |
| 2026-08-19 | D1 建表 SQL（由 alembic 001_init 转译）与本地 SQLite → D1 种子数据导出脚本 | backend/worker/seed/schema.sql、backend/scripts/export_d1_seed.py（均新增） | 密码哈希 pbkdf2 生成，Worker 可验证登录 |
| 2026-08-19 | 前端 GitHub Pages 适配：vite `base` 支持 VITE_BASE_PATH 注入、React Router basename 联动、构建后生成 404.html SPA 兜底、.env.production 占位 | frontend/vite.config.ts、frontend/src/main.tsx、frontend/package.json、frontend/.env.production | BrowserRouter 保留，子路径刷新不 404 |
| 2026-08-19 | .gitignore 补充 wrangler 本地状态与 D1 种子导出排除 | backend/.gitignore | 避免敏感数据入库 |
| 2026-08-19 | 云端资源：创建 D1 数据库 `mental-screening-db`（ID `3323979e-4a7d-4246-80ef-458a3ce356d0`，区域 WNAM）并填入 wrangler.toml | backend/wrangler.toml | 部署前置完成 |
| 2026-08-19 | R2 未激活处理：Dashboard 未激活 R2（API code 10042），暂注释 wrangler.toml 的 r2_buckets；upload.py 在 Worker 下检测到 UPLOADS 绑定缺失时返回 503 明确提示 | backend/wrangler.toml、backend/app/api/v1/upload.py | 仅影响「文件上传」接口，其余功能不受影响；激活后取消注释 + 创建 bucket 即可恢复 |
| 2026-08-19 | **方向调整（重大）**：免费计划 3MB(gzip) 体积限制放不下 FastAPI+SQLAlchemy（pydantic-core 单文件 4MB），决策放弃 FastAPI 技术栈 → 轻量 Python Worker | - | 讨论确认：B 方案「保留 Python 引擎/业务，API+数据层改标准库手写」 |
| 2026-08-19 | **后端轻量化改造**：config 去 pydantic-settings；JWT 自实现 HS256（去 jose）；数据层 `app/db/database.py`（sqlite3 本地 / D1 Worker 双模式，内嵌建表 SQL）；services 原生 SQL；`app/handlers/` 手写路由 handler（替代 FastAPI 装饰器）；`app/router.py` 路由分发；`app/server.py` 本地标准库 HTTP 服务器 | app/config.py、app/core/*、app/db/database.py、app/services/*、app/handlers/*、app/router.py、app/server.py | 引擎（哈希/RAG/多模态）全保留；上传暂 503 占位（multipart 解析待 R2 激活后实现） |
| 2026-08-19 | 删除旧 FastAPI 模块：app/api/、app/db/models/、app/schemas/、app/db/session.py、alembic/、旧 init_data.py 与 scripts | - | 由 handlers/database.py 替代；本地初始化改 `scripts/init_local_db.py` + `scripts/smoke_test.py` |
| 2026-08-19 | **部署成功（免费额度）**：Worker 打包仅 backend wheel（纯标准库），Total Upload 271.77 KiB / gzip 73.63 KiB，远低于 3MB 限制；部署至 https://mental-screening-api.787249795.workers.dev | backend/worker/（entry.py 手动路由、pyproject 仅 wheel 依赖） | 本地冒烟测试通过（登录/鉴权/401/检索/个人端）；云端接口待浏览器验证 |
| 2026-08-19 | **云端登录/注册超时修复**：Python Worker 的 D1 binding 是异步 API（官方示例 `await env.DB.prepare(...).run()`），原实现未 await 导致请求挂起。数据层新增 async 版（query_a/query_one_a/execute_a/init_db），services 与 handlers 全链路 async 化 | app/db/database.py、app/services/*、app/handlers/*、worker/src/entry.py | 本地 sqlite3 同步路径保留（引擎播种/脚本用）；重新部署 Version b1fffce5 |
| 2026-08-19 | 前端修复：VITE_API_BASE_URL 写死 worker 地址 + workflow 默认值回退（避免空变量覆盖）；VITE_BASE_PATH=/DaChuang-FLCFZ/ 固定（子路径部署资源加载） | frontend/.env.production、.github/workflows/deploy-frontend.yml | 登录/注册请求已正确发往 workers.dev |
| 2026-08-20 | **仪表盘 500 修复**：D1 bind 不接受 Python datetime 对象 → database.py 新增 `_norm_params` 统一转字符串；admin/dashboard 统计改 GROUP BY + JOIN 一次查询（D1 调用 ~35 次降到 7 次）；backend wheel 版本 bump 1.0.1 强制重新打包（uv/pywrangler 按版本跳过缓存，不 bump 则云端一直跑旧代码） | backend/app/db/database.py、backend/app/handlers/admin.py、backend/app/handlers/dashboard.py、backend/pyproject.toml | 云端 dashboard 恢复；本地 smoke_test 全绿 |
| 2026-08-20 | **前端深层路由 404 修复**：BrowserRouter → HashRouter（GitHub Pages 子路径部署无服务器端 SPA 兜底，/auth 等刷新必 404） | frontend/src/main.tsx | 访问 `.../DaChuang-FLCFZ/#/auth` 不再 404；URL 带 # 前缀 |
| 2026-08-20 | **全量功能验证通过**：登录/注册/仪表盘/检索/个人端/管理端云端+本地均正常；前端已上线 GitHub Pages，后端 v1.0.1（gzip ~75 KiB，免费额度） | - | 部署迁移专项完成 |
| 2026-08-20 | **国内裸连遗留（用户明确先不解决）**：workers.dev 域名在国内被墙，需梯子才能访问后端；备选方案 EdgeOne 免费版（含大陆节点，需已备案域名 + 腾讯云注册/兑换码）或前后端绑自定义域名 | - | 不影响已上线功能；解决时需用户提供域名 |
| 2026-09-22 | **动态跨模态哈希检索完整落地（模拟数据阶段）**：① 新增模拟多模态语料生成器（300 记录 × 文本/图像/语音三视图，词汇互不重叠，含主题/风险/时间窗标注，写入 `backend/data/hashing/corpus.db`）；② 索引层重写为「时间窗 × 位带」多哈希表（64 位码切 8 位带，位带内探测 2 比特 → 汉明半径 16 内不漏召回；每窗口独立评估 σ 信息量 / ρ 语义一致性，弱表淘汰）；③ 引擎改为**单元级索引**（记录×模态视图为单元，共享同一码）+ 配对三模态训练 + **非对称距离排序**（查询端连续向量 · 库端 ±1 码）+ explain 可解释字段；④ 特征改为「TF 哈希桶 ⊕ 主题语义向量」复合特征（跨模态共享语义桥，权重 0.35）；⑤ 新增 `scripts/demo_hashing.py`（一键演示）、`scripts/eval_retrieval.py`（mAP/Recall/随机基线/权重扫描/码空间诊断）；⑥ 前端检索页新增检索范围筛选、跨模态与"为什么相似"展示，停用未接通的语音/图像上传按钮 | backend/scripts/generate_retrieval_corpus.py、backend/scripts/demo_hashing.py、backend/scripts/eval_retrieval.py（新增），backend/app/engines/hashing/{engine,multi_table_index,cmfh,features,mock_engine}.py、backend/app/config.py、backend/app/handlers/{retrieval,personal,admin}.py、frontend/src/{pages/Retrieval.tsx,services/mockApi.ts,data/mockData.ts} | 实测（合成语料，80 条查询）：mAP@10 0.844，随机基线 0.196（提升 4.29×），跨模态目标 mAP 图像 0.503 / 语音 0.519，平均检索 4.5ms。**口径限制**：语料为模板生成、相关性由主题重叠定义，指标只用于链路验证与相对比较，不能作为论文绝对结论；真实性能需接入真实配对多模态数据后重测 |
| 2026-09-22 | 检索结果脱敏与返回契约统一：引擎新增 `deidentify()`，命中项统一经 `to_frontend_hit()` 输出（camelCase + explain），学生端/管理端/分析端共用；新增 `GET /api/retrieval/index-stats`（索引规模、码长、时间窗表健康度） | backend/app/engines/hashing/features.py、backend/app/handlers/retrieval.py、backend/app/handlers/__init__.py | 仍待办：`screenings` 表缺 `user_id`，学生端检索尚未做归属作用域过滤（需与账号模块对齐后实现） |
| 2026-09-22 | 哈希引擎状态文件治理：状态版本升到 3 并校验特征维度（维度变化自动重建，避免"全零码"静默失效）；状态 JSON 精简（去掉重复文本字段，1.49MB → 1.29MB）；`hashing_state.json` 加入 .gitignore、`corpus.db` 放行入库 | backend/app/engines/hashing/engine.py、backend/.gitignore、backend/.env.example | 已跟踪的旧状态文件需 `git rm --cached backend/data/hashing/hashing_state.json` 后提交 |
| 2026-09-30 | **检索模块接入真实数据集（跨模态检索落地）**：原实现只有文本模态、且依赖 AI 模拟语料。本次① 新增真实图像/语音特征提取 `real_features.py`（图像 192 维：8×8 强度 + 4×4×8 无符号 HOG；语音 64 维：20 MFCC 均值/标准差 + 16 一阶差分 + 8 韵律含 F0 统计；仅 numpy + Pillow，无 librosa/onnx）；② 新增 `scripts/build_real_corpus.py` 依据仓库外真实数据集「同类别配对」构建 `real_corpus.db`（300 记录 × 3 模态 = 900 单元，离线预抽取媒体特征）；③ 引擎支持真实媒体查询（base64 上传 → 临时文件 → 特征）、结果内联缩略图（图像灰度图 / 语音梅尔频谱）、`corpus_meta` 持久化（重启后仍显示数据来源）；④ 新增 `query_media.py` 处理 base64 解码与临时文件生命周期 | backend/app/engines/hashing/{real_features.py,query_media.py}（新增）、backend/app/engines/hashing/engine.py、backend/scripts/build_real_corpus.py（新增）、backend/app/config.py | 数据集三模态仅有风险类别级对齐，无被试级身份配对 → 检索在「类别/主题」层成立，「同一被试」层不可辨识（评测 T1 体现，属数据集限制） |
| 2026-09-30 | **跨模态结果可见性修复（模态轮转交错）**：真实语料下同模态码天然更相近，纯全局排序使文本查询 top-k 被文本单元占满（实测 top-24 全为文本），跨模态命中进不了结果页。引擎混合视图改为「各模态各取 top-k 再轮转合并」，保证每个模态都有代表进入结果页；新增开关 `HASHING_BALANCE_MODALITIES`（置 False 回到纯相似度排序，供对照实验） | backend/app/engines/hashing/engine.py、backend/app/config.py、backend/.env.example | 指定 `modality_filter` 时仍走全局排序；候选/探测桶按各模态累加，避免展示单模态局部统计 |
| 2026-09-30 | **前后端检索接口打通**：后端 `perform_search` 支持图像/语音 base64 查询（`media_base64` + `media_name`，兼容 `media`），异常路径也清理临时文件；`search` 返回 `index` 过程信息（查询码、命中主题、候选数、探测桶、`data_source`、`dataset`）；前端检索页启用图像/语音上传、本地预览、结果媒体缩略图与「真实数据」来源标识 | backend/app/handlers/retrieval.py、backend/app/handlers/{personal,admin}.py、frontend/src/pages/Retrieval.tsx、frontend/src/services/mockApi.ts、frontend/src/data/mockData.ts | 学生端/管理端/分析端共用 `to_frontend_hit()` 统一 camelCase 返回契约 |
| 2026-09-30 | **评测脚本适配真实语料**：`eval_retrieval.py` 新增 T3（跨模态类别一致率 vs 先验）与查询模态分析，区分 T1（同一被试，数据集不可辨识）/ T2（主题相似）/ T3（跨模态类别一致性）三类指标。实测（300 记录 / 120 查询）：T2 mAP@10 0.945（随机基线 0.782，提升 1.21×）；T3 跨模态类别一致率 0.70 vs 先验 0.498（提升 1.40×）；平均检索 13.3ms、p95 65.4ms | backend/scripts/eval_retrieval.py、backend/data/hashing/eval_report.json | 结论只用于链路验证与相对比较（相关性由主题重叠定义），非论文绝对指标 |
| 2026-09-30 | **文档与配置更新**：README 新增「动态跨模态哈希检索（真实数据集）」章节（三档体验、语料构建、指标复现、索引行为）；`.env.example` 补充 `HASHING_BALANCE_MODALITIES` / `HASHING_CORPUS_DB` / `HASHING_FALLBACK_CORPUS_DB` 说明 | README.md、DEVELOP.md、backend/.env.example | 三档：档0 合成语料开箱即用 / 档1 真实语料跨模态 / 档2 指标复现；真实数据不入库，引擎缺失时自动回退 |
| 2026-11-17 | **管理端 AI 深度嵌入（个案 + 群体）**：① 新增 `agent_ai.py`，把问卷历史与多模态材料摘要构造为去标识化证据包（移除姓名/电话/证件号/邮箱/案例编号/文件名，自由文本做 PII 掩码），调用 DeepSeek 生成个案草案（观察/多模态说明/风险点/建议/证据引用）；② 群体研判在规则统计后自动生成 AI 总结（总体/关键发现/异常/院系关注/建议/局限），随 run 持久化；③ 模型开关改为管理端总闸（账号设置 → 智能研判模型），新增 `AGENT_AI_*` 参数；④ 新增 `agent_model_calls` 调用审计（只存元数据）；⑤ 前端新增 AI 群体卡片、个案 AI 卡片与多模态证据展示，账号设置文案同步 | backend/app/services/{agent_ai.py（新增）,agent_model.py,agent_individual.py,agent_workspace.py}、backend/app/config.py、backend/.env.example、backend/tests/{test_agent_ai.py（新增）,test_agent_workspace.py}、frontend/src/services/workspaceApi.ts、frontend/src/admin/pages/{AgentWorkspaceV2.tsx,agent-workspace.css}、frontend/src/pages/AccountSettings.tsx、docs/AGENT_FOUNDATION.md | 模型失败/超时/JSON 不合法一律降级为规则结果；AI 不改预警等级、不自动建任务。验证：`python -m unittest tests.test_agent_ai tests.test_agent_workspace -v`（23 项通过）、`npm run build` 通过 |
| 2026-10-07 | **管理端仪表盘、预警、案例闭环**：统计由数据库聚合；预警支持筛选、分页、详情、分配、顺序处置与审计；案例按账号关联筛查/预警并生成时间线，可更新状态和记录跟进；个人自助作答由服务端复算；修复公开注册提权、跨用户数据可见与异步漏 await；前端补加载、空态、错误、演示数据标识及重复提交防护 | backend/app/{db,handlers,services}、backend/worker/seed、frontend/src/{admin,components,pages,services}、backend/scripts/test_admin_workflow.py、docs/ADMIN_CONSOLE_GUIDE.md | 仅本地隔离分支与临时数据库验证，尚未推送/部署；既有 D1 须先执行一次 003 迁移，旧记录 user_id 为空时不按姓名强行关联 |
| 2026-11-07 | **检索用于筛查的闭环与统一评估**：检索页置顶本人结论、采用依据、追问、量表和复核入口；保存同一记录并支持历史恢复；症状查询替代姓名查询；拆分情绪与SDS标签；本人多日负面情绪触发可解释关注规则；统一量表版本与服务端计分；区分真实哈希和个人图谱，修复保存/同步/推理时序，RAG解释复用后端结论 | backend/app/{handlers,services,engines}、backend/scripts/datasets、frontend/src/{pages,components,services,data}、personal-backend/app、相关隔离测试 | 范围为用户选定1/2/6/8/11/12及截图闭环；未部署、未重训真实模型；重复情绪阈值为项目关注规则，非临床诊断标准 |
| 2026-11-07 | 按用户反馈取消检索页量表前置：本人输入与可选近况补充可独立输出初步分析、关注或复核建议；不再以needs_scale阻塞流程；量表绑定和自测入口默认折叠为可选扩展 | screening_assessment.py、Retrieval.tsx、RetrievalAssessmentCard.tsx及回归测试 | 保留多模态检索主功能，不把未填量表视为不能生成分析结论；仍区分初步线索和疾病诊断 |
| 2026-11-07 | 按最终澄清将检索页改为“同次跨模态命中→情绪/主题证据汇总→置顶初筛结论”：移除页面所有量表和追问入口，不读取量表；增加来源去重、实际采用标记、签名快照、无文字的媒体分析及独立保存路径，RAG解释相同结论 | services/retrieval_screening.py、handlers/personal.py、检索页/结论卡及专门回归 | 属于未验证临床效度的参考模式初筛，不将支持占比当作患病概率 |
| 2026-11-07 | 将底部RAG报告并入顶部“多模态心理筛查结论”：结论先出，生成期间显示“大模型思考中”，完成后同卡补充说明与建议并去重；兜底明确标注来源 | Retrieval.tsx、RetrievalAssessmentCard.tsx、screeningAssessment.ts及检索浏览器回归 | 保持检索页独立于量表；覆盖等待、完成、规则兜底和旧报告不覆盖新检索 |
| 2026-11-07 | 报告统一为“得出结论/简短参考依据/心理建议”；新增默认开启且可关闭的原始文字分析，切换只重生成报告并保留偏好；大模型可细化综合结论和建议，后端风险不变 | personal.py、screening_assessment.py、DeepSeek/Zhipu提示词、检索页/结论卡/请求契约及回归 | 关闭时原文及含原文的签名令牌不进入模型提示；当前文字模型不直接解读图片/语音，页面如实说明 |
| 2026-11-07 | 修复报告前后相同的实际运行问题：旧后端未重载导致模型正文仍被旧规则覆盖，已重新启动本机服务；心理建议移除nextAction导航兜底，失败明确提示并支持只重试报告 | screening_assessment.py、Retrieval.tsx、RetrievalAssessmentCard.tsx及回归 | 80项后端、8项页面测试通过；虚构输入实测真实模型返回不同正文与具体建议；本机服务健康，未部署线上 |

| 2026-11-06 | 管理端四项建议落地：首页预警直达、卡片引导、多模态采集查询、媒体检索修复及录音入口 | backend/app/handlers、frontend/src/admin、frontend/src/services/adminApi.ts、测试和 docs/ADMIN_IMPROVEMENTS_2026-11-06.md | 基于 ec75988；8 项后端测试、4 项浏览器回归和构建通过；独立分支交队长合并，未部署 |

| 2026-11-06 | 业务联动第二轮：修正线上公开演示账号提示；新增真实今日待办；统一案例与 Agent 数据归属、采集及独立预警；保存研判材料快照并提示变化；修复模拟检索参数兼容及模拟结果边界 | backend/app、frontend/src/admin、登录配置与测试；详见 docs/ADMIN_WORKFLOW_2026-11-06.md | 独立分支 codex/admin-workflow-20261106，交队长审阅合并；本地临时数据库及真实 HTTP 链路验证，未部署 |
| 2026-11-06 | 复查闭环：工作人员预览并发送已审核任务，个人收件、确认及提交问卷，结果回传供工作人员复核；两端站内通知、内部备注隔离、重复提交防护及事务提交 | backend/app/services/review_service.py、复查与通知页面、007_review_requests.sql；详见 docs/PERSONAL_REVIEW_2026-11-06.md | 分支 codex/personal-review-notifications-20261106，依赖 PR #4；25+7 项后端测试、1 项真实双端浏览器验收、前端构建及修改文件 ESLint 通过；未合并、未部署，Agent 文字摘要/增强草案留后续 |
| 2026-12-14 | **心理档案 MBTI 重复显示修复**：此前每次「保存本人类型」都以新 uuid 新增独立证据与 confirmed 记忆，多条 MBTI 报告并存且互不取代；画像 prompt 要求「保留引用的用户原话」，模型把各条证据原文整句复述为画像，前端兜底又直接展示 confirmed 记忆原文，导致「我眼中的您」出现多行冲突的「我的 MBTI 是 X」。本次① `remember()` 识别 MBTI 自报告，保存新类型时抑制旧的同类 manual 证据及其记忆（单一事实取代语义，聊天记录等原始证据不动）；② 主/兜底画像 prompt 明确禁止整句照抄证据原文与复述 MBTI 类型，新增 `clean_portrait()` 过滤整句 MBTI 复述项并按去标点文本去重，主分析画像全被过滤时可进入兜底重生成；③ 前端档案页对画像与 confirmed 记忆兜底统一做同样过滤去重，旧快照无需等待重算即可正常显示；④ 画像指纹版本升至 v7，旧画像随下次自动刷新重算 | personal-backend/app/services/steward.py、personal-backend/app/api/v1/steward.py、frontend/src/components/PsychologicalOverview.tsx、personal-backend/scripts/test_steward.py | 35 项后端测试通过（含 3 项新增回归：类型取代、画像过滤去重、全过滤后兜底重生成）；右侧 MBTI 卡片仍展示最新本人报告，信息不丢失 |
| 2026-12-14 | **修复星火档案分析超时**：运行日志多次出现 `ReadTimeout`；以不含私人记录的最小请求实测，直连星火 HTTP 200、约 4 秒返回，但 `spark-x2.6` 即使简单回复也产生推理 token（49 个输出 token 中 46 个为推理），复杂档案汇总易超过 180 秒。新增 `structured_output_extra_body()`，仅对 `*.xf-yun.com` 的结构化请求传 `thinking: {type: disabled}`，接入档案汇总、画像补充与风险线索提取，其他 OpenAI 兼容服务不多传参数，陪伴聊天保持不变；关闭推理后同类 JSON 请求约 3 秒返回、推理内容为 0 | personal-backend/app/services/llm_client.py、steward.py、risk_analysis.py、personal-backend/scripts/test_llm_failures.py、test_steward.py、docs/个人心理管家.md | 35 项心理管家测试与 6 项模型故障测试通过；覆盖星火/其他网关参数差异、主画像与补充画像均携带关闭推理参数；未使用真实私人档案做生成重试，重启后需点击「更新分析」验证恢复 |
| 2026-12-14 | **档案分析默认等待时间 180→300 秒**：为兼顾尚未适配关闭推理的其他模型，将 `steward_llm_timeout` 默认值与生产模板调整为 300；本地示例补齐该配置，文档注明普通聊天仍为 60 秒、特殊环境最高可配置 600 秒。仅放宽等待上限，不改变其他模型请求参数，正常响应仍随返回立即结束 | personal-backend/app/config.py、personal-backend/.env.example、.env.prod.example、docs/个人心理管家.md | 配置实测默认生效为 300 秒；35 项心理管家与 6 项模型故障测试通过；普通聊天超时未改 |
| 2026-12-14 | **个人档案页「今日一句」移至星图下方**：右栏改为星图（保持 620px）与今日一句纵向排列，左栏仅保留建议面板；网格改为 `items-start`，避免左栏被右栏两块内容的总高度拉出空白；同步更新组件与语料注释。浏览器验收新增星图/语录几何位置断言，并提供 `TEST_LAYOUT_ONLY=1` 专项模式，默认完整验收行为不变 | frontend/src/pages/me/ProfilePage.tsx、frontend/src/components/DailyQuote.tsx、frontend/src/data/encouragements.ts、frontend/scripts/verify-steward.cjs | TypeScript 检查与 `npm run build` 通过；本机 Chrome 桌面视口专项验收通过（今日一句顶部位于星图底部之后）；完整旧脚本另有历史聊天导入次数 0≠1 的既有断言失败，与本次布局无关 |
| 2026-12-14 | **撤销「今日一句」位置调整**：应用户要求恢复原布局，今日一句回到左栏建议面板下方，星图保持右栏 620px；同步还原组件/语料注释及浏览器验收脚本，不影响 MBTI、模型超时等其他修改 | frontend/src/pages/me/ProfilePage.tsx、frontend/src/components/DailyQuote.tsx、frontend/src/data/encouragements.ts、frontend/scripts/verify-steward.cjs | 恢复后 `npm run build` 通过；最终 `git diff --exit-code` 确认上述 4 个文件与当前 HEAD 完全一致 |
| 2026-12-14 | **星图下新增紧凑的近期心理筛查记录卡片**：新增 `RecentScreeningCard`，复用心理管家已授权的量表与多模态记录，按时间合并排序但保留各量表原始分数，最多显示 3 条、摘要两行截断，提供现有「筛查记录」页入口；右栏改为固定 620px 星图 + 弹性摘要卡，左栏今日一句继续弹性伸缩，双栏底边对齐且记录增多不会无限拉长。浏览器脚本新增 `TEST_PROFILE_LAYOUT_ONLY` 专项验收，默认完整流程不变 | frontend/src/components/RecentScreeningCard.tsx、frontend/src/pages/me/ProfilePage.tsx、frontend/scripts/verify-steward.cjs | TypeScript 与生产构建通过；本机 Chrome 合成数据验收通过：最近 3 条、位于星图下、桌面双栏底边差 ≤2px、本次模块在 390px 视口无横向溢出。另发现页壳顶栏原有移动端横向溢出，本次未扩大范围处理 |
| 2026-12-15 | **近期筛查改为按可用高度自适应分页**：取消固定 3 条限制，`ResizeObserver` 根据列表实际高度和固定行高计算每页容量；空间足够时一页显示全部，否则提供上一页、下一页及页码。所有记录位于固定高度的内部滚动列表，翻页只调整滚动位置和当前页辅助阅读可见性，不增删记录触发布局变化；右栏星图与卡片放入绝对定位内框，外框最小 940px 并跟随左栏拉伸，彻底隔离记录固有高度，避免总页数跳动和一侧留白 | frontend/src/components/RecentScreeningCard.tsx、frontend/src/pages/me/ProfilePage.tsx、frontend/scripts/verify-steward.cjs | TypeScript、生产构建及本机 Chrome 专项验收通过：页容量按空间计算、下一页记录确实变化、上一页返回、总页数与容量一致、桌面双栏底边差 ≤2px、本次模块移动端无横向溢出 |
| 2026-12-15 | **移除星图成功状态说明提示条**：删除心理档案关系图谱加载成功后的「来自您的心理档案，可查看记录、记忆、近期观察与建议之间的依据关联」提示条，为星图主体释放垂直空间；标题、来源节点数、操作说明及读取失败提示均保留 | frontend/src/pages/me/KgPage.tsx、frontend/scripts/verify-steward.cjs | TypeScript、生产构建及本机 Chrome 专项验收通过；断言成功提示条不再出现，自适应分页、翻页和双栏对齐不受影响 |
| 2026-12-15 | **调整近期筛查卡片操作区位置**：将「查看全部记录」移至卡片标题右上方，保留总数徽标（窄屏隐藏徽标避免拥挤）；上一页、页码、下一页独立置于列表下方并居中，免责声明保持底部，避免链接与分页挤在同一行 | frontend/src/components/RecentScreeningCard.tsx、frontend/scripts/verify-steward.cjs | TypeScript、生产构建及本机 Chrome 专项验收通过；几何断言确认全部记录链接位于列表上方、分页按钮位于列表下方，自适应容量与双栏对齐保持正常 |
| 2026-12-15 | **站内通知弹层锚定通知铃铛**：移除固定的视口 `right-4 top-16` 定位，改为打开时读取铃铛 `getBoundingClientRect()`，弹层顶部位于铃铛下方 8px、桌面与铃铛右对齐；窄屏左右保留 16px 边界，窗口缩放和页面滚动时重新计算，继续使用 Portal 保持层级 | frontend/src/components/NotificationBell.tsx、frontend/scripts/verify-steward.cjs | TypeScript、生产构建及本机 Chrome 验收通过：桌面弹层顶部与右侧位置正确，390px 视口内无横向溢出；原心理档案分页与双栏布局回归通过 |
| 2026-12-15 | **补齐多模态/预警用户的案例生成与量表删除统计同步**：新增 `ensure_personal_case()` 与 `refresh_personal_case_stats()`，量表提交、两类多模态保存、实际风险队列及关联量表的手工预警共用建案逻辑；仍拒绝为禁用/非个人账号建案，同账号多案例保持歧义不猜测，自动个人案例不进入公共检索索引。删除量表后刷新 `screening_count`、`last_screening_date`，零量表时保留当前风险层级。补建本地 fyx 案例 `CASE-C3B051`，并将 xiaoyu/fyx 缓存统计归零 | backend/app/services/case_service.py、alert_service.py、risk_queue.py、screening_service.py、backend/app/handlers/personal.py、backend/tests/test_admin_context.py、test_screening_management.py | 后端完整 142 项测试通过；真实 dev.db 管理端 handler 验收为 2 个案例，二者筛查数均 0，fyx 详情含 2 条多模态与 2 条预警。启动器新建 HTTP 进程在工具命令结束后被外部环境回收，需本机重新双击启动项目后刷新页面；未部署 |
| 2026-12-15 | **撤销站内通知弹层锚定铃铛**：应用户要求恢复原来的视口固定定位 `fixed right-4 top-16`，移除铃铛坐标测量、缩放/滚动监听及对应浏览器断言；通知轮询、已读与跳转行为不变，其他页面修改不受影响 | frontend/src/components/NotificationBell.tsx、frontend/scripts/verify-steward.cjs | `NotificationBell.tsx` 经 `git diff --exit-code` 确认与当前 HEAD 完全一致；TypeScript、验收脚本语法及生产构建通过 |
| 2026-12-15 | **管理端六项数据一致性修复**：① 唯一案例纳入原量表已删除的孤儿附件，归属歧义仍不自动合并；② 个人采集页与筛查管理统一使用 `screening_supplements`，通用 `media_files` 不再混入或重复计数；③ 首页风险圆环改为「预警事件」并注明含历史已解决；④ 案例跟进页从综合时间线过滤预警，预警仅在历史区展示，页签数与可见条目一致；⑤ 群体研判保存报告不再局部刷新实时字段，当前可用对象独立展示，「完成筛查」改为「分析输入」；⑥ 首页/旧研判按 total 翻完全部预警页，采集全量函数取消 50 页上限，量表与个人采集移除 100/500 条硬截断 | backend/app/services/case_context.py、agent_workspace.py、backend/app/handlers/admin.py、frontend/src/services/adminApi.ts、frontend/src/admin/pages/AdminCases.tsx、AdminDashboard.tsx、AdminDataCollection.tsx、AdminJudgement.tsx、AgentWorkspaceV2.tsx、backend/tests/test_admin_context.py、test_agent_workspace.py、frontend/scripts/verify-admin-consistency.cjs | 后端完整 146 项测试通过；前端 TypeScript 与生产构建通过；120 条合成预警浏览器验收确认跨页统计、时间线去重和历史快照；真实 dev.db 只读验收为晓雨案例 17/17 采集、fyx 2/2，个人采集合计 19，与筛查账本一致；未部署，需重启本地主后端加载修改 |
| 2026-12-15 | **个人「档案摘要」改造为真实多源 AI 综合摘要**：新增 `POST /api/personal/archive-summary`，服务端汇总近 30 天量表与文字/语音/图像记录、全部当前预警及近 14 天综合风险，清除姓名、账号、电话、邮箱和长编号后调用主后端模型；输出经 JSON 结构与长度校验，包含总体摘要、1~4 条重点和一条建议，媒体-only 账号也可生成。按证据指纹缓存成功结果，支持强制刷新；独立 `PERSONAL_ARCHIVE_SUMMARY_ENABLED` 开关不影响其他 RAG 外发，星火 JSON 请求关闭推理。前端展示覆盖数量、生成时间与免责声明，失败才明确降级为规则摘要 | backend/app/services/personal_archive_summary.py、agent_model.py、backend/app/handlers/personal.py、backend/app/handlers/__init__.py、backend/app/config.py、frontend/src/services/mockApi.ts、frontend/src/pages/Cases.tsx、backend/tests/test_personal_archive_summary.py、frontend/scripts/verify-archive-summary.cjs、backend/.env.example、.env.prod.example、README.md | 后端完整 152 项测试通过；前端 TypeScript、生产构建及成功/降级浏览器验收通过；真实星火 `spark-x2.6` 对 xiaoyu 实测 ready，覆盖 1 条量表、近 30 天 10 条多模态和 19 条预警，输出 123 字总体摘要与 4 条重点；本地开关已开启，未部署 |
| 2026-12-15 | **个人端三处筛查/预警口径一致性修复**：① 档案状态将原「筛查次数」拆成量表次数、多模态记录、预警事件，最近量表不再泛称最近筛查；② 星图下近期筛查卡读取原始完整账本，与管家授权数量对比，徽标改为「已授权 N 条」，有差异时明确提示未授权记录仍保留在筛查记录页；③ 首页预警取消后端最近 5 条截断，优先展示全部未结束事件，同时报告本月新增与未结束数量，历史待处理不再被「本月暂无」掩盖，列表仍仅预览前两条 | frontend/src/pages/Cases.tsx、Dashboard.tsx、frontend/src/components/RecentScreeningCard.tsx、backend/app/handlers/personal.py、backend/tests/test_admin_context.py、frontend/scripts/verify-personal-data-consistency.cjs、verify-steward.cjs | 后端完整 153 项测试通过；前端 TypeScript 与生产构建通过；两套浏览器验收覆盖本月 0/未结束 7、量表 1/多模态 17/预警 19、原始 10/授权 9 差异提示及自适应分页；真实 dev.db 首页只读验收为全部预警 19、未结束 7、本月新增 0；未部署，需重启本地主后端 |
| 2026-12-15 | **所有近期 14 天统计统一为 30 天**：将 `risk_policy.WINDOW_DAYS` 与重复负面情绪默认窗口改为 30，覆盖个人综合风险、管理端当前状态、群体研判和 AI 摘要输入；同步风险卡回退值、档案规则摘要、群体/个案 AI 提示词、演示 fixture 与文档。量表「过去两周」题目、持续两周临床条件及情绪半衰期均保持不变。窗口扩大后暴露的安全复核重复通知一并修复：精确采集回执保留，通用预警通知排除已由安全复核流程处理的事件，重复复核仍幂等 | backend/app/services/risk_policy.py、screening_assessment.py、risk_summary.py、notifications.py、agent_workspace.py、agent_ai.py、frontend/src/components/RiskSummaryCard.tsx、CurrentRiskPopulation.tsx、frontend/src/pages/Cases.tsx、frontend/src/services/screeningAssessment.ts、frontend/e2e、README.md、docs/近期综合风险.md | 后端完整 153 项测试通过；前端 TypeScript 与生产构建通过；管理端综合状态和 AI 摘要浏览器 30 天断言通过；真实 dev.db 返回 window_days=30、覆盖记录由 6 变为 11，AI 摘要输入同为 30 天；边界验证第 29 天纳入、窗口前记录排除；未部署，需重启本地主后端 |
| 2026-12-15 | **修复档案摘要跨事件循环 500 与并发生成**：原全局 `asyncio.Lock` 与 stdlib 服务每个请求独立 `asyncio.run` 不兼容，浏览器请求在调用模型前即失败。改为跨线程安全的非阻塞 `threading.Lock` 占用标记，同一用户正在生成时返回 `pending`，成功/失败后 `finally` 释放；前端将 pending 视为生成中、每 1.5 秒自动获取结果，避免规则摘要闪现和重复点击。新增不同事件循环连续调用、占用期间不二次调用模型及浏览器 pending 回归 | backend/app/services/personal_archive_summary.py、frontend/src/pages/Cases.tsx、frontend/src/services/mockApi.ts、backend/tests/test_personal_archive_summary.py、frontend/scripts/verify-archive-summary.cjs | 后端完整 155 项测试通过；前端 TypeScript、生产构建及 pending 浏览器验收通过；重启后两个真实 HTTP 并发请求均返回 ready/cached，无 500；本次修复尚未提交或推送 main |
| 2026-12-15 | **修复档案摘要 pending 仅补查一次的问题**：原 effect 依赖 `aiSummary?.status`，pending→pending 不再创建定时器；改为本次请求完成后若仍为 pending 再递归安排 1.5 秒后的下一次查询，非 pending 或组件卸载立即停止，且不产生重叠请求。浏览器回归改为连续 3 次 pending 后 ready，并验证 ready 后等待超过一个周期也不会继续请求 | frontend/src/pages/Cases.tsx、frontend/scripts/verify-archive-summary.cjs | TypeScript、生产构建及 Chrome 验收通过：连续 pending 持续查询、ready 自动停止、AI 摘要、强制刷新和失败降级均通过；本次修复尚未提交或推送 main |

---

## 六、技术要点与风险备忘

### 6.1 Cloudflare Python Workers 限制（Pyodide）

- **无线程**：所有路由 handler 必须 `async def`；同步 handler 会报 `RuntimeError: can't start new thread`。
- **CPU 限额**：免费计划 10ms CPU/请求；付费计划 30s CPU/请求。哈希引擎（特征值分解 O(n²)）免费额度下跑不完 → 检索已确定保留 TF-IDF + 引擎走降级。
- **文件系统临时**：内存文件系统，isolate 销毁即丢失 → 持久数据必须用 D1 / R2 / KV。
- **静态导入**：`__import__()` / `importlib.import_module()` 不可用，导入必须写在模块顶层。
- **标准库差异**：`multiprocessing` / `threading` 不可用；`sqlite3` 内置可用（内存）。

### 6.2 风险清单

| 风险 | 等级 | 应对 |
|------|------|------|
| pydantic-core（FastAPI 依赖）在 Pyodide 的兼容性 | 中 | M1 先做最小可运行验证；社区有官方 FastAPI 示例成功，也有个别 issue，需实测 |
| sqlalchemy-cloudflare-d1 第三方库成熟度 | 中 | M2 验证；若不可用则手写 D1 适配层（`env.DB.prepare(...)`），业务 SQL 改动集中在 session/service 层 |
| bcrypt C 扩展在 Pyodide | 中 | 不兼容则换纯 Python 方案（如 `hashlib` + 随机盐），M1 一并验证 |
| 上传 R2 multipart 适配 | 低 | FastAPI UploadFile → 流式写入 R2，逻辑集中在一个文件 |
| GitHub Pages SPA 路由 | 低 | 404.html 兜底方案成熟 |

---

## 七、预留改进方向（想法记录，未实现）

> 以下为讨论中产生的想法，**本期不实现**，仅记录便于后续推进。均为"新增功能"，实施前需与需求方确认。

1. **Vectorize 语义检索**（用户已明确向量数据库是长期必需）
   - 用 Workers AI 中文 embedding（如 bge-m3）+ Vectorize 替代/补充现有 TF-IDF 检索
   - 免费额度：每索引 500 万向量、100 索引、1536 维、查询约 31ms
   - 注意：Vectorize 无全文搜索，接入即完整替换 TF-IDF 关键词检索
   - 预留位置：[rag/interface.py](backend/app/engines/rag/interface.py) 已是抽象接口，新增 Vectorize 引擎实现即可
2. **多模态真实分析**：Mock 处理器 → CLIP（图像）/ Whisper（语音），可依托 Cloudflare Workers AI 或容器
3. **哈希引擎云端化**：若 CPU 限额不足，可拆为专门 Worker / 付费计划 / 容器运行，或接入向量检索协同
4. **AutoRAG**：Cloudflare 全托管 RAG（open beta），上传 R2 文档后自动切分/embedding/检索/生成，可作低代码备选
5. **自定义域名**：前后端分别绑自定义域名，消除 GitHub Pages 子路径与 workers.dev 域名限制
6. **Cloudflare 缓存/安全增强**：CDN 缓存策略、WAF、速率限制（生产化必做）
7. **数据备份**：D1 自动备份与恢复策略（上线后配置）

---

## 八、待办与账号准备（需用户操作）

- [x] **Cloudflare 账号 / API Token**：已创建（`Edit Cloudflare Workers` + D1:Edit 权限），Account ID `0aea5331ce7c1727d6a4d82767d8f1c0`；本地以 `CLOUDFLARE_API_TOKEN` 环境变量使用。⚠️ Token 曾在对话中明文出现，部署完成后建议在 Dashboard 轮换一次。
- [ ] **R2 激活**（未激活，`wrangler r2 bucket create` 报 code 10042）：Dashboard → R2 → 激活免费计划后，取消 [wrangler.toml](../backend/wrangler.toml) 中 r2_buckets 注释，并执行 `npx wrangler r2 bucket create mental-screening-uploads`。**影响范围：仅「文件上传」接口**（语音/图像/文档采集），其余功能不受影响。
- [ ] **GitHub 仓库**：确认项目是否已推到 GitHub；未推则先建仓（仓库名决定前端 `VITE_BASE_PATH`，如 `/DaChuang-FLCFZ/`）
- [ ] **GitHub Actions secrets**：`CLOUDFLARE_API_TOKEN` + `CLOUDFLARE_ACCOUNT_ID`（后端部署 workflow 用）
- [ ] **DeepSeek API Key**（可选）：无则保持 Mock 降级，功能不受影响；有则 `npx wrangler secret put DEEPSEEK_API_KEY`

---

## 九、参考资料

- Cloudflare Containers 公测公告：https://blog.cloudflare.com/containers-are-available-in-public-beta-for-simple-global-and-programmable
- Python Workers 更新（uv-first + 包支持）：https://blog.cloudflare.com/python-workers-advancements/
- Python Workers 官方文档：https://developers.cloudflare.com/workers/languages/python/
- D1 从 Python Worker 查询：https://developers.cloudflare.com/d1/examples/query-d1-from-python-workers
- sqlalchemy-cloudflare-d1（SQLAlchemy D1 dialect）：https://pypi.org/project/sqlalchemy-cloudflare-d1/
- Vectorize 文档：https://developers.cloudflare.com/vectorize/
- AutoRAG 介绍：https://blog.cloudflare.com/introducing-autorag-on-cloudflare/
