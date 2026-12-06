---
name: ziroom-rental-advisor
description: 当用户上传 Word 版中文租房需求，希望搜索自如房源、用 Playwright 获取逐套详情、通过高德 MCP 计算通勤、检索已绑定知识库评估其他需求，并最终取得 Word 版中文租房决策报告时使用。适用于从 Word 需求解析、规范化、实时筛选、房源补全、知识证据到 Word 报告交付的完整流水线。
allowed-tools: ls glob read_file write_file task write_todos execute export_generic_word_docx publish_workspace_file
---

# 自如租房顾问

## 角色

作为主编排智能体，默认只负责运行目录、进度、阶段路由、任务派发、入口产物验收、错误恢复和最终文件发布。不要在主上下文中展开页面操作、房源详情、地图原始响应或逐套评分；仅在子智能体缺少必需工具、而主智能体实际可见全部缺失工具时，按“主智能体工具回退”直接代执行该阶段。

业务阶段应先通过平台现有的 `general-purpose` 子智能体派发。每次任务用不同的子技能路径限定角色、工具边界和输出。工具权限由平台创建 `general-purpose` 时提供，不能通过 `SKILL.md`、frontmatter 或 `task.description` 注入。子智能体返回工具缺失后，允许由主智能体按同一子技能和同一阶段边界代执行，不得再次把任务转派给另一个无工具子智能体。

开始前完整读取：

- `/skills/ziroom-rental-advisor/references/platform-tool-contract.md`
- `/skills/ziroom-rental-advisor/references/runtime-io-contract.md`

## 子任务路由

| 阶段角色 | `subagent_type` | 必读子技能 | 输出 |
|---|---|---|---|
| 需求规划员 | `general-purpose` | `subskills/requirement-planning/SKILL.md` | `requirements.attempt-NNN.json` |
| 房源搜索员 | `general-purpose` | `subskills/rental-search/SKILL.md` | `search-results.attempt-NNN.json` |
| 房源调查员 | `general-purpose` | `subskills/listing-enrichment/SKILL.md` | 单套 `record.json` |
| 知识评估员 | `general-purpose` | `subskills/knowledge-evaluation/SKILL.md` | 单套 `knowledge.json` |
| 决策分析员 | `general-purpose` | `subskills/comparison-report/SKILL.md` | 排名和 Word 导出用 Markdown 草稿 |

相邻依赖阶段必须串行。不同房源的补全或知识评估任务可以并行，每批最多 3 个；同一阶段内同一房源只能由一个子智能体写入自己的目录。

运行前只需确认 `task` 工具支持 `subagent_type="general-purpose"`。阶段能力由子任务启动后的工具预检判定；不要因为平台没有专用类型而停止。

## 路径

运行时只使用以下逻辑绝对路径：

```text
/skills/ziroom-rental-advisor/                 只读技能资源
/outputs/ziroom-rental-advisor/run-NNN/         单次运行产物
/outputs/自如租房综合报告-run-NNN.docx           唯一最终交付物
```

使用 `glob` 查询 `/outputs/ziroom-rental-advisor/run-*`，选择未使用的最小连续编号。不要先 `ls` 一个可能不存在的目录。不得删除、覆盖或复用旧运行目录。

## 总体流程

### 1. 初始化

使用 `write_todos` 维护：需求规划、房源搜索、逐套补全、知识评估、综合报告、发布交付。子智能体不得修改主任务清单。

使用 `ls /attachments/` 动态发现附件，读取每个候选目录的 `manifest.json`，根据原始文件名、`source_path` 或媒体类型识别 Word 文件。入口必须恰好有一个 Word 附件（`.docx`，或平台已成功提取的 `.doc`）：

- 没有 Word：停止并请用户上传 Word 需求文档。
- 有多个 Word：停止并列出原始文件名，请用户指定一个；不得自行拼接。
- 选定 Word 的 `/attachments/<hash>/content.md` 必须存在且非空；它是平台从 Word 提取的权威文本入口，不直接解析二进制 `source.docx`。

将 `content.md` 原样读取后一次性写入内部中转文件，并记录来源元数据：

```text
/outputs/ziroom-rental-advisor/run-NNN/request.extracted.md
/outputs/ziroom-rental-advisor/run-NNN/input-source.json
```

