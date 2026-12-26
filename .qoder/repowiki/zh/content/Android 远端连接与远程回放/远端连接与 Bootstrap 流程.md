# 远端连接与 Bootstrap 流程

<cite>
**本文引用的文件**   
- [rdc_tool/remote_bootstrap.py](file://rdc_tool/remote_bootstrap.py)
- [docs/public-contract.md](file://docs/public-contract.md)
- [rdc_tool/core/errors.py](file://rdc_tool/core/errors.py)
</cite>

## 目录
1. [引言](#引言)
2. [项目结构与定位](#项目结构与定位)
3. [Bootstrap 总体阶段模型](#bootstrap-总体阶段模型)
4. [典型成功链路](#典型成功链路)
5. [阶段职责、输入参数与输出状态](#阶段职责输入参数与输出状态)
6. [抽象 socket 检测与 renderdoccmd 连接预算](#抽象-socket-检测与-renderdoccmd-连接预算)
7. [端口转发：占用、超时与进程关系](#端口转发占用超时与进程关系)
8. [与公共契约的关系](#与公共契约的关系)
9. [关键异常路径与源码对照](#关键异常路径与源码对照)
10. [重试策略建议](#重试策略建议)
11. [结论](#结论)

## 引言

本文件说明 Android 远端连接的 `bootstrap` 阶段，围绕 `rdc_tool/remote_bootstrap.py` 中的连接入口、ADB 工具调用、设备 APK identity 解析、install/repair、本地到设备的端口转发、抽象 socket 检测以及最终通过 `renderdoccmd` 建立远程连接的行为展开。

该阶段并不是完整回放会话的终点：它只负责证明设备侧的 RenderDocCmd 目标已可通过 ADB 抽象 socket + ADB forward 到达；真正能否复用已有的 replay session，还需在远端连接建立后检查回放健康（例如原生 `GetFatalErrorStatus`）。因此，**设备侧 renderdoccmd 进程存在 ≠ replay session 可复用**。

另外需要明确区分两类错误：

| 类别 | 含义 | bootstrap 是否直接判定为“回放失败” |
|---|---|---|
| network / unavailable | ADB 不可用、设备连接断开、forward 被外部修改等运行时基础设施问题 | 否。这是远端访问层或连接层故障，不一定代表 replay session 本身无效 |
| local_replay_unsupported | 本机运行库无法回放捕获文件中声明的图形 API | 是能力拒绝，不是网络故障，也不是 replay session 生命周期内的运行错误 |

**本节来源**
- [rdc_tool/remote_bootstrap.py:1-992](file://rdc_tool/remote_bootstrap.py#L1-L992)
- [rdc_tool/remote_bootstrap.py:1040-1240](file://rdc_tool/remote_bootstrap.py#L1040-L1240)
- [docs/public-contract.md](file://docs/public-contract.md)

## 项目结构与定位

`remote_bootstrap.py` 实现的是独立 `rdc-tool` 环境下连接 Android 远端 RenderDocCmd 的 bootstrap helpers。它不负责调度上层 replay 业务逻辑，而是返回一个描述已完成准备工作的 `AndroidBootstrapResult`，供调用方继续执行真正的远端渲染或回放控制操作。

### 核心对象概览

```mermaid
classDiagram
    class AndroidRemoteBootstrapError {
        +code: string
        +message: string
        +details: dict
    }

    class ConnectionBudget {
        +window_s: float
        +deadline: float
        +cancelled: Event
        +progressed() void
        +remaining(maximum) float
    }

    class AdbDevice {
        +serial: str
        +state: str
        +detail: str
    }

    class AndroidBootstrapResult {
        +adb_path: str
        +device_serial: str
        +package_name: str
        +activity_name: str
        +abi: str
        +host: str
        +port: int
        +remote_port: int
        +apk_path: str
        +forward_spec: str
        +config_local_path: str
        +config_remote_path: str
        +started_activity: bool
        +owned_pids: list[int]
        +installed_apk: bool
        +pushed_config: bool
        +created_forward: bool
        +install_mode: str
        +install_reason: str
        +uninstalled_existing: bool
        +cleanup_actions: list[str]
        +stage: str
        +expected_version: str
        +apk_sha256: str
        +installed_identity: str
        +service_identity: list[str]
    }

    class AndroidBootstrapOptions {
        +device_serial: str
        +local_port: int
        +expected_version: str
        +progress: Callable
        +push_config: bool
    }

    AndroidBootstrapResult <.. ConnectionBudget : "使用无进展窗口"
    AndroidBootstrapOptions --> AndroidBootstrapResult : "配置行为"
```

**图示来源**
- [rdc_tool/remote_bootstrap.py:65-135](file://rdc_tool/remote_bootstrap.py#L65-L135)
- [rdc_tool/remote_bootstrap.py:177-220](file://rdc_tool/remote_bootstrap.py#L177-L220)

### 与其他模块的关系

- **ADB 设备查询**：先查找 ADB server endpoint，再读取 `host:devices-l`，最后按序列号选择设备。
- **APK identity 解析**：根据设备 ABI 选择对应的 RenderDocCmd APK，并校验 package name 与 sha256。
- **安装与修复**：通过 `adb install`/`pm uninstall`/`am force-stop` 处理缺失、不兼容和版本回退等情况。
- **抽象 socket 可见性**：通过 `/proc/net/unix` 判断 `@renderdoc_<port>` 是否出现。
- **端口转发**：使用 `adb forward --no-rebind tcp:<local> localabstract:renderdoc_<port>`。
- **清理**：按 ownership 安全移除 forward、停止由本工具启动的 helper 进程。

**本节来源**
- [rdc_tool/remote_bootstrap.py:200-456](file://rdc_tool/remote_bootstrap.py#L200-L456)
- [rdc_tool/remote_bootstrap.py:650-992](file://rdc_tool/remote_bootstrap.py#L650-L992)

## Bootstrap 总体阶段模型

下图把真实源码中的阶段建模为一条主流程和若干分支。所有阶段都受连接预算约束，避免长时间静默。

```mermaid
flowchart TD
    Start["开始：bootstrap_android_remote<br/>或 inspect_android_installation"] --> ResolveAdb["解析 ADB 工具路径<br/>resolve_adb_path"]
    ResolveAdb --> EnsureServer["启动或确认 adb server<br/>adb start-server"]
    EnsureServer --> SelectDevice["选择设备<br/>select_android_device"]
    SelectDevice --> DetectArch["检测设备 ABI<br/>detect_device_arch"]
    DetectArch --> Prepare["构建结果并进入服务准备<br/>_prepare_android_service"]

    subgraph 可选准备阶段
        CheckInstall["检查安装状态<br>_ensure_android_helper_installed"]
        PushConfig["推送 RenderDoc 配置<br>_ensure_renderdoc_conf"]
        StartActivity["启动辅助 Activity<br/>am start -W"]
    end

    CheckInstall --> PushConfig
    PushConfig --> StartActivity
    StartActivity --> SocketCheck["扫描 @renderdoc_* 抽象 socket"]
    CheckInstall --> SocketCheck

    SocketCheck --> PortSelect{"发现远程端口？"}
    PortSelect -->|否| SocketMissing["抛出 android_remote_socket_missing"]
    PortForward["建立 ADB forward<br/>tcp:local -> localabstract:renderdoc_<port>"] --> ConnectPhase["连接阶段"]
    PortSelect -->|是| PortForward

    SocketMissing --> EndFail["阶段失败<br/>AndroidRemoteBootstrapError"]
    ConnectPhase --> Success["返回 AndroidBootstrapResult"]

    subgraph 失败回收
        Cleanup["cleanup_android_remote<br/>移除 forward/停止进程"]
        EndFail --> Cleanup
    end
```

**图示来源**
- [rdc_tool/remote_bootstrap.py:920-992](file://rdc_tool/remote_bootstrap.py#L920-L992)
- [rdc_tool/remote_bootstrap.py:714-992](file://rdc_tool/remote_bootstrap.py#L714-L992)
- [rdc_tool/remote_bootstrap.py:1120-1240](file://rdc_tool/remote_bootstrap.py#L1120-L1240)

**本节来源**
- [rdc_tool/remote_bootstrap.py:920-992](file://rdc_tool/remote_bootstrap.py#L920-L992)

## 典型成功链路

下面的顺序图描述一次完整成功路径：设备 USB 调试就绪 → ADB 找到目标设备 → APK identity 解析 → install/repair → 建立本地到设备的端口转发 → 等待抽象 socket 可访问 → 使用 renderdoccmd 建立连接 → 返回 remote handle。

```mermaid
sequenceDiagram
    participant Caller as "调用方"
    participant Bootstrap as "bootstrap_android_remote"
    participant ADB as "adb"
    participant Device as "Android 设备"
    participant Helper as "RenderDocCmd 进程"
    participant Session as "远端渲染/回放层"

    Caller->>Bootstrap: 传入 device_serial、remote_port、options
    Bootstrap->>ADB: resolve_host_tool("adb")
    Bootstrap->>ADB: start-server
    Bootstrap->>ADB: host:devices-l
    ADB-->>Bootstrap: 列出设备
    Bootstrap->>ADB: getprop ro.product.cpu.abi*
    ADB-->>Bootstrap: ABI
    Bootstrap->>Bootstrap: 选择包名/ABI/APK

    alt 未借用已有辅助进程
        Bootstrap->>ADB: pm list packages
        ADB-->>Bootstrap: 包列表
        Bootstrap->>ADB: install / update / downgrade / uninstall
        ADB-->>Bootstrap: PackageManager 结果
        Bootstrap->>ADB: am start -W ...Loader
        ADB->>Device: 启动 Activity
        Device-->>Helper: 运行 renderdoccmd remoteserver
    end

    Bootstrap->>Device: cat /proc/net/unix
    Device-->>Bootstrap: Unix socket 表
    Bootstrap->>Bootstrap: 选择 renderdoc_<port>
    Bootstrap->>ADB: forward tcp:local -> localabstract:renderdoc_<port>
    Bootstrap-->>Caller: AndroidBootstrapResult

    Note over Calller,Session: 返回 result 后仍需在远端建立连接，并检查回放健康
```

**图示来源**
- [rdc_tool/remote_bootstrap.py:920-992](file://rdc_tool/remote_bootstrap.py#L920-L992)
- [rdc_tool/remote_bootstrap.py:1080-1240](file://rdc_tool/remote_bootstrap.py#L1080-L1240)

关键点：

1. `bootstrap_android_remote` 是对外入口，会为没有外层连接预算的请求创建连接预算。
2. ADB 设备查询会先尝试解析 ADB server endpoint，再通过 sockets 协议读取 `host:devices-l`。
3. 如果已有 RenderDocCmd 进程占用某个包名，则可能“借用”现有实例；否则选择对应 ABI 的 APK。
4. 安装失败时，代码会尝试更新、回退或不兼容修复，而不是立即退出。
5. 抽象 socket 列表用于识别设备上正在使用的 `renderdoc_<port>`。
6. 成功后返回的是结构化的 `AndroidBootstrapResult`，其中包含 `host="127.0.0.1"`、`port`、`remote_port`、`forward_spec`、`created_forward` 等字段，供更高层用于实际远程连接。
7. 若失败，`_prepare_android_service` 会调用 `cleanup_android_remote`，并把 stage 和错误信息附加到结构化错误中。

**本节来源**
- [rdc_tool/remote_bootstrap.py:920-992](file://rdc_tool/remote_bootstrap.py#L920-L992)
- [rdc_tool/remote_bootstrap.py:1080-1240](file://rdc_tool/remote_bootstrap.py#L1080-L1240)

## 阶段职责、输入参数与输出状态

| 阶段 | 主要职责 | 关键输入 | 中间状态/输出 | 典型失败类型 |
|---|---|---|---|---|
| ADB 路径解析 | 定位主机上的 ADB 工具 | 无 | `adb_path` | `adb_unavailable`（当底层 `HostToolUnavailableError` 被转换） |
| 服务器启动 | 确保 `adb server` 存在 | `adb_path` | 无新增数据 | `adb_server_start_failed` |
| 设备选择 | 查询 `host:devices-l` 并按序列号选设备 | `device_serial` | `AdbDevice{serial,state,detail}` | `adb_devices_failed`、`adb_devices_invalid_response` |
| ABI 检测 | 枚举 `ro.product.cpu.abilist64/abilist/abi` | `adb_path`、`device_serial` | `arch`、`abi` | `android_abi_unknown`、`android_abi_probe_failed` |
| APK identity 解析 | 从本地 APK 读签名、包名、sha256 | `apkh_path` | `apk_sha256`、`apk_identity_status`、`apk_identity_reason` | `android_apk_missing`、`android_apk_invalid` |
| 安装探测 | 看是否有匹配包，是否需更新/回退 | `result`、`opts` | `install_mode`、`install_reason` | `android_package_probe_failed`、`android_apk_install_failed` |
| repair | 对 Native 不兼容场景进行恢复性安装 | `result`、`opts` | 强制停止、卸载、重装 | `android_remote_stop_failed`、`android_cleanup_failed`、`remote_repair_state_changed` |
| 活动启动 | 启动 `.Loader` Activity，等待其 PID | `activity_component` | `started_activity`、`owned_pids`、`cleanup_actions` | `android_remote_launch_failed` |
| Abstract socket 检测 | 扫描 `@renderdoc_<port>` | `adb_path`、`device_serial` | `ports`、`remote_port` | `android_socket_probe_failed`、`android_remote_socket_missing`、`android_remote_socket_ambiguous` |
| 端口转发 | 绑定本地 TCP 端口并映射到抽象 socket | `forward_spec`、`remote_socket_port` | `created_forward` | `adb_forward_failed` |
| connect（上层） | 通过 result 中的本地地址连接 `renderdoccmd` | `host`、`port` | `remote_handle` | 依赖上层连接实现；本阶段返回的是 ready transport，不是 replay 健康凭证 |

### 关键输出结构：`AndroidBootstrapResult`

| 字段 | 含义 |
|---|---|
| `adb_path` | 已解析的 ADB 工具路径 |
| `device_serial` | 最终选择的设备序列号 |
| `package_name` | 使用的 RenderDocCmd 包名 |
| `activity_name` | 启动的 Activity component |
| `abi` | 设备 ABI |
| `host`、`port` | 本地连接端点；默认使用 `127.0.0.1` 和随机分配的本地端口 |
| `remote_port` | 设备侧 `renderdoc_<port>` |
| `apk_path` | 所选 APK 路径 |
| `forward_spec` | ADB forward 目标 spec |
| `config_local_path`、`config_remote_path` | 配置文件的本地/远端位置（若 push） |
| `started_activity` | 是否检测到由本 bootstrap 启动的进程 |
| `owned_pids` | 本工具观测到的辅助进程 PID |
| `installed_apk` | 是否完成安装或确认无需安装 |
| `pushed_config` | 是否推送配置文件 |
| `created_forward` | 是否创建了当前可回收的 ADB forward |
| `install_mode` | 空、`existing`、`update`、`force_replace` 等 |
| `install_reason` | `missing_helper`、`incompatible_helper`、`installed_helper_preserved` 等 |
| `uninstalled_existing` | 因不兼容而卸载了旧辅助程序 |
| `cleanup_actions` | 已发生的生命周期动作 |
| `stage` | 当前阶段名称，如 `checking`、`starting`、`installing` |
| `apk_sha256` | 已观测的目标 APK 指纹 |
| `installed_identity` | 设备上安装事实哈希 |
| `service_identity` | 服务进程身份列表 |
| `apk_identity_status` | `unavailable`、`matched`、`different` 等 |
| `apk_identity_reason` | 推断原因 |

**本节来源**
- [rdc_tool/remote_bootstrap.py:93-143](file://rdc_tool/remote_bootstrap.py#L93-L143)
- [rdc_tool/remote_bootstrap.py:200-456](file://rdc_tool/remote_bootstrap.py#L200-L456)
- [rdc_tool/remote_bootstrap.py:1180-1240](file://rdc_tool/remote_bootstrap.py#L1180-L1240)

## 抽象 socket 检测与 renderdoccmd 连接预算

### 抽象 socket 可见性

代码不会仅依赖“Activity 已经启动”就认为连接可用，而是读取设备侧 `/proc/net/unix`，匹配正则 `@renderdoc_(\d+)`，并检查端口是否在允许的目标端口范围 `38920–38927` 内。

这一设计的原因是：Android App/Service 进程可能在 Activity 生命周期内存活，但尚未监听 RenderDoc 目标控制 socket；或者系统/其他调用者已经持有不同端口。

```mermaid
flowchart TD
    ReadUnix["cat /proc/net/unix"] --> ValidateHeader{"第一行是否为预期表头？"}
    ValidateHeader -->|否| ProbeError["抛出 android_socket_probe_failed"]
    ValidateHeader -->|是| ScanRows["逐行匹配 @renderdoc_<port>"]
    ScanRows --> FilterPorts["过滤到 38920–38927 的范围端口"]
    FilterPorts --> CollectPorts["去重并排序"]
    CollectPorts --> Decide{"有匹配端口？"}
    Decide -->|否| Missing["android_remote_socket_missing"]
    Decide -->|有多个且不确定| Ambiguous["android_remote_socket_ambiguous"]
    Decide -->|选择一个| UsePort["设置为 result.remote_port"]
```

**图示来源**
- [rdc_tool/remote_bootstrap.py:520-584](file://rdc_tool/remote_bootstrap.py#L520-L584)
- [rdc_tool/remote_bootstrap.py:742-792](file://rdc_tool/remote_bootstrap.py#L742-L792)

### 连接预算与超时

`ConnectionBudget` 是“无进展窗口 + 取消信号”的组合体：

- 每次进度报告都会把 deadline 向后推 `window_s`。
- 没有进度时，`remaining()` 会返回剩余时间并在过期时抛出 `remote_connect_timeout`。
- 如果被取消，`remaining()` 会抛出 `remote_connect_cancelled`。
- 子进程调用通过 `_run_process` 轮询退出码，每个循环检查预算和截止时间。

这个 budget 覆盖的主要是**连接准备期间的静默等待**，并不等价于“整个远程回放会话必须在 N 秒内完成”。

```mermaid
flowchart TD
    Entry["ConnectionBudget.remaining()"] --> Cancelled{"cancelled 已设置？"}
    Cancelled -->|是| ThrowCancel["抛出 remote_connect_cancelled"]
    Cancelled -->|否| Remaining["计算 deadline - now"]
    Remaining --> Expired{"remaining ≤ 0？"}
    Expired -->|是| ThrowTimeout["抛出 remote_connect_timeout"]
    Expired -->|否| ReturnRemaining["返回 remaining(minimum maximum)"]
```

**图示来源**
- [rdc_tool/remote_bootstrap.py:39-80](file://rdc_tool/remote_bootstrap.py#L39-L80)

### 为什么设备进程存活 ≠ replay 可复用

代码中启动 Activity 后会等待 PackageManager 报告的 owned PIDs，但这只是进程存在性的近似判断。后续还会检测 abstract socket，然后建立端口转发。真正能判断 replay session 是否可复用的，是上层连接后对回放 controller 的健康检查（例如原生错误状态），这不是 bootstrap 阶段的职责。

因此：

- `started_activity` 为真，表示引导 activity 或 helper 至少一度被观察到。
- `created_forward` 为真，表示本次 bootstrap 建立了 ADB forward。
- 这两个标志都不能替代“replay health verified”。

**本节来源**
- [rdc_tool/remote_bootstrap.py:39-80](file://rdc_tool/remote_bootstrap.py#L39-L80)
- [rdc_tool/remote_bootstrap.py:706-792](file://rdc_tool/remote_bootstrap.py#L706-L792)
- [docs/public-contract.md](file://docs/public-contract.md)

## 端口转发：占用、超时与进程关系

### 绑定与保护

`bootstrap_android_remote` 会分配一个本地 TCP 端口，并使用 `--no-rebind` 将本地端口转发到设备的 `localabstract:renderdoc_<port>`。

关键行为：

1. 本地端口在 bootstrap 开始前分配，保存在 `result.port`。
2. Forward 使用 `result.forward_spec`，通常是 `tcp:<port>`。
3. 目标设备 side 使用 `localabstract:renderdoc_{remote_port}`，而非 TCP 端口。
4. cleanup 时会验证 forward 的 ownership，防止删除不属于本次 bootstrap 的映射。

```mermaid
flowchart LR
    Local["本地 127.0.0.1:port"] --> ADBLocal["adb forward --no-rebind tcp:<port>"]
    ADBLocal --> ADBDevice["设备侧 adb forward"]
    ADBDevice --> Abstract["localabstract:renderdoc_<port>"]
    Abstract --> Socket["设备进程监听套接字"]
```

**图示来源**
- [rdc_tool/remote_bootstrap.py:920-992](file://rdc_tool/remote_bootstrap.py#L920-L992)
- [rdc_tool/remote_bootstrap.py:1120-1240](file://rdc_tool/remote_bootstrap.py#L1120-L1240)

### daemon/worker 如何保证端口在会话生命周期内可用

从该模块的行为可以看出：

- Bootstrap 只在一次连接准备期间持有 and 记录 owned state。
- cleanup 会检查：
  - forward 是否与预期一致；
  - 如果 PID 变化，不再强制 stop 或 remove。
- 对于上层 daemon/worker 来说，通常应由拥有远端 connection 或 session 的组件保存 `AndroidBootstrapResult`，并在销毁会话时执行清理。
- 模块自身没有“守护整个 worker 进程生命周期并自动清理”的长期任务，因为它只负责单次 bootstrap 的事务化生命周期。

也就是说：**端口转发的生命周期应与远端连接或会话保持一致，而不是无限期保留。**

### 清理流程

`cleanup_android_remote` 按以下顺序处理：

1. 如果 `created_forward` 为真，列出 ADB forwards，确认 ownership 后尝试 `--remove`。
2. 若 ownership 变化或删除后仍存在非预期映射，抛出错；若确认不存在则跳过删除。
3. 如果 `started_activity` 为真，比较当前 PID 与 `owned_pids`，只在 ownership 相同的情况下调用 `am force-stop`。
4. 清理本地临时配置文件。

任何一项错误都会被收集，但不一定立即终止清理——除非需要防止误删外部资源时抛出明确的 `AndroidRemoteBootstrapError`。

**本节来源**
- [rdc_tool/remote_bootstrap.py:1120-1240](file://rdc_tool/remote_bootstrap.py#L1120-L1240)
- [rdc_tool/remote_bootstrap.py:920-992](file://rdc_tool/remote_bootstrap.py#L920-L992)

## 与公共契约的关系

### 网络/unavailable/local_replay_unsupported 的区分

public contract 对错误分类和回放语义有更高层次的定义：

- **network/unavailable 类问题**：例如 ADB 连接断开、daemon 无响应、worker 失去、远端连接中断。这些属于运行时基础设施失败，不应直接等同 replay session 失败。
- **local_replay_unsupported**：是指本机运行库不能回放 capture 中指定的图形 API，需要在连接远端后通过远端 id 回放。这是一种能力层面的拒绝，不是网络连接失败，也不是回放健康状态的动态变化。
- **replay fatal error 与健康探测**：即使远端连接成功，也需要检查回放 controller 的健康状态；健康探测缺失不代表回放健康。

因此，bootstrap 层应优先抛出与 ADB/设备/远端基础设施相关的结构化错误，而不应该把“ADB 暂时不可达”包装成“回放会话已结束/不可恢复”。

### 执行预算与会话边界

public contract 强调：

- 大多数操作没有固定总时长，而是受“无进展”预算约束。
- 只有当一个操作既没有原生调用帧，也没有进度事件时，才判定为卡住。
- 超时或原生故障的结果可能是未知的，消费者仍须核查 context、session、lease 以及 replay 健康。

这与 `ConnectionBudget` 的职责高度一致：它限制连接准备的静默等待，同时让持续进度的 bootstrap 可以继续推进。

**本节来源**
- [docs/public-contract.md](file://docs/public-contract.md)
- [rdc_tool/remote_bootstrap.py:39-80](file://rdc_tool/remote_bootstrap.py#L39-L80)
- [rdc_tool/remote_bootstrap.py:920-992](file://rdc_tool/remote_bootstrap.py#L920-L992)

## 关键异常路径与源码对照

下面按错误来源给出典型异常路径及其在源码中的位置。

| 异常场景 | 抛出位置/相关函数 | 错误标识/行为 | 说明 |
|---|---|---|---|
| ADB 工具不可用 | `resolve_adb_path` | `adb_unavailable` | 底层 `HostToolUnavailableError` 被转换为结构化错误 |
| ADB server 无法启动 | `_bootstrap_android_remote` 调用 `start-server` | `adb_server_start_failed` | 连接入口的第一个副作用前失败 |
| ADB server 地址无效 | `_select_android_device` | `adb_devices_failed` | ADB server endpoint 解析失败 |
| ADB 查询 OSError | `_select_android_device` | `adb_devices_failed` | 例如 ADB server 断开 |
| ADB 响应格式非法 | `_query_adb_server`、`_select_android_device` | `adb_devices_invalid_response` | status/payload 长度或设备列表语法不正确 |
| ABI 不可确定 | `detect_device_arch` | `android_abi_unknown` | 三个属性全部无法解析 |
| ABI 属性读取失败 | `detect_device_arch` | `android_abi_probe_failed` | 具体 getprop 失败 |
| APK 缺失 | `_read_android_helper_apk` / `_helper_snapshot` | `android_apk_missing` | 目标 APK 文件不存在 |
| APK 签名/包名无效 | `_read_android_helper_apk` / `_helper_snapshot` | `android_apk_invalid` | 包名不匹配或 APK 结构损坏 |
| PackageManager 查询失败 | `_ensure_android_helper_installed` | `android_package_probe_failed` | `pm list packages` 输出异常 |
| 安装失败 | `_install_android_helper` | `android_apk_install_failed` | 包括 parse fail、install fail，但更新冲突会触发降级修复 |
| 卸载冲突包失败 | `_install_android_helper` 不兼容分支 | `android_apk_uninstall_failed` | 只能卸载自己确认可清理的旧包 |
| repair 前清理失败 | `repair_incompatible_android_helper` | `android_cleanup_failed` | 停止或释放失败 |
| repair 过程中进程重启 | `repair_incompatible_android_helper` | `remote_repair_state_changed` | 期望稳定状态但 process 又活了 |
| Activity 启动失败且无 PID | `_start_android_helper` | `android_remote_launch_failed` | 启动命令失败且未观察到 helper PID |
| Activity 启动超时无 PID | `_start_android_helper` | `android_remote_launch_failed` | 连接 budget 结束仍未启动 |
| Abstract socket 不可见 | `_list_renderdoc_socket_ports` | `android_socket_probe_failed` | `/proc/net/unix` 不可读 |
| 未发现远端 socket | `_select_remote_socket_port` | `android_remote_socket_missing` | requested port 未在 after ports 中找到 |
| 远端 socket 模糊 | `_select_remote_socket_port` | `android_remote_socket_ambiguous` | 多个匹配端口无法唯一选择 |
| Forward 建立失败 | `forward_android_target` / `_prepare_android_service_steps` | `adb_forward_failed` | `adb forward` 非零或超时 |
| Forward 清理所有权变化 | `cleanup_android_remote` | `adb_forward_ownership_changed` | 防止意外删除其他客户端建立的 forward |
| Forward 清理未确认 | `cleanup_android_remote` | `adb_forward_cleanup_unconfirmed` | remove 后仍有非预期 mapping |
| 停止进程所有权变化 | `cleanup_android_remote` | `android_helper_ownership_changed` | 禁止杀 PID 变化的其它进程 |
| Activity stop 失败 | `cleanup_android_remote` | `android_remote_stop_failed` | `am force-stop` 失败 |
| 安装验证超时 | `_wait_for_android_install` | `remote_install_unconfirmed` | 连接 budget 结束但未确认安装结果 |
| 连接预算到期 | `ConnectionBudget.remaining` | `remote_connect_timeout` | 长时间无进度 |
| 连接请求取消 | `ConnectionBudget.remaining` | `remote_connect_cancelled` | 协作式取消 |

### 失败处理主干

`_prepare_android_service` 是所有准备步骤的 try/except 包裹：

```mermaid
flowchart TD
    Enter["_prepare_android_service"] --> TrySteps["执行 _prepare_android_service_steps"]
    TrySteps --> Success["返回 AndroidBootstrapResult"]
    TrySteps --> FailBase{"非 AndroidRemoteBootstrapError？"}
    FailBase -->|是| TryCleanup["尝试 cleanup_android_remote"]
    FailBase -->|否| AttachStage["附加 stage/install/cleanup 信息"]
    AttachStage --> CleanupAgain["cleanup_android_remote"]
    TryCleanup --> CleanupErrors{"有清理错误？"}
    CleanupErrors -->|是| WrapError["包装为 bootstrap 失败或附加细节"]
    CleanupErrors -->|否| ReRaise["重新抛出原异常"]
    CleanupAgain --> AttachStage
    AttachStage --> ReRaise
```

**图示来源**
- [rdc_tool/remote_bootstrap.py:920-992](file://rdc_tool/remote_bootstrap.py#L920-L992)

**本节来源**
- [rdc_tool/remote_bootstrap.py:177-456](file://rdc_tool/remote_bootstrap.py#L177-L456)
- [rdc_tool/remote_bootstrap.py:520-992](file://rdc_tool/remote_bootstrap.py#L520-L992)
- [rdc_tool/remote_bootstrap.py:1080-1240](file://rdc_tool/remote_bootstrap.py#L1080-L1240)
- [rdc_tool/core/errors.py](file://rdc_tool/core/errors.py)

## 重试策略建议

面向 Agent 的重试策略，应按错误是否可自愈来分类：

### 可自动重试

| 条件 | 建议 | 理由 |
|---|---|---|
| `adb_unavailable`、`adb_devices_failed`、`adb_server_start_failed` | 短延迟重试 1–3 次 | ADB driver、USB 枚举、server 启动波动属于短暂基础设施问题 |
| `adb_devices_invalid_response` | 最多重试 2 次，带指数退避 | 可能是 ADB server 半响应的帧 |
| `remote_connect_timeout` 且阶段处于 socket 扫描或 install 观察 | 重试 | abstract socket 可能延迟出现，PackageManager 提交也可能慢 |
| 启动 Activity 后因 PID 延迟未出现而超时 | 允许有限次数重试 | Android 进程启动存在抖动 |
| forward 建立时偶发错误 | 最多重试 1–2 次 | ADB forward 可能短暂争用或 busy |

注意：重试前应尽可能消费掉已持有的中间状态。例如，如果 APK 可能已在设备侧写入但本地客户端超时，应走 `inspect_android_installation` 路径确认安装状态，而不是盲目再次 `install`。

### 不可自动重试或需要恢复提示

| 条件 | 建议行为 | 理由 |
|---|---|---|
| `android_apk_missing` | 提示用户或 Agent 刷新分发源 | 本地缺少打包产物，重试也不会获得新文件 |
| `android_apk_invalid` | 停止并重载正确 APK | 文件损坏或包名不匹配不是网络问题 |
| `android_remote_socket_missing` | 提示设备进程未就绪，不直接判定 replay 失败 | 可能只是渲染服务端还未暴露 socket |
| `android_remote_socket_ambiguous` | 要求明确端口或重建连接 | 多个活跃端点时不能猜测选择 |
| `android_remote_launch_failed` | 检查设备日志、ADB logcat、权限和用户交互 | 可能是权限、SELinux、UI 权限或未授权弹窗导致 |
| `android_cleanup_failed`、`android_helper_ownership_changed` | 上报需要人工或上层恢复的流程 | 清理失败意味着状态不明确，不应静默继续 |
| `adb_forward_cleanup_unconfirmed` | 报告远端 forward 残留风险 | 不应假定转发已被安全移除 |
| `local_replay_unsupported` | 引导切换远端 playback，不视为网络错误 | 这是能力拒绝 |
| replay health 失效 | 走 recovery/restart 流程，不把 bootstrap 成功当作回放健康凭证 | 本阶段不检查 replay controller 的致命状态 |

### 推荐的重试分层伪流程

```mermaid
flowchart TD
    Attempt["尝试连接 bootstrap"] --> Result{"是否抛出 AndroidRemoteBootstrapError？"}
    Result -->|否| ReturnSuccess["返回 AndroidBootstrapResult"]
    Result -->|是| Classify["按错误分类决策"]
    Classify --> Transient{"是否短暂且可自愈？"}
    Transient -->|是| Retry["退避重试，不超过上限"]
    Retry --> Attempt
    Transient -->|否| UpgradeHint["生成恢复提示"]
    UpgradeHint --> Category{"是否需要上层降级？"}
    Category -->|是| Fallback["切换到上游方案<br/>例如远端 replay 或人工干预"]
    Category -->|否| Report["报告为 runtime/permission/io 错误"]
    ReturnSuccess --> VerifyHealth["远端连接后检查 replay health"]
    VerifyHealth --> ReplayOk{"回放健康？"}
    ReplayOk -->|否| ReplayRestart["按 replay 健康流程恢复"]
    ReplayOk --> UseSession["使用该 session 或新建 session"]
```

这条策略的重点是：

1. bootstrap 层的网络或 ADB 错误可以有限重试。
2. 一旦 APK signature、ABI mismatch、cleanup ownership、抽象 socket 缺失等问题出现，不应反复隐式重试。
3. 所有清理失败的错误都应向上汇报，因为此时设备侧可能存在未知残留。
4. 连接成功后的 replay health 检查必须单独进行，不能作为 bootstrap 成功的补偿手段。

**本节来源**
- [rdc_tool/remote_bootstrap.py:520-992](file://rdc_tool/remote_bootstrap.py#L520-L992)
- [rdc_tool/remote_bootstrap.py:1080-1240](file://rdc_tool/remote_bootstrap.py#L1080-L1240)
- [docs/public-contract.md](file://docs/public-contract.md)

## 结论

`rdc_tool/remote_bootstrap.py` 的核心职责是把一组分布式前提——主机 ADB、设备序列号、设备 ABI、RenderDocCmd APK、安装状态、抽象 socket 和 ADB forward——逐步验证成一个稳定的 `AndroidBootstrapResult`。它既是“连接入口”，也是“远端基础设施事务”：成功时返回可用于建立 `renderdoccmd` 连接的本地端点，失败时提供结构化错误和尽量安全的清理。

最重要的实践约定是：

- bootstrap 成功只表示“本工具准备阶段的必要前置已就位”；
- 真正的 replay session 可用性必须由连接后的高层健康检查确认；
- ADB 和抽象 socket 相关失败应优先归类为连接/运行时问题，而不要直接等同于 replay session 已销毁；
- `local_replay_unsupported` 是能力拒绝，应引导远端回放，而不是当作 ADB 网络错误；
- ADB forward 和设备侧进程清理应遵守 ownership 约束，宁可报告残留，也不要删除非本工具创建的资源。