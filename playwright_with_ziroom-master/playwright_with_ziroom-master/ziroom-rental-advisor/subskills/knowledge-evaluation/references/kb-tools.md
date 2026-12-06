# 知识库工具契约

知识库工具只有在当前智能体已绑定可访问知识库，且用户、智能体和资源权限均通过时才会注入。实际返回结构可能因知识库后端不同而变化，不要依赖固定内部字段。

## 默认工具

### `list_kbs`

```json
{"dummy": ""}
```

列出当前对话真正可用的知识库及名称、`db_id` 和描述。不得使用未返回的库。

### `query_kb`

```json
{
  "kb_name": "可访问的知识库名称或 db_id",
  "query_text": "面向资料内容的精简问题",
  "file_name": null
}
```

这是正文语义检索的主工具。查询包含业务主题、对象和判断点，不机械复制整段用户输入。结果不足时最多使用一个同义查询。

### `open_kb_document`

```json
{
  "resource_id": "知识库 db_id",
  "file_id": "query_kb 或 metadata 返回的文件 ID",
  "line": 120,
  "offset": null,
  "window_size": 200
}
```

只打开与证据相关的解析文本窗口。`file_id` 必须来自同一知识库；长文按返回偏移分段，不一次读取全文。

### `get_mindmap`

```json
{"kb_name": "知识库名称"}
```

可选。只用于了解主题结构，不能代替正文检索。

### `search_kb_metadata`

```json
{
  "kb_id": "知识库 db_id",
  "cursor": null,
  "page_size": 40,
  "return_fields": [],
  "include_all_metadata": false
}
```

可选。只读取文档元数据；候选不足且 `has_more=true` 时继续分页。需要正文证据时再调用 `open_kb_document`。

## 不可假设存在

- `read_kb_file` 不在默认工具集合中，不得调用。
- `query_knowledge_graph` 不是通用知识库默认工具，除非平台为本子智能体另行显式注册，否则不得调用。

## 有限恢复

- 无可用知识库：`status=dependency_blocked`，原因写明知识库未绑定或无权限。
- 多库无法选择：`status=needs_user_input`，返回候选名称和描述。
- 首次正文命中不足：允许一次同义查询。
- 引用需要核验：按 `file_id` 打开相关窗口，最多读取两个窗口。
- 工具错误：重试一次；仍失败则将对应条件记为 `insufficient_evidence` 并记录错误。

