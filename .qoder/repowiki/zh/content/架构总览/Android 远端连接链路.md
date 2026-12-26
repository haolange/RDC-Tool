# Android 远端连接链路

<cite>
**本文引用的文件**   
- [remote_bootstrap.py](file://rdc_tool/remote_bootstrap.py)
- [remote_session.py](file://rdc_tool/runtime/remote_session.py)
- [public-contract.md](file://docs/public-contract.md)
- [android-remote-cli-smoke-prompt.md](file://docs/android-remote-cli-smoke-prompt.md)
- [operations.yaml](file://rdc_tool/operation_definitions.py)
- [session_manager.py](file://rdc_tool/core/session_manager.py)
- [test_remote_bootstrap.py](file://tests/test_remote_bootstrap.py)
- [test_local_replay_support.py](file://tests/test_local_replay_support.py)
</cite>

## 目录
1. [引言](#引言)
2. [项目结构与边界](#项目结构与边界)
3. [核心组件](#核心组件)
4. [架构总览](#架构总览)
5. [Android 远程 Bootstrap 端到端流程](#android-远程-bootstrap-端到端流程)
6. [预算、重试与结构化失败](#预算重试与结构化失败)
7. [Remote Handle、生命周期与 remote_id 复用](#remote-handle生命周期与-remote_id-复用)
8. [Android 设备前置条件](#android-设备前置条件)
9. [PNG 输出与最终呈现判定边界](#png-输出与最终呈现判定边界)
10. [故障排查清单](#故障排查清单)
11. [错误映射与恢复建议](#错误映射与恢复建议)
12. [结论](#结论)

## 引言
本文聚焦 `rd.remote.connect` 的 Android 远端连接链路，覆盖远程 bootstrap 阶段的包身份解析、ADB install/repair、端口转发、抽象 socket 检测、renderdoccmd 连接预算，以及 connection_budget、重试策略和结构化失败如何暴露给调用方。此外说明 Remote handle 的生命周期、remote_id reuse 限制、`local_replay_unsupported` 与远端 target 的关系，并给出 Android 设备前置条件和针对 ADB、端口、抽象 socket、renderdoccmd 超时、远端会话失效等问题的自动修复或回退指南。

**节来源**
- [public-contract.md:1-120](file://docs/public-contract.md#L1-L120)
- [android-remote-cli-smoke-prompt.md:1-42](file://docs/android-remote-cli-smoke-prompt.md#L1-L42)

## 项目结构与边界
Android 远端连接由两个主要层次组成：

| 层次 | 文件 | 职责 |
|---|---|---|
| 远端引导层 | [remote_bootstrap.py](file://rdc_tool/remote_bootstrap.py) | 解析 ADB、选择设备、探测 ABI、读取 APK 身份、安装或升级 helper、启动 RenderDocCmd Activity、监听 abstract socket、建立 adb forward、生成 `AndroidBootstrapResult`。 |
| 会话与句柄层 | [remote_session.py](file://rdc_tool/runtime/remote_session.py) | 管理 `RemoteHandle`、上下文绑定、会话租用、`remote_handle_consumed`、远端 handle 重生、持久化 forward 清理与恢复。 |
| 公共契约 | [public-contract.md](file://docs/public-contract.md) | 定义 canonical JSON 信封、执行预算、`local_replay_unsupported`、recovery_hint 行为。 |
| Android smoke 提示 | [android-remote-cli-smoke-prompt.md](file://docs/android-remote-cli-smoke-prompt.md) | 描述 `rd.remote.connect`、渲染呈现、已有服务借用与回放验收的端到端要求。 |

```mermaid
graph TB
    Caller["调用方<br/>rd.remote.connect"]
    Bootstrap["远端引导层<br/>AndroidRemoteBootstrapError / AndroidBootstrapResult"]
    ADB["ADB 进程<br/>start-server / devices / shell / forward"]
    Device["Android 设备<br/>包安装 / Activity / Unix Socket / PM"]
    Handle["会话句柄层<br/>RemoteHandle / remote_id"]
    LocalRender["本地回放能力判断<br/>local_replay_unsupported"]
    Transport["RenderDoc 控制通道"]

    Caller --> Bootstrap
    Bootstrap --> ADB
    ADB --> Device
    Bootstrap --> Transport
    Bootstrap --> Handle
    Handle --> LocalRender
```

**图表来源**
- [remote_bootstrap.py:72-458](file://rdc_tool/remote_bootstrap.py#L72-L458)
- [remote_session.py:1-200](file://rdc_tool/runtime/remote_session.py#L1-L200)
- [public-contract.md:60-120](file://docs/public-contract.md#L60-L120)

**节来源**
- [remote_bootstrap.py:72-458](file://rdc_tool/remote_bootstrap.py#L72-L458)
- [remote_session.py:1-200](file://rdc_tool/runtime/remote_session.py#L1-L200)
- [public-contract.md:1-120](file://docs/public-contract.md#L1-L120)

## 核心组件

### AndroidRemoteBootstrapError 与 AndroidBootstrapResult
- `AndroidRemoteBootstrapError` 是唯一向上抛出的结构化错误，包含 `code`、`message`、`details`。
- `AndroidBootstrapResult` 记录整个 bootstrap 阶段的可观测状态，包括 `stage`、`install_mode`、`started_activity`、`created_forward`、`owned_pids`、`apk_identity_status`、`service_identity` 等；它不是最终连接成功回执，而是资源准备过程的审计事实。

关键设计要点：
- 所有子过程通过 `_run_subprocess` 包装，统一转换为 `AndroidRemoteBootstrapError`。
- bootstrap 失败时在外层捕获异常，注入 `remote.stage`、`installation.*`、`cleanup_errors`，让上层能按 stage 做差异化处理。

**节来源**
- [remote_bootstrap.py:33-70](file://rdc_tool/remote_bootstrap.py#L33-L70)
- [remote_bootstrap.py:120-179](file://rdc_tool/remote_bootstrap.py#L120-L179)
- [remote_bootstrap.py:870-915](file://rdc_tool/remote_bootstrap.py#L870-L915)

### ConnectionBudget 与 no-progress 预算
- `ConnectionBudget` 表示一次远端连接尝试的“无进展窗口”；每次进度上报刷新截止时间。
- 若始终没有任何 progress，预算耗尽后抛出 `remote_connect_timeout`。
- 取消信号来自当前请求的 `cancelled`，取消后立即抛出 `remote_connect_cancelled`。
- `_run_process` 把每个子进程超时都约束在预算内，并强制杀死未关闭的子进程。

这使远端 bootstrap 不只是简单超时：它可以区分“静默卡住”和“仍在移动”，同时保证取消可中断长时间 adb install。

**节来源**
- [remote_bootstrap.py:71-119](file://rdc_tool/remote_bootstrap.py#L71-L119)

## 架构总览

```mermaid
flowchart TD
    Start["开始：rd.remote.connect<br/>options.transport=adb_android"]
    ResolveAdb["解析 adb 路径<br/>resolve_adb_path"]
    SelectDevice["连接 adb server<br/>列出设备并选择 device_serial"]
    DetectArch["探测设备 ABI<br/>detect_device_arch"]
    HelperStatus{"是否已运行 RenderDocCmd？"}
    InstallHelper["读取 APK 身份并安装/更新/降级"]
    EnsureConfig["根据 SDK level 写 renderdoc.conf"]
    StartActivity["启动 Android Activity .Loader"]
    WaitSocket["等待 abstract socket renderdoc_<port>"]
    Forward["建立 adb forward<br/>tcp:local_port -> localabstract:renderdoc_<port>"]
    ObserveApk["观察设备上安装的 apk sha256"]
    Finish["返回 AndroidBootstrapResult<br/>host/port/remote_port/forward_spec"]

    Start --> ResolveAdb --> SelectDevice --> DetectArch --> HelperStatus
    HelperStatus -->|否| InstallHelper --> EnsureConfig --> StartActivity
    HelperStatus -->|是| StartActivity
    StartActivity --> WaitSocket --> Forward --> ObserveApk --> Finish
```

**图表来源**
- [remote_bootstrap.py:851-1030](file://rdc_tool/remote_bootstrap.py#L851-L1030)

**节来源**
- [remote_bootstrap.py:851-1030](file://rdc_tool/remote_bootstrap.py#L851-L1030)

## Android 远程 Bootstrap 端到端流程

### APK 身份解析
引导阶段需要确认选中的 RenderDocCmd APK 是否有效并与目标包名匹配：

| 阶段 | 实现 | 风险点 | 产物 |
|---|---|---|---|
| 确定 ABI | `detect_device_arch` 依次查 `ro.product.cpu.abilist64`、`ro.product.cpu.abilist`、`ro.product.cpu.abi` | 设备属性不可读或不合法 | arm32 / arm64 |
| 选择打包包 | `select_android_package` | 不支持 ABI 或包名不存在 | package_name + .apk path |
| 读取本地 APK | `_read_android_helper_apk` / `_helper_snapshot` | ZIP 损坏、字段缺失、签名哈希异常 | `apk_sha256`、`package_name` |
| 观察安装结果 | `_observe_installed_apk` | 包路径/哈希读取失败或不同 | `installed_apk_sha256`、`apk_identity_status` |
| 活跃进程 | `_package_pids` | pidof 返回值格式异常 | `owned_pids` |

APK identity 不等同于设备成功呈现；它只用于确保 tool 侧和 device 侧使用的 helper 二进制一致。

**节来源**
- [remote_bootstrap.py:501-586](file://rdc_tool/remote_bootstrap.py#L501-L586)
- [remote_bootstrap.py:639-718](file://rdc_tool/remote_bootstrap.py#L639-L718)
- [remote_bootstrap.py:718-747](file://rdc_tool/remote_bootstrap.py#L718-L747)

### ADB install / repair
默认策略是“保持已安装的现有 helper”，除非缺包或版本不一致且需要修复：

```mermaid
flowchart TD
    ProbeInstall["检查是否安装"]
    Exists{"已安装？"}
    Install["adb install -g --force-queryable"]
    Upgrade{"是否 update？"}
    Downgrade{"是否 versionCode 下降？"}
    Conflict{"INSTALL_FAILED_UPDATE_INCOMPATIBLE？"}
    Remove["pm uninstall 原有包"]
    Reinstall["卸载后重新安装"]
    Failure["抛 android_apk_install_failed"]

    ProbeInstall --> Exists
    Exists -->|否| Install
    Exists -->|是| CheckVersion["对比 installed_version_code 与 target"]
    CheckVersion --> Upgrade
    CheckVersion --> Downgrade
    Upgrade --> Conflict
    Downgrade --> Failure
    Conflict -->|是| Remove --> Reinstall
    Conflict -->|否| Failure
```

**图表来源**
- [remote_bootstrap.py:330-419](file://rdc_tool/remote_bootstrap.py#L330-L419)

修复逻辑严格限制范围：只有工具选中的已观察 helper 包才允许自动替换；busy 服务或未知归属的服务不会被接管。遇到签名冲突时使用 `pm uninstall` 后重装，并把安装模式标记为 `force_replace`、`uninstalled_existing=true`，作为可追踪的重构动作。

**节来源**
- [remote_bootstrap.py:330-419](file://rdc_tool/remote_bootstrap.py#L330-L419)
- [remote_bootstrap.py:420-458](file://rdc_tool/remote_bootstrap.py#L420-L458)

### Port forwarding
抽象 socket 发现成功后才会建立 adb forward：

1. 先扫描 `/proc/net/unix`，从 `Path` 字段提取形如 `renderdoc_<port>` 的 abstract socket。
2. 仅接受受控端口范围 `_ANDROID_TARGET_CONTROL_PORTS = range(38920, 38928)`。
3. 使用 `_select_remote_socket_port` 解析请求端口：
   - 如果用户指定 port 且在新增端口中出现，就使用该 port。
   - 如果新增 socket 唯一，则使用该端口。
   - 如果没有新 socket，返回 `android_remote_socket_missing`。
   - 如果有多个新 socket，返回 `android_remote_socket_ambiguous`。
4. 通过 `adb forward --no-rebind tcp:<local_port> localabstract:renderdoc_<port>` 创建映射。
5. 清理时必须验证 owned mapping 没有变化，否则拒绝删除。

**节来源**
- [remote_bootstrap.py:718-747](file://rdc_tool/remote_bootstrap.py#L718-L747)
- [remote_bootstrap.py:747-793](file://rdc_tool/remote_bootstrap.py#L747-L793)
- [remote_bootstrap.py:1030-1060](file://rdc_tool/remote_bootstrap.py#L1030-L1060)
- [remote_bootstrap.py:1060-1125](file://rdc_tool/remote_bootstrap.py#L1060-L1125)
- [remote_bootstrap.py:1171-1240](file://rdc_tool/remote_bootstrap.py#L1171-L1240)

### Abstract socket 检测
bootstrap 不直接对 `localabstract:renderdoc_<port>` 做 TCP 连接测试，而是以设备侧 unix socket 是否存在作为可用信号：

- 首次检查 activity 启动后是否出现任一 controlled port。
- 循环直到出现端口或超时；每轮最多等待一个预算窗口。
- 成功后再建立对应 forward。
- 后续对 Android 连接的后续阶段仍通过 `_remaining` 扣减预算。

这种设计避免了 host-side 连接可能因内核缓冲、SELinux 或抽象 socket 命名空间差异误判健康；socket 存在仍是远端服务端就绪的必要条件，但不是全部充分条件。

**节来源**
- [remote_bootstrap.py:998-1060](file://rdc_tool/remote_bootstrap.py#L998-L1060)

### renderdoccmd 连接预算
连接预算贯穿整个 Android bootstrap：

| 操作 | 预算行为 |
|---|---|
| `_adb_shell` / `_run_subprocess` | 子命令超时不能超过剩余预算。 |
| install 过程 | 将安装阶段临时切换为无 budget 环境，但在超时后会回置原 budget 继续探测安装完成。 |
| `_wait_for_android_install` | 若无安装 budget，会创建一个独立 budget；但仍需符合主连接预算的截止时间。 |
| `_list_renderdoc_socket_ports` / `list_android_target_idents` | 每个 socket 探测都经过 `_remaining`。 |
| 活动启动 | 等待 Activity PID 出现的轮询受预算 deadline 限制。 |
| cleanup | bootstrap 异常被捕获后重置 budget，避免清理阶段继承失效预算。 |

**节来源**
- [remote_bootstrap.py:71-119](file://rdc_tool/remote_bootstrap.py#L71-L119)
- [remote_bootstrap.py:282-329](file://rdc_tool/remote_bootstrap.py#L282-L329)
- [remote_bootstrap.py:900-960](file://rdc_tool/remote_bootstrap.py#L900-L960)

## 预算、重试与结构化失败

### 失败分类结构
Bootstrap 的错误由 `AndroidRemoteBootstrapError(code, message, details)` 表达；外层 `_prepare_android_service` 进一步注入：

```mermaid
flowchart TD
    Step["某 bootstrap 步骤失败"]
    Wrap["外层 _prepare_android_service 捕获 BaseException"]
    Cleanup["调用 cleanup_android_remote"]
    Inject["注入 remote.stage、installation、cleanup_errors"]
    Rethrow["抛出 AndroidRemoteBootstrapError 或 android_bootstrap_failed"]

    Step --> Wrap --> Cleanup --> Inject --> Rethrow
```

**图表来源**
- [remote_bootstrap.py:870-915](file://rdc_tool/remote_bootstrap.py#L870-L915)
- [remote_bootstrap.py:1126-1240](file://rdc_tool/remote_bootstrap.py#L1126-L1240)

**节来源**
- [remote_bootstrap.py:870-915](file://rdc_tool/remote_bootstrap.py#L870-L915)

### Stage、Reason、Recovery Hint
| 层级 | 字段 | 含义 |
|---|---|---|
| bootstrap 内部 | `AndroidBootstrapResult.stage` | 当前准备阶段：`checking`、`installing`、`starting`、`creating_forward` 等。 |
| bootstrap 外部 | `error.details.remote.stage` | 最终失败发生时所在的阶段。 |
| bootstrap 内部 | `AndroidBootstrapError.code` | 具体失败原因，如 `android_apk_invalid`、`adb_forward_failed`。 |
| bootstrap 外部 | `error.details.installation.*` | APK 安装状态：`installed_apk`、`uninstalled_existing`、`install_mode`、`install_reason`。 |
| 公共契约 | `recovery_hint` | 面向调用方的下一步建议，例如改用远端回放或重连。 |

特别注意：`failure_stage` 本身并不等于“无副作用证明”。公共契约明确指出，只有在本次请求未尝试任何原生副作用且现场全部可核验时，才返回 `category=validation` 和无效果证明；超时、原生故障或清理结果不明不能推断为保全。

**节来源**
- [remote_bootstrap.py:33-179](file://rdc_tool/remote_bootstrap.py#L33-L179)
- [remote_bootstrap.py:870-915](file://rdc_tool/remote_bootstrap.py#L870-L915)
- [public-contract.md:30-120](file://docs/public-contract.md#L30-L120)

### Retry 政策
代码层没有全局“无限重试 bootstrap”的逻辑；retry 应出现在调用编排层：

- ADB 启动、设备枚举、ABI 探测失败通常应由上层决定是否重试。
- install 不兼容场景已由 bootstrap 自动处理（降级、版本不兼容时的 uninstall + force replace）。
- cleanup 失败会被合并进 `cleanup_errors`，不一定掩盖原始 bootstrap 错误。
- 对于 session-level 的 transient 失败，应结合上下文存活状态和远端连接证据决定重试；不要盲目重建同一 `remote_id`。

**节来源**
- [remote_bootstrap.py:282-419](file://rdc_tool/remote_bootstrap.py#L282-L419)
- [remote_bootstrap.py:1126-1240](file://rdc_tool/remote_bootstrap.py#L1126-L1240)

## Remote Handle、生命周期与 remote_id 复用

### Handle 状态
`RemoteHandle` 与 context snapshot 之间的关键关系如下：

| 状态 | 说明 |
|---|---|
| `live_handle` | 当前 context 持有 live 远端句柄。 |
| `session_owned` | 句柄被某个 `session_id` 占用；context snapshot 中 `consumed_by_session_id` 生效。 |
| consumed | 同一 `remote_id` 被其他上下文或会话再次访问时触发 `remote_handle_consumed`。 |

handle 被注册租用时记录到 `live_state._runtime.session_owned_remotes`；释放时按 active session 列表恢复或回到 live 句柄。

**节来源**
- [remote_session.py:120-200](file://rdc_tool/runtime/remote_session.py#L120-L200)
- [remote_session.py:200-230](file://rdc_tool/runtime/remote_session.py#L200-L230)

### remote_handle_consumed
当同一个 `remote_id` 在其他上下文被引用时，会返回：

- code：`remote_handle_consumed`
- category：`runtime`
- details：`remote_id`、`consumed_by_session_id`、`origin_context_id`、`context_locality`、`fix_hint`
- fix_hint：重新调用 `rd.remote.connect` 获取新的 live `remote_id`

这意味着 `remote_id` 是一次连接的身份标记，不是长期全局会话 token；其消费语义比进程句柄更强——必须跨 context 边界保护。

**节来源**
- [remote_session.py:200-230](file://rdc_tool/runtime/remote_session.py#L200-L230)

### remote_id reuse
`remote_id` 可以重用，但有严格前提：

1. origin context 必须相同；否则报 `remote_handle_context_mismatch`。
2. 未被已销毁的消费 tombstone 占用。
3. 如果是 Android transport，重建过程中需要先清理旧 forward 并验证 ownership。
4. rehydrate 时优先复用 `live_state._runtime.remotes` 中的现用 handle。
5. 如果无法 rehydrate，返回 `remote_handle_expired` 或 `remote_not_found`，并带 `fix_hint: reconnect with rd.remote.connect`。

**节来源**
- [remote_session.py:230-432](file://rdc_tool/runtime/remote_session.py#L230-L432)

### local_replay_unsupported 与远端 target
`rd.capture.open_replay` 先检查 capture 的 `LocalReplaySupport`；如果当前主机运行库不支持其图形 API，则返回 `local_replay_unsupported`，category 为 `capability`，并在 recovery_hint 中建议先 `rd.remote.connect` 再通过 `options.remote_id` 远端回放。

这个机制与 Android 远端连接是互补的：

- `local_replay_unsupported`：本机回放不可用 → 走远端。
- Android bootstrap 失败：远端 target 尚未准备好 → 诊断 + 修复 + 重试。
- 两者都需要明确的 `recovery_hint` 供 Agent 自动决策，而不是盲目回退到本机。

**节来源**
- [public-contract.md:100-130](file://docs/public-contract.md#L100-L130)
- [test_local_replay_support.py:54-57](file://tests/test_local_replay_support.py#L54-L57)

```mermaid
sequenceDiagram
    participant Client as "调用方"
    participant Session as "replay/open_replay"
    participant Runtime as "运行时能力检查"
    participant Remote as "Android 远端 bootstrap"

    Client->>Session: 打开 replay
    Session->>Runtime: 检查 LocalReplaySupport
    alt 本机不支持该 API
        Runtime-->>Client: error=local_replay_unsupported<br/>recovery_hint=rd.remote.connect
        Client->>Remote: rdc.remote.connect(options.transport=adb_android)
        Remote-->>Client: AndroidBootstrapResult 或 structured error
    else 本机支持
        Runtime-->>Session: 继续本地回放
    end
```

**图表来源**
- [public-contract.md:100-130](file://docs/public-contract.md#L100-L130)
- [remote_bootstrap.py:851-915](file://rdc_tool/remote_bootstrap.py#L851-L915)

## Android 设备前置条件

| 前置条件 | 代码位置 | 影响与检测方式 |
|---|---|---|
| USB debugging 启用且设备在线 | `parse_adb_devices` / `_query_adb_server(host:devices-l)` | ADB 无法列出设备、设备 serial 无效或多设备未选择时报错。 |
| GPU/Vulkan/DXGI driver 适配 RenderDoc 远端渲染 | Android helper + renderdoccmd | 由远端原生接口决定；APK 身份正常不代表驱动一定成功。 |
| adb 路径可覆盖 | `resolve_host_tool("adb")` + `RDC_TOOL_ANDROID_ADB_PATH`（测试验证） | 路径缺失报 `adb_unavailable`，命令失败映射到各阶段 `*_failed`。 |
| SPIR-V 工具链 | 与远端连接无直接依赖；SPIRV-Headers 等由发行包提供 | Android helper 的 shader/pipeline 编译依赖原生能力，不在本 bootstrap 链路中硬校验。 |
| Android SDK level >= 1 | `_ensure_renderdoc_conf` | SDK level 缺失、非数字或小於 1 时报 `android_sdk_probe_failed`。 |
| device 支持 arm32/arm64 | `detect_device_arch` | 未知或不受支持 ABI 返回 `android_abi_unsupported` 或 `android_abi_unknown`。 |
| /proc/net/unix 可读 | `_list_renderdoc_socket_ports` | Android unix socket 不可读或格式异常报 `android_socket_probe_failed`。 |
| 安装包权限/PackageManager | `_inspect_android_install_state`、`pm path` | install session 阻塞、包路径不可读或哈希不可读进入降级诊断。 |

**节来源**
- [remote_bootstrap.py:586-638](file://rdc_tool/remote_bootstrap.py#L586-L638)
- [remote_bootstrap.py:679-718](file://rdc_tool/remote_bootstrap.py#L679-L718)
- [remote_bootstrap.py:558-638](file://rdc_tool/remote_bootstrap.py#L558-L638)
- [test_remote_bootstrap.py:40-68](file://tests/test_remote_bootstrap.py#L40-L68)

## PNG 输出与最终呈现判定边界

文档明确强调：**PNG 输出不等于设备上成功呈现**。

关键边界：

| 断言 | 正确理解 |
|---|---|
| “PNG 文件存在” | 仅说明图像导出或 readback 步骤可能写出文件；不代表 RenderDoc 远端呈现完成。 |
| “event_id 对应 PNG” | 表示渲染管道或回放数据可导出；未必证明 surface 可见、GPU 提交成功或颜色正确。 |
| “presented” | 需要远端 `PresentReplay(event_id, texture_id)` 配合原生 client/service，并有完成的呈现序号。 |
| “unsupported” | 缺少原生 Present 能力报告。 |
| “unavailable / no_color_output” | surface 缺失、处于后台或呈现失败；或颜色输出为空但清空序列号成功。 |
| “屏幕采样” | 更贴近真实输出，但应与 presented/unavailable/no_color_output 的诊断分开记录。 |

因此，Agent 的自动修复不应只看 PNG 文件：应按文档要求的 `requested/applied/image` EID、PNG 尺寸、`remote_display.status` 与原生 surface 状态综合判断。

**节来源**
- [android-remote-cli-smoke-prompt.md:20-42](file://docs/android-remote-cli-smoke-prompt.md#L20-L42)
- [remote_bootstrap.py:679-718](file://rdc_tool/remote_bootstrap.py#L679-L718)

## 故障排查清单

### ADB 未授权或未安装
- 症状：`adb_unavailable`、`adb_server_start_failed`、`adb_devices_failed`、`adb_devices_invalid_response`、`adb_multiple_devices`。
- 排查：
  1. 确认 `adb` 存在于 PATH，或通过 `RDC_TOOL_ANDROID_ADB_PATH` 指定。
  2. 确认 ADB server 可启动：`rdc-tool --json doctor` 应先通过。
  3. 确认设备显示为 `device`，而非仅 `offline` / `unauthorized`。
  4. 多设备时需传 `device_serial`。
  5. 多设备未选择时不允许隐式猜测。

**节来源**
- [remote_bootstrap.py:120-179](file://rdc_tool/remote_bootstrap.py#L120-L179)
- [remote_bootstrap.py:747-793](file://rdc_tool/remote_bootstrap.py#L747-L793)
- [test_remote_bootstrap.py:69-91](file://tests/test_remote_bootstrap.py#L69-L91)

### 端口占用或 forward 重复
- 符号：`adb_forward_failed`、`adb_forward_remove_failed`、`adb_forward_cleanup_unconfirmed`、`android_target_invalid`。
- 排查：
  1. 不要预先保留固定 host port；引导层会分配临时端口。
  2. 若报错，确认没有其它工具已经建立同 `tcp:<port>` 映射。
  3. 清理时必须验证 forward owner 未变；若 ownership 改变，说明被外部接管，不应自动强删。
  4. 重启 ADB server 或删除旧映射后重试。

**节来源**
- [remote_bootstrap.py:586-604](file://rdc_tool/remote_bootstrap.py#L586-L604)
- [remote_bootstrap.py:1126-1240](file://rdc_tool/remote_bootstrap.py#L1126-L1240)

### Abstract socket 不存在
- 符号：`android_remote_socket_missing`、`android_remote_socket_ambiguous`、`android_socket_probe_failed`。
- 排查：
  1. 确认 RenderDocCmd activity 已成功启动。
  2. 确认 activity 所在 helper 包与引导层选择的 ABI 一致。
  3. 确认控制端口落在 38920–38927 范围内。
  4. 检查 `/proc/net/unix` 是否包含 `@renderdoc_<port>`。
  5. 如有多个同名 socket，检查是否有残留 session 或旧 process 未退出。

**节来源**
- [remote_bootstrap.py:718-793](file://rdc_tool/remote_bootstrap.py#L718-L793)
- [remote_bootstrap.py:998-1060](file://rdc_tool/remote_bootstrap.py#L998-L1060)

### renderdoccmd 超时
- 符号：`remote_connect_timeout`、`android_remote_launch_failed`。
- 排查：
  1. 这是“预算内无进展”，不一定是固定超时；确认是否有 progress report 刷新 window。
  2. 检查 Activity 是否启动成功：`am start -W` 是否报 `timeout`，以及 package PIDs 是否出现。
  3. 若 Activity 启动了但 socket 一直不出现，可能是渲染后端未就绪或 native handshake 失败。
  4. 若被 cancel，应为 `remote_connect_cancelled`，而不是 timeout。

**节来源**
- [remote_bootstrap.py:71-119](file://rdc_tool/remote_bootstrap.py#L71-L119)
- [remote_bootstrap.py:900-960](file://rdc_tool/remote_bootstrap.py#L900-L960)

### 远端会话失效
- 符号：`remote_handle_consumed`、`remote_handle_expired`、`remote_not_found`。
- 排查：
  1. `remote_handle_consumed`：同一 `remote_id` 已被其他上下文或会话消费，应重新 connect 获得新 ID。
  2. `remote_handle_expired`：snapshot 中有 endpoint 但无法 rehydrate。
  3. `remote_not_found`：snapshot 中也无 endpoint，属于完全未知 ID。
  4. Android 环境下要特别留意旧 forward 是否已被系统或其他进程删除；清理失败时不应假设旧资源仍存在。

**节来源**
- [remote_session.py:200-432](file://rdc_tool/runtime/remote_session.py#L200-L432)

## 错误映射与恢复建议

以下表覆盖 Android 远端连接相关的主要错误码，并按 caller 可操作性排序。

| 错误类别 | error.code | 典型 stage | 可直接修复动作 | 需要人工或外部干预 | recovery hint |
|---|---|---|---|---|---|
| ADB 环境 | `adb_unavailable` | checking | 安装或修复 adb；设置 `RDC_TOOL_ANDROID_ADB_PATH` | 平台驱动或环境变量不正确 | 修复 adb 后再执行 `doctor` 与 `rd.remote.connect` |
| ADB 服务 | `adb_server_start_failed` | checking | 手动 `adb start-server` 或用管理员权限重试 | daemon/worker 权限不足 | 参考 daemon 与 worker 日志，不要盲目 kill 远端进程 |
| 设备连接 | `adb_devices_failed`、`adb_devices_invalid_response` | checking | 恢复 USB 调试、USB cable、WiFi ADB | 设备离线、权限断开 | 先稳定设备再重试连接 |
| 多设备 | `adb_multiple_devices` | checking | 传入精确 `device_serial` | 无 | 选择目标设备后重试 |
| ABI | `android_abi_unsupported`、`android_abi_unknown` | checking/installing | 使用 arm32/arm64 真机或模拟器 | ROM 不支持、ABI 列表损坏 | 更换支持的设备后重试 |
| APK 识别 | `android_apk_invalid` | installing | 检查发布包完整性；重发同安装 APK | 自定义构建产物损坏 | 使用工具提供的配对 Android 组件 |
| 安装包状态 | `android_package_probe_failed` | installing/connecting | 检查 PackageManager；必要时重启设备 | 包名混乱或被其他工具修改 | 清理已知无关 helper 后重试 |
| 安装失败 | `android_apk_install_failed` | installing | 查看 stdout/stderr returncode | 签名冲突、存储不足、系统限制 | `pm list packages` 与 `pm installs` 后定位 |
| 卸载失败 | `android_apk_uninstall_failed` | repairing | 确认无其它进程占用 | SELinux、system app 防护 | 手工卸载或重启设备后重试 |
| 配置写入 | `android_config_probe_failed`、`android_config_push_failed` | creating_forward | 检查 `/sdcard/Android/...` 目录权限 | 第三方文件管理器占用 | 清理或修正 `renderdoc.conf` 目标路径 |
| Activity | `android_remote_launch_failed` | starting | 重启 Activity 或 helper | 应用崩溃、权限不足、渲染驱动问题 | 查看 Logcat 与 helper PID；不要强杀未知归属进程 |
| Socket | `android_socket_probe_failed` | connecting | 确认 helper 已运行且无崩溃 | 内核或 SELinux 阻止 `/proc/net/unix` | 检查 device 是否正在重建渲染后端 |
| Socket 缺失 | `android_remote_socket_missing` | connecting | 检查 requested port 是否受控范围 | 旧 session 未清理或进程异常终止 | 清除残留 helper 后重试 |
| Socket 歧义 | `android_remote_socket_ambiguous` | connecting | 只保留一个 renderdoc 控制端 | 多个 service instance 冲突 | 停止旧 session，重新 connect |
| Forward | `adb_forward_failed` | creating_forward | 删除冲突转发、释放端口 | 第三方工具占用了 forward | 确认后重试或重启 ADB server |
| 清理 | `adb_forward_cleanup_unconfirmed`、`adb_forward_remove_failed` | cleanup | 确认 owner 未变化，再手工删除 | forward 被他人接管 | 不要强行移除不属于本次工具的资源 |
| 通用失败 | `android_cleanup_failed` | cleanup | 分步清理：activity、forward、config | 进程迁移或 ownership 不确定 | 先记录 PID/port/serial，再安全恢复 |
| Bootstrap 汇总 | `android_bootstrap_failed` | any | 按 `remote.stage` 与 `cleanup_errors` 逐个处理 | 复杂级联故障 | 保留完整 error.details；不要盲目整体重试 |
| 预算 | `remote_connect_timeout` | any | 提升 no-progress ms、减少并行 | 远端卡顿或渲染后端缓慢 | 按 last_progress.stage 判断卡住位置 |
| 取消 | `remote_connect_cancelled` | any | 无需自动重试 | 上层取消任务 | 向调度层反馈 cancel，而不是当成永久失败 |
| 会话消费 | `remote_handle_consumed` | any | `rd.remote.connect` 获取新 `remote_id` | 业务层对象复用不合规 | 按 fix_hint 重建远端连接并迁移请求 |
| 回放能力 | `local_replay_unsupported` | open_replay 前 | 使用 `rd.remote.connect` + `options.remote_id` | 本机 GPU 驱动完全不匹配 | 改用远端回放或本机支持该平台的目标 |

**节来源**
- [remote_bootstrap.py:33-179](file://rdc_tool/remote_bootstrap.py#L33-L179)
- [remote_bootstrap.py:282-419](file://rdc_tool/remote_bootstrap.py#L282-L419)
- [remote_bootstrap.py:558-1060](file://rdc_tool/remote_bootstrap.py#L558-L1060)
- [remote_bootstrap.py:1126-1240](file://rdc_tool/remote_bootstrap.py#L1126-L1240)
- [remote_session.py:200-432](file://rdc_tool/runtime/remote_session.py#L200-L432)
- [public-contract.md:100-130](file://docs/public-contract.md#L100-L130)

## 结论
Android 远端连接链路的核心不是单一网络连接，而是一个有审计能力的资源引导事务：

1. **身份先行**：先通过包名、ABI、APK sha256 和设备已安装状态确认 helper 身份，而不是直接 launch 任意 APK。
2. **边界严谨**：`AndroidBootstrapResult` 只是 preparation 记录，不是最终渲染成功回执；最终呈现必须由远端 presented 状态、纹理事件和原生 surface 共同判定。
3. **预算可控**：connection_budget 以 no-progress 为主，既允许慢速安装也容忍静默卡死；cancel 能中断长时间 ADB 操作。
4. **错误结构化**：每个阶段都有 `stage`、`reason`、可选 recovery hint，便于 Agent 区分“可重试、需修复、应放弃”。
5. **资源所有权**：adb forward、Activity PID、installed APK、device transfer dir 都必须有清晰的所有权判断；ownership 变更时宁可失败也不盲干。
6. **重试克制**：只在无破坏性前提下重试；对 signature mismatch、ABI 不匹配、version downgrade 使用受控修复路径；对 unknown ownership、busy service 不替换。
7. **远端回放优先**：当本机 `local_replay_unsupported` 时，应通过 `rd.remote.connect` 再使用 `options.remote_id` 远端回放，而不是退化为失败的本地模拟。

这些规则共同保证 Agent 和用户能在 ADB 未授权、端口占用、abstract socket 缺失、renderdoccmd 超时或远端会话失效时，依据 recovery hint 自动修复或安全回退，而不破坏已在运行的 RenderDoc helper 和设备资源。