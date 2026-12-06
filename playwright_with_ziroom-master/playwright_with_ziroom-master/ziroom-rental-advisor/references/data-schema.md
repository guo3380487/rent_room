# 数据结构

所有 JSON 使用 UTF-8、`schema_version: "1.1"`，未知值用 `null`，不要用猜测值填充。

## requirements

```json
{
  "schema_version": "1.1",
  "status": "ready",
  "city": "武汉",
  "work_location": {
    "raw_text": "关山大道软件园附近",
    "status": "resolved",
    "poi_name": "软件园广场",
    "poi_id": "...",
    "address": "...",
    "longitude": 114.0,
    "latitude": 30.0,
    "confidence": "high"
  },
  "budget": {
    "min_rent": 1500,
    "max_rent": 2200,
    "max_monthly_total": null
  },
  "commute": {
    "mode": "transit",
    "max_minutes": 45
  },
  "search": {
    "candidate_limit": 5,
    "location_fallback": [],
    "rental_mode": "合租",
    "features": [],
    "directions": [],
    "availability": null,
    "lease_term": null,
    "sort": "价格"
  },
  "hard_constraints": {
    "rental_mode": "合租",
    "max_commute_minutes": 45,
    "elevator_required": true,
    "required_lease_terms": ["半年租（7-11个月）"],
    "required_directions": [],
    "required_features": ["near_metro"]
  },
  "preferences": {
    "preferred_directions": [],
    "preferred_features": [],
    "elevator_preferred": false
  },
  "evidence_rules": {
    "near_metro": {
      "max_distance_meters": 1200,
      "threshold_source": "skill_default"
    }
  },
  "knowledge_base": {
    "name": null,
    "db_id": null
  },
  "knowledge_requirements": [
    {
      "requirement_id": "quiet_environment",
      "raw_text": "希望小区晚上安静",
      "query_topic": "小区夜间噪声、临街和施工影响",
      "hard": false,
      "weight": 1.0,
      "decision_rule": "资料明确说明夜间噪声或环境安静程度"
    }
  ],
  "scoring": {
    "knowledge_fit_share": 0.5
  },
  "schema_preflight": [
    {
      "requirement_id": "direction:southeast",
      "hard": false,
      "requested": "东南",
      "field": "direction",
      "status": "unsupported",
      "available_values": ["南", "东", "北", "西"],
      "fallback": null,
      "reason": "页面没有精确选项"
    }
  ],
  "missing_fields": [],
  "warnings": []
}
```

`status=ready` 时，工作地点必须已解析，且硬性 schema 冲突已由用户解决。不得把 `unsupported` 的硬性条件静默改成近似值。

## search results

```json
{
  "schema_version": "1.1",
  "status": "ready",
  "filters_verified": true,
  "session_closed": true,
  "active_filters": {},
  "retained_conditions": [],
  "rejected_conditions": [],
  "unavailable_conditions": [],
  "covered_conditions": [],
  "condition_resolution": [
    {
      "requirement_id": "feature:near_metro",
      "hard": true,
      "requested": "近地铁",
      "applied": "近地铁",
      "status": "retained",
      "requires_detail_verification": false,
      "reason": null
    }
  ],
  "filter_mismatches": [],
  "items": [
    {
      "listing_id": "123",
      "name": "房源名称",
      "url": "https://wh.ziroom.com/x/123.html"
    }
  ],
  "missing_tools": [],
  "errors": []
}
```

## listing record

