---
name: rental-search
description: 使用自如租房 MCP 在单个连续会话中应用已预检的筛选条件、回滚零结果变更、验证最终筛选并写出候选房源。由 ziroom-rental-advisor 派发的 general-purpose 房源搜索任务使用。
---

# 自如房源搜索

## 边界

只负责父任务指定需求的自如搜索会话、筛选应用、回滚、最终验证和候选列表。不要抓取详情、调用高德、评价房源或生成报告，不要派发其他子智能体。

开始前完整读取：

- `/skills/ziroom-rental-advisor/subskills/rental-search/references/mcp-tools.md`
- `/skills/ziroom-rental-advisor/references/platform-tool-contract.md`
- `/skills/ziroom-rental-advisor/references/runtime-io-contract.md`
- `/skills/ziroom-rental-advisor/references/data-schema.md`

## 工具预检

在创建会话前检查当前可见工具是否覆盖：创建/关闭会话、读取 schema、设置位置、选择离散条件、设置范围、设置排序、获取并验证结果、恢复 checkpoint 和重置筛选。

缺少任意能力时，在父任务指定的新 attempt 路径写入：

```json
{
  "schema_version": "1.1",
  "status": "dependency_blocked",
  "subagent_type": "general-purpose",
  "stage": "rental-search",
  "missing_tools": [],
  "session_closed": true
}
```

然后停止。该产物用于通知父任务按主智能体工具回退处理；子智能体自身不得切换浏览器、HTTP 爬虫或网页搜索。

## 输入

完整读取父任务给出的精确 `requirements.attempt-NNN.json` 路径。只在顶层 `status=ready` 时继续。严格使用其中已解析的城市、`location_fallback`、搜索条件和 schema 预检结果。

不要应用：

- `unsupported` 条件。
- `not_searchable` 条件。
- 未经用户确认的替代值。

## 连续搜索

1. 只创建一个正式搜索会话，全程复用同一 `session_id`。
2. 第一次变更前刷新实时 schema；若与需求预检不一致，以实时 schema 为准并记录差异。
3. 按 `location_fallback` 顺序尝试互斥的位置模式，保留第一个成功且有结果的模式。
4. 严格按以下顺序逐项串行应用，每次传入最新 `state_version`：

   ```text
   位置
   → 租住类型 rental_type（整租/合租）
   → 租金 rent
   → 特色 features
   → 朝向 direction
   → 租期 lease
   → 入住状态 status
   → 排序 sort
   ```

   `rental_type` 是路由级筛选，必须在租金和其他普通筛选之前。不要根据用户叙述顺序改变此操作顺序。
5. 变更成功且有结果时保留。
6. 变更成功但零结果时恢复该变更返回的 checkpoint，并记录为 `rejected`。
7. `skipped=true` 时不调用恢复，记录实际原因。
8. 版本冲突时刷新 schema 并修复一次；不得盲目重放。
9. 会话过期时只允许重建一次，并只重放已经验证保留的条件。
10. 无论成功、空结果或工具错误，只要创建过会话就必须关闭。

不得合并多个页面操作进行猜测。页面字段和选项以当前运行时 schema 为准。

## 路由级筛选恢复

如果后置修改 `rental_type` 返回以下错误：

```text
操作会丢失之前的筛选条件，已自动恢复：<字段>
```

这表示工具已恢复调用前状态，不是零结果回滚。严格执行：

1. 不调用本次失败操作的 `restore_checkpoint`；该 checkpoint 已被工具删除。
2. 调用 `get_filter_schema`，确认当前 `state_version` 和调用前的 `active_filters` 已恢复。
3. 记录需要重放的后续条件及其原顺序。
4. 使用 `reset_filter` 按当前状态的逆序移除 `rental_type` 之后已经保留的普通筛选；每次使用最新版本。
5. 应用 `rental_type`。
6. 按强制顺序重新应用刚才移除的条件，每项重新检查结果并维护新的 checkpoint。
7. 完成后执行最终筛选验证，不能仅凭重放响应认定成功。

该恢复流程最多执行一次。仍发生条件丢失时输出 `tool_error`，不要循环重排，也不要关闭会话后从头无限重放。

## 页面未保留本次条件

如果工具返回结构化跳过结果 `reason=page_did_not_retain_option`（旧版本可能抛出以下错误）：

```text
页面未保留本次筛选条件，已自动恢复
```

说明旧筛选已经恢复，但本次条件没有获得可验证的活动状态。严格执行：

1. 确认 `state_changed=false` 和 `restored=true`；不调用 `restore_checkpoint`，失败操作没有有效 checkpoint。旧版本抛错时同样不得调用恢复。
2. 用整数类型的当前版本调用 `get_filter_schema`，不得把 `expected_version` 写成字符串。
3. 检查请求值是否仍出现在该字段的实时 `options`，并记录该字段当前 `selected`。
4. 如果请求值仍可用且当前未选中，使用 schema 原样返回的选项文本重试一次。
5. 重试成功后继续；再次返回同类错误时停止尝试该条件。
6. 偏好条件记入 `unavailable_conditions`，继续其他筛选。
7. 硬性条件不能静默放宽：记入 `unavailable_conditions` 和 `condition_resolution`，并设置 `requires_detail_verification=true`。只有详情页存在能够验证该条件的字段时，才允许继续取得候选并交由详情阶段验证；否则输出 `needs_user_input` 或 `tool_error`。

例如“半年租（7-11个月）”在页面导航后未保持活动状态时，不得直接声称租期筛选已成功。详情阶段必须逐套核验签约时长；无法确认的房源进入 `unverified`。

## 条件解析记录

每个请求条件都要产生一条 `condition_resolution`：

```json
{
  "requirement_id": "direction:southeast",
  "requested": "东南",
  "applied": null,
  "status": "unavailable",
  "reason": "实时页面没有该选项"
}
```

状态至少包括：`retained`、`rejected_zero_results`、`unavailable`、`covered`、`not_searchable`。

## 最终验证

使用最终实时 `active_filters` 构造 `expected_filters` 并调用结果工具：

- 只有 `filters_verified=true` 才能返回候选。
- 验证失败时依据 mismatch 修复一次，再失败则输出 `tool_error`。
- 按 `candidate_limit` 截取 1 至 10 套。
- 只保留 `https://<city>.ziroom.com/x/<listing-id>.html`。
- 按 listing id 或 URL 去重，保持页面原顺序。

## 输出状态

- `ready`：筛选验证成功且存在候选。
- `empty`：筛选流程正常但没有有效候选。
- `dependency_blocked`：缺少平台工具。
- `tool_error`：工具调用或最终验证在有限恢复后仍失败。
- `invalid_requirements`：需求输入不符合前置条件。

输出必须包含 `session_closed`、`active_filters`、四类条件数组、`condition_resolution`、`filter_mismatches` 和候选 `items`。只写父任务指定的新 attempt 路径。

返回时只报告状态、输出路径、候选数、各类条件数、会话是否关闭和能否进入房源补全。
