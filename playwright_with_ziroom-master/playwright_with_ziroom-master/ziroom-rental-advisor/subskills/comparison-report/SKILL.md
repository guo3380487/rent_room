---
name: comparison-report
description: 读取自如租房需求、已验证搜索结果和逐套房源记录，运行确定性评分脚本，并生成供父任务导出 Word 的中文 Markdown 报告草稿。由 ziroom-rental-advisor 派发的 general-purpose 综合报告任务使用。
---

# 租房比较与报告

## 边界

只读取父任务给出的需求、搜索结果和记录清单，按清单读取逐套房源与知识证据，运行技能内已有评分脚本并生成 Word 导出用 Markdown 草稿。不要重新搜索房源、获取详情、调用地图或知识库、修改上游事实、导出 Word 或派发其他子智能体。

开始前完整读取：

- `/skills/ziroom-rental-advisor/references/data-schema.md`
- `/skills/ziroom-rental-advisor/references/scoring-rules.md`
- `/skills/ziroom-rental-advisor/references/report-template.md`
- `/skills/ziroom-rental-advisor/references/runtime-io-contract.md`

## 工具预检

需要文件读取、新文件写入以及执行已有 Python 脚本的能力。缺少时在父任务指定排名 attempt 路径写 `status=dependency_blocked`、`subagent_type=general-purpose`、`stage=comparison-report` 和 `missing_tools`，然后停止。该产物用于通知父任务按主智能体工具回退处理；子智能体自身不得尝试替代实现。

## 输入验收

1. 需求状态必须为 `ready`。
2. 搜索状态必须为 `ready`，且 `filters_verified=true`。
3. 记录清单必须列出每个候选的 `listing_id`、URL、记录路径、知识路径或失败原因。
4. URL、listing id 和搜索结果必须一致。
5. 存在 `knowledge_requirements` 时，每个可评分房源必须有 `knowledge_path` 或明确的知识评估失败状态。
6. 每个 `record_status` 只能为 `ready` 或 `partial`，且 `record_path` 必须位于 `/outputs/`，不得位于 `/tmp/outputs/`、`/work/` 或其他路径。
7. 每个 `record_path` 的同目录必须同时存在可解析的 `detail.json`、可读取的 `detail.md`、可解析的 `commute.json` 和可解析的 `record.json`；身份必须与搜索结果一致。

任一记录为 `dependency_blocked`、缺少伴随文件或路径根不一致时，输出 `failed` 并停止；不得把它包装为 `excluded` 后继续生成报告。不要递归扫描未知目录猜测记录，也不要使用未列入清单的 `record.json`。

## 运行评分

直接执行已有脚本，不得生成、复制或修改临时脚本：

```text
python /skills/ziroom-rental-advisor/scripts/validate_and_score.py \
  --requirements <requirements-path> \
  --search-results <search-results-path> \
  --records-manifest <records-manifest-path> \
  --output <ranking-attempt-path>
```

评分脚本从 `knowledge.json` 读取逐项固定分数和置信度，把知识匹配纳入匹配分。报告子智能体不得根据检索摘录手工调整分数。

评分结果分为：

- `eligible`：明确满足全部硬性条件。
- `unverified`：没有明确违反，但至少一项硬性条件缺少可靠证据。
- `excluded`：明确违反至少一项硬性条件或记录不可用。

状态分支：

- `ready`：存在 eligible 房源。
- `no_verified_match`：没有 eligible，但存在 unverified 房源。
- `no_eligible_listings`：全部明确淘汰。

这三种状态都属于评分脚本正常完成。

## Word 报告草稿

严格使用报告模板的对应分支：

- `ready`：输出综合排名和最多前三名推荐。
- `no_verified_match`：只列“待确认候选”，不得称为推荐。
- `no_eligible_listings`：输出主要硬性冲突、参考候选和放宽/扩大搜索建议，不得生成“推荐前三名”。

所有事实必须能追溯到页面记录、地图结果、知识库引用或确定性计算。明确区分事实、知识证据、推断、未知和技能默认阈值。报告草稿展示知识库名、文件名和必要摘录，不展示 chunk id、内部相关性 JSON、内部路径或模型推理。

评分脚本生成的 `ranking.attempt-NNN.json` 是内部结构化依据，不另行生成或发布“最终结构化 JSON”。报告正文写入父任务指定的 `/outputs/ziroom-rental-advisor/run-NNN/report-draft.md`，它只是父任务调用 `export_generic_word_docx` 的源文件，不得作为最终交付物发布。

两个输出路径必须由父任务指定且尚不存在。写入后回读报告草稿，确认非空、标题不重复且分支与排名状态一致。返回时只报告评分状态、三类数量、排名路径、报告草稿路径、异常数和是否可进入 Word 导出。
