# 状态持久化与锁机制

<cite>
**本文引用的文件**   
- [daemon/state.py](file://rdc_tool/daemon/state.py)
- [daemon/ownership.py](file://rdc_tool/daemon/ownership.py)
- [daemon/client.py](file://rdc_tool/daemon/client.py)
- [platform/locks.py](file://rdc_tool/platform/locks.py)
- [platform/_posix.py](file://rdc_tool/platform/_posix.py)
</cite>

## 目录
1. [引言](#引言)
2. [项目结构](#项目结构)
3. [核心组件](#核心组件)
4. [架构总览](#架构总览)
5. [详细组件分析](#详细组件分析)
6. [依赖关系分析](#依赖关系分析)
7. [性能考虑](#性能考虑)
8. [故障排查指南](#故障排查指南)
9. [结论](#结论)

## 引言
本文件聚焦 RDC-Tool 中跨进程上下文安全的关键机制：`daemon.state.State`、`Ownership` 与平台文件锁如何共同保证一个上下文中只有一个活跃 daemon、owner 和 worker，并在异常退出、重复启动、客户端连接生命周期以及跨操作系统行为下仍保持一致。文档重点解释 ContextState 字段语义、Snapshot 一致性策略、两类锁的边界、Owner PID 的安全意义、陈旧状态清理路径，以及从 `daemon start` 到 `context status` 的锁与所有权检查序列。

## 项目结构
围绕状态与锁的实现主要分布在四个模块：

| 路径 | 职责 |
|---|---|
| `rdc_tool/daemon/state.py` | ContextState 文件路径、序列化、字段归一化、公开视图、所有者身份识别、保存与清理；提供陈旧状态回收钩子。 |
| `rdc_tool/daemon/ownership.py` | 所有者租赁（`.owner.lock`）、出版锁（`.publish.lock`）、超时错误模型及辅助等待方法。 |
| `rdc_tool/daemon/client.py` | daemon 生命周期管理、启动互斥锁（`.start.lock`）、IPC 请求封装、状态回收、上下文清理、诊断输出。 |
| `rdc_tool/platform/locks.py` | 跨线程与跨进程的基于端口的排他文件锁、持有句柄、超时封装。 |
| `rdc_tool/platform/_posix.py` | POSIX 后端：flock 加锁/解锁、进程生成标识、树杀流程。 |

```mermaid
graph TB
    State["state.py<br/>ContextState 模型、文件路径、归一化、保存"] --> Ownership["ownership.py<br/>.owner.lock 所有者、.publish.lock 出版"]
    Client["client.py<br/>ensure_daemon、cleanup、read_context_status"] --> State
    Client --> Ownership
    PlatformLocks["platform/locks.py<br/>path_lock、HeldLock"] --> Ownership
    PosixBackend["platform/_posix.py<br/>try_lock、unlock、进程生成年份"] --> PlatformLocks
```

图示来源
- [daemon/state.py:1-80](file://rdc_tool/daemon/state.py#L1-L80)
- [daemon/ownership.py:1-72](file://rdc_tool/daemon/ownership.py#L1-L72)
- [daemon/client.py:35-110](file://rdc_tool/daemon/client.py#L35-L110)
- [platform/locks.py:1-105](file://rdc_tool/platform/locks.py#L1-L105)
- [platform/_posix.py:10-40](file://rdc_tool/platform/_posix.py#L10-L40)

章节来源
- [daemon/state.py:1-80](file://rdc_tool/daemon/state.py#L1-L80)
- [daemon/ownership.py:1-72](file://rdc_tool/daemon/ownership.py#L1-L72)
- [daemon/client.py:35-110](file://rdc_tool/daemon/client.py#L35-L110)
- [platform/locks.py:1-105](file://rdc_tool/platform/locks.py#L1-L105)

## 核心组件

### ContextState 模型
ContextState 是 per-context daemon 状态的 JSON 文件记录。它不是简单的数据表，而是一个“内存对象 + 持久快照”的一致性单元，需要同时表达运行时进程、工作进程、客户端、会话与工作区之间的关系。

| 类别 | 关键字段 | 含义 |
|---|---|---|
| 上下文 | `context_id` | 规范化后的上下文标识。 |
| 连接密钥 | `endpoint`、`token` | 守护进程 IPC 地址与 HMAC 式认证密钥。`token` 属于私密字段，不会进入公开视图。 |
| 守护进程 | `pid`、`birth` | 当前守护进程标识；`birth` 防止 PID 复用导致误杀。 |
| 所有者 | `owner_pid`、`owner_birth` | 拥有该状态的 caller/process 标识。没有 owner 时，表示守护进程尚未被某个高层所有者完全登记。 |
| 工作进程 | `worker.pid`、`worker.birth`、`worker.running` | 后台 worker 是否存活及其生命周期标识。 |
| 客户端 | `attached_clients` | 已附加的客户端列表，包括 `client_id`、`pid`、`birth`、`last_heartbeat_at`、`lease_timeout_seconds`。 |
| 请求与工作 | `active_request_count`、`active_operation` | 当前活动请求数与活动操作片段。 |
| 会话与捕获 | `session_id`、`capture_file_id`、`capture_path`、`session_count`、`capture_count` | 当前会话与捕获文件的身份与计数。 |
| UI 视图 | `active_event_id`、`frame_index` | 渲染器当前事件帧等展示信息。 |
| 恢复与后端 | `recovery_status`、`backend` | 会话恢复状态与后端类型。 |
| 生命周期 | `started_at`、`last_activity_at`、`lease_timeout_seconds`、`idle_timeout_seconds` | 启动时间、最后活动时间、租约超时、空闲超时。 |

公开视图通过移除 `token` 等私密密钥对外暴露状态；但内部保存与校验始终访问完整记录。因此，“可见状态”与“可写状态”不是同一对象：调用方只看到去密文副本，保存时需要重新构造并校验原始所有者。

```mermaid
erDiagram
  CONTEXT_STATE {
    string context_id
    string endpoint
    string token
    int pid
    string birth
    int owner_pid
    string owner_birth
    dict active_operation
    dict worker
    list attached_clients
    int active_request_count
    string session_id
    string capture_file_id
    string recovery_status
    string backend
    string started_at
    string last_activity_at
    int lease_timeout_seconds
    int idle_timeout_seconds
  }

  WORKER {
    bool running
    int pid
    string birth
    string binaries_dir
    string pymodules_dir
    string source_manifest
  }

  CLIENT {
    string client_id
    string client_type
    int pid
    string birth
    string attached_at
    string last_heartbeat_at
    int lease_timeout_seconds
  }

  CONTEXT_STATE ||--|| WORKER : "嵌套"
  CONTEXT_STATE ||--o{ CLIENT : "包含"
```

图示来源
- [daemon/state.py:80-170](file://rdc_tool/daemon/state.py#L80-L170)

章节来源
- [daemon/state.py:1-20](file://rdc_tool/daemon/state.py#L1-L20)
- [daemon/state.py:80-199](file://rdc_tool/daemon/state.py#L80-L199)

### Snapshot 语义
状态读取遵循以下原则：

1. **读取路径先取 Snapshot**。`load_state` 会从 JSON 文件读取并执行 `normalize_state`，得到一份完整的上下文状态对象。该快照不绑定任意内存引用。
2. **校验完整性后再使用**。`is_complete` 要求 daemon `pid`、`endpoint`、`token` 均有效；否则视为不可信快照。
3. **更新前重新解析**。保存、清理、退役等操作不会直接修改已经加载的对象，而是再次读取磁盘，比较 `owner_identity`，并以原子方式写入新记录。
4. **诊断输出基于最新快照**。超时与中断诊断会尝试读取最新 state，再结合本地保留的旧 snapshot 说明活动请求与活动操作。
5. **崩溃恢复优先重建，而不是修补内存对象**。当 lock 仍持有或所有者未确认时，应重试或按错误码决策，不应绕过所有权继续写入。

| 场景 | 处理方式 |
|---|---|
| 文件缺失 | 视为无状态或待创建。 |
| JSON 非字典、字段类型异常、overflow | 标记为无效状态。 |
| 所有者身份变化 | 拒绝写入或清理。 |
| 存在 `.owner.lock` 且无人释放 | 默认认为所有者仍占用资源。 |
| RPC 返回的状态 | 替换为 normalized 版本，但保留原 `token`。 |

章节来源
- [daemon/state.py:96-199](file://rdc_tool/daemon/state.py#L96-L199)
- [daemon/client.py:680-720](file://rdc_tool/daemon/client.py#L680-L720)

### 锁文件与死锁防护
系统实现了两层不同范围的锁：

| 锁名称 | 文件名约定 | 作用范围 | 超时策略 |
|---|---|---|---|
| 出版锁 | `*.json.publish.lock` | 对单个 state 文件的写入序列化，由 ownership 模块在 `locked_publication` 内持有。 | 固定短时间超时可重试出版阶段。 |
| 所有者锁 | `*.owner.lock` | 标记某个进程仍作为上下文所有者；进程退出后由 OS 释放。 | 用非阻塞检测判断是否繁忙；必要时等待短暂周期。 |
| daemon 启动锁 | `*.start.lock` | 阻止同一上下文并行启动或停止多个 daemon。 | 全局启动超时，避免长时间死等。 |
| 平台路径锁 | 用户指定的 `Path` | 通用排他锁，底层调用 `try_lock` / `unlock`。 | `timeout=0` 一次性失败，其余情况轮询直至截止时间。 |

平台抽象如下：

```mermaid
flowchart TD
    Start["打开文件路径"] --> ThreadMutex["进程内线程互斥键"]
    ThreadMutex --> TryOS["调用后端 try_lock"]
    TryOS --> Acquired{"获取成功?"}
    Acquired -->|"否"| Wait["轮询直到截止时间"]
    Wait --> TryOS
    Acquired -->|"是"| Section["临界区"]
    Section --> Release["调用 unlock 并关闭文件"]
```

图示来源
- [platform/locks.py:44-90](file://rdc_tool/platform/locks.py#L44-L90)

POSIX 实现使用 `fcntl.flock`，busy 条件映射为 EWOULDBLOCK/EAGAIN/EACCES；Windows 则由 platform 后端封装相应 API（与本文件的跨进程语义一致）。关键点是：锁基于底层端口，而不是仅靠文件名是否存在；文件即使残留，只要句柄关闭，锁就会释放。

```mermaid
classDiagram
    class LockTimeout {
        +Path path
        +string stage
        +float elapsed
        +float timeout
    }

    class HeldLock {
        -BinaryIO _handle
        +bool released
        +release() void
        +try_open(path) HeldLock|None
    }

    class PathLockManager {
        +dict thread_mutexes
        +path_lock(path, timeout, poll_interval) Iterator
    }

    PathLockManager --> LockTimeout : "产生"
    PathLockManager --> HeldLock : "持有底层端口"
```

图示来源
- [platform/locks.py:18-105](file://rdc_tool/platform/locks.py#L18-L105)

### Ownership 与 Owner PID
`owner_pid` 不是纯调试信息，而是所有权的轻量身份标志：

- **所有者身份三元组**：`(daemon.pid, endpoint, token)`。如果三者一致，则认为 state 仍属于同一代守护进程。
- **Owner Lease**：`OwnerLease` 创建时尝试独占取得 `*.owner.lock`；若已被其他进程占有，直接抛出 `DaemonOwnerUnavailable(owner_lock_busy)`。
- **Owner PID 防护**：`ensure_daemon`、`clear_context`、`stop_daemon` 都会检查 `owner_is_busy`；如果没有显式 owner 且目标进程不存在，还可以尝试通过 RPC 将 owner 登记到现有 daemon。
- **进程身份 `(pid, birth)`**：防止同一 PID 被系统重用后误伤新进程。POSIX 端还通过启动 tick 与 boot ID 组合形成更稳定的 `birth`。

| 检查点 | 目的 |
|---|---|
| `owner_is_busy(state_path(ctx), ctx)` | 防止另一个进程正在清理或重启同一个上下文。 |
| `_update_saved_state_from_response` | 禁止用延迟回复覆盖新的所有者或新版本 state。 |
| `owner_lost_should_stop` | 判定 owner 进程退出且超出租约后可被视为不再活动。 |
| `_signal_confirmed` | 发送终止信号前再次核对 `(pid, birth)`。 |

章节来源
- [daemon/ownership.py:11-72](file://rdc_tool/daemon/ownership.py#L11-L72)
- [daemon/state.py:110-170](file://rdc_tool/daemon/state.py#L110-L170)
- [daemon/client.py:680-720](file://rdc_tool/daemon/client.py#L680-L720)
- [platform/_posix.py:82-129](file://rdc_tool/platform/_posix.py#L82-L129)

### 陈旧状态清理
当 daemon 异常退出时，可能出现三种不一致：

1. **state.json 仍存在，但 daemon 进程已退出**。
2. **`*.owner.lock` 仍存在，表示有进程曾声称自己是 owner。**
3. **runtime snapshot 或 worker state 仍指向已退出的进程。**

清理逻辑分层次进行：

```mermaid
flowchart TD
    A["检测到 daemon 死亡或不响应"] --> B["计算 _state_should_reap"]
    B --> C{"存在活客户?"}
    C -->|"是"| D["不 reclaim"]
    C -->|"否"| E{"owner 已退出且超过租约?"}
    E -->|"否"| D
    E -->|"是"| F{"active_request_count > 0 ?"}
    F -->|"是"| D
    F -->|"否"| G{"超过空闲超时?"}
    G -->|"否"| D
    G -->|"是"| H{"还有未释放上下文资源?"}
    H -->|"是"| D
    H -->|"否"| I["调用 clear_state 和 clear_worker_state"]
```

图示来源
- [daemon/client.py:370-460](file://rdc_tool/daemon/client.py#L370-L460)
- [daemon/client.py:540-580](file://rdc_tool/daemon/client.py#L540-L580)
- [daemon/state.py:210-255](file://rdc_tool/daemon/state.py#L210-L255)

CLI 与库层的区别：

| 层级 | 行为 |
|---|---|
| `cleanup_stale_daemon_states` | 扫描 state 文件，尝试安全停止并清理；可能杀死无主进程，删除过期状态文件。 |
| `read_context_status` | **不启动也不清理**，仅以可读模式呈现 state 文件探测结果。 |
| `ensure_daemon` | 发现死守护进程但 owner lock 忙时立即报错，等待 owner 退出后再处理。 |
| `clear_context` | 先尝试正常清除；无法确认 owner 退出且存在未释放资源时保持现状。 |
| 遗留状态迁移 | 专门针对带 `pipe_name` 的旧 state，做严格验证后才允许退役。 |

章节来源
- [daemon/client.py:330-580](file://rdc_tool/daemon/client.py#L330-L580)
- [daemon/client.py:770-894](file://rdc_tool/daemon/client.py#L770-L894)
- [daemon/state.py:201-272](file://rdc_tool/daemon/state.py#L201-L272)

## 架构总览
下图展示从 `daemon start` 到 `context status` 的主要控制流，以及与三类文件的交互：

```mermaid
sequenceDiagram
    participant Caller as "调用者"
    participant Client as "client.ensure_daemon"
    participant Locks as "启动锁 .start.lock"
    participant Owner as "所有者锁 .owner.lock"
    participant State as "state.json"
    participant Daemon as "守护进程"
    participant Status as "read_context_status"

    Caller->>Client: "ensure_daemon(context, owner_pid)"
    Client->>Locks: "acquire(timeout=DAEMON_START_LOCK_TIMEOUT_S)"
    Locks-->>Client: "持有唯一启动权"
    Client->>Owner: "owner_is_busy(state.json)"
    Owner-->>Client: "忙则阻止"
    Client->>Daemon: "spawn(server)"
    Client->>State: "normalize_state + save"
    Client->>Daemon: "ping + status"
    Daemon-->>Client: "返回 updated state"
    Client-->>Caller: "true / false + state"

    Caller->>Status: "context status"
    Status->>State: "load_json_with_status"
    Status->>Daemon: "RPC context_status(若守护进程仍存活)"
    Daemon-->>Status: "result 或 error"
    Status-->>Caller: "只读状态"
```

图示来源
- [daemon/client.py:39-60](file://rdc_tool/daemon/client.py#L39-L60)
- [daemon/client.py:720-900](file://rdc_tool/daemon/client.py#L720-L900)
- [daemon/state.py:145-199](file://rdc_tool/daemon/state.py#L145-L199)
- [daemon/ownership.py:50-72](file://rdc_tool/daemon/ownership.py#L50-L72)

## 详细组件分析

### 守护进程启动流程
启动流程的核心约束是“一次只能启动一个 daemon”，并保证启动期间 state 写入不会被竞争覆盖。

```mermaid
flowchart TD
    S["开始 ensure_daemon"] --> L["获取 .start.lock"]
    L --> E["检查或 load_state"]
    E --> F{"已有完整 state?"}
    F -->|"是"| G{"守护进程存活?"}
    G -->|"是"| H["status RPC + claim_owner"]
    G -->|"否"| I{"owner lock 忙?"}
    I -->|"是"| X["抛出 daemon_owner_unavailable"]
    I -->|"否"| J["清理陈旧状态"]
    F -->|"否"| K{"invalid 或 owner 忙?"}
    K -->|"是"| X
    K -->|"否"| L2["创建 endpoint 与 token"]
    L2 --> M["spawn server"]
    M --> N["写入初始 state"]
    N --> O["轮询 ping 就绪"]
    O --> P{"就绪?"}
    P -->|"否"| Q["kill_tree + 清理或报 owner unavailable"]
    P -->|"是"| R["status RPC + 更新 saved state"]
    R --> T["返回成功"]
```

图示来源
- [daemon/client.py:720-900](file://rdc_tool/daemon/client.py#L720-L900)

关键点：
- `DAEMON_START_LOCK_TIMEOUT_S = 30.0`，每 `0.05` 秒轮询一次。
- 启动锁定的是 state 路径下的 `.start.lock`。
- 守护进程通过 stdin 接收 `token`，避免命令行泄露。
- 首次 readiness 成功后再用 `status` RPC 同步正式状态，并让 response 成为最终 saved state。

章节来源
- [daemon/client.py:39-60](file://rdc_tool/daemon/client.py#L39-L60)
- [daemon/client.py:740-900](file://rdc_tool/daemon/client.py#L740-L900)

### read_context_status 只读路径
`read_context_status` 明确承诺不启动 daemon、不清理资源。其决策顺序是：

1. 读取 state.json。
2. 如果状态不完整或 daemon 不在进程表中，走“仅文件诊断”分支。
3. 否则尝试 RPC `context_status`。
4. RPC 失败或被拒绝时降级为 state file 输出，并在结果中标注错误。

这保证了 `context status` 适合自动化巡检、日志采集与快速故障定位，而不会产生启动风暴。

章节来源
- [daemon/client.py:300-360](file://rdc_tool/daemon/client.py#L300-L360)

### 保存与清理的状态机
`save_state`、`clear_state`、`retire_incomplete_state` 共享一套一致性协议：

```mermaid
flowchart TD
    Enter["进入保存/清理"] --> Read["读取当前 state"]
    Read --> CheckIdentity{"owner_identity(current) == owner_identity(normalized)?"}
    CheckIdentity -->|"否"| OwnerChanged["抛出 state_owner_changed"]
    CheckIdentity -->|"是"| LeaseCheck{"是否需要强制 owner lease?"}
    LeaseCheck -->|"是"| VerifyLease["核对 OwnerLease 与进程 PID"]
    LeaseCheck -->|"否"| AtomicWrite["atomic_write_json"]
    VerifyLease -->|"失败"| LeaseInvalid["抛出 owner 租约问题"]
    VerifyLease -->|"成功"| AtomicWrite
    AtomicWrite --> Exit["返回成功"]
```

图示来源
- [daemon/state.py:210-255](file://rdc_tool/daemon/state.py#L210-L255)

章节来源
- [daemon/state.py:145-272](file://rdc_tool/daemon/state.py#L145-L272)

### 平台差异与安全边界
POSIX 平台的进程标识和树杀逻辑比 “PID alone” 更严密：

- `process_birth` 组合 boot ID 与 Linux 启动 tick，减少 PID 复用风险。
- `_signal_confirmed` 发信号前重新读取 `stat` 并比对出生信息。
- `kill_tree` 区分守护进程自管进程组和共享进程组，后者逐个停止、逐条记录后代，再从叶子向根发出终止信号。

这意味着：

- 文件锁在 Unix/Windows 上都能达到“同一路径跨进程互斥”的效果，但具体系统调用不同。
- 进程身份必须使用 `(pid, birth)`，不能只看 pid。
- daemon 异常退出后，残留文件可能被其它工具视为“忙”，但真正的锁已在 OS 层释放。

章节来源
- [platform/_posix.py:61-169](file://rdc_tool/platform/_posix.py#L61-L169)
- [platform/locks.py:44-105](file://rdc_tool/platform/locks.py#L44-L105)

## 依赖关系分析
```mermaid
graph LR
    State["daemon/state.py"] --> Ownership["daemon/ownership.py"]
    State --> IO["io_utils.atomic_write_json"]
    Client["daemon/client.py"] --> State
    Client --> Ownership
    Client --> PlatformLocks["platform/locks.py"]
    Client --> Process["platform.process"]
    Ownership --> PlatformLocks
    PlatformLocks --> Posix["_posix.py (try_lock/unlock)"]
```

图示来源
- [daemon/state.py:1-40](file://rdc_tool/daemon/state.py#L1-L40)
- [daemon/ownership.py:1-20](file://rdc_tool/daemon/ownership.py#L1-L20)
- [daemon/client.py:15-35](file://rdc_tool/daemon/client.py#L15-L35)
- [platform/locks.py:1-30](file://rdc_tool/platform/locks.py#L1-L30)
- [platform/_posix.py:1-25](file://rdc_tool/platform/_posix.py#L1-L25)

耦合性要点：
- `state.py` 只负责状态结构、持久化和基本所有权元数据。
- `ownership.py` 将锁细节上抛给 `platform.locks`，并向 CLI 暴露统一错误。
- `client.py` 串联两者，同时承担 daemon 生命周期、IPC、诊断和清理。
- 平台抽象使锁、进程探测与销毁能在 Windows 和 POSIX 之间复用。

## 性能考虑
- 启动锁和出版锁都采用“进程内 mutex + 非阻塞系统调用 + 轮询”的模式，避免无限阻塞。
- 短超时用于高频控制通道，长超时用于 daemon 启动和停止。
- `list_daemon_context_ids` 会扫描 `.owner.lock`，属于低频操作，应避免在热路径反复调用。
- 心跳与租约设计降低频繁 GC 时的抖动：只有无活跃客户端、无活动请求、且长时间无活动的状态才进入回收。

章节来源
- [platform/locks.py:44-90](file://rdc_tool/platform/locks.py#L44-L90)
- [daemon/client.py:400-460](file://rdc_tool/daemon/client.py#L400-L460)
- [daemon/state.py:201-230](file://rdc_tool/daemon/state.py#L201-L230)

## 故障排查指南

### 现象：`state_lock_timeout` 或“出版忙”
**典型原因**  
- 另一个调用方正在持有 `.publish.lock`。
- 上一次保存被中断，但没有成功释放出版锁。
- 并发 `save_state`/`clear_state`。

**诊断命令**  
- `rdc-tool daemon status`：查看当前 context 是否处于异常 owner。  
- `rdc-tool context status`：确认是否有活动 daemon。  
- 列出运行时目录中的 `daemon_state*.publish.lock` 与 `daemon_state*.owner.lock`。

**修复步骤**  
1. 等待锁释放；出版锁本身有固定超时。  
2. 若 owner lock 长期占用，先确认相关 daemon 是否仍在运行。  
3. 不要直接删除 lock 文件；应先调用清理或重新启动对应的上下文。  
4. 只有确认进程已退出后，才允许外部工具清理锁。

参考实现位置  
- 出版锁超时：[ownership.py:40-55](file://rdc_tool/daemon/ownership.py#L40-L55)  
- 出版锁上下文：[ownership.py:56-72](file://rdc_tool/daemon/ownership.py#L56-L72)  
- 非阻塞锁检测：[locks.py:44-90](file://rdc_tool/platform/locks.py#L44-L90)

### 现象：`daemon_start_lock_timeout`
**典型原因**  
- 同一上下文多次并发启动。  
- 上一个 `ensure_daemon` 卡在读锁、IPC 就绪等待或初始化阶段。  
- 存在残留 owner lock 或 state 文件，导致启动入口提前失败。

**诊断命令**  
- 查看最近一次的 daemon 启动日志文件。  
- `rdc-tool context status` 看是否已有完整 context。  
- 检查 `daemon_state*.start.lock` 与 `daemon_state*.owner.lock`。

**修复步骤**  
1. 先等待最多约 30 秒的启动锁超时结束。  
2. 不要强行 kill 当前 owner，因为错误消息提示“不要停止活跃 owner”。  
3. 若确实是无主僵尸，先确认进程不存在，再由 `cleanup_stale_daemon_states` 清理。  
4. 重试 `daemon start`。

参考实现位置  
- 启动超时定义：[client.py:41-60](file://rdc_tool/daemon/client.py#L41-L60)  
- 启动锁上下文：[client.py:60-90](file://rdc_tool/daemon/client.py#L60-L90)

### 现象：`daemon_owner_unavailable`
这是一个汇总性分类错误，`code = "daemon_owner_unavailable"`，详细信息中的 `reason` 能指明具体阶段。常见 reason：

| reason | 含义 | 建议 |
|---|---|---|
| `invalid_state` | JSON 非法或缺少必要字段。 | 保留文件供诊断；不要直接删。 |
| `state_owner_changed` | 保存/清理时 owner 身份变化。 | 中止操作，重新读取 state。 |
| `state_owner_unconfirmed` | 缺少显式 owner 且 owner lock 忙。 | 等待 owner 退出或确认进程状态。 |
| `owner_lock_busy` | owner lease 不可获取。 | 等待锁释放或排查旧 daemon。 |
| `owner_exit_unconfirmed` | 原 daemon 看起来死了，但 owner lock 仍未释放。 | 先确认进程退出，再清理。 |
| `response_owner_changed` | 延迟 RPC 返回的 state 与当前 owner 不一致。 | 丢弃旧回复，使用最新版本。 |
| `startup_exit_unconfirmed` | 刚启动的 daemon 未在 readiness 超时内恢复。 | 检查日志，必要时清理临时 state。 |

参考实现位置  
- 错误模型：[ownership.py:11-39](file://rdc_tool/daemon/ownership.py#L11-L39)  
- `ensure_daemon` 多阶段错误：[client.py:720-900](file://rdc_tool/daemon/client.py#L720-L900)  
- 状态保存与清理所有者检查：[state.py:210-255](file://rdc_tool/daemon/state.py#L210-L255)

### 通用排查清单
1. **先运行只读诊断**：`rdc-tool context status` 和 `rdc-tool daemon status`。  
2. **观察哪些锁占用**：state.json、`*.owner.lock`、`*.publish.lock`、`*.start.lock`。  
3. **确认进程生命**：对照 `pid` 与 `birth`，确认对应 daemon、owner、worker 是否还在。  
4. **优先用 API 清理**：使用 `cleanup_stale_daemon_states` 或 `clear_context`，而不是手动删除文件。  
5. **保留现场再删除**：诊断文件包含 `state_path`、`reason`、`recovery_hint`，对远程排查很重要。

章节来源
- [daemon/ownership.py:11-39](file://rdc_tool/daemon/ownership.py#L11-L39)
- [daemon/client.py:41-60](file://rdc_tool/daemon/client.py#L41-L60)
- [daemon/client.py:300-360](file://rdc_tool/daemon/client.py#L300-L360)
- [daemon/client.py:540-894](file://rdc_tool/daemon/client.py#L540-L894)

## 结论
RDC-Tool 的状态与锁机制通过三层保障实现跨进程上下文安全：

1. **ContextState 快照与公开视图分离**，确保敏感连接密钥只在受控路径中使用。
2. **双重排他锁**——`*.owner.lock` 表达所有者，`*.publish.lock` 和 `*.start.lock` 分别保护发布与启动过程。
3. **基于 `(pid, birth)` 的进程身份**和超时重试，把 PID 复用、异常退出和慢启动纳入统一处理。

在实际操作中，应以“先诊断、再确认进程、后使用 API 清理”的顺序解决问题。对于生产环境，应保留 `daemon.log`、state 文件与 lock 文件，并优先根据 `DaemonOwnerUnavailable`、`DaemonStartLockTimeout` 等结构化错误的 details 字段自动指导修复。