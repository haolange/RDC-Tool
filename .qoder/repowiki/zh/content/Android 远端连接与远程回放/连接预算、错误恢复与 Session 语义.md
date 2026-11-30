# 连接预算、错误恢复与 Session 语义

<cite>
**本文引用的文件**
- [timeout_policy.py](file://rdc_tool/timeout_policy.py)
- [remote_bootstrap.py](file://rdc_tool/remote_bootstrap.py)
- [remote_target.py](file://rdc_tool/runtime/remote_target.py)
- [operations/remote.py](file://rdc_tool/runtime/operations/remote.py)
- [remote_session.py](file://rdc_tool/runtime/remote_session.py)
- [live_state.py](file://rdc_tool/runtime/live_state.py)
- [session_manager.py](file://rdc_tool/core/session_manager.py)
- [test_local_replay_support.py](file://tests/test_local_replay_support.py)
</cite>

## 目录
1. [引言](#引言)
2. [项目结构与职责边界](#项目结构与职责边界)
3. [核心组件](#核心组件)
4. [架构总览](#架构总览)
5. [详细组件分析](#详细组件分析)
6. [依赖关系分析](#依赖关系分析)
7. [性能与稳定性考虑](#性能与稳定性考虑)
8. [故障诊断与恢复指南](#故障诊断与恢复指南)
9. [结论](#结论)

## 引言
本文说明 Android 远端连接的预算模型、重试与回退策略、结构化失败语义，以及远程句柄与会话的生命周期。重点是区分三类不同问题：
- 本地回放能力不足；
- 远端连接建立过程中 ADB、端口转发或抽象 socket 检查失败；
- 已建立的 remote replay session 在运行中失效。

这些区别决定了 UI、Agent 和上层 replay session 应该给出可操作的提示还是直接终止，不能因为设备有图像输出就认为会话健康，也不能因为远端连接失败而错误地宣称本地回放不可用。

## 项目结构与职责边界
当前实现把远端连接逻辑分成了四层：
- 调度层 `operations/remote`：暴露 `rd.remote.connect`、`disconnect`、`ping` 等操作，负责参数校验、错误包装、持久化 `remote_id`。
- 连接层 `runtime/remote_target`：统一执行安卓远端引导、服务端连接校验、Ping 和远端信息采集；对外抛出结构化异常。
- 生命周期层 `runtime/remote_session`：管理远端句柄的上下文作用域、会话租赁、快照与清理。
- 状态存储层 `runtime/live_state`：保存内存中的句柄、会话与上下文快照。

```mermaid
flowchart TD
    Caller["调用方<br/>CLI、Agent 或上层工具"] --> RemoteOps["远端操作调度<br/>operations/remote"]
    RemoteOps --> RTTarget["远端目标连接<br/>remote_target"]
    RTTarget --> RBBootstrap["Android 引导程序<br/>remote_bootstrap"]
    RTTarget --> RDRenderDoc["RenderDoc 运行时<br/>CheckRemoteServerConnection / CreateRemoteServerConnection"]
    RemoteOps --> LiveState["运行时状态<br/>live_state.RemoteHandle"]
    RemoteOps --> RSession["会话生命周期<br/>remote_session"]
    RSession --> SM["会话管理<br/>core/session_manager"]
    RSession --> ContextSnapshots["上下文快照<br/>remote_records + context_snapshot"]
```

**图示来源**
- [operations/remote.py:20-200](file://rdc_tool/runtime/operations/remote.py#L20-L200)
- [remote_target.py:60-180](file://rdc_tool/runtime/remote_target.py#L60-L180)
- [remote_bootstrap.py:21-160](file://rdc_tool/remote_bootstrap.py#L21-L160)
- [live_state.py:69-160](file://rdc_tool/runtime/live_state.py#L69-L160)

**章节来源**
- [operations/remote.py:20-200](file://rdc_tool/runtime/operations/remote.py#L20-L200)
- [remote_target.py:60-180](file://rdc_tool/runtime/remote_target.py#L60-L180)
- [remote_bootstrap.py:21-160](file://rdc_tool/remote_bootstrap.py#L21-L160)
- [live_state.py:69-160](file://rdc_tool/runtime/live_state.py#L69-L160)

## 核心组件

### Connection Budget：连接预算及其目的
系统存在两种 budget，但它们服务于不同层面：

| Budget | 范围 | 行为 | 用途 |
|---|---|---|---|
| `no_progress execution budget` | 整个请求级执行 | 超过窗口仍无进度则触发 cooperative 超时、线程栈转储并最终终止 worker | 防止 UI 线程或 daemon worker 被无限阻塞 |
| 连接预算 `_connection_budget` | 一次远端引导与远端握手尝试 | 每次成功进度事件向前推进窗口；超时抛出结构化错误；取消信号与请求 cancel 绑定 | 约束 ADB、端口转发、抽象 socket 检查及 renderdoccmd 初始化等步骤，而不限制成功操作本身的总时长 |

关键区别如下：
1. `no_progress_ms` 是用户可配置、catalog 上报的统一执行预算上限；它不是固定截止时间，而是“无进展允许运行的时间”。
2. 连接预算来自 cooperative no-progress 窗口，并在安卓引导、等待远端端点、创建连接、Ping 等环节消费。
3. 连接成功后，replay session 的正常读取、渲染和导出不再受连接预算限制。
4. 连接阶段的进度流必须持续更新。如果 ADB 安装 APK、推送配置、转发端口、启动 activity 和检查 abstract socket 都缓慢但有序前进，连接不应被视为卡死。

**章节来源**
- [timeout_policy.py:1-95](file://rdc_tool/timeout_policy.py#L1-L95)
- [remote_bootstrap.py:64-120](file://rdc_tool/remote_bootstrap.py#L64-L120)
- [remote_target.py:80-140](file://rdc_tool/runtime/remote_target.py#L80-L140)

### Retry 与回退策略
当前实现并非对所有失败都指数退避，而是按阶段划分处理原则：

| 阶段 | 典型失败 | 建议策略 | 原因 |
|---|---|---|---|
| ADB 工具不可用 | `android_apk_missing`、`adb_unavailable` | 立即停止，返回修复提示 | 继续重试不会凭空产生工具或设备 |
| 包缺失或版本不匹配 | `remote_version_mismatch`、安装包签名不一致 | 自动修复后重新验证，而不是循环重试同一步骤 | 需要变更设备状态，应重走引导流程 |
| 远端端点暂时忙 | `busy` 或包含 busy/incompatible/versionmismatch 的状态 | 短时间轮询 `CheckRemoteServerConnection`，直到 deadline 或终端错误 | 这是预期中的资源竞争或启动缓冲 |
| 端口冲突或地址不可用 | `remote_connect_timeout`、TCP 连接失败 | 短延迟重试直至连接预算耗尽，避免快速忙循环 | 属于瞬时网络或引导竞争条件 |
| Ping 失败 | RenderDoc server 已创建但心跳失败 | 先清理远端连接句柄，再视为连接失败并允许外层决定重建 | 表示远端进程可能已进入不稳定状态 |
| 会话已关闭或渲染服务崩溃 | `ReplaySupport` 检测失败、控制器无法打开 capture | 由上层 session recovery 判断是否重启会话或回退到只读观察模式 | 不属于 bootstrap 连接问题 |

注意：代码中没有通用的“三次指数退避”重试器。重试更多通过：
- 等待端点时的循环 + 固定小间隔 sleep；
- 版本不匹配时的修复路径；
- 外层调用方对整体连接失败的重试决策。

因此，上层不能简单地对所有连接异常做相同退避：应先解析错误 code、stage、cleanup_errors 与 device_serial 信息。

**章节来源**
- [remote_target.py:40-140](file://rdc_tool/runtime/remote_target.py#L40-L140)
- [remote_bootstrap.py:64-120](file://rdc_tool/remote_bootstrap.py#L64-L120)

### Structured Failure 与 Recovery Hint
远端连接失败应尽量映射为结构化错误。现有实现已经使用：
- `code`：例如 `remote_connect_failed`、`remote_busy`、`remote_version_mismatch`、`android_apk_missing`、`android_helper_state_unknown`、`remote_handle_context_mismatch`、`local_replay_unsupported`。
- `category`：通常包括 `validation`、`capability`、`runtime`。
- `details`：包含 transport、host、port、requested_host、requested_port、stage、device_serial、cleanup_errors、endpoint、classification、fix_hint。
- `recoverable / nonrecoverable`：源码并未定义统一的这两个字段，所以推荐在上层以 error code 表的形式解释语义，而不是假定字段始终存在。

可参考的分类表：

| 错误类别 | 典型 code | 恢复性 | 建议 |
|---|---|---|---|
| 客户端配置错误 | `android_remote_host_invalid`、`remote_transport_unsupported`、`invalid_no_progress_ms` | 不可恢复 | 拒绝并重试修正参数 |
| 本地环境能力不足 | `local_replay_unsupported` | 不可用于本地 | 切换到远程目标或支持该平台的主机 |
| 安卓引导失败 | `android_apk_missing`、`android_package_probe_failed` | 半可恢复 | 提示重装辅助包或使用 repair 流程 |
| 远端端点暂时忙 | `remote_busy` | 可恢复 | 短暂等待后重新尝试连接 |
| 远端版本不兼容 | `remote_version_mismatch` | 半可恢复 | 自动修复后重新引导 |
| 远端连接彻底失败 | `remote_connect_timeout` | 可恢复但需谨慎 | 允许有限次重试，避免快速循环 |
| 远程句柄复用失败 | `remote_handle_context_mismatch` | 不可跨上下文复用 | 重新建立远端连接并获取新 `remote_id` |
| 会话内错误 | `no_remote_server` | 由上层会话恢复策略决定 | 检查是否需重启 session |

**章节来源**
- [operations/remote.py:20-200](file://rdc_tool/runtime/operations/remote.py#L20-L200)
- [remote_target.py:40-140](file://rdc_tool/runtime/remote_target.py#L40-L140)
- [remote_session.py:30-80](file://rdc_tool/runtime/remote_session.py#L30-L80)
- [session_manager.py:410-450](file://rdc_tool/core/session_manager.py#L410-L450)

### local_replay_unsupported 与非网络错误的明确区别
`local_replay_unsupported` 表示当前主机上的 RenderDoc 捕获对象不支持本地回放，例如某个图形 API 只能在远程设备或特定 host target 上回放。这属于“能力错误”，而不是网络抖动或 ADB 连接失败。

测试断言明确要求：
- 错误 code 应为 `local_replay_unsupported`；
- category 应为 `capability`；
- details 中包含 `capture_api`、`host_target`；
- recovery_hint 应指引用户改用 `rd.remote.connect`；
- 在本地回放不可用时不应打开实际 replay。

因此，UI 或 Agent 层不能把 Android 远端连接失败包装成 `local_replay_unsupported`；否则会误导用户以为“本机器绝对无法回放”，从而跳过有效的远端诊断步骤。相反，只有当本地播放能力检测返回不支持时，才应使用该错误。

**章节来源**
- [session_manager.py:420-450](file://rdc_tool/core/session_manager.py#L420-L450)
- [test_local_replay_support.py:1-66](file://tests/test_local_replay_support.py#L1-L66)

## 架构总览
远端连接的完整数据流从调用者进入 `operations/remote.dispatch("connect", ...)`，然后进入 `remote_target._connect_remote_endpoint`，再经过引导、校验、创建连接与采集远端信息。最终结果被转换为 `live_state.RemoteHandle`，并由 `remote_session` 写入上下文快照。

```mermaid
sequenceDiagram
    participant Caller as "调用方"
    participant RemoteOps as "operations/remote"
    participant RT as "remote_target"
    participant RB as "remote_bootstrap"
    participant RD as "RenderDoc 远端接口"
    participant State as "live_state + remote_session"

    Caller->>RemoteOps: "rd.remote.connect(host, port, transport, options)"
    RemoteOps->>RT: "_connect_remote_endpoint"
    RT->>RB: "bootstrap_android_remote / describe_android_remote"
    RB-->>RT: "AndroidBootstrapResult"
    RT->>RD: "CheckRemoteServerConnection"
    RD-->>RT: "status"
    alt 版本不匹配且可修复
        RT->>RB: "repair_incompatible_android_helper"
        RT->>RB: "_prepare_android_service"
        RT->>RD: "CheckRemoteServerConnection(再次)"
    end
    RT->>RD: "CreateRemoteServerConnection"
    RD-->>RT: "remote server"
    RT->>RD: "Ping()"
    RD-->>RT: "ping status"
    RT-->>RemoteOps: "(bootstrap, remote, server_info)"
    RemoteOps->>State: "创建 RemoteHandle 并写快照"
    RemoteOps-->>Caller: "remote_id, server_info"
```

**图示来源**
- [operations/remote.py:20-200](file://rdc_tool/runtime/operations/remote.py#L20-L200)
- [remote_target.py:80-180](file://rdc_tool/runtime/remote_target.py#L80-L180)
- [remote_bootstrap.py:21-120](file://rdc_tool/remote_bootstrap.py#L21-L120)

## 详细组件分析

### Connection Budget 含义与使用位置
连接预算的核心类型是 `ConnectionBudget`，维护一个单调时钟驱动的 deadline 和一个 cancellation event。其语义是：
- 构造函数接收 window（毫秒），将 deadline 设置到当前时间加 window。
- `progressed()` 把 deadline 推到“现在 + window”。
- `remaining(maximum)` 若已取消则抛出结构化的 `remote_connect_cancelled`；若 deadline 过期则抛出 `remote_connect_timeout`；否则返回剩余秒数，并限制最大返回值。
- 每个 subprocess 调用都会根据 budget.remaining() 计算 timeout，避免子进程永远挂起。
- `_request_budget()` 根据当前请求的 cooperative no-progress 窗口创建预算，并与请求 cancel 绑定。

这保证了远端引导即使涉及长时间外部流程，也不会静默锁住 worker：只要每一步都有进度，deadline 就会被续期；一旦所有步骤都沉默，就会回到 cooperative no-progress 语义。

```mermaid
flowchart TD
    Start["开始远端连接"] --> NewBudget["_request_budget()<br/>cooperative_no_progress_s"]
    NewBudget --> Step["执行引导步骤"]
    Step --> Progressed{"是否有进度"}
    Progressed -->|是| Renew["budget.progressed()"]
    Renew --> NextStep["下一个步骤"]
    Progressed -->|否| Remaining["budget.remaining()"]
    Remaining --> Timeout{"是否超时或已取消"}
    Timeout -->|是| Raise["抛出 structured error"]
    Timeout -->|否| NextStep
    NextStep --> End["完成或失败"]
```

**图示来源**
- [remote_bootstrap.py:64-120](file://rdc_tool/remote_bootstrap.py#L64-L120)
- [timeout_policy.py:58-95](file://rdc_tool/timeout_policy.py#L58-L95)

**章节来源**
- [remote_bootstrap.py:64-120](file://rdc_tool/remote_bootstrap.py#L64-L120)
- [timeout_policy.py:1-95](file://rdc_tool/timeout_policy.py#L1-L95)

### Retry、回退与 Progress 更新
连接阶段有多个可以观察到进度的子任务，例如：
- ADB 查询设备；
- 安装或确认 APK；
- 推送配置文件；
- 建立端口转发；
- 启动活动或远端 service；
- 检查 abstract socket；
- CheckRemoteServerConnection；
- CreateRemoteServerConnection；
- Ping。

代码中显式更新的进度包括 bootstrap 启动、等待 endpoint、verifying、 repaired verification 以及最终 context_synced。

建议在 retry 期间这样更新进度：
1. 首次尝试记录初始 stage，如 `"stage": "checking"`。
2. 每个子阶段完成后更新 progress_pct，例如 0.05 到 0.35 代表引导和检查。
3. 每次重试前记录一条带重试计数的进度，不要重复发布同一进度。
4. heartbeat 应保持独立于连接预算：heartbeat 反映控制通道活跃，而 progress 反映工作进展。
5. 成功建立连接后才推进到更高百分比，例如 context_synced 设置为 1.0。
6. 若出现 `cleanup_errors`，必须附加到结构化错误详情中，便于诊断远端残留句柄或临时端口未释放。

**章节来源**
- [remote_target.py:80-140](file://rdc_tool/runtime/remote_target.py#L80-L140)
- [remote_target.py:140-195](file://rdc_tool/runtime/remote_target.py#L140-L195)
- [operations/remote.py:20-200](file://rdc_tool/runtime/operations/remote.py#L20-L200)

### Local Replay 与 Remote Session 语义
`local_replay_unsupported` 仅适用于本地回放能力检测。一旦检测到不支持，代码阻止打开 capture controller，也不创建 headless output，同时给出恢复提示。这与远程连接阶段错误是完全不同的问题域。

当使用远端时，典型顺序是：
1. `rd.remote.connect` 获得 `remote_id`。
2. 通过 `RemoteHandle.reuse_policy="must_reconnect"` 表明该句柄通常不应被长期复用。
3. 会话创建时可能通过 `remote_session._register_remote_session_lease` 记录 lease，并将上下文快照改为 `state=session_owned`。
4. 会话结束时由 `_release_remote_session_lease` 移除 active_session_ids。
5. 当 `remote_consumed_payload` 存在时，对应 `remote_id` 被视为已消耗，后续操作应拒绝重用。

#### Remote Handle 与 Remote Session 的关系图

```mermaid
classDiagram
    class RuntimeState {
        +remotes
        +session_owned_remotes
        +consumed_remotes
    }
    class RemoteHandle {
        +string remote_id
        +string host
        +int port
        +bool connected
        +string origin_context_id
        +string context_locality
        +string reuse_policy
        +string transport
        +string leased_session_id
        +list~string~ leased_session_ids
        +dict detail
    }
    class ConsumedRemoteHandle {
        +string remote_id
        +string endpoint
        +string consumed_by_session_id
        +datetime consumed_at_ms
    }
    class ContextSnapshot {
        +string backend
        +dict remote
        +string state
    }

    RuntimeState --> RemoteHandle : "持有"
    RuntimeState --> ConsumedRemoteHandle : "标记消耗"
    RemoteHandle <.. ContextSnapshot : "序列化到 remote"
```

**图示来源**
- [live_state.py:69-160](file://rdc_tool/runtime/live_state.py#L69-L160)
- [remote_session.py:90-170](file://rdc_tool/runtime/remote_session.py#L90-L170)

**章节来源**
- [session_manager.py:410-450](file://rdc_tool/core/session_manager.py#L410-L450)
- [remote_session.py:90-170](file://rdc_tool/runtime/remote_session.py#L90-L170)
- [live_state.py:69-160](file://rdc_tool/runtime/live_state.py#L69-L160)

### remote_id 创建、复用与 handle_consumed
- `remote_id` 在 connect 成功后创建。
- 成功连接后，handle 放入 `live_state.runtime.remotes`。
- 会话租借后，handle 也加入 `session_owned_remotes`；上下文快照中的 `remote.state` 变为 `session_owned`。
- 当会话释放后，active session ids 更新，若还有其它会话拥有该句柄则保持 `session_owned`，否则回退到 `live_handle`。
- 销毁上下文时会调用 `clear_context`，并清理唯一 remote id 集合。
- 删除 remote handle 前必须没有活跃会话，否则返回 `remote_handle_in_use`。
- `_set_context_remote_live` 会记录 endpoint 和其他基本信息；当 snapshot 中的 `remote.state` 不为 `live_handle` 或 `remote_id` 不匹配时，不会重置远程上下文状态。

关于“连接断开后是否允许静默重建”：
- `reuse_policy` 当前硬编码为 `must_reconnect`。
- 这表明底层语义更倾向重新连接，而不是隐式复用旧句柄。
- 对于普通连接失败，可在外层做有限次重试。
- 一旦 `ConsumedRemoteHandle` 存在、session owned 的句柄已被释放并清理，或上下文切换导致作用域不匹配，都应重新发起连接并获得新的 `remote_id`。

**章节来源**
- [operations/remote.py:20-200](file://rdc_tool/runtime/operations/remote.py#L20-L200)
- [remote_session.py:90-170](file://rdc_tool/runtime/remote_session.py#L90-L170)
- [live_state.py:69-160](file://rdc_tool/runtime/live_state.py#L69-L160)

### 设备呈现不等于 Replay 健康
远端设备可能有图像输出，也可能有 `observe/final output`，但这不等于远端 replay runtime 健康。健康判断应结合以下证据：
1. `CheckRemoteServerConnection` 返回 ok。
2. `CreateRemoteServerConnection` 成功。
3. `Ping` 成功。
4. `OpenCapture` / `_open_remote_capture` 成功。
5. Headless output 创建成功。
6. observe、frame events、final output 持续到达。
7. health probe 或其他观测接口回报正常。

如果仅有图像输出但没有 event graph、observe 数据或 health probe 返回异常，UI 不应显示为完全健康，而应采用降级视图，例如：
- 只读回放；
- 隐藏调试功能；
- 标注“远端部分可用”；
- 记录详细的 observation 失败。

此外，远端设备 PNG 导出还应区分导出失败和回放质量差：前者是错误，后者是观测结果。

```mermaid
flowchart TD
    Start["发现远端设备或远程端点"] --> ProbeConnect["CheckRemoteServerConnection + CreateRemoteServerConnection"]
    ProbeConnect --> HealthPing["Ping + OpenCapture + Output"]
    HealthPing --> Observe["observe / final output / health probe"]
    Observe --> Valid{"全部健康？"}
    Valid -->|是| Full["启用完整回放能力"]
    Valid -->|否| Partial["降级到只读或部分功能"]
    Partial --> Export["PNG 导出作为证据留存"]
    Full --> Export
```

[此图为概念流程，不直接映射单一源文件，因此不附“图示来源”]

**章节来源**
- [remote_target.py:80-180](file://rdc_tool/runtime/remote_target.py#L80-L180)
- [session_manager.py:410-470](file://rdc_tool/core/session_manager.py#L410-L470)

## 依赖关系分析

```mermaid
graph TB
    A["operations/remote"] --> B["remote_target"]
    A --> C["remote_session"]
    A --> D["renderdoc_api"]
    B --> E["remote_bootstrap"]
    B --> F["live_state"]
    B --> G["oplog"]
    C --> H["context_snapshot"]
    C --> I["remote_records"]
    C --> J["renderdoc_api"]
    K["timeout_policy"] --> E
    L["session_manager"] --> M["remote_target"]
```

**图示来源**
- [operations/remote.py:1-40](file://rdc_tool/runtime/operations/remote.py#L1-L40)
- [remote_target.py:1-40](file://rdc_tool/runtime/remote_target.py#L1-L40)
- [remote_bootstrap.py:1-40](file://rdc_tool/remote_bootstrap.py#L1-L40)
- [remote_session.py:1-40](file://rdc_tool/runtime/remote_session.py#L1-L40)

耦合关系要点：
- `operations/remote` 是上层协议入口，但对内部模块仍有较强耦合。
- `remote_target` 同时承担引导、连接、错误构建和 cleanup，是连接可靠性最重要的边界。
- `remote_bootstrap` 集中了 Android 平台差异和资源管理。
- `timeout_policy` 提供公共的 budget 规则，但不侵入远端细节。
- `session_manager` 在打开远程 capture 时直接访问 native RenderDoc 接口；这意味着远端 session 生命周期既受上层 replay access 约束，也受 RenderDoc 原生语义约束。

**章节来源**
- [operations/remote.py:1-60](file://rdc_tool/runtime/operations/remote.py#L1-L60)
- [remote_target.py:1-80](file://rdc_tool/runtime/remote_target.py#L1-L80)
- [remote_bootstrap.py:1-40](file://rdc_tool/remote_bootstrap.py#L1-L40)
- [timeout_policy.py:1-40](file://rdc_tool/timeout_policy.py#L1-L40)

## 性能与稳定性考虑

1. **不要在 UI 线程长时间阻塞 ADB**  
   所有需要交互 Android 或 RenderDoc 原生的步骤应尽量通过 offload 机制执行。代码已用 `native_calls.NativeCall` 与 `_offload` 包裹连接流程，并允许取消操作。

2. **超时、心跳与栈转储分开设计**  
   - 远端连接使用 `ConnectionBudget`。
   - 守护进程 worker 使用 cooperative no-progress 窗口，随后进行堆栈转储。
   - heartbeat 每 `DAEMON_HEARTBEAT_INTERVAL_S` 发送一次，超过 `DAEMON_HEARTBEAT_GAP_S` 被认为无响应。
   - `stack_dump_after_s` 在 watchdog 前触发栈转储。
   - `CANCEL_GRACE_S` 给取消后的收尾时间。

3. **合理设置重试速率**  
   连接等待端点时使用最多 0.25 秒的睡眠，避免快速忙循环。对于 ADB 命令，`subprocess.TimeoutExpired` 会直接转化为 structured error，避免无限等待。

4. **Worker 栈 dump 触发条件**  
   当 cooperative no-progress 到期后，worker 以不超过 `STACK_DUMP_REARM_INTERVAL_S` 的频率触发线程栈转储，daemon 则在最后保留 `STACK_DUMP_GRACE_S` 收集 stderr 堆栈，再终止 worker 树。

5. **Progress 和 heartbeat 职责分离**  
   progress 反映具体远端引导阶段的推进；heartbeat 反映通信通道活跃度。不要把一次失败日志当成 progress，也不要因为没有业务进度就停止 heartbeat。

**章节来源**
- [timeout_policy.py:1-95](file://rdc_tool/timeout_policy.py#L1-L95)
- [remote_bootstrap.py:100-180](file://rdc_tool/remote_bootstrap.py#L100-L180)
- [remote_target.py:40-140](file://rdc_tool/runtime/remote_target.py#L40-L140)

## 故障诊断与恢复指南

### 分支一：ADB 连接成功但 abstract socket 不可用

**现象：**
- 设备枚举可能成功；
- 端口转发或 APK 安装过程完成；
- 但在检查 abstract socket、CheckRemoteServerConnection 或 Ping 时失败；
- errors 中可能出现 `remote_busy`、`remote_connect_timeout` 或 `android_helper_state_unknown`。

**诊断信息应包含：**
- `transport == "adb_android"`；
- `device_serial`；
- 包名与 ABI；
- stage（例如 `checking`、`verifying`）；
- `cleanup_errors`；
- 远端 endpoint 和 requested_host/port；
- renderdoc_status 原文。

**重试建议：**
- 若是 `remote_busy`，可在短 delay 后重试 CheckRemoteServerConnection。
- 若远端版本不匹配，走 `_prepare_android_service` 与 `repair_incompatible_android_helper` 流程。
- 若抽象 socket 不存在但端口转发已完成，先检查设备上的 activity/service 是否存活；不要无差别反复转发端口。

**最终降级策略：**
- 连续失败后返回 `remote_connect_timeout` 或具体 android helper 错误。
- 向 UI 提供 fix_hint：确认 Android RenderDoc 辅助程序已安装、版本匹配、abstract socket 开放。
- 如果只是偶发 busy，允许一次性短时间重试；若仍然失败则要求用户确认设备状态后再试。

### 分支二：Renderdoccmd 可用但 replay session 已失效

**现象：**
- 远端服务器可连通；
- 某次 open capture、headless output 或 replay 读取失败；
- observe 或 final output 可能中断；
- 但早期 image 可能仍然存在缓存。

**诊断信息应包含：**
- `session_id`；
- `remote_id`；
- `transport`；
- `classification == "remote_replay_runtime"`；
- 相关 renderdoc operation 名称；
- 最后一次 observable output 时间戳。

**重试建议：**
- 不应立即静默重建连接，因为 `reuse_policy="must_reconnect"` 更强调重新建立而非隐式复用旧 handle。
- 先判断是否仅为 transient 帧丢失，可通过健康探测决定是否继续观察。
- 若 open capture 失败或 controller 无效，应关闭旧 session 并尝试新建。

**最终降级策略：**
- 若健康探测失败，显示“远端回放不可用”，但可选择保留只读缓存。
- 若 observe/health probe 正常但帧事件暂缺，显示“部分可用”，并隐藏高级调试功能。
- 将 PNG 导出作为证据存入 artifact store，但不要将其等同于会话健康。

### 分支三：Local Replay Unsupported 与 Remote Connect Failure 混报

**错误特征：**
- `local_replay_unsupported` 应有 `category="capability"` 和清晰的 replay capability 信息；
- 不应伴随远端 endpoint、device_serial、transport 等连接字段作为主因；
- recovery_hint 应指向 `rd.remote.connect`，而不是让用户反复重试 ADB。

**修复方向：**
- 若本机确实不支持该 capture API，引导用户选择远端目标；
- 若用户已连远端，但仍报本地回放失败，说明上层在选择后端时发生了逻辑错位。

**章节来源**
- [remote_target.py:40-140](file://rdc_tool/runtime/remote_target.py#L40-L140)
- [session_manager.py:410-470](file://rdc_tool/core/session_manager.py#L410-L470)
- [test_local_replay_support.py:30-66](file://tests/test_local_replay_support.py#L30-L66)
- [operations/remote.py:20-200](file://rdc_tool/runtime/operations/remote.py#L20-L200)

## 结论
远端连接的可靠性建模应以三个层次为中心：
1. **预算层**：用 `no_progress execution budget` 保护 worker 不被永久阻塞，用独立的 `ConnectionBudget` 约束 ADB、端口转发、abstract socket 检查与 renderdoccmd 引导。
2. **连接层**：只在明确属于瞬态问题的情况下重试；在需要改变设备状态时重走引导，而不是指数退避原地重试。
3. **会话层**：`remote_id` 具有明确的上下文作用域和租约语义；`reuse_policy="must_reconnect"` 禁止隐式复用陈旧连接。远端存在图像输出不等于会话健康，必须以 observe、final output 和 health probe 共同判定。

UI 与 Agent 的责任是展示结构化错误、可操作的恢复建议与降级视图，而不是把连接错误伪装成本地能力错误，或在远端 session 失效时假装一切正常。