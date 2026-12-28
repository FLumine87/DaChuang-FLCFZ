# 稳定性与性能复测（2026-12-28）

从 `main` 的 `fb912819cc61705db69787acc74eb24192961cdb` 建立独立副本。本轮仅使用合成数据、项目公开种子库和本地模型。没有访问生产服务、购买资源、部署或发送外部推理请求。

## 主要结论

在 50 万条预警的合成库里，个人首页和最近预警两个串行入口的 P50 分别缩短到原来的约 1/130 和 1/206。4 个并发客户端访问个人首页的吞吐从 3.55 增至 356.35 次/秒。在 5 万条预警的标准数据集上，两项串行入口分别提升 11.78 倍和 22.04 倍。收益取决于表规模、查询选择性和实际访问组合。没有证据支持整站或每个模块都能提升 100 倍。

消除重复查询是主要收益来源。返回 5,000 条筛查时，SQL 从 10,002 条降到 2 条，P50 仍需 213 毫秒处理文本、序列化及传输。2,500 人风险汇总从 22,501 条降至 165 条，P50 仍需 596 毫秒执行完整规则。一次中间版本的案例列表出现退化，单独计时发现 SQLite 先扫描全部未结预警，每批约多用 7.9 毫秒。最终在安全任务查询中用 SQLite 的 CROSS JOIN 让数据库先筛选符合账号范围的任务，再按唯一预警 ID 查询。

## 实测

表中每对数字依次为原版和优化版，倍数为原版 P50 除以优化版 P50。吞吐按每秒成功完成的请求或本地检索计算。峰值 RSS 为该进程运行至该行时的累计最高值。SQL 是额外一次串行请求的 SQLite trace 计数，含事务和初始化语句。空白表示未单独统计。

