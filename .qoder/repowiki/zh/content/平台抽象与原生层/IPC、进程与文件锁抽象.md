# IPC、进程与文件锁抽象

<cite>
**本文引用文件**   
- [platform/ipc.py](file://rdc_tool/platform/ipc.py)
- [platform/_posix.py](file://rdc_tool/platform/_posix.py)
- [platform/_windows.py](file://rdc_tool/platform/_windows.py)
- [daemon/server.py](file://rdc_tool/daemon/server.py)
- [daemon/client.py](file://rdc_tool/daemon/client.py)
- [io_utils.py](file://rdc_tool/io_utils.py)
- [platform/process.py](file://rdc_tool/platform/process.py)
- [platform/locks.py](file://rdc_tool/platform/locks.py)
- [runtime_worker_state.py](file://rdc_tool/runtime_worker_state.py)
- [tests/test_platform_ipc.py](file://tests/test_platform_ipc.py)
- [tests/test_platform_process.py](file://tests/test_platform_process.py)
- [tests/test_platform_locks.py](file://tests/test_platform_locks.py)
- [tests/test_daemon_start_lock.py](file://tests/test_daemon_start_lock.py)
</cite>

## 目录

1. [引言](#引言)
2. [项目结构映射](#项目结构映射)
3. [核心抽象](#核心抽象)
4. [架构总览](#架构总览)
5. [详细组件分析](#详细组件分析)
6. [依赖关系分析](#依赖关系分析)
7. [性能与并发特征](#性能与并发特征)
8. [测试覆盖边界](#测试覆盖边界)
9. [常见问题排查](#常见问题排查)
10. [结论](#结论)

## 引言

本项目的平台抽象层为 RDC-Tool 的运行时守护进程提供三类底层能力：

1. **本地认证通信（IPC）**：在 Windows 上使用命名管道，在 POSIX 上使用 Unix socket，对外统一暴露 `connect`、`bind/listen`、`address`、`discard`。
2. **进程身份与作用域**：提供进程标识、存活探测、子进程树终止、启动参数以及不同角色（daemon/worker/tool）的隔离策略。
3. **文件级互斥锁**：在同一 context 下串行化 daemon start、state write、lease renewal 等敏感操作，防止并发状态竞争。

这些抽象屏蔽了 Windows 命名管道 / job object / process group 与 POSIX flock / process group / `/proc` 差异，使上层 `daemon.server`、worker 启动流程、Android bootstrap、CLI 启动逻辑能够在不直接调用具体操作系统 API 的情况下运行。

## 项目结构映射

从调用路径看，RDC-Tool 的平台相关代码位于 `rdc_tool/platform/` 目录下，被 `daemon/`、`runtime/`、`cli/` 等上层模块直接使用：

```mermaid
graph TB
    subgraph "应用层"
        DAEMON["daemon/server.py<br/>守护进程服务"]
        CLIENT["daemon/client.py<br/>守护进程客户端与启动锁定"]
        IO_UTILS["io_utils.py<br/>状态写入锁定"]
        RUNTIME_STATE["runtime_worker_state.py<br/>工作进程状态文件"]
    end

    subgraph "平台抽象层"
        IPC["platform/ipc.py<br/>认证 IPC 接口"]
        PROC["platform/process.py<br/>进程与隔离"]
        LOCKS["platform/locks.py<br/>跨平台文件锁"]
    end

    subgraph "系统后端"
        WIN["platform/_windows.py<br/>Windows 实现"]
        POSIX["platform/_posix.py<br/>POSIX 实现"]
        OS["操作系统内核"]
    end

    subgraph "测试层"
        T_IPC["tests/test_platform_ipc.py"]
        T_PROC["tests/test_platform_process.py"]
        T_LOCKS["tests/test_platform_locks.py"]
        T_START["tests/test_daemon_start_lock.py"]
    end

    DAEMON --> IPC
    DAEMON --> PROC
    CLIENT --> LOCKS
    IO_UTILS --> LOCKS
    RUNTIME_STATE --> IPC
    PROC --> WIN
    PROC --> POSIX
    LOCKS --> WIN
    LOCKS --> POSIX
    IPC --> WIN
    IPC --> POSIX
    T_IPC --> IPC
    T_PROC --> PROC
    T_LOCKS --> LOCKS
    T_START --> CLIENT
```

**图示来源**
- [daemon/server.py:156-181](file://rdc_tool/daemon/server.py#L156-L181)
- [daemon/server.py:992-1049](file://rdc_tool/daemon/server.py#L992-L1049)
- [platform/ipc.py:1-67](file://rdc_tool/platform/ipc.py#L1-L67)
- [platform/process.py:1-133](file://rdc_tool/platform/process.py#L1-L133)
- [platform/locks.py:1-105](file://rdc_tool/platform/locks.py#L1-L105)

**章节来源**
- [platform/ipc.py:1-67](file://rdc_tool/platform/ipc.py#L1-L67)
- [platform/process.py:1-133](file://rdc_tool/platform/process.py#L1-L133)
- [platform/locks.py:1-105](file://rdc_tool/platform/locks.py#L1-L105)
- [daemon/server.py:156-181](file://rdc_tool/daemon/server.py#L156-L181)

## 核心抽象

### IPC 端点模型

IPC 模块通过一个不可变 `Endpoint` 数据类封装通信地址。它的语义取决于操作系统：

| 字段 | Windows 含义 | POSIX 含义 |
|---|---|---|
| `address` | 形如 `\\.\pipe\rdc-tool-{pid}-{随机字符串}` 的命名管道全局名称 | 当前用户私有的 0700 Unix socket 文件名 |

关键点在于：

- 两端不使用同一服务端端口供任意连接；每个 daemon 在创建时生成唯一 endpoint。
- IPC 使用 Python 多进程 `Listener` / `Client` 的 HMAC 认证机制，连接建立前必须验证 `authkey`。
- 没有网络回退方案；文档明确说明只在本机运行，不允许未认证降级。

**章节来源**
- [platform/ipc.py:24-67](file://rdc_tool/platform/ipc.py#L24-L67)
- [platform/ipc.py:11-17](file://rdc_tool/platform/ipc.py#L11-L17)

### 进程角色模型

`process.SpawnProfile` 将不同子进程行为分类：

| 角色 | 用途 | 隔离方式 |
|---|---|---|
| `DAEMON` | 上下文守护进程 | 脱离父进程组，由自身接管进程组 |
| `WORKER` | RenderDoc/native 回放工作者 | 保持在 daemon 的进程组中，便于随 daemon 一起清理 |
| `TOOL` | adb、spirv-dis 等主机工具 | 短生命周期进程，由调用方自行监控和终止 |

`ProcessIdentity(pid, birth)` 用 PID + 出生时间戳避免 PID 复用导致误判或杀死无关进程。

**章节来源**
- [platform/process.py:1-133](file://rdc_tool/platform/process.py#L1-L133)

### 互斥锁模型

文件锁模块提供两类入口：

| 入口 | 类型 | 行为 |
|---|---|---|
| `path_lock(path, timeout=poll_interval=0.05)` | 上下文管理器 | 多线程 + 多进程互斥；超时抛出 `LockTimeout` |
| `HeldLock.try_open(path)` | 非阻塞独占检查 | 返回持有者或 `None`；进程退出后锁释放 |

内部先用线程本地 mutex 保护同名路径，再用操作系统文件锁保证进程间互斥，失败会区分“线程阶段”和“文件锁阶段”。

**章节来源**
- [platform/locks.py:1-105](file://rdc_tool/platform/locks.py#L1-L105)

## 架构总览

下图展示 daemon 服务生命周期中与 IPC、进程、锁相关的核心调用关系：

```mermaid
sequenceDiagram
    participant Caller as "调用方"
    participant Server as "DaemonRuntime<br/>daemon/server.py"
    participant IPC as "platform/ipc.py"
    participant OS as "系统后端"
    participant Worker as "原生/RenderDoc 子进程"
    participant Locks as "platform/locks.py"

    Caller->>Server: "配置 endpoint、token、context"
    Server->>IPC: "listen(endpoint.address, authkey=token)"
    IPC->>OS: "创建命名管道或 Unix socket"
    OS-->>IPC: "可接受的 Listener"
    IPC-->>Server: "Listener"

    loop 等待客户端
        Server->>IPC: "accept()"
        IPC->>OS: "握手并校验 HMAC key"
        OS-->>IPC: "已认证连接或 AuthenticationError"
    end

    Note over Server,Worker: "成功启动 worker 后更新 state，并用 HeldLock 管理租约"
    Server->>Locks: "open / try_open 文件锁"
    Locks->>OS: "flock / msvcrt.locking"
    OS-->>Locks: "文件句柄互斥"

    Worker->>IPC: "监听相同 token 的同名 endpoint"
```

**图示来源**
- [daemon/server.py:992-1049](file://rdc_tool/daemon/server.py#L992-L1049)
- [platform/ipc.py:44-67](file://rdc_tool/platform/ipc.py#L44-L67)
- [platform/locks.py:61-105](file://rdc_tool/platform/locks.py#L61-L105)

## 详细组件分析

### IPC 抽象：Windows 命名管道与 POSIX Unix socket

#### 统一接口

`platform/ipc.py` 只暴露四个稳定概念：

| 接口 | 作用 |
|---|---|
| `new_endpoint()` | 生成仅当前用户可见的唯一 endpoint |
| `listen(endpoint, authkey)` | 创建带 HMAC 认证的 Listener |
| `connect(endpoint, authkey)` | 发起带 HMAC 认证的 Client |
| `discard(endpoint)` | 清理可能残留的 UNIX socket 文件 |

其中：

- Windows 使用 `AF_PIPE`；POSIX 使用 `AF_UNIX`。
- 所有通信走 Python 多进程 `multiprocessing.connection` 的内部通道；上层不需要处理 pickle、序列化、心跳之外的协议细节。
- HMAC 密钥即 daemon 的认证令牌，用于 `authkey`。

#### address 字段语义

```mermaid
flowchart TD
    Start(["新建 Endpoint"]) --> CheckOS{"是否为 Windows？"}
    CheckOS -->|是| NamedPipe["构造命名管道地址<br/>\\\\.\\pipe\\rdc-tool-{pid}-{随机}"]
    CheckOS -->|否| RuntimeDir["解析 XDG_RUNTIME_DIR 或临时目录"]
    RuntimeDir --> MakeDir["创建 0700 私有 rdc-tool 目录"]
    MakeDir --> Validate["校验目录权限/所有者"]
    Validate --> SocketFile["拼接 {随机}.sock 文件名"]
    NamedPipe --> Done(["返回 Endpoint"])
    SocketFile --> PathLimit{"长度是否超出 Unix socket 限制？"}
    PathLimit -->|是| Error["抛出 OSError"]
    PathLimit -->|否| Done
```

**图示来源**
- [platform/ipc.py:29-67](file://rdc_tool/platform/ipc.py#L29-L67)

#### 安全性要点

- 连接端必须在建立时传对 `authkey`，否则抛出 `AuthenticationError`。
- test `test_authenticated_round_trip_and_rejected_key` 显式验证错误密钥会被拒绝、正确密钥可往返消息。
- POSIX 下 socket 目录强制 0700，并且必须是当前用户拥有；共享目录或错误权限会立即抛错。
- 文件锁的访问控制并不足以替代认证：即使 socket 文件泄漏，未知进程仍无法在未通过 HMAC 认证的情况下收发请求。

**章节来源**
- [platform/ipc.py:1-67](file://rdc_tool/platform/ipc.py#L1-L67)
- [tests/test_platform_ipc.py:16-47](file://tests/test_platform_ipc.py#L16-L47)

#### daemon/server 如何使用 connect/bind/listen

守护进程实例初始化时记录 endpoint、token、owner PID、租赁超时等信息；实际 listen 发生在 `DaemonRuntime` 的服务准备阶段：

- `ipc.listen(self.endpoint, authkey=self.token.encode("utf-8"))` 绑定到该 endpoint。
- daemon.state 中保存 `endpoint.address` 与 `token`，以便 CLI 或远程代理发现并认证连接。
- 首次读取 daemon 输入的 token 用于启动服务。

```mermaid
sequenceDiagram
    participant Daemon as "DaemonRuntime"
    participant Ipc as "ipc.connect/address"
    participant System as "系统命名管道或 socket"
    participant Client as "其他进程"

    Daemon->>Ipc: "listen(endpoint, authkey=token)"
    Ipc->>System: "创建匿名但需密钥的 IPC 端点"
    Daemon->>Daemon: "持久化 endpoint.address 与 token"

    Client->>Ipc: "connect(endpoint, authkey=unknown_token)"
    Ipc->>System: "尝试 HMAC 认证"
    System-->>Client: "AuthenticationError"

    Client->>Ipc: "connect(endpoint, authkey=correct_token)"
    Ipc->>System: "认证成功"
    System-->>Client: "Connection"
```

**图示来源**
- [daemon/server.py:156-181](file://rdc_tool/daemon/server.py#L156-L181)
- [daemon/server.py:992-1049](file://rdc_tool/daemon/server.py#L992-L1049)
- [platform/ipc.py:44-57](file://rdc_tool/platform/ipc.py#L44-L57)

**章节来源**
- [daemon/server.py:156-181](file://rdc_tool/daemon/server.py#L156-L181)
- [daemon/server.py:992-1049](file://rdc_tool/daemon/server.py#L992-L1049)
- [platform/ipc.py:44-67](file://rdc_tool/platform/ipc.py#L44-L67)

### HMAC 认证与安全性

#### 认证入口

认证不是 HTTP 中间件式的请求头校验，而是建立在传输层之上的连接级认证：

1. daemon 启动时使用 `ipc.listen(endpoint, authkey=token)` 创建 Listener。
2. 任何 connect 都携带相同 `authkey`。
3. 连接接受前若 HMAC 不一致，Python 多进程连接层抛出 `AuthenticationError`。

因此，安全约束是：

- 只能本机连接：Windows 命名管道和本地 Unix socket 不会经网卡暴露。
- 必须有正确 token：不知道 daemon 状态的 attacker 不能伪造 HMAC 密钥。
- 不存在“先连接再决定认证”的阶段：连接本身代表认证已经失败或成功。

#### 密钥来源与存储

守护进程的 `token` 来自运行时配置或父进程传递。它最终出现在：

- `DaemonRuntime` 属性中；
- `self.state["token"]` 中；
- `endpoint.address` 中作为 discoverable 的本地地址；
- 被传递给 `ipc.listen` 作为 `authkey`。

这意味着守护进程状态文件中包含通信 token。其保护重点不在加密磁盘，而在文件系统权限、state 文件布局以及仅允许本机认证访问。

#### 为什么只在 localhost 暴露

IPC 模块顶部的文档明确指出：

- Windows 用命名管道。
- POSIX 用用户私有目录中的 Unix socket。
- 每次 accept/connect 前完成 multiprocessing HMAC challenge。
- 没有网络或未认证回退。

这构成了一条统一安全原则：**本地连接 + 二进制认证 + 无网络暴露**。

**章节来源**
- [platform/ipc.py:1-22](file://rdc_tool/platform/ipc.py#L1-L22)
- [platform/ipc.py:44-57](file://rdc_tool/platform/ipc.py#L44-L57)
- [daemon/server.py:156-181](file://rdc_tool/daemon/server.py#L156-L181)
- [tests/test_platform_ipc.py:20-47](file://tests/test_platform_ipc.py#L20-L47)

### 进程身份、作用域与隔离

#### 进程身份与存活探测

`identify(pid)` 使用后端实现获取进程创建时间；`probe(identity)` 则：

- PID ≤ 0 直接判断为已退出。
- 无法读取 birth 信息标记为 `UNKNOWN`。
- `UNKNOWN` 永远不被视为死亡，也**不会授权 kill_tree**。
- 如果新读出的 birth 与记录的 birth 不同，则认为 PID 被复用，判定为已退出。

这样设计避免了常见的“PID reuse → 杀死另一个进程”问题。

```mermaid
flowchart TD
    Input(["传入 ProcessIdentity"]) --> CheckPid{"pid <= 0？"}
    CheckPid -->|是| Exit(["返回 EXITED"])
    CheckPid -->|否| ReadBirth["读取目标进程 birth"]
    ReadBirth --> ReadOk{"能读取 birth 吗？"}
    ReadOk -->|否| Unknown(["返回 UNKNOWN"])
    ReadOk -->|是| AliveCheck{"birth 为空或与记录不同？"}
    AliveCheck -->|是| Exit
    AliveCheck -->|否| Alive(["返回 ALIVE"])
```

**图示来源**
- [platform/process.py:45-75](file://rdc_tool/platform/process.py#L45-L75)

**章节来源**
- [platform/process.py:23-75](file://rdc_tool/platform/process.py#L23-L75)

#### spawn_options 与进程组隔离

`SpawnProfile` 驱动不同平台差异化行为：

| 平台 | DAEMON | WORKER | TOOL |
|---|---|---|---|
| POSIX | `start_new_session=True` | `{}`，继承 daemon 进程组 | `{}` |
| Windows | `CREATE_NEW_PROCESS_GROUP` | `CREATE_NEW_CONSOLE | CREATE_NEW_PROCESS_GROUP` | `DETACHED_PROCESS | CREATE_NEW_PROCESS_GROUP` |

POSIX 上的关键差异在于 `kill_tree`：

- 若进程是自身进程组 leader 且不属于当前 daemon 会话的组，则使用 `os.killpg(SIGKILL)` 终止整个进程组。
- 若进程在当前共享组内，则需要按会话遍历子孙，逐个停止后再杀死，从而避开 adb server 这类 detached session。

Windows 则使用 `taskkill /F /T` 递归终止。

**章节来源**
- [platform/process.py:76-133](file://rdc_tool/platform/process.py#L76-L133)
- [platform/_posix.py:107-170](file://rdc_tool/platform/_posix.py#L107-L170)
- [platform/_windows.py:132-170](file://rdc_tool/platform/_windows.py#L132-L170)

#### daemon worker、preview、原生进程、ADB 的隔离

- **daemon worker**：保持在与 daemon 相同的进程组中，以便 daemon 清理时连同 worker 及重定向诊断流终止。
- **原生进程 / tool**：adb、DXC、SPIRV 等短生命周期工具作为 `TOOL`，由外层进程主动监控、停止，不长期托管。
- **Android ADB**：test 特别验证 ADB server 可能通过 `start_new_session` 脱离原会话，因此在 POSIX 的共享组遍历销毁中被有意保留，避免误杀系统级或用户手动启动的 adb server。
- **Windows preview** 相关文件存在于仓库结构中，但本轮重点集中在 process/ipc/locks，此处不再展开源码级别 preview 渲染进程分支。

**章节来源**
- [tests/test_platform_process.py:66-120](file://tests/test_platform_process.py#L66-L120)
- [platform/_posix.py:120-166](file://rdc_tool/platform/_posix.py#L120-L166)

### 文件锁与会话互斥

#### 为什么需要进程+线程双重锁

`path_lock` 有两层互斥：

1. 同进程内相同路径的第一个 `threading.Lock`，确保同一 Python 进程中不会重复执行进入临界区的逻辑。
2. 操作系统级文件锁，保证不同进程之间也不会进入临界区。

两者共享同一个单调时钟 deadline，从而线程等待时间与文件锁重试时间一致。

```mermaid
flowchart TD
    Enter(["进入 path_lock"]) --> CreateDir["创建目录"]
    CreateDir --> MutexKey["计算路径规范化键"]
    MutexKey --> ThreadAcquire["获取线程本地 mutex"]
    ThreadAcquire --> OpenHandle["打开文件 a+b"]
    OpenHandle --> TryOs["try_lock 非阻塞尝试"]
    TryOs --> Acquired{"获得锁？"}
    Acquired -->|否| Wait["sleep(poll_interval)"]
    Wait --> CheckDeadline{"是否超时无限期？"}
    CheckDeadline -->|是| Timeout["抛出 LockTimeout"]
    CheckDeadline -->|否| TryOs
    Acquired -->|是| RunBody["执行临界区"]
    RunBody --> Release["释放 OS 文件锁"]
    Release --> Close["关闭文件句柄"]
    Close --> ThreadRelease["释放线程 mutex"]
```

**图示来源**
- [platform/locks.py:36-86](file://rdc_tool/platform/locks.py#L36-L86)

#### 超时策略与阶段

| 阶段 | 抛出条件 | `LockTimeout.stage` |
|---|---|---|
| 线程互斥 | `_path_mutex` 或主线程 mutex 在 deadline 前仍未取得 | `"thread_mutex"` |
| 文件锁 | 非阻塞 `try_lock` 一直失败直到 deadline | `"file_lock"` |

`timeout=0` 表示只尝试一次，不轮询：这在测试中用于精确断言一次性失败场景。

#### 锁泄露恢复

- POSIX：`HeldLock.release()` 显式 unlock 并 close；进程异常退出时 OS 回收句柄，锁自动释放。
- Windows：msvcrt 文件锁同样附着在文件描述符上；测试验证持有者进程死后另一个进程可以重新获取。
- 测试 `test_held_lock_excludes_second_handle_until_release` 验证排他性、释放后可重用。
- `ipc.discard` 负责清理 daemon owner 残留 socket，但普通文件锁主要靠进程退出 + 文件系统释放。

**章节来源**
- [platform/locks.py:1-105](file://rdc_tool/platform/locks.py#L1-L105)
- [tests/test_platform_locks.py:8-70](file://tests/test_platform_locks.py#L8-L70)
- [tests/test_platform_process.py:93-110](file://tests/test_platform_process.py#L93-L110)

### daemon start、state write、lease renewal 的串行化

daemon start 并非直接用通用 `path_lock` 做全部逻辑，而是在客户端层封装专用入口 `client._locked_daemon_start(...)`，并使用 `DAEMON_START_LOCK_TIMEOUT_S` 控制整个 start 流程等待上限。

与之配合的是 state 写入使用的通用 state 锁。`io_utils.py` 捕获 `LockTimeout` 并转换为统一的 `CoreError`：

- 错误码：`state_lock_timeout`
- details 包括 `context_id`、`lock_path`、`waiting_for`、`elapsed_seconds`、`timeout_seconds` 和恢复提示。

```mermaid
flowchart TD
    Start(["start/state_write/lease_renewal"]) --> UseLock["调用 locks.path_lock 或 _locked_daemon_start"]
    UseLock --> Acquire["尝试线程互斥 + 文件锁"]
    Acquire --> Success{"成功？"}
    Success -->|是| Run["执行写状态/启动 daemon"]
    Success -->|否| Stage{"等待阶段？"}
    Stage -->|"thread_mutex"| ReportThread["报告等待线程 mutex"]
    Stage -->|"file_lock"| ReportFile["报告等待文件锁"]
    ReportThread --> Wrap["包装成 CoreError 或 DaemonStartLockTimeout"]
    ReportFile --> Wrap
    Wrap --> Return["返回错误给 CLI/调用方"]
```

**图示来源**
- [io_utils.py:41-51](file://rdc_tool/io_utils.py#L41-L51)
- [tests/test_daemon_start_lock.py:61-124](file://tests/test_daemon_start_lock.py#L61-L124)

**章节来源**
- [io_utils.py:41-51](file://rdc_tool/io_utils.py#L41-L51)
- [tests/test_daemon_start_lock.py:17-124](file://tests/test_daemon_start_lock.py#L17-L124)

### Android bootstrap 与进程启动

Android ADB、native binary 与 Python 环境启动统一经由 `process.popen_options(SpawnProfile.TOOL)` 设置启动参数。区别不在于是否隔离，而在于：

- ADB 等工具通常由上层进程负责启动、检测返回值和超时。
- daemon worker 则长期驻留并由 daemon 生命周期管理。
- Android remote bootstrap 属于更上层的生命周期流程，但它使用的底层进程 API 仍然来自 `platform/process.py`。

因此，Android bootstrap 的错误定位路径通常是：

1. 命令组合是否可用。
2. popen_options 是否符合平台预期。
3. 上层进程是否存在长时间无输出而无人回收的情况。
4. 如果是 POSIX 且 child 创建了独立 session，可能不会被普通进程组杀除。

**章节来源**
- [platform/process.py:86-122](file://rdc_tool/platform/process.py#L86-L122)
- [platform/_windows.py:170-177](file://rdc_tool/platform/_windows.py#L170-L177)
- [platform/_posix.py:156-166](file://rdc_tool/platform/_posix.py#L156-L166)
- [tests/test_platform_process.py:101-133](file://tests/test_platform_process.py#L101-L133)

## 依赖关系分析

```mermaid
graph LR
    A["daemon/server.py"] --> B["platform/ipc.py"]
    A --> C["platform/process.py"]
    D["daemon/client.py"] --> E["platform/locks.py"]
    F["io_utils.py"] --> E
    G["runtime_worker_state.py"] --> H["IPC endpoint discovery<br/>daemon/server.py"]
    B --> I["platform/_windows.py"]
    B --> J["platform/_posix.py"]
    C --> I
    C --> J
    E --> I
    E --> J
```

**图示来源**
- [daemon/server.py:156-181](file://rdc_tool/daemon/server.py#L156-L181)
- [daemon/server.py:992-1049](file://rdc_tool/daemon/server.py#L992-L1049)
- [platform/ipc.py:10-14](file://rdc_tool/platform/ipc.py#L10-L14)
- [platform/process.py:21-24](file://rdc_tool/platform/process.py#L21-L24)
- [platform/locks.py:23-25](file://rdc_tool/platform/locks.py#L23-L25)
- [io_utils.py:41-51](file://rdc_tool/io_utils.py#L41-L51)

耦合分析：

- IPC 模块只依赖 `host.IS_WINDOWS`，不感知 daemon 业务。
- process 模块只通过 `host.backend()` 访问底层实现，把 Windows Job / POSIX PGID 差异隐藏在内。
- locks 模块把 fcntl 与 msvcrt 的差异封装在 `try_lock/unlock` 中。
- daemon/server 处于较高层，同时消费 IPC、process 和状态管理；这是唯一的集成点之一，因此适合集中验证 IPC 与守护进程的交互。

潜在风险点：

- endpoint.address 是跨平台 string，但对 POSIX 有 104 字节限制。
- lock timeout 与 daemon startup timeout 分别由不同常量控制，故障上报时需要区分阶段。
- Windows 命名管道不保留 socket inode，所以 `discard` 在 Windows 上无操作；POSIX 需要显式 unlink。

**章节来源**
- [platform/ipc.py:10-14](file://rdc_tool/platform/ipc.py#L10-L14)
- [platform/ipc.py:39-57](file://rdc_tool/platform/ipc.py#L39-L57)
- [platform/process.py:21-24](file://rdc_tool/platform/process.py#L21-L24)
- [platform/locks.py:23-36](file://rdc_tool/platform/locks.py#L23-L36)

## 性能与并发特征

### IPC

- 认证发生在连接建立阶段，不影响正常请求路径上的序列号。
- 连接使用 Python 多进程 Connection，默认序列化层是 pickle；上层不应假设传输经过额外加密，但由于仅限本地且必须 HMAC 认证，安全风险主要落在 OS 文件权限。

### 文件锁

- `poll_interval` 默认为 0.05 秒，适合短时间竞争。
- 高并发场景中，线程层 mutex 先避免大量线程重复触发系统锁竞争。
- 如果底层 `try_lock` 抛出非内容争用错误（如 EBADF、EINVAL），应立即传播，不应重试。

### 进程结束

- `wait_exit` 以最多 0.2 秒间隔轮询存活状态，避免 busy-wait。
- `kill_tree` 在 POSIX 上对共享组走“停止→采集子树→反向杀死”，对 leader group 直接组 kill。
- Windows 使用外部 `taskkill /F /T`，并在 3 秒超时内返回结果。

[本节为通用性能说明，不直接分析特定文件]

## 测试覆盖边界

### 跨平台一致性约束

以下行为要求 Windows 与 POSIX 表现一致，或在等价语义上兼容：

1. **IPC HMAC 认证**：错误密钥连接必须拒绝，正确密钥可收发消息。
2. **进程生命态**：PID 复用应被判为 EXITED；未出生 ID 不能用于终止。
3. **文件锁排他性**：持有者未释放前，第二次非阻塞尝试应为 None；释放后可重新获取。
4. **零超时行为**：`path_lock(timeout=0)` 仅尝试一次，不应静默等待。
5. **超时上报**：start lock 超时应包含阶段、耗时和超时阈值。

**章节来源**
- [tests/test_platform_ipc.py:20-47](file://tests/test_platform_ipc.py#L20-L47)
- [tests/test_platform_process.py:14-35](file://tests/test_platform_process.py#L14-L35)
- [tests/test_platform_locks.py:8-22](file://tests/test_platform_locks.py#L8-L22)
- [tests/test_daemon_start_lock.py:54-92](file://tests/test_daemon_start_lock.py#L54-L92)

### 允许平台分支的行为

| 行为 | Windows 差异 | POSIX 差异 |
|---|---|---|
| IPC 残留清理 | named pipe 随 owner 消失，无需 unlink | 需要检查目录内的 .sock 并 unlink |
| runtime dir | 不检查 XDG runtime directory | 强制 0700，且属主必须是当前用户 |
| 进程内存信息 | 可从 Win32 PSAPI 读取 WorkingSetSize | 可从 `/proc/self/status` 读取 VmRSS |
| raw command line | Windows 提供 GetCommandLineW；POSIX 不提供 | 返回 None |
| 进程树销毁 | taskkill /F/T | POSIX 根据进程组或会话遍历子孙 |
| ADB 隔离 | 通过 `DETACHED_PROCESS` 与隐藏窗口 | 通过 `start_new_session` 独立 session |
| 非内容争用错误 | WinError 33 算 contention，WinError 5 不是 | EBADF/EINVAL 等非内容错误必须上抛 |

**章节来源**
- [tests/test_platform_ipc.py:28-89](file://tests/test_platform_ipc.py#L28-L89)
- [tests/test_platform_process.py:37-133](file://tests/test_platform_process.py#L37-L133)
- [tests/test_platform_locks.py:47-94](file://tests/test_platform_locks.py#L47-L94)

## 常见问题排查

### IPC connect failed

常见症状：

- `AuthenticationError`。
- POSIX 下无法创建 endpoint 或无法清理 socket。
- daemon address 存在但连接失败。

排查步骤：

1. 检查两端 `authkey` 是否一致，尤其是 token 是否从守护进程状态中被正确读取。
2. Windows：确认命名管道可达，daemon 仍在运行。
3. POSIX：确认 `$XDG_RUNTIME_DIR` 或临时目录存在且路径不超过系统限制。
4. 若出现旧 socket，使用 `ipc.discard` 清理该路径；注意该函数只删除位于私有 runtime 目录下的 socket。
5. 查看 `daemon/server.py` 中 `endpoint.address` 是否与被客户端使用的一致。

相关线索：

- `tests/test_platform_ipc.py:test_overlong_socket_path_fails_instead_of_truncating`
- `tests/test_platform_ipc.py:test_discard_removes_only_sockets_in_private_dir`

**章节来源**
- [platform/ipc.py:29-67](file://rdc_tool/platform/ipc.py#L29-L67)
- [tests/test_platform_ipc.py:69-89](file://tests/test_platform_ipc.py#L69-L89)

### daemon_start_lock_timeout

常见症状：

- CLI 或 API 返回 `daemon_start_lock_timeout`。
- error 中 `failed_step` 为 `daemon_start_lock`。
- details 中包含 `waiting_for`，可能是 `"thread_mutex"` 或 `"file_lock"`。

排查思路：

1. 确认是否有其他进程正在启动同一 context 的 daemon。
2. 查看 `waiting_for`：
   - `"thread_mutex"`：同一进程内已有其他线程持有 start lock。
   - `"file_lock"`：另一进程占有对应 `.start.lock` 文件。
3. 检查超时配置 `DAEMON_START_LOCK_TIMEOUT_S`，不要把它当成普通 io 超时。
4. 确认锁体没有卡死；锁超时不应触发 cleanup_stale_daemon_states 的副作用。

**章节来源**
- [tests/test_daemon_start_lock.py:39-92](file://tests/test_daemon_start_lock.py#L39-L92)
- [tests/test_daemon_start_lock.py:99-150](file://tests/test_daemon_start_lock.py#L99-L150)

### state_lock_timeout

常见症状：

- 报错码为 `state_lock_timeout`。
- error category 是 `runtime`。
- message 提到 “Timed out waiting for the state lock of context ...”。

排查思路：

1. 找到 `lock_path`，确认对应的 state 文件是否被其他 writer 持有。
2. 检查 `recovery_hint`：不应移除锁文件，应等待并发 state writer 完成。
3. 对比 `elapsed_seconds` 与 `timeout_seconds`，确认是否接近完整超时。
4. 结合 `locks.LockTimeout.stage` 判断是线程互斥竞争还是操作系统文件锁竞争。

**章节来源**
- [io_utils.py:41-51](file://rdc_tool/io_utils.py#L41-L51)
- [platform/locks.py:31-35](file://rdc_tool/platform/locks.py#L31-L35)

### 进程无法结束

常见症状：

- `wait_exit` 返回 False。
- `kill_tree` 返回 False。
- ADB server、spawned child 仍残留。

排查思路：

1. 先打印 `process.probe(identity)`，判断是 ALIVE、EXITED 还是 UNKNOWN。
2. 如果 `identity.birth` 为空，禁止调用 `kill_tree`；测试明确模拟过这种情况。
3. Windows：确认不是由于外部命令超时或 taskkill 返回非零。
4. POSIX：确认进程是否在 daemon 自己领导的新会话中；若在，则需要单独处理。
5. 对 adb server 等 detached session，POSIX 实现故意不杀掉，因为它通过 `start_new_session` 脱离原进程组。

**章节来源**
- [platform/process.py:45-94](file://rdc_tool/platform/process.py#L45-L94)
- [tests/test_platform_process.py:14-35](file://tests/test_platform_process.py#L14-L35)
- [tests/test_platform_process.py:113-133](file://tests/test_platform_process.py#L113-L133)
- [platform/_posix.py:120-170](file://rdc_tool/platform/_posix.py#L120-L170)

### 锁泄露或文件锁无法释放

常见症状：

- 再次启动相同 context 时被永久阻塞或报超时。
- 持有锁的进程已退出但文件仍存在。

排查思路：

1. 确认持有进程确实已退出；POSIX/Windows 文件锁都依附于文件句柄。
2. 若是 socket 而非普通文件锁，优先使用 `ipc.discard` 清理残留 socket。
3. 普通锁文件不需要也不建议手动删除，因为测试预期“锁文件存在 ≠ 锁有效”。
4. 检查是否在异常路径上漏调用了 `HeldLock.release()`；`path_lock` 上下文管理器会保证释放。

**章节来源**
- [platform/locks.py:61-105](file://rdc_tool/platform/locks.py#L61-L105)
- [platform/ipc.py:59-67](file://rdc_tool/platform/ipc.py#L59-L67)
- [tests/test_platform_locks.py:8-22](file://tests/test_platform_locks.py#L8-L22)

## 结论

RDC-Tool 的平台抽象层通过三条稳定契约组织跨平台行为：

1. **IPC** 将 Windows 命名管道与 POSIX Unix socket 统一到认证通道抽象，并以 HMAC + 本地端点避免网络攻击面。
2. **进程** 使用 PID + birth 的生命态模型，并通过 SpawnProfile 区分 daemon、worker、tool 的职责与作用域。
3. **锁** 用线程本地 mutex 与 OS 文件锁共同保证同一 context 下的串行化，同时区分超时阶段，让上层能够准确上报诊断信息。

对于维护者来说，新增平台支持的主要任务是同步 `_posix.py` 与 `_windows.py` 的实现，并确保现有测试对跨平台一致性约束不变；对使用者而言，最重要的定位顺序是：先确认 endpoint 可达、再确认 token 正确、再确认 lock 持有者与进程身份有效。