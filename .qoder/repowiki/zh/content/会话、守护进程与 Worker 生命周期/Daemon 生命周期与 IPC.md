# 守护进程生命周期与 IPC

<cite>
**本文引用的文件**
- [cli.py](file://rdc_tool/cli.py)
- [client.py](file://rdc_tool/daemon/client.py)
- [context_status.py](file://rdc_tool/daemon/context_status.py)
- [ownership.py](file://rdc_tool/daemon/ownership.py)
- [server.py](file://rdc_tool/daemon/server.py)
- [state.py](file://rdc_tool/daemon/state.py)
- [worker.py](file://rdc_tool/daemon/worker.py)
</cite>

## 目录
1. [引言](#引言)
2. [守护进程上下文与命名空间](#守护进程上下文与命名空间)
3. [架构总览](#架构总览)
4. [核心组件](#核心组件)
5. [启动与连接路径](#启动与连接路径)
6. [IPC 协议基础](#ipc-协议基础)
7. [请求处理入口](#请求处理入口)
8. [清理与回收](#清理与回收)
9. [错误边界与稳定性](#错误边界与稳定性)
10. [依赖关系分析](#依赖关系分析)
11. [故障排查指南](#故障排查指南)
12. [结论](#结论)

## 引言

RDC-Tool 的守护进程（daemon）是 RDC 运行时的多进程控制平面：它持有单个 `--daemon-context`，创建经过认证的本地通信端点，管理后台 worker 进程，并把 CLI、Agent、远程会话或手动调试会话统一为结构化 RPC 调用。

初学者可以把它理解为：

- **CLI** 是用户命令入口；
- **Daemon** 是对应上下文的持久化控制进程；
- **Worker** 是承载渲染或回放逻辑的工作进程；
- **State 文件** 是进程退出后仍然可见的“状态快照”；
- **IPC endpoint + token** 是让其他进程找到并安全连接到 daemon 的凭证。

经验维护者需要重点关注：同一 context 上只允许一个活跃 daemon；多个 CLI/Agent/会话必须要么共享同一个已存在 context，要么使用独立命名；daemon 退出但状态文件残存时，客户端如何区分“不存在”“无效”和“仍被占用”。

## 守护进程上下文与命名空间

每个 daemon 绑定到一个 context 标识符，默认值为 `default`。状态文件位于 CLI 运行时目录中：

| 场景 | context | 文件名模式 | 典型用途 |
|---|---|---:|---|
| 单一任务 CLI 流程 | `default` | `daemon_state.json` | 最常见的单上下文调用 |
| 显式隔离任务 | `session_id`、`capture_file_id`、工具自定义值 | `daemon_state_<token>.json` | 防止两个任务共用同一进程 |
| Agent 集成的工作流 | 工具级 context | 按工具约定选择 | Agent 可复用现有 daemon，也可以独占 |
| 手动调试会话 | 会话 ID 或捕获 ID | 由调用方指定 | 多个会话互不干扰 |

关键实现路径：

- 默认 context 的文件名固定为 `daemon_state.json`，其他 context 通过 `daemon_state_` 前缀加上文件级 token；
- state 模块根据 context 计算 `state_path`；
- daemon 初始化时将 `daemon_context` 规范化并存入持久状态；
- 状态读取函数支持可选 context，没有传参时使用 `default`。

### 为什么 `--daemon-context` 必须区分任务

如果多个并发任务共享 `default`，可能出现：

- 任务 A 启动 daemon 并开始长耗时操作；
- 任务 B 误连同一个 daemon，认为自己的请求进入了队列；
- cancel/status/stop 等元数据命令意外作用于另一个任务的 active operation。

正确做法：

| 调用方组合 | 推荐策略 |
|---|---|
| 同一次用户操作的多个 CLI 子调用 | 共享同一个 context，通常是 `default` |
| CI 中的并发测试任务 | 使用不同 context，例如基于工件 ID 生成 |
| 外部 Agent 批量触发工具 | 由 agent 为每批任务分配稳定 context |
| 交互式开发者会话 | 可使用当前 capture session 作为 context |
| Agent 与普通 CLI 共存 | 明确隔离；否则互相可能抢占 owner lease |

```mermaid
flowchart TD
    Start["调用 rdc-tool"] --> Context{"是否指定<br/>--daemon-context"}
    Context -->|否| Default["使用 default context"]
    Context -->|是| Explicit["使用显式 context"]
    Default --> Lookup["查找默认守护进程状态文件"]
    Explicit --> Lookup
    Lookup --> Exists{"已存在且有效"}
    Exists -->|是| Share["共享已有 daemon"]
    Exists -->|否| StartNew["启动新的守护进程"]
    Share --> Command["执行命令或创建会话"]
    StartNew --> Command
```

**图表来源**
- [cli.py:1655-1676](file://rdc_tool/cli.py#L1655-L1676)
- [client.py:429-499](file://rdc_tool/daemon/client.py#L429-L499)
- [state.py:107-117](file://rdc_tool/daemon/state.py#L107-L117)

**小节来源**
- [cli.py:1655-1676](file://rdc_tool/cli.py#L1655-L1676)
- [state.py:107-117](file://rdc_tool/daemon/state.py#L107-L117)
- [server.py:265-282](file://rdc_tool/daemon/server.py#L265-L282)

## 架构总览

整个守护子系统涉及三个主要进程角色和两类持久层：

```mermaid
graph TB
    subgraph "用户进程"
        CLI["命令行客户端"]
        Agent["外部 Agent/自动化流程"]
    end

    subgraph "守护进程上下文"
        Daemon["DaemonRuntime<br/>IPC 服务器 + 状态 + 请求队列"]
    end

    subgraph "工作进程"
        Worker["RuntimeWorkerProcess<br/>Python runtime + RenderDoc"]
    end

    State["状态文件<br/>daemon_state*.json"]
    WState["worker 状态文件"]
    CtxState["context runtime 状态<br/>sessions/captures"]
    Snapshot["context snapshot<br/>预览与远端信息"]

    CLI -->|"ensure_daemon"<-> Daemon
    Agent --> Daemon
    Daemon -->|"start/manage/IPC"| Worker
    Daemon --> State
    Daemon --> WState
    Daemon --> CtxState
    Daemon --> Snapshot
    CLI -->|"read_context_status / status"| State
```

**图表来源**
- [cli.py:187-249](file://rdc_tool/cli.py#L187-L249)
- [client.py:389-499](file://rdc_tool/daemon/client.py#L389-L499)
- [server.py:249-320](file://rdc_tool/daemon/server.py#L249-L320)
- [state.py:71-117](file://rdc_tool/daemon/state.py#L71-L117)
- [context_status.py:68-112](file://rdc_tool/daemon/context_status.py#L68-L112)

## 核心组件

| 组件 | 职责 | 关键边界 |
|---|---|---|
| `daemon.state` | context 状态文件路径、序列化、字段归一化、公开视图 | 唯一拥有状态文件路径和 secret 字段过滤；不启动任何进程 |
| `daemon.ownership` | owner lease、所有者忙检测、发布锁 | 通过 `.owner.lock` 与 `.publish.lock` 保证原子所有权和并发状态写入 |
| `daemon.server` | daemon 主循环、IPC endpoint、exec/handler、worker 生命周期、活动操作 | 持有 owner lease；维护请求通道、心跳线程、worker 生命周期日志 |
| `daemon.worker` | worker 进程启动、stdout/stderr 泵、队列式 request 发送、stderr tail | 一次只让一个 request 在 flight；cancel 通过 stdin 写入 |
| `daemon.client` | 从 CLI/Agent 调用 ensure/connect/request/stop/cleanup | 负责自动发现、超时、HMAC auth、streamed reply、stale state 清理 |
| `daemon.context_status` | 只读报告：daemon/worker/active operation/session/recovery/preview | 从不写文件或启动 daemon；失败时回退到文件探测 |
| `rdc_tool.cli` | 解析 `rdc-tool daemon/start/status/cancel/stop/context` | 将结构化异常转换为 `canonical_error`，向控制台输出 JSON |

**小节来源**
- [state.py:15-272](file://rdc_tool/daemon/state.py#L15-L272)
- [ownership.py:1-72](file://rdc_tool/daemon/ownership.py#L1-L72)
- [server.py:54-248](file://rdc_tool/daemon/server.py#L54-L248)
- [worker.py:15-120](file://rdc_tool/daemon/worker.py#L15-L120)
- [client.py:12-40](file://rdc_tool/daemon/client.py#L12-L40)
- [context_status.py:1-18](file://rdc_tool/daemon/context_status.py#L1-L18)
- [cli.py:1-45](file://rdc_tool/cli.py#L1-L45)

## 启动与连接路径

### `rdc-tool daemon start`

当用户执行 `rdc-tool daemon start` 时，CLI 最终调用 `ensure_daemon(context=ctx, owner_pid=_cli_owner_pid)`。其典型语义是：

1. 如果已有完成状态的 daemon，且可达，则尝试 attach；
2. 如果没有活跃 owner，或 owner 不可用，则取得启动锁；
3. 以新的 daemon 进程继承当前 Python 环境，重新进入守护进程入口；
4. 新 daemon 取得 context owner lock，创建 endpoint，注册 token，写入状态，返回给父进程；
5. 父进程校验端点并启动心跳循环。

启动阶段的核心风险不是“重复启动”，而是“并发抢占同一个 context”。代码通过 `_locked_daemon_start` 对 `.start.lock` 加锁，并在超过 30 秒仍无法获取锁时抛出 `daemon_start_lock_timeout`，该异常包含：

- `code`: `daemon_start_lock_timeout`
- `category`: `runtime`
- `details` 中包含 context、等待步骤、已消耗时间和恢复建议

```mermaid
sequenceDiagram
    participant CLI as "CLI"
    participant Client as "daemon.client.ensure_daemon"
    participant Owner as "ownership.owner_is_busy"
    participant NewProc as "新 daemon 进程"
    participant Server as "DaemonRuntime"
    participant State as "state.save_state"

    CLI->>Client: "ensure_daemon(context, owner_pid)"
    Client->>Owner: "检查 owner lock"
    alt "已有活跃 owner"
        Owner-->>Client: "owner 占用中"
        Client->>Client: "attach_client(...) 连接已有 daemon"
    else "无 owner 或不可用"
        Owner-->>Client: "owner 释放或不可用"
        Client->>Client: "获取 .start.lock"
        Client->>NewProc: "fork/exec 新 daemon"
        NewProc->>Server: "构造 DaemonRuntime(endpoint, token, daemon_context)"
        Server->>Server: "OwnerLease(.owner.lock)"
        Server->>Server: "Endpoint.listen() + HMAC key"
        Server->>State: "保存持久化状态"
        NewProc-->>Client: "返回端点和状态"
    end
    Client-->>CLI: "成功/失败 + public 状态"
```

**图表来源**
- [cli.py:1621-1635](file://rdc_tool/cli.py#L1621-L1635)
- [client.py:108-165](file://rdc_tool/daemon/client.py#L108-L165)
- [client.py:313-386](file://rdc_tool/daemon/client.py#L313-L386)
- [ownership.py:28-72](file://rdc_tool/daemon/ownership.py#L28-L72)
- [server.py:249-320](file://rdc_tool/daemon/server.py#L249-L320)
- [state.py:227-249](file://rdc_tool/daemon/state.py#L227-L249)

### `rdc-tool daemon status`

CLI 的逻辑不是直接打开 socket：

1. 先尝试 load 状态文件；
2. 若没有状态，调用 `cleanup_stale_daemon_states`；
3. 再次加载状态；
4. 若有状态且 daemon 存活，发起 RPC `status`；
5. 若 RPC 失败，也尝试清理 stale 状态，并返回带诊断的结构化错误。

这使普通 status 调用既能反映 live daemon，又能容忍临时断开并给出清理结果。

### `rdc-tool context status`

这是只读命令：

1. 调用 `read_context_status(context)`；
2. 若有完成状态且 daemon 进程存活，则真正连接 daemon；
3. daemon 内部执行 `_context_status`，合并 daemon/view/active_operation/worker_lifecycle；
4. 如果连接失败或响应无效，fallback 到 `from_state_files`，读取磁盘上的 daemon/worker/process identity 并探测其当前 liveness。

```mermaid
flowchart TD
    Cmd["context status"] --> LoadState["load_json_with_status(daemon state)"]
    LoadState --> Complete{"state 完成且 daemon 存活"}
    Complete -->|否| FileReport["from_state_files(...)"]
    Complete -->|是| Connect["daemon_request(context_status)"]
    Connect --> OK{"ok == true"}
    OK -->|是| Return["返回守护进程报告"]
    OK -->|否| Fallback["from_state_files(..., daemon_unreachable)"]
    FileReport --> Return
```

**图表来源**
- [client.py:463-499](file://rdc_tool/daemon/client.py#L463-L499)
- [server.py:334-373](file://rdc_tool/daemon/server.py#L334-L373)
- [context_status.py:68-112](file://rdc_tool/daemon/context_status.py#L68-L112)

**小节来源**
- [cli.py:1621-1669](file://rdc_tool/cli.py#L1621-L1669)
- [client.py:463-499](file://rdc_tool/daemon/client.py#L463-L499)
- [server.py:334-408](file://rdc_tool/daemon/server.py#L334-L408)
- [context_status.py:68-112](file://rdc_tool/daemon/context_status.py#L68-L112)

## IPC 协议基础

守护进程的 IPC 是基于进程内 `multiprocessing.connection` 的本地端口机制。代码抽象为 `Endpoint`：

- Windows 侧使用 named pipe；
- POSIX 侧使用 Unix domain socket；
- 具体格式由 `platform.ipc` 封装，daemon 暴露一个地址字符串，client 通过 `ipc.connect(Endpoint(addr), authkey=token)` 建立连接。

### 认证模型

认证依赖两点：

1. **endpoint 地址**：daemon 监听后将其写入状态文件；只有知道正确路径或 socket 名称的进程才能连接；
2. **HMAC token**：daemon 生成随机 token 并放入状态；client 必须在 `authkey` 中使用完全相同的字节串。

状态文件的 `token` 属于秘密字段，`public_view()` 会过滤掉，避免 CLI JSON 输出泄露认证密钥。

```mermaid
sequenceDiagram
    participant Daemon as "DaemonRuntime"
    participant Endpoint as "本地命名端点"
    participant State as "状态文件"
    participant Client as "IPC client"

    Daemon->>Endpoint: "listen()"
    Endpoint-->>Daemon: "address"
    Daemon->>State: "write {pid, endpoint, token}"
    Client->>State: "读取 {endpoint, token}"
    Client->>Endpoint: "connect(endpoint, authkey=token)"
    Endpoint-->>Client: "authenticated channel"
    Client->>Channel: "send({method, params})"
    Channel-->>Client: "{kind: heartbeat} 或 {result/error}"
```

**图表来源**
- [state.py:213-249](file://rdc_tool/daemon/state.py#L213-L249)
- [client.py:389-449](file://rdc_tool/daemon/client.py#L389-L449)
- [server.py:249-282](file://rdc_tool/daemon/server.py#L249-L282)

### Lease 与 Owner

daemon 启动后会创建 `OwnerLease(state_path, context)`，该 lease 对应 `.owner.lock`。只要 daemon 进程存活，owner lock 就保持；daemon 正常退出时会释放。这样：

- owner 进程崩溃后，OS 会自动回收内核层面的 lease；
- 新的 daemon 可以检测到 owner 不再占用并最终替换；
- owner PID mismatch 意味着状态指向的不再是当前活跃进程。

**小节来源**
- [client.py:389-449](file://rdc_tool/daemon/client.py#L389-L449)
- [ownership.py:28-72](file://rdc_tool/daemon/ownership.py#L28-L72)
- [state.py:213-249](file://rdc_tool/daemon/state.py#L213-L249)

## 请求处理入口

`server.exec()` 是整个业务请求的主要入口。其核心流程如下：

```mermaid
flowchart TD
    Entry["server.exec()<br/>接收 {method, params}"] --> Enqueue["加入 _requests 字典<br/>新建 _ClientChannel"]
    Enqueue --> Heartbeat["启动心跳线程"]
    Heartbeat --> Stream{"exec / clear_context ?"}
    Stream -->|是| Await["等待 daemon 回复或心跳帧"]
    Stream -->|否| Reply["短超时 recv() 直接回复"]
    Await --> Worker["确保 worker 并发送 request"]
    Worker --> Progress{"worker 返回 progress/native_call ?"}
    Progress -->|是| Frame["转发 kind=progress/native_call<br/>更新 active_operation"]
    Progress -->|否| Exit["worker 结束或丢失"]
    Exit --> Result{"有 result 吗？"}
    Result -->|有| Settle["settle(...) 记录 receipt"]
    Result -->|无| Error["WorkerFailure / WorkerUnavailable"]
    Settle --> ChannelReply["回复最终结果"]
    Error --> ChannelReply
    Reply --> End(["关闭连接"])
    ChannelReply --> End
```

### exec 的关键概念

| 概念 | 行为 |
|---|---|
| request receipt | 请求结束时，daemon 记录 outcome：`cancelled`、`terminated` 或 `completed`，用于 cancel 竞争条件后的回溯 |
| queued 状态 | `_ClientChannel.state` 初始为 `queued`，heartbeat 中也会上报；`context status` 返回 `queued_request_ids` |
| streamed methods | `exec` 与 `clear_context` 不走固定超时，而是等待心跳或 daemon 退出 |
| heartbeat gap | 如果 daemon 长时间不发送心跳，客户端认为 daemon 无响应 |
| worker loss | worker 挂掉不会自动中断整个 daemon；daemon 会把 replay sessions 标记为 `requires_restart` |
| single in-flight request | worker 通过 stdin 串行发送请求；取消指令在运行期间也能写入 |

### worker 控制流

worker 是 daemon 的子进程，daemon 通过以下顺序控制它：

1. `_ensure_worker` 判断是否需要新建 worker；
2. worker 启动后写入 worker 状态文件；
3. `exec` 将请求 JSON 写入 worker stdin；
4. worker stdout 推送 progress event 和 native call frame；
5. `cancel` 通过 stdin 控制流发送给正在运行的 worker；
6. worker stderr 会被旋转日志收集，最近栈 dump 片段可能随 worker error 上报。

```mermaid
sequenceDiagram
    participant Channel as "_ClientChannel"
    participant Exec as "server.exec"
    participant Worker as "RuntimeWorkerProcess"
    participant Stdin as "worker stdin"
    participant Stdout as "worker stdout"

    Exec->>Channel: "新建请求通道 + heartbeat"
    Exec->>Exec: "_ensure_worker()"
    Exec->>Stdin: "写入请求 JSON"
    loop "worker 返回事件"
        Stdout-->>Exec: "progress / native_call"
        Exec->>Channel: "frame({kind: progress|native_call,...})"
        Exec->>Exec: "更新 active_operation + last_activity_at"
    end
    Stdout-->>Exec: "请求结果"
    Exec->>Channel: "reply(result) + settle(...)"
```

**图表来源**
- [server.py:249-408](file://rdc_tool/daemon/server.py#L249-L408)
- [server.py:513-589](file://rdc_tool/daemon/server.py#L513-L589)
- [worker.py:120-220](file://rdc_tool/daemon/worker.py#L120-L220)

### 取消与停止

| 操作 | 行为 | 生命周期影响 |
|---|---|---|
| `cancel` | 如果请求仍在队列或未开始，daemon 可直接返回 cancelled；如果 worker 已在执行，则写入 cancel 指令并等待 receipt | 不影响 daemon 本身 |
| `shutdown` | 停止 worker，关闭 listener，设置 `running=False`，然后通过 `os._exit(0)` 释放 owner lease | 整个 daemon 终止 |
| `stop_daemon` | CLI 层多次尝试优雅 shutdown，必要时 kill 进程树 | 面向用户的清理入口 |

**小节来源**
- [server.py:54-148](file://rdc_tool/daemon/server.py#L54-L148)
- [server.py:334-408](file://rdc_tool/daemon/server.py#L334-L408)
- [server.py:513-650](file://rdc_tool/daemon/server.py#L513-L650)
- [client.py:389-479](file://rdc_tool/daemon/client.py#L389-L479)
- [worker.py:200-280](file://rdc_tool/daemon/worker.py#L200-L280)

## 清理与回收

daemon 的生命周期不仅包括进程启动和运行，还包括：

1. stale daemon state；
2. idle lease timeout；
3. owner PID mismatch；
4. worker 失败后的回放隔离；
5. detached client 心跳过期。

### stale daemon state

CLI `cleanup_stale_daemon_states` 的职责是移除“看起来已死但状态文件还在”的残留项。它会遍历状态文件，验证 owner lease 是否可用、进程是否存活、资源是否释放，并对无法确认的 legacy 状态做保守清理。

### idle lease timeout

daemon 内部有两类超时：

- `lease_timeout_seconds`：owner 失去心跳或进程离开后，daemon 应停止；
- `idle_timeout_seconds`：没有 active request 且 owner 不再活动时，daemon 可被回收。

CLI 侧通过 `_state_should_reap` 评估是否需要重取 owner lease；daemon 侧通过 `_prune_clients_locked` 剔除离线的 attached clients，并通过 `owner_lost_should_stop` 决定是否应退出。

### owner PID mismatch

`owner_identity(state)` 返回 `(pid, endpoint, token)` 三元组作为身份指纹。当 daemon 重新启动而 old state 仍被外部观察到时，旧 endpoint/token 不再有效。因此：

- owner process probe 失败；
- endpoint 不再监听；
- HMAC token 不一致；
- daemon 被视为不可信历史。

CLI 通常会把此类问题归类为 `invalid_state`，并要求保留 owner 后再重试或显式清理。

```mermaid
flowchart TD
    Detect["检测状态"] --> Alive{"daemon/owner/worker 存活"}
    Alive -->|否| Stale["视为 stale 守护进程"]
    Alive -->|是| LeaseCheck{"owner lease 是否仍被占用"}
    LeaseCheck -->|是| Keep["保留状态，不启动替代 daemon"]
    LeaseCheck -->|否| IdleCheck{"active_request_count > 0"}
    IdleCheck -->|是| Keep
    IdleCheck -->|否| LastActivity{"距上次活动是否超过 idle_timeout"}
    LastActivity -->|是| ResourceCheck{"是否有未释放资源"}
    ResourceCheck -->|否| Reap["reap / retire state"]
    ResourceCheck -->|是| Keep
    LastActivity -->|否| Keep
```

**图表来源**
- [client.py:429-499](file://rdc_tool/daemon/client.py#L429-L499)
- [ownership.py:28-72](file://rdc_tool/daemon/ownership.py#L28-L72)
- [state.py:227-272](file://rdc_tool/daemon/state.py#L227-L272)

**小节来源**
- [client.py:313-499](file://rdc_tool/daemon/client.py#L313-L499)
- [ownership.py:1-72](file://rdc_tool/daemon/ownership.py#L1-L72)
- [server.py:314-320](file://rdc_tool/daemon/server.py#L314-L320)
- [state.py:227-272](file://rdc_tool/daemon/state.py#L227-L272)

## 错误边界与稳定性

### 结构化错误

项目使用统一的错误包装器，将底层异常转化为具有 `code`、`category`、`message`、`details` 的可追踪对象：

| 错误 | code | 含义 | 恢复建议 |
|---|---|---|---|
| `daemon_owner_unavailable` | `daemon_owner_unavailable` | owner lease 占用中、状态无效或状态发布冲突 | 保留 owner 与状态，重试或显式停止 |
| `daemon_start_lock_timeout` | `daemon_start_lock_timeout` | 同时启动多个 daemon 抢占同一 context | 等待同一 context 完成；不要直接停活 owner |
| `daemon_timeout` | `daemon_timeout` | 控制请求未在预期时间内得到 IPC 回复 | 查看 active_request_count 与 active_operation |
| `daemon_exec_interrupted` | `daemon_lost` / `daemon_unresponsive` | 等待 stream 回复时 daemon 失联或不心跳 | 查询 `context status`，结果状态未知 |
| `worker_unavailable` | 继承自底层 worker 错误 | worker 无法启动或上一个 worker 退出未确认 | 清理 context 后重启 |
| `worker_stuck` / `worker_lost` | `worker_stuck` / `worker_lost` | worker 没有及时回复或被系统杀掉 | 后续请求会创建新 worker，但 replay 需要重启 |

### IPC 断开的影响

- client 在 await streamed reply 时发现连接 EOF 或 OSError，会抛 `daemon_lost`；
- daemon 长时间不发送心跳会抛 `daemon_unresponsive`；
- 这些错误都是“结果未知”，不是“一定失败”；上层必须通过 `context status` 或 queue 中的 receipt 判断真实结局。

### worker 失败后 daemon 是否继续可用

是的。worker 失败不会立即终止 daemon。daemon 的行为是：

1. 将受影响的 persisted session 标记为 `degraded`；
2. 设置 recovery status 为 `requires_restart`；
3. 在工作生命周期记录 worker exit；
4. 下次 exec 尝试重新起 worker；
5. 已存在的 active session 不能再直接使用，必须由上层显式关闭并重开捕获。

这使 daemon 能维持进程级别的调试服务可用性，同时把具体的回放状态隔离出来，避免静默重用损坏的 worker。

**小节来源**
- [client.py:108-165](file://rdc_tool/daemon/client.py#L108-L165)
- [client.py:429-499](file://rdc_tool/daemon/client.py#L429-L499)
- [server.py:488-512](file://rdc_tool/daemon/server.py#L488-L512)
- [server.py:513-589](file://rdc_tool/daemon/server.py#L513-L589)
- [worker.py:15-59](file://rdc_tool/daemon/worker.py#L15-L59)

## 依赖关系分析

### 模块依赖图

```mermaid
graph LR
    CLI["cli.py"] --> Client["daemon.client"]
    CLI --> State["daemon.state"]
    Client --> Ownership["daemon.ownership"]
    Client --> State
    Client --> PlatformIPC["platform.ipc"]
    Server["daemon.server"] --> Ownership
    Server --> WorkerMod["daemon.worker"]
    Server --> State
    Server --> RuntimeState["runtime_state"]
    Server --> ContextStatus["daemon.context_status"]
    ContextStatus --> State
    ContextStatus --> RuntimeWorkerState["runtime_worker_state"]
    WorkerMod --> PlatformProcess["platform.process"]
    WorkerMod --> RuntimePaths["runtime_paths"]
```

**图表来源**
- [cli.py:12-45](file://rdc_tool/cli.py#L12-L45)
- [client.py:8-40](file://rdc_tool/daemon/client.py#L8-L40)
- [server.py:12-31](file://rdc_tool/daemon/server.py#L12-L31)
- [context_status.py:7-18](file://rdc_tool/daemon/context_status.py#L7-L18)
- [worker.py:10-28](file://rdc_tool/daemon/worker.py#L10-L28)

### 耦合度观察

- `state.py` 是最底层的状态定义模块，几乎所有其他 daemon 模块都依赖它；
- `ownership.py` 与 `state.py` 强耦合，负责文件锁和进程所有权；
- `server.py` 是运行时中心，耦合最多，但也承担最重的协调责任；
- `client.py` 是稳定的 API 边界，适合 CLI 和 Agent 调用；
- `worker.py` 专注于 worker 子进程生命周期，尽量不反向调用 daemon 高层逻辑；
- `context_status.py` 是无副作用的观察层，适合作为 diagnostic 入口。

这种分层便于维护者理解：状态模型 → 所有权 → server → worker → client → CLI。

**小节来源**
- [cli.py:12-45](file://rdc_tool/cli.py#L12-L45)
- [client.py:8-40](file://rdc_tool/daemon/client.py#L8-L40)
- [server.py:12-31](file://rdc_tool/daemon/server.py#L12-L31)
- [context_status.py:7-18](file://rdc_tool/daemon/context_status.py#L7-L18)
- [worker.py:10-28](file://rdc_tool/daemon/worker.py#L10-L28)

## 故障排查指南

### “守护进程不存在，请先启动”

现象：CLI 报错提示需先运行 `rdc-tool daemon start`。

原因：状态文件缺失、不完整、token 缺失、endpoint 为空。

处理：

1. 确认未处于另一个正在使用该 context 的进程；
2. 执行 `rdc-tool daemon status`；
3. 若状态存在但不可用，执行 `cleanup`；
4. 再执行 `rdc-tool daemon start`。

相关路径：

- [client.py:389-409](file://rdc_tool/daemon/client.py#L389-L409)
- [state.py:252-272](file://rdc_tool/daemon/state.py#L252-L272)

### daemon 启动锁超时

现象：抛出 `daemon_start_lock_timeout`。

原因：同一 context 有多个 CLI/Agent 同时启动，或某个卡住的进程长期持有 `.start.lock`。

处理：

- 等待同一 context 的启动竞争结束；
- 不要在不确定 owner 时直接删除状态文件；
- 使用 `context status` 定位真实 owner pid；
- 只在确认 owner 退出后清理。

相关路径：

- [client.py:108-165](file://rdc_tool/daemon/client.py#L108-L165)
- [client.py:167-199](file://rdc_tool/daemon/client.py#L167-L199)

### IPC 认证失败或无法连接

现象：client 能读到 endpoint 但连接失败。

常见原因：

- endpoint 不属于当前 daemon；
- token 来自旧 state；
- daemon 已重启并被替代；
- 平台命名管道或 Unix socket 被系统回收。

处理：

1. `context status`；
2. `daemon cleanup`；
3. 重新 start；
4. 对外暴露接口时，总是用最新 state 中的 endpoint/token，不要缓存。

相关路径：

- [client.py:389-449](file://rdc_tool/daemon/client.py#L389-L449)
- [state.py:230-249](file://rdc_tool/daemon/state.py#L230-L249)

### worker 失败但不影响 daemon

现象：`context status` 显示某些 session 处于 `degraded` 或 recovery 要求 restart。

原因：worker 进程消失或无响应，daemon 保护了自身但隔离了已打开的回放。

处理：

- 通过 `rd.core.shutdown` 或工具生命周期关闭受影响的 session；
- 重新打开 capture；
- 不必强行 kill 整个 daemon，除非要停止所有调试服务。

相关路径：

- [server.py:488-512](file://rdc_tool/daemon/server.py#L488-L512)
- [server.py:513-589](file://rdc_tool/daemon/server.py#L513-L589)
- [worker.py:15-59](file://rdc_tool/daemon/worker.py#L15-L59)

## 常见操作流程说明

### 探测守护进程

```text
rdc-tool context status
```

- 不启动 daemon；
- 不启动 worker；
- 若有活 daemon，返回实际上下文信息；
- 若无活 daemon，返回 state file 探测结果；
- 适合在自动化流程中做幂等探测。

**参考实现**
- [cli.py:722-729](file://rdc_tool/cli.py#L722-L729)
- [client.py:463-499](file://rdc_tool/daemon/client.py#L463-L499)
- [context_status.py:68-112](file://rdc_tool/daemon/context_status.py#L68-L112)

### 取消请求

```text
rdc-tool daemon cancel --request-id <req_xxx>
```

处理要点：

- 如果没有 live daemon，返回 `not_found`；
- 如果有 daemon，发送 `cancel` 并走 cancel 专用超时；
- daemon 会将已 settled 的请求记为 receipt，即使 cancel 晚于完成发生，也能返回真实结果；
- 返回 `outcome` 为 `cancelled`、`completed`、`terminated` 或 `not_found`。

**参考实现**
- [client.py:449-463](file://rdc_tool/daemon/client.py#L449-L463)
- [server.py:111-148](file://rdc_tool/daemon/server.py#L111-L148)

### 停止守护进程

```text
rdc-tool daemon stop
```

行为：

- CLI 调用 `stop_daemon`；
- daemon 收到 `shutdown`；
- daemon 尝试停止 worker；
- 关闭 listener；
- 退出进程释放 owner lock；
- CLI 重试若干次，必要时终止进程树。

**参考实现**
- [client.py:479-499](file://rdc_tool/daemon/client.py#L479-L499)
- [server.py:375-408](file://rdc_tool/daemon/server.py#L375-L408)
- [cli.py:1631-1652](file://rdc_tool/cli.py#L1631-L1652)

### CLI → Daemon IPC → server/exec → worker stdin 数据流

```mermaid
sequenceDiagram
    participant CLI as "CLI 进程"
    participant Ensure as "ensure_daemon"
    participant IPC as "IPC 通道"
    participant Server as "server.exec"
    participant Queue as "ClientChannel/Queue"
    participant Worker as "worker stdin"

    CLI->>Ensure: "ensure_daemon(context)"
    Ensure-->>CLI: "state with endpoint + token"
    CLI->>IPC: "connect(endpoint, hmac(token))"
    CLI->>IPC: "send(method='exec', params={operation,args,request_id})"
    IPC->>Server: "分发请求"
    Server->>Queue: "登记 ClientChannel + heartbeat"
    Server->>Server: "_ensure_worker()"
    Server->>Worker: "写入请求 JSON"
    loop "worker 输出进度"
        Worker-->>Server: "progress/native_call"
        Server->>IPC: "frame(kind=progress|native_call)"
    end
    Worker-->>Server: "final result"
    Server->>IPC: "reply(result)"
    IPC-->>CLI: "操作 envelope"
```

**图表来源**
- [cli.py:187-249](file://rdc_tool/cli.py#L187-L249)
- [client.py:389-449](file://rdc_tool/daemon/client.py#L389-L449)
- [server.py:513-589](file://rdc_tool/daemon/server.py#L513-L589)
- [worker.py:200-280](file://rdc_tool/daemon/worker.py#L200-L280)

## 结论

RDC-Tool 守护进程的设计目标是在本地多进程环境中提供可审计、可清理、可重建的调试服务：

- **context 隔离** 是关键契约：同一上下文只能有一个活跃的 daemon、owner、endpoint 和 token；
- **启动路径** 从 CLI 到 `ensure_daemon`、owner lock、new daemon process、endpoint listen、state save，再到 CLI 的 poll-ready；
- **IPC 协议** 依靠本地命名端点与 HMAC token 双重鉴权；client 通过 `ensure_daemon` 自动发现并连接；
- **exec 入口** 把 CLI 调用转成 worker control line，并通过 heartbeat 与 progress/frame 流暴露进度；
- **清理** 由 CLI 的 stale state 清理与 daemon 的 owner/lease/idle 策略共同完成；
- **错误边界** 将进程死亡、IPC 断开、worker 失败区分为 `daemon_lost`、`daemon_unresponsive`、`worker_stuck/lost`，并为 `cancel` 提供 receipt 回执；
- **worker 失败不会杀死 daemon**，但会把受影响会话隔离为需要重启的状态，从而既保持调试服务可用，又避免脏状态复用。

对初学者而言，最重要的是遵循一条简单规则：**每个任务使用明确的 `--daemon-context`**；对有经验的维护者而言，重点应是 owner lease、heartbeat gap、active_operation receipt 以及 worker lifecycle quarantine 这三处最容易破坏一致性的边界。