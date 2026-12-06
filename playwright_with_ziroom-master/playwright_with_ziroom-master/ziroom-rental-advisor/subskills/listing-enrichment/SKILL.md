---
name: listing-enrichment
description: 使用自如 MCP 的 Playwright 详情能力获取单套房源结构化信息，再用高德 MCP 定位房源并计算到工作地点的通勤，生成单套统一记录。由 ziroom-rental-advisor 派发的 general-purpose 房源补全任务使用。
---

# 单套房源补全

## 边界

只处理父任务指定的一套房源。不要处理其他 URL、修改需求或搜索结果、生成跨房源排名、派发其他子智能体或修改主任务清单。

开始前完整读取：

- `/skills/ziroom-rental-advisor/subskills/listing-enrichment/references/amap-routing.md`
- `/skills/ziroom-rental-advisor/references/platform-tool-contract.md`
- `/skills/ziroom-rental-advisor/references/runtime-io-contract.md`
- `/skills/ziroom-rental-advisor/references/data-schema.md`

## 工具预检

在调用详情前确认当前可见：

- 基于 Playwright 的 `get_listing_detail`。
- 高德文本检索或地理编码。
- 需求通勤方式对应的路线规划工具。
- 文件读取与新文件写入能力。

缺少工具时，只在本房源目录写 `record.json`，状态为 `dependency_blocked`，并写明 `subagent_type=general-purpose`、`stage=listing-enrichment`、`missing_tools` 和 `can_enter_comparison=false`。该文件只是故障占位，不是房源补全产物；父任务必须按主智能体工具回退处理，绝不能把它加入记录清单。子智能体自身不得改用传统 HTTP、网页搜索或其他地图服务。

## 处理顺序

### 1. 读取输入

读取父任务给出的精确需求和搜索结果路径，确认 listing id 与 URL 一致，且 URL 形如：

```text
https://<city>.ziroom.com/x/<listing-id>.html
```

### 2. Playwright 详情

调用一次 `get_listing_detail`。保留结构化原始结果到 `detail.json`，将适合人工阅读的事实摘要写入 `detail.md`。

不要从普通 HTTP 请求、搜索摘要或缓存页面补写字段。付款信息读取：

```text
detail.json.listing.payments
```

将页面未展示字段写为 `null` 或“页面未显示”，不得推测。

保存页面展示的签约时长到 `record.listing.lease`。如果搜索结果的 `condition_resolution` 对某个硬性条件标记 `requires_detail_verification=true`，必须在详情中生成对应证据；例如租期筛选未被页面保留时，逐套核验 `listing.lease`，不能只复制搜索阶段状态。

### 3. 房源定位

按优先级组合检索词：城市 + 小区 + 区域/商圈；必要时增加页面地址。记录候选、选中理由、坐标和置信度。不能可靠区分同名小区时设置低置信度或不可用，不得猜测。

### 4. 通勤规划

使用本房源独立验证的起点坐标和需求中已解析的工作地点坐标，按用户指定方式调用高德路线工具。每套房源默认独立计算，不得因为小区名称相同就共享通勤结果。

通勤状态：

- `ready`：完整路线和时长可用。
- `low_confidence`：存在可用时长，但起点或路线置信度较低。
- `distance_only`：只有距离，没有可靠通勤时长。
- `unavailable`：地图未返回可用结果。
- `dependency_blocked`：平台未暴露必需工具。

低置信度结果仍保留 `duration_minutes`，交由评分脚本降低可信度；不要把它清空成“无通勤”。

### 5. 规范化证据

将搜索标签和详情事实转换为结构化特征证据。例如：

```json
{
  "near_metro": {
    "status": "confirmed",
    "evidence_type": "distance",
    "station": "关山大道站",
    "distance_meters": 970,
    "threshold_meters": 1200,
    "source": "listing_detail"
  }
}
```

特征状态只使用 `confirmed`、`violated`、`unverified`、`not_applicable`。不得用是否出现“近地铁”字面词代替证据判断。

对需求中的每个硬性特征和偏好特征都生成一条规范化证据；没有页面或地图证据时写 `unverified`，不要遗漏字段或退回全文字符串搜索。

### 6. 成本与记录

根据页面付款方案计算租金、服务费和月度合计。不要把水电燃气、网络或未知费用加入已知月度合计。保留计算来源和缺失项。

写入：

```text
detail.json
detail.md
commute.json
record.json
```

每个文件只创建一次。不得生成临时脚本、使用 `/tmp` 或通过 shell 批量造文件。

返回成功或部分成功前，重新读取并确认四个文件均存在、三个 JSON 可解析、listing id 与 URL 一致。`ready` 和 `partial` 都必须具备四个文件；缺少任一文件时不得返回可进入比较。

## record 状态

- `ready`：详情和核心成本可用，通勤状态可单独为 ready 或降级状态。
- `partial`：详情可用但存在关键缺失。
- `dependency_blocked`：缺少平台工具。
- `detail_error`：Playwright 详情在一次有限重试后失败。
- `invalid_input`：listing id、URL 或上游文件不一致。

返回时只报告 listing id、状态、四个文件路径、通勤状态、缺失字段数和能否进入比较；只有状态为 `ready` 或 `partial` 且四文件验收通过时才能返回 `can_enter_comparison=true`。不要返回详情正文或地图响应。
