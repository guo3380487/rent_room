# 自如搜索 MCP 契约

## 使用前提

自如搜索工具来自动态 MCP。实际工具名、参数和返回结构以当前运行时展示为准。下列名称是本技能预期的业务能力；如果运行时名称不同，使用实际名称，不要构造不存在的调用。

这些能力应由平台注入 `rental-search` 子智能体。主智能体能看到工具不代表子智能体也能看到；子智能体缺少能力时返回 `dependency_blocked`，由父任务按主智能体工具回退处理。

## 必需能力与顺序

```text
create_search_session
→ get_filter_schema
→ 单个筛选变更
→ 检查 has_results
→ 保留或 restore_checkpoint
→ 重复
→ get_results(expected_filters)
→ close_search_session
```

全部搜索变更复用同一 `session_id` 和最新 `state_version`。

业务筛选必须按以下顺序调用：

```text
位置 → rental_type → rent → features → direction → lease → status → sort
```

`rental_type` 会切换整租/合租页面路由，必须早于 `rent` 和其他普通筛选。自如页面的类型链接可能不携带已存在的租金等查询参数。

## 预期工具

### `create_search_session`

输入城市，返回 `session_id`、`state_version`、`active_filters` 和初始字段 schema。只调用一次；会话过期恢复例外。

### `get_filter_schema`

返回实时字段。常见字段为 `location`、`area`、`metro`、`rental_type`、`rent`、`features`、`direction`、`lease`、`status` 和 `sort`，但必须信任实时 schema。

### 变更工具

- 位置关键词：`search_location`
- 单选或多选：`select_filter_option`
- 数值范围：`set_filter_range`
- 排序：`set_sort`

每个变更响应可能包含：

```text
checkpoint
state_version
active_filters
has_results
count_on_page
applied
skipped
reason
```

`skipped=true` 时保持返回的版本和状态继续，不存在可恢复 checkpoint。

### `restore_checkpoint`

只用于恢复一次已经成功应用、但产生零结果的变更。传入该变更返回的 checkpoint、最新版本，并使用 `reason="empty_results"`。

不要用整体重置代替单次 checkpoint 恢复，因为整体重置可能删除同字段中之前已经接受的多选项。

### `get_results`

传入由最终 `active_filters` 构造的 `expected_filters`。重点读取：

```text
filters_verified
filter_mismatches
active_filters
has_results
count_on_page
items[].name
items[].url
```

只有最终验证通过时才能将 items 交给下一阶段。

### `close_search_session`

成功创建会话后最终必须调用一次。即使没有结果或中途失败，也应在退出前关闭。

## 错误处理

- 版本冲突：刷新 schema，采用当前版本和状态。
- 变更自动恢复错误：刷新 schema，确认之前条件仍在，不发明 checkpoint。
- 选项不存在：刷新一次后跳过并记录。
- 位置模式冲突：按 location、area、metro 回退队列只保留一种。
- 会话过期：最多重建一次，只重放已验证条件。
- 工具缺失：不创建会话，写入一次性依赖故障产物并停止。
- 条件不可用：在 `condition_resolution` 中保留请求值、实际应用值、硬性标记和原因，不静默近似。
- `操作会丢失之前的筛选条件，已自动恢复`：工具已恢复调用前稳定状态，失败操作不产生可恢复 checkpoint。刷新 schema 确认状态；移除类型之后的筛选，应用 `rental_type`，再按标准顺序重放一次。不得对失败操作调用 `restore_checkpoint`。
- `reason=page_did_not_retain_option`：工具已返回结构化跳过结果，且旧状态已恢复、本次条件未被验证。不得调用 `restore_checkpoint`。刷新 schema，使用其原样选项文本和整数版本重试一次；仍失败则停止调用该条件。偏好条件记为 unavailable；硬性条件仅在详情可复核时降级为 `requires_detail_verification`，否则不得继续假装满足。旧版工具抛出“页面未保留本次筛选条件，已自动恢复”时按相同语义处理。

## 参数类型

`expected_version` 必须传当前响应中的整数 `state_version`，例如 `7`，不能传字符串 `"7"`。每次变更、重置和恢复都使用上一调用返回的最新整数版本。