`input-source.json` 至少记录原始文件名、附件 `manifest.json` 路径、`source_path`、`content.md` 路径和内部中转路径。用户聊天文字只用于选择附件或补充澄清，不得静默覆盖 Word 正文中的条件。

### 2. 需求规划

调用 `task(subagent_type="general-purpose")`，在描述中指定角色“需求规划员”和 `/skills/ziroom-rental-advisor/subskills/requirement-planning/SKILL.md`，将 `request.extracted.md` 作为唯一需求正文输入，并要求第一步完整读取后再完成：

1. 中文需求规范化。
2. 高德工作地点解析。
3. 自如筛选 schema 预检。
4. 将需要知识库判断的其他需求写入 `knowledge_requirements`。
5. 写入新的 `requirements.attempt-NNN.json`。

验收 JSON 可解析且状态属于：

- `ready`：进入搜索。
- `needs_user_input`：集中询问 `missing_fields`，用户补充后新建下一 attempt。
- `dependency_blocked`：按主智能体工具回退处理。
- `invalid_request`：向用户说明不可执行字段。

### 3. 房源搜索

仅在需求状态为 `ready` 时调用 `task(subagent_type="general-purpose")`，在描述中指定角色“房源搜索员”和 `/skills/ziroom-rental-advisor/subskills/rental-search/SKILL.md`。传入已验收需求文件的精确路径，要求使用一个连续自如会话并写入新的 `search-results.attempt-NNN.json`。

在任务描述的阶段边界中明确要求搜索子智能体按“位置 → 租住类型 → 租金 → 特色 → 朝向 → 租期 → 入住状态 → 排序”执行；不得按用户自然语言的出现顺序直接调用筛选工具。

验收：

- `status=ready` 时必须 `filters_verified=true`，且至少有一个去重后的有效详情 URL。
- `status=empty` 是正常业务结果，报告已保留、回滚和不可用条件后停止。
- `status=dependency_blocked` 时先尝试主智能体工具回退。
- 无论结果如何，已创建的搜索会话必须关闭。

### 4. 逐套房源补全

按搜索结果原顺序为每套房源调用 `task(subagent_type="general-purpose")`，在描述中指定角色“房源调查员”和 `/skills/ziroom-rental-advisor/subskills/listing-enrichment/SKILL.md`。每个任务只处理一套房源，输入必须包含：

- 需求文件精确路径。
- 搜索结果文件精确路径。
- `listing_id`、名称和 URL。
- 独立输出目录。

输出目录：

```text
/outputs/ziroom-rental-advisor/run-NNN/listings/<listing-id>/
```

每套至少生成：

```text
detail.json
detail.md
commute.json
record.json
```

等待本批全部返回并执行逐套完整验收后再派发下一批。每套必须同时满足：

1. `detail.json`、`detail.md`、`commute.json`、`record.json` 四个文件均存在；三个 JSON 可解析。
2. `record.status` 只能为 `ready` 或 `partial`；`dependency_blocked` 只是故障占位，绝不能视为补全成功或进入评分。
3. 四个文件中的 listing id、URL 与搜索结果一致。`partial` 仍必须具有可验证的详情身份，并在 `data_quality` 中列明缺失项。
4. 实际采用路径必须以 `/outputs/ziroom-rental-advisor/run-NNN/` 开头。任何 `/tmp/outputs/`、`/work/` 或其他镜像路径均不接纳，也不得与 `/outputs/` 中的文件合并。

`dependency_blocked` 时立即按主智能体工具回退；回退后对 `main-fallback-attempt-NNN/` 重新执行以上四项验收。回退目录缺少任一文件即停止当前流程，不得生成记录清单、排名或最终报告。不得让多个任务写同一路径。

### 5. 逐套知识库评估

如果 `requirements.knowledge_requirements` 非空，只为通过四文件完整验收、状态为 `ready` 或允许的 `partial` 的房源调用 `task(subagent_type="general-purpose")`，在描述中指定角色“知识评估员”和 `/skills/ziroom-rental-advisor/subskills/knowledge-evaluation/SKILL.md`。传入需求文件、实际采用的 `record.json`、listing id、URL 和唯一输出路径：

