# 平台工具契约

## 原则

`task` 只启动平台注册的 `general-purpose` 子智能体，不能通过调用参数临时授予工具。`SKILL.md` 和 frontmatter 也不能注册 MCP。

平台应让 `general-purpose` 能访问本技能各阶段所需的文件、自如、高德、知识库和脚本执行工具。如果工具按用户或会话动态加载，平台宜在 task 子智能体工厂中重新解析并注入。若工具只对主智能体可见，则子智能体写入 `dependency_blocked`，由主智能体按同一子技能代执行。

本技能所有阶段首次执行时都调用：

```text
task(subagent_type="general-purpose", description="...")
```

阶段隔离通过 `description` 中的中文角色、必读子技能路径、输入输出和边界实现，不依赖平台注册自定义 subagent type。
若首次执行返回明确的工具缺失，后续由主智能体直接回退执行，不再调用另一个子智能体。

## 主智能体入口与出口能力

主智能体必须具备：

- `ls`、`read_file`、`write_file`：动态发现 Word 附件，读取 `manifest.json` 与平台提取的 `content.md`，写入内部中转文件。
- `export_generic_word_docx`：把已验收的 Markdown 报告草稿导出为唯一最终 `.docx` 交付物。
- `publish_workspace_file`：仅当导出工具未直接返回已发布下载信息时，发布它生成的 `.docx`；不得发布内部 Markdown 或 JSON。

附件哈希路径每次不同，禁止硬编码。Word 二进制文件不直接交给业务阶段；初始需求通过 `/attachments/<hash>/content.md` 提取后写入 `/outputs/.../request.extracted.md`。综合报告子智能体只生成内部 Markdown 草稿，Word 导出由主智能体完成。

## 各阶段必需能力

### 需求规划阶段

需要：

- 文件读取和新文件写入。
- 高德文本地点检索或地址解析。
- 自如 `create_search_session`、`get_filter_schema`、`close_search_session`，用于 schema 预检。

不得应用正式筛选或获取房源详情。

### 房源搜索阶段

需要：

- 文件读取和新文件写入。
- `create_search_session`
- `get_filter_schema`
- `search_location`
- `select_filter_option`
- `set_filter_range`
- `set_sort`
- `get_results`
- `restore_checkpoint`
- `reset_filter`
- `close_search_session`

工具实际名称和参数以运行时 schema 为准。

### 房源补全阶段

需要：

- 文件读取和新文件写入。
- 基于 Playwright 的 `get_listing_detail`。
- 高德文本检索或地理编码。
- 用户通勤方式对应的路径规划工具。

### 知识评估阶段

需要：

- 文件读取和新文件写入。
- `list_kbs`
- `query_kb`
- `open_kb_document`
- 可选 `get_mindmap`、`search_kb_metadata`

平台必须为 `general-purpose` 选中或绑定至少一个当前用户可访问的已启用知识库，否则这些工具不会注入。不要注册或依赖非默认的 `read_kb_file`、`query_knowledge_graph`。

### 综合报告阶段

需要：

- 文件读取和新文件写入。
- 执行已有评分脚本的能力。

不需要自如搜索、详情读取、地图 MCP 或 Word 导出工具。

## 子智能体工具预检

每个 `general-purpose` 子任务在读取对应子技能后、第一次业务工具调用前检查当前可见工具。缺少本阶段必需工具时，不得尝试替代实现；写入一次性故障产物：

```json
{
  "schema_version": "1.1",
  "status": "dependency_blocked",
  "subagent_type": "general-purpose",
  "stage": "rental-search",
  "missing_tools": ["create_search_session"],
  "message": "平台未向当前子智能体暴露必需工具"
}
```

主智能体收到该产物后，检查自身是否具备全部 `missing_tools`。具备时按主技能的“主智能体工具回退”直接代执行；仍有缺失时才将其作为平台依赖故障报告。

## 平台启动自检

平台应在生产运行前确认 `general-purpose` 的实际工具集合覆盖上述全部阶段能力。若平台只能按阶段动态裁剪工具，则子任务工厂应根据任务 metadata 或描述中的阶段标识选择对应最小集合。
