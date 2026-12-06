# 评分规则

评分脚本是唯一排名来源。报告不得手工改分或把淘汰房源加入推荐。

## 资格分桶

先判断硬性条件，再评分：

1. `excluded`：存在明确反例，例如超预算、明确无电梯、已验证通勤超上限、明确不符合租住方式或结构化特征为 `violated`。
2. `unverified`：没有明确反例，但至少一个硬性条件缺少可靠证据；包括通勤不可用、特征为 `unverified`、关键字段未知或搜索阶段硬性条件未实际保留。
3. `eligible`：所有硬性条件都有充分证据且没有反例。

未知不是符合，也不是明确违反。

## 搜索一致性

评分必须读取 `search-results`：

- 搜索候选与记录清单的 listing id、URL 必须一致。
- `condition_resolution` 中 `hard=true` 且状态不是 `retained` 或 `covered` 的条件，加入全局未验证硬性原因。
- `filters_verified=false` 或存在未解释 mismatch 时记录流程错误。
- 搜索标签只证明筛选被应用，不直接替代详情证据。

## 硬性条件证据

- 预算：优先比较 `monthly_total` 与 `max_monthly_total`；否则比较租金上限。
- 通勤：仅 `ready` 可明确验证上限；`low_confidence` 保留时长用于参考评分，但资格为 `unverified`；其他降级状态也为 `unverified`。
- 电梯：明确“无/没有”淘汰，明确“有”通过，未知进入 `unverified`。
- 朝向：使用规范化方向字段；不把“东南”自动匹配为“南”。
- 租期：搜索阶段未能保持租期筛选但标记 `requires_detail_verification=true` 时，使用 `record.listing.lease` 逐套验证；精确符合通过，明确不符淘汰，未知进入 `unverified`。
- 特征：读取 `record.features.<canonical-key>.status`，不进行字面字符串查找。

## 综合分

仅对 `eligible` 和 `unverified` 计算参考分：

```text
总分 = 通勤分 × 40% + 成本分 × 30% + 匹配分 × 20% + 可信度分 × 10%
```

用户提供权重时归一化到 100%。

- 通勤分：越接近或超过通勤上限越低；低置信结果额外降低可信度，不删除可用时长。
- 成本分：预算内越低越高；未知成本使用中性偏低分并标警告。
- 匹配分：只评价偏好，不重复处罚硬性条件。
- 可信度分：详情、成本、定位和通勤置信度的平均。

## 知识库匹配

存在 `knowledge_requirements` 时，将知识匹配合入匹配分，默认：

```text
匹配分 = 页面偏好匹配 × 50% + 知识库匹配 × 50%
```

可以通过 `scoring.knowledge_fit_share` 设置知识占匹配分的比例，范围 0 至 1。没有知识需求时，匹配分完全使用页面偏好，不应用该拆分。

知识条件固定映射：`supported=100`、`contradicted=0`、`insufficient_evidence=50`；`not_applicable` 不参与平均。按每项 `weight` 加权，没有有效项时使用 50 分并标记证据不足。

知识结果缺失或 `dependency_blocked` 不得伪装为不满足，只产生中性偏低分和警告。知识整体置信度在存在知识需求时加入可信度平均。

`hard=true` 的知识条件按以下规则进入资格判断：

- `supported` 且置信度至少 `medium`：通过。
- `contradicted`、`confidence=high` 且 `authoritative=true`：明确违反。
- 其他情况：进入 `unverified`。

总分保留两位小数。先按总分降序，再按通勤分钟、月度成本、listing id 排序；未知值排在已知值之后。

`eligible` 和 `unverified` 分别排名，不跨桶混排。报告只能从 `eligible` 产生推荐。

## 正常结束状态

- 有 `eligible`：`ready`。
- 无 `eligible`、有 `unverified`：`no_verified_match`。
- 两者都无：`no_eligible_listings`。

三种状态脚本都应返回成功退出码。JSON 无法解析、清单损坏或参数错误才返回失败退出码。
