# 公共契约与 Canonical Envelope

<cite>
**本文引用的文件**
- [rdc_tool/core/contracts.py](file://rdc_tool/core/contracts.py)
- [rdc_tool/runtime/envelope.py](file://rdc_tool/runtime/envelope.py)
- [rdc_tool/runtime/dispatch.py](file://rdc_tool/runtime/dispatch.py)
- [docs/public-contract.md](file://docs/public-contract.md)
- [docs/agent-integration.md](file://docs/agent-integration.md)
- [rdc_tool/timeout_policy.py](file://rdc_tool/timeout_policy.py)
- [rdc_tool/progress.py](file://rdc_tool/progress.py)
- [spec/tool_catalog.json](file://spec/tool_catalog.json)
</cite>

## 目录
1. [引言](#引言)
2. [项目结构](#项目结构)
3. [核心组件](#核心组件)
4. [架构总览](#架构总览)
5. [详细组件分析](#详细组件分析)
6. [依赖关系分析](#依赖关系分析)
7. [性能与超时考量](#性能与超时考量)
8. [故障排查指南](#故障排查指南)
9. [兼容性变更策略](#兼容性变更策略)
10. [附录：JSON 与 NDJSON 示例](#附录json-与-ndjson-示例)

## 引言
本文件为 RDC-Tool 的“公共契约与 Canonical Envelope”参考文档。它面向 client、RDC-Agent 及任何通过 `rdc-tool` shell 接口消费结果的消费者，说明以下契约边界：

- 标准信封字段及其含义。
- 成功结果 `result_kind`、错误 `category`、`code`、`details` 的分类语义。
- 进度流（progress stream）的 NDJSON 帧类型与其和无进展预算、执行预算的关系。
- Request ID、取消协议、daemon lost、worker stuck/lost/unavailable 的错误传播规则。
- `(pid, start_generation)` 进程身份在连续性检查中的作用。
- 本地回放回退策略：`local_replay_unsupported`、catalog mismatch、fingerprint 校验失败、`local_replay_unsupported` 等。
- JSON 和 NDJSON 示例、典型故障诊断步骤，以及 breaking change 与兼容扩展的区分。

## 项目结构
围绕公共契约的关键实现集中在以下几层：

- `core/contracts.py`：定义 schema 版本、tool version、canonical 成功/错误构造函数、artifact 工厂及 TSV 相关常量。
- `runtime/envelope.py`：操作结果包装器 `Success`、`Failure`，投影生成与保留字段保护。
- `runtime/dispatch.py`：将操作结果规范化为标准信封，注入 `process_identity`、`trace_id`、`duration_ms`。
- `progress.py`：进度事件、原生调用帧、每个请求的无进展预算与取消状态。
- `timeout_policy.py`：单一来源的执行预算与守护进程控制时限。
- `docs/public-contract.md`：对外的稳定行为说明，包括信封、进程身份、执行预算、取消、回放健康等。
- `docs/agent-integration.md`：Agent 发现、catalog 指纹冻结与授权边界。
- `spec/tool_catalog.json`：由操作定义生成的 catalog 与 fingerprint 清单。

```mermaid
graph TB
    Agent["RDC-Agent / Client"] --> CLI["rdc-tool Shell 命令"]
    CLI --> Dispatch["dispatch_operation<br/>标准化信封"]
    Dispatch --> Contracts["core.contracts<br/>canonical_success / canonical_error"]
    Dispatch --> RuntimeEnvelope["runtime.envelope<br/>Success / Failure"]
    Dispatch --> Progress["progress.RequestScope<br/>无进展预算"]
    Dispatch --> TimeoutPolicy["timeout_policy<br/>execution_budget"]
    CLI --> Catalog["spec/tool_catalog.json<br/>版本、分组与 fingerprint"]
```

**图示来源**
- [rdc_tool/runtime/dispatch.py:1-152](file://rdc_tool/runtime/dispatch.py#L1-L152)
- [rdc_tool/core/contracts.py:1-120](file://rdc_tool/core/contracts.py#L1-L120)
- [rdc_tool/runtime/envelope.py:1-60](file://rdc_tool/runtime/envelope.py#L1-L60)
- [rdc_tool/progress.py:1-145](file://rdc_tool/progress.py#L1-L145)
- [rdc_tool/timeout_policy.py:1-95](file://rdc_tool/timeout_policy.py#L1-L95)
- [spec/tool_catalog.json:1-80](file://spec/tool_catalog.json#L1-L80)

**分节来源**
- [rdc_tool/runtime/dispatch.py:1-152](file://rdc_tool/runtime/dispatch.py#L1-L152)
- [docs/agent-integration.md:1-70](file://docs/agent-integration.md#L1-L70)

## 核心组件

### Canonical Envelope 字段

Canonical envelope 是客户端可依赖的唯一响应骨架；schema 当前版本为 `3.0.0`。

| 字段 | 位置 | 类型 | 语义 | 兼容变化原则 |
|---|---|---|---|---|
| `schema_version` | envelope 顶层 | `string` | 当前值固定为 `3.0.0`，用于未来 schema 演进判断。 | 修改为其他版本属于 breaking change。 |
| `tool_version` | envelope 顶层 | `string` | 当前工具的发行版本号。 | 新增字段或升级值不影响旧 client；仅作为安装信息，不表示能力授权。 |
| `result_kind` | envelope 顶层 | `string` | 成功时为被调用的完整操作名，例如 `rd.capture.open_replay`；daemon 控制命令使用其内部 kind。 | 新增值可兼容；已有值的含义变化属于 breaking change。 |
| `ok` | envelope 顶层 | `boolean` | `true` 表示成功，`false` 表示已报告错误。 | 已有语义不变；添加新 top-level 字段可兼容。 |
| `data` | envelope 顶层 | `object` | 成功时的业务数据。失败时为 `{}`，但某些 worker 失败仍包裹成 `result_kind=原操作名` 的成功壳，只是 `ok=false` 和 `error` 存在。 | 新增可选字段可兼容；删除已返回字段属于 breaking change。 |
| `artifacts` | envelope 顶层 | `array` | 由 operation payload 中的路径或 URL 发布到 artifact store 后的清单。 | 增加 artifact 条目可兼容；删除 artifact 本身不属于 error。 |
| `error` | envelope 顶层 | `object|null` | 成功时为 `null`；失败时为包含 `code`、`category`、`message`、`details` 的对象。 | 新增字段可兼容；已有字段的名称、类型或语义变化属于 breaking change。 |
| `meta` | envelope 顶层 | `object` | 运行时元数据，可能包含 `trace_id`、`transport`、`duration_ms`、`process_identity`。 | 新增字段可兼容；消费者不应假设所有子字段永远存在。 |
| `projections` | envelope 顶层 | `object` | 表格化投影，例如 `tabular`，含 `format_version`、`columns`、`rows`、`row_count` 等。 | 新增 projection 可兼容；投影列变化应被视为格式变更而非 data 兼容问题。 |
| truth matrix | 非信封字段 | 逻辑契约 | 描述“前置拒绝证明”“回放恢复证明”“本地回放回退”等事实矩阵，见后文。 | 若代码实现与文档不一致，以代码与测试为准，但对外契约应以 public-contract 为准维护一致性。 |

成功构造时，`data`、`meta`、`projections` 会经过 `json_safe` 序列化，禁止把 envelope 顶级字段用作操作数据的 key。失败构造时，错误必须包含明确的 `code`、`category`、`message`、`details`。

**分节来源**
- [rdc_tool/core/contracts.py:1-120](file://rdc_tool/core/contracts.py#L1-L120)
- [rdc_tool/runtime/envelope.py:1-60](file://rdc_tool/runtime/envelope.py#L1-L60)
- [rdc_tool/runtime/dispatch.py:76-152](file://rdc_tool/runtime/dispatch.py#L76-L152)
- [docs/public-contract.md:9-27](file://docs/public-contract.md#L9-L27)

### 结果分类：kind、category、code、details

- `result_kind`：标识哪个操作的响应。对于普通操作，它是操作名；对于 daemon 控制类行为，它对应具体命令的结果 kind。consumer 应按实际 catalog 注册的名称消费结果，不应硬编码固定数量或按版本推断可用操作。
- `ok`：快速判断信封是否承载操作级错误。
- `error.category`：高层错误域，常见值包括：
  - `validation`：参数、catalog、指纹、前置条件或 no-progress 预算无效。
  - `capability`：原生能力缺失，例如预览窗口不受支持、帧计时计数器不可用、解码不支持。
  - `runtime`：进程、daemon、worker、会话、回放或远端连接等非用户输入直接导致的运行时失败。
  - `internal`：库内异常映射或未预期错误路径（底层实现细节）。
- `error.code`：client/Agent 应依据 category + code 做决策树，例如：
  - 识别“未找到操作”，而不是解析 message 文本。
  - 识别 worker 卡住、丢失、不可用、操作被取消。
  - 识别本地回放不受支持、回放致命错误、健康探测缺失。
- `error.details`：结构化诊断字段；不同 code 具有不同子集。它不是通用日志字符串，而应作为机器可读上下文。

```mermaid
flowchart TD
    Start["收到 envelope"] --> CheckOk{"ok 是否为 true"}
    CheckOk -->|是| SuccessData["读取 result_kind、data、artifacts、meta、projections"]
    CheckOk -->|否| ReadError["读取 error.code、error.category、error.message、error.details"]
    ReadError --> Decision["按 category+code 决策"]
    Decision -->|validation| Validation["提示参数、catalog 或预算非法"]
    Decision -->|capability| Capability["降级或转远端能力"]
    Decision -->|runtime| Runtime["处理 daemon/worker/session/replay 故障"]
    Decision -->|internal| Internal["上报工具内部错误"]
```

**图示来源**
- [docs/public-contract.md:9-27](file://docs/public-contract.md#L9-L27)
- [docs/public-contract.md:29-102](file://docs/public-contract.md#L29-L102)
- [rdc_tool/core/contracts.py:83-120](file://rdc_tool/core/contracts.py#L83-L120)

**分节来源**
- [rdc_tool/core/contracts.py:83-120](file://rdc_tool/core/contracts.py#L83-L120)
- [docs/public-contract.md:9-27](file://docs/public-contract.md#L9-L27)
- [docs/public-contract.md:29-102](file://docs/public-contract.md#L29-L102)

## 架构总览

canonical 信封由两层构造流程产生：

1. 操作返回 `envelope.Success` 或 `envelope.Failure`。
2. `dispatch._normalize` 将其转换为 `core.contracts.canonical_success` 或 `canonical_error`。
3. 成功路径收集 `data` 中的路径/URL 并通过 `ArtifactPublisher` 发布为 `artifacts`。
4. 成功/失败完成后，dispatch 向 `meta.process_identity` 写入当前运行时进程身份。

```mermaid
sequenceDiagram
    participant Client as "Client"
    participant Dispatch as "dispatch.dispatch_operation"
    participant Outcome as "operation return"
    participant Contracts as "core.contracts"
    participant Publisher as "ArtifactPublisher"
    participant Identity as "process_identity"
    
    Client->>Dispatch: 调用 rd.* 操作
    Dispatch->>Outcome: 路由并执行
    Outcome-->>Dispatch: Success 或 Failure
    alt Success
        Dispatch->>Publisher: 发布 data 中的 artifact
        Publisher-->>Dispatch: artifacts 列表
        Dispatch->>Contracts: canonical_success(...)
    else Failure
        Dispatch->>Contracts: canonical_error(...)
    end
    Contracts-->>Dispatch: standard envelope
    Dispatch->>Identity: 写入 process_identity
    Dispatch-->>Client: envelope
```

**图示来源**
- [rdc_tool/runtime/dispatch.py:1-152](file://rdc_tool/runtime/dispatch.py#L1-L152)
- [rdc_tool/core/contracts.py:83-120](file://rdc_tool/core/contracts.py#L83-L120)
- [rdc_tool/core/contracts.py:12-82](file://rdc_tool/core/contracts.py#L12-L82)
- [rdc_tool/core/contracts.py:120-231](file://rdc_tool/core/contracts.py#L120-L231)
- [rdc_tool/runtime/envelope.py:1-60](file://rdc_tool/runtime/envelope.py#L1-L60)

## 详细组件分析

### 进程身份：`(pid, start_generation)`
- `process_identity` 出现在 `meta` 中。
- 真实 daemon 子进程报告自身的 `pid` 与 OS 级别的 `start_generation`。
- 父进程归属缺失、创建时间不可读或平台不支持时，会返回 `status: unavailable` 与原因，而不输出零值身份。
- 每个实验阶段都要比较 **完整的** daemon 与 worker 身份对；PID 复用或 worker 重建都意味着新进程，不能仅凭 capture/context/replay ID 断言连续性。
- 该身份是“进程来源证明”，不证明原生计算、回放恢复或设备呈现正确。

```mermaid
flowchart TD
    Query["查询 metadata.meta.process_identity"] --> Valid{"pid 与 start_generation 可用？"}
    Valid -->|是| Compare["与缓存的身份比较"]
    Valid -->|否| Unavailable["标记 status=unavailable"]
    Compare --> Stable{"完全相同？"}
    Stable -->|是| Continue["视为同一进程实例"]
    Stable -->|否| Restart["视为 PID 复用或重建，需重新验证"]
```

**图示来源**
- [docs/public-contract.md:29-52](file://docs/public-contract.md#L29-L52)
- [rdc_tool/runtime/dispatch.py:76-120](file://rdc_tool/runtime/dispatch.py#L76-L120)

**分节来源**
- [docs/public-contract.md:29-52](file://docs/public-contract.md#L29-L52)
- [rdc_tool/runtime/dispatch.py:76-120](file://rdc_tool/runtime/dispatch.py#L76-L120)

### 进度流与 NDJSON 帧

CLI 通过 `--progress-stream` 把 stderr 上的 NDJSON 帧与 stdout 上的最终 envelope 分离：stdout 仍然只输出一个 canonical envelope。

| `kind` | 必需字段 | 语义 |
|---|---|---|
| `heartbeat` | `request_id`、`ts_ms`、`state` | daemon 每约 2 秒发送一次；`queued` 表示排队，`running` 表示开始运行。 |
| `progress` | `request_id`、`trace_id`、`operation`、`stage`、`message`、`progress_pct`、`details`、`ts_ms` | 操作进度、阶段与原始详情。 |
| `native_call` | `request_id`、`trace_id`、`name`、`phase`、`ts_ms` | 原生调用进入或退出；同名调用最多每秒进一帧，慢于阈值的调用才发 exit。 |

这些帧构成“有进展的证据”。只要不断出现 heartbeat、progress 或 native_call，no-progress 预算不会判定 worker 卡住。

```mermaid
flowchart TD
    Start["调度 worker 请求"] --> IdleCheck["无帧等待超时无进展预算"]
    IdleCheck --> Heartbeat["接收 heartbeat/frame"]
    Heartbeat --> ExtendDeadline["延长截止点"]
    ExtendDeadline --> IdleCheck
    IdleCheck --> Stuck{"仍未收到帧？"}
    Stuck --> Dump["worker 线程栈转储"]
    Dump --> Kill["daemon 终止 worker 进程树"]
```

**图示来源**
- [rdc_tool/progress.py:1-145](file://rdc_tool/progress.py#L1-L145)
- [rdc_tool/timeout_policy.py:1-95](file://rdc_tool/timeout_policy.py#L1-L95)
- [docs/public-contract.md:70-102](file://docs/public-contract.md#L70-L102)

**分节来源**
- [rdc_tool/progress.py:1-145](file://rdc_tool/progress.py#L1-L145)
- [rdc_tool/timeout_policy.py:1-95](file://rdc_tool/timeout_policy.py#L1-L95)
- [docs/public-contract.md:70-102](file://docs/public-contract.md#L70-L102)

### Request ID 与取消协议

- `--request-id R` 必须在 `[A-Za-z0-9._:-]` 范围内，长度为 1–128；省略时由 CLI 生成。
- 重复 request_id 会在排队或运行时返回 `request_id_conflict`。
- 取消命令 `rdc-tool daemon cancel --request-id R`：
  - 不会启动 daemon。
  - 不占用执行锁。
  - 返回 `result_kind=rdc_tool.daemon.cancel`。
  - 回执 `outcome` 可以是：
    - `cancelled`：排队中取消或在运行中收敛。
    - `completed`：取消前已结束。
    - `terminated`：worker 被终止，附带 `worker_exit{pid,start_generation,reason,exit_confirmed}`。
    - `not_found`：最近未找到该请求。
- 正在运行的操作被取消时：
  - 排队中表现为 `outcome: not_started`。
  - 运行中在下一个原生调用边界停止，`outcome: cancelled`。
  - 已完成的原生调用不回滚，但操作自身清理会执行。
  - 最终返回 `error.code=operation_cancelled`。

```mermaid
sequenceDiagram
    participant Client as "Client"
    participant Daemon as "Daemon"
    participant Worker as "Worker"
    
    Client->>Daemon: call(request_id=R, operation,...)
    Daemon->>Worker: 执行操作
    note over Daemon: 定期发送 heartbeat
    Client->>Daemon: daemon cancel --request-id R
    alt 排队中
        Daemon-->>Client: outcome=cancelled
    else 运行中
        Daemon->>Worker: 标记取消
        alt 正常收敛
            Worker-->>Daemon: completion
            Daemon-->>Client: outcome=cancelled
        else 卡住
            Daemon-->>Client: outcome=terminated
        end
    else 已完成
        Daemon-->>Client: outcome=completed
    end
```

**图示来源**
- [docs/public-contract.md:70-102](file://docs/public-contract.md#L70-L102)
- [rdc_tool/timeout_policy.py:1-95](file://rdc_tool/timeout_policy.py#L1-L95)

**分节来源**
- [docs/public-contract.md:70-102](file://docs/public-contract.md#L70-L102)
- [rdc_tool/timeout_policy.py:1-95](file://rdc_tool/timeout_policy.py#L1-L95)

### Worker 错误传播规则

| 场景 | 结果信封表现 | consumer 行为 |
|---|---|---|
| worker_stuck | `error.code=worker_stuck`，`reason=no_progress` 或 `cancel_unsettled` | 不应重试；检查 last_progress/native_call，确认是否需提高 no_progress 预算或优化长时间调用。 |
| worker_lost | `error.code=worker_lost` | worker 在回复前退出；隔离所属 session，必要时重开上下文。 |
| worker_request_failed | `error.code=worker_request_failed` | 检查 frame 有效性、stdin 错误或 worker 内部错误 reason。 |
| worker_unavailable | `error.code=worker_unavailable` | worker 无法启动或上一个 worker 退出无法确认，`outcome: not_started`；不认为操作执行。 |
| operation_cancelled | `error.code=operation_cancelled` | 根据 `outcome` 判断请求是未开始还是已取消。 |
| daemon_lost | daemon 已退出或连接关闭 | 结果为未知；details 含 `failure_stage`、`reason`、`outcome:"unknown"`、`daemon{pid,start_generation}`。 |
| daemon_unresponsive | 15 秒无任何帧或心跳 | 结果为未知；daemon 仍在但失联，同样不可重试操作请求。 |

以上三项（stuck、lost、request_failed）会记录 stack log 和上次进度信息，且从不自动重新提交请求。

**分节来源**
- [docs/public-contract.md:70-102](file://docs/public-contract.md#L70-L102)

### 本地回放回退与 Truth Matrix

#### local_replay_unsupported
当本主机运行库不能回放 capture 的图形 API 时，返回 `local_replay_unsupported`，并在 details 中包含 `capture_api`、`host_target`、`recovery_hint`。此时不创建本地回放。恢复方式是先 `rd.remote.connect`，再通过 `options.remote_id` 走远端回放。

#### Catalog mismatch 与 fingerprint
Agent 必须：
- 从同一安装获取 catalog。
- 按内容 fingerprint 校验 catalog。
- 在每个 turn 冻结该 catalog。
- 不按包版本号授权操作。
- 不在删除的名称上做别名转发。

#### Fingerprint 校验失败
如果实际安装内容与构建 catalog 的源定义不一致，则 fingerprint 不匹配。消费者不应绕过校验去尝试“模糊兼容”；应由构建系统修复安装一致性。

```mermaid
flowchart TD
    OpenReplay["rd.capture.open_replay"] --> CheckSupport{"本机支持 capture API？"}
    CheckSupport -->|是| UseLocal["使用本地回放"]
    CheckSupport -->|否| RemoteFallback["返回 local_replay_unsupported"]
    RemoteFallback --> ConnectRemote["rd.remote.connect + remote_id"]
    ConnectRemote --> UseRemote["通过远端回放"]
```

**图示来源**
- [docs/public-contract.md:103-158](file://docs/public-contract.md#L103-L158)

**分节来源**
- [docs/public-contract.md:29-52](file://docs/public-contract.md#L29-L52)
- [docs/public-contract.md:103-158](file://docs/public-contract.md#L103-L158)
- [docs/agent-integration.md:1-70](file://docs/agent-integration.md#L1-L70)
- [spec/tool_catalog.json:1-80](file://spec/tool_catalog.json#L1-L80)

### Projection 与 Truth Matrix 相关约束

- 当前仅支持 `projection.kind="tabular"`。
- 投影对象还包含 `include_tsv_text`，打开后会额外产出 `tsv_text`。
- tabular 结果包含 `format_version`、`columns`、`rows`、`row_count`，并可携带 `details_json_path`、`details_json_url`。
- 一些操作还提供 VFS entries、artifacts、event actions、resources 的行规范化投影。
- truth matrix 还包括“前置拒绝证明”：只有在没有尝试任何原生副作用且所有现场都可逐项核定时，才发放 `effects_attempted=false` 与 `context_preserved=true`。否则归类为 `runtime`，仅诊断字段保留。

```mermaid
classDiagram
    class Success {
        +dict data
        +dict meta
        +dict projections
        +bool ok
    }
    class Failure {
        +string message
        +string code
        +string category
        +dict details
        +bool ok
    }
    class TSVProjection {
        +string format_version
        +List columns
        +List rows
        +int row_count
        +string details_json_path
        +string details_json_url
        +string tsv_text
    }
    Success --> TSVProjection : "可选"
    Failure ..> TSVProjection : "不共享"
```

**图示来源**
- [rdc_tool/runtime/envelope.py:1-115](file://rdc_tool/runtime/envelope.py#L1-L115)
- [rdc_tool/runtime/envelope.py:115-271](file://rdc_tool/runtime/envelope.py#L115-L271)

**分节来源**
- [rdc_tool/runtime/envelope.py:1-115](file://rdc_tool/runtime/envelope.py#L1-L115)
- [rdc_tool/runtime/envelope.py:201-271](file://rdc_tool/runtime/envelope.py#L201-L271)
- [rdc_tool/core/contracts.py:200-231](file://rdc_tool/core/contracts.py#L200-L231)
- [docs/public-contract.md:9-27](file://docs/public-contract.md#L9-L27)

## 依赖关系分析

```mermaid
graph LR
    CoreContracts["core.contracts"] --> RuntimeEnvelope["runtime.envelope"]
    CoreContracts --> Dispatcher["runtime.dispatch"]
    RuntimeEnvelope --> Dispatcher
    Progress["progress"] --> Dispatcher
    TimeoutPolicy["timeout_policy"] --> Progress
    Catalog["spec/tool_catalog.json"] --> AgentIntegration["docs/agent-integration"]
    PublicContract["docs/public-contract"] --> Dispatcher
    PublicContract --> Progress
```

**图示来源**
- [rdc_tool/core/contracts.py:1-231](file://rdc_tool/core/contracts.py#L1-L231)
- [rdc_tool/runtime/envelope.py:1-271](file://rdc_tool/runtime/envelope.py#L1-L271)
- [rdc_tool/runtime/dispatch.py:1-152](file://rdc_tool/runtime/dispatch.py#L1-L152)
- [rdc_tool/progress.py:1-145](file://rdc_tool/progress.py#L1-L145)
- [rdc_tool/timeout_policy.py:1-95](file://rdc_tool/timeout_policy.py#L1-L95)
- [spec/tool_catalog.json:1-80](file://spec/tool_catalog.json#L1-L80)
- [docs/public-contract.md:1-223](file://docs/public-contract.md#L1-L223)
- [docs/agent-integration.md:1-70](file://docs/agent-integration.md#L1-L70)

**分节来源**
- [rdc_tool/runtime/dispatch.py:1-152](file://rdc_tool/runtime/dispatch.py#L1-L152)
- [specs/tool_catalog.json:1-80](file://spec/tool_catalog.json#L1-L80)

## 性能与超时考量

### No-progress budget
每个 catalog 条目都公开相同的执行预算规则：

| 名称 | 值 |
|---|---|
| `rule` | `no_progress` |
| `default_no_progress_ms` | 300,000 |
| `min_no_progress_ms` | 30,000 |
| `max_no_progress_ms` | 3,600,000 |

client 可通过 `--no-progress-ms N` 选择请求级预算，但必须在上述范围内。

### 层级超时顺序
在同一个 no-progress 预算内，daemon 的处理顺序是：

1. 协作截止：远端连接、设备传输等结构化错误先结束。
2. worker 线程栈转储：在 watchdog 前预留短 margin。
3. daemon 终止 worker 进程树。
4. daemon 控制方法保持短限期，不参与操作执行。

```mermaid
flowchart TD
    A["请求开始"] --> B["启动协作截止时间 = budget - 2×margin"]
    B --> C["启动 worker 堆转储时间 = budget - margin"]
    C --> D["启动 daemon watchdog = budget"]
    D --> E{"到达截止时间？"}
    E -->|是| F["终止 worker 进程树"]
    E -->|否| G["继续执行"]
```

**图示来源**
- [rdc_tool/timeout_policy.py:1-95](file://rdc_tool/timeout_policy.py#L1-L95)

**分节来源**
- [rdc_tool/timeout_policy.py:1-95](file://rdc_tool/timeout_policy.py#L1-L95)
- [docs/public-contract.md:70-102](file://docs/public-contract.md#L70-L102)

## 故障排查指南

### 1. 收到未知 `result_kind`
- 检查当前 `rdc-tool tools list --full --json` 与 frozen catalog fingerprint。
- 确认 client 未硬编码“已知操作集合的数量”。
- 如果是删除的操作名，参考工具接口历史处置记录，不要假设仍有 alias。

**分节来源**
- [docs/public-contract.md:34-45](file://docs/public-contract.md#L34-L45)
- [docs/agent-integration.md:1-70](file://docs/agent-integration.md#L1-L70)

### 2. `error.category=validation`
常见问题：
- `no_progress_ms` 不在 `min_no_progress_ms`~`max_no_progress_ms`。
- 未知操作或未知参数在执行前被拒绝。
- catalog fingerprint 与实际不符。
- 请求参数违反前置条件。

排查要点：
- 打印 `NoProgressBudgetError.details.execution_budget`。
- 核对 `schema_version`、`tool_version` 与 catalog fingerprint。
- 不要通过解析 message 判断合法性，应读 `code`。

**分节来源**
- [rdc_tool/timeout_policy.py:53-95](file://rdc_tool/timeout_policy.py#L53-L95)
- [docs/public-contract.md:34-45](file://docs/public-contract.md#L34-L45)

### 3. `error.code=local_replay_unsupported`
排查要点：
- 检查 capture 原生 API 与当前主机目标。
- 不要静默忽略，也不能假定 replay controller 已可用。
- 按 `recovery_hint` 改用 `rd.remote.connect` + `remote_id`。

**分节来源**
- [docs/public-contract.md:103-158](file://docs/public-contract.md#L103-L158)

### 4. worker 卡住或失去响应
现象：
- `worker_stuck`：无进展或取消后 10 秒未收敛。
- `worker_lost`：worker 提前退出。
- `daemon_unresponsive`：15 秒无心跳或帧。

排查要点：
- 查看 `last_progress.stage/native_call/at_ms` 与 `no_progress_ms`。
- 检查 `stack_log.path` 与 `stack_log.tail`。
- 若确实需要更长时间完成一个原生调用，增大单个请求的 no-progress 预算，而不是降低监控阈值。

**分节来源**
- [docs/public-contract.md:70-102](file://docs/public-contract.md#L70-L102)
- [rdc_tool/timeout_policy.py:1-95](file://rdc_tool/timeout_policy.py#L1-L95)

### 5. process_identity 不稳定
现象：
- PID 看起来没变，但 `start_generation` 变化。
- 平台限制导致 `status=unavailable`。

处理：
- 把 `(pid, start_generation)` 作为相等性判据。
- 不再使用时关闭或 clear context，并验证 worker/daemon 实际退出。
- 不把 identity 当作 replay correctness 证明。

**分节来源**
- [docs/public-contract.md:29-52](file://docs/public-contract.md#L29-L52)

## 兼容性变更策略

### Breaking Change
- 修改 `schema_version` 的实际语义或版本号。
- 删除或重命名字面信封字段，如 `ok`、`data`、`error`、`meta`、`projections`、`result_kind`、`schema_version`、`tool_version`、`artifacts`。
- 改变现有 `error.category`、`error.code`、`error.message` 的语义或枚举范围。
- 改变 tabular projection 的强制列名或行结构。
- 改变 process_identity 的主键语义。
- 改变 no-progress budget 默认值或 catalog 公开范围的行为语义。
- 删除 catalog 中已有的操作且不做向后兼容处理。
- 更改 preview 不受支持的平台行为。

### 兼容扩展
- 在 `meta`、`data`、`error.details`、`error.details` 中新增可选字段。
- 新增 artifact 字段或新的 artifact type。
- 新增 non-breaking `result_kind`，例如新的 daemon control result kind。
- 增加 catalog 操作。
- 改进 diagnostic details，前提是现有 fields 保持稳定。
- 改善 `tool_version` 的值但不改变其用途。

消费者应避免假设：
- 所有 `meta` 字段始终存在。
- `error.details` 中总是有某个诊断子字段。
- `artifacts` 不为空即代表导出成功。
- `projections` 总包含 `tsv_text`。
- `process_identity.start_generation` 在所有平台都有可用值。

**分节来源**
- [rdc_tool/core/contracts.py:83-120](file://rdc_tool/core/contracts.py#L83-L120)
- [rdc_tool/runtime/envelope.py:1-115](file://rdc_tool/runtime/envelope.py#L1-L115)
- [docs/public-contract.md:9-52](file://docs/public-contract.md#L9-L52)
- [docs/agent-integration.md:1-70](file://docs/agent-integration.md#L1-L70)

## 附录：JSON 与 NDJSON 示例

### 1. 成功 envelopes

这是一个成功的 `rd.capture.open_replay` 抽象结构（不含具体二进制值）：

```json
{
  "schema_version": "3.0.0",
  "tool_version": "<工具版本>",
  "result_kind": "rd.capture.open_replay",
  "ok": true,
  "data": {
    "session_id": "<会话标识>",
    "replay_id": "<回放标识>"
  },
  "artifacts": [],
  "error": null,
  "meta": {
    "trace_id": "<trace_id>",
    "transport": "core",
    "duration_ms": <整数>,
    "process_identity": {
      "pid": <整数>,
      "start_generation": "<平台诞生标识>"
    }
  },
  "projections": {}
}
```

**分段来源**
- [rdc_tool/core/contracts.py:83-120](file://rdc_tool/core/contracts.py#L83-L120)
- [rdc_tool/runtime/dispatch.py:76-120](file://rdc_tool/runtime/dispatch.py#L76-L120)

### 2. 错误 envelopes

这是一个 worker 卡住的错误信封示例结构：

```json
{
  "schema_version": "3.0.0",
  "tool_version": "<工具版本>",
  "result_kind": "rd.capture.open_replay",
  "ok": false,
  "data": {},
  "artifacts": [],
  "error": {
    "code": "worker_stuck",
    "category": "runtime",
    "message": "<人类可读消息>",
    "details": {
      "failure_stage": "<故障阶段>",
      "reason": "no_progress",
      "outcome": "unknown",
      "worker": {
        "pid": <整数>,
        "start_generation": "<进程出生标识>"
      },
      "worker_exit_confirmed": <布尔值>,
      "replay_requires_restart": <布尔值>,
      "stack_log": {
        "path": "<有界工作区日志路径>",
        "tail": "<堆栈转储片段>"
      },
      "trace_id": "<trace_id>",
      "request_id": "<请求标识>",
      "last_progress": {
        "stage": "<最后阶段>",
        "native_call": "<最后原生调用或 null>",
        "at_ms": <毫秒时间戳>
      },
      "no_progress_ms": <整数字节流限>
    }
  },
  "meta": {
    "trace_id": "<trace_id>",
    "transport": "core",
    "duration_ms": <整数>
  },
  "projections": {}
}
```

**分段来源**
- [docs/public-contract.md:70-102](file://docs/public-contract.md#L70-L102)

### 3. 成功 tabular projection 示例

```json
{
  "schema_version": "3.0.0",
  "tool_version": "<工具版本>",
  "result_kind": "rd.vfs.ls",
  "ok": true,
  "data": {
    "entries": [...]
  },
  "artifacts": [],
  "error": null,
  "meta": {
    "trace_id": "<trace_id>",
    "transport": "core",
    "duration_ms": <整数>
  },
  "projections": {
    "tabular": {
      "format_version": "1.0.0",
      "columns": ["name", "path", "kind", "title", "summary", "requires_session", "exists"],
      "rows": [["example_entry","/draws/0","draw","...","...","false","true"]],
      "row_count": 1,
      "details_json_path": "",
      "details_json_url": ""
    }
  }
}
```

**分段来源**
- [rdc_tool/runtime/envelope.py:60-115](file://rdc_tool/runtime/envelope.py#L60-L115)
- [rdc_tool/runtime/envelope.py:115-200](file://rdc_tool/runtime/envelope.py#L115-L200)
- [rdc_tool/core/contracts.py:200-231](file://rdc_tool/core/contracts.py#L200-L231)

### 4. NDJSON 进度流示例

```text
{"kind":"heartbeat","request_id":"req-1","ts_ms":<时间戳>,"state":"queued"}
{"kind":"heartbeat","request_id":"req-1","ts_ms":<时间戳>,"state":"running"}
{"kind":"progress","request_id":"req-1","trace_id":"trace-1","operation":"rd.capture.open_replay","stage":"opening_replay","message":"Opening capture","progress_pct":10,"details":{},"ts_ms":<时间戳>}
{"kind":"native_call","request_id":"req-1","trace_id":"trace-1","name":"GetCapabilities","phase":"enter","ts_ms":<时间戳>}
{"kind":"native_call","request_id":"req-1","trace_id":"trace-1","name":"GetCapabilities","phase":"exit","ts_ms":<时间戳>}
{"kind":"progress","request_id":"req-1","trace_id":"trace-1","operation":"rd.capture.open_replay","stage":"ready","message":"Replay open completed","progress_pct":100,"details":{},"ts_ms":<时间戳>}
```

```mermaid
flowchart LR
    H1["heartbeat"] --> H2["heartbeat"]
    H2 --> P1["progress"]
    P1 --> NC1["native_call enter"]
    NC1 --> NC2["native_call exit"]
    NC2 --> P2["progress completed"]
```

**图示来源**
- [docs/public-contract.md:70-102](file://docs/public-contract.md#L70-L102)
- [rdc_tool/progress.py:1-145](file://rdc_tool/progress.py#L1-L145)