| 场景 | 并发 | 次数 | P50 (ms) | P95 (ms) | P50 倍数 | 吞吐 (/s) | 峰值 RSS (MiB) | SQL |
|---|---:|---:|---:|---:|---:|---:|---:|---:|
| /api/personal/dashboard | 1 | 40 | 22.737 → 1.93 | 24.605 → 2.6 | 11.78× | 43.34 → 493.27 | 29.6 → 29.6 | 18 → 10 |
| /api/personal/dashboard | 4 | 80 | 95.731 → 10.046 | 136.93 → 14.684 | 9.53× | 40.62 → 375.12 | 30.5 → 31.6 |  |
| /api/personal/warnings | 1 | 40 | 7.375 → 1.337 | 10.098 → 1.66 | 5.52× | 123.64 → 719.63 | 30.6 → 31.7 | 1 → 1 |
| /api/personal/profile | 1 | 40 | 7.5 → 1.665 | 11.246 → 1.93 | 4.50× | 123.9 → 594.68 | 30.6 → 31.7 | 10 → 6 |
| /api/admin/dashboard | 1 | 40 | 72.529 → 50.003 | 78.408 → 54.764 | 1.45× | 13.61 → 19.86 | 32.8 → 33.7 | 8 → 8 |
| /api/dashboard/recent-alerts | 1 | 40 | 17.872 → 0.811 | 24.605 → 1.058 | 22.04× | 52.26 → 1163.39 | 32.8 → 33.7 | 1 → 1 |
| /api/alerts/stats | 1 | 40 | 21.219 → 3.79 | 23.236 → 4.363 | 5.60× | 46.52 → 254.37 | 32.8 → 33.7 | 9 → 1 |
| /api/screening | 1 | 40 | 1.472 → 0.857 | 1.688 → 0.989 | 1.72× | 666.83 → 1162.31 | 32.8 → 33.7 | 2 → 2 |
| /api/admin/alerts | 1 | 40 | 35.671 → 28.514 | 37.466 → 30.436 | 1.25× | 27.63 → 34.8 | 32.8 → 33.7 | 2 → 2 |
| /api/cases | 1 | 40 | 10.662 → 5.362 | 11.694 → 5.801 | 1.99× | 92.87 → 184.79 | 32.8 → 33.7 | 112 → 13 |
| /api/admin/cases | 1 | 40 | 64.47 → 16.277 | 72.779 → 17.96 | 3.96× | 15.2 → 60.01 | 33.4 → 34.9 | 503 → 13 |
| /api/admin/screenings | 1 | 20 | 687.018 → 213.099 | 735.331 → 219.901 | 3.22× | 1.45 → 4.69 | 52.7 → 51 | 10002 → 2 |
| /api/admin/risk-summary | 1 | 20 | 2079.745 → 596.192 | 2180.226 → 619.317 | 3.49× | 0.48 → 1.69 | 52.7 → 51 | 22501 → 165 |
| 50 万预警 /api/personal/dashboard | 1 | 40 | 279.619 → 2.146 | 304.615 → 2.765 | 130.30× | 3.53 → 448.71 | 29.4 → 29.8 | 18 → 10 |
| 50 万预警 /api/personal/dashboard | 4 | 80 | 1125.188 → 10.828 | 1407.814 → 15.004 | 103.91× | 3.55 → 356.35 | 30.2 → 31.6 |  |
| 50 万预警 /api/dashboard/recent-alerts | 1 | 40 | 169.221 → 0.823 | 181.873 → 1.081 | 205.61× | 5.85 → 1168.13 | 30.3 → 31.6 | 1 → 1 |
| 个人服务 evidence-ids | 1 | 40 | 18.214 → 2.512 | 21.015 → 2.707 | 7.25× | 54.03 → 393.18 | 130.1 → 127.6 |  |
| 个人服务 evidence-ids | 4 | 40 | 150.986 → 8.706 | 362.39 → 10.953 | 17.34× | 17.79 → 452.83 | 145.8 → 134.2 |  |
| 个人服务 evidence-page | 1 | 40 | 2.147 → 2.364 | 2.324 → 2.589 | 0.91× | 461.61 → 423.73 | 145.8 → 134.3 |  |
| text-top10 | 1 | 40 | 24.538 → 12.312 | 40.661 → 16.295 | 1.99× | 35.92 → 76.89 | 244 → 242.9 |  |
| text-top10 | 4 | 40 | 96.854 → 39.305 | 120.017 → 48.989 | 2.46× | 39.59 → 98.05 | 244 → 242.9 |  |
| rag-local-top3 | 1 | 400 | 0.44 → 0.099 | 0.587 → 0.121 | 4.44× | 2140.75 → 9624.49 | 23.5 → 23.5 |  |
| media-16MiB | 4 | 3 × 40 | 25.062 → 28.781 | 42.048 → 43.533 | 0.87× | 140.26 → 126.34 | 108.3 → 28.4 |  |

原版 `GET /api/alerts` 返回 HTTP 500，无法给出有效加速倍数。修复未等待异步查询便访问其字段的错误后，串行 40 次全部成功，P50/P95 为 1.203/1.696 毫秒，吞吐 771.8 次/秒。

### 资源代价

- 新索引增加空间和写维护成本。标准库从 8,937,472 增至 13,983,744 字节，合成数据批量导入从 287.5 增至 385.6 毫秒。扩容库从 89,505,792 增至 141,352,960 字节，导入由 3.147 增至 4.507 秒。数字来自各一次批量事务，未测线上持续写入。
- 16 MiB 下载在四并发下交替跑三轮，每轮每版本 40 次，表中各指标分别取轮间中位数。每次校验长度、私有缓存头和全部字节。系统文件传输接口将峰值 RSS 从 108.3 MiB 降至 28.4 MiB，但 P50 增加 3.72 毫秒，P95 增加 1.49 毫秒，吞吐下降约 9.9%。首版按 128 KiB 分块复制曾测得更严重的尾延迟，已弃用。
- 个人证据的普通分页 P95 从 2.324 升至 2.589 毫秒。指定 ID 的检索在四并发下 P95 从 362.39 降至 10.95 毫秒。两个场景分别衡量，不能相互替代。

### 一致性

表中 23 组可配对场景的响应摘要全部一致。标准库个人首页为 `9454aa9cd836f970`，筛查列表为 `ab5ba7bf1eaa2ac7`，群体汇总为 `fc09db54c830a4b1`。扩容库个人首页和最近预警分别为 `753e767011a6289c` 和 `f3209384062f6858`。

