# Worker 生命周期与请求路由

<cite>
**本文引用的文件**   
- [rdc_tool/cli.py](file://rdc_tool/cli.py)
- [rdc_tool/daemon/client.py](file://rdc_tool/daemon/client.py)
- [rdc_tool/daemon/server.py](file://rdc_tool/daemon/server.py)
- [rdc_tool/daemon/worker.py](file://rdc_tool/daemon/worker.py)
- [rdc_tool/runtime/worker_main.py](file://rdc_tool/runtime/worker_main.py)
- [rdc_tool/runtime/dispatch.py](file://rdc_tool/runtime/dispatch.py)
- [rdc_tool/runtime/routing.py](file://rdc_tool/runtime/routing.py)
- [rdc_tool/runtime/envelope.py](file://rdc_tool/runtime/envelope.py)
- [rdc_tool/runtime/runtime_lifecycle.py](file://rdc_tool/runtime/runtime_lifecycle.py)
- [rdc_tool/runtime/session_manager.py](file://rdc_tool/core/session_manager.py)
- [rdc_tool/runtime/replay_access.py](file://rdc_tool/runtime/replay_access.py)
- [rdc_tool/progress.py](file://rdc_tool/progress.py)
</cite>

## 目录

1. [简介](#简介)
2. [进程模型与边界](#进程模型与边界)
3. [完整启动与确认流程](#完整启动与确认流程)
4. [请求路由管线](#请求路由管线)
5. [执行预算、进度与健康探测](#执行预算进度与健康探测)
6. [致命错误与不可恢复状态](#致命错误与不可恢复状态)
7. [Worker 健康模型](#worker-健康模型)
8. [一次 rd.* 调用的数据流](#一次-rd-*-调用的数据流)
9. [故障判断树](#故障判断树)
10. [结论](#结论)

## 简介

RDC-Tool 将“命令行入口 + 长期运行守护进程”和“唯一加载 RenderDoc 的 worker 子进程”拆开：CLI 只负责用户交互、参数校验和进程编排；daemon 管理上下文生命周期、连接和 worker；worker 是唯一真正导入 RenderDoc 原生绑定的 Python 进程。这个分界解决了稳定性隔离、崩溃恢复、原生调用阻塞、取消语义以及进程间健康探测等问题。

本文从进程边界开始，逐步说明 daemon 如何启动 worker、如何通过 stdin 控制 worker、如何把 `rd.*` 请求路由到操作模块、如何封装为统一响应信封，最后给出可操作的故障排查路径。

## 进程模型与边界

```mermaid
graph TB
    CLI["命令行进程<br/>解析参数、选择上下文、读取输出"]
    Daemon["守护进程<br/>持有管道、会话与 worker 生命周期"]
    Worker["渲染回放子进程<br/>导入 RenderDoc 原生绑定"]
    Core["核心服务层<br/>SessionManager / PipelineService / RenderService"]
    Ops["operations/<namespace><br/>buffer capture event replay 等"]
    
    CLI -->|ensure_daemon/exec| Daemon
    Daemon -->|启动 Python 子进程| Worker
    Daemon -->|"JSON 帧（stdin/stdout）" Worker
    Worker -->|"JSON 帧（stdout/stderr）" Daemon
    Operations["routing → operation 模块"]
    Daemon -->|调度| Operations
    Operations --> Core
```

**图表来源**
- [rdc_tool/cli.py:1-60](file://rdc_tool/cli.py#L1-L60)
- [rdc_tool/daemon/client.py:592-603](file://rdc_tool/daemon/client.py#L592-L603)
- [rdc_tool/daemon/server.py:1-60](file://rdc_tool/daemon/server.py#L1-L60)
- [rdc_tool/runtime/dispatch.py:1-40](file://rdc_tool/runtime/dispatch.py#L1-L40)

### 为什么不能由 CLI 直接加载 RenderDoc

CLI 可能只是短期运行的命令工具；而 RenderDoc 原生绑定会带来：

1. **稳定的执行边界**：Replay 可能是长时间阻塞的原生调用。如果 CLI 直接加载它，一次卡顿或崩溃会直接杀死用户终端进程。Daemon 作为中间层，可以独立重启 worker 并让上层重试。
2. **心跳与超时控制**：daemon.client 对 `exec`、`clear_context` 使用“只要守护进程存在且发送心跳就继续等待”的模式；CLI 本身只关心最终结果和进度帧，不直接维护原生状态。
3. **上下文共享**：一个 daemon 对应一个上下文，可以同时被多个 CLI 调用拥有并复用，避免重复创建渲染环境。
4. **崩溃诊断**：worker 的 faulthandler stack dump、stderr tail、栈信息都通过 daemon.worker 收集，并通过错误 envelope 传递给上层，而不是留在短暂进程的日志中丢失。

**节来源**
- [rdc_tool/daemon/client.py:91-140](file://rdc_tool/daemon/client.py#L91-L140)
- [rdc_tool/daemon/worker.py:1-55](file://rdc_tool/daemon/worker.py#L1-L55)
- [rdc_tool/runtime/runtime_lifecycle.py:18-40](file://rdc_tool/runtime/runtime_lifecycle.py#L18-L40)

## 完整启动与确认流程

```mermaid
sequenceDiagram
    participant CLI as "CLI"
    participant Client as "daemon.client.ensure_daemon"
    participant Daemon as "DaemonRuntime"
    participant Proc as "RuntimeWorkerProcess"
    participant Main as "runtime/worker_main"
    participant Ops as "routing→operation"
    
    CLI->>Client: ensure_daemon(context)
    Client->>Daemon: attach/start context daemon
    Daemon->>Proc: spawn Python worker 子进程
    Proc->>Main: 启动主事件循环
    
    Note over Proc,Main: 子进程通过 stdout 逐行 JSON 报告状态
    Main-->>Proc: {"kind":"ready"}
    
    Client->>Daemon: exec(stream=True, operation=...)
    Daemon->>Proc: request(method="exec", ...)
    Proc->>Ops: routing.route(...)
    Ops->>Ops: validate_operation_arguments/check prerequisites
    Ops->>Core: module.dispatch(action, args)
    Core-->>Ops: Success/Failure
    Ops-->>Main: canonical_success/canonical_error
    Main-->>Proc: {"ok":true/false,...}
    Proc-->>Daemon: request response or progress frames
```

**图表来源**
- [rdc_tool/daemon/client.py:592-603](file://rdc_tool/daemon/client.py#L592-L603)
- [rdc_tool/runtime/dispatch.py:38-110](file://rdc_tool/runtime/dispatch.py#L38-L110)
- [rdc_tool/runtime/routing.py:85-105](file://rdc_tool/runtime/routing.py#L85-L105)

### daemon.worker 与 runtime/worker_main.py 的职责

| 位置 | 主要职责 | 关键机制 |
|---|---|---|
| `daemon/worker.py` | 在 daemon 进程中派生并观察 worker 子进程，转发 stdin/stdout/stderr，采集 stderr tail 与最近栈信息 | `_pump_stdout`、`_pump_stderr`、`previous_identity`、`snapshot`、`stop()` |
| `runtime/worker_main.py` | 在 worker 子进程中初始化 faulthandler、request scope、_RequestControl、帧发送器和请求队列 | `_emit`、`_StackDumps`、`_WorkerFrameSink`、`_RequestControl`、`_in_request` |
| `runtime/dispatch.py` | 包装单次 `rd.*` 调用：记录 oplog、确保上下文就绪、执行 route、封装 canonical result | `dispatch_operation(_execute → _normalize)` |
| `runtime/routing.py` | 根据 catalog 查找 namespace，验证参数与前置条件，再分发到 operations 模块 | `ROUTE → OPERATION_INDEX → validate_operation_arguments → dispatch` |
| `runtime/envelope.py` | 定义 `Success` / `Failure`，并在 dispatch 时转换为主题域无关的 `ok/result/error/meta` 信封 | `success/failure`、`json_safe`、投影字段保留 |

### Control 流、faulthstack、frame emission 与 _RequestControl

worker_main.py 使用两个独立的通道来保证控制台控制不会和长生命周期原生调用竞争 GIL：

- **stdin reader**：单独线程消费 control line（cancel/exec）。cancel 会立即设置当前 request 的 cancelled event，并在线程安全的回调中取消 asyncio task；如果在 cancel grace period 内到达，则把取消记入“早到队列”，阻止该请求真正开始。
- **stdout frame writer**：所有 progress/native_call 帧通过统一的 `_EMIT_LOCK` 串行写出，防止长原生调用期间出现交错帧。
- **faulthandler watchdog**：`_StackDumps` 在每个 no-progress budget 前触发全线程堆栈 dump，并且每请求至少每秒重设一次定时器；即使原生调用持解释器锁也能输出。
- **_RequestControl.begin/end**：只有 begin 成功返回才认为请求已开始；否则返回 `_NOT_STARTED`，由外层转换为 `operation_cancelled`，区分“未启动取消”和“运行时取消”。

```mermaid
flowchart TD
    Start["stdin 读取 control line"] --> Type{"是 cancel 吗？"}
    Type -->|否| Enqueue["放入请求队列"]
    Type -->|是| Active{"是否有相同 request_id 的请求？"}
    Active -->|否| Remember["加入早到队列"]
    Active -->|是| CancelActive["设置 cancelled event<br/>调度 task.cancel()"]
    Enqueue --> Execute["异步执行 work()"]
    Execute --> Begin["_RequestControl.begin(scope)"]
    Begin --> Started{"begin 成功？"}
    Started -->|否| NotStarted["返回 NOT_STARTED"]
    Started -->|是| Run["await work()"]
```

**图表来源**
- [rdc_tool/runtime/worker_main.py:140-230](file://rdc_tool/runtime/worker_main.py#L140-L230)

**节来源**
- [rdc_tool/runtime/worker_main.py:1-60](file://rdc_tool/runtime/worker_main.py#L1-L60)
- [rdc_tool/runtime/worker_main.py:90-165](file://rdc_tool/runtime/worker_main.py#L90-L165)
- [rdc_tool/runtime/worker_main.py:210-250](file://rdc_tool/runtime/worker_main.py#L210-L250)
- [rdc_tool/daemon/worker.py:85-165](file://rdc_tool/daemon/worker.py#L85-L165)

## 请求路由管线

### 总体路径

```text
cli → daemon.client.exec → daemon.server.handle_exec → worker.request → 
dispatcher → routing.route → operations/<namespace>.dispatch → core services → 
envelope.Success / Failure → canonical_success / canonical_error
```

### routing.py 的作用

`route(operation, args)` 并不是简单的字符串映射。它会：

1. 从 `OPERATION_INDEX` 查找操作定义。
2. 解析命名空间，例如 `rd.session.open` 中的 `session`。
3. 调用 `validate_operation_arguments` 做 schema 级别校验。
4. 检查 catalog 声明的前置条件，如 `capture_file_id`、`session_id`、`remote_id`、`active_event_id` 或 `capability.remote`。
5. 对生命周期型操作绕过回放健康探测；其他操作进入 `_replay_operation_health` 上下文，结束后检查控制器是否处于 fatal error 状态。
6. 调用对应模块的 `dispatch(action, dict(args))`，返回 `envelope.Outcome`。

### 操作目录与 canonical JSON 的关系

- `runtime_catalog.py` 提供 `OPERATION_INDEX`，是 catalog discovery 的核心数据结构。
- `operation_definitions.py` 和 spec 下的 tool catalog 描述每个操作的名称、参数、前置条件和 effect。
- `envelope.py` 只定义结构，不在这里序列化；真正的 canonical JSON 由 `core.contracts.canonical_success` 与 `canonical_error` 生成。
- `dispatch._normalize` 把操作返回值统一到 `Success` 或 `Failure`，并把 artifact、projection、meta、trace_id、transport 写入最终信封。

```mermaid
flowchart TD
    Input["operation,args"] --> Lookup["OPERATION_INDEX 查找"]
    Lookup -->|找到| Parse["拆分命名空间"]
    Lookup -->|未找到| NotFound["NotFoundError"]
    Parse --> Validate["validate_operation_arguments"]
    Validate --> Prereq["检查 prerequisites"]
    Prereq -->|失败| Failure["envelope.failure(validation_error/missing_prerequisite)"]
    Prereq --> Dispatch["module.dispatch(action,args)"]
    Dispatch --> Outcome["Success/Failure"]
    Outcome --> Normalize["_normalize→canonical_success/canonical_error"]
```

**图表来源**
- [rdc_tool/runtime/routing.py:85-105](file://rdc_tool/runtime/routing.py#L85-L105)
- [rdc_tool/runtime/dispatch.py:100-152](file://rdc_tool/runtime/dispatch.py#L100-L152)

**节来源**
- [rdc_tool/runtime/dispatch.py:18-110](file://rdc_tool/runtime/dispatch.py#L18-L110)
- [rdc_tool/runtime/routing.py:1-105](file://rdc_tool/runtime/routing.py#L1-L105)
- [rdc_tool/runtime/envelope.py:1-75](file://rdc_tool/runtime/envelope.py#L1-L75)

## 执行预算、进度与健康探测

### 三层进度帧

| 帧类型 | 产生位置 | 目的 |
|---|---|---|
| `kind="progress"` | worker_main 的 `_WorkerFrameSink.publish`，经 daemon 转发给客户端 | 暴露 stage、message、progress_pct、details |
| `kind="native_call"` | worker_main 通过 `ProgressReporter.native_call` 发送 enter/exit | 证明请求仍在运行，同时用于长时间原生调用可视化 |
| heartbeats | daemon 内部线程 | 保护 CLI 的 `_await_streamed_reply` 不被误判为守护进程无响应 |

### no-progress budget

no-progress budget 是“如果在这段时间内没有任何 progress、native_call 或 faulthandler stack dump，则认为 worker 可能卡住”的预算：

1. 每次新请求创建 `RequestScope`，携带 `no_progress_ms`。
2. `ProgressReporter.native_call` 定期输出 native_call 帧。
3. `worker_main._StackDumps.touch()` 在帧投递后重新武装 faulthandler；faulthandler 在 `timeout_policy.stack_dump_after_s(no_progress_ms)` 后输出带标记的全线程 stack dump。
4. daemon.worker 检测 stderr 中以 `Timeout (` 开头的行，记录堆栈 dump 起始位置，后续错误可附带尾部内容。
5. daemon 侧也有 daemon heartbeat gap 和 worker 超时策略，但“原生调用中无 progress”的诊断主要由 faulthandler + stack dump 提供。

```mermaid
stateDiagram-v2
    [*] --> 运行中
    运行中 --> 心跳: "heartbeat/push progress/native_call"
    运行中 --> faulthandler.dump: "超过 no-progress budget"
    faulthandler.dump --> 运行中: "touch() 重置定时器"
    心跳 --> 运行中
```

**图表来源**
- [rdc_tool/runtime/worker_main.py:52-89](file://rdc_tool/runtime/worker_main.py#L52-L89)
- [rdc_tool/progress.py:52-120](file://rdc_tool/progress.py#L52-L120)
- [rdc_tool/daemon/worker.py:56-120](file://rdc_tool/daemon/worker.py#L56-L120)

**节来源**
- [rdc_tool/progress.py:12-145](file://rdc_tool/progress.py#L12-L145)
- [rdc_tool/runtime/worker_main.py:52-95](file://rdc_tool/runtime/worker_main.py#L52-L95)
- [rdc_tool/daemon/worker.py:56-140](file://rdc_tool/daemon/worker.py#L56-L140)

## 致命错误与不可恢复状态

代码中存在三类需要明确区分的错误场景：

| 错误 | 含义 | 典型来源 | 是否需要重启 session |
|---|---|---|---:|
| `local_replay_unsupported` | 本地 host 的 RenderDoc 无法回放该捕获文件的驱动/版本 | `session_manager._open_local_capture` 中查询 `LocalReplaySupport` | 不是 session 生命周期问题；必须换目标或使用 remote replay |
| `replay_fatal_error` | ReplayController 在操作完成后暴露出原生 fatal status | `replay_access._check_replay_operation_health` 调用 `GetFatalErrorStatus` | 是；上下文记录 `recovery_status="requires_restart"` |
| `fatal error / fatal:` | 编译错误或工具输出中的致命标记 | patch_engine shader compiler 输出 | 属于具体操作错误，不一定需要销毁全部 session |

### local_replay_unsupported

当本地回放支持检测返回 `Unsupported` 时，system manager 抛出 `local_replay_unsupported`，类别为 `capability`。这不是 worker 崩溃，而是环境能力不足：当前 host 上该驱动/回放组件不支持该捕获文件。上层应建议更换主机或连接到支持远程回放的 RenderDoc server。

### replay_fatal_error

replay_access 会在每次访问过 controller 的操作之后，调用 controller 的 `GetFatalErrorStatus`。如果原生对象处于不可用状态：

- 更新会话记录的 `recovery_status="requires_restart"`。
- 抛出 `CoreError(code="replay_fatal_error", ...)`。
- 将该错误向上包装为 operation-level error。

这表示回放后端已经不可信，仅恢复当前操作不够；需要关闭并重建 session。

### 致命错误与进程终止

这里的“fatal error”有两个层次：

- **会话级致命错误**：`replay_fatal_error` 要求会话不可恢复。
- **进程级严重错误**：worker 崩溃、stdin/stdout EOF、fd 断裂，或 daemon 侧判定 worker_lost。此时 daemon.server 不再假定本次操作的结果是可信任的，通常会生成 `outcome: unknown` 的错误 envelope，并要求先 clear context 再重试。

```mermaid
flowchart TD
    NativeCall["原生回放调用"] --> Check{"GetFatalErrorStatus OK?"}
    Check -->|是| Publish["发布结果"]
    Check -->|否| Fatal["replay_fatal_error<br/>recovery_status=requires_restart"]
    ProcessCrash["worker 子进程退出/连接断开"] --> Unknown["outcome=unknown<br/>worker_stuck/lost/request_failed"]
    Fatal --> Restart["必须关闭并重建 session"]
    Unknown --> Clear["先清除上下文"]
```

**图表来源**
- [rdc_tool/core/session_manager.py:418-434](file://rdc_tool/core/session_manager.py#L418-L434)
- [rdc_tool/runtime/replay_access.py:260-305](file://rdc_tool/runtime/replay_access.py#L260-L305)
- [rdc_tool/daemon/server.py:513-546](file://rdc_tool/daemon/server.py#L513-L546)

**节来源**
- [rdc_tool/core/session_manager.py:418-434](file://rdc_tool/core/session_manager.py#L418-L434)
- [rdc_tool/runtime/replay_access.py:250-305](file://rdc_tool/runtime/replay_access.py#L250-L305)
- [rdc_tool/daemon/server.py:513-546](file://rdc_tool/daemon/server.py#L513-L546)

## Worker 健康模型

daemon.server 对 worker 的生命周期使用四种健康相关代码，它们含义不同，不能被合并处理：

| 健康代码 | 含义 | 触发时机 | 上层处理方式 |
|---|---|---|---|
| `worker_unavailable` | worker 没有启动成功，或无法确认旧 worker 已清理；本次请求根本没跑 | 启动 worker、获取 worker snapshot、清除上下文失败 | 通常不应视为部分完成；检查底层 Python/RenderDoc 安装，必要时 restart daemon |
| `worker_stuck` | 观察到明显滞后但没有收到正常完成消息 | 超时或进度探针判定 worker 停止进步 | 尝试诊断堆栈、终止旧 worker，必要时清空上下文 |
| `worker_lost` | worker 进程确已退出或 IPC 连接断开 | stdout pump 读到 EOF、进程探活失败、IPC 异常 | 结果不可信；终止残留进程并重置上下文 |
| `worker_request_failed` | request/response 管线出现问题；可能未得到结果 | worker 返回非 ok 响应、subprocess 异常、异常封装 | 同样按 outcome unknown 处理，并拒绝无脑重试新请求 |

daemon.server 的 receipt 系统根据错误码归类 settling outcome：

- `operation_cancelled` 或由 cancel 引起的 `worker_unavailable`：`cancelled`。
- `worker_stuck` / `worker_lost` / `worker_request_failed`：`terminated`，附带 `worker_exit.pid`、`start_generation`、`reason`、`worker_exit_confirmed`。
- 其他情况：`completed`。

```mermaid
stateDiagram-v2
    [*] --> 未连接
    未连接 --> 已启动 : "spawn worker"
    已启动 --> 已启动 : "exec/handle_clear_context"
    已启动 --> 异常状态 : "start failed"
    异常状态 --> 需清理 : "worker_unavailable"
    已启动 --> 需清理 : "stuck/lost/request_failed"
    需清理 --> 未连接 : "stop/persist lifecycle"
```

**图表来源**
- [rdc_tool/daemon/server.py:513-570](file://rdc_tool/daemon/server.py#L513-L570)
- [rdc_tool/daemon/server.py:690-734](file://rdc_tool/daemon/server.py#L690-L734)
- [rdc_tool/daemon/worker.py:33-65](file://rdc_tool/daemon/worker.py#L33-L65)

**节来源**
- [rdc_tool/daemon/server.py:60-120](file://rdc_tool/daemon/server.py#L60-L120)
- [rdc_tool/daemon/server.py:513-570](file://rdc_tool/daemon/server.py#L513-L570)
- [rdc_tool/daemon/worker.py:33-120](file://rdc_tool/daemon/worker.py#L33-L120)

## 一次 rd.* 调用的数据流

下面的图以 `Daemon exec → worker stdin → dispatch → routing → operation → core/service → response envelope` 为主线，展示一次普通 `rd.*` 调用：

```mermaid
sequenceDiagram
    participant Cli as "CLI"
    participant DClient as "daemon.client"
    participant Server as "DaemonRuntime"
    participant WProc as "RuntimeWorkerProcess"
    participant WMain as "worker_main 主循环"
    participant Disc as "dispatch_operation"
    participant Router as "routing.route"
    participant Op as "operations/<namespace>"
    participant Svc as "core services"
    participant Env as "envelope/contracts"
    
    Cli->>DClient: daemon_request("exec", params={operation,...})
    DClient->>Server: 打开 IPC stream
    Server->>WProc: request(method="exec")
    WProc->>WMain: stdin 读入 exec request
    WMain->>Disc: await dispatch_operation(operation,args)
    Disc->>Router: await route(operation,args)
    Router->>Op: await module.dispatch(action,args)
    Op->>Svc: 业务逻辑调用 SessionManager/PipelineService...
    Svc-->>Op: 返回数据或抛错
    Op-->>Disc: Success/Failure
    Disc->>Env: canonical_success/canonical_error
    Env-->>WMain: 标准信封
    WMain-->>WProc: {"ok":true/false,"result":...}
    WProc-->>Server: response/progress frames
    Server-->>DClient: streamed reply
    DClient-->>Cli: json payload 或进度帧
```

**图表来源**
- [rdc_tool/cli.py:1-80](file://rdc_tool/cli.py#L1-L80)
- [rdc_tool/daemon/client.py:386-415](file://rdc_tool/daemon/client.py#L386-L415)
- [rdc_tool/daemon/server.py:600-734](file://rdc_tool/daemon/server.py#L600-L734)
- [rdc_tool/runtime/dispatch.py:38-110](file://rdc_tool/runtime/dispatch.py#L38-L110)
- [rdc_tool/runtime/routing.py:85-105](file://rdc_tool/runtime/routing.py#L85-L105)
- [rdc_tool/runtime/envelope.py:1-75](file://rdc_tool/runtime/envelope.py#L1-L75)

**节来源**
- [rdc_tool/runtime/dispatch.py:38-152](file://rdc_tool/runtime/dispatch.py#L38-L152)
- [rdc_tool/runtime/routing.py:60-105](file://rdc_tool/runtime/routing.py#L60-L105)

## 故障判断树

```mermaid
flowchart TD
    A["rd.* 调用返回错误"] --> B{"操作信封 ok=false 吗？"}
    B -->|否| C["查看 data/result<br/>确认是否是结构化输出"]
    B -->|是| D{"error.code 是什么？"}
    D -->|validation_error| V["参数不符合 catalog 定义<br/>修复输入参数"]
    D -->|missing_prerequisite_*| P["缺少 capture/session/remote/event 等前置状态"]
    D -->|local_replay_unsupported| L["本地宿主无法回放此驱动捕获<br/>更换 host 或用 remote"]
    D -->|replay_fatal_error| F["回放控制器发生原生致命错误<br/>recovery_status.requires_restart"]
    D -->|worker_unavailable| U["worker 启动失败<br/>检查 python/RenderDoc 依赖"]
    D -->|worker_stuck| S["worker 停止发送进度<br/>检查 stack_log.path/timeout"]
    D -->|worker_lost| O["worker 进程消失<br/>检查进程树与 fd 泄漏"]
    D -->|worker_request_failed| R["daemon-worker RPC 失败<br/>不确定是否部分执行"]
    D -->|operation_cancelled| X["被 cancel 或 early-cancel 拦截"]
    F --> Y["必须关闭并重建受影响的 session"]
    S --> Z["dump 堆栈；必要时 clear context"]
    O --> Z
    R --> Z
```

**图表来源**
- [rdc_tool/runtime/routing.py:36-45](file://rdc_tool/runtime/routing.py#L36-L45)
- [rdc_tool/core/session_manager.py:418-434](file://rdc_tool/core/session_manager.py#L418-L434)
- [rdc_tool/runtime/replay_access.py:260-305](file://rdc_tool/runtime/replay_access.py#L260-L305)
- [rdc_tool/daemon/server.py:513-570](file://rdc_tool/daemon/server.py#L513-L570)

## 结论

RDC-Tool 的 Worker 体系是一个分层隔离的执行边界：CLI 不直接接触 RenderDoc，daemon 持有持久化上下文与 worker 生命周，worker_main.py 则在单子进程内安全地消费 control flow、并发发出进度帧，并由 faulthandler 兜底诊断。

对于排障来说，最重要的是分清三类状态：

1. **catalog 与验证错误**：属于参数或前置状态问题。
2. **能力与环境错误**：例如 `local_replay_unsupported`，应该改变回放目标而非盲目重启。
3. **后端损坏与进程健康错误**：`replay_fatal_error`、`worker_stuck`、`worker_lost`、`worker_request_failed` 通常需要终止 worker、评估会话是否恢复或重建会话。

实际调用链最终遵循 `Daemon exec → worker stdin → dispatch → routing → operation → core/service → response envelope`；一旦任何一层抛出异常，都会被 `dispatch_operation` 与 `envelope` 统一规范化成可识别的 `ok/result/error/meta` 信封，让 CLI 能够以一致的格式展示结果、制品、TSV 投影与 trace 信息。