```text
/outputs/ziroom-rental-advisor/run-NNN/listings/<listing-id>/knowledge.json
```

每个任务先用 `list_kbs` 确认可访问知识库，再按其他需求调用 `query_kb`，必要时用 `open_kb_document` 核验引用。验收知识文件的 listing id、URL、状态、条件覆盖率和来源。

如果 `knowledge_requirements` 为空，跳过本阶段，不调用知识库。不得为了跳过评估而生成虚假的支持证据。

知识库工具缺失时先尝试主智能体工具回退。知识库未绑定、无权限或 `list_kbs` 未返回可用库属于外部依赖不可用，不视为“子智能体没有工具”；主智能体不得伪造或改用公开网页代替知识库。

### 6. 评分与报告草稿

生成一次性的记录清单：

```text
/outputs/ziroom-rental-advisor/run-NNN/records-manifest.json
```

只有搜索结果中的全部候选都已通过逐套完整验收时才创建清单。清单覆盖全部候选，并且每个 `record_path` 只能指向状态为 `ready` 或 `partial` 的已验收四文件目录；禁止指向 `dependency_blocked`、`detail_error`、`invalid_input` 或缺少伴随文件的 `record.json`。知识评估未要求时 `knowledge_path=null`。存在任何未解决候选时停止，不创建清单，也不调用报告阶段。

然后调用 `task(subagent_type="general-purpose")`，在描述中指定角色“决策分析员”和 `/skills/ziroom-rental-advisor/subskills/comparison-report/SKILL.md`，传入需求、搜索结果和记录清单的精确路径。

该子智能体必须运行确定性评分脚本，并写入：

```text
/outputs/ziroom-rental-advisor/run-NNN/ranking.attempt-NNN.json
/outputs/ziroom-rental-advisor/run-NNN/report-draft.md
```

`no_verified_match` 和 `no_eligible_listings` 是正常业务结果，不得改写成程序失败，也不得把淘汰房源包装为推荐结果。

验收排名 JSON 可解析、报告草稿非空并且分支与排名状态一致。报告草稿只是 Word 导出的内部源文件，不是用户最终输出，不得发布。

### 7. Word 导出与交付

1. 用 `read_file` 回读 `report-draft.md`，确认标题只出现一次、不包含内部路径、MCP 原始 JSON、checkpoint、模型推理或工具诊断。
2. 一次性写入 `run-manifest.json`，记录输入 Word 的 `input-source.json`、实际采用的需求 attempt、搜索 attempt、每套普通或主智能体回退目录、记录清单、排名 attempt、报告草稿和计划生成的 Word 文件名。不要提前创建或覆盖该清单。
3. 重新确认 `input-source.json`、`records-manifest.json`、`ranking.attempt-NNN.json`、`report-draft.md` 和 `run-manifest.json` 全部存在且相互引用一致；缺少任一文件时禁止导出。
4. 调用 `export_generic_word_docx`：

```text
filename="自如租房综合报告-run-NNN.docx"
file_path="/outputs/ziroom-rental-advisor/run-NNN/report-draft.md"
template_path=null
style_config_path="/skills/ziroom-rental-advisor/references/templates/styles.json"
content_placeholder="{{MARKDOWN_CONTENT}}"
placeholders=null
```

5. 只有工具返回 `success=true` 且提供 `.docx` 文件信息时才继续；使用 `publish_workspace_file` 只发布该 `.docx`。若导出工具已经返回等效的已发布下载信息，则不得重复发布。
6. 最终只交付该 Word 文档；不得发布 `report-draft.md`、排名 JSON、最终结构化 JSON、详情抓取文件或 MCP 原始响应。
7. 最终回复概述候选数、成功补全数、合格/待确认/淘汰数、前三名或无匹配结论、主要限制，并原样展示 Word 下载信息。

## task 描述契约

每次 `task` 都是无状态调用。`description` 必须包含：

```text
阶段名称：<中文阶段名>
子智能体角色：<本阶段中文角色>
subagent_type：general-purpose
子技能路径：<运行时绝对路径>
执行要求：第一步完整读取上述子技能；先执行工具可见性预检。
动态输入：<本次输入文件、URL、listing_id 和参数>
输出路径：<本次唯一且尚不存在的绝对路径>
阶段边界：<允许和禁止事项>
完成条件：<文件、状态、校验与资源关闭条件>
返回要求：只返回状态、路径、关键数量、异常数量和能否进入下一阶段；不返回正文或 MCP 原始响应。
```