相同的 512 维 BGE 模型、900 个公开种子单元和 3 个时间窗，冷建库单次从 21.516 秒降至 10.038 秒。8 条文本查询 Top 10 的完整响应摘要为 `4de4586fb1c053ff`。指定文本、语音和图像三种目标后，24 组共 240 条命中的摘要均为 `88f9c418d5f359c3`。本地 RAG Top 3 摘要均为 `5e77e9e22bff4c8c`。这些数据仅说明本组查询的输出一致，无法推断真实人群的召回率、临床有效性或跨版本模型等价性。图片与音频作为输入仅做离线功能回归。

### 浏览器

本机 Chromium 以 1280 × 720 视口打开生产构建的 `/?client=desktop#/`。每版各用 20 个独立上下文，禁用 Service Worker 和外部请求，交替先后顺序，各剔除一次预热。首屏请求的 JS 文件总量从 1,503,210 降至 417,710 字节（减少 72.2%），按文件 gzip 估算从 425,438 降至 139,218 字节。DOMContentLoaded 的 P50/P95 从 83.8/121.5 降到 41.5/58.1 毫秒。MutationObserver 观察到首页主区域 `#top` 插入 DOM 的 P50/P95 从 99.5/137.0 降到 58.0/73.0 毫秒。本测试未采集 FCP、LCP、整站总传输量或移动网络时延。

## 修改依据与边界

| 位置 | 改动与适用范围 |
|---|---|
| 主服务与 HTTP | Python 标准库的多线程 HTTP 服务为每个请求创建事件循环。为套接字设置 60 秒空闲超时，与 nginx 的 60 MiB 上限对齐，拒绝错误、重复和不完整的请求长度，保留更小的业务上传限制。HTTP/1.0 入口只支持定长请求体，直接发送 Transfer-Encoding 会收到 400。保留路径校验和私有缓存头，下载优先使用 socket.sendfile，缺少该接口时每块 1 MiB。JSON 使用紧凑分隔符。 |
| SQLite 和 Worker | 共享连接写失败自动回滚。新增预警直接归属、关联筛查、时间、状态与等级，以及筛查创建时间、案例更新时间的索引，前两个跳过空值。本地在旧表修复后创建，Worker 另有幂等迁移 `backend/worker/seed/011_read_indexes.sql`，须先完成以往的迁移。只在临时 SQLite 上验证。 |
| 用户与管理端 | 合并直接和经筛查关联的预警 ID 并去重，首页复用完整明细统计分布。量表、咨询师、补充及备注按批读取。管理预警保留原安全复核、时效与红色优先级，选出当页 ID 后加载详情。统计按状态及等级分组，保留未知类别总数。 |
| 风险与工作台 | 每批最多 80 个账号，分别归集全部已完成量表、补充、复核、未结安全任务及有效授权版本对应的抽取。重复关联的账号不自动归入某个案例。单人和批量使用相同判定逻辑，没有截断历史、改阈值、跨请求缓存风险结果或跳过复核。字面症状匹配只切分原规则读取的 14 字上下文。 |
| 检索引擎 | 统一初始化锁，避免多个请求线程重复装载。连续投影只算一次，二值码继续取相同阈值。按矩阵对象复用双精度数组，维护窗口成员并缓存短探针组合。保留搜索宽度、候选数和精排，纠正替换与删除后的统计失效。仅在语料初始化时复用最多 1024 个文本向量，结束即清理。补充数据集先判断可见性，无匹配单元就跳过重复编码。临时查询媒体结束即清理特征。 |
| 依赖 | 默认使用两个 ONNX 算子线程，可通过 HASHING_ORT_THREADS 调整。测试发现未约束安装得到的 tokenizers 1.0.1 缺少所需截断接口，会导致 BGE 回退。固定 tokenizers 0.22.2。重建云环境时自动审批拦截了 ONNX Runtime 1.32.0 的 Microsoft 遥测请求。最终固定已检查的 1.23.2 CPU 版，其本机发行文件未发现该端点，并显式关闭推理遥测。两边检索均在这一版本下验证。其他平台及未来升级需重做模型与隐私检查。 |
| RAG | 只复用共享知识库的词频文档索引，标题或正文变化会触发更新。查询、报告、身份与模型输出均不进入新增缓存。只测本地召回，外部生成耗时仍可能主导整体时延。 |
| 个人服务 | 保留 FastAPI 认证、账号过滤和同意检查。指定证据只查询输入前 30 个位置对应的本人记录。已有账号只读，单行查询不再物化整个结果集。为待执行任务和建议增加索引。保留 15 秒同步节奏，其余轮询只读取待处理账号所需字段。 |
| Web | 首页和登录入口保留同步加载，工作区、管理页和图表按路由加载。首次打开某一工作区会增加分块请求。保留已访问页面状态，缩小低高度桌面视口的首屏留白，使滚动能到达下一节。 |

