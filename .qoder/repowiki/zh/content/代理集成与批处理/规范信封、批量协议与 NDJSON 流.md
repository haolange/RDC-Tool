# 规范信封、批量协议与 NDJSON 流

<cite>
**本文引用的文件**   
- [公共契约](file://docs/public-contract.md)
- [Agent 集成](file://docs/agent-integration.md)
- [核心契约](file://rdc_tool/core/contracts.py)
- [结果信封实现](file://rdc_tool/runtime/envelope.py)
- [顺序批处理入口](file://rdc_tool/cli_batch.py)
- [进度与请求作用域](file://rdc_tool/progress.py)
- [Worker 主循环](file://ndjson:worker_main_placeholder)
- [Artifact 存储](file://rdc_tool/utils/artifact_store.py)
</cite>

## 目录

1. [引言](#引言)
2. [目标与适用边界](#目标与适用边界)
3. [进程间通信模型](#进程间通信模型)
4. [规范信封结构](#规范信封结构)
5. [结果分类与重试建议](#结果分类与重试建议)
6. [批量协议](#批量协议)
7. [NDJSON 进度流](#ndjson-进度流)
8. [错误处理与中断语义](#错误处理与中断语义)
9. [性能与大对象导出](#性能与大对象导出)
10. [最小可用示例集合](#最小可用示例集合)
11. [消费方解析与容错清单](#消费方解析与容错清单)
12. [故障排除](#故障排除)
13. [结论](#结论)

## 引言

本面向机器消费方的协议参考说明 Agent 如何通过 `rdc-tool` 的标准输出、标准错误和 JSONL 输入进行可靠通信。它聚焦于“如何消费”，而不是命令行的所有使用方式；与人类可读文档保持一致，但更强调校验、边界处理和恢复决策。

该协议由 `rdc-tool` 的公开入口输出两类内容：

- **stdout**：每个有效调用或批处理项输出一个规范的 JSON 信封。
- **stderr（可选）**：开启进度流后输出 NDJSON 帧，用于观察心跳、阶段进度和原生调用边界。

Agent 不应将任意文本当作结构化响应。所有结构化结果都遵循 `schema_version=3.0.0` 的 canonical JSON 信封格式。

## 目标与适用边界

| 项目 | 消费方应遵守的规则 |
|---|---|
| 标准输入 | 仅对 batch 模式发送逐行 `{operation, args}`；普通 `call` 不读取 stdin 作为业务请求。 |
| 标准输出 | 按行解析 JSON；每个结果以换行结束。 |
| 标准错误 | 仅当启用进度流时视为 NDJSON；未启用时不可假定 stderr 是结构化数据。 |
| JSONL | 每行独立完整 JSON，不按块或字节数切分；没有跨行记录。 |
| 成功判断 | 先读 `ok` 字段；不要只通过退出码判断操作成功与否。 |
| 错误判断 | 优先使用 `error.category`、`error.code` 和 `details`，不要把人类消息用作机器分支键。 |
| 版本兼容 | 校验 `schema_version`，忽略未知信封字段，不要依赖 `tool_version` 作为能力契约。 |
| 能力发现 | 使用工具目录（catalog）及其指纹，不假设某个包版本对应固定接口集。 |
| 身份连续性 | 比较完整的 daemon/worker 身份，包括 PID 与进程诞生标识；不能只凭 replay ID。 |
| 取消行为 | 把排队中取消标记为 `not_started`，运行中取消标记为 `cancelled`，已完成的调用不回滚。 |

**章节来源**  
- [public-contract.md:1-70](file://docs/public-contract.md#L1-L70)

## 进程间通信模型

```mermaid
flowchart LR
    Agent["Agent 编排器"] --> CLI["rdc-tool 进程"]
    CLI --> Stdout["stdout<br/>规范信封"]
    CLI --> Stderr["stderr<br/>可选 NDJSON 帧"]
    CLI --> Daemon["daemon/worker 子进程树"]
    Stderr --> Budget["无进展预算监控"]
    Budget --> Cancel["取消边界"]
```

**图示来源**  
- [public-contract.md:47-78](file://docs/public-contract.md#L47-L78)  
- [progress.py:12-29](file://rdc_tool/progress.py#L12-L29)  
- [progress.py:82-145](file://rdc_tool/progress.py#L82-L145)  

### stdout

stdout 写入规范 JSON 文本。每条输出以换行结束，适合逐行读取。消费者应实现以下读取策略：

1. 累积到一个完整行。
2. 尝试按单条 JSON 解析。
3. 如果解析失败，丢弃整行并记录诊断信息，不继续把半行数据误判为另一个结果。
4. 对每个信封首先检查 `schema_version` 是否支持，再根据 `ok` 路由到数据或错误分支。
5. 在批处理模式下允许单个结果失败而不终止整个流水线；但必须停止向尚未处理的后续行写新的请求。

### stderr

stderr 仅在启用进度流后承担协议职责。其用途不是日志管道；Agent 不应把非 NDJSON 的人类诊断误当作协议帧。最佳实践是：

- 若未显式启用进度流，保留 stderr 作为调试后备。
- 若启用进度流，先建立独立 reader，按行解析 `kind`。
- 对未知 `kind` 保持向前兼容，记录后可继续消费其他帧。
- 心跳缺失是超时信号之一，但不是单一终止条件；还要结合是否有 progress/native_call 帧。
- 当 envelope 到达时停止关联该请求的进度帧。

### request_id

request_id 是消费方提供的请求标识，用于将进度帧、错误详情、取消回执与原请求绑定。其要求如下：

| 约束 | 规则 |
|---|---|
| 字符集 | `[A-Za-z0-9._:-]` |
| 长度 | 1–128 个字符 |
| 唯一性 | 同一时刻排队或运行的请求不得重复 |
| 缺失处理 | CLI 可自动生成，但不代表消费方可省略自己的请求跟踪 |
| 关联范围 | heartbeat、progress、native_call 及错误 details 中的对应字段都应来自同一次调度 |
| 冲突结果 | 返回 `request_id_conflict`，消费者应将本次投递视为无效投递，而不是覆盖旧请求 |

**章节来源**  
- [public-contract.md:51-61](file://docs/public-contract.md#L51-L61)

## 规范信封结构

所有命令与操作返回同一个信封结构，其 `schema_version` 当前为 `3.0.0`。信封关键字段如下表所示。

| 字段 | 成功时类型 | 失败时类型 | 含义与消费建议 |
|---|---|---|---|
| `schema_version` | 字符串 | 字符串 | 协议版本号。消费者应拒绝未知大版本，对相同大版本的未知字段保持容忍。 |
| `tool_version` | 字符串 | 字符串 | 实际使用的工具版本，不适合做能力判断。 |
| `result_kind` | 字符串 | 字符串 | 操作的名称或辅助命令名称；可用于分类、上报、仪表化，不作为参数解析键。 |
| `ok` | 布尔值 `true` | 布尔值 `false` | 主成功标志。上层逻辑应以它为首要分支点。 |
| `data` | 字典 | 空字典 | 成功结果的具体负载；字段由具体操作定义。 |
| `artifacts` | 列表 | 可能为列表 | 文件、URL、报告等外部结果的引用，不直接把大型二进制放在 `data`。 |
| `error` | `null` | 字典 | 包含 `code`、`category`、`message`、`details`。消费方只看机器可读字段。 |
| `meta` | 字典 | 字典 | 横切元数据，含 `trace_id`、`transport`、`duration_ms`、`process_identity`、`batch` 等上下文。 |
| `projections` | 字典 | 空字典或保留空值 | 表格投影等可选增强视图。没有 projection 不代表操作失败。 |
| `truth_matrix` | 可选扩展 | 可选扩展 | 如底层实现存在，用于比对或追踪真实性的结构体；不在标准信封必列字段集中。消费者如需使用该字段应在 catalog 或内部契约中明确，而非直接假设所有结果都有它。 |

### Canonical JSON 约束

Canonical JSON 不会输出 JavaScript 非标准数值 `NaN`、`Infinity`、`-Infinity`。对于原生着色器或 capture 数据中出现的相关值，它们会以字符串 `"NaN"`、`"Infinity"`、`"-Infinity"` 出现。

消费方应：

- 把有限浮点数当作数字。
- 把上述三种字符串当作“观察到非有限值”的标记。
- 不对这些字符串做减法、排序或其他算术运算。
- 不把 `"NaN"` 解释为零或缺值。

```mermaid
flowchart TD
    Parse["解析一行 JSON"] --> CheckSchema{"schema_version 受支持？"}
    CheckSchema -->|"否"| RejectVersion["拒绝该信封"]
    CheckSchema -->|"是"| CheckOK{"ok 是否为真？"}
    CheckOK -->|"是"| SuccessBranch["走 data + artifacts + projections"]
    CheckOK -->|"否"| ErrorBranch["走 error.code + category + details"]
    SuccessBranch --> OptionalFields["处理 meta、artifacts、projection"]
    ErrorBranch --> OptionalFields
    OptionalFields --> UnknownKind{"遇到未知字段？"}
    UnknownKind -->|"是"| IgnoreUnknown["忽略后继续处理"]
    UnknownKind -->|"否"| Done["完成"]
```

**图示来源**  
- [core/contracts.py:88-116](file://rdc_tool/core/contracts.py#L88-L116)  
- [core/contracts.py:118-170](file://rdc_tool/core/contracts.py#L118-L170)  
- [runtime/envelope.py:25-60](file://rdc_tool/runtime/envelope.py#L25-L60)  

**章节来源**  
- [public-contract.md:15-45](file://docs/public-contract.md#L15-L45)  
- [core/contracts.py:88-170](file://rdc_tool/core/contracts.py#L88-L170)  
- [runtime/envelope.py:25-60](file://rdc_tool/runtime/envelope.py#L25-L60)  

## 结果分类与重试建议

信封的错误部分至少包含四个机器可读字段：

| 字段 | 类型 | 消费方用途 |
|---|---|---|
| `error.category` | 字符串 | 决定重试策略族：`validation` 通常不重试，`capability` 通常需要降级或提示用户，`runtime` 可能可重试但需结合状态。 |
| `error.code` | 字符串 | 匹配具体错误类型，用于指标、告警、上报通道和用户反馈分类。 |
| `error.message` | 字符串 | 面向用户或诊断查看，不应作为代码分支依据。 |
| `error.details` | 字典 | 包含恢复线索、上下文身份、最后进度、堆栈路径等结构化信息。 |

### 典型分类与处理

| 类别 | 示例 code | 是否重试 | 建议动作 |
|---|---|---|---|
| `validation` | `batch_failed`、`batch_input_failed`、`invalid_no_progress_ms`、`not_found`、`request_id_conflict` | 否 | 修正请求、参数或上游状态；不要自动重投。 |
| `capability` | `local_replay_unsupported`、`preview_unsupported_platform`、`frame_timing_unavailable` | 谨慎 | 切换远端回放、跳过窗口预览或改用替代能力，而不是无限重试。 |
| `runtime` | `daemon_lost`、`daemon_unresponsive`、`worker_stuck`、`worker_lost`、`operation_cancelled` | 视情况 | 检查 daemon/worker 身份、session 恢复状态，必要时重启会话或上报运维。 |

### `rejection_proof`

某些前置拒绝会提供“无效果证明”。满足以下条件才可能发放：

- 本次请求没有执行原生副作用。
- 入口与失败时的回放对象、当前事件、shader replacement 及其他受影响记录逐项一致。
- 系统能核验前述一致性。

此时返回 `category=validation`，并在 `details` 中给出：

- `effects_attempted=false`
- `context_preserved=true`
- `failure_stage`

若已经发生会话恢复、preview 同步、事件应用、替换、导出写盘或任一状态无法核验，则不使用该证明，而归类为 `runtime`。单独的 `failure_stage` 仍可用于诊断，但不能单独视为无效果保证。

### 上层重试矩阵

| 场景 | 是否原请求重试 | 是否重启 session | 上报建议 |
|---|---:|---:|---|
| `validation` | 否 | 通常否 | 立即失败给调度层并暴露参数问题。 |
| `capability` | 否 | 通常否 | 切换能力方案或要求目标环境满足条件。 |
| `daemon_lost` | 谨慎 | 是 | 验证 session 是否存活，恢复时重新获取上下文。 |
| `daemon_unresponsive` | 谨慎 | 视情况 | 认为执行结果未知；需要排查 daemon 进程。 |
| `worker_stuck` | 否 | 是 | 保存 worker exit 日志和 last progress。 |
| `worker_lost` | 否 | 是 | 重建 worker 后重新评估是否需要恢复回放。 |
| `operation_cancelled` | 根据 outcome | 看清理状态 | `queued` 可重新提交；`running` 应等待清理收敛后再决定。 |
| 普通业务 `Failure` | 按业务策略 | 看影响面 | 使用 `details` 区分可重试业务异常与硬错误。 |

**章节来源**  
- [public-contract.md:15-45](file://docs/public-contract.md#L15-L45)  
- [public-contract.md:47-78](file://docs/public-contract.md#L47-L78)  
- [public-contract.md:80-110](file://docs/public-contract.md#L80-L110)  

## 批量协议

批量模式是只读串行协议，不接受生命周期修改或写操作的副作用。它使用 JSONL 文件作为输入，按行顺序执行。

### 行格式

每一行是一个 JSON 对象，且只能有这两个键：

| 键 | 必需 | 类型 | 约束 |
|---|---:|---|---|
| `operation` | 是 | 字符串 | 必须在当前 catalog 中存在。 |
| `args` | 是 | 对象 | 必须符合该 operation 的参数合约。 |

### 执行语义

1. 从文件顶部开始逐行读取。
2. 如果当前行不是 JSON 对象，或缺少 `operation` / `args`，立即构造失败信封，并把失败原因记入 `error.code`。
3. 校验 operation 是否在 catalog 中；未知 operation 返回 `not_found`。
4. 校验 `args`；参数非法返回 `validation` 错误。
5. 确认该 operation 不属于写操作或生命周期操作；不允许的效果返回 `validation` 错误。
6. 执行操作并写出一个信封。
7. 若触发中断，把当前信封补充 `cancelled=true` 和飞行中完成观察状态，然后终止后续行。
8. 若当前结果是失败信封，立即停止后续行。
9. 正常结束时返回零退出码；因单结果失败结束返回一；被中断返回 130；读取输入失败返回 2。

```mermaid
flowchart TD
    Start["打开 JSONL 文件"] --> ReadLine["读取一行"]
    ReadLine --> EOF{"是否读到末尾？"}
    EOF -->|"是"| SuccessBatch["返回成功退出码"]
    EOF -->|"否"| Parse["解析 JSON 对象"]
    Parse --> ValidShape{"只有 operation 和 args？"}
    ValidShape -->|"否"| ValidationError["批处理输入格式错误"]
    ValidShape -->|"是"| ResolveOp["查找 operation"]
    ResolveOp --> Exists{"操作存在？"}
    Exists -->|"否"| NotFound["返回 not_found"]
    Exists -->|"是"| ValidateArgs["校验参数与 effects"]
    ValidateArgs --> Allowed{"允许读取？"}
    Allowed -->|"否"| EffectForbidden["批处理只允许只读操作"]
    Allowed -->|"是"| Execute["执行并写出信封"]
    Execute --> Interrupted{"被中断？"}
    Interrupted -->|"是"| StopBatch["标记取消并返回 130"]
    Interrupted -->|"否"| OkCheck{"ok 为真？"}
    OkCheck -->|"否"| StopOnFirstFail["首错即停并返回 1"]
    OkCheck -->|"是"| ReadLine
```

**图示来源**  
- [cli_batch.py:1-61](file://rdc_tool/cli_batch.py#L1-L61)  

### request_id 与批处理

batch 模式的每个结果信封都会带上 `meta.batch.index` 和 `meta.batch.operation`。它不同于普通的 `--request-id`：batch 本身是“多个独立调用的序列化封装”，因此推荐消费方同时保留：

- `result_kind`：操作名。
- `meta.batch.index`：文件行号。
- 若使用了 `--request-id`，则将其加入结果上报，方便与进度、错误或 daemon cancel 回执对齐。
- 首次失败的行索引作为该 batch 的失败位置。

### 隐式行为清单

| 行为 | 是否存在 |
|---|---:|
| 隐式重试 | 否 |
| 跳过失败项继续执行后续 | 否 |
| 并发执行多个 operation | 否 |
| 自动回滚前面成功的 operation | 否 |
| 自动重试 catalog 中移除的操作 | 否 |
| 在 SIGINT 下停止后续行 | 是 |
| 在 batch 成功后仍继续打印剩余结果 | 否 |

**章节来源**  
- [cli_batch.py:1-61](file://rdc_tool/cli_batch.py#L1-L61)  
- [public-contract.md:37-45](file://docs/public-contract.md#L37-L45)  

## NDJSON 进度流

进度流通过 stderr 输出每行一个的 JSON 帧。帧以 `kind` 字段区分类型。消费方应把它视作独立于 stdout 的管道。

### 帧类型定义

| kind | 必要字段 | 意义 |
|---|---|---|
| `heartbeat` | `request_id`、`ts_ms`、`state` | daemon 表示请求仍在队列或运行中。`state` 为 `queued` 或 `running`。 |
| `progress` | `request_id`、`trace_id`、`operation`、`stage`、`message`、`ts_ms`，以及可选的 `progress_pct`、`details` | 显示某阶段的推进状况。`progress_pct` 不是总进度计数器，只是该阶段或源数据提供的百分比。 |
| `native_call` | `request_id`、`trace_id`、`name`、`phase`、`ts_ms` | 显示长原生调用的 enter 或 exit，为“无进展预算”提供观察点。 |

```mermaid
flowchart TD
    Stream["stderr 流"] --> Frame{"解析一行 JSON"}
    Frame --> Kind{"识别 kind"}
    Kind -->|"heartbeat"| Heartbeat["更新最近心跳时间"]
    Kind -->|"progress"| Progress["更新阶段、进度、last_progress"]
    Kind -->|"native_call"| Native["更新 last_native_call 和活跃调用边界"]
    Kind -->|"其他"| UnknownFrame["忽略或记录诊断"]
    Heartbeat --> Timeout{"超过 no_progress_budget？"}
    Progress --> Timeout
    Native --> Timeout
    Timeout -->|"是"| Stuck["判定 worker 卡住"]
    Timeout -->|"否"| WaitEnvelope["等待最终 envelope"]
    UnknownFrame --> WaitEnvelope
    Stuck --> EnvelopeReceived{"最终 envelope 已收到？"}
    WaitEnvelope --> EnvelopeReceived
    EnvelopeReceived -->|"否"| ErrorEnvelope["返回 worker_stuck 或 worker_request_failed"]
    EnvelopeReceived -->|"是"| Done["关闭该请求的观察周期"]
```

**图示来源**  
- [public-contract.md:47-78](file://docs/public-contract.md#L47-L78)  
- [progress.py:12-29](file://rdc_tool/progress.py#L12-L29)  
- [progress.py:82-145](file://rdc_tool/progress.py#L82-L145)  

### 字段解读

| 字段 | 消费方用法 |
|---|---|
| `frame.timestamp_ms` | 记录本地时间戳用于指标和诊断；消费方时钟漂移不影响逻辑，只要用于超时比较即可。 |
| `message` | 面向人类理解流程，如正在连接设备、导入事件、读取纹理；不能作为控制分支键。 |
| `stage` | 比 message 更适合聚合 UI 阶段，但也不应被视为稳定枚举，应结合 catalog 或前端映射表展示。 |
| `count` | 如上游操作提供计数进度，可作为增量或绝对计数显示；协议不强制其单调递增。 |
| `size` | 如原始对象大小，可用于估算吞吐量；同样不应假设其严格正确或总是存在。 |
| `progress_pct` | 可选百分比。缺失时表示没有百分比进度。 |
| `details` | 携带扩展信息，例如原生调用名称、远程主机、缓冲偏移、渲染管线名称等。 |

### 无进展预算与取消观察

操作没有固定最长运行时间限制，而是采用无进展预算：只要在预算内持续产出 heartbeat、progress 或 native_call 帧，就认为工作仍在进行。默认值为五分钟左右，但可以通过参数调整。

消费方的监控循环应保持：

- `last_heartbeat_ms`
- `last_progress_ms`
- `last_native_call_ms`
- `current_stage`
- `current_native_call_name`

任何一项更新都会刷新最近活动时间。若三者均超过预算阈值，则认为 worker 卡住。同时仍需监听：

- `status.cancel`：上层主动取消。
- stdin：worker 侧 cancel 指令。
- 最终 envelope。
- worker 进程终止。

`native_call.enter` 表示长调用开始；`native_call.exit` 表示该调用结束。框架会对同名调用限频发出 enter，并对超过阈值的调用确保 exit 帧，从而让长期阻塞也能被无进展检测捕获。

**章节来源**  
- [public-contract.md:47-78](file://docs/public-contract.md#L47-L78)  
- [progress.py:8-29](file://rdc_tool/progress.py#L8-L29)  
- [progress.py:82-145](file://rdc_tool/progress.py#L82-L145)  

## 错误处理与中断语义

### 信封级错误 vs 进程级错误

Agent 应避免仅通过进程退出码判断成败。虽然批量模式在某些失败时会设置特定退出码，但可靠消费方仍应解析每个信封：

- `ok=false`：按 `error.category`、`error.code`、`details` 分类处理。
- 进程意外崩溃：stdin/stdout 关闭、stderr reader 终止、socket/pipe 断开。
- 健康探测失败：daemon_lost、daemon_unresponsive、worker_unavailable。

### validation failure

发生在执行前的错误，常见原因是参数非法、catalog 中没有 operation、batch 接受了不允许的写操作、或 `no-progress-ms` 超出范围。

消费方策略：

1. 立即记录 `error.message` 以供人类诊断。
2. 用 `error.category=validation` 避免自动重试。
3. 将 `details` 暴露给调试界面。
4. 如果是 catalog 中没有的旧操作，按升级策略引导修复，而不是重试。

### worker lost

worker 在 response 构建前退出。这并不意味着该次操作成功或失败；结果处于未知状态。

消费方应当：

1. 检查 `outcome` 是否为 `unknown`。
2. 保留 `failure_stage`、`reason`、`trace_id`、`request_id`、`last_progress`。
3. 不直接重试原请求。
4. 标记所属 context 可能需要重启。
5. 在恢复前先收集 worker 的 stack log path 和 tail。

### remote bootstrap 失败

远端引导属于运行时基础设施错误。消费方应将其与业务逻辑错误分开：

- 如果是连接、设备发现、认证或会话建立失败，优先修复传输层。
- 如果导致 worker 退出，则统一走到 worker-level 错误分支。
- 不要因远程临时错误而放弃整个 session，除非 session 自身确实损坏。
- 使用 `recovery_hint` 和 `details` 选择下一步，不要只靠人类消息。

### worker stuck vs 进程崩溃

| 现象 | 更可能的原因 | 处理建议 |
|---|---|---|
| 长时间无 heartbeat、无 progress、无 native_call，之后收到 `worker_stuck` | worker 未按时产生帧 | 查看 `stack_log.path/tail`，收集 `last_progress` 后重试时需要决定是否恢复会话。 |
| stdin/stdout 突然关闭且无 envelope | 可能进程崩溃 | 读取 exit code 和日志；不确定业务结果时按 unknown 处理。 |
| 有 heartbeat 但很久没有其它帧 | daemon 存活但未进入执行或未推送帧 | 先看 `state` 是否仍为 `running`，再判断是调度延迟还是 worker 未产帧。 |
| 有 native_call.enter 但没有 exit | 超长调用仍在执行 | 延长观测窗口，不要过早报 stuck。 |
| cancel 后仍然无收敛帧 | 取消未 settle | worker 可能被终止；查询 `daemon cancel` 回执或使用 context status 确认结局。 |

### 进程身份与连续性

每次涉及 worker 的结果都要带上进程身份。消费方应维护“最近 worker identity”，在恢复或重试时比较：

- PID
- `start_generation`

仅当两者完全一致时，才能认为仍是同一 worker。任何变化都表示重建；即使 capture/session/replay ID 不变也不能作为连续性证据。

**章节来源**  
- [public-contract.md:47-78](file://docs/public-contract.md#L47-L78)  
- [public-contract.md:30-45](file://docs/public-contract.md#L30-L45)  

## 性能与大对象导出

协议鼓励将大型数据放入 artifacts，而不是把所有字节压进 JSON envelope 的 `data` 字段。

### 何时使用 artifact

- 图像、截图、PNG 导出。
- shader dump、汇编文本或诊断文件。
- 大数组导出。
- report 或其他持久产物。
- URL 引用远端结果。

### Artifact 结构要点

artifact 是元数据描述，不是 blob 本体。它可包含：

| 字段 | 说明 |
|---|---|
| `artifact_id` | 内容寻址标识，常基于 SHA1/SHA256。 |
| `type` | 例如文件、图片、report 等。 |
| `path` | 本地路径候选。 |
| `url` | 外部或 `rdc-tool://` URI 候选。 |
| `mime` | MIME 类型。 |
| `size_bytes` | 文件大小。 |
| `sha256` | 完整性摘要。 |
| `storage_backend` | 后端，如 local 或 external。 |
| `metadata` | 可选扩展元数据。 |

### 大数组导出的消费建议

当 `data` 包含大数组或大型资源列表时，消费者应考虑：

1. 不直接把全部数组下载到主进程内存并做重型转换。
2. 优先通过 `artifacts` 或 `provisions.tabular.rows` 等外部载体消费。
3. 若需要遍历结果，使用流式读取。
4. 对 TSV 投影，按行解析 CSV 风格结构，而不是整体反序列化为大 Python 对象再筛选。
5. 将图像等大对象交给 artifact store 或缓存层，不要在 API 层反复编解码。

### batch size 限制

尽管批量协议可以逐行运行，但消费方不应一次性把一个巨大的 JSONL 文件全部加载为内存对象。推荐策略：

- 按行异步读取，而不是 `read().splitlines()`。
- 每个 batch item 最多在内存保留一条待执行请求和一个 inflight envelope。
- batch 过大时应拆分为多轮，并结合批次上限、失败上限和吞吐上限。
- 单次阻塞过大的批处理可能锁住整个 request；因此 batch 不宜过大，尤其是包含导出或重型查询时。

### ArtifactStore 角色

底层 artifact store 使用 SHA256 作为内容的 key，并按两级分片路径存储。它支持对大文件流式计算哈希，避免一次性加载整个文件到内存。消费方在拿到 artifact 引用时，可按 `storage_backend`、`path` 或 `url` 访问实际数据。

**章节来源**  
- [core/contracts.py:24-103](file://rdc_tool/core/contracts.py#L24-L103)  
- [utils/artifact_store.py:1-120](file://rdc_tool/utils/artifact_store.py#L1-L120)  
- [runtime/envelope.py:147-197](file://rdc_tool/runtime/envelope.py#L147-L197)  

## 最小可用示例集合

以下为面向消费的协议示例，不展示完整源代码，只列出关键结构。

### 成功 call 的信封

```json
{
  "schema_version": "3.0.0",
  "tool_version": "版本号字符串",
  "result_kind": "rd.some_operation",
  "ok": true,
  "data": {
    "resource_id": "示例数据",
    "count": 123
  },
  "artifacts": [],
  "error": null,
  "meta": {
    "trace_id": "链路标识",
    "transport": "core",
    "duration_ms": 120
  },
  "projections": {}
}
```

消费方解析流程：

1. 验证 `schema_version`。
2. 进入 `ok=true` 分支。
3. 从 `data` 中提取业务字段。
4. 若 `artifacts` 非空，按 artifact 约定下载或复制数据。
5. 使用 `meta.trace_id` 上报分布式指标。

### 失败 call 的信封

```json
{
  "schema_version": "3.0.0",
  "tool_version": "版本号字符串",
  "result_kind": "rd.pipeline.get_state",
  "ok": false,
  "data": {},
  "artifacts": [],
  "error": {
    "code": "pipeline_not_found",
    "category": "validation",
    "message": "pipeline 不存在",
    "details": {
      "pipeline_id": "id",
      "source": "replay"
    }
  },
  "meta": {},
  "projections": {}
}
```

消费方解析流程：

1. 进入 `ok=false` 分支。
2. 使用 `error.category` 判断是否可重试。
3. 使用 `error.code` 路由告警或用户提示。
4. 不要直接根据 `message` 做代码分支。

### 批处理 JSONL 文件

```text
{"operation":"rd.context.list","args":{}}
{"operation":"rd.capture.open_replay","args":{"capture_path":"/captures/example.rdc"}}
{"operation":"rd.session.get_context","args":{}}
{"operation":"未知操作","args":{}}
```

预期行为：

- 第一行成功输出信封。
- 第二行成功输出信封。
- 第三行成功输出信封。
- 第四行由于 operation 不存在，输出失败信封。
- 随后不再读取第五行，因为首错即停。
- 每个信封的 `meta.batch.index` 分别对应 0、1、2、3。

### NDJSON 进度帧片段

```json
{"kind":"heartbeat","request_id":"a1","ts_ms":1700000000000,"state":"running"}
{"kind":"progress","request_id":"a1","trace_id":"t1","operation":"rd.texture.read","stage":"import_events","message":"已扫描 40%","progress_pct":40,"ts_ms":1700000001000}
{"kind":"native_call","request_id":"a1","trace_id":"t1","name":"ReadTexture","phase":"enter","ts_ms":1700000002000}
{"kind":"native_call","request_id":"a1","trace_id":"t1","name":"ReadTexture","phase":"exit","ts_ms":1700000003000}
```

消费方伪代码：

```text
初始化 last_frame_time = now()
初始化 last_progress_time = last_frame_time
初始化 last_heartbeat_time = last_frame_time
初始化 last_native_call_time = last_frame_time
初始化 active_native_call = None

对每一行 stderr：
    frame = json_parse(line)
    ts = frame.ts_ms

    switch frame.kind:
        case "heartbeat":
            last_heartbeat_time = ts
            state = frame.state
        case "progress":
            last_progress_time = ts
            stage = frame.stage
            pct = frame.progress_pct
        case "native_call":
            last_native_call_time = ts
            active_native_call = frame.name if phase == "enter" else None
        default:
            ignore_or_log(frame)

    if (now - max(last_heartbeat_time, last_progress_time, last_native_call_time)) > budget:
        mark_as_stalled()
        cancel_or_timeout()

如果 stdout 收到 envelope：
    结束该请求的进度观测
```

**章节来源**  
- [public-contract.md:47-78](file://docs/public-contract.md#L47-L78)  
- [cli_batch.py:1-61](file://rdc_tool/cli_batch.py#L1-L61)  
- [progress.py:12-29](file://rdc_tool/progress.py#L12-L29)  
- [progress.py:82-145](file://rdc_tool/progress.py#L82-L145)  

## 消费方解析与容错清单

### 稳健解析步骤

1. 启动 `rdc-tool`，保留 stderr 用于 NDJSON。
2. 先读 stdout 行并解析 JSON。
3. 若启用进度流，启动 stderr reader。
4. 根据 `result_kind` 和 `meta.batch` 分类结果。
5. 使用 `error.category`+`error.code` 决定重试或上报。
6. 在 worker 相关错误中核对 worker identity、trace_id 和 last progress。
7. 在大数组导出中使用 artifacts，而不是把大型数组全部放进内存。
8. 对 batch 模式逐个行处理，首错即停，不隐式重试。
9. 对所有未知 JSON 字段保持向前兼容。
10. 在进程退出后仍解析最后一个 envelope 的 `ok`，而不是只读 exit code。

### 幂等性和事务边界

- 批处理没有补偿机制。
- 运行中的原生调用不会因为取消而回滚。
- 操作自身的清理已执行，但业务数据是否持久化取决于具体 operation。
- 对写操作的幂等性应由 Agent 上层维护，而不是依赖 batch 自动回滚。

### 指标采集建议

建议至少上报：

| 指标 | 取值来源 |
|---|---|
| 调用总数 | 每个 envelope 计一次 |
| 成功数 | `ok=true` |
| 失败数 | `ok=false` |
| 按 category 失败 | `error.category` |
| 按 code 失败 | `error.code` |
| batch 失败行数 | `meta.batch.index` |
| 最后耗时 | `meta.duration_ms` |
| 卡住次数 | no-progress 超时 |
| 取消次数 | `error.code=operation_cancelled` |
| worker 异常 | `worker_stuck`、`worker_lost`、`worker_unavailable` |
| daemon 异常 | `daemon_lost`、`daemon_unresponsive` |

**章节来源**  
- [core/contracts.py:88-170](file://rdc_tool/core/contracts.py#L88-L170)  
- [runtime/envelope.py:25-60](file://rdc_tool/runtime/envelope.py#L25-L60)  
- [public-contract.md:47-78](file://docs/public-contract.md#L47-L78)  
- [cli_batch.py:1-61](file://rdc_tool/cli_batch.py#L1-L61)  

## 故障排除

| 症状 | 检查重点 | 处理 |
|---|---|---|
| stdout 无输出但有输出 | 确认命令是否启用 `--json` 或正常写入 stdout。注意人类输出通常不走规范信封，machine agent 应按 JSON 解析。 | 先用 `version --json` 验证入口。 |
| stderr 大量乱文本 | 可能未启用进度流，stderr 是普通输出。 | 区分 `--progress-stream` 与普通诊断输出。 |
| 一直卡住 | 检查 heartbeat、progress、native_call；比较 no-progress-budget。 | 扩大日志范围，查看 stack_log tail。 |
| `worker_stuck` | 最后一次 activity 是什么？是否在执行 long native call？ | 不要立即重试；检查 session 是否需要 restart。 |
| `worker_lost` | worker 是否在回复前退出？是否有 session requires_restart？ | 重新建立 worker 并核查回放状态。 |
| `daemon_lost` | daemon 是否还在运行？context 是否仍然存在？ | 不盲猜结果；重新取得上下文和 session。 |
| batch 提前停止 | 是否有一行 malformed JSON 或不允许的 write operation。 | 用 `meta.batch.index` 定位行号。 |
| artifact 打不开 | 检查 storage_backend、path、url、size_bytes。 | 按 URL 或本地路径解析，不要假设 path 一定存在。 |
| `rejection_proof` 不可信 | 是否已经发生会话恢复、preview、导出或其他副作用。 | 自己独立校验 context 和 session。 |

**章节来源**  
- [public-contract.md:1-70](file://docs/public-contract.md#L1-L70)  
- [agent-integration.md:1-70](file://docs/agent-integration.md#L1-L70)  

## 结论

Agent 消费 `rdc-tool` 的核心原则是：**以规范信封为主事实、以 NDJSON 流为辅事实、以进程生命周期为最终边界**。

消费方应实现三层检查：

1. **协议层**：`schema_version`、`ok`、`error.category`、`error.code`。
2. **调度层**：request_id、batch index、trace_id、duration_ms。
3. **进程层**：daemon pid、worker pid、start_generation、exit status、进度帧活跃度。

这样可以在不紧耦合 CLI 界面的前提下，安全地组合 discovery、call、batch、cancel、context status 和 artifact 引用，把人类可读输出留给诊断，把机器可读信封留给自动化编排。