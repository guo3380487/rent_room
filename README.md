# 租房搜索 Agent

基于 **FastAPI、LangGraph 和 MCP** 的租房搜索后端。用户可以用自然语言或结构化条件提交需求；Agent 默认优先查询自如，在结果不足时再用网页搜索补充，并返回候选房源、来源状态和相关警告。

> 房源信息来自网页检索与页面解析，仅供参考，不代表实时可租或平台官方库存。请在联系出租方前自行核实信息。

## 功能概览

- 自然语言租房需求解析，也支持直接传入结构化条件。
- 使用 LangGraph 编排搜索流程：补充必要信息、查询自如、按需回退到网页搜索、汇总结果。
- 通过 MCP 调用自如与通用网页搜索服务。
- 可选接入 OpenAI-compatible 模型，用于条件抽取和结果总结；模型不可用时会回退到规则解析或确定性回复。
- 提供简单网页界面、REST API、来源状态和警告信息。
- 遇到登录、验证码或访问拒绝时，不绕过访问限制，并按来源返回状态。

## 架构

```text
浏览器 / API 客户端
        │
        ▼
    FastAPI
        │
        ▼
    LangGraph
    ├── prepare：解析需求，必要时询问城市
    ├── search_ziroom：优先查询自如 MCP
    ├── search_web：自如结果不足时查询网页搜索 MCP
    └── finish：过滤、合并结果并生成回复
```

项目包含两个 MCP Server 的源码，并通过同一个根目录 `.venv` 运行：

- **Ziroom MCP**：使用 Playwright 查询自如页面并获取房源详情。页面筛选能力以网站实际提供的选项为准；目前房间数条件不一定能直接应用。
- **cn-housing MCP**：通过 DuckDuckGo 发现公开网页并尝试抽取信息，不是房源平台官方 API，结果可能过期、缺少价格或遇到访问验证。

## 环境要求

