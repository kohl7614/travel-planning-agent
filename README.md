# Travel Planning Agent · AI 智能旅行规划助手

[![CI](https://github.com/kohl7614/travel-planning-agent/actions/workflows/ci.yml/badge.svg)](https://github.com/kohl7614/travel-planning-agent/actions/workflows/ci.yml)
[![License: MIT](https://img.shields.io/badge/License-MIT-yellow.svg)](LICENSE)

一个面向真实出行场景的智能旅行规划系统。用户可以用自然语言或表单描述需求，系统会通过规则路由与 LangGraph 状态机完成需求澄清、目的地推荐、交通与住宿选择、餐饮偏好记录、逐日行程和预算汇总，并在对话中以流式输出和可交互卡片呈现结果。

项目分为两个独立服务：`backend/` 是 FastAPI + LangGraph 的 Agent 服务，`frontend/` 是 React 19 + Next.js 16 的 Web 客户端。

## 核心功能

- **多入口对话**：支持自然语言咨询、结构化出行表单、交通/酒店卡片提交，以及直查通道（例如直接问某天某趟高铁）。
- **规划状态机（7 个状态、6 步主流程）**：需求收集 → 目的地推荐 → 交通规划 → 住宿规划 → 行程生成 → 预算汇总；餐饮偏好默认随表单/住宿步骤记录，用户要求改餐饮时才进入 `food_planning` 状态。可回退、可改天数、可更换目的地或交通方式；支持多城行程（天数下限 = 城市数 × 2）。
- **真实数据查询**：通过 MCP 接入 12306、飞常准、高德地图、Aigohotel 等数据源，车次、航班、酒店、路线和天气均由工具或后端代码查询。
- **卡片式人机协同**：交通和住宿候选由代码查询并生成卡片，用户确认后写回状态；也支持全程自动确认，由代码按规则代选。
- **流式交互**：SSE 推送 token、阶段状态、卡片、行程清单和错误；非规划类对话边生成边发送，规划类回复在完整生成并校验后分段发送。
- **行程与预算**：逐日行程结构硬校验、缺项补齐、路线检查、预算明细；支持在线质检告警与行程清单落库（质检只记录日志/告警，不拦截回复）。
- **长期记忆**：用户旅行风格、饮食禁忌、住宿和餐饮偏好等写入 LangGraph Store，跨会话复用。
- **工程化能力**：JWT 鉴权、统一响应/异常、结构化日志、Prometheus 指标、Redis 分布式会话锁、离线回放测试、路由评测与行程质量评测；登录/注册、发消息和卡片提交有固定窗口限流；GitHub Actions 运行后端单元测试、离线回放、前端构建和 Docker 镜像构建。

## 技术栈

**后端**：Python 3.13、FastAPI、Uvicorn、LangGraph 1.x、LangChain、langchain-mcp-adapters、FastMCP、PostgreSQL 17、SQLAlchemy 2 async + asyncpg、Redis、Pydantic v2、pydantic-settings、Jinja2、PyJWT、bcrypt、loguru、Prometheus Client、DeepEval（可选评测）。

**前端**：React 19、Next.js 16、TypeScript、Redux Toolkit、React Redux、Tailwind CSS、react-window、腾讯位置服务 WebGL JS API。

## 系统架构

```
Next.js Web Client
   │  REST + SSE（JWT）
   ▼
FastAPI (api/v1)
   │
   ├─ 规则层 detect_intent
   ├─ 直查通道（车次/航班，命中则跳过 LLM 路由）
   ├─ LLM 路由 chat_route (structured output)
   │
   ├─ 天气直查在闲聊通道
   ├─ 快速通道且表单自动确认 → express_planning
   ├─ 其余 → LangGraph 状态机
   │        └─ TravelState
   │             ├─ 步骤提示词 + 工具表（Jinja2 + 中间件）
   │             ├─ 状态推进 / 回退 / 记忆工具
   │             ├─ 交通、住宿卡片流程（代码查候选）
   │             ├─ 行程结构校验与预算
   │             └─ 短期记忆 Checkpointer / 长期记忆 Store
   │
   └─ chat_contract_service：一轮对话总调度（路由、直查/快速通道/状态机、清单、落库）
              └─ chat_stream_executor：清理回复、拼行程、推卡片
             │
             ▼
   PostgreSQL（业务表 + Checkpointer + Store）
   Redis（城市缓存 + 会话锁 + 直查状态 + 卡片/签名缓存）
   MCP 工具（12306、航班、高德、酒店、天气、联网搜索）
```

### 规划步骤

```mermaid
flowchart LR
  A[需求收集] --> B[目的地推荐]
  B --> C[交通规划]
  C --> D[住宿规划]
  D --> F[行程生成]
  F --> G[预算汇总]
  D -.-> E[餐饮规划]
  E -.-> F
```

交通与住宿是“代码掌握候选”的两步：后端查询真实车次、航班、自驾路线与酒店，手动模式以卡片交给用户选择，自动模式由代码按规则代选并直接写状态。模型只负责理解用户意图、调用本步骤允许的工具和生成文字，不直接编造交通或住宿数据。

正常主流程是 6 步；餐饮状态只在用户要求改餐饮时通过回退进入，默认餐饮偏好随表单/住宿步骤记录。

## 关键设计

### 1. 状态机 + 步骤中间件

这里的“状态机”是业务状态机，不是为每一步单独建一个 LangGraph 节点：LangGraph 运行时仍是一个单 Agent 的 model ↔ tools 循环，`current_step` 加 `step_config` 决定本轮注入的提示词、工具集和闸门。这样回退、改需求不需要维护七套子图；代价是必须用代码把工具的可用范围卡紧，不能只靠 prompt。

`app/core/state.py` 用 `TravelState` 描述全流程状态。几个结果字段使用自定义 reducer：

- `None` 表示本轮没有修改；
- `"__CLEAR__"` 表示显式清空；
- 其余值按最后一次写入覆盖。

`app/agents/handoffs/step_config.py` 为七个状态分别配置提示词、工具集和前置条件（正常流程会跳过餐饮状态）。`app/core/middleware.py` 在每次调用模型前按 `current_step` 渲染提示词、收放工具表，避免模型提前执行后续步骤的工具。

### 2. 路由与两条快速通道

- 明显的单趟车次/航班查询先由规则和 `try_direct_ticket_query` 直查，命中就不调用 LLM 路由；表单或卡片续跑也直接跳过路由。
- 其余消息用 `chat_route` 的结构化输出判断是否规划并选择技能。
- 规则层 `detect_intent` 补充确定性表达：确认语、天气问法、回退/规划噪音、自动确认等；天气查询在路由为闲聊后由代码直查。
- 直查通道用于单车次、单航班或天气问题，不进入状态机。
- 快速通道用于用户在表单中勾选“全程自动确认”的场景，一次请求完成数据查询、候选挑选、行程生成和预算汇总。

### 3. SSE 事件流与会话串行

`app/core/event_stream.py` 定义事件协议；`app/services/chat_contract_service.py` 负责一轮对话的总调度（路由、直查/快速通道/状态机、清单、落库）；`app/services/chat_stream_executor.py` 负责执行状态机/闲聊分支及后处理。同一会话使用 Redis 分布式锁串行处理；Redis 不可用时自动降级为进程内 `asyncio.Lock`。流式帧会携带角色、内容、卡片、行程清单、错误和完成状态。

### 4. 卡片交互

`app/capabilities/` 下按交通方式组织（train / flight / driving / hotel）。每类能力都包含：

- 候选数据结构与校验（`*_skill_schema.py`）
- 固定流程（`*_flow.py`）
- Agent 工具入口（`*_agent_tool.py`）
- 提交接口（`app/api/v1/skills.py`）

前端 `components/skills/` 使用同一套注册表按 `skill_name` 渲染卡片，提交后继续推进状态机。

### 5. 数据与记忆

- 业务数据：用户、会话、消息、行程清单四张表（`app/models/`，另附 `init.sql`）。
- 短期记忆：LangGraph `AsyncPostgresSaver`，以会话 ID 作为 `thread_id`。
- 长期记忆：LangGraph `AsyncPostgresStore`，写入用户偏好和历史目的地，由 `app/tools/memory_tools.py` 与 `app/core/store.py` 管理。

## 目录结构

```
travel-planning-agent/
├── backend/
│   ├── app/
│   │   ├── api/v1/           # 用户、会话、消息(SSE)、城市、卡片提交、行程清单、地图
│   │   ├── agents/           # 路由、状态机装配、步骤配置
│   │   ├── capabilities/     # 交通/住宿候选查询、卡片结构与提交流程
│   │   ├── core/             # 状态、事件流、意图识别、中间件、记忆、指标
│   │   ├── mcp_core/         # MCP 客户端与自建天气/搜索服务
│   │   ├── models/           # SQLAlchemy ORM
│   │   ├── services/         # 执行器、快速规划、直查、渲染、质检、地图等
│   │   ├── tools/            # 状态推进、回退、行程、记忆工具
│   │   └── scripts/          # 城市同步、静态地图迁移
│   ├── evaluation/           # 路由与行程质量评测用例
│   ├── tests/                # MCP 样例夹具与离线回放
│   ├── scripts/init_db.py    # 建表脚本
│   ├── init.sql              # 业务表 SQL（可选）
│   ├── pyproject.toml
│   ├── Dockerfile
│   └── uv.lock
├── frontend/
│   ├── app/                  # Next.js App Router 页面
│   ├── components/           # 会话、卡片、地图、侧边栏与通用组件
│   ├── lib/                  # API 客户端、类型与持久化
│   ├── store/                # Redux Store 与切片
│   └── Dockerfile            # Next.js standalone 镜像
├── docker-compose.yml        # PostgreSQL + Redis 本地依赖
├── docker-compose.app.yml    # 后端 + 前端应用容器
└── .github/workflows/ci.yml  # 后端单元测试 + 离线回放、前端构建、Docker 镜像构建
```

## 快速开始

```bash
git clone https://github.com/kohl7614/travel-planning-agent.git
cd travel-planning-agent
```

### 前置条件

- Python 3.13（推荐直接用 `uv` 管理）
- Node.js 20.9+ 与 npm
- Docker Desktop
- 可选：如启用 12306 MCP，需要 `npx`（Node.js 自带）

### 1. 启动基础设施

```bash
docker compose up -d
```

默认会创建并启动：

- PostgreSQL 17（pgvector 镜像），端口 `5432`，数据库 `travel_planner_db`，用户 `travel_user`
- Redis 7，端口 `6379`

### 2. 启动后端

```bash
cd backend
cp .env.example .env
# 编辑 .env，至少填写 DASHSCOPE_API_KEY；需要真实交通/酒店数据时填写对应服务的 key
uv sync
uv run python scripts/init_db.py
uv run uvicorn app.main:app --reload --port 8000
```

Windows 上也可以使用项目提供的兼容启动脚本：

```bash
uv run python -m app.run
```

接口文档：<http://127.0.0.1:8000/docs>

### 3. 启动前端

```bash
cd frontend
cp .env.example .env.local
# 填写 NEXT_PUBLIC_QQ_MAP_KEY（地图展示需要）
npm install
npm run dev
```

打开 <http://127.0.0.1:3000>。首次使用需在页面右上角注册并登录。

### 4. 至少需要的外部配置

| 变量 | 用途 | 是否必需 |
| --- | --- | --- |
| `DASHSCOPE_API_KEY` | 千问对话模型、MCP 联网搜索 | 必需 |
| `POSTGRES_*` | 业务表、Checkpointer、Store | 必需 |
| `REDIS_*` / `CACHE_BACKEND` | 会话锁、直查状态、卡片和签名缓存、城市缓存 | 多进程部署必需；默认 `redis`，离线测试可用 `memory` |
| `JWT_SECRET_KEY` | 登录令牌签名 | 必需（请生成 32 位以上随机值）；生产环境不达标会拒绝启动 |
| `AMAP_API_KEY` | 天气、地图、路线 | 视觉与天气功能必需 |
| `QQ_MAP_KEY`（前端） | 行程地图展示 | 地图功能必需 |
| `VARIFLIGHT_API_KEY` | 航班查询 | 航班功能需要 |
| `AIGOHOTEL_MCP_API` | 酒店查询 | 酒店功能需要 |
| `TAVILY_API_KEY` | 联网搜索 | 搜索功能需要 |
| `LANGSMITH_*` | 链路追踪 | 可选 |
| `DEEP_SEEK_API_KEY` | DeepSeek 长回复摘要压缩 | 可选（未配置时摘要退回截断预览） |
| `CORS_ORIGINS` | 允许访问的前端来源，逗号分隔 | 必需；默认本机 3000 端口 |
| `METRICS_TOKEN` | `/metrics` 访问令牌 | 生产环境建议必需 |
| `PUBLIC_BASE_URL` | 地图封面图对外访问地址 | 地图功能需要；本地填 `http://127.0.0.1:8000` |

生成 JWT 密钥（生产环境另需为 `METRICS_TOKEN` 生成一个随机值）：

```bash
python -c "import secrets; print(secrets.token_urlsafe(48))"
```

### Docker 部署

快捷启动只起基础设施；应用容器化用下面的方式（需要先准备 `backend/.env`）：

```bash
cp backend/.env.example backend/.env
# 编辑 backend/.env：填 DASHSCOPE_API_KEY 等；生产环境设置 APP_ENV=production、JWT_SECRET_KEY、CORS_ORIGINS、METRICS_TOKEN
export NEXT_PUBLIC_QQ_MAP_KEY=你的腾讯地图 key   # 也可以写在根目录 .env，供 compose 构建前端时读取
docker compose -f docker-compose.yml -f docker-compose.app.yml up -d --build
```

- 后端：<http://127.0.0.1:8000>，容器内先执行 `scripts/init_db.py` 再启动 Uvicorn；
- 前端：<http://127.0.0.1:3000>；
- 默认 CORS 只允许本机 3000，外部域名需在 `CORS_ORIGINS` 里补；
- Docker 中的 `backend` 使用 Redis 服务，`CACHE_BACKEND=redis` 会在 compose 覆盖；
- CI 在 `.github/workflows/ci.yml`：后端单元测试（pytest）、离线脚本回放、前端生产构建、两个 Docker 镜像构建。

## 本地验证

### 单元测试

```bash
cd backend
uv run pytest -q
```

### 离线回放

`tests/offline/run_offline.py` 使用脚本化的假 LLM、内存 Checkpointer/Store 和假 MCP 工具，跑通整条规划链路，不连接数据库，也不访问外部服务。当前包含 37 个对话场景 + 4 项链路检查（交通/自驾卡片提交、工具表、graph 节点），合计 41 项。运行前需要有完整的 `.env`（值可以是占位符）：

```bash
cd backend
uv run python tests/offline/run_offline.py
```

### 评测

`evaluation/` 包含路由评测和行程质量评测用例，依赖模型 API 及数据库服务：

```bash
cd backend
uv run pytest evaluation -q
```

### 指标

`GET /metrics` 暴露 Prometheus 指标，包括路由、回复清理、天气注入、行程修复和目的地介绍等计数。

## 说明

- 项目中的密钥只放在本地 `.env` / `.env.local`，仓库内仅保留 `.env.example`。
- 交通、酒店和实时数据的可用性取决于第三方服务；未配置对应 key 时，相关链路会降级并给出明确提示。
- 刷新页面或切换会话时，历史消息、卡片已提交状态和行程清单从数据库恢复。
- 默认 `CACHE_BACKEND=redis` 时，会话锁、直查待补槽位、卡片候选和签名缓存通过 Redis 跨进程共享；Redis 不可用时自动降级为进程内实现并打警告，生产多 worker 必须保证 Redis 可用。
- SSE 连接、`_TURN_TASKS` 和在线质检后台任务仍属于单进程执行；多副本部署建议按会话做粘性路由，或把后台任务迁移到集中队列。
- 生产环境 `APP_ENV=production` 会检查 JWT 密钥、禁止 `CORS_ORIGINS=*`；未配置 `METRICS_TOKEN` 时 `/metrics` 返回 403；所有响应带基础安全头（HSTS 只在生产环境发送）。
- 已对登录/注册、发消息和卡片提交加固定窗口限流；其他管理接口没有全局限流。前端把 JWT 存在 localStorage；对话正文目前是安全转义 + 换行展示，没有接入完整 Markdown 渲染。

## License

MIT License. 见 [LICENSE](LICENSE)。
