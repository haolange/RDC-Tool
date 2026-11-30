# Capture 与 Replay 生命周期工具

<cite>
**本文引用的文件**   
- [README.md](file://README.md)
- [public-contract.md](file://docs/public-contract.md)
- [tool-reference.md](file://docs/tool-reference.md)
- [session-model.md](file://docs/session-model.md)
- [troubleshooting.md](file://docs/troubleshooting.md)
- [rdc-tool-native-agent-playbook.md](file://docs/rdc-tool-native-agent-playbook.md)
- [operation_definitions.py](file://rdc_tool/operation_definitions.py)
- [capture.py](file://rdc_tool/runtime/operations/capture.py)
- [core.py](file://rdc_tool/runtime/operations/core.py)
- [event.py](file://rdc_tool/runtime/operations/event.py)
- [test_capture_open_file_semantics.py](file://tests/test_capture_open_file_semantics.py)
- [test_cli_capture_open.py](file://tests/test_cli_capture_open.py)
- [test_local_replay_support.py](file://tests/test_local_replay_support.py)
- [test_native_replay_health.py](file://tests/test_native_replay_health.py)
</cite>

## 目录
1. [文档定位](#文档定位)
2. [项目结构定位](#项目结构定位)
3. [.rdc 打开与关闭](#.rdc-打开与关闭)
4. [ReplaySession open/close](#replaysession-openclose)
5. [本地回放支持检查](#本地回放支持检查)
6. [致命错误健康探针与其他 health/replay_ 操作](#致命错误健康探针与其他-healthreplay-操作)
7. [完整流程示例：open → replay → event → 查询](#完整流程示例open--replay--event---查询)
8. [帧或事件切换后的状态失效](#帧或事件切换后的状态失效)
9. [失败类别分类](#失败类别分类)
10. [排查要点](#排查要点)
11. [结论](#结论)

## 文档定位

本仓库是 RenderDoc `.rdc` 回放库与 CLI，不是渲染引擎、应用重建器，也不是原始 capture 生成器。它读取已捕获的资源和分析回放状态，不重建应用也不修改 `.rdc` 源文件。

面向用户的核心概念如下：
- `rd.capture.open_file`：只加载 `.rdc` 元数据和底层句柄，不代表建立原生回放设备。
- `rd.capture.open_replay`：基于已打开的 capture 创建可回放的会话；在需要远端回放时可通过 `options.remote_id` 严格选择远程后端。
- `rd.event.set_active` / `rd.replay.set_frame`：选择要观察的具体帧和事件。这些调用会改变回放位置，后续某些“缓存式”结果可能因此失效。
- `rd.core.get_capabilities` 等健康探测与能力查询用于判断是否具备回放、预览、远端矩阵等能力，但必须结合上下文和 session 状态解读。

仓库说明强调这是面向 Agent 与人工使用的 RenderDoc `.rdc` 回放 CLI，包含主机本地回放与 Android 远端回放能力；native preview 窗口仅在 Windows 提供，无窗口的 `rd.session.observe` 在所有主机可用。

**章节来源**
- [README.md:3-18](file://README.md#L3-L18)
- [README.md:20-30](file://README.md#L20-L30)
- [tool-reference.md:69-76](file://docs/tool-reference.md#L69-L76)

## 项目结构定位

| 层次 | 职责 | 相关文件 |
|---|---|---|
| 公开契约 | 定义信封格式、错误分类、执行预算、回放健康规则、能力报告语义 | [public-contract.md](file://docs/public-contract.md) |
| 工具目录 | 声明所有 `rd.*` 工具的参数、返回值、作用域、前置条件和影响 | [operation_definitions.py](file://rdc_tool/operation_definitions.py)、[tool-reference.md](file://docs/tool-reference.md) |
| 回放实现层 | 实现 capture 打开、replay 创建、remote/local 路由、stale session 清理等逻辑 | [capture.py](file://rdc_tool/runtime/operations/capture.py) |
| 其他关键工具 | event/session/core 操作的运行时处理 | [event.py](file://rdc_tool/runtime/operations/event.py)、[core.py](file://rdc_tool/runtime/operations/core.py) |
| 测试 | 覆盖 open 行为、local replay support、native replay health 等边界 | [test_capture_open_file_semantics.py](file://tests/test_capture_open_file_semantics.py)、[test_cli_capture_open.py](file://tests/test_cli_capture_open.py)、[test_local_replay_support.py](file://tests/test_local_replay_support.py)、[test_native_replay_health.py](file://tests/test_native_replay_health.py) |

```mermaid
flowchart TD
    User["调用方<br/>rdc-tool / Agent"] --> Catalog["工具定义<br/>operation_definitions.py / tool_reference.md"]
    Catalog --> Runtime["运行时实现<br/>runtime/operations/*.py"]
    Runtime --> CaptureOps["Capture/Replay 实现<br/>runtime/operations/capture.py"]
    Runtime --> EventOps["事件控制<br/>runtime/operations/event.py"]
    Runtime --> CoreOps["核心能力与健康<br/>runtime/operations/core.py"]
    Runtime --> PublicContract["公共契约<br/>public-contract.md"]
    PublicContract --> User
```

**图表来源**
- [operation_definitions.py:240-330](file://rdc_tool/operation_definitions.py#L240-L330)
- [capture.py:180-260](file://rdc_tool/runtime/operations/capture.py#L180-L260)
- [event.py:1-200](file://rdc_tool/runtime/operations/event.py)
- [core.py:1-200](file://rdc_tool/runtime/operations/core.py)
- [public-contract.md:1-35](file://docs/public-contract.md#L1-L35)

**章节来源**
- [operation_definitions.py:240-330](file://rdc_tool/operation_definitions.py#L240-L330)
- [capture.py:180-260](file://rdc_tool/runtime/operations/capture.py#L180-L260)

## .rdc 打开与关闭

### rd.capture.open_file

| 项目 | 内容 |
|---|---|
| 输入 | `file_path`（必填）；可选 `read_only` |
| 返回 | `ok`、`data.capture_file_id`、`data.driver`、`error`、`meta` |
| 作用域 | `global` |
| 影响 | `lifecycle` |
| 前置条件 | 无 |
| 典型失败原因 | `.rdc` 不存在、路径无效、文件格式损坏、无法读取 |
| 资源含义 | 仅打开捕获文件句柄，不一定激活 Replay Controller 或当前帧 |

该接口由 catalog 定义为“打开一个 `.rdc` 捕获文件并返回文件句柄”，并且明确“不自动创建 Replay”。测试中对 `.rdc` 打开语义的覆盖集中在路径有效性、捕获读取失败、重复关闭等边界。

**章节来源**
- [tool-reference.md:48-56](file://docs/tool-reference.md#L48-L56)
- [operation_definitions.py:224-244](file://rdc_tool/operation_definitions.py#L224-L244)
- [test_capture_open_file_semantics.py:1-200](file://tests/test_capture_open_file_semantics.py)

### rd.capture.close_file

| 项目 | 内容 |
|---|---|
| 输入 | `capture_file_id`（必填） |
| 返回 | `ok`、工具特定 payload、`error`、`meta` |
| 作用域 | `global` |
| 影响 | `lifecycle` |
| 前置条件 | 通过 `rd.capture.open_file` 打开过 |

关闭捕获文件句柄应位于 capture 相关工作完成之后。如果还存活的 Replay Session 引用了同一 capture，应优先关闭 replay，避免遗留 driver/设备侧资源。

**章节来源**
- [tool-reference.md:36-47](file://docs/tool-reference.md#L36-L47)

## ReplaySession open/close

### rd.capture.open_replay

| 项目 | 内容 |
|---|---|
| 输入 | `capture_file_id`（必填）；可选 `options` |
| 返回 | `session_id`、`capture_file_id`、`frame_count`、`active_event_id`、`api_properties`、`recovery_status`，以及可选的 `reused_session=true` |
| 作用域 | `global` |
| 影响 | `lifecycle` |
| 前置条件 | `capture_file_id` 必须由 `rd.capture.open_file` 取得；若使用 `options.remote_id`，则需先通过 `rd.remote.connect` 获取 |
| 关键行为 | 复用同一 context 中同一 capture 的 live session；清理过期同名 capture session；执行 local replay 能力检查；显式远端要求不允许静默 fallback |
| 关键失败 | `stale_session_requires_restart`、`local_replay_unsupported`、session/memory limit、remote handle 错误 |

Catalog 描述明确指出：同一个 daemon context 内对同一 capture 的 replay 是幂等的，已经存在的 session 会复用；`close_replay` 才是规范的释放路径。

```mermaid
sequenceDiagram
    participant Caller as "调用方"
    participant OpenReplay as "rd.capture.open_replay"
    participant State as "Context 状态"
    participant Native as "RenderDoc Replay"
    
    Caller->>OpenReplay: "打开 Replay<br/>capture_file_id + options"
    OpenReplay->>State: "查找同 capture 的现有 session"
    alt "存在相同 live session"
        State-->>OpenReplay: "复用 session_id"
        OpenReplay-->>Caller: "返回 reused_session=true"
    else "无复用 session"
        OpenReplay->>State: "清理过期同名 capture session"
        alt "清理失败"
            State-->>OpenReplay: "清理异常"
            OpenReplay-->>Caller: "stale_session_requires_restart"
        else "本地 API 不支持该 capture"
            OpenReplay-->>Caller: "local_replay_unsupported"
        else "成功创建"
            OpenReplay->>Native: "创建回放会话"
            Native-->>OpenReplay: "session 句柄"
            OpenReplay-->>Caller: "session_id, frame_count, active_event_id"
        end
    end
```

**图表来源**
- [operation_definitions.py:240-295](file://rdc_tool/operation_definitions.py#L240-L295)
- [session-model.md:61-65](file://docs/session-model.md#L61-L65)
- [public-contract.md:160-188](file://docs/public-contract.md#L160-L188)
- [capture.py:180-260](file://rdc_tool/runtime/operations/capture.py#L180-L260)

### rd.capture.close_replay

| 项目 | 内容 |
|---|---|
| 输入 | 可选 `session_id` |
| 返回 | `ok`、工具特定 payload、`error`、`meta` |
| 作用域 | `global` |
| 影响 | `lifecycle` |
| 前置条件 | 通过 `rd.capture.open_file` 和 `rd.capture.open_replay` 创建的 session |

关闭 replay 会话会释放回放驱动与缓存资源。当 daemon worker 或 process 发生严重故障时，context status 会保留回放会话的恢复状态；若清理失败并出现 `stale_session_requires_restart`，说明调用方编排不能继续信任该 context 内的旧 session，需要重启 context。

**章节来源**
- [tool-reference.md:36-47](file://docs/tool-reference.md#L36-L47)
- [troubleshooting.md:45-52](file://docs/troubleshooting.md#L45-L52)
- [rdc-tool-native-agent-playbook.md:42-52](file://docs/rdc-tool-native-agent-playbook.md#L42-L52)

## 本地回放支持检查

在创建本地回放前，系统检查该 capture 的 `LocalReplaySupport`。如果本机运行库不能回放该 capture 的图形 API（例如 Linux 上出现 D3D capture），不应尝试创建回放，而是返回 `local_replay_unsupported`。

| 字段 | 含义 |
|---|---|
| `error.code` | `local_replay_unsupported` |
| `error.category` | 在无 preservation proof 时为 `runtime` |
| `details.capture_api` | 导致不兼容的 capture 原生 API |
| `details.host_target` | 当前主机的目标平台 |
| `details.recovery_hint` | 建议通过远端连接重试 |

推荐做法是先确认环境可以回放该 capture：
1. 查看当前环境能力：`rd.core.get_capabilities`。
2. 如果本机不支持，通过 `rd.remote.connect` 连接支持该 capture API 的目标。
3. 使用 `options.remote_id` 指定已连接的远端 handle。
4. 再通过 `rd.capture.open_replay` 打开 replay，禁止静默回退到本地。

Catalog 中的 prerequisite 表明，remote replay 依赖 live remote handle，且 `options.remote_id_present` 条件下必须有远端连接。公共契约强调，`local_replay_unsupported` 在创建任何回放之前返回，避免进入部分初始化状态。

**章节来源**
- [public-contract.md:160-188](file://docs/public-contract.md#L160-L188)
- [operation_definitions.py:240-295](file://rdc_tool/operation_definitions.py#L240-L295)
- [test_local_replay_support.py:1-200](file://tests/test_local_replay_support.py)

## 致命错误健康探针与其他 health/replay_ 操作

### 健康探针语义

访问 replay controller 的操作会在首次访问前和发布结果前各检查一次 RenderDoc 原生的 fatal error 状态。规则如下：
- 发现 fatal error：返回 `replay_fatal_error`，属于受控恢复类错误。
- 健康探测缺失或无效：返回 `replay_health_unavailable`，不能假定回放可用。
- 健康探测成功：零值或空值仍然是合法测量。
- 致命错误后返回的默认零值/空对象不被当作成功。
- 该检查只用于检测不可用的回放，不诊断远端连接问题，也不证明实验状态已恢复。

这个模型非常适合在打开 capture 后、进行任何资源查询之前执行轻量健康检查。

### 常用 Replay/Health 相关工具

| 工具 | 作用 | 作用域与影响 |
|---|---|---|
| `rd.core.healthcheck` | 自检库加载、临时目录、可选的最小 replay/remote 连接 | `global`、无副作用 |
| `rd.core.get_capabilities` | 获取 replay、remote、shader debug、preview_window、current session 探测结果等 | `global`、无副作用 |
| `rd.replay.get_api_properties` | 获取 session 的 shader debug、counter 等属性 | `replay`、`replay_position` |
| `rd.replay.get_driver_info` | 获取回放驱动信息 | `replay`、`replay_position` |
| `rd.replay.get_frame_info` | 获取当前或指定帧统计 | `replay`、`replay_position` |
| `rd.replay.set_frame` | 切换到指定帧，重置 active event 到帧起始 | `replay`、`replay_position` |
| `rd.event.get_active` | 读取当前 active event | `replay`、无影响 |
| `rd.event.set_active` | 设置 active event；失败时需隔离回放 | `replay`、`replay_position` |

注意：`get_api_properties`、`get_driver_info`、`get_frame_info`、`set_frame` 都标记为影响 `replay_position`；虽然这些只是查询或导航，但它们都会与当前 replay 状态交互，随后读取的结果应与当前 active event/frame 一致。

**章节来源**
- [public-contract.md:189-223](file://docs/public-contract.md#L189-L223)
- [tool-reference.md:36-76](file://docs/tool-reference.md#L36-L76)
- [tool-reference.md:69-76](file://docs/tool-reference.md#L69-L76)
- [test_native_replay_health.py:1-200](file://tests/test_native_replay_health.py)

## 完整流程示例：open → replay → event → 查询

推荐的生产流程应按顺序管理阶段，不要跨阶段假设状态仍有效。

```mermaid
flowchart TD
    CheckCapabilities["1. 检查能力<br/>rd.core.get_capabilities"] --> OpenFile["2. 打开捕获文件<br/>rd.capture.open_file(file_path)"]
    OpenFile --> HealthProbe["3. 健康探针/重放就绪检查<br/>rd.core.healthcheck 或 rd.replay.get_api_properties"]
    HealthProbe --> OpenReplay["4. 创建 Replay Session<br/>rd.capture.open_replay(capture_file_id)"]
    OpenReplay --> SetFrame["5. 切换帧或事件<br/>rd.replay.set_frame / rd.event.set_active"]
    SetFrame --> QueryTools["6. 查询工具<br/>pipeline/resource/shader/buffer/mesh 等"]
    QueryTools --> CloseReplay["7. 关闭回放<br/>rd.capture.close_replay(session_id)"]
    CloseReplay --> CloseFile["8. 关闭捕获文件<br/>rd.capture.close_file(capture_file_id)"]
```

每个阶段的关键决策如下：

| 步骤 | 关键输入 | 正常输出 | 典型失败与处理方式 |
|---|---|---|---|
| 检查能力 | `detail_level`（可选） | capabilities、current_session_probe | capability 不足时使用降级路径或终止 |
| 打开 capture | `file_path`、`read_only` | `capture_file_id` | not_found、capability、validation 或 runtime 文件错误 |
| 健康探针 | 已有 session 或直接 healthcheck | 健康/能力事实 | replay_health_unavailable 或 replay_fatal_error |
| 打开 replay | `capture_file_id`、可选 `options.remote_id` | `session_id`、`reused_session` | stale_session_requires_restart、local_replay_unsupported |
| 切换帧/事件 | `session_id`、`frame_index`/`event_id` | 新 `active_event_id` | validation 或 runtime，失败时不得继续使用旧快照 |
| 查询工具 | 业务所需 resource/pipeline/buffer/mesh | 结构化数据或 artifact | 按具体工具的错误分类处理 |
| 关闭 replay | `session_id` | ok | 释放驱动/缓存资源 |
| 关闭 capture | `capture_file_id` | ok | 释放底层捕获句柄 |

这个流程适合 Agent 作为标准编排模板：始终从能力与存活状态开始，打开 capture，选择 replay，切换事件，读取数据，最后逆向释放。

**图表来源**
- [README.md:20-30](file://README.md#L20-L30)
- [public-contract.md:160-223](file://docs/public-contract.md#L160-L223)
- [operation_definitions.py:224-295](file://rdc_tool/operation_definitions.py#L224-L295)
- [tool-reference.md:36-76](file://docs/tool-reference.md#L36-L76)

**章节来源**
- [operation_definitions.py:224-295](file://rdc_tool/operation_definitions.py#L224-L295)
- [tool-reference.md:36-76](file://docs/tool-reference.md#L36-L76)
- [test_cli_capture_open.py:1-200](file://tests/test_cli_capture_open.py)

## 帧或事件切换后的状态失效

在捕获分析场景中，“当前 active event/frame”不是一个全局不变事实。切换后会带来以下风险：
- 资源绑定快照可能指向旧的 vertex buffer、texture、descriptor。
- 管线状态快照可能不再反映新的 drawcall。
- Pixel history、buffer 读回、mesh 配置等 replay_position 相关结果需要重新计算。
- “当前 session 中的某项查询已返回成功”不等于“另一个事件上也成功”。

因此：
- 切换帧前先记录期望的 `frame_index` 或 `event_id`。
- 切换后重新读取 `rd.event.get_active` 并校验 `active_event_id`。
- 对 snapshot 或 cache-backed 的工具重新执行，不要直接复用上一个事件的缓冲数据。
- 如果 event switch 失败或回放健康失效，应隔离 session，不得凭旧数据推断问题根因。

```mermaid
flowchart TD
    Start["当前 active event/frame A"] --> Switch["执行 set_frame / set_active"]
    Switch --> Success{"切换成功？"}
    Success -->|否| Isolate["隔离回放<br/>不消费旧状态"]
    Success -->|是| Verify["重新验证 active event/frame"]
    Verify --> CacheInvalid{"缓存的状态还有效吗？"}
    CacheInvalid -->|否| Invalidate["丢弃缓存<br/>重新查询"]
    CacheInvalid -->|是| UseSafe["谨慎复用并记录来源"]
```

**图表来源**
- [public-contract.md:189-223](file://docs/public-contract.md#L189-L223)
- [tool-reference.md:36-76](file://docs/tool-reference.md#L36-L76)

**章节来源**
- [public-contract.md:189-223](file://docs/public-contract.md#L189-L223)
- [tool-reference.md:36-76](file://docs/tool-reference.md#L36-L76)

## 失败类别分类

根据公共契约和工具定义，可以把失败分为五类：

| 类别 | 典型场景 | 建议处理 |
|---|---|---|
| `not_found` | 捕获文件路径不存在、未知 tool、已知资源未出现在清单 | 修正路径、参数或上游资源列表；未知 tool 通常是升级未同步 |
| `replay_fatal_error` | RenderDoc 原生回放控制器处于致命错误状态 | 停止使用该 session，记录错误，清理会话，必要时重启 context |
| `capability` | API 不支持、解码格式受限、预览窗口不可用、stage 不被后端识别 | 降级功能或改用支持的路径；不把 capability 错误视为普通 runtime 错误 |
| `validation` | 非法输入参数、尚未进入原生副作用前的前置拒绝，并带有 preservation proof | 修正输入后重试；这类失败通常不需要重启回放 |
| `worker_unavailable` | worker 无法启动、进程退出无法确认或请求未实际执行 | 重试前应检查 daemon/worker 状态；不要认为请求已成功或已失败 |

其中 `not_found` 常用于路径或资源层面的“找不到”，`replay_fatal_error` 表示底层回放控制器不再可信，`capability` 表示能力限制而不是随机故障，`validation` 通常是可修复的输入错误，`worker_unavailable` 表示执行单元本身不可用。

```mermaid
flowchart TD
    Error["工具失败"] --> Classify{"按证据分类"}
    Classify --> NotFound["not_found<br/>路径/资源/未知 tool"]
    Classify --> Capability["capability<br/>API/格式/功能不支持"]
    Classify --> Validation["validation<br/>输入无效且有 preservation proof"]
    Classify --> Fatal["replay_fatal_error<br/>回放控制器不可信"]
    Classify --> Worker["worker_unavailable<br/>执行单元不可用"]
```

**图表来源**
- [public-contract.md:36-102](file://docs/public-contract.md#L36-L102)
- [public-contract.md:160-223](file://docs/public-contract.md#L160-L223)
- [operation_definitions.py:240-295](file://rdc_tool/operation_definitions.py#L240-L295)

**章节来源**
- [public-contract.md:36-102](file://docs/public-contract.md#L36-L102)
- [public-contract.md:160-223](file://docs/public-contract.md#L160-L223)

## 排查要点

### 1. `.rdc` 版本过新或路径不可用

- 若报错 `not_found` 或捕获文件无法读取，首先确认路径是否正确、是否被 LFS 指针替换、是否使用了正确的发行包。
- README 说明 `binaries/` 下的运行目录、`binaries/android` 及共享回执都是回放必需运行库，删除它们会导致无法回放。
- 如果是未知的旧 tool，可能是部署的版本不同步；公共契约指出“已移除的操作没有 alias 或转发处理”。

**处置建议**：确认 `.rdc` 可读、安装根正确、daemon/worker 版本一致，再重试。

**章节来源**
- [README.md:6-14](file://README.md#L6-L14)
- [public-contract.md:46-58](file://docs/public-contract.md#L46-L58)

### 2. RenderDoc 原生库不一致

公共契约和 README 都强调：工具版本不等于运行库基线，包版本号也不能授权操作；Release 产物会随原生库同源构建并发布。如果出现原生函数缺失、版本差异、unexpected default response 或无法解释的原生行为，应统一更新 RDC-Tool 及其捆绑的 native build。

**处置建议**：
1. 检查 `rd.core.get_version` 与 `rd.core.get_runtime_metrics`。
2. 对照 release-baseline 或发行包的一致性检查。
3. 不要混用新旧安装包、旧 launcher 与新 Python/runtime 目录。

**章节来源**
- [README.md:70-84](file://README.md#L70-L84)
- [public-contract.md:1-35](file://docs/public-contract.md#L1-L35)

### 3. worker 致命错误或 worker_unavailable

`worker_unavailable` 表示 worker 未能启动或上一个 worker 的退出无法确认，请求未被执行；这与请求已经在 worker 内部崩溃但无法确认退出的 `worker_lost`/`worker_request_failed` 不同。

**处置建议**：
1. 只读查看 `rdc-tool context status --json`。
2. 查看最近操作历史与日志。
3. 如需清理残留 session，遵循 playbook 中的 close_replay 与 context restart 步骤。
4. 不要立即重新提交相同的请求，除非上下文和 worker 身份已确认恢复。

**章节来源**
- [public-contract.md:88-158](file://docs/public-contract.md#L88-L158)
- [troubleshooting.md:45-52](file://docs/troubleshooting.md#L45-L52)
- [rdc-tool-native-agent-playbook.md:42-52](file://docs/rdc-tool-native-agent-playbook.md#L42-L52)

### 4. 本地 API 不支持该 capture

出现 `local_replay_unsupported` 时，不要反复尝试 `open_replay`，因为此时不会创建可用的本地回放。应切换到远端回放路径。

**处置建议**：
1. 通过 `rd.core.get_capabilities` 确认本机不具备该 capture API 的回放能力。
2. 使用 `rd.remote.connect` 连接到支持该 capture API 的设备或远端。
3. 将 `options.remote_id` 传给 `rd.capture.open_replay`。
4. 不要在远端明确要求的情况下静默 fallback 到本地。

**章节来源**
- [public-contract.md:160-188](file://docs/public-contract.md#L160-L188)
- [operation_definitions.py:240-295](file://rdc_tool/operation_definitions.py#L240-L295)

### 5. stale_session_requires_restart 的含义

当同一 context 内已有过期但名称匹配的 same-capture session 时，系统在 reopen 前尝试清理；如果清理失败，就返回 `stale_session_requires_restart`。这不是普通资源泄漏，而是提示现有 context 状态和 session 引用已不安全，应当重启 daemon context。

Playbook 的明确指引是：遇到过期 session 清理失败，优先走 canonical 回放资源路径关闭回放；返回 `stale_session_requires_restart` 后，重启对应 daemon context。

**处置建议**：
1. 先执行只读 `rdc-tool context status --json`。
2. 尝试关闭同名 session。
3. 如果仍失败，停止并重启 daemon context。
4. 不要在该 context 里混合多个未闭环的 workflow。

**章节来源**
- [tool-reference.md:36-56](file://docs/tool-reference.md#L36-L56)
- [session-model.md:61-65](file://docs/session-model.md#L61-L65)
- [capture.py:201-225](file://rdc_tool/runtime/operations/capture.py#L201-L225)
- [rdc-tool-native-agent-playbook.md:42-52](file://docs/rdc-tool-native-agent-playbook.md#L42-L52)

### 6. 健康探针失败或 fatal error

回放健康检查失败不代表所有工具都无法工作，但它意味着当前 replay controller 的可信度不足。不要据此导出像素历史、截图或 pipeline 快照作为最终结论。

**处置建议**：
1. 区分 `replay_health_unavailable` 和 `replay_fatal_error`。
2. 对 fatal error 停止使用当前 session。
3. 清理 replay 后重新打开。
4. 如果使用 `full` 能力探测，注意它可能延迟加载或受限于当前 session 恢复路径，失败不一定等于功能 unsupported。

**章节来源**
- [public-contract.md:189-223](file://docs/public-contract.md#L189-L223)
- [tool-reference.md:69-76](file://docs/tool-reference.md#L69-L76)
- [test_native_replay_health.py:1-200](file://tests/test_native_replay_health.py)

## 结论

Capture 与 Replay 生命周期的设计核心是可追踪、可恢复和可区分失败原因：
- `.rdc` 打开只是加载捕获句柄；`open_replay` 才建立原生回放资源。
- 每次会话应围绕明确的 `session_id` 与 `capture_file_id` 管理 open/close。
- 本地支持检查应在创建本地回放之前完成；不支持时应通过远端回放。
- 健康探针用于检测不可用的回放；命中 `replay_fatal_error` 时应受控恢复。
- 切换帧或事件会使缓存/快照类结果失效，调用方必须在切换后重新验证。
- 五个错误类别提供统一的分类框架：`not_found`、`replay_fatal_error`、`capability`、`validation`、`worker_unavailable`。
- 最稳妥的编排顺序是：检查能力 → 打开 capture → 检查健康 → 打开 replay → 设置 active event → 查询工具 → 关闭 replay → 关闭 capture。