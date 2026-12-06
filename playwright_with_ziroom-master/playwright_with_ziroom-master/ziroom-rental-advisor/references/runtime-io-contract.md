# 运行时 I/O 契约

## 可靠边界

1. `/skills/ziroom-rental-advisor/` 只读。
2. 初始 Word 附件只从 `/attachments/<hash>/manifest.json` 和 `/attachments/<hash>/content.md` 读取；复制出的需求正文及其后的所有跨阶段输入输出只使用 `/outputs/` 下的逻辑绝对路径。
3. 不使用 `/tmp`、`/work`、用户主目录或当前工作目录传递阶段数据。
4. 不假定文件工具和 `execute` 共享临时目录视图。

生产者返回的逻辑路径必须原样以 `/outputs/` 开头。`/tmp/outputs/` 不是 `/outputs/` 的别名；即使文件名和运行编号相同，也视为不同存储后端。检测到两种根路径、或消费者只能看到另一根路径时，立即停止，不复制、不合并、不重新生成最终报告。

`/attachments/` 仅是初始输入例外，不作为阶段间传递目录。主智能体必须动态发现附件并读取平台提取的 `content.md`；不得硬编码哈希目录，也不得把二进制 Word 路径直接传给业务子智能体。入口选择和提取来源写入 `/outputs/ziroom-rental-advisor/run-NNN/input-source.json`，正文写入同目录 `request.extracted.md`。

## 只写一次

平台文件写入可能是 create-only。每个产物只写一次，不覆盖、不删除后重建：

```text
requirements.attempt-001.json
requirements.attempt-002.json
search-results.attempt-001.json
ranking.attempt-001.json
```

重试必须增加 attempt 编号。下游任务通过父任务传入的精确路径读取已验收版本，不自行猜测“最新文件”。

最终阶段一次性生成 `run-manifest.json`，记录初始 Word 来源、实际采用的需求、搜索、排名、房源记录路径、报告草稿和计划 Word 文件名。不要在运行过程中反复覆盖清单。

子智能体已写入 `dependency_blocked` 产物后，主智能体回退执行也必须写入新路径，不得覆盖故障产物。具体 attempt、单套补全目录和知识评估文件命名遵循主技能“主智能体工具回退”；下游只读取 `run-manifest.json` 或记录清单中明确采用的路径。

## 禁止的文件操作

- 不生成临时 Python、Shell 或批处理脚本。
- 不用 heredoc、重定向或 `cat` 注入 JSON 和脚本。
- 不用 shell 批量重写业务产物。
- 不运行 `pwd`、`find /`、环境变量扫描或根目录探测。
- 不依赖 brace expansion 创建房源目录。
- 不在主智能体与子智能体之间传递 `/tmp` 文件。

确定性评分只执行技能中已经存在的脚本。脚本直接读取 `/outputs/` 中已验收的输入并写入一个尚不存在的输出路径。

## 路径冲突

写入返回 `File already exists` 时，不进行覆盖尝试。选择下一个 attempt 路径，且最多重试一次。再次冲突则停止并报告运行编号分配错误。

## 文件不可见

如果一个已由工具确认写入 `/outputs/` 的文件对下一工具不可见：

1. 不探测其他文件系统。
2. 不复制到临时目录。
3. 记录生产者工具、逻辑路径和消费者工具。
4. 停止阶段并报告平台存储后端不一致。

不得在文件不可见后继续创建 `records-manifest.json`、排名或最终 Word 报告。已生成但未完成全链路验收的文件不得交付，并应在回复中标记为不完整产物。