```json
{
  "schema_version": "1.1",
  "status": "ready",
  "listing": {
    "listing_id": "123",
    "title": "房源名称",
    "url": "https://wh.ziroom.com/x/123.html",
    "rental_mode": "合租",
    "direction": "南",
    "elevator": "有",
    "lease": "半年租（7-11个月）",
    "metro": {},
    "equipment": [],
    "facilities": [],
    "description": null,
    "payments": []
  },
  "cost": {
    "rent": 2000,
    "service_fee": 200,
    "monthly_total": 2200,
    "payment_plan": "季付",
    "excluded_costs": ["水电燃气", "网络"]
  },
  "location": {
    "status": "resolved",
    "community": "小区名",
    "longitude": 114.0,
    "latitude": 30.0,
    "confidence": "high"
  },
  "commute": {
    "status": "ready",
    "mode": "transit",
    "duration_minutes": 35.5,
    "distance_meters": 12000,
    "transfers": 1,
    "walking_meters": 800,
    "summary": "..."
  },
  "features": {
    "near_metro": {
      "status": "confirmed",
      "evidence_type": "distance",
      "station": "关山大道站",
      "distance_meters": 970,
      "threshold_meters": 1200,
      "source": "listing_detail"
    }
  },
  "data_quality": {
    "detail_confidence": "high",
    "cost_confidence": "high",
    "geocoding_confidence": "high",
    "commute_confidence": "high",
    "missing_fields": [],
    "warnings": []
  },
  "missing_tools": [],
  "errors": []
}
```

通勤状态只使用 `ready`、`low_confidence`、`distance_only`、`unavailable`、`dependency_blocked`。特征状态只使用 `confirmed`、`violated`、`unverified`、`not_applicable`。

## knowledge evaluation

```json
{
  "schema_version": "1.1",
  "status": "ready",
  "listing_id": "123",
  "url": "https://wh.ziroom.com/x/123.html",
  "knowledge_base": {
    "name": "武汉租房知识库",
    "db_id": "kb_wuhan_rental"
  },
  "evaluations": [
    {
      "requirement_id": "quiet_environment",
      "raw_text": "希望小区晚上安静",
      "hard": false,
      "weight": 1.0,
      "query_texts": ["武汉 洪山区 关山春晓 小区 夜间噪声 临街"],
      "status": "supported",
      "score": 100,
      "confidence": "medium",
      "authoritative": false,
      "reason": "资料描述小区内部夜间较安静",
      "sources": [
        {
          "kb_name": "武汉租房知识库",
          "resource_id": "kb_wuhan_rental",
          "file_name": "关山片区居住指南.pdf",
          "file_id": "file_001",
          "line": 120,
          "excerpt": "必要的支持性摘录"
        }
      ]
    }
  ],
  "overall_score": 100,
  "overall_confidence": "medium",
  "coverage": 1.0,
  "missing_tools": [],
  "warnings": [],
  "errors": []
}
```

知识状态只使用 `supported`、`contradicted`、`insufficient_evidence`、`not_applicable`。固定分数分别为 100、0、50、null。`status=not_required` 时 `evaluations=[]`。

## records manifest

```json
{
  "schema_version": "1.1",
  "items": [
    {
      "listing_id": "123",
      "url": "https://wh.ziroom.com/x/123.html",
      "record_path": "/outputs/.../listings/123/record.json",
      "record_status": "ready",
      "knowledge_path": "/outputs/.../listings/123/knowledge.json",
      "knowledge_status": "ready"
    }
  ]
}
```

清单必须覆盖搜索结果中的全部候选，并且只在全部候选通过四文件验收后创建。每项 `record_status` 只能为 `ready` 或 `partial`；`record_path` 必须指向包含 `detail.json`、`detail.md`、`commute.json`、`record.json` 的已验收目录。`dependency_blocked` 等故障占位不得写入清单；未解决故障应阻止清单和报告生成。没有知识需求时 `knowledge_path=null`、`knowledge_status=not_required`。

## ranking

```json
{
  "schema_version": "1.1",
  "status": "ready",
  "eligible_count": 1,
  "unverified_count": 1,
  "excluded_count": 1,
  "eligible": [],
  "unverified": [],
  "excluded": [],
  "search_reconciliation": {
    "consistent": true,
    "issues": [],
    "unverified_hard_conditions": []
  },
  "knowledge_summary": {
    "required": true,
    "evaluated_count": 3,
    "missing_count": 0
  },
  "common_exclusion_reasons": [],
  "errors": []
}
```

排名状态：`ready`、`no_verified_match`、`no_eligible_listings`。仅程序或输入损坏使用 `failed`。