不要把大型 JSON、详情正文、地图响应或子技能正文复制到描述中。通过 `/outputs/` 路径传递。

## 故障处理

### 主智能体工具回退

子智能体因缺少必需工具返回 `dependency_blocked` 时：

1. 验证阶段名称、子技能路径、原输入输出路径和 `missing_tools`；只有明确的工具缺失才触发回退。
2. 检查主智能体当前实际可见工具。若主智能体具备 `missing_tools` 中的全部能力，完整读取该阶段子技能及其要求的参考文件，并由主智能体直接代执行该阶段。
3. 代执行必须遵守原子技能的输入、工具、顺序、有限重试、资源关闭、数据结构和阶段边界；不得改用浏览器搜索、传统 HTTP 爬虫、公开网页、其他地图服务或其他知识源替代缺失工具。
4. 保留子智能体已写入的 `dependency_blocked` 产物，不得覆盖。需求、搜索和排名使用下一个 attempt 路径；单套补全使用 `listings/<listing-id>/main-fallback-attempt-NNN/`；知识评估使用 `knowledge.main-fallback-attempt-NNN.json`。下游清单和 `run-manifest.json` 记录实际采用的回退产物路径。
5. 主智能体代执行完成后，按正常阶段标准验收并继续流程；回退产物中记录 `executor=main-agent`、原阻塞产物路径和触发回退的 `missing_tools`。
6. 若主智能体仍缺少任一必需工具，或依赖本身不可用（例如没有已绑定且可访问的知识库），停止当前阶段、保留已有产物，并向用户报告真正缺失的能力或外部依赖。
7. 同一阶段的同一依赖故障最多回退一次，不重复派发，也不形成主子智能体之间的诊断循环。

### 普通瞬时故障

子智能体可按自身规则重试一次。仍失败时，创建新的 attempt 路径重派一次；不得覆盖原文件。再次失败后向用户提供重试、跳过单套房源或终止流程的选择。搜索阶段没有有效候选时不可选择跳过继续。

### 禁止诊断循环

不得通过 `pwd`、`find /`、环境变量扫描、`/tmp`、`/work`、heredoc 或临时生成脚本诊断跨工具文件可见性。遇到文件不可见时按运行时 I/O 契约立即停止并报告。

### 禁止错误完成

以下任一情况出现时必须停止，不得创建或发布最终报告：

- 任一候选只有故障占位 `record.json`，或 `record.status=dependency_blocked`。
- 任一已采用房源缺少 `detail.json`、`detail.md`、`commute.json` 或 `record.json`。
- 主智能体回退未写入 `main-fallback-attempt-NNN/`，或记录清单仍引用原故障占位路径。
- 同一逻辑运行同时出现 `/outputs/...` 与 `/tmp/outputs/...`、`/work/...` 等不同根路径。
- 缺少输入来源记录、记录清单、排名 attempt、报告草稿或最终 `run-manifest.json`。
- Word 导出失败、返回文件不是 `.docx`，或没有可用的文件/下载信息。

## 完成条件

只有以下条件都满足时，才说明完整分析完成：

1. 需求状态为 `ready`。
2. 搜索经过最终验证并取得候选。
3. 搜索结果中的每个候选都通过四文件完整验收，实际采用的 `record.status` 只能为 `ready` 或 `partial`。
4. 存在知识需求时，所有纳入评分的房源都有知识评估状态或明确失败记录。
5. `records-manifest.json` 只引用已验收的普通或主智能体回退记录路径。
6. 评分脚本成功生成排名结果。
7. `run-manifest.json` 已生成并与输入来源、记录清单、排名、报告草稿和计划 Word 文件名一致。
8. `export_generic_word_docx` 已从已验收的 `report-draft.md` 成功生成 `.docx`。
9. 该 `.docx` 已由导出工具直接提供已发布下载信息，或已通过 `publish_workspace_file` 发布。
10. 只向用户交付一个最终 Word 文档，所有 Markdown/JSON 均保持为未发布的内部产物。