- Python **3.11+**（项目已验证 Python 3.14）
- [uv](https://docs.astral.sh/uv/)
- Windows 上可用的 Chrome 或 Edge；也可以安装 Playwright Chromium
- 可选：OpenAI-compatible 模型服务及 API Key。未配置时仍可使用规则解析和默认回复

## 安装

在仓库根目录执行。以下命令适用于 Windows PowerShell：

```powershell
uv python pin 3.14
uv sync --all-packages --extra dev
Copy-Item .env.example .env
```

`uv sync` 会在仓库根目录创建 `.venv`，安装主应用及两个 MCP Server 所需依赖。无需为 Ziroom MCP 单独创建虚拟环境。

如果本机没有可用的 Chrome 或 Edge，可安装 Playwright Chromium：

```powershell
uv run python -m playwright install chromium
```

## 配置

编辑根目录 `.env`。该文件包含本机配置和密钥，**不要提交到 GitHub**；`.gitignore` 已忽略 `.env`。`.env.example` 是不含真实密钥的配置模板。

### MCP 服务路径

把路径改成你本机克隆仓库后的实际路径。Windows 示例：

```env
ZIROOM_MCP_COMMAND=D:/path/to/project/.venv/Scripts/python.exe
ZIROOM_MCP_ARGS=["-m","ziroom_mcp"]
ZIROOM_MCP_CWD=D:/path/to/project/playwright_with_ziroom-master/playwright_with_ziroom-master
ZIROOM_SEARCH_TIMEOUT_SECONDS=150

HOUSING_MCP_COMMAND=D:/path/to/project/.venv/Scripts/python.exe
HOUSING_MCP_ARGS=["server.py"]
HOUSING_MCP_CWD=D:/path/to/project/app/cn-housing-mcp
```

MCP 的 `*_ARGS` 必须是 JSON 数组。Ziroom 默认使用可见浏览器；只有确认目标网站支持时，才设置 `ZIROOM_HEADLESS=1`。

### 可选模型配置

```env
OPENAI_BASE_URL=https://你的模型服务/v1
OPENAI_API_KEY=你的密钥
OPENAI_MODEL=你的模型名称
OPENAI_TIMEOUT_SECONDS=45
```

API Key 只保存在后端环境中，不要放到前端代码、README 或提交记录里。模型主要用于抽取需求和组织回答，房源检索由 MCP 数据源负责。

更多可选项参见 `.env.example`，包括备用结果数量阈值、网页详情数量、MCP 超时和 checkpoint 文件路径。

## 启动

```powershell
uv run uvicorn app.main:app --reload
```

启动后可访问：

- 首页：<http://127.0.0.1:8000/>
- Swagger / OpenAPI：<http://127.0.0.1:8000/docs>
- 服务健康检查：<http://127.0.0.1:8000/health>
- MCP 服务与工具发现诊断：<http://127.0.0.1:8000/api/v1/providers/health>

`/api/v1/providers/health` 仅检查 MCP 服务能否启动并发现工具，不会执行房源搜索或打开自如搜索页面。

## API 使用

接口：`POST /api/v1/chat`

### 自然语言请求

```json
{
  "message": "上海浦东两室，预算5000-7000元，近地铁"
}
```

### 结构化请求

```json
{
  "criteria": {
    "city": "上海",
    "district": "浦东",
    "price_min": 5000,
    "price_max": 7000,
    "rooms": 2,
    "limit": 10
  }
}
```

### PowerShell 示例

```powershell
$body = @{
  criteria = @{
    city = "上海"
    district = "浦东"
    price_min = 5000
    price_max = 7000
    rooms = 2
    limit = 3
  }
} | ConvertTo-Json -Depth 5

$result = Invoke-RestMethod `
  -Uri "http://127.0.0.1:8000/api/v1/chat" `
  -Method Post `
  -ContentType "application/json; charset=utf-8" `
  -Body ([System.Text.Encoding]::UTF8.GetBytes($body))

$result | ConvertTo-Json -Depth 10
```

响应包含 `thread_id`、`message`、`criteria`、`listings`、`source_status`、`warnings`、`follow_up_questions` 和 `model_status`。房源字段中会提供来源、链接、获取时间、缺失字段或验证状态等信息。

## 会话与持久化说明

可以在后续请求中传回响应里的 `thread_id`，用于关联同一会话标识。**当前图没有启用 LangGraph checkpointer**，因此复用 `thread_id` 不会自动恢复之前的图状态；服务重启后也不会恢复会话。虽然配置中提供了 checkpoint 数据库路径，目前并未将持久化 checkpointer 接入图。

## 测试与代码检查

运行 Agent 单元测试和 lint：

```powershell
uv run python -m pytest -q
uv run ruff check app tests
```

检查 MCP 服务启动与工具发现（需先启动 FastAPI）：

```powershell
Invoke-RestMethod http://127.0.0.1:8000/api/v1/providers/health |
  ConvertTo-Json -Depth 10
```

运行 Ziroom MCP 离线协议测试（不访问真实网站）：

```powershell
Push-Location playwright_with_ziroom-master/playwright_with_ziroom-master
..\..\.venv\Scripts\python.exe -m pytest tests -m "not live" -v
Pop-Location
```

真实网站测试需要显式启用，可能打开浏览器并访问自如：

```powershell
$env:ZIROOM_LIVE_TEST = "1"
Push-Location playwright_with_ziroom-master/playwright_with_ziroom-master
..\..\.venv\Scripts\python.exe -m pytest tests -m live -v
Pop-Location
```

## 已知限制与安全边界

- 搜索结果是候选信息，不代表房源实时可租；请自行核验价格、状态和出租方信息。
- 网页结构、搜索结果和自如筛选选项可能变化；某项条件未应用时，不应将结果描述为已满足该条件。
- 遇到登录、验证码、反爬或访问拒绝时，不尝试绕过；停止该来源的自动访问，并在允许时使用备用来源。
- 项目当前没有用户认证、生产级限流或跨实例会话存储。公网部署前应补齐访问控制、密钥管理、监控及持久化方案。
- 部署和使用前，请确认遵守目标网站条款、适用法律法规及相关数据源的使用要求。

## 许可证

发布前请确认主项目及 `playwright_with_ziroom-master` 中代码、文档和资源的授权情况，并在仓库中补充与实际授权一致的 `LICENSE` 文件。未添加许可证前，不应默认他人可以自由复制、修改或再分发项目内容。
