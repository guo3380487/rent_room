---
name: knowledge-evaluation
description: 根据租房需求中的其他需求和单套房源事实，使用平台知识库工具检索相关资料、核验引用并生成可追溯的逐项知识证据。由 ziroom-rental-advisor 派发的 general-purpose 知识评估任务使用。
---

# 单套房源知识库评估

## 边界

只评估父任务指定的一套房源及 `requirements.knowledge_requirements`。不要搜索新房源、抓取详情、调用地图、修改 `record.json`、跨房源排名或派发其他子智能体。

开始前完整读取：

- `/skills/ziroom-rental-advisor/subskills/knowledge-evaluation/references/kb-tools.md`
- `/skills/ziroom-rental-advisor/references/platform-tool-contract.md`
- `/skills/ziroom-rental-advisor/references/runtime-io-contract.md`
- `/skills/ziroom-rental-advisor/references/data-schema.md`

## 工具预检

确认当前可见 `list_kbs`、`query_kb`、`open_kb_document` 以及文件读取和新文件写入能力。`get_mindmap`、`search_kb_metadata` 可选。

缺少必需工具时，在父任务指定的 `knowledge.json` 路径写入 `status=dependency_blocked`、`subagent_type=general-purpose`、`stage=knowledge-evaluation` 和 `missing_tools`，然后停止。该产物用于通知父任务按主智能体工具回退处理；子智能体自身不得尝试替代实现。

## 输入

读取父任务给出的精确需求文件和单套 `record.json`。确认 listing id、URL 和房源身份一致。

如果 `knowledge_requirements` 为空，写入 `status=not_required`，不要调用知识库。

## 选择知识库

1. 调用 `list_kbs` 获取当前用户与当前智能体真正可访问的知识库。
2. 如果需求指定 `knowledge_base.name` 或 `db_id`，只使用列表中匹配的库。
3. 如果未指定且只有一个可用库，使用该库。
4. 如果存在多个库，优先按知识库描述与租房、小区、社区或生活配套主题匹配；无法可靠选择时输出 `needs_user_input` 和简短候选，不要逐库无界检索。
5. 不得硬编码列表中未返回的库名。

## 逐项检索

为每个知识需求构造精简查询，包含：

- 城市、行政区、小区或房源位置标识。
- 需求主题和同义业务词。
- 需要判断的具体事实。

例如：

```text
武汉 洪山区 关山春晓 小区 夜间噪声 安静程度 临街
```

不要复制整个需求文件或详情 JSON。每个条件先调用一次 `query_kb`；结果不足时最多换一个同义查询。需要核验引用原文时，使用返回的同库 `file_id` 调用 `open_kb_document`，只读取相关窗口。

`get_mindmap` 只用于不清楚知识库主题结构时；`search_kb_metadata` 只用于需要按明确元数据筛选候选文件时，并遵循游标分页。不要用它们代替正文检索。

## 证据判断

每项条件输出：

- `supported`：资料明确支持。
- `contradicted`：资料明确给出反例。
- `insufficient_evidence`：命中不足、内容含糊、时效不明或无法对应当前房源。
- `not_applicable`：该条件不适用于当前房源。

分数固定映射：`supported=100`、`contradicted=0`、`insufficient_evidence=50`。`not_applicable` 不参与平均。

置信度使用 `high`、`medium`、`low`、`unavailable`。只有资料能明确对应当前城市和小区/房源，且引用内容直接回答条件时才能使用 `high`。

不要把搜索相关性分数当成业务结论。不要把知识库没有提到某项需求解释为不满足。

## 引用

每条关键结论至少保留一个可追溯来源：知识库名称/ID、文件名、`file_id`、相关行或窗口、简短摘录。摘录只保存支持判断的必要片段，不复制整篇文档。

内部 `knowledge.json` 可以保存 `file_id` 以便追溯；最终用户报告不展示 chunk id、内部相关性 JSON 或模型推理。

## 硬性知识条件

知识需求默认是偏好，只影响匹配分。只有 `hard=true` 时才参与资格判断：

- `supported` 且置信度至少为 `medium`：视为已验证。
- `contradicted`、`confidence=high` 且 `authoritative=true`：可作为明确违反。
- 其他状态：进入 `unverified`，不得淘汰。

## 输出

只创建父任务指定的 `knowledge.json`，至少包含：

- 选中的知识库。
- listing id 和 URL。
- 每项条件、查询文本、状态、固定分数、置信度和来源。
- `overall_score`、`overall_confidence`、覆盖率、警告和错误。

返回时只报告状态、路径、评估条件数、支持/反对/证据不足数、覆盖率和能否进入评分，不返回检索正文。