## 实验方法

同一台 Dot 云电脑，AMD EPYC 9V74，9 个可用逻辑 CPU，约 9.73 GiB 内存，Linux、CPython 3.12.16、SQLite 3.55.0、NumPy 2.5.5、Pillow 13.0.0、FastAPI 0.115.0、SQLAlchemy 2.0.36、uvicorn 0.32.0、Node 24.24.0、npm 11.21.3、Chromium 158.0.8127.0。工作目录中断后从相同提交恢复了改动并重新测试，本表只取恢复后的数据。云主机调度与文件缓存仍会有波动，未模拟线上 CPU 和内存配额。

- 标准库为 2,500 个合成账号、等量案例、5,000 条已完成 PHQ-9、2,500 条补充和 50,000 条预警，包含直接归属、经筛查关联及两者兼有。扩容库将以上数量各乘 10，保持人均 20 条预警，测两个热点。个人服务为单个用户创建 5,000 条证据，指定其中 3 条，并传入另一账号 ID 验证隔离。
- 主服务使用实际 ApiHandler 与 ThreadingHTTPServer 绑定随机回环端口，每次新建 HTTP 连接。计时包含认证、查询、序列化、传输和客户端解析。签名密钥临时随机产生，另测未认证 401 和普通用户访问管理入口 403。个人端使用真实 FastAPI 与 uvicorn，关闭 lifespan，避免启动图谱和后台作业。检索走 POST /api/retrieval/search。RAG 使用引擎工厂和本地检索器。
- 每套件单独起进程，先单独采样结果和 SQL 次数，再预热 3 次。并发 4 时使用四线程闭环请求，额外比较并发与串行结果。P50/P95 采用向上取整位置。Linux ru_maxrss 包括同进程客户端、夹具与此前场景，不能视作单个请求的增量。冷启动包括载入模型和新建索引，未清除操作系统文件缓存。
- 结构化响应按对象键排序，仅跳过 computed_at，保留数组顺序、分数、标签与安全标记，记录 SHA-256 前 16 位作为摘要。抽样无法覆盖所有业务组合。每组只有几十个请求时，尾延迟容易受少量样本影响。


## 复现方式

从候选分支的干净副本根目录用 Bash 执行，使用不含个人配置和外部密钥的独立环境。需有项目附带的模型和语料，保留 Python 的断言。日期为本轮固定值，超过风控观察窗时两个版本均须换为同一个近期日期，重新比较摘要。两个工作树使用同一脚本与同一虚拟环境。模型推理使用上面注明的 CPU 依赖。本次非检索性能用例在固定 ONNX 版本前运行，两侧都未启动推理会话。

