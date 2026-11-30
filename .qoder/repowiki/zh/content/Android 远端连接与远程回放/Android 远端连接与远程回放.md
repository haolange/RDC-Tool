# Android 远端连接与远程回放

<cite>
**本文引用的文件**
- [remote_bootstrap.py](file://rdc_tool/remote_bootstrap.py)
- [android_apk_identity.py](file://rdc_tool/android_apk_identity.py)
- [android_install_state.py](file://rdc_tool/android_install_state.py)
- [host_tools.py](file://rdc_tool/host_tools.py)
- [remote_target.py](file://rdc_tool/runtime/remote_target.py)
- [remote_session.py](file://rdc_tool/runtime/remote_session.py)
- [session_recovery.py](file://rdc_tool/runtime/session_recovery.py)
- [runtime_lifecycle.py](file://rdc_tool/runtime/runtime_lifecycle.py)
- [troubleshooting.md](file://docs/troubleshooting.md)
- [test_remote_bootstrap.py](file://tests/test_remote_bootstrap.py)
</cite>

## 目录
1. [引言](#引言)
2. [项目结构](#项目结构)
3. [核心组件](#核心组件)
4. [架构总览](#架构总览)
5. [详细组件分析](#详细组件分析)
6. [依赖关系分析](#依赖关系分析)
7. [性能考量](#性能考量)
8. [故障排查指南](#故障排查指南)
9. [结论](#结论)

## 引言
本文解释调用 `remote.connect` 后，RDC-Tool 如何完成 Android 远端准备、ADB 能力检查、RenderDocCmd 启动、端口转发、抽象 socket 检测、renderdoccmd 连接预算校验，最终建立可用于 replay 的 remote handle 或 remote session。文中区分“设备存在”和“服务可用”，也严格区分“PNG 显示映射输出”与“成功呈现”。Agent 应依据结构化失败码执行重试与降级，而不是盲目重复启动设备流程。

## 项目结构
Android 远端链路由三层代码协作：
- Bootstrap 层：负责 ADB、APK Identity、设备 ABI、安装/修复、forward 和 abstract socket 探测。
- Runtime 远端目标层：封装 RenderDoc C++ API 的 `_connect_remote_endpoint`、服务端可用性等待、版本修复与远程对象创建。
- Session 管理层：把 remote_id 作为可复用的跨上下文句柄，记录 lease、context scope、持久化恢复数据。

```mermaid
graph TB
    Caller["调用方<br/>remote.connect"] --> Bootstrap["Bootstrap 层<br/>remote_bootstrap.py"]
    Bootstrap --> ADB["ADB 设备与抽象 socket"]
    Bootstrap --> Helper["Android RenderDocCmd helper"]
    Bootstrap --> Forward["ADB forward"]
    Bootstrap --> RuntimeTarget["Runtime 远端目标层<br/>remote_target.py"]
    RuntimeTarget --> RenderDoc["RenderDoc C++ 接口"]
    RuntimeTarget --> SessionLayer["Session 管理层<br/>remote_session.py"]
    SessionLayer --> Handle["RemoteHandle / RemoteSession"]
```

**图表来源**
- [remote_bootstrap.py:106-250](file://rdc_tool/remote_bootstrap.py#L106-L250)
- [remote_target.py:1-200](file://rdc_tool/runtime/remote_target.py#L1-L200)
- [remote_session.py:1-200](file://rdc_tool/runtime/remote_session.py#L1-L200)

**节来源**
- [remote_bootstrap.py:1-120](file://rdc_tool/remote_bootstrap.py#L1-L120)
- [remote_target.py:1-200](file://rdc_tool/runtime/remote_target.py#L1-L200)
- [remote_session.py:1-200](file://rdc_tool/runtime/remote_session.py#L1-L200)

## 核心组件
| 组件 | 职责 | 关键状态或返回值 |
|---|---|---|
| ConnectionBudget | 单连接尝试的无进展窗口和取消信号 | `window_s`、`deadline`、`cancelled` |
| AndroidBootstrapResult | 记录 bootstrap 全过程事实 | `device_serial`、`package_name`、`installed_apk`、`started_activity`、`created_forward`、`owned_pids` |
| AndroidBootstrapOptions | bootstrap 输入 | `device_serial`、`local_port`、`expected_version`、`progress`、`push_config` |
| AdbDevice | ADB 返回的设备信息 | `serial`、`state`、`detail` |
| RemoteHandle | 远端连接句柄，可被多个 session lease | `remote_id`、`connected`、`leased_session_ids` |
| RenderDocServerConnection | C++ 层的远程服务句柄 | 用于 Ping、Replays、Shutdown |

**节来源**
- [remote_bootstrap.py:106-250](file://rdc_tool/remote_bootstrap.py#L106-L250)
- [remote_target.py:1-100](file://rdc_tool/runtime/remote_target.py#L1-L100)
- [remote_session.py:1-150](file://rdc_tool/runtime/remote_session.py#L1-L150)

## 架构总览
一条成功的 `remote.connect` 通常包含以下顺序：
1. 解析 ADB 工具路径。
2. 启动 ADB server 并枚举设备；若指定 serial，则只检查该设备。
3. 检测设备 ABI，选择 arm32/arm64 对应的 RenderDocCmd 包名。
4. 如果已有用户 RenderDocCmd 进程，则借用其包；否则从 binaries 目录选 APK。
5. 安装或更新 helper APK，并使用 PackageManager active install sessions 确认安装结果。
6. 启动 `{package}.Loader` activity；以 `/proc/<pid>/stat` 中的 birth id 绑定 owned_pids。
7. 轮询 `/proc/net/unix`，找到 `renderdoc_<port>` 抽象 socket。
8. 对选定的唯一端口执行 `adb forward --no-rebind`。
9. 在 renderdoccmd 控制端口上等待 `CheckRemoteServerConnection` 就绪。
10. 兼容则建立 `_create_remote_server_connection`，否则进入 repair。
11. 构造 server info，并返回 bootstrap 与远程连接。
12. remote_session 将其包装为 RemoteHandle，供后续 open_replay 复用。

```mermaid
sequenceDiagram
    participant Caller as "调用方"
    participant RT as "remote_target.py"
    participant RB as "remote_bootstrap.py"
    participant ADB as "ADB/设备"
    participant RD as "RenderDoc C++"

    Caller->>RT: remote.connect
    RT->>RB: bootstrap_android_remote(remote_port, options)
    RB->>ADB: start-server / devices-l / getprop
    RB->>ADB: install/repair helper if needed
    RB->>ADB: am start {package}.Loader
    RB->>ADB: /proc/net/unix renderdoc_*
    RB->>ADB: forward localabstract:renderdoc_{port}
    RT->>RD: CheckRemoteServerConnection(url)
    RD-->>RT: ready or compatible error
    RT->>RD: CreateRemoteServerConnection(url)
    RD-->>RT: RemoteServer
    RT-->>Caller: bootstrap + RemoteHandle
```

**图表来源**
- [remote_target.py:110-200](file://rdc_tool/runtime/remote_target.py#L110-L200)
- [remote_bootstrap.py:860-1015](file://rdc_tool/remote_bootstrap.py#L860-L1015)
- [remote_bootstrap.py:1015-1240](file://rdc_tool/remote_bootstrap.py#L1015-L1240)

**节来源**
- [remote_target.py:110-200](file://rdc_tool/runtime/remote_target.py#L110-L200)
- [remote_bootstrap.py:860-1240](file://rdc_tool/remote_bootstrap.py#L860-L1240)

## 详细组件分析

### Bootstrap 阶段顺序与 Connection Budget
bootstrap 并非简单“装 apk→连端口”，而是按 stage 追踪的准备流：
- `checking`：ADB 与设备可用性。
- `installing`：helper APK 安装包，包括 downgrade 和签名冲突修复。
- `starting`：启动 Loader activity。
- 最终通过 abstract socket 与 forward 完成实际连接。

ConnectionBudget 的作用不是单一固定超时，而是“每次进展刷新 deadline”的窗口模型。任何 ADB、RenderDoc 原生查询、子进程调用都经过统一的无进展检查；取消信号来自当前请求作用域。

```mermaid
flowchart TD
    Start(["连接开始"]) --> ResolveAdb["解析 ADB 路径"]
    ResolveAdb --> Enumerate["devices-l 枚举设备"]
    Enumerate --> ABI["detect_device_arch"]
    ABI --> Borrow{"是否已运行 RenderDocCmd？"}
    Borrow -->|是| UseExisting["复用现有包"]
    Borrow -->|否| SelectApk["选择 packaged APK"]
    UseExisting --> EnsureHelper["_ensure_android_helper_installed"]
    SelectApk --> EnsureHelper
    EnsureHelper --> InstallState["_inspect_android_install_state"]
    InstallState --> WaitInstall{"安装明确完成？"}
    WaitInstall -->|未决| LoopInspect["轮询 PackageManager"]
    LoopInspect --> WaitInstall
    WaitInstall --> StartActivity["am start -W Loader"]
    StartActivity --> OwnedPids["观察 /proc/{pid}/stat"]
    OwnedPids --> SocketProbe["扫描 /proc/net/unix"]
    SocketProbe --> ChoosePort{"socket 数量 == 1？"}
    ChoosePort -->|是| Forward["adb forward localabstract"]
    ChoosePort -->|否| SocketError["socket_missing 或 ambiguous"]
    Forward --> CheckEndpoint["CheckRemoteServerConnection"]
    CheckEndpoint --> Repair{"兼容？"}
    Repair -->|不兼容| RepairHelper["repair_incompatible_android_helper"]
    RepairHelper --> RecheckEndpoint["重新检查"]
    RecheckEndpoint --> CreateConn["CreateRemoteServerConnection"]
    CreateConn --> Handle["返回 RemoteHandle"]
    SocketError --> Fail["抛出 structured failure"]
```

**图表来源**
- [remote_bootstrap.py:148-200](file://rdc_tool/remote_bootstrap.py#L148-L200)
- [remote_bootstrap.py:553-646](file://rdc_tool/remote_bootstrap.py#L553-L646)
- [remote_bootstrap.py:925-1015](file://rdc_tool/remote_bootstrap.py#L925-L1015)

**节来源**
- [remote_bootstrap.py:148-200](file://rdc_tool/remote_bootstrap.py#L148-L200)
- [remote_bootstrap.py:553-646](file://rdc_tool/remote_bootstrap.py#L553-L646)
- [remote_bootstrap.py:925-1015](file://rdc_tool/remote_bootstrap.py#L925-L1015)

### APK Identity：产物、安装状态与异常分支
APK Identity 由 `android_apk_identity.py` 直接从本地 APK 的 binary XML AndroidManifest 中提取 package 和 versionCode，并计算 sha256。它不依赖 ADB，也不读取外部元数据。

关键关系如下：
- 待安装 APK：使用 `read_apk_identity(apk_path)` 得到预期身份。
- 已安装 APK：通过 `pm path` 查基址，再用 `sha256sum` 比对。
- 仅借用正在运行的 helper：可能没有本地 APK，但可通过对应 packaged APK 补足目标 identity。
- Android PackageManager active install sessions：解析严格，必须看到明确的会话头、唯一 session id、唯一 package、可识别的生命周期标志和最终状态。

典型判定逻辑：
```mermaid
flowchart TD
    ReadApk["读取本地 APK manifest"] --> InstalledPath["adb pm path 定位 installed base.apk"]
    InstalledPath --> InstalledDigest["adb sha256sum installed base.apk"]
    InstalledDigest --> Compare{"digest 与目标一致？"}
    Compare -->|一致| Matched["apk_identity_status=matched"]
    Compare -->|不一致| Different["apk_identity_status=different"]
    InstalledPath -->|不存在| Missing["installed_apk_missing"]
    InstalledPath -->|多行| Split["installed_apk_split_or_ambiguous"]
    InstalledPath -->|格式非法| PathInvalid["installed_apk_path_invalid"]
```

**图表来源**
- [android_apk_identity.py:1-77](file://rdc_tool/android_apk_identity.py#L1-L77)
- [remote_bootstrap.py:599-694](file://rdc_tool/remote_bootstrap.py#L599-L694)
- [android_install_state.py:1-50](file://rdc_tool/android_install_state.py#L1-L50)

异常处理要点：
- 缺失目标版本：当 expected_version 为空时，native handshake 仍是权威；只有观察到 installed_version_code 且与 target_version_code 不同才会触发 update。
- 重复安装：PackageManager 输出中存在重复 session id 或未知字段布局会直接报错，不应绕过。
- 签名变更或不兼容：`INSTALL_FAILED_UPDATE_INCOMPATIBLE` 导致卸载后重装，`install_mode="force_replace"`，`uninstalled_existing=true`。
- downgrade：update 加 downgrade=true 才允许降版本。
- 非正常安装回执：installer 同时返回 success 与 INSTALL_FAILED_* 时，走二次验证分支并拒绝假装成功。

**节来源**
- [android_apk_identity.py:1-77](file://rdc_tool/android_apk_identity.py#L1-L77)
- [android_install_state.py:1-50](file://rdc_tool/android_install_state.py#L1-L50)
- [remote_bootstrap.py:502-646](file://rdc_tool/remote_bootstrap.py#L502-L646)
- [remote_bootstrap.py:599-694](file://rdc_tool/remote_bootstrap.py#L599-L694)
- [test_remote_bootstrap.py:149-246](file://tests/test_remote_bootstrap.py#L149-L246)

### Connection Budget：retry、structured failure 与 recovery hint
ConnectionBudget 支持三种关键语义：
- 进度推进：每报告一个阶段，deadline 前移；慢操作不会死等固定时长。
- 取消传播：request.cancelled.set 会让 remaining() 抛 `remote_connect_cancelled`。
- 超时：超过 budget.deadline 抛 `remote_connect_timeout`。

在远端连接流程中：
- ADB、subprocess、RenderDoc 原生调用都会消耗 budget.remaining()。
- `_wait_for_remote_endpoint` 对 busy/incompatible/mismatch 做分类：busy 和 incompatible 被视作终端状态。
- incompatible/version mismatch 时优先修复辅助服务，不直接放弃连接。
- busy 情况下不抢占，也不重装。
- `local_replay_unsupported` 发生在本地 replay 能力判断阶段，表示“本主机不支持该 capture API”，不应理解为远端 adb 不可用。

```mermaid
flowchart TD
    Begin["budget.remaining()"] --> Cancelled{"cancelled 已设置？"}
    Cancelled -->|是| CancelError["抛出 remote_connect_cancelled"]
    Cancelled -->|否| Deadline{"剩余 <= 0？"}
    Deadline -->|是| TimeoutError["抛出 remote_connect_timeout"]
    Deadline -->|否| Progress["继续调用下一阶段"]
```

**图表来源**
- [remote_bootstrap.py:106-147](file://rdc_tool/remote_bootstrap.py#L106-L147)
- [remote_target.py:28-100](file://rdc_tool/runtime/remote_target.py#L28-L100)
- [docs/troubleshooting.md:101-118](file://docs/troubleshooting.md#L101-L118)

**节来源**
- [remote_bootstrap.py:106-147](file://rdc_tool/remote_bootstrap.py#L106-L147)
- [remote_target.py:28-100](file://rdc_tool/runtime/remote_target.py#L28-L100)
- [docs/troubleshooting.md:87-118](file://docs/troubleshooting.md#L87-L118)

### Remote Handle 与 Remote Session：remote_id 复用、handle_consumed 与重连
RemoteHandle 由 live_state 持有，可作为“连接资源租赁单元”被多个 session 引用。它的生命周期语义比单个 RPC 长：
- 同一 context 内的 `capture.open_replay` 会复用 existing live_handle。
- session 建立时调用 `_register_remote_session_lease`，把 session_id 加入 leased_session_ids，并在 context snapshot 中记录 `consumed_by_session_id`。
- `_assert_remote_handle_context` 阻止来自不同 origin_context 的 reuse。
- 当最后一个 session 释放 lease，snapshot 可回到 `live_handle`；仍有活跃 session 时保持 `session_owned`。
- 句柄消费后不能重复打开新 replay：诊断说明应返回 `remote_handle_consumed`，Agent 需要走远端恢复或重建。

```mermaid
classDiagram
    class RemoteHandle {
        +string remote_id
        +bool connected
        +string host
        +int port
        +list leased_session_ids
        +string leased_session_id
        +dict bootstrap
        +dict detail
    }
    class RemoteSessionLease {
        +string session_id
        +list active_session_ids
    }
    class ContextSnapshot {
        +string state
        +string consumed_by_session_id
        +string origin_remote_id
    }
    RemoteHandle --> RemoteSessionLease : "租赁"
    ContextSnapshot --> RemoteHandle : "引用"
```

**图表来源**
- [remote_session.py:87-200](file://rdc_tool/runtime/remote_session.py#L87-L200)
- [runtime_lifecycle.py:66-117](file://rdc_tool/runtime/runtime_lifecycle.py#L66-L117)

**节来源**
- [remote_session.py:60-200](file://rdc_tool/runtime/remote_session.py#L60-L200)
- [runtime_lifecycle.py:66-117](file://rdc_tool/runtime/runtime_lifecycle.py#L66-L117)

#### 连接断开后的重连策略与 session 恢复语义
持久化恢复不在原句柄无效时盲目重启整个 bootstrap，而是：
1. 从 session record 中取 transport、endpoint、requested_host/port、options、bootstrap_detail。
2. 如果是 adb_android，强制 requested_port 从 bootstrap_detail.remote_port 获取。
3. 若 origin_remote_id 已在内存中且仍 connected，直接复用。
4. 否则先尝试退役之前恢复阶段的 android forward，避免旧 forward 所有权冲突。
5. 再次调用 `_connect_remote_endpoint`，重建 remote_server 和新 RemoteHandle。
6. 如果新 bootstrap_result 有值，保留 recovered ownership，以便后续清理不再重复停止 helper。

```mermaid
flowchart TD
    LoadRecord["加载持久化 session record"] --> Transport{"transport == adb_android？"}
    Transport -->|是| FixPort["使用 bootstrap_detail.remote_port"]
    Transport -->|否| KeepRequested["使用 requested_host/port"]
    FixPort --> InMemory{"origin_remote_id 已连接？"}
    KeepRequested --> InMemory
    InMemory -->|是| Reuse["复用 live handle"]
    InMemory -->|否| RetireForward["退役旧 recovery forward"]
    RetireForward --> Reconnect["reconnect remote endpoint"]
    Reconnect --> Ownership{"有新 bootstrap_result？"}
    Ownership -->|是| RetainOwnership["retain_recovered_android_ownership"]
    Ownership -->|否| BuildHandle["构造 RemoteHandle"]
```

**图表来源**
- [session_recovery.py:94-160](file://rdc_tool/runtime/session_recovery.py#L94-L160)
- [remote_bootstrap.py:1202-1240](file://rdc_tool/remote_bootstrap.py#L1202-L1240)

**节来源**
- [session_recovery.py:94-160](file://rdc_tool/runtime/session_recovery.py#L94-L160)
- [remote_bootstrap.py:1163-1240](file://rdc_tool/remote_bootstrap.py#L1163-L1240)

### 设备呈现判定与 PNG export
仓库文档明确指出：**PNG 成功不能证明 Android 屏幕已呈现**。设备渲染到屏幕属于应用层呈现语义，而 RDC-Tool 的远端连接目标是让 `renderdoccmd` 暴露 RenderDoc 远端服务；之后 replay 是否能得到最终 output，取决于回放后端、Present 事件、framebuffer/attachment 绑定、PIXEL_TRACE 或 SaveTexture 等能力。

因此，“设备存在”“ADB device”“service reachable”不等于“已成功绘制最后一帧”。Agent 应该按契约分别收集：
- 连接证据：server_info.transport=adb_android、endpoint、capabilities.supported_replays、bootstrap.detail。
- 呈现证据：对应 replay session 中 Present/PresentSyncQueue/framebound 等可验证事件，而不是把 `export texture` 或 PNG 截图当作全部事实。
- 错误证据：structured failure 中的 code、stage、cleanup_errors、renderdoc_status。

**节来源**
- [docs/troubleshooting.md:101-118](file://docs/troubleshooting.md#L101-L118)
- [docs/troubleshooting.md:119-128](file://docs/troubleshooting.md#L119-L128)
- [remote_target.py:40-100](file://rdc_tool/runtime/remote_target.py#L40-L100)

### 两条典型失败分支树
#### 分支一：Android APK 安装或 signature 不兼容
```mermaid
flowchart TD
    Start["bootstrap_android_remote"] --> PackageProbe{"pm list packages 命中？"}
    PackageProbe -->|否| Install["install --force-queryable"]
    PackageProbe -->|是| VersionCheck{"期望版本可用？"}
    VersionCheck -->|不需要| Keep["existing, preserved"]
    VersionCheck -->|需要| Snapshot["_helper_snapshot"]
    Snapshot --> Mismatch{"versionCode != target_version_code？"}
    Mismatch -->|否| Keep
    Mismatch -->|是| InstallAgain["install -r/-d"]
    InstallAgain --> Downgrade{"INSTALL_FAILED_VERSION_DOWNGRADE？"}
    Downgrade -->|是| ForceDowngrade["update+downgrade=true"]
    Downgrade -->|否| Incompat{"INSTALL_FAILED_UPDATE_INCOMPATIBLE？"}
    Incompat -->|是| Uninstall["uninstall 后 force_replace"]
    Incompat -->|否| InstallFailed["android_apk_install_failed"]
    Uninstall --> Reinstall["重新安装"]
```

**图表来源**
- [remote_bootstrap.py:502-646](file://rdc_tool/remote_bootstrap.py#L502-L646)
- [test_remote_bootstrap.py:149-246](file://tests/test_remote_bootstrap.py#L149-L246)

**节来源**
- [remote_bootstrap.py:502-646](file://rdc_tool/remote_bootstrap.py#L502-L646)
- [test_remote_bootstrap.py:149-246](file://tests/test_remote_bootstrap.py#L149-L246)

#### 分支二：抽象 socket 不可见或端口不明确
```mermaid
flowchart TD
    ActivityStarted["activity started"] --> ProbeSocket["cat /proc/net/unix"]
    ProbeSocket --> ValidRows{"行是否符合 unix socket 表头？"}
    ValidRows -->|否| SocketUnknown["android_socket_probe_failed"]
    ValidRows -->|是| FilterPorts["匹配 @renderdoc_{port}"]
    FilterPorts --> None{"discovered_ports 为空？"}
    None -->|是| Missing["android_remote_socket_missing"]
    None -->|否| One{"discovered_ports 数量为 1？"}
    One -->|否| Ambiguous["android_remote_socket_ambiguous"]
    One -->|是| Forward["adb forward localabstract"]
```

**图表来源**
- [remote_bootstrap.py:1034-1135](file://rdc_tool/remote_bootstrap.py#L1034-L1135)

**节来源**
- [remote_bootstrap.py:1034-1135](file://rdc_tool/remote_bootstrap.py#L1034-L1135)

## 依赖关系分析

```mermaid
graph LR
    APKIdentity["android_apk_identity.py"] --> Bootstrap["remote_bootstrap.py"]
    InstallState["android_install_state.py"] --> Bootstrap
    HostTools["host_tools.py"] --> Bootstrap
    Bootstrap --> RuntimeTarget["runtime/remote_target.py"]
    RuntimeTarget --> RemoteSession["runtime/remote_session.py"]
    RemoteSession --> SessionRecovery["runtime/session_recovery.py"]
    RuntimeLifecycle["runtime/runtime_lifecycle.py"] --> RemoteSession
```

**图表来源**
- [android_apk_identity.py:1-77](file://rdc_tool/android_apk_identity.py#L1-L77)
- [android_install_state.py:1-50](file://rdc_tool/android_install_state.py#L1-L50)
- [host_tools.py:1-84](file://rdc_tool/host_tools.py#L1-L84)
- [remote_bootstrap.py:100-160](file://rdc_tool/remote_bootstrap.py#L100-L160)
- [remote_target.py:1-60](file://rdc_tool/runtime/remote_target.py#L1-L60)
- [remote_session.py:1-120](file://rdc_tool/runtime/remote_session.py#L1-L120)
- [session_recovery.py:94-160](file://rdc_tool/runtime/session_recovery.py#L94-L160)
- [runtime_lifecycle.py:66-117](file://rdc_tool/runtime/runtime_lifecycle.py#L66-L117)

**节来源**
- [host_tools.py:12-84](file://rdc_tool/host_tools.py#L12-L84)
- [remote_bootstrap.py:100-160](file://rdc_tool/remote_bootstrap.py#L100-L160)
- [remote_target.py:1-60](file://rdc_tool/runtime/remote_target.py#L1-L60)
- [remote_session.py:1-120](file://rdc_tool/runtime/remote_session.py#L1-L120)
- [session_recovery.py:94-160](file://rdc_tool/runtime/session_recovery.py#L94-L160)

## 性能考量
- 连接预算是无进展窗，而不是纯累计超时；频繁报告 `oplog._progress` 可以延长整体窗口。
- ADB forward 使用 `--no-rebind`，避免覆盖其它工具建立的映射。
- 抽象 socket 轮询使用最多 15 秒；sleep 上限 0.25 秒，减少忙轮。
- installer join 会短暂解除连接预算，因为 Android PackageManager commit 可能持续较久；之后再回到原预算内校验。
- cleanup_android_remote 会对 ADB forward 进行归属检查，防止删除他人创建的映射。
- worker/daemon 级别的操作不应在外层再加固定毫秒级 timeout；应根据 `worker_stuck`、`daemon_lost` 等结构化状态处理。

[本节提供通用指导，不直接分析具体源码]

## 故障排查指南

### 前置条件清单
- USB 调试启用，ADB 能列出设备且状态为 `device`。
- 没有显式错误的 ADB server 配置；默认使用 bundled ADB。
- GPU/Vulkan/DXGI 能力属于 Replay 能力范围，而不是 connect 阶段必须满足的“USB 已插好”条件。
- RenderDoc 原生绑定可加载；Android helper APK 可由 tool bundle 或已存在的进程提供。
- 本机进程具备执行 `adb forward --remove` 的权限；不允许替换或删除不属于自己的 forward。

**节来源**
- [docs/troubleshooting.md:101-128](file://docs/troubleshooting.md#L101-L128)
- [runtime_lifecycle.py:20-60](file://rdc_tool/runtime/runtime_lifecycle.py#L20-L60)

### ADB 路径覆盖
环境变量键：
- `RDC_TOOL_ANDROID_ADB_PATH`：指向 adb 可执行文件；必须是绝对路径。
- `RDC_TOOL_SPIRV_TOOLS_PATH`：SPIRV tools 目录。
- `RDC_TOOL_DXC_TOOLS_PATH`：DXC 工具目录。

ADB server 地址由 `ADB_SERVER_SOCKET`、`ANDROID_ADB_SERVER_ADDRESS`、`ANDROID_ADB_SERVER_PORT` 组合解析，支持带括号 IPv6、host:port、默认 5555 等格式。

常见错误：
- `adb_server_start_failed`：无法启动或连接 ADB server。
- `adb_devices_failed`：连接合法但未获得有效设备表。
- `adb_devices_invalid_response`：响应缺少 List of devices attached 头或行不完整。
- `android_abi_unknown`：所有 ro.product.cpu.abi* 属性都解析失败。

**节来源**
- [host_tools.py:12-52](file://rdc_tool/host_tools.py#L12-L52)
- [remote_bootstrap.py:180-195](file://rdc_tool/remote_bootstrap.py#L180-L195)
- [remote_bootstrap.py:1015-1163](file://rdc_tool/remote_bootstrap.py#L1015-L1163)

### SPIRV_TOOLS_PATH 与本地 replay 限制
- `shader_build_failed`、`failure_reason=spirv_assembly_failed` 表示本地 shader 构建依赖有问题。
- `local_replay_unsupported` 是主机平台或 Capture API 不兼容造成的本地回放拒绝，例如 Linux 回放 D3D11/D3D12 capture。
- Agent 应在本地不支持回放时转向远端回放：先 `rd.remote.connect`，再使用返回的 remote_id 或恢复得到的 remote handle。

**节来源**
- [host_tools.py:12-52](file://rdc_tool/host_tools.py#L12-L52)
- [docs/troubleshooting.md:87-118](file://docs/troubleshooting.md#L87-L118)

### renderdoccmd 不可用、busy 与不兼容
- `android_remote_launch_failed`：am start 失败或 deadline 前未观察到 owned_pids。
- `android_helper_state_unknown`：/proc/pid/stat 不可读或包进程标识混乱。
- 原生 `remote_busy`：不要强制 stop 用户服务；这是临时拥塞，不是安装问题。
- `remote_version_mismatch`：native client/server 不一致，系统会尝试 repair_incompatible_android_helper。
- `android_cleanup_failed`：repair 前无法安全停止或移除原有 resource。

**节来源**
- [remote_bootstrap.py:694-730](file://rdc_tool/remote_bootstrap.py#L694-L730)
- [remote_target.py:28-100](file://rdc_tool/runtime/remote_target.py#L28-L100)
- [docs/troubleshooting.md:101-118](file://docs/troubleshooting.md#L101-L118)

### 端口占用与 abstract socket 不可见
- `android_remote_socket_missing`：timeout 前未发现 `renderdoc_<port>`，或者 request port 不在 observed set 中。
- `android_remote_socket_ambiguous`：发现多个候选端口，无法确定应该连接到哪个。
- `android_socket_probe_failed`：/proc/net/unix 输出不符合预期。
- `android_remote_socket_missing`、`android_remote_socket_ambiguous` 都不是网络层错误；它们表示设备上 RenderDoc 目标尚未暴露预期的抽象 socket。

**节来源**
- [remote_bootstrap.py:1034-1135](file://rdc_tool/remote_bootstrap.py#L1034-L1135)
- [remote_bootstrap.py:1062-1135](file://rdc_tool/remote_bootstrap.py#L1062-L1135)

### 端口转发权限与 ownership 保护
`cleanup_android_remote` 不会无条件删除 forward：它会读取 ADB server 的全局 `host:list-forward`，确认 left 和 right 完全等于自身创建的条目；如果归属已被修改，则抛 `adb_forward_ownership_changed`。

这也是为什么故障恢复中不应该手动插入或删除 forward，除非确认其 owner。

**节来源**
- [remote_bootstrap.py:1185-1240](file://rdc_tool/remote_bootstrap.py#L1185-L1240)

### 典型成功链路（Agent 参考）
1. 读取 `rdc-tool --json doctor`，确认 ADB、SPIRV、RenderDoc 原生绑定可用。
2. 调用 `rd.remote.connect`，传入可选 `device_serial`。
3. 观察 progress：checking → installing(必要时) → starting → verifying → completed。
4. 检查返回的 bootstrap.transport=`adb_android`、`device_serial`、`started_activity`、`created_forward`、`connected`。
5. 如需回放，调用 `rd.capture.open_replay`；若提示 `local_replay_unsupported`，继续使用同一 remote handle 远端回放。
6. 回放结束后关闭 session，再由运行时管理清理 forward、helper process、本地配置。

**节来源**
- [docs/troubleshooting.md:87-128](file://docs/troubleshooting.md#L87-L128)
- [remote_target.py:110-200](file://rdc_tool/runtime/remote_target.py#L110-L200)
- [remote_session.py:120-200](file://rdc_tool/runtime/remote_session.py#L120-L200)

### 典型失败分支一：安装未确认
现象：
- 抛 `remote_install_unconfirmed`，details 中包含 installation_state、observed sessions 和 reason。
原因可能是 ADB 连接中断、PackageManager 仍在 seal/commit，或已完成的安装未能转换为确定的 apk identity。

建议：
- 不要重复执行完整 `remote.connect`，除非上游调用失败。
- 查看 details.device_action.sessions，确认是否有阻塞的 Active Session。
- 只在安装确实卡住且所有者可信的情况下，由上层决定是否清理或重启 daemon。

**节来源**
- [remote_bootstrap.py:610-646](file://rdc_tool/remote_bootstrap.py#L610-L646)
- [docs/troubleshooting.md:128-141](file://docs/troubleshooting.md#L128-L141)

### 典型失败分支二：远端 busy 与句柄已消费
现象：
- 远端报 `remote_busy`。
- 随后 replay 时报 `remote_handle_consumed`。

含义：
- busy 只是 RenderDoc server 暂时不可接受新连接；不要强行卸载 helper。
- `remote_handle_consumed` 表示同一个 remote_id 已经被某个 session 打开 replay，不能再复用该句柄重新连接。

建议：
- 对 busy：等待并重试，或通过现有句柄访问。
- 对 `remote_handle_consumed`：切换到远端恢复工作流，或根据 session id 复用现有句柄；不要试图用旧 handle 再次连接。

**节来源**
- [remote_target.py:28-100](file://rdc_tool/runtime/remote_target.py#L28-L100)
- [docs/troubleshooting.md:101-118](file://docs/troubleshooting.md#L101-L118)

## 结论
Android 远端连接并不只是“ADB 连接成功”。正确链路需要依次确认：宿主工具 → ADB server → 设备序列号 → ABI → helper APK 安装 → PackageManager 安装确认 → Loader activity 启动 → abstract socket 可见 →唯一 forward → RenderDoc server 就绪 → compatible connection。

Agent 实现重试时应尊重结构化失败语义：
- 对 `remote_connect_cancelled`：视为调用方终止。
- 对 `remote_connect_timeout`：检查最后阶段，而非盲目重装。
- 对 `remote_version_mismatch`：允许 system 自动 repair，不跳过兼容性检查。
- 对 `android_remote_socket_missing` 或 `android_remote_socket_ambiguous`：检查设备上的 RenderDocCmd 是否真正启动、ABI 是否正确、是否有其他 helper 占用端口。
- 对 `adb_forward_ownership_changed`：绝不删除他人 forward。
- 对 `local_replay_unsupported`：走远端回放，而不是重复本地设备连接。
- 对 `remote_handle_consumed`：走 session 恢复或新连接，而不是复用旧 handle。

这些规则共同保证：连接失败可诊断，连接成功后句柄可复用，设备状态可观察，呈现证据不被 PNG 替代，重连和回收可安全执行。