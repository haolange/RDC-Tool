# 会话、守护进程与 Worker 生命周期

<cite>
**本文引用的文件**   
- [docs/session-model.md](file://docs/session-model.md)
- [docs/troubleshooting.md](file://docs/troubleshooting.md)
- [docs/public-contract.md](file://docs/public-contract.md)
- [rdc_tool/daemon/context_status.py](file://rdc_tool/daemon/context_status.py)
- [rdc_tool/daemon/server.py](file://rdc_tool/daemon/server.py)
- [rdc_tool/daemon/state.py](file://rdc_tool/daemon/state.py)
- [rdc_tool/daemon/ownership.py](file://rdc_tool/daemon/ownership.py)
- [rdc_tool/daemon/worker.py](file://rdc_tool/daemon/worker.py)
- [rdc_tool/runtime/dispatch.py](file://rdc_tool/runtime/dispatch.py)
- [rdc_tool/runtime/routing.py](file://rdc_tool/runtime/routing.py)
- [rdc_tool/runtime/envelope.py](file://rdc_tool/runtime/envelope.py)
- [rdc_tool/runtime/worker_main.py](file://rdc_tool/runtime/worker_main.py)
- [rdc_tool/preview_geometry.py](file://rdc_tool/preview_geometry.py)
</cite>

## 目录
1. [引言](#引言)
2. [项目结构概览](#项目结构概览)
3. [核心组件](#核心组件)
4. [架构总览](#架构总览)
5. [详细组件分析](#详细组件分析)
6. [依赖关系分析](#依赖关系分析)
7. [性能考虑](#性能考虑)
8. [常见问题排查](#常见问题排查)
9. [结论](#结论)
10. [附录：术语对照](#附录术语对照)

## 引言
RDC-Tool 的运行时由三层组成：**上下文（context）**是隔离的命名空间；**Daemon** 持有该 context 的状态、本地 IPC endpoint、owner 锁和唯一 worker；**Worker** 是唯一加载 RenderDoc 的子进程，按 `dispatch → routing → operations → core services` 顺序执行 `rd.*` 操作。调用方通过 CLI 发现并连接 daemon，请求最终以 canonical JSON 信封返回。

本文从生命周期角度解释：
- 每个 `--daemon-context` 对应一个 daemon，多 context 完全隔离。
- Daemon 的启动、所有权、IPC、空闲租约清理与 stale state 回收。
- owner PID、birth、锁、HMAC 认证的身份模型。
- ContextState、public view、snapshot、锁超时与死锁防护。
- Worker 的 stdin 控制、faulthandler 栈转储、帧输出与卡死检测。
- Request flow、heartbeat、progress、native_call 的作用。
- Preview geometry、observe 与 PNG export 的差异语义。
- 常见错误及恢复路径。

[无直接文件分析引用]

## 项目结构概览
本项目以功能域组织源码，与生命周期相关的关键模块如下：

| 区域 | 主要职责 | 关键文件 |
|---|---|---|
| 文档 | 会话模型、公共契约、故障排查 | [session-model.md](file://docs/session-model.md)、[public-contract.md](file://docs/public-contract.md)、[troubleshooting.md](file://docs/troubleshooting.md) |
| 守护进程 | 所有权、状态、IPC、worker 调度与看门狗 | [server.py](file://rdc_tool/daemon/server.py)、[state.py](file://rdc_tool/daemon/state.py)、[ownership.py](file://rdc_tool/daemon/ownership.py)、[worker.py](file://rdc_tool/daemon/worker.py)、[context_status.py](file://rdc_tool/daemon/context_status.py) |
| 运行时代码 | 分发、路由、信封、worker 主程序 | [dispatch.py](file://rdc_tool/runtime/dispatch.py)、[routing.py](file://rdc_tool/runtime/routing.py)、[envelope.py](file://rdc_tool/runtime/envelope.py)、[worker_main.py](file://rdc_tool/runtime/worker_main.py) |
| UI 辅助 | Preview 几何拟合 | [preview_geometry.py](file://rdc_tool/preview_geometry.py) |

```mermaid
graph TB
    CLI["命令行"] --> Context["上下文命名空间<br/>default / --daemon-context id"]
    Context --> Daemon["守护进程<br/>owner 锁 + IPC endpoint"]
    Daemon --> StateFile["持久化状态<br/>context_state / snapshot / daemon_state"]
    Daemon --> Worker["RenderDoc worker<br/>单一进程"]
    Worker --> Runtime["运行时执行层<br/>dispatch → routing → operations"]
    Runtime --> Core["核心服务<br/>replay / session / texture / export …"]
    Core --> RenderDoc["RenderDoc 原生回放"]
```

**图示来源**
- [docs/session-model.md:1-60](file://docs/session-model.md#L1-L60)
- [rdc_tool/daemon/server.py:1-120](file://rdc_tool/daemon/server.py#L1-L120)
- [rdc_tool/runtime/dispatch.py:1-90](file://rdc_tool/runtime/dispatch.py#L1-L90)

**小节来源**
- [docs/session-model.md:1-97](file://docs/session-model.md#L1-L97)

## 核心组件

### 上下文命名空间
`--daemon-context <id>` 不是开关，而是运行时命名空间选择，省略时是 `default`。它用于隔离状态文件、IPC endpoint、worker、capture、session、preview、notes 与 focus。多个 context 可以共存，互不影响；不存在“隐式当前命名空间”，而是由调用方显式选择。新建命名空间受 `max_contexts` 上限限制，复用已有命名空间不会增加占用。

Context 状态包含三个层面：
- Daemon 状态：PID、endpoint、token、owner、活跃请求、worker 生命周期等。
- Context state：sessions、captures、current_session_id、backend 等回放状态。
- Context snapshot：面向 Agent 的可读观察面，如 preview、notes、focus。

只读的 `rdc-tool context status` 不写任何状态，也不主动启动 daemon 或 worker；没有存活 daemon 时它读取记录状态并按 `(pid, start_generation)` 探测进程身份。

**小节来源**
- [docs/session-model.md:7-46](file://docs/session-model.md#L7-L46)
- [docs/public-contract.md:61-92](file://docs/public-contract.md#L61-L92)

### 守护进程身份与所有权
守护进程在每个 context 上只拥有一个 owner lock，直到自身进程退出。它的启动流程使用单调截止时间的跨进程启动锁，避免并发创建多个 daemon、分裂 endpoint 和回放句柄。Owner 锁、持久状态写入和发布都串行化，确保状态文件中记录的进程 identity、endpoint 与 token 始终指向同一个真实 daemon。

Windows 使用 named pipe，POSIX 使用私有 Unix socket。每次连接先做 HMAC challenge 认证，只有认证成功后才解码请求。密钥不在命令行中出现，只保存在 owner 私有的状态文件里；对外 public view 会移除 secret fields。

状态采用 `process_identity(pid, start_generation)`：PID 可能复用，因此必须与 OS 提供的进程诞生标识一起比较。status 探测失败、owner lock 仍被持有但状态缺失、或响应处理期间 owner 改变，都应报告 `daemon_owner_unavailable`，而不是自动替换或清理。

**小节来源**
- [docs/session-model.md:47-126](file://docs/session-model.md#L47-L126)
- [rdc_tool/daemon/state.py:1-120](file://rdc_tool/daemon/state.py#L1-L120)
- [rdc_tool/daemon/ownership.py:1-72](file://rdc_tool/daemon/ownership.py#L1-L72)
- [docs/public-contract.md:92-120](file://docs/public-contract.md#L92-L120)

### 状态持久化与安全视图
状态文件位于 CLI runtime 目录，daemon 使用原子写入。`daemon_state.json` 中保存 daemon identity、endpoint、token、owner pid、worker 信息和活跃操作；`context_state_path` 保存 capture/session 回放元数据；snapshot 保存 preview、notes 与 focus 等面向 Agent 的可变字段。

`normalize_state` 会对旧值做类型归一化，例如把非正常数值回退为 0 或空字符串，保证旧状态仍可读取而不破坏新逻辑。`public_view` 只移除 token 等敏感字段；CLI、诊断和状态查询不应透出 IPC 密钥。

锁定策略区分两类：
- 启动锁：默认 30 秒单调截止时间，覆盖线程互斥和文件系统锁。
- 状态快照锁：默认 10 秒截止，避免无限阻塞；争用超时报 `state_lock_timeout`，打开失败立即失败，不重试隐藏系统错误。

**小节来源**
- [rdc_tool/daemon/state.py:1-200](file://rdc_tool/daemon/state.py#L1-L200)
- [docs/session-model.md:107-126](file://docs/session-model.md#L107-L126)

### Worker 生命周期
Daemon 在同一 context 上维护唯一一个 `RuntimeWorkerProcess`，负责：
- 启动子进程并注入 Python 环境与 RenderDoc binaries。
- 通过独立 stdout/stderr 管道消费 worker 输出。
- 在 worker 首次成功时写 worker state，退出后清除。
- 保持单次请求执行队列；cancel 通过独立的 stdin 线程写入控制行。
- 轮询 stderr，有界保留最新日志，捕获 faulthandler 栈转储标记。

worker 内部通过 `_RequestControl` 将 stdin 控制线与正在执行的请求分离：取消设置 cancellation event 并在下一个 await 边界取消任务，让已完成的 native call 自然结算后再停止请求。这保证了取消不会破坏单个原生调用的副作用一致性。

worker 使用 `faulthandler.dump_traceback_later` 打印全部线程栈，即使原生调用占用解释器也能留下位置。如果无进展超过预算，daemon 终止 worker 进程树并上报 `worker_stuck`；若 worker 先行退出则为 `worker_lost`。

**小节来源**
- [rdc_tool/daemon/worker.py:1-180](file://rdc_tool/daemon/worker.py#L1-L180)
- [rdc_tool/runtime/worker_main.py:1-120](file://rdc_tool/runtime/worker_main.py#L1-L120)
- [docs/session-model.md:127-233](file://docs/session-model.md#L127-L233)

## 架构总览

```mermaid
sequenceDiagram
    participant CLI as "命令行"
    participant Daemon as "守护进程"
    participant State as "状态与锁"
    participant Worker as "渲染 worker"
    participant RenderDoc as "RenderDoc 回放"

    CLI->>Daemon: 启动 / 状态 / 执行 rd.*
    Daemon->>State: 获取启动锁 / owner 锁
    State-->>Daemon: 状态文件或新状态
    Daemon->>Worker: 启动 worker 子进程
    CLI->>Daemon: dispatch(operation, args)
    Daemon->>Worker: 写入请求到 stdin 队列
    Worker->>RenderDoc: 调用 replay/session/core service
    RenderDoc-->>Worker: 返回结果 / fatal 状态
    Worker-->>Daemon: progress/native_call/心跳
    Daemon-->>CLI: 最终信封 or 帧流

    Note over Daemon,Worker: heartbeat/progress/native_call 证明仍在进展
```

**图示来源**
- [docs/public-contract.md:120-200](file://docs/public-contract.md#L120-L200)
- [rdc_tool/daemon/server.py:1-120](file://rdc_tool/daemon/server.py#L1-L120)
- [rdc_tool/runtime/worker_main.py:1-90](file://rdc_tool/runtime/worker_main.py#L1-L90)

**小节来源**
- [docs/session-model.md:1-30](file://docs/session-model.md#L1-L30)
- [docs/public-contract.md:120-200](file://docs/public-contract.md#L120-L200)

## 详细组件分析

### 守护进程请求调度与生命周期

#### 关键类与职责

```mermaid
classDiagram
    class DaemonRuntime {
        +endpoint
        +token
        +daemon_context
        +owner_pid
        +lease_timeout_seconds
        +idle_timeout_seconds
        +state
        +running
        +serve()
        +stop()
        +_start_worker()
        +_check_worker()
        +_cleanup_stale_state()
    }

    class _ClientChannel {
        +request_id
        +state
        +trace_id
        +settle(response)
        +heartbeat()
        +frame(event)
        +reply(message)
        +start_heartbeats()
    }

    class _RequestFrames {
        +publish(event)
        +native_call(frame)
    }

    class RuntimeWorkerProcess {
        +is_running()
        +previous_identity()
        +snapshot()
        +_pump_stdout(reader)
        +_pump_stderr(stderr)
    }

    DaemonRuntime --> RuntimeWorkerProcess : "管理"
    DaemonRuntime --> _ClientChannel : "持有"
    DaemonRuntime --> _RequestFrames : "转发进度"
```

**图示来源**
- [rdc_tool/daemon/server.py:1-240](file://rdc_tool/daemon/server.py#L1-L240)
- [rdc_tool/daemon/worker.py:1-180](file://rdc_tool/daemon/worker.py#L1-L180)

Daemon 的主要行为包括：

| 行为 | 说明 |
|---|---|
| 启动 | 获取 owner lock 并发布 endpoint；记录 daemon PID、birth、owner pid、endpoint、token、时间戳与 worker 历史。 |
| exec | 分配 request_id，建立 heartbeat，入队请求；运行中发送 progress/native_call 帧。 |
| cancel | 向 worker stdin 写入取消指令，并记录 settle receipt。 |
| status | 返回 daemon、worker、active_operation、worker_lifecycle、attached clients 与可见状态。 |
| stop | 等待 worker 退出，确认资源释放与 owner 锁释放；如果仍有活动 session/capture/remote，通常拒绝停止。 |
| idle lease | 未释放资源且 owner lease 过期时允许清理；仅因空闲不能阻止拥有资源的守护进程。 |
| clean stale | daemon 异常退出后保留现有 owner；下次清理可回收记录中的 worker，但不替代显式 stop/clear。 |

`_ClientChannel.settle` 区分三种 cancel receipt outcome：
- `cancelled`：请求完成或被取消。
- `terminated`：worker 被卡死或丢失。
- `completed`：普通完成回执。

这使 `daemon cancel` 能够回答迟到的取消请求是否已经实际影响该请求。

**小节来源**
- [rdc_tool/daemon/server.py:1-240](file://rdc_tool/daemon/server.py#L1-L240)
- [rdc_tool/daemon/worker.py:1-120](file://rdc_tool/daemon/worker.py#L1-L120)
- [docs/troubleshooting.md:42-90](file://docs/troubleshooting.md#L42-L90)

### 请求处理全流程

```mermaid
flowchart TD
    Start(["收到请求"]) --> Envelope["构建信封上下文<br/>trace_id / transport / context_id"]
    Envelope --> Ensure["确保上下文就绪<br/>ensure_context_ready"]
    Ensure --> Execute["执行操作"]
    Execute --> Route["route(operation) → namespace module"]
    Route --> Validate["参数校验 / 前置条件"]
    Validate --> Health["健康作用域<br/>replay_access operation health"]
    Health --> Module["operations/<namespace>.dispatch"]
    Module --> Services["core services：<br/>replay / session / pipeline / texture …"]
    Services --> Outcome{"Success 还是 Failure？"}
    Outcome --> Success["canonical_success<br/>artifact publish / projection"]
    Outcome --> Failure["canonical_error"]
    Success --> Preview["非预览专用操作成功后自动同步 preview"]
    Failure --> Result["统一返回 envelope"]
    Preview --> Result
```

**图示来源**
- [rdc_tool/runtime/dispatch.py:1-152](file://rdc_tool/runtime/dispatch.py#L1-L152)
- [rdc_tool/runtime/routing.py:90-105](file://rdc_tool/runtime/routing.py#L90-L105)

`dispatch_operation` 负责：
1. 初始化 `runtime_startup()` 与 execution context。
2. 解析 context_id 并记录 oplog。
3. 通过 `session_recovery.ensure_context_ready` 准备上下文。
4. 执行 `_execute`：先路由再 normalize。
5. 对 non-preview-managed 的 OK 结果自动触发 `preview_sync`。
6. 附加 `meta.process_identity`。
7. 将 `Success`/`Failure` 转换为 canonical envelope。

路由阶段：
- 不支持的操作抛出 `NotFoundError`。
- 参数通过 catalog 定义校验。
- 不符合前置条件返回 structured failure。
- lifecycle 操作绕过 replay controller 健康作用域。
- 其他操作在进入 `module.dispatch` 前进入 `replay_access._replay_operation_health`。

**小节来源**
- [rdc_tool/runtime/dispatch.py:1-152](file://rdc_tool/runtime/dispatch.py#L1-L152)
- [rdc_tool/runtime/routing.py:90-105](file://rdc_tool/runtime/routing.py#L90-L105)
- [rdc_tool/runtime/envelope.py:1-60](file://rdc_tool/runtime/envelope.py#L1-L60)

### 心跳、进度与原生调用帧

| 帧类型 | 发送者 | 含义 |
|---|---|---|
| `heartbeat` | Daemon 客户端通道 | 表示 daemon 仍存活且请求仍在排队或运行；间隔固定（默认每 2 秒）。 |
| `progress` | Worker → Daemon | 展示 stage、message、progress_pct 与 details，更新 last_progress_ts_ms。 |
| `native_call` | Worker → Daemon | 显示进入/离开某个原生调用，避免把长时间原生命令误判为 stuck。 |

CLI 不设固定总超时：
- daemon 连接断开或退出 → `daemon_lost`。
- daemon 存活但 15 秒内无任何帧或心跳 → `daemon_unresponsive`。
两者都是未知结果，因为无法确定请求实际完成了多少副作用。

worker 自身也根据无进展预算设置 faulthandler 延时栈转储，并在每次收到进度帧后重新武装。这使得“原生调用占住解释器”的场景也可被诊断，而不是只在 Python 事件循环静止时才能观察。

**小节来源**
- [rdc_tool/daemon/server.py:120-240](file://rdc_tool/daemon/server.py#L120-L240)
- [rdc_tool/runtime/worker_main.py:1-120](file://rdc_tool/runtime/worker_main.py#L1-L120)
- [docs/public-contract.md:120-200](file://docs/public-contract.md#L120-L200)

### 错误与回收机制

```mermaid
flowchart TD
    Event["worker 异常 / 无进展 / 退出"] --> Classify{"分类原因"}
    Classify --> Stuck["no_progress / cancel_unsettled"]
    Classify --> Lost["worker_exited"]
    Classify --> Invalid["invalid_frame / stdin_write_failed / worker_error"]
    Classify --> Startup["startup_failed / previous_exit_unknown"]
    Stuck --> Kill["终止 worker 进程树"]
    Lost --> Unknown["未知结果：worker_lost"]
    Invalid --> Unknown2["未知结果：worker_request_failed"]
    Startup --> NotStarted["worker_unavailable：not_started"]
    Kill --> RestartFlag["所属 session → requires_restart"]
    Unknown --> Resume["由调用方决定恢复"]
    Unknown2 --> Resume
    NotStarted --> Resume
    RestartFlag --> Resume
```

**图示来源**
- [rdc_tool/daemon/worker.py:1-120](file://rdc_tool/daemon/worker.py#L1-L120)
- [docs/public-contract.md:160-200](file://docs/public-contract.md#L160-L200)
- [docs/troubleshooting.md:42-115](file://docs/troubleshooting.md#L42-L115)

错误分类与语义要点：
- `worker_stuck`：无进展或取消未收敛，daemon 终止 worker。
- `worker_lost`：worker 在回复前退出，stderr 通常包含致命信号信息。
- `worker_request_failed`：帧格式无效、stdin 写入失败、worker 自身报错。
- `worker_unavailable`：worker 无法启动或上一 worker 退出不可确认；操作未开始。
- `operation_cancelled`：取消发生在排队阶段为 `not_started`，发生在原生调用边界为 `cancelled`，已完成原生调用不回滚。
- 前三项都不重新提交请求，并将所属 session 保留为 `requires_restart`。

**小节来源**
- [rdc_tool/daemon/worker.py:1-180](file://rdc_tool/daemon/worker.py#L1-L180)
- [docs/public-contract.md:160-200](file://docs/public-contract.md#L160-L200)

### Preview Geometry 与 observe 的差异

Preview geometry 的核心目标是描述完整 framebuffer 如何适配窗口大小：输入是 content_width 与 content_height，再结合 max_width、max_height 计算缩放比例，并确保宽高至少为 1。它是平台无关的计算函数，不依赖操作系统呈现后端。

`preview.display` 暴露 viewport/scissor、窗口矩形、适配模式等稳定观察面；而 observe 是“内嵌回放观察”路径：
- 支持全新 PNG 路径、可选 event_id 与 target。
- `final_output=true` 只能用于无事件目标的选择场景。
- 只有在最后一个 Present action 经 copyDestination 指向唯一 SwapBuffer 时才判定 final output。
- PNG 导出是过程结果，不会自动成为 artifact trace。

二者共享同一回放 controller 能力，但 not window-based hosts 上 observe 可用而原生 preview window 不可用。

**小节来源**
- [docs/session-model.md:78-126](file://docs/session-model.md#L78-L126)
- [docs/session-model.md:157-196](file://docs/session-model.md#L157-L196)
- [rdc_tool/preview_geometry.py:1-20](file://rdc_tool/preview_geometry.py#L1-L20)

## 依赖关系分析

```mermaid
graph LR
    SessionModel["docs/session-model.md"] --> Contract["docs/public-contract.md"]
    Contract --> Troubleshooting["docs/troubleshooting.md"]
    DaemonServer["daemon/server.py"] --> DaemonState["daemon/state.py"]
    DaemonServer --> Ownership["daemon/ownership.py"]
    DaemonServer --> DaemonWorker["daemon/worker.py"]
    DaemonWorker --> RuntimeWorker["runtime/worker_main.py"]
    RuntimeWorker --> Dispatch["runtime/dispatch.py"]
    Dispatch --> Routing["runtime/routing.py"]
    Routing --> Envelope["runtime/envelope.py"]
```

**图示来源**
- [docs/session-model.md:1-120](file://docs/session-model.md#L1-L120)
- [docs/public-contract.md:1-120](file://docs/public-contract.md#L1-L120)
- [docs/troubleshooting.md:1-128](file://docs/troubleshooting.md#L1-L128)
- [rdc_tool/daemon/server.py:1-120](file://rdc_tool/daemon/server.py#L1-L120)
- [rdc_tool/runtime/dispatch.py:1-90](file://rdc_tool/runtime/dispatch.py#L1-L90)

耦合关系特点：
- Daemon 依赖 ownership 和 state，但对 worker 实现细节抽象为进程身份、stdout/stderr 和控制流。
- runtime 层通过 dispatch 统一封装 lifecycle、health、preview sync 与 artifact publishing。
- routing 只负责 namespace 到 modules 的分派，具体业务在 `operations/*` 模块中。
- envelope 把 Success/Failure 转换为 JSON-safe 输出，避免下游重复序列化。

**小节来源**
- [rdc_tool/runtime/dispatch.py:1-152](file://rdc_tool/runtime/dispatch.py#L1-L152)
- [rdc_tool/runtime/routing.py:90-105](file://rdc_tool/runtime/routing.py#L90-L105)
- [rdc_tool/runtime/envelope.py:1-60](file://rdc_tool/runtime/envelope.py#L1-L60)

## 性能考虑
- daemon heartbeat 提供轻量存活信号，避免 CLI 外层设定过长或不合理的进程超时。
- progress 和 native_call 帧可长期发送，属于合法进展；调用方不应仅凭耗时判断 stuck。
- stack dump 仅在无进展后激活，且不常驻昂贵路径；每帧最多重武装一次，降低高频操作开销。
- 日志采用有界轮转，避免 worker.log 和 daemon.log 无限增长。
- preview geometry 计算为 O(1)，不涉及图形 API。

[本节为通用指导，不直接分析代码片段]

## 常见问题排查

| 现象 | 典型错误 | 原因 | 推荐处理方式 |
|---|---|---|---|
| 启动竞争 | `daemon_start_lock_timeout` | 同一 context 的启动锁等待超过 30 秒，另一调用方仍在检查或创建 daemon。 | 不删除 `.start.lock`、不清 context；等待现有启动完成后重试相同 context。 |
| 状态写入冲突 | `state_lock_timeout` | 10 秒内另一个 writer 仍持有 context state 或 snapshot 锁。 | 等待并发写入结束，不要手动删除锁文件。 |
| 状态不可信 | `daemon_owner_unavailable` | owner lock 仍存在但状态缺失/无效、status 探测失败、或 owner 在发布过程中变更。 | 保留 owner 与状态；显式确认原进程退出后再 clear/stop 并开始新 daemon。 |
| Worker 无进展 | `worker_stuck`，`reason=no_progress` | 预算内没有 progress 或 native_call 帧。 | 读取 `stack_log.path` 和 `tail`；必要时增大 `--no-progress-ms`，不盲目重试。 |
| 取消未完成 | `worker_stuck`，`reason=cancel_unsettled` | 取消后 10 秒内原生调用仍未返回。 | 同样核对 session recovery 与 worker log，然后关闭并重建 capture。 |
| Worker 意外退出 | `worker_lost` | worker 在回复前退出，可能有致命 Python 栈。 | 视作未知结果，不重新提交；检查 session `requires_restart`。 |
| Worker 通信失败 | `worker_request_failed` | invalid frame、stdin 失败或 worker 自身 error。 | 不调用方重试该请求；确认 daemon 与 worker 健康后按状态恢复。 |
| Worker 启动失败 | `worker_unavailable` | 无法启动 worker 或前一 worker 退出不可确认。 | 操作尚未开始，先确认状态文件与 worker log，再做清理或重启。 |
| 请求被中断 | `daemon_lost` / `daemon_unresponsive` | daemon 进程退出或无心跳/帧。 | 用只读 `context status` 核验，不以外部 kill 作为取消手段。 |
| 会话需要恢复 | `requires_restart` | 回放会话无法在当前 worker 或 controller 上继续使用。 | 显式关闭并重新打开 capture，不自行删除状态文件。 |

参考依据：
- 启动锁、状态锁、owner 不可用与执行预算见 [public-contract.md:92-200](file://docs/public-contract.md#L92-L200)。
- worker 故障、日志位置和恢复建议见 [troubleshooting.md:42-128](file://docs/troubleshooting.md#L42-L128)。
- context status 语义见 [session-model.md:7-46](file://docs/session-model.md#L7-L46)。

**小节来源**
- [docs/public-contract.md:92-200](file://docs/public-contract.md#L92-L200)
- [docs/troubleshooting.md:1-128](file://docs/troubleshooting.md#L1-L128)
- [docs/session-model.md:7-46](file://docs/session-model.md#L7-L46)

## 结论
RDC-Tool 的生命周期设计围绕“可观测、可恢复、可隔离”展开：
- **隔离**：每个 daemon context 独占自己的 state、endpoint、worker 和 session。
- **安全**：owner lock、HMAC、`(pid, start_generation)` 共同构成进程与命令来源证明。
- **可观测**：heartbeat、progress、native_call 与 faulthandler 栈转储构成多层面诊断。
- **可恢复**：failure 多为未知结果，配合 `requires_restart`、context clear 与显式 re-open 路径恢复，不依赖静默重试。
- **可扩展**：operations 通过 routing 映射到 namespace 模块，所有调用统一经过 envelope 与 artifact publisher。

在调试问题时，应优先阅读 `context status`、daemon log、worker log 与原始 error envelope，再决定是否需要 restart、clear、remote 切换或宿主升级。

[本节为总结性内容，不直接分析具体代码]

## 附录：术语对照
| 英文术语 | 中文含义 |
|---|---|
| context | 命名空间 |
| daemon | 守护进程 |
| worker | 渲染 worker |
| owner | 所有者进程 |
| IPC | 进程间通信 |
| endpoint | 本地端点 |
| HMAC | 消息认证码 |
| envelope | 标准信封 |
| replay | 回放 |
| preview | 预览 |
| observe | 内嵌观察 |
| final output | 最终图像 |
| stakeholder | 利益相关方；此处不适用，本表仅列系统术语 |
| session | 会话 |
| state_lock | 状态锁 |
| worker_stuck | worker 卡住 |
| worker_lost | worker 丢失 |
| worker_request_failed | worker 请求失败 |
| worker_unavailable | worker 不可用 |
| requires_restart | 需要重启 |
| process_identity | 进程身份 |

[本节为概念整理，不直接分析具体代码]