```bash
set -eu
candidate="$PWD"
base="$(dirname "$candidate")/perf-base"
git worktree add --detach "$base" fb912819cc61705db69787acc74eb24192961cdb
python3.12 -m venv ../perf-venv
source ../perf-venv/bin/activate
python -m pip install -r backend/requirements.txt -r personal-backend/requirements.txt pytest==9.2.0 numpy==2.5.5 pillow==13.0.0
export PYTHONHASHSEED=0 PYTHONDONTWRITEBYTECODE=1
export OMP_NUM_THREADS=1 OPENBLAS_NUM_THREADS=1
fixture_date=2026-12-26
for suite in lookup api personal rag search; do
  opts=()
  if [[ "$suite" == lookup ]]; then opts=(--people 25000 --alerts 500000); fi
  for checkout in "$base" "$candidate"; do
    (cd "$checkout" && python "$candidate/scripts/bench_offline.py" "$suite" --fixture-date "$fixture_date" "${opts[@]}")
  done
done
for checkout in "$base" "$candidate" "$candidate" "$base" "$base" "$candidate"; do
  (cd "$checkout" && python "$candidate/scripts/bench_offline.py" media)
done
export ENABLE_MOCK_ENGINES=true
tmp=$(mktemp -d)
export DATABASE_URL="sqlite:///$tmp/main.db" HASHING_DATA_DIR="$tmp/hash"
(cd backend && python -m pytest -p no:cacheprovider -q tests scripts/test_{admin_workflow,risk_summary,dashboard_input,steward_bridge}.py && python -m scripts.test_agent_foundation && python -m scripts.test_warning_assessment_agent)
(cd personal-backend && DATABASE_URL="sqlite:///$tmp/second.db" python -m pytest -p no:cacheprovider -q tests scripts/test_{care,steward,checkin_presentation,llm_failures}.py)
```

继续在相同终端运行。使用本地 Chromium 时可设置 AGENT_TEST_CHROME 指向可执行文件，否则须先为 Playwright 安装相应 Chromium。

```bash
export VITE_USE_MOCK=false VITE_STRICT_BACKEND=1 VITE_API_BASE_URL='' VITE_API_BASE=''
export VITE_PERSONAL_API_BASE=/personal-api VITE_BASE_PATH=/
for checkout in "$base" "$candidate"; do
  (cd "$checkout/frontend" && npm ci --ignore-scripts --no-audit --no-fund && npm run build)
done
cd "$candidate/frontend"
node scripts/bench-entry.mjs "$base/frontend/dist" dist
npm run build:single
export VITE_PERSONAL_API_BASE='' PLAYWRIGHT_BASE_URL=http://127.0.0.1:4191
export VITE_DEV_PROXY_TARGET=http://127.0.0.1:1 VITE_PERSONAL_PROXY_TARGET=http://127.0.0.1:1
node_modules/.bin/vite --host 127.0.0.1 --port 4191 --strictPort &
server_pid=$!
trap 'kill "$server_pid" 2>/dev/null || true' EXIT
for attempt in {1..50}; do curl -sf "$PLAYWRIGHT_BASE_URL" >/dev/null && break; sleep .2; done
node_modules/.bin/playwright test e2e/{landing-scroll,unified-workbench,web-notifications,first-run-evidence,chat-companion,retrieval-assessment}.spec.ts --timeout=22000 --reporter=line --output="$tmp/browser"
```

另行验证管理端时，从候选根目录用上述虚拟环境运行 `python backend/scripts/run_admin_acceptance.py`。从 frontend 运行 `VITE_USE_MOCK=false VITE_DEV_PROXY_TARGET=http://127.0.0.1:8016 node_modules/.bin/vite --host 127.0.0.1 --port 5178 --strictPort`，使用默认演示账号，不覆盖 VITE_ADMIN_DEMO 配置。两个本机服务均就绪后运行 `node_modules/.bin/playwright test e2e/admin-workflow.spec.ts`，完成后停止服务。

## 验证结果与待验证项

