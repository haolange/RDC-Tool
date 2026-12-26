# 会话、Context 与状态持久化

<cite>
**本文引用的文件**  
- [docs/session-model.md](file://docs/session-model.md)
- [docs/troubleshooting.md](file://docs/troubleshooting.md)
- [rdc_tool/daemon/server.py](file://rdc_tool/daemon/server.py)
- [rdc_tool/daemon/context_status.py](file://rdc_tool/daemon/context_status.py)
- [rdc_tool/daemon/state.py](file://rdc_tool/daemon/state.py)
- [rdc_tool/daemon/worker.py](file://rdc_tool/daemon/worker.py)
- [rdc_tool/daemon/ownership.py](file://rdc_tool/daemon/ownership.py)
- [rdc_tool/context_snapshot.py](file://rdc_tool/context_snapshot.py)
- [rdc_tool/runtime/live_state.py](file://rdc_tool/runtime/live_state.py)
</cite>

## 目录
1. [引言](#引言)
2. [项目结构与职责边界](#项目结构与职责边界)
3. [核心概念：Context、状态快照与回放会话](#核心概念context回放与会话状态)
4. [系统架构总览](#系统架构总览)
5. [Daemon 所有权与状态持久化](#daemon-所有权与状态持久化)
6. [Worker 生命周期与回放执行](#worker-生命周期与回放执行)
7. [上下文状态、清理与更新的行为边界](#上下文状态清理与更新的行为边界)
8. [进程重启后的恢复语义](#进程重启后的恢复语义)
9. [依赖关系分析](#依赖关系分析)
10. [性能与并发特征](#性能与并发特征)
11. [常见问题与故障排查](#常见问题与故障排查)
12. [结论与最佳实践](#结论与最佳实践)

## 引言

本文件面向 RDC-Tool 的运维者、集成方与测试作者，解释“context → daemon → worker → replay session”这一链路的命名空间隔离、状态持久化与错误恢复机制。它衔接已有设计文档 `docs/session-model.md`，把抽象的生命周期说明落到具体的 state 文件、context snapshot、daemon server、ownership 锁、worker 进程与 live state 实现上。

在阅读时建议遵循三个层次：

| 阅读目标 | 推荐路径 |
|---|---|
| 快速理解 context 能保存什么、谁有权改 | [Core Concepts](#核心概念context回放与会话状态)、[Dependency Analysis](#依赖关系分析) |
| 排查 `daemon_start_lock_timeout`、`state_lock_timeout`、`daemon_owner_unavailable` | [Daemon Ownership with State Files](#daemon-所有权与状态持久化)、[Common Problems and Troubleshooting](#常见问题与故障排查) |
| 分析请求失败后为什么回放需要重启 | [Worker Lifecycle and Replay Execution](#worker-生命周期与回放执行)、[Recovery Semantics on Process Restart](#进程重启后的恢复语义) |

**章节来源**
- [docs/session-model.md:1-122](file://docs/session-model.md#L1-L122)

## 项目结构与职责边界

RDC-Tool 的会话相关代码分布在四个主要层次：

| 位置 | 职责 | 关键产出 |
|---|---|---|
| `rdc_tool/daemon/` | 守护进程进程模型、IPC、owner 锁、状态文件发布、worker 管理 | 每个 context 一个 daemon，持有 owner 锁、endpoint、token、active request 和 worker lifecycle |
| `rdc_tool/context_snapshot.py` | 面向用户与 agent 的上下文快照：notes、focus、preview、last artifacts | 独立于 daemon 的可读可写快照文件 |
| `rdc_tool/runtime/live_state.py` | worker 内进程中运行时对象、session/capture/remote 句柄、服务单例 | live replay controller、事件图、渲染服务等原生资源所在地 |
| `docs/session-model.md` / `docs/troubleshooting.md` | 面向外部使用者的契约与排障说明 | 错误码、恢复流程、行为边界 |

```mermaid
graph TB
    subgraph "调用层"
        CLI["命令行或 Agent<br/>按 --daemon-context 选择命名空间"]
    end

    subgraph "守护进程"
        DServer["DaemonRuntime<br/>owner lease / IPC / 执行串行化"]
        DState["Daemon state.json<br/>endpoint / token / worker pid / active_operation"]
        DOwnership["OwnerLease / locked_publication"]
        DWorker["RuntimeWorkerProcess<br/>子进程入口与帧循环"]
    end

    subgraph "运行期"
        LState["Live RuntimeState<br/>captures / replays / remotes"]
        Snapshot["context_snapshot.json<br/>notes / focus / preview / last_artifacts"]
    end

    subgraph "磁盘与进程标识"
        Locks["启动锁 / 状态发布锁 / owner 锁"]
        Logs["daemon.log / worker.log"]
    end

    CLI --> DServer
    DServer --> DWorker
    DServer --> DState
    DServer --> DOwnership
    DWorker --> LState
    DServer --> Snapshot
    DState --> Locks
    Snapshot --> Locks
    DServer --> Logs
    DWorker --> Logs
```

**图示来源**
- [rdc_tool/daemon/server.py:1-100](file://rdc_tool/daemon/server.py#L1-L100)
- [rdc_tool/daemon/state.py:1-120](file://rdc_tool/daemon/state.py#L1-L120)
- [rdc_tool/daemon/worker.py:1-60](file://rdc_tool/daemon/worker.py#L1-L60)
- [rdc_tool/context_snapshot.py:1-40](file://rdc_tool/context_snapshot.py#L1-L40)
- [rdc_tool/runtime/live_state.py:1-50](file://rdc_tool/runtime/live_state.py#L1-L50)

**章节来源**
- [rdc_tool/daemon/server.py:1-100](file://rdc_tool/daemon/server.py#L1-L100)
- [rdc_tool/context_snapshot.py:1-40](file://rdc_tool/context_snapshot.py#L1-L40)
- [rdc_tool/runtime/live_state.py:1-50](file://rdc_tool/runtime/live_state.py#L1-L50)

## 核心概念：Context、状态快照与回放会话

### Context 的隔离含义

`--daemon-context <id>` 不是“是否启用 daemon”的标志，而是选择持久运行时命名空间；默认值为 `default`。同一 host 上的多个 context 彼此隔离，分别拥有自己的：

- Daemon state JSON 文件和日志；
- Daemon 的 IPC endpoint、owner 锁、state lock 和 publish lock；
- Worker 进程及其 log；
- Session recovery status；
- Preview geometry、notes 与 focus；
- 当前 capture、session、frame index 与 active event id。

命令层面没有隐式“设置当前 context”的操作：列出、查询、更新、清理都显式作用到所选 context；远端句柄也保持 context 局部性，并可通过 `remote_handle_consumed` 明确区分“句柄已转入某个 session 所有权”的状态。

### Context 状态与快照的关系

Context 有两个持久存储面：

| 数据面 | 文件 | 主要维护者 | 典型字段 |
|---|---|---|---|
| **Daemon state** | `daemon_state.json` 或 `daemon_state_<token>.json` | daemon server | pid、birth、endpoint、token、owner_pid、worker.pid/birth、active_request_count、active_operation、worker_lifecycle、recovery_status、session_id、capture_file_id、frame_index 等 |
| **Context snapshot** | `context_snapshot.json` 或 `context_snapshot_<token>.json` | runtime + context_snapshot 模块 | notes、focus、preview、runtime.runtime、remote.remote、last_artifacts、device_transfers、updated_at_ms 等 |

二者并非完全镜像：

- `context_snapshot` 面向用户与 agent，保存 notes、focus、preview、最近 artifact 和设备传输目录等；它通过 `normalize_context_snapshot` 提供默认值和规范化。
- daemon state 是进程间契约与内部健康视图，包含 endpoint、token、attached_clients、active_operation、worker lifecycle 和 worker 元数据。
- live state 是 worker 进程中正在使用的会话对象集合，daemon 会定期同步部分观察字段（如 current session_id、capture_file_id、active_event_id、frame_index、session_count、capture_count、recovery_status、backend）。
- 只读 `context status` 同时读取 context state 和 context snapshot，合并为一份对外报告。

**章节来源**
- [docs/session-model.md:9-54](file://docs/session-model.md#L9-L54)
- [rdc_tool/context_snapshot.py:180-240](file://rdc_tool/context_snapshot.py#L180-L240)
- [rdc_tool/context_snapshot.py:380-522](file://rdc_tool/context_snapshot.py#L380-L522)
- [rdc_tool/daemon/context_status.py:1-112](file://rdc_tool/daemon/context_status.py#L1-L112)

## 系统架构总览

下面的时序图展示一条普通操作的完整链路，以及 daemon 对 worker 执行的串行化保护。

```mermaid
sequenceDiagram
    participant Client as "CLI 或 Agent"
    participant Daemon as "DaemonRuntime"
    participant Worker as "RuntimeWorkerProcess"
    participant Runtime as "live_state / replay executor"
    participant Disk as "state / snapshot / logs"

    Client->>Daemon: 发送操作请求
    alt "需要 worker"
        Daemon->>Worker: ensure_started()
        alt "worker 未运行"
            Worker->>Worker: _spawn()
            Worker-->>Daemon: ready
        end
    end

    Daemon->>Daemon: 获取执行锁（切片等待）
    Daemon->>Worker: exec(operation, args, frames, cancel)
    Worker->>Runtime: dispatch → operations → native call
    Runtime-->>Worker: progress / native_call frames
    Worker-->>Daemon: 响应结果或错误

    opt "成功"
        Daemon->>Disk: 刷新 state、清除 active_operation
    else "失败或未知结果"
        Daemon->>Disk: mark requires_restart / record lifecycle
        Worker-->>Daemon: lost / stuck / failed envelope
    end

    Daemon-->>Client: ok.result 或 canonical_error
```

**图示来源**
- [rdc_tool/daemon/server.py:600-772](file://rdc_tool/daemon/server.py#L600-L772)
- [rdc_tool/daemon/worker.py:340-456](file://rdc_tool/daemon/worker.py#L340-L456)
- [docs/session-model.md:66-122](file://docs/session-model.md#L66-L122)

## Daemon 所有权与状态持久化

### Owner Lease 与 Endpoint

每个 daemon 对所属 context 的所有权使用独占 `owner.lock` 文件表示，直到守护进程退出才释放。owner lease 在守护进程整个生命周期中被保留，包括监听器关闭、worker 销毁和 Python 解释器关闭阶段。这是为了防止守护进程退出过程中被另一个 process 替换掉 owner。

daemon 的公开属性通过 `public_view(state)` 暴露，同时从返回结构里剔除 `token`。因此状态文件中应始终包含 endpoint 和 HMAC challenge token，但公开输出和日志中不应携带 token。

daemon 还记录：

- `pid`、`birth`：daemon 自身进程身份；
- `owner_pid`、`owner_birth`：取得 owner 的所有者进程身份；
- `endpoint`：本机 IPC 地址；
- `token`：连接认证密钥；
- `lease_timeout_seconds`、`idle_timeout_seconds`；
- `attached_clients`、`active_request_count`、`active_operation`；
- `worker_lifecycle`：最多保留最近 16 条 worker 启动与退出记录。

**章节来源**
- [rdc_tool/daemon/server.py:1-100](file://rdc_tool/daemon/server.py#L1-L100)
- [rdc_tool/daemon/server.py:200-290](file://rdc_tool/daemon/server.py#L200-L290)
- [rdc_tool/daemon/ownership.py:1-72](file://rdc_tool/daemon/ownership.py#L1-L72)
- [rdc_tool/daemon/state.py:80-160](file://rdc_tool/daemon/state.py#L80-L160)

### 状态发布序列化

daemon state 通过 `save_state` 写入。发布过程受 `locked_publication` 保护的 `.publish.lock`，并以 `PUBLICATION_LOCK_TIMEOUT_S=5.0` 和 `POLL_INTERVAL=0.01` 重试。写入前会校验现有状态中的 owner identity（pid、endpoint、token），如果不一致则拒绝；若没有有效 owner lease 且当前 owner 仍占锁，则报告 `owner_lock_busy`。

这样做的目的是让“同一 owner 原子替换旧状态”，而不是允许多个 daemon 竞争写入形成分裂文件。

| 场景 | 行为 |
|---|---|
| 新 daemon 启动并获得 owner lease | 可安全写入该 context 的 daemon state |
| 新 daemon 未获得 owner lease | `owner_lock_busy` 或 `state_owner_changed` |
| 守护进程重启后状态存在但未过期 | 不会直接覆盖；除非当前 owner lease 匹配 |
| 写入时其他写入方仍然持 publish lock | `state_publication_busy` / `state_lock_timeout` |
| 删除状态时 owner lock 仍存在 | `owner_lock_busy`；须先确认真正清理完成 |

**章节来源**
- [rdc_tool/daemon/state.py:200-272](file://rdc_tool/daemon/state.py#L200-L272)
- [rdc_tool/daemon/ownership.py:20-72](file://rdc_tool/daemon/ownership.py#L20-L72)

### 启动锁与状态锁

`docs/session-model.md` 明确区分两种锁：

| 锁 | 超时 | 目的 |
|---|---:|---|
| **daemon start lock** | 单调 30 秒截止时间 | 串行化跨 CLI 进程的 daemon 启动检查、创建与就绪发布 |
| **state file lock**（持久化 context 状态与快照） | 10 秒截止 | 防止并发写入互相破坏 |

启动锁不替代运行时操作串行化；它仅约束一次 daemon 生命周期前的上下文级临界区。两者均使用非阻塞轮询方式重试，并在获取失败后抛出相应的 timeout 错误。

**章节来源**
- [docs/session-model.md:47-65](file://docs/session-model.md#L47-L65)
- [docs/troubleshooting.md:61-80](file://docs/troubleshooting.md#L61-L80)

### 示例 Daemon State 结构

下面给出基于实际实现的字段描述型示例，用于帮助识别真实 `daemon.state` 的结构。注意不要据此判断任意历史版本都有全部字段；schema 由 `load_state`、`normalize_state` 和 `is_complete` 共同定义。

```jsonc
{
  "context_id": "default",
  "endpoint": "unix:/run/user/1000/.../.rdc-tool-daemon",
  "token": "<只存在于私有 state 文件中的连接密钥>",
  "pid": 12345,
  "birth": "<当前 daemon 进程的 OS 诞生标记>",
  "started_at": "2026-11-30T12:00:00+00:00",
  "last_activity_at": "2026-11-30T12:05:00+00:00",
  "owner_pid": 1001,
  "owner_birth": "<owner 进程的身份>",
  "lease_timeout_seconds": 120,
  "idle_timeout_seconds": 900,
  "attached_clients": [],
  "active_request_count": 0,
  "active_operation": {
    "trace_id": "",
    "operation": "",
    "stage": "",
    "message": "",
    "native_call": {},
    "started_at_ms": 0,
    "updated_at_ms": 0,
    "last_progress_ms": 0
  },
  "worker_lifecycle": [],
  "session_id": "",
  "capture_file_id": "",
  "capture_path": "",
  "active_event_id": 0,
  "frame_index": 0,
  "session_count": 0,
  "capture_count": 0,
  "recovery_status": "idle",
  "backend": "local",
  "worker": {
    "running": false,
    "pid": 0,
    "birth": "",
    "binaries_dir": "",
    "pymodules_dir": "",
    "source_manifest": ""
  }
}
```

此文件是私有文件，权限策略要求 daemon 拥有的 token 不出现在公开输出、CLI 结果或日志中。

**章节来源**
- [rdc_tool/daemon/state.py:1-120](file://rdc_tool/daemon/state.py#L1-L120)
- [rdc_tool/daemon/state.py:140-200](file://rdc_tool/daemon/state.py#L140-L200)
- [rdc_tool/daemon/server.py:200-240](file://rdc_tool/daemon/server.py#L200-L240)

## Worker 生命周期与回放执行

### Worker 生命周期状态机

```mermaid
stateDiagram-v2
    [*] --> Stopped
    Stopped --> Starting : "ensure_started()"
    Starting --> Running : "ready"
    Starting --> Failed : "startup_error / not ready"
    Running --> Terminating : "stop / terminate_stuck / unexpected eof"
    Running --> WaitingReply : "request() wait loop"
    WaitingReply --> Running : "progress / native_call"
    WaitingReply --> Terminating : "eof before reply"
    WaitingReply --> Running : "response received"
    Terminating --> Running : "restart by next request"
    Terminating --> Stopped : "no worker handle"
    Failed --> Stopped : "lost worker handle"
```

关键点如下：

1. **Startup**: daemon 不直接加载 RenderDoc，而是启动子进程 `RuntimeWorkerProcess`，并通过 stdout/STDIN 协议等待 `ready`。
2. **Healthy run**: worker 在同一 event loop 和 replay executor 中处理请求；所有阻塞原生调用经由 `native_calls` 进入 worker，并由 daemon 看门狗检测无进展。
3. **Cancel path**: 取消是控制行，通过独立 stdin 线程写入；请求任务在下一个原生调用边界检查取消事件。取消本身不立即中断原生调用。
4. **Unknown outcome**: worker 丢失或无回复时，daemon 不重试原始请求，因为无法知道 mutation 是否已经生效。
5. **Restart**: 新 worker 总是先把持久化的 replay session 标记为 `requires_restart`，然后重新打开 capture 成为新的可选路径；现有 live replay controller 不被静默复用。

**图示来源**
- [rdc_tool/daemon/worker.py:200-340](file://rdc_tool/daemon/worker.py#L200-L340)
- [rdc_tool/daemon/worker.py:340-456](file://rdc_tool/daemon/worker.py#L340-L456)
- [rdc_tool/daemon/server.py:330-560](file://rdc_tool/daemon/server.py#L330-L560)
- [docs/session-model.md:88-122](file://docs/session-model.md#L88-L122)

### Fatal Error、Stuck Detection 与 Live State 的关系

daemon 对 worker 的错误分类很重要：

| 错误类型 | 触发条件 | daemon 行为 | 对回放的影响 |
|---|---|---|---|
| `worker_stuck` | 看门狗判定长时间无进展，或取消后 10 秒仍未收敛 | 终止 worker，保留 stderr tail，记录 lifecycle | 所属 replay session 隔离为 `requires_restart` |
| `worker_lost` | worker 提前 EOF 或进程退出 | 不重试请求，停止自有 worker | 同样隔离 replay session |
| `worker_request_failed` | 无效帧、stdin 写入失败、worker 返回错误信封 | 可能因未知结果而清理 worker | 根据失败阶段决定是否需要重启 replay |
| `operation_cancelled` | 请求在排队或运行中被取消 | 通常保留 worker 可用 | 已完成原生调用不回滚，回放不一定重置 |

worker 的生命周期历史会被追加至 daemon state：

```jsonc
{
  "event": "started|exited",
  "pid": 999,
  "start_generation": "<worker birth>",
  "at_ms": 1700000000000,
  "reason": "...",
  "code": "worker_stuck|worker_lost|worker_request_failed",
  "exit_confirmed": true,
  "trace_id": "wrk_1|trc_xxx",
  "request_id": "...",
  "stack_log": {
    "path": "<worker log path>",
    "tail": "最后一次栈转储或尾部日志，限制长度"
  }
}
```

这与 `docs/session-model.md` 的描述一致：daemon 保存最近 16 条 worker 启动与退出记录，每个隔离 session 的 `worker_exit` 记录退出身份、原因、trace/request id 和栈日志开头。

**章节来源**
- [rdc_tool/daemon/server.py:300-380](file://rdc_tool/daemon/server.py#L300-L380)
- [rdc_tool/daemon/server.py:500-600](file://rdc_tool/daemon/server.py#L500-L600)
- [rdc_tool/daemon/worker.py:320-456](file://rdc_tool/daemon/worker.py#L320-L456)
- [docs/session-model.md:100-122](file://docs/session-model.md#L100-L122)

## 上下文状态、清理与更新的行为边界

### 只读 `context status`

`context status` 是幂等只读操作：

- 读取 daemon state、context state、context snapshot、worker state。
- 解析 sessions、captures 和 recovery statuses。
- 聚合 `session_locator`（rdc_path、session_id、frame_index、active_event_id）。
- 展示 preview、notes、focus。
- 显示队列中未开始的请求 ID。
- **不写状态文件、不启动 worker、不触发 activity touch**。

当 daemon 存活时，CLI 通过 daemon 的 `context_status` 方法读取；当没有存活 daemon 时，CLI 直接从状态文件探测 `(pid, birth)`，但仍不会启动任何进程。

```mermaid
flowchart TD
    A["读取 context status"] --> B{"有存活的 daemon？"}
    B -->|"是"| C["读取 daemon state<br/>探测 worker 身份<br/>计算 queued_request_ids"]
    B -->|"否"| D["读取 state.json / worker_state.json<br/>daemon 状态记为 absent/unknown"]
    C --> E["加载 context_state 与 context_snapshot"]
    D --> E
    E --> F["合并 sessions、sessions[].recovery.requires_restart<br/>preview、notes、focus、session_locator"]
    F --> G["返回报告，不写磁盘"]
```

**图示来源**
- [rdc_tool/daemon/context_status.py:1-112](file://rdc_tool/daemon/context_status.py#L1-L112)
- [docs/session-model.md:16-33](file://docs/session-model.md#L16-L33)

### `context update`

`context update` 只能修改 `USER_CONTEXT_KEYS`：

| 允许键 | 含义 |
|---|---|
| `notes` | 人类可读记录，适合 agent 诊断备注 |
| `focus_pixel` | 像素焦点 |
| `focus_resource_id` | 资源焦点 |
| `focus_shader_id` | 着色器焦点 |

任何不在用户键集合中的键，如果是 `RUNTIME_OWNED_KEYS`（例如 `session_id`、`capture_file_id`、`frame_index`、`active_event_id`、`preview`、`backend_type`），会被拒绝；其他未知键直接报不支持。这防止使用者伪造实时回放位置。

更新后 snapshot 会带上新的 `updated_at_ms`。

**章节来源**
- [rdc_tool/context_snapshot.py:20-40](file://rdc_tool/context_snapshot.py#L20-L40)
- [rdc_tool/context_snapshot.py:480-522](file://rdc_tool/context_snapshot.py#L480-L522)

### `context clear` 与重启 requirement

`context clear` 的作用比“删文件”更严格：

1. 在 daemon 执行锁定和执行序列内发起；
2. 通过 worker 调用 `clear_context`；
3. 如果 worker 成功，daemon 会清空本地状态中的 session_id、capture_file_id、capture_path、active_event_id、frame_index、session_count、capture_count、recovery_status、backend 和 active_operation；
4. 成功后才删除该 context 的 state/snapshot 文件；
5. 它释放 replay、preview、remote 与快照状态，但不停止 daemon 或 worker。

由于 worker 可能被杀死或卡死，清理路径必须处理 `WorkerFailure` 和 `WorkerUnavailable`，不能假设“清除了状态就等价于释放了原生资源”。这也是为何 `docs/troubleshooting.md` 强调：不要手动删除状态文件绕过 cleanup，要拿到成功回执并继续执行 `daemon stop`。

什么时候要求重启 replay session？只要以下任一情况发生，就必须显式关闭并重新打开捕获：

- 所属 session 的 recovery 状态被标记为 `requires_restart`；
- 发生了 worker 丢失、卡死或未知结果，并且回放控制器已被隔离；
- 上一个 worker 的退出身份不可信，但回放曾处于活跃态；
- 旧的 live session 过期清理失败，返回 `stale_session_requires_restart`。

`rd.session.clear_context` 成功时才会移除持久状态；否则应优先查看 error details 中的 `cleanup_reason_code` 和 `cleanup_errors`。

**章节来源**
- [docs/session-model.md:24-54](file://docs/session-model.md#L24-L54)
- [docs/troubleshooting.md:18-40](file://docs/troubleshooting.md#L18-L40)
- [rdc_tool/daemon/server.py:700-850](file://rdc_tool/daemon/server.py#L700-L850)
- [rdc_tool/context_snapshot.py:480-522](file://rdc_tool/context_snapshot.py#L480-L522)

## 进程重启后的恢复语义

### State 恢复原则

RDC-Tool 的恢复语义可以概括为：**持久状态记录过曾经发生的事，但不自动恢复原生回放句柄。**

具体表现：

1. **Context snapshot** 恢复 user-facing 视角：notes、focus、preview、last_artifacts、recent runtime 观察。
2. **Context state** 恢复 driver/session 定位信息：current capture、current session、frame/index/event、sessions、backends、worker history。
3. **Live state** 只存在于 worker 进程内存；worker 进程重启后，原有的 live replay controller 不再有效。
4. **Recovery status** 是中间状态，不是成功证据：标记为 `degraded` 或 `requires_restart` 意味着消费者不得签发成功证明。
5. **Worker exit 信息** 被持久化到受影响 session 的 `recovery.worker_exit`，以便后续清理或重建能够核验旧 worker。
6. 只有“旧 worker 退出身份可核实、没有活动 replacement、远程归属可确认”等情况，清理工作流才允许继续回收；否则保持隔离直至人工干预。

### Process Restart 后的三阶段

```mermaid
flowchart TD
    A["进程异常退出或 worker 丢失"] --> B["下一个请求进入 _ensure_worker"]
    B --> C["发现前一 worker 不再正常"]
    C --> D["_mark_replay_requires_restart<br/>sessions[] 设为 degraded + requires_restart"]
    D --> E["保存 context state"]
    E --> F["启动新 worker"]
    F --> G["新 worker 不恢复旧 live session"]
    G --> H["应用方显式关闭旧 capture / 打开新的 replay"]
```

**图示来源**
- [rdc_tool/daemon/server.py:330-520](file://rdc_tool/daemon/server.py#L330-L520)
- [docs/session-model.md:100-112](file://docs/session-model.md#L100-L112)
- [docs/troubleshooting.md:41-60](file://docs/troubleshooting.md#L41-L60)

### 示例 Context Snapshot 结构

context snapshot 是用户可见状态的主要载体之一。基于 `default_context_snapshot` 与 `normalize_context_snapshot`，其结构可描述为：

```jsonc
{
  "context_id": "default",
  "backend": "local",
  "runtime": {
    "session_id": "",
    "capture_file_id": "",
    "frame_index": 0,
    "active_event_id": 0,
    "backend_type": "none"
  },
  "remote": {
    "state": "none",
    "remote_id": "",
    "origin_remote_id": "",
    "endpoint": "",
    "consumed_by_session_id": "",
    "active_session_ids": [],
    "origin_context_id": "",
    "context_locality": "strict",
    "reuse_policy": "must_reconnect",
    "transport": "",
    "requested": {},
    "options": {},
    "bootstrap": {},
    "device_serial": ""
  },
  "focus": {
    "pixel": null,
    "resource_id": "",
    "shader_id": ""
  },
  "notes": "",
  "last_artifacts": [],
  "preview": {
    "enabled": false,
    "state": "disabled",
    "view_mode": "active_event",
    "bound_session_id": "",
    "bound_capture_file_id": "",
    "bound_event_id": 0,
    "backend": "local",
    "recovered_from_session_id": "",
    "rebind_count": 0,
    "last_error": "",
    "display": {
      "output_slot": null,
      "texture_id": "",
      "texture_format": "",
      "framebuffer_extent": {"width": 0, "height": 0},
      "viewport_rect": null,
      "scissor_rect": null,
      "effective_region_rect": null,
      "region_marker_mode": "none",
      "window_rect": {"width": 0, "height": 0},
      "fit_mode": "fit_with_screen_cap",
      "screen_cap_ratio": 0.5
    },
    "updated_at_ms": 1700000000000
  },
  "device_transfers": [],
  "updated_at_ms": 1700000000000
}
```

需要注意：daemon status 和 `context_status` 会从这个快照中取出 `preview`、`notes`、`focus` 展示给用户；但是这些字段不等同于 live state，也不代表原生预览窗口一定正常。

**章节来源**
- [rdc_tool/context_snapshot.py:180-240](file://rdc_tool/context_snapshot.py#L180-L240)
- [rdc_tool/context_snapshot.py:380-460](file://rdc_tool/context_snapshot.py#L380-L460)
- [rdc_tool/daemon/context_status.py:40-112](file://rdc_tool/daemon/context_status.py#L40-L112)

## 依赖关系分析

```mermaid
classDiagram
    class DaemonRuntime {
        +string daemon_context
        +int owner_pid
        +float lease_timeout_seconds
        +float idle_timeout_seconds
        +dict state
        -RuntimeWorkerProcess worker
        -OwnerLease owner_lease
        +_context_status() dict
        +_status_payload() dict
        +publish(event) void
        +native_call(frame) void
        +_ensure_worker() RuntimeWorkerProcess
        +_mark_replay_requires_restart(message) bool
        +_request_worker(method, params) dict
        +_run_exec(operation, args) dict
        +_run_clear_context(channel) dict
    }

    class RuntimeWorkerProcess {
        +string context_id
        +bool is_running()
        +previous_identity() ProcessIdentity
        +snapshot() dict
        +ensure_started() void
        +send_cancel(request_id) bool
        +request(method, params, no_progress_s, frames) dict
        +terminate_stuck(reason, since) WorkerFailure
        +terminate_running(reason) void
        +stop() void
    }

    class OwnerLease {
        +Path path
        +bool closed
        +close() void
    }

    class ContextSnapshot {
        +load_context_snapshot(context) dict
        +save_context_snapshot(payload, context) dict
        +update_user_context(snapshot, key, value) dict
        +merge_recent_artifacts(snapshot, artifacts) dict
    }

    class LiveRuntimeState {
        +Dict captures
        +Dict replays
        +Dict remotes
        +set previews
        +set restored_shader_sessions
    }

    DaemonRuntime --> RuntimeWorkerProcess : "启动/调度/终止"
    DaemonRuntime --> OwnerLease : "持有 owner lock"
    DaemonRuntime --> ContextSnapshot : "读写 notes/preview/focus"
    RuntimeWorkerProcess --> LiveRuntimeState : "运行时原生资源"
```

**图示来源**
- [rdc_tool/daemon/server.py:1-120](file://rdc_tool/daemon/server.py#L1-L120)
- [rdc_tool/daemon/server.py:300-560](file://rdc_tool/daemon/server.py#L300-L560)
- [rdc_tool/daemon/worker.py:60-160](file://rdc_tool/daemon/worker.py#L60-L160)
- [rdc_tool/context_snapshot.py:380-522](file://rdc_tool/context_snapshot.py#L380-L522)
- [rdc_tool/runtime/live_state.py:120-180](file://rdc_tool/runtime/live_state.py#L120-L180)

### 耦合与风险点

| 组件关系 | 耦合强度 | 设计要点 |
|---|---:|---|
| daemon → worker | 高 | daemon 负责启动、心跳、取消、卡住检测、未知结果隔离；worker 负责请求转发、帧解码、进度推进 |
| daemon → ownership | 高 | owner lock 决定哪个 daemon 有权写 state；publish lock 串行化写入 |
| daemon → context_snapshot | 中 | snapshot 是用户友好视图，但不应被视为 live state 的唯一事实 |
| worker → live_state | 高 | live state 中的 capture/replay/remote 句柄必须由 worker 生命周期持有 |
| context_status → state files | 低 | 只读；使用原子替换保证读到一致版 |
| owner_lost → daemon stop | 中 | 丢失 owner 不等于主动停止；daemon stop 仍要求资源释放 |

## 性能与并发特征

### 执行串行化

daemon 使用 `_exec_lock` 串行化执行。对于排队中的请求，它每 `EXEC_LOCK_SLICE_S` 检查一次取消事件，因此取消不会一直占用执行锁。一旦进入执行体，daemon 会增加 `active_request_count`，设置 `active_operation`，并把进度和 native call frame 发布到 state，再调用 worker。

| 特性 | 实现 |
|---|---|
| 执行锁粒度 | 单个 daemon context |
| 队列取消 | 每次锁等待切片中轮询 cancel event |
| active operation | 记录 operation、stage、message、native_call、timestamps |
| 多客户端 | 通过 `attached_clients` 与 heartbeat，结合 lease 超时裁剪僵尸客户端 |

**章节来源**
- [rdc_tool/daemon/server.py:660-772](file://rdc_tool/daemon/server.py#L660-L772)
- [rdc_tool/daemon/server.py:240-290](file://rdc_tool/daemon/server.py#L240-L290)

### I/O 与日志

- daemon 与 worker 都采用有限旋转日志；daemon.log 与 worker.log 默认当前文件加一代，每个约 2 MiB。
- daemon 把 `active_operation.native_call` 放在 state 中，避免每次 native call frame 都落盘。
- worker stderr 在守护进程内收集尾部和栈转储片段，完整内容在 worker log 中。

### 回滚与原生调用语义

取消不占用执行锁，但也不中断原生调用。取消只在原生调用边界生效，并且已完成的原生调用不回滚。这是为了正确反映不可中断的原生操作成本；代价是取消可能需要最多 10 秒收敛，否则会作为 `cancel_unsettled` 视为 worker 卡住。

**章节来源**
- [docs/session-model.md:100-120](file://docs/session-model.md#L100-L120)
- [rdc_tool/daemon/worker.py:340-456](file://rdc_tool/daemon/worker.py#L340-L456)

## 常见问题与故障排查

### 锁与启动超时

| 现象 | 可能原因 | 建议做法 |
|---|---|---|
| `daemon_start_lock_timeout` | 同一 context 另有进程在创建或启动 daemon；或状态锁竞争持续超过 30 秒 | 等待现有启动完成；不要删除启动锁文件或状态文件 |
| `state_lock_timeout` | 另一写入方持有 state 或 snapshot 锁超过 10 秒 | 等待并发写入完成，不使用强制删除锁的方式绕过去 |
| `owner_lock_busy` | 目标 context 的 owner 锁仍被持有 | 确认现有 owner 是否真的存活；若非预期，应先 clear/stop 并确认进程退出 |
| `state_publication_busy` | publish.lock 长期未被释放 | 检查是否有卡住的 daemon 或异常状态写流程 |

参考：

- [docs/session-model.md:47-65](file://docs/session-model.md#L47-L65)
- [docs/troubleshooting.md:61-80](file://docs/troubleshooting.md#L61-L80)
- [rdc_tool/daemon/ownership.py:20-72](file://rdc_tool/daemon/ownership.py#L20-L72)
- [rdc_tool/daemon/state.py:230-272](file://rdc_tool/daemon/state.py#L230-L272)

### Owner 丢失与 Daemon 不可用

`daemon_owner_unavailable` 表示无法确认 context 的 owner。常见分支包括：

- `invalid_state`：state 不完整或格式无效；
- `owner_lock_busy`：.owner.lock 仍存在；
- `owner_lease_closed`；
- `state_owner_changed`：写入时检测到不同 owner identity；
- `state_owner_unconfirmed`：缺少 owner lease 且仍有 owner lock；
- `state_publication_busy`；
- `legacy_state_identity_unconfirmed` / `legacy_state_resources_unconfirmed`：旧状态尚不可安全退役。

此时不应轻易删除 state 文件。正确流程是：

1. 使用只读 `context status` 确定记录中的 daemon、worker 和 resource 状态；
2. 确认原 owner 已退出；
3. 通过受控路径执行 `context clear` 与 `daemon stop`；
4. 仅在确认资源释放后，再启动新的 daemon。

**章节来源**
- [rdc_tool/daemon/ownership.py:10-35](file://rdc_tool/daemon/ownership.py#L10-L35)
- [rdc_tool/daemon/state.py:160-200](file://rdc_tool/daemon/state.py#L160-L200)
- [docs/troubleshooting.md:61-80](file://docs/troubleshooting.md#L61-L80)

### Worker 卡死、丢失与未知结果

| 错误 | 含义 | 恢复动作 |
|---|---|---|
| `worker_stuck`，reason=`no_progress` | 在看门狗预算内无任何进度帧 | 检查 `details.stack_log.path` 与 `last_progress.native_call`；增大 `--no-progress-ms`，不调用重试碰运气 |
| `worker_stuck`，reason=`cancel_unsettled` | 取消后原生调用 10 秒未收敛 | 同上一条，并按需调大预算 |
| `worker_lost` | worker 在回复前退出 | 检查 fatal error 或信号相关的 worker.log |
| `worker_request_failed` | 帧无效、请求失败或 worker 内部报错 | 属于未知结果，不要重发原始请求；确认后决定是否重开 replay |

无论哪类错误，daemon 都会将所属 replay session 标记为 `requires_restart`；消费者必须先通过 `rd.capture.close_replay` 和重新打开 capture 恢复。

**章节来源**
- [rdc_tool/daemon/server.py:520-600](file://rdc_tool/daemon/server.py#L520-L600)
- [rdc_tool/daemon/worker.py:340-456](file://rdc_tool/daemon/worker.py#L340-L456)
- [docs/troubleshooting.md:41-60](file://docs/troubleshooting.md#L41-L60)

## 结论与最佳实践

1. **不要把 context snapshot 当作 live state**。snapshot 是用户侧观察面，live replay controller 存在于 worker 进程中的 live state；进程重启后必须显式恢复。
2. **永远先查只读状态，再尝试修复**。`rdc-tool context status` 不会启动 daemon、worker 或回放会话。
3. **替换 daemon owner 时必须确认进程退出**。状态文件缺失不等于进程退出；状态合法但 owner lock 忙也不等于 owner 已失效。
4. **遇到 worker 失败时不要静默重试**。daemon 对未知结果采用保守策略：不重新提交请求、隔离回放、要求显式恢复。
5. **清理前先取回成功回执**。`context clear` 是资源释放的关键契约，不能只删除状态文件。
6. **调整取消与进度超时要谨慎**。`--no-progress-ms` 上限为 3,600,000ms；它不应替代真实的宿主资源超时，也不能被用作无限等待。
7. **诊断时区分三层日志**：daemon log、worker log 和 worker state stack log 尾部。完整 worker 日志通常比 daemon 状态中的 `active_operation` 更能说明原生调用停在哪里。

通过这些约定，RDC-Tool 可以把多进程、原生句柄、RPC、文件系统锁和用户注解统一在一个 context 下，同时避免在崩溃、锁竞争或 worker 意外退出后产生虚假的“已成功回放”证据。