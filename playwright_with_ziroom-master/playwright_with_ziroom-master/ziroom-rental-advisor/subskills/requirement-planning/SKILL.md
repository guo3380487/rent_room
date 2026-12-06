---
name: requirement-planning
description: 将中文自如租房需求规范化为结构化约束，使用高德工具解析工作地点，并通过自如实时筛选 schema 预检页面可用条件。由 ziroom-rental-advisor 派发的 general-purpose 需求规划任务使用。
---

# 租房需求规划

## 边界

只处理父任务指定的需求文件。不要搜索正式候选、抓取详情、规划通勤、评分或生成报告，不要派发其他子智能体。

开始前读取：

- `/skills/ziroom-rental-advisor/references/platform-tool-contract.md`
- `/skills/ziroom-rental-advisor/references/runtime-io-contract.md`
- `/skills/ziroom-rental-advisor/references/data-schema.md`

## 工具预检

在第一次业务调用前确认当前可见：

- 高德文本地点检索或地址解析工具。
- 自如 `create_search_session`、`get_filter_schema`、`close_search_session`。
- 文件读取与新文件写入能力。

缺少任意必需能力时，在父任务指定的新 attempt 路径写入 `status=dependency_blocked`、`subagent_type=general-purpose`、`stage=requirement-planning` 和 `missing_tools`，然后停止。该产物用于通知父任务按主智能体工具回退处理；子智能体自身不得尝试替代实现。

## 规范化

从用户原始需求区分：

1. 硬性条件：明确包含“必须、不能、最多、不超过、只接受”等约束。
2. 偏好：包含“最好、优先、倾向、希望”等可权衡要求。
3. 搜索条件：能够映射到自如页面筛选字段的条件。
4. 证据规则：搜索页标签不能直接证明、需要详情或地图数据复核的条件。
5. 知识需求：页面详情和地图路线都不能直接验证、需要从已绑定知识库查询的小区、区域、生活环境或业务规则类需求。

不要把偏好升级为硬性条件。缺少预算、城市、工作地点、通勤方式等会改变搜索结果的关键字段时，输出 `needs_user_input`。

将“安静程度、社区环境、生活便利、特定人群适配、历史评价、管理规则”等其他需求规范化为 `knowledge_requirements`。每项包含稳定 `requirement_id`、原文、精简检索主题、`hard`、权重和判定说明。默认 `hard=false`，除非用户明确使用硬性措辞。

如果用户指定知识库名称，写入 `knowledge_base.name`；未指定时保持 `null`，由知识评估阶段基于 `list_kbs` 选择。不要发明知识库名称。

## 工作地点解析

使用高德工具解析原始工作地点：

- 唯一且语义吻合：记录 POI 名称、ID、地址、坐标和置信度。
- 多个合理候选：输出 `needs_user_input`，列出简短候选，不能擅自选择。
- 无结果：保留原文，设置 `work_location.status=unresolved` 并请求用户补充。

坐标必须来源于地图工具，不得由文本猜测。

## 自如 schema 预检

创建一次临时搜索会话，只读取实时 schema，不应用正式筛选；完成后必须关闭会话。

逐项比较用户要求与页面字段：

- `supported`：页面有精确选项。
- `unsupported`：页面没有请求值。
- `not_searchable`：不是页面筛选字段，留给详情或地图证据验证。
- `needs_confirmation`：硬性条件没有精确选项，需要用户决定是否接受替代值。

不得发明页面选项或静默近似。例如页面只有“南、东、北、西”时：

- 硬性“东南”必须为 `needs_confirmation`，不能自动改为“南”。
- 偏好“东南”记录为 `unsupported`，可保留为详情匹配偏好，但搜索阶段不应用。

## 规范证据

对“近地铁”等语义条件写入规范键和证据阈值。用户未给距离时，可以使用报告默认阈值 1200 米，但必须标记为技能假设：

```json
{
  "key": "near_metro",
  "status": "pending_evidence",
  "max_distance_meters": 1200,
  "threshold_source": "skill_default"
}
```

搜索页成功保留“近地铁”只代表筛选已执行；最终是否满足硬性条件仍由详情/地图结构化证据确认。

## 输出状态

- `ready`：地点已解析，关键字段齐全，硬性 schema 冲突已解决。
- `needs_user_input`：存在歧义地点、缺失关键字段或硬性替代值待确认。
- `dependency_blocked`：平台未暴露必需工具。
- `invalid_request`：需求内部矛盾或无法形成可执行条件。

输出必须符合数据结构参考，并写入父任务指定、尚不存在的 attempt 路径。返回时只报告状态、路径、缺失字段数、schema 冲突数和能否进入搜索。