- CPython 3.11.18 和 3.12.16 各通过主服务 230 项及 20 个子测试、个人服务 72 项及 12 个子测试。两项独立智能体脚本通过。仍有 Starlette、multipart 和 AnyIO 弃用警告。测试覆盖旧表补列后重复迁移、查询边界、重复归属、授权与账号隔离、事务回滚、错误请求和缓存失效等。既有测试中对 PHQ-9 每题 2 分的预期已按现行行为分别核验总分 18、综合黄色、需人工复核及独立橙色安全提示，未改风险分级规则。个人服务的定时测试避开默认静默时段。首次复查时发现调度器在赋值前读取同步标志。补充的测试先复现再验证修复，在实际调度线程中用临时数据库验证了第一次全量同步、后续待清理账号和关怀调度，替换了会访问外部服务的回调。Ruff 0.17.8 对本次 Python 文件的 F821、F823、F811 检查通过。
- 服务启动统一调用引擎的公开初始化方法。配置模拟检索时无需加载 BGE。真实引擎意外降级时会提示。另起完整的 run_server 和临时数据库，回环地址下预热公开语料到开始监听单次为 10.713 秒，未登录访问返回 401，8 个文本检索的摘要仍为 `4de4586fb1c053ff`。表中的冷建库比较直接调用相同的建库函数，不包含 HTTP 启动和数据库初始化。
- 普通构建与单文件构建均通过，后者仍有大文件警告。Vite 开发模式下列出的 6 组 Playwright 共 34 项通过，包含应用内模拟接口。针对现有分账号草稿、折叠面板和证据字段更新了测试夹具与断言。部分测试直接读取 /src，仅适用于开发服务器。
- 原有 admin-workflow.spec.ts 两项在旧登录入口定位处失败。已改用当前演示身份与独立的合成案例，在真实 API 和临时 SQLite 上重新验证两个流程，均通过。覆盖验证码、逾期待办、处置页、案例预警历史、取消备注、新增文本材料、研判过期提醒、重新运行和刷新后仍为最新。未同意上传时返回 400，同意后只新增一条。验收中的检索与生成使用模拟引擎，不包含外部推理或音视频上传。
- 另行验收生产构建。直接在工作目录构建会读取供 Pages 使用的 .env.production，管理员演示账号与本地临时库不同，两个用例首次都在管理员验证码预填处停止。按 .dockerignore 排除该配置的效果，在上述构建变量基础上将 VITE_ADMIN_DEMO_USERNAME 和 VITE_ADMIN_DEMO_PASSWORD 显式置空，再用 `node_modules/.bin/vite build --outDir ../../dist-local-fixture` 以及 `node_modules/.bin/vite preview --outDir ../../dist-local-fixture --host 127.0.0.1 --port 5178 --strictPort`，新建临时验收库后两项均通过。只在本地调整构建环境，未更改发布配置或验证码逻辑。首屏性能比较仍使用前文所列相同构建参数。
- 原样运行其余五个历史用例文件。基线和候选在相同的 9 项中各通过 1 项、失败 8 项，失败步骤相同。用默认演示身份的临时服务，Vite 代理到本机 8016，5173 跑 agent-workspace、rag-twostage、retrieval-save-to-system 及 screening-merge，5176 跑 admin-improvements。Playwright 超时设为 15 秒，保留用例自己的覆盖值。前四个文件涉及旧登录页面、未提供验证码、已移到设置页的选项及旧导航文案，旧地址跳转用例通过。最后一个文件的四个合成会话在登录页或旧控件处失败。这些测试没有删除或标为跳过。合计 45 个不同的浏览器用例通过 37 项，无法声称整套通过。
- 为排查媒体交互是否退化，另在本地静态构建中用真实演示登录进入管理端检索页，提交浏览器生成的 32 像素方形 PNG。拦截检索响应，第一次返回 503，验证双击只发起一次请求，重试得到空列表。再通过“语音查询”的“现场录音”菜单使用 Chromium 模拟麦克风，验证取消、重新录制、停止和 WAV 请求的 RIFF 文件头。这些附加检查通过，未计入以上 Playwright 用例数，也不代表实际设备或音视频模型性能。
- 接入限制包括直接调用轻量 HTTP 服务时需要固定长度的请求体、较小的客户端超时可能遇到首次分块加载，以及 60 秒无数据连接超时。未对旧的第三方接入方作出兼容性保证。
- 仓库生产配置包括 nginx 分流 /api、/personal-api 与 /uploads，带哈希静态资源缓存 7 天。容器使用 Python 3.11 和 Node 22，Neo4j 配置的堆为 512 至 768 MiB，页缓存为 256 MiB。仅审阅配置，本次没有实际启动生产容器、Neo4j、云端 Worker/D1、外部大模型或推送服务。尚待验证长时间稳定性、持续写入、真实移动设备、多进程缓存开销和目标机资源配额。
- 如后续获准部署，先在副本上确认索引构建时间、剩余空间、写吞吐及服务启动窗口。旧代码可以读取带新增索引的库。回退代码不会自动释放新增索引空间。
