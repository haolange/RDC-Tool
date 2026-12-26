# 公共契约：Envelope、Execution Budget 与 Catalog

<cite>
**本文引用的文件**   
- [public-contract.md](file://docs/public-contract.md)
- [tool-reference.md](file://docs/tool-reference.md)
- [agent-integration.md](file://docs/agent-integration.md)
- [envelope.py](file://rdc_tool/runtime/envelope.py)
- [dispatch.py](file://rdc_tool/runtime/dispatch.py)
- [contracts.py](file://rdc_tool/core/contracts.py)
- [tsv_projection.py](file://rdc_tool/core/tsv_projection.py)
- [progress.py](file://rdc_tool/progress.py)
- [errors.py](file://rdc_tool/core/errors.py)
- [cli.py](file://rdc_tool/cli.py)
- [build_catalog.py](file://spec/build_catalog.py)
- [tool_catalog.json](file://spec/tool_catalog.json)
</cite>

## 目录
1. [简介](#简介)
2. [公开入口与文档边界](#公开入口与文档边界)
3. [通用结果信封](#通用结果信封)
4. [Truth Matrix、分类、错误码与细节](#truth-matrix分类错误码与细节)
5. [执行预算、进度流与取消](#执行预算进度流与取消)
6. [TSV 投影与人类可读输出](#tsv-投影与人类可读输出)
7. [Catalog 契约与指纹探测流程](#catalog-契约与指纹探测流程)
8. [批量合约](#批量合约)
9. [兼容性与演进原则](#兼容性与演进原则)
10. [最小用例与恢复路径](#最小用例与恢复路径)
11. [解析伪代码参考](#解析伪代码参考)
12. [架构图](#架构图)

## 简介
本文件是 RDC-Tool 的**外部公共契约参考**，明确 Agent、测试框架和第三方程序可稳定依赖的行为边界。它不描述 RDC-Tool 的内部实现，而是说明进程调用方应如何解释标准入口、统一结果信封、错误分类、执行预算、进度帧以及 catalog 能力清单。

该契约适用于以下三类调用者：
- **Agent**：通过 shell 启动 `rdc-tool`，并校验 catalog 能力。
- **测试框架**：发起一次或一批只读查询/诊断，并依赖 envelope 结构判断成功与否。
- **第三方工具**：消费 `rdc-tool` 的 JSON/TSV 结果，但不应假设内部会话、worker 身份或平台行为完全稳定。

**章节来源**
- [public-contract.md:1-30](file://docs/public-contract.md#L1-L30)
- [agent-integration.md:1-40](file://docs/agent-integration.md#L1-L40)

## 公开入口与文档边界
公开命令只有 `rdc-tool`；发行包附带 Windows launcher `bin/rdc-tool.cmd` 及安装根下的 Python + CLI 入口，用于安装、诊断与 Agent 集成。所有面向第三方的交互必须通过这个命令行边界进行，而不应直接调用内部模块。

关键规则：
- CLI 的标准输出只包含最终 canonical JSON 信封。
- 进度/心跳/原生调用帧通过 `--progress-stream` 写入标准错误，格式为 NDJSON。
- `rdc-tool tools list`、`tools describe`、`context status`、`version --json` 等发现型命令的结果类型由具体子命令定义，而不是业务操作的 `result_kind`。
- Agent 集成契约以 shell 命令 + canonical JSON envelope 为基础。

```mermaid
flowchart TD
    Caller["调用方<br/>Agent / 测试框架 / 第三方程序"] --> Launcher["公开进程入口<br/>rdc-tool 或 rdc-tool.cmd"]
    Launcher --> Core["RDC-Tool 进程"]
    Core --> Envelope["Canonial JSON 信封"]
    Core --> Stream["可选进度帧<br/>stderr NDJSON"]
    Envelope --> Caller
    Stream --> Caller
```

**图表来源**
- [agent-integration.md:1-20](file://docs/agent-integration.md#L1-L20)
- [cli.py:1-40](file://rdc_tool/cli.py#L1-L40)
- [public-contract.md:1-30](file://docs/public-contract.md#L1-L30)

**章节来源**
- [public-contract.md:1-30](file://docs/public-contract.md#L1-L30)
- [agent-integration.md:1-40](file://docs/agent-integration.md#L1-L40)

## 通用结果信封
每个操作返回一个 Canonical JSON Envelope，其字段语义如下：

| 字段 | 含义 | 注意事项 |
|---|---|---|
| `schema_version` | 信封协议版本 | 当前固定为 `3.0.0`；消费者可使用该值进行协议级兼容分支。 |
| `tool_version` | RDC-Tool 的版本号 | 表示实际运行工具的发行版本；不要把它当作 catalog 接口能力的授权。 |
| `result_kind` | 结果类型 | 对普通操作通常是操作名（例如 `rd.replay.get_api_properties`）；daemon 控制结果使用独立命名空间，如 `rdc_tool.daemon.cancel`。 |
| `ok` | 是否成功 | `true` 时读取 `data`、`artifacts`、`projections`；`false` 时读取 `error`。 |
| `data` | 操作成功载荷 | 可能为空对象；即使为空也属于“成功但没有数据”。 |
| `artifacts` | 辅助产物列表 | 包含本地路径、远端 URL、MIME、大小与存储后端等元信息。 |
| `error` | 失败详情 | 仅在 `ok=false` 时有意义；包含 `code`、`category`、`message`、`details`。 |
| `meta` | 元信息 | 至少可能包含 `trace_id`、`transport`、`duration_ms`，以及特定上下文中的 `process_identity`。 |
| `projections` | 结构化投影 | 目前仅支持 `kind="tabular"`，含列、行、行列数，以及可选 TSV 文本。 |

重要约束：
- Canonical JSON 不输出非标准裸数值 `NaN`、`Infinity`、`-Infinity`。原生值中的非有限浮点数保留为字符串。
- 数据层不得重复使用信封顶级字段名；envelope 构建时会拒绝这些键名进入 `data`、`meta`、`projections`。
- 请求标识 `--request-id` 限制为 1 到 128 个 `[A-Za-z0-9._:-]` 字符；重复标识会被拒绝。
- 标准 `call` 结果不是一次 NDJSON 流；最终标准输出只有一个信封。

**章节来源**
- [public-contract.md:12-45](file://docs/public-contract.md#L12-L45)
- [contracts.py:80-150](file://rdc_tool/core/contracts.py#L80-L150)
- [envelope.py:1-60](file://rdc_tool/runtime/envelope.py#L1-L60)
- [cli.py:100-170](file://rdc_tool/cli.py#L100-L170)

## Truth Matrix、分类、错误码与细节
### Truth Matrix：分类与处理矩阵
| `error.category` | 典型含义 | 客户端建议 |
|---|---|---|
| `validation` | 参数无效、未知操作、未知参数、预算超出范围。 | 不调高重试预算；检查输入、operation 名称、fingerprint 和能力集。 |
| `not_found` | 资源、session、replay 目标不存在。 | 重新打开 capture/replay，或使用正确的上下文/远程 ID。 |
| `runtime` | 原生命令失败、worker 故障、连接失败、健康状态异常。 | 按具体 `code` 和 `details.failure_stage` 做定向恢复；可能需要关闭并重开 session。 |
| `io` | 文件系统、捕获文件、设备传输 I/O 错误。 | 重试前检查权限、路径、磁盘空间和临时清理。 |
| `permission` | 权限不足、占位锁冲突、owner 不可用。 | 等待锁释放、提升权限或切换 `--daemon-context`。 |
| `capability` | 功能或平台不支持，但环境仍可识别。 | 退回替代方案；例如改用远端回放、无窗口观察。 |
| `internal` | 内部工具错误或未映射异常。 | 不应被自动重试；记录 `trace_id` 并向维护者报告。 |

### 关键错误码与恢复建议
| `error.code` | 含义 | 恢复建议 |
|---|---|---|
| `local_replay_unsupported` | 当前主机的运行库无法回放该捕获文件的图形 API。 | 先 `rd.remote.connect`，再用 `options.remote_id` 远端回放；不要在原主机创建 replay。 |
| `remote_not_found` | 远端目标或连接引用不存在。 | 重新建立远端连接，核对 `remote_id` 与目标状态。 |
| `worker_stuck` | worker 在指定无进展预算内无任何帧；栈转储后终止。 | 缩短脚本粒度、增加有意义的进度帧、调大 `no_progress-ms`，并排查长 I/O 是否缺乏心跳。 |
| `worker_lost` | worker 在回复前退出。 | 不要原地重试整个工作单元；检查 session 是否需要重启。 |
| `worker_unavailable` | worker 无法启动或退出状态不可确认。 | 等待 daemon/worker 恢复；必要时清理 stale context 或 owner。 |
| `daemon_lost` | 结果返回前 daemon 已断开。 | 结果语义为“未知”；不要假定成功或失败，应先查 `daemon status` 并基于请求意图恢复。 |
| `daemon_unresponsive` | daemon 存活但没有心跳或进度帧超过默认阈值。 | 触发 cancel 或上下文级清理；不要假定本次操作已完成。 |
| `operation_cancelled` | 请求已被取消。 | 排队中结果为“未开始”；运行中结果可能部分完成，需按业务幂等策略回滚或继续。 |
| `invalid_no_progress_ms` | 请求的 `no-progress-ms` 超出 catalog 允许的最小值和最大值。 | 使用请求自身的 budget 范围限制用户输入。 |
| `batch_cancelled` / `batch_failed` / `batch_input_failed` | 批量执行中止。 | 根据 `meta.batch.index` 定位失败的顺序位置并停止后续批次。 |
| `preview_unsupported_platform` | 当前平台没有原生 preview 窗口。 | 使用 `rd.session.observe` 或其他无窗口观察方式。 |

**章节来源**
- [public-contract.md:60-200](file://docs/public-contract.md#L60-L200)
- [errors.py:9-109](file://rdc_tool/core/errors.py#L9-L109)
- [dispatch.py:60-150](file://rdc_tool/runtime/dispatch.py#L60-L150)

## 执行预算、进度流与取消
### Execution Budget 语义
- RDC-Tool 不使用固定总时长作为唯一判定依据；主要机制是 **no-progress rule**。
- 只要操作持续发出 heartbeat、progress 或 native_call 帧，就表明仍有进展。
- catalog 中每条工具的 `execution_budget` 都声明：
  - `rule: "no_progress"`
  - `default_no_progress_ms`: 默认无进展时间
  - `min_no_progress_ms` / `max_no_progress_ms`: 可调范围
- `--no-progress-ms N` 可设置当前请求的超时预算；超出范围会在请求开始前返回 `category=validation`。
- 同一预算内依次采取的措施包括：协作截止、worker 打印线程栈、daemon 终止 worker 进程树。
- 控制方法如 daemon status、cancel、context status 不属于业务操作，因此可以保持更短的定期检查间隔，但不会把自身当作任意长时间的业务负载。

```mermaid
stateDiagram-v2
    [*] --> 等待执行
    等待执行 --> 队列中 : "heartbeat.state=queued"
    队列中 --> 运行中 : "heartbeat.state=running"
    运行中 --> 正常完成 : "收到 progress/native_call"
    运行中 --> worker卡住 : "超过 no_progress_ms 且无帧"
    运行中 --> 已取消 : "daemon 取消并在原生调用边界收敛"
    运行中 --> worker丢失 : "worker 在回复前退出"
    队列中 --> 已取消 : "排队阶段取消"
    已取消 --> [*]
    worker卡住 --> [*]
    worker丢失 --> [*]
    正常完成 --> [*]
```

**图表来源**
- [public-contract.md:80-150](file://docs/public-contract.md#L80-L150)
- [progress.py:60-145](file://rdc_tool/progress.py#L60-L145)

**章节来源**
- [public-contract.md:80-140](file://docs/public-contract.md#L80-L140)
- [progress.py:1-50](file://rdc_tool/progress.py#L1-L50)

## 进度流
标准输出和标准错误的用途是严格分离的：
- **标准输出**：最终一个 canonical JSON 信封。
- **标准错误**：当启用 `--progress-stream` 时，输出逐行 NDJSON 帧。

帧类型与触发时机：
| kind | 字段 | 触发时机 |
|---|---|---|
| `heartbeat` | `request_id`、`ts_ms`、`state` | 请求排队时发 `queued`；运行期间发 `running`；daemon 每约 2 秒发送一次。 |
| `progress` | `request_id`、`trace_id`、`operation`、`stage`、`message`、`progress_pct`、`details`、`ts_ms` | 业务逻辑主动报告阶段、百分比和详细信息。 |
| `native_call` | `request_id`、`trace_id`、`name`、`phase`（`enter` 或 `exit`）、`ts_ms` | 调用变化必发 enter；同一次调用最多约 0.5 秒一帧；超过 1 秒的调用还会发 exit。 |

消费注意：
- 帧是事件流，不是完整操作结果；不能仅凭有 stdout 输出就认为最后一次 envelope 对应某个进度帧。
- 同一 `request_id` 可在多个 frame 中出现；consumer 应按 request/tracing 维度聚合。
- 原生调用帧频率被限速，目的是既保证 long-running native call 可观测，又避免帧风暴影响 no-progress 判定。
- 进度投递异常不应改变原生调用或原始操作结果；消费端遇到无法解析的行应跳过而非把整个管道视为失败。

**章节来源**
- [public-contract.md:80-140](file://docs/public-contract.md#L80-L140)
- [progress.py:1-145](file://rdc_tool/progress.py#L1-L145)
- [cli.py:120-220](file://rdc_tool/cli.py#L120-L220)

## TSV 投影与人类可读输出
TSV 是目前唯一受支持的 projection.kind，主要用于表格化的列表或导航结果。

- 客户端通过 `projection={"kind":"tabular","include_tsv_text":true/false}` 请求投影。
- 成功响应位于 `projections.tabular`。
- `format_version` 为 TSV 格式版本，当前定义中来源于核心契约。
- `columns` 列出列名；`rows` 是按列顺序排列的单元格数组。
- `row_count` 是 body 行数。
- 可选 `details_json_path` / `details_json_url` 指向行级详细数据的关联路径或链接。
- 如果设置 `include_tsv_text=true`，则额外提供 `tsv_text`；它是带表头的人类可读文本，便于人类阅读或非 JSON 消费系统直读。
- 表头和单元格采用转义后的稳定 TSV 规范；空值为空字符串，tab 和换行会被转义。
- 对于 VFS entry、artifact row、event action 等常见场景，服务端还补充标准化字段，例如 `name/path/kind`、`artifact_id/type/path/url/mime/size_bytes/storage_backend`、事件动作字段等。

```mermaid
flowchart TD
    Client["调用方"] --> EnvelopeEnvelope["envelopes.projections"]
    EnvelopeEnvelope --> Tabular["projections.tabular"]
    Tabular --> Format["format_version"]
    Tabular --> Columns["columns"]
    Tabular --> Rows["rows"]
    Tabular --> Count["row_count"]
    Tabular --> DetailsPath["details_json_path / details_json_url"]
    Tabular --> TSV["tsv_text(可选)"]
```

**图表来源**
- [envelope.py:60-170](file://rdc_tool/runtime/envelope.py#L60-L170)
- [tsv_projection.py:1-52](file://rdc_tool/core/tsv_projection.py#L1-L52)

**章节来源**
- [envelope.py:60-170](file://rdc_tool/runtime/envelope.py#L60-L170)
- [tsv_projection.py:1-52](file://rdc_tool/core/tsv_projection.py#L1-L52)

## Catalog 契约与指纹探测流程
### Catalog 是什么
Catalog 描述工具名、分组、参数、结果、前置条件、作用域、效果和能力，同时包含每个工具的 execution budget 规则。它由 `rdc_tool/operation_definitions.py` 生成，并最终保存在 `spec/tool_catalog.json`。CLI 的 discovery、tool reference 文档和 runtime catalog 都围绕同一组定义。

### 稳定边界
消费者可依赖：
- 操作名称、分组、参数和结果的声明。
- catalog fingerprint 的内容一致性。
- 每个工具条目中的 `execution_budget.rule`、`default_no_progress_ms`、`min_no_progress_ms`、`max_no_progress_ms`。

消费者**不应**依赖：
- 将包版本号当成接口版本。
- 假设 catalog 中的工具总数绝对不变；可通过 tool count 自检，但不要硬编码。
- 假设分组顺序、显示标题或生成文档的排版顺序是契约。
- 假设 catalog 本身具有授权含义；catalog 声明语义，授权仍由嵌入宿主执行。

### 推荐探测流程
1. 运行 `rdc-tool tools list --full --json` 获取真实 catalog。
2. 校验 `fingerprint` 并与部署策略中冻结的 fingerprint 比较。
3. 若指纹不一致，应拒绝重用旧的能力缓存。
4. 在 catalog 中寻找待调用工具及其 `capabilities`。
5. 根据 `execution_budget` 限制 `--no-progress-ms`。
6. 使用该安装下的捆绑 Python 调用 `cli/run_cli.py`，避免跨安装组合。

```mermaid
sequenceDiagram
    participant Agent as "Agent"
    participant Tool as "rdc-tool"
    participant Spec as "tool_catalog.json"

    Agent->>Tool: tools list --full --json
    Tool-->>Agent: { tool_count, groups, fingerprint, tools[] }
    Agent->>Agent: 冻结 catalog 并校验 fingerprint
    Agent->>Tool: tools describe rd.X --json
    Tool-->>Agent: { capabilities, execution_budget }
    Agent->>Tool: call rd.Y --args ... --no-progress-ms N
    Tool-->>Agent: canonical JSON envelope
```

**图表来源**
- [agent-integration.md:40-70](file://docs/agent-integration.md#L40-L70)
- [build_catalog.py:1-25](file://spec/build_catalog.py#L1-L25)
- [tool_reference.md:1-30](file://docs/tool-reference.md#L1-L30)

**章节来源**
- [public-contract.md:32-45](file://docs/public-contract.md#L32-L45)
- [agent-integration.md:40-70](file://docs/agent-integration.md#L40-L70)
- [build_catalog.py:1-25](file://spec/build_catalog.py#L1-L25)
- [tool_reference.md:1-30](file://docs/tool-reference.md#L1-L30)

## 批量合约
`rdc-tool batch` 或等价批量入口是**顺序、只读的轻量执行约定**：
- 输入是 JSONL 形式的操作序列。
- 消费方式是逐行只读查询：不跳过、不重试、不合并。
- 任一行失败后立即停止；失败行的 index 和 operation 会写入 `meta.batch`。
- `--request-id`、`--progress-stream`、`--no-progress-ms` 等单请求语义在调用点仍然可表达，但批次本身不维持复杂分布式事务语义。
- 与单次 `call` 的关键差异：单次 `call` 聚焦单个操作的 envelope 结果；batch 把顺序执行状态暴露到错误批元数据中，适合外部编排器按 index 做幂等重放或暂停恢复。

```mermaid
flowchart TD
    Start(["开始解析 JSONL"]) --> NextRow{"是否还有下一行？"}
    NextRow -->|否| Done(["完成"])
    NextRow -->|是| Execute["按索引执行操作"]
    Execute --> OkCheck{"ok ?"}
    OkCheck -->|是| NextRow
    OkCheck -->|否| Stop["设置 meta.batch.index / operation<br/>标记 cancelled/in_flight_completion"]
    Stop --> End(["立即结束"])
```

**图表来源**
- [cli_batch.py:1-60](file://rdc_tool/cli_batch.py#L1-L60)

**章节来源**
- [cli_batch.py:1-60](file://rdc_tool/cli_batch.py#L1-L60)

## 兼容性与演进原则
### schema_version、tool_version、result_kind
- `schema_version` 标识 envelope 协议版本，当前为 `3.0.0`。较新的 consumer 可以以此决定字段解析分支，而忽略新增字段。
- `tool_version` 是实际运行工具的版本；它反映的是二进制/包分发状态，不等于接口契约。
- `result_kind` 对普通操作使用操作名；daemon 控制类结果采用专用命名空间，例如 `rdc_tool.daemon.cancel`、`rdc_tool.context.status`。

### category 与 code 扩展原则
- `category` 是稳定的语义分层；新增错误应尽量归类到已有 category，而不是发明新类别。
- `code` 可以更细地表达失败原因，但 consumer 应以 `category` 为主决策依据，并以已知 `code` 作增量优化。
- 移除的操作没有 alias 或转发；遇到 `not_found` 时不应尝试降级到旧名称。

### 不应假设的内部细节
- 不应直接读取 internal metadata 来推断 daemon PID 复用、worker 重建、ReplayDoc 内部错误码或原生调用细节。
- 不应假设 `data` 中的所有字段都存在；新字段需要向后兼容消费。
- 不应假设 preview、渲染、GPU counter、远端连接等平台能力在任何主机上可用。
- 不应从 `status: unavailable` 或 health 缺失推断某项原生能力一定不受支持。

**章节来源**
- [public-contract.md:12-45](file://docs/public-contract.md#L12-L45)
- [public-contract.md:100-200](file://docs/public-contract.md#L100-L200)
- [errors.py:9-109](file://rdc_tool/core/errors.py#L9-L109)
- [agent-integration.md:50-70](file://docs/agent-integration.md#L50-L70)

## 最小用例与恢复路径

### 样例 A：Daemon Lost
- **触发场景**：调用结束后返回值返回前，daemon 进程消失。
- **期望行为**：错误信封；category 通常为运行时相关，reason 和 details 说明 `outcome:"unknown"`、daemon pid/start_generation 和 failure_stage。
- **最小恢复步骤**：
  1. 读取 `error.details.request_id` 与 `error.details.operation`。
  2. 检查 `rdc-tool daemon status --json` 是否仍存在。
  3. 根据业务语义重新执行：若是幂等只读查询可直接重试；否则需重新建立 context/session。
- **风险**：不要仅因 `ok=false` 就自动重试；先区分“肯定失败”和“结果未知”。

**章节来源**
- [public-contract.md:110-150](file://docs/public-contract.md#L110-L150)

### 样例 B：Worker Stuck
- **触发场景**：在配置的 `no_progress_ms` 内没有任何 heartbeat/progress/native_call。
- **期望行为**：`error.code=worker_stuck`，reason 为 `no_progress`；stack_log 提供 worker 栈日志位置和 tail。
- **最小恢复步骤**：
  1. 根据 `last_progress.stage` 分析卡住阶段。
  2. 如果是长 I/O 或原生调用，考虑适当增大 `no-progress-ms`。
  3. 确保长期操作能产生 progress 或 native_call 帧。
  4. 如果 worker 频繁挂起，检查下游系统延迟或 bug，不要简单无限提高预算。

**章节来源**
- [public-contract.md:120-170](file://docs/public-contract.md#L120-L170)
- [progress.py:60-145](file://rdc_tool/progress.py#L60-L145)

### 样例 C：Local Replay Unsupported
- **触发场景**：在当前主机尝试打开本地 replay，但捕获文件的图形 API 不被本机运行库支持。
- **期望行为**：返回 `local_replay_unsupported`，details 包含 `capture_api`、`host_target`、`recovery_hint`。
- **最小恢复步骤**：
  1. 不要创建本地 replay。
  2. 先调用 `rd.remote.connect` 连接到可回放该 capture 的目标。
  3. 将目标 `remote_id` 传给 `rd.capture.open_replay`。

**章节来源**
- [public-contract.md:170-200](file://docs/public-contract.md#L170-L200)

### 样例 D：Remote Not Found
- **触发场景**：传入无效的 `remote_id`，或远端连接已失效。
- **期望行为**：错误归类到对应 category，通常通过 `not_found` 或运行时错误传递，并携带消息与细节。
- **最小恢复步骤**：
  1. 检查远端连接是否仍然存在。
  2. 重新获取有效 `remote_id`。
  3. 不要盲目重试同一个已知的 stale remote。

**章节来源**
- [tool-reference.md:60-120](file://docs/tool-reference.md#L60-L120)
- [errors.py:29-37](file://rdc_tool/core/errors.py#L29-L37)

### 样例 E：Validation Failure
- **触发场景**：未知操作名、未知参数、非法 JSON 参数、`no-progress-ms` 超出 catalog 允许范围。
- **期望行为**：`category=validation`，不会执行原生副作用；若能证明无 effect，还可附加保全相关 details。
- **最小恢复步骤**：
  1. 修正操作名、参数类型或取值范围。
  2. 如果是因为 `no-progress-ms`，先从 catalog 中读取该工具的 `min_no_progress_ms` 与 `max_no_progress_ms`。
  3. 不要把 validation 错误视为上游网络问题并无限重试。

**章节来源**
- [public-contract.md:32-45](file://docs/public-contract.md#L32-L45)
- [errors.py:20-27](file://rdc_tool/core/errors.py#L20-L27)

## 解析伪代码参考

### A：Envelope 解析伪代码
这个示例展示消费者如何安全读取标准信封，但不打印源代码内容：

1. 从标准输出读取文本行。
2. 解析为 JSON object。
3. 校验 `schema_version` 是否为预期值。
4. 根据 `ok` 分支：
   - 成功：读取 `data`、`artifacts`、`projections`。
   - 失败：读取 `error.code`、`error.category`、`error.message`、`error.details`。
5. 读取 `meta.trace_id`、`meta.duration_ms`。
6. 如果遇到 `projections`，按 `kind` 路由；目前只接受 `tabular`。

```mermaid
flowchart TD
    Line["标准输出单行文本"] --> Parse["解析 JSON"]
    Parse --> Version{"schema_version 匹配?"}
    Version -->|否| Reject["按协议版本错误处理"]
    Version -->|是| Branch["根据 ok 分支"]
    Branch -->|true| Success["读取 data/artifacts/projections/meta"]
    Branch -->|false| Error["读取 error.code/category/message/details"]
    Success --> Projection{"projections.kind == tabular?"}
    Projection -->|是| ReadTable["解析 columns/rows/tsv_text"]
    Projection -->|否| Ignore["忽略未知投影"]
    ReadTable --> Done(["返回结果"])
    Ignore --> Done
    Error --> Decision["按 category/code 决定恢复"]
    Decision --> Done
```

**图表来源**
- [contracts.py:80-150](file://rdc_tool/core/contracts.py#L80-L150)
- [envelope.py:1-60](file://rdc_tool/runtime/envelope.py#L1-L60)

### B：Execution Budget 计算伪代码
1. 加载目标工具的 catalog 条目。
2. 读取 `execution_budget.min_no_progress_ms` 和 `execution_budget.max_no_progress_ms`。
3. 如果调用方提供了 `--no-progress-ms`：
   - 检查是否在范围内；不在则返回 `invalid_no_progress_ms`。
   - 在范围内则设置当前请求的实际 `no_progress_ms`。
   - 否则使用默认值。
4. 监控最近一次 progress/native_call 时间戳；若超过预算且无进展，则报告 `worker_stuck`。
5. 若收到 `--request-id` 取消信号，则在下一个原生调用边界停止并返回 `operation_cancelled`。

**章节来源**
- [public-contract.md:100-150](file://docs/public-contract.md#L100-L150)
- [progress.py:60-145](file://rdc_tool/progress.py#L60-L145)

### C：Catalog Fingerprint 校验伪代码
1. 调用 `rdc-tool tools list --full --json`。
2. 读取 `fingerprint`。
3. 将其与部署配置中冻结的 fingerprint 比较。
4. 若不一致：
   - 丢弃缓存的 tool 元信息。
   - 可选择拒绝升级路径或要求重新发布。
5. 从 `tools` 列表中查找 `capabilities` 与 `execution_budget`。
6. 使用该安装下的捆绑 Python 调用 CLI，不使用跨安装的 Python。

**章节来源**
- [agent-integration.md:50-70](file://docs/agent-integration.md#L50-L70)
- [build_catalog.py:1-25](file://spec/build_catalog.py#L1-L25)

## 架构图
下图描述公开调用者在协议层面的关系：

```mermaid
graph TB
    Agent["Agent / 测试框架 / 第三方程序"] --> CLI["rdc-tool CLI"]
    CLI --> Stdout["标准输出<br/>Canonical JSON Envelope"]
    CLI --> Stderr["标准错误<br/>NDJSON 帧(可选)"]
    CLI --> Runtime["RDC-Tool 运行时"]
    Runtime --> Catalog["Catalog<br/>spec/tool_catalog.json"]
    Runtime --> Worker["Worker / 原生层"]
    Catalog --> Agent
    Stdout --> Agent
    Stderr --> Agent
```

**图表来源**
- [agent-integration.md:1-40](file://docs/agent-integration.md#L1-L40)
- [cli.py:1-80](file://rdc_tool/cli.py#L1-L80)
- [build_catalog.py:1-25](file://spec/build_catalog.py#L1-L25)
- [tool_catalog.json:120-160](file://spec/tool_catalog.json#L120-L160)

## 结论
RDC-Tool 的外部公共契约以三个稳定锚点为中心：
1. **Canonical JSON Envelope**：所有操作与 daemon 控制面都应通过 `schema_version`、`result_kind`、`ok`、`error`、`data`、`artifacts`、`meta`、`projections` 解释。
2. **Execution Budget 与 Progress Stream**：no-progress rule 是主要保活与卡死检测机制；progress/heartbeat/native_call 三者共同延续预算。
3. **Catalog Contract**：能力、分组、budget 与 fingerprint 是部署侧校验基础；`tool_version` 不能替代 catalog fingerprint。

外部调用者应避免假设 worker 生命周期、daemon 内部身份、原生层实现细节或平台能力分布是可移植的稳定字段。相反，应依赖 envelope 结构、`error.category`、`code`、`details.failure_stage` 和 catalog 的显式声明来做恢复。