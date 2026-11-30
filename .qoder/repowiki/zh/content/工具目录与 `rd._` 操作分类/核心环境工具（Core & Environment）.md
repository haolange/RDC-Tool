# 核心环境工具（Core & Environment）

<cite>
**本文引用的文件**   
- [operation_definitions.py](file://rdc_tool/operation_definitions.py)
- [core_operations.py](file://rdc_tool/runtime/operations/core.py)
- [host_tools.py](file://rdc_tool/host_tools.py)
- [runtime_paths.py](file://rdc_tool/runtime_paths.py)
- [renderdoc_api.py](file://rdc_tool/runtime/renderdoc_api.py)
- [discovery.py](file://rdc_tool/runtime/discovery.py)
- [cli.py](file://rdc_tool/cli.py)
- [python_runtime.py](file://rdc_tool/python_runtime.py)
- [host.py](file://rdc_tool/platform/host.py)
- [runtime_process_identity.py](file://rdc_tool/runtime_process_identity.py)
- [dispatch.py](file://rdc_tool/runtime/dispatch.py)
- [tool_reference_gen.py](file://scripts/generate_tool_reference.py)
- [tools.md](file://docs/tools.md)
- [agent-integration.md](file://docs/agent-integration.md)
- [troubleshooting.md](file://docs/troubleshooting.md)
- [tool_catalog.json](file://spec/tool_catalog.json)
</cite>

## 目录

1. [引言](#引言)
2. [项目结构](#项目结构)
3. [核心操作总览](#核心操作总览)
4. [架构总览](#架构总览)
5. [详细操作参考](#详细操作参考)
6. [Agent/Human 典型工作流](#agenthuman-典型工作流)
7. [依赖与边界分析](#依赖与边界分析)
8. [性能特征](#性能特征)
9. [常见问题](#常见问题)
10. [从 tools describe 开始的阅读示例](#从-tools-describe-开始的阅读示例)
11. [结论](#结论)

## 引言

本文聚焦 Core & Environment 分组中与“进程身份、已安装运行时代码位置、宿主平台、原生布局、捆绑工具、RenderDoc 版本、环境探测、doctor”相关的代表性 `rd.*` 工具，以及 `rdc-tool doctor/tools describe/search/list` CLI 命令。这些操作通常不需要打开 .rdc；它们回答的问题是“当前机器上有什么、能做什么”，而不是“某个特定捕获能否回放”。

关键原则如下：

- **查看宿主信息 ≠ 进入 Replay Session**。`rd.core.get_version`、`rd.core.get_capabilities`、`rd.core.healthcheck`、`--json doctor` 等主要用于检测安装与运行时可用性。
- **仅反映 CLI/daemon 侧的结果不等于 worker 可回放该 .rdc**。例如，daemon 所在主机可以加载 RenderDoc 动态库，但目标 capture 的图形 API 不一定能在本地回放。
- **process_identity 是 worker 对自身身份的证明**，不是对任意 capture 的可回放性断言。
- **preview 窗口只是 Windows 上的附加功能**；headless 会话和 observe 在其他主机仍可存在。
- 所有稳定契约都通过 JSON 暴露；TSV 只用于列表或投影输出。

## 项目结构

Core & Environment 的相关代码横跨三个层次：

| 层次 | 主要职责 | 关键路径 |
|---|---|---|
| CLI | 解析 human 命令、调用 doctor/tools/context/session 子命令、选择 daemon context | [cli.py](file://rdc_tool/cli.py) |
| 操作定义 | 唯一真源：描述每个 `rd.*` 工具的 name、group、namespace、输入、结果、前置条件、作用域、effects、path_inputs | [operation_definitions.py](file://rdc_tool/operation_definitions.py)、[tool_catalog.json](file://spec/tool_catalog.json) |
| 运行时实现 | 实际执行 core/init/shutdown/get_version/capabilities/list_tools/healthcheck 等并访问 RenderDoc、platform、host_tools | [core_operations.py](file://rdc_tool/runtime/operations/core.py) |

```mermaid
graph TB
    Human["人类或 Agent"] --> CLI["CLI: rdc-tool<br/>doctor / tools / call"]
    CLI --> Catalog["工具目录<br/>operation_definitions.py / tool_catalog.json"]
    CLI --> Daemon["Daemon / Worker 进程"]
    Daemon --> CoreOps["核心操作实现<br/>rdc_tool/runtime/operations/core.py"]
    CoreOps --> Discovery["工具发现<br/>discovery.py"]
    CoreOps --> Platform["平台与宿主<br/>platform/host.py"]
    CoreOps --> RD["RenderDoc API<br/>renderdoc_api.py"]
    CoreOps --> Identity["进程身份<br/>runtime_process_identity.py"]
```

**图示来源**
- [cli.py:393-451](file://rdc_tool/cli.py#L393-L451)
- [operation_definitions.py:460-570](file://rdc_tool/operation_definitions.py#L460-L570)
- [core_operations.py:23-85](file://rdc_tool/runtime/operations/core.py#L23-L85)

**Section sources**
- [tools.md:1-38](file://docs/tools.md#L1-L38)
- [cli.py:1348-1384](file://rdc_tool/cli.py#L1348-L1384)

## 核心操作总览

以下表格列出本文重点分析的 Core & Environment 代表性操作与 CLI 组合。为便于 Agent/Human 使用，每项均标注 name、领域输入字段、返回字段含义、是否需要 active session/capture、作用域、effects 及重要前提。

| name | 领域目的 | 主要输入 | 主要返回字段及含义 | 需要 session/capture？ | scope | effects | 重要前提 |
|---|---|---|---|---:|---|---|---|
| `rd.core.init` | 初始化 RenderDoc replay/remote 运行时，建立对象池与临时目录 | `global_env`、`enable_remote` | `api_version`、`capabilities` | 否 | global | `global_config` | 首次使用前必须调用一次；之后多数能力探测才生效 |
| `rd.core.get_version` | 获取本进程装载的 RenderDoc 版本字符串 | 无 | `version` | 否 | global | 无 | 由 `_renderdoc_version_value()` 读取绑定/加载后的 RenderDoc |
| `rd.core.get_capabilities` | 探测当前运行时的结构化能力 | `detail_level`（summary/full） | `capabilities`，含 `replay`、`remote`、`preview_window`、`artifact_dir`、`shader_debug/replace/compile/counters`、session probe 等 | summary 不需要完整会话；full 若指定当前 session，会尝试验证 controller | global | 无 | summary 不会 resume/probe live controller |
| `rd.core.list_tools` | 按 namespace/group/capability/role/intent/query 列举 discoverable tools | `namespace`、`group`、`capability`、`role`、`intent`、`mutates_state`、`detail_level`、`query` | `tool_count`、`tools`（含 name/namespace/group/description/role/capabilities/prerequisites 等摘要） | 否 | global | 无 | 默认 canonical `rd.*` 优先，其次 macro、session/context/core 元信息与 navigation 辅助 |
| `rd.core.set_config` | 设置运行时配置 | `config`（artifact_dir/log_level/snapshot_retention/runtime_limits 等） | `applied` | 否 | global | 改变运行时配置和可能的 artifact store root | 未知键直接失败；不产生业务证据 |
| `rd.core.healthcheck` | 检查 RenderDoc import、artifact_dir 可写、replay/remote 状态 | `check_replay`、`check_remote` | `checks` 列表；失败时整体返回 failure，包含每个 check 的 ok/detail | 否 | global | 无 | 默认启用 replay 检查；remote 检查受 `enable_remote` 影响 |
| `rd.catal.*` 相关 discovery | CLI `tools list/search/describe` 的基础 | CLI 参数 | catalog summary 或 full operation payload | 否 | CLI/catalog | 无 | 来自 `operation_definitions.py` 派生；Agent 应冻结 fingerprint |
| `rd.session.get_context` | 报告当前 session 上下文、预览、远程连接与 daemon/worker 身份 | `fields`、`include_error` | `context_id`、`sessions`、`current_session_id`、`preview`、`active_operation`、`process_identity`、probes 等 | 建议结合上下文诊断；本身不需要新打开 capture，但返回的是当前 session 快照 | global | 无 | 没有活跃 capture 时 `current_session_id` 为空 |
| `process_identity` | worker 证明自身和 daemon parent 的 pid/start_generation | 无；仅在 worker 中有效 | `available/unavailable`，daemon/worker pid 与 birth generation | 否 | runtime/worker | 无 | 不在 daemon child 内时返回 unavailable |

**Section sources**
- [operation_definitions.py:460-570](file://rdc_tool/operation_definitions.py#L460-L570)
- [core_operations.py:23-85](file://rdc_tool/runtime/operations/core.py#L23-L85)
- [core_operations.py:92-220](file://rdc_tool/runtime/operations/core.py#L92-L220)
- [tool_catalog.json:577-870](file://spec/tool_catalog.json#L577-L870)

## 架构总览

Core & Environment 工具的整体调用链路可分为三类：

1. **Catalog 查询**：CLI 直接从 `operation_definitions.py` 派生的 catalog 读取 tool 描述，无需 daemon。
2. **Environment health**：通过 daemon worker 执行 `rd.core.*`，必要时加载 RenderDoc。
3. **Process identity & session boundary**：`rd.session.get_context` + `process_identity` 把 CLI/daemon/worker 身份与当前会话解耦。

```mermaid
sequenceDiagram
    participant Agent as "Agent 或人类"
    participant CLI as "CLI"
    participant Catalog as "工具目录<br/>operation_definitions.py"
    participant Daemon as "Daemon"
    participant Worker as "Worker"
    participant Core as "rd.core 实现"
    participant RD as "RenderDoc"
    
    Agent->>CLI: "tools describe rd.core.get_capabilities"
    CLI->>Catalog: "describe_operation()"
    Catalog-->>CLI: "input_schema / returns_raw / prerequisites"
    Agent->>CLI: "call rd.core.get_capabilities --format json"
    CLI->>Daemon: "_daemon_exec()"
    Daemon->>Worker: "分发到 core.dispatch"
    Worker->>Core: "get_capabilities(summary/full)"
    Core->>RD: "GetVersionString / 能力探测"
    RD-->>Core: "版本、能力信息"
    Core-->>Worker: "capabilities"
    Worker-->>Daemon: "outcome"
    Daemon-->>CLI: "JSON envelope"
```

**图示来源**
- [cli.py:811-870](file://rdc_tool/cli.py#L811-L870)
- [core_operations.py:154-220](file://rdc_tool/runtime/operations/core.py#L154-L220)
- [operation_definitions.py:512-570](file://rdc_tool/operation_definitions.py#L512-L570)

## 详细操作参考

### `rd.core.init`

**领域说明**  
该操作不是普通日志查询：它会改变全局运行时状态，包括启用 remote capability、应用 `global_env`、标记运行时已初始化，并为首次调用准备版本和 capabilities。

| 分类 | 说明 |
|---|---|
| name | `rd.core.init` |
| 输入字段 | `global_env`（可选），`enable_remote`（可选，默认 true） |
| 主要返回字段 | `ok`、`data.api_version`、`data.capabilities`、`artifacts`、`error`、`meta` |
| 是否需 session/capture | 否 |
| 作用域 | global |
| effects | `global_config` |
| 前置条件 | 无，但在首次使用前必须调用 |
| 领域影响 | 后续渲染回放、远端能力探测、artifact store、日志级别等配置行为可能受影响 |

**处理逻辑摘要**

1. 将 `global_env` 转为 dict 并应用到运行时配置。
2. 根据 `enable_remote` 决定是否启用 remote tools。
3. 标记 `_runtime.initialized`。
4. 读取版本与 capabilities 作为 init 回执。

```mermaid
flowchart TD
    Start(["进入 rd.core.init"]) --> ApplyEnv["应用 global_env<br/>settings._apply_runtime_config()"]
    ApplyEnv --> EnableRemote["设置 enable_remote"]
    EnableRemote --> MarkInit["标记运行时已初始化"]
    MarkInit --> ReadVersion["读取 RenderDoc 版本"]
    ReadVersion --> Capabilities["生成 capabilities"]
    Capabilities --> Return(["返回 api_version / capabilities"])
```

**图示来源**
- [operation_definitions.py:501-570](file://rdc_tool/operation_definitions.py#L501-L570)
- [core_operations.py:23-45](file://rdc_tool/runtime/operations/core.py#L23-L45)

**Section sources**
- [operation_definitions.py:501-570](file://rdc_tool/operation_definitions.py#L501-L570)
- [core_operations.py:23-45](file://rdc_tool/runtime/operations/core.py#L23-L45)

### `rd.core.get_version`

**领域说明**  
返回的是当前进程所装载的 RenderDoc 版本字符串，不包含 commit_hash 或 build_date；这两个字段在当前回执结构中固定为 None。它常用于判断本机绑定到的 RenderDoc 是否与预期基线一致。

| 分类 | 说明 |
|---|---|
| name | `rd.core.get_version` |
| 输入字段 | 无 |
| 主要返回字段 | `version` |
| 是否需 session/capture | 否 |
| 作用域 | global |
| effects | 无 |
| 领域边界 | 表示 CLI/daemon/worker 已找到 RenderDoc 版本，不表示当前 .rdc 能在本地回放 |

**实现要点**
- 由 `_core_get_version_value()` 委托给 `renderdoc_api._renderdoc_version_value()`。
- 如果 RenderDoc import 失败，通常在健康检查或上游失败链中出现，而不是成功返回空版本。

**Section sources**
- [operation_definitions.py:806-813](file://spec/tool_catalog.json#L806-L813)
- [core_operations.py:120-145](file://rdc_tool/runtime/operations/core.py#L120-L145)
- [core_operations.py:233-235](file://rdc_tool/runtime/operations/core.py#L233-L235)
- [renderdoc_api.py:74-78](file://rdc_tool/runtime/renderdoc_api.py#L74-L78)

### `rd.core.get_capabilities`

**领域说明**  
这是区分“主机能提供哪些 feature”和“某个 capture 能否回放”的关键操作。`preview_window.available=false` 表示当前宿主没有 native preview 窗口，并不等于不能 headless 观察或导出。

| 分类 | 说明 |
|---|---|
| name | `rd.core.get_capabilities` |
| 输入字段 | `detail_level`（summary/full） |
| 主要返回字段 | `capabilities`，含 `replay`、`remote`、`preview_window`、session probe、host_target |
| 是否需 session/capture | summary 不需要；full 在检测到当前 session 时会尝试验证 controller |
| 作用域 | global |
| effects | 无 |
| 重要语义 | `verified` 表示控制器可达；`unavailable` 表示 probe 失败；`not_currently_probed` 表示摘要模式或未选中 session |

**能力探测流程**

```mermaid
flowchart TD
    Entry(["请求 get_capabilities"]) --> LoadContext["读取当前 context/session 状态"]
    LoadContext --> Detail{"detail_level == 'full' ?"}
    Detail -->|否| Summary["构造 summary capabilities"]
    Detail -->|是| HasSession{"有 current_session_id ?"}
    HasSession -->|否| NoProbe["session_probe = not_currently_probed"]
    HasSession -->|是| GetController["_get_controller(current_session_id)"]
    GetController --> ControllerOK{"controller 可取得？"}
    ControllerOK -->|是| Verified["session_probe = verified"]
    ControllerOK -->|否| Unavailable["session_probe = unavailable"]
    Verified --> BuildCaps["构造 full capabilities"]
    Unavailable --> BuildCaps
    NoProbe --> BuildCaps
    Summary --> Return(["返回 capabilities"])
    BuildCaps --> Return
```

**图示来源**
- [operation_definitions.py:577-610](file://spec/tool_catalog.json#L577-L610)
- [core_operations.py:147-220](file://rdc_tool/runtime/operations/core.py#L147-L220)
- [core_operations.py:236-325](file://rdc_tool/runtime/operations/core.py#L236-L325)

**Section sources**
- [operation_definitions.py:577-610](file://spec/tool_catalog.json#L577-L610)
- [core_operations.py:147-220](file://rdc_tool/runtime/operations/core.py#L147-L220)
- [core_operations.py:236-333](file://rdc_tool/runtime/operations/core.py#L236-L333)

### `rd.core.list_tools`

**领域说明**  
该操作是工具发现入口。它返回 structured summaries，canonical `rd.*` 主接口优先，其后才是 macro、session/context/core 元信息层与 navigation 辅助层。CLI 的 `tools list` 与 `tools search` 最终也依赖该 catalog 或 discovery。

| 分类 | 说明 |
|---|---|
| name | `rd.core.list_tools` |
| 输入字段 | `namespace`、`group`、`capability`、`role`、`intent`、`mutates_state`、`detail_level`、`query` |
| 主要返回字段 | `tool_count`、`tools`（含 name、namespace、group、description、role、discovery_rank、capabilities、prerequisites、supports_projection、recommended_for、not_primary_for 等） |
| 是否需 session/capture | 否 |
| 作用域 | global |
| effects | 无 |
| role 语义 | canonical/macronavigation 三类角色的差异会影响“主接口 vs 辅助接口” |

```mermaid
flowchart TD
    Args["list_tools 参数"] --> Filter["discovery._filter_tool_profiles"]
    Filter --> Summary["生成 tool 摘要"]
    Summary --> Return(["返回 tool_count / tools"])
```

**图示来源**
- [operation_definitions.py:512-570](file://rdc_tool/operation_definitions.py#L512-L570)
- [core_operations.py:188-220](file://rdc_tool/runtime/operations/core.py#L188-L220)

**Section sources**
- [operation_definitions.py:512-570](file://rdc_tool/operation_definitions.py#L512-L570)
- [core_operations.py:188-220](file://rdc_tool/runtime/operations/core.py#L188-L220)

### `rd.core.set_config`

**领域说明**  
修改的是全局运行时配置，不针对单个 capture。新增配置后会刷新 artifact store root；其余无效键会被拒绝。

| 分类 | 说明 |
|---|---|
| name | `rd.core.set_config` |
| 输入字段 | `config`（artifact_dir/log_level/snapshot_retention/runtime_limits） |
| 主要返回字段 | `applied` |
| 是否需 session/capture | 否 |
| 作用域 | global |
| effects | `global_config` |
| 错误行为 | 不支持的键返回 validation_error |

**Section sources**
- [operation_definitions.py:560-600](file://rdc_tool/operation_definitions.py#L560-L600)
- [core_operations.py:115-139](file://rdc_tool/runtime/operations/core.py#L115-L139)

### `rd.core.healthcheck`

**领域说明**  
它是一个轻量诊断：至少检查 RenderDoc import 和 artifact_dir 可写；还可选择开启 replay/remote 检查。全部检查通过才返回 success，否则返回包含各 check details 的 failure。

| 分类 | 说明 |
|---|---|
| name | `rd.core.healthcheck` |
| 输入字段 | `check_remote`（可选）、`check_replay`（可选） |
| 主要返回字段 | `checks`（name、ok、detail） |
| 是否需 session/capture | 否 |
| 作用域 | global |
| effects | 无 |
| error 模型 | `runtime_error`，details.checks 列出失败项 |

```mermaid
flowchart TD
    Start(["healthcheck"]) --> ImportCheck["检查 RenderDoc import"]
    ImportCheck --> WriteCheck["创建 artifacts/.healthcheck.tmp"]
    WriteCheck --> Cleanup["删除临时文件"]
    Cleanup --> ReplayFlag{"check_replay ?"}
    ReplayFlag -->|是| AddReplay["加入 replay_runtime check"]
    ReplayFlag -->|否| RemoteFlag{"check_remote ?"}
    AddReplay --> RemoteFlag
    RemoteFlag -->|是| AddRemote["加入 remote_runtime check"]
    RemoteFlag -->|否| AllOk{"所有 ok ?"}
    AddRemote --> AllOk
    AllOk -->|是| Success(["success with checks"])
    AllOk -->|否| Failure(["failure with checks detail"])
```

**图示来源**
- [core_operations.py:222-270](file://rdc_tool/runtime/operations/core.py#L222-L270)

**Section sources**
- [core_operations.py:222-270](file://rdc_tool/runtime/operations/core.py#L222-L270)

### `rd.session.get_context`

**领域说明**  
该操作返回上下文中的 sessions、预览状态、活动操作、远程连接和 process_identity。它是理解“CLI 正在看哪个 daemon/worker”以及“当前 preview/session 是否属于某次 capture open/replay”的重要入口。

| 分类 | 说明 |
|---|---|
| name | `rd.session.get_context` |
| 输入字段 | 标准 context/session 查询字段（fields/include_error 等） |
| 主要返回字段 | `context_id`、`current_session_id`、`sessions`、`recovery`、`limits`、`active_operation`、`process_identity`、capability probes、`preview` |
| 是否需 session/capture | 它返回当前上下文状态；不存在活跃 capture 时 current_session_id 为空 |
| 作用域 | global |
| effects | 无 |
| 领域注意 | capability probes 可能报告 `not_currently_probed` 或 `unavailable`；这不等同于该 capture unsupported |

**Section sources**
- [operation_definitions.py:2643-2680](file://rdc_tool/operation_definitions.py#L2643-L2680)

### 进程身份：`runtime_process_identity`

**领域说明**  
这不是普通环境变量读取，而是 worker 对自身进程的 attestation。只有当 daemon PID 环境变量存在、父子关系匹配、并且能读取出 daemon/worker 的 pid 与 start_generation 时，才返回 available。

| 分类 | 说明 |
|---|---|
| name | 内部 identity 产出，随 session metadata 返回 |
| 输入 | 无 |
| 主要返回字段 | `status=available` 时含 `daemon.pid/start_generation`、`worker.pid/start_generation`；`status=unavailable` 时含 reason/detail |
| 是否需 session/capture | 不需要捕获数据，但它只在真正被 daemon 创建的 worker 中可用 |
| 作用域 | runtime/worker |
| effects | 无 |
| 常见 unavailable 原因 | `not_daemon_worker`、`daemon_parent_mismatch`、`process_birth_unavailable` |

```mermaid
flowchart TD
    Entry(["调用 runtime_process_identity"]) --> CheckEnv["读取 RDC_TOOL_DAEMON_PID"]
    CheckEnv --> IsValid{"父进程号合理且等于 os.getppid() ?"}
    IsValid -->|否| NotWorker["status=not_daemon_worker"]
    IsValid -->|是| ReadId["读取 daemon/worker pid 与 birth"]
    ReadId --> BirthOK{"都能读出 birth ?"}
    BirthOK -->|否| BirthErr["status=process_birth_unavailable"]
    BirthOK -->|是| Available(["status=available<br/>daemon+worker identity"])
```

**图示来源**
- [runtime_process_identity.py:11-30](file://rdc_tool/runtime_process_identity.py#L11-L30)

**Section sources**
- [runtime_process_identity.py:11-30](file://rdc_tool/runtime_process_identity.py#L11-L30)
- [dispatch.py:90-100](file://rdc_tool/runtime/dispatch.py#L90-L100)
- [session.py:70-90](file://rdc_tool/runtime/operations/session.py#L70-L90)

## Agent/Human 典型工作流

### 工作流一：`rdc-tool --json doctor`

**适用场景**  
初次安装后验证 Python、RenderDoc 原生布局、Android helper APK、host tools、SPIR-V 工具、catalog fingerprint 与 launcher/daemon 状态。

**命令形式**

- `rdc-tool --json doctor`
- 带命名空间：`rdc-tool --daemon-context task-123 --json doctor`

**主要输出结构**

| 字段 | 含义 |
|---|---|
| `tools_root` | 安装的根目录 |
| `host_target` | 当前 OS + CPU 架构，如 `windows-x64` |
| `python.current` | CLI 实际使用的 Python 运行时代码 |
| `python.bundled` | 捆绑 Python 的检测详情 |
| `python.bundled_python_ok` | bundled layout 是否通过校验 |
| `renderdoc.layout_ok` | 关键 NativeLibrary/BindingModule 是否存在 |
| `host_tools` | adb/spirv_as/spirv_dis 等工具的状态 |
| `shader_tools.spirv_as` | SPIR-V 汇编工具可用性 |
| `catalog.fingerprint`、`catalog.tool_count` | 本次目录内容的指纹和工具数量 |

**步骤说明**

1. 先确定 `tools_root`。
2. 检查 bundled Python 布局与 executable。
3. 检查 RenderDoc native path。
4. 检查 Android helper APK。
5. 检查 host tools status。
6. 检查 catalog fingerprint。

```mermaid
sequenceDiagram
    participant Human as "人类或 Agent"
    participant CLI as "CLI doctor"
    participant Py as "bundled_python_executable"
    participant HostTools as "host_tools_status"
    participant Platform as "host_target"
    
    Human->>CLI: "--json doctor"
    CLI->>Platform: "host_target()"
    CLI->>Py: "validate_bundled_python_layout()"
    CLI->>HostTools: "host_tools_status(), validate_bundled_host_tools()"
    CLI-->>Human: "JSON doctor payload"
```

**图示来源**
- [cli.py:393-451](file://rdc_tool/cli.py#L393-L451)
- [cli.py:430-514](file://rdc_tool/cli.py#L430-L514)
- [python_runtime.py:60-95](file://rdc_tool/python_runtime.py#L60-L95)

**Section sources**
- [cli.py:393-514](file://rdc_tool/cli.py#L393-L514)
- [troubleshooting.md:12-24](file://docs/troubleshooting.md#L12-L24)
- [troubleshooting.md:130-141](file://docs/troubleshooting.md#L130-L141)

### 工作流二：tools list/search/describe

**适用场景**  
定位 `rd.*` 名称，确认 input schema、prerequisites、scope/effects，避免调用旧操作或不支持的能力。

| CLI | 推荐用途 | 注意事项 |
|---|---|---|
| `rdc-tool tools list --json` | 浏览 installed catalog 的概要 | 默认不返回完整 schema |
| `rdc-tool tools list --full --json` | 冻结与校验 catalog | Agent 集成用 fingerprint 冻结 |
| `rdc-tool tools search <term>` | 自由文本搜索 | 会匹配 name/group/description/参数 |
| `rdc-tool tools describe rd.<op> --json` | 查看单一操作的完整契约 | 未注册名称返回 operation_not_found |

**Agent 集成规则**

- 发现阶段使用 `--version` 和 `tools list --full --json`。
- 校验并使用 catalog fingerprint 冻结内容。
- 调用同一安装的捆绑 Python 执行 `cli/run_cli.py`。
- 不要假设已删除名称仍然有效。

**Section sources**
- [tools.md:1-38](file://docs/tools.md#L1-L38)
- [cli.py:636-687](file://rdc_tool/cli.py#L636-L687)
- [cli.py:1604-1618](file://rdc_tool/cli.py#L1604-L1618)
- [agent-integration.md:7-45](file://docs/agent-integration.md#L7-L45)
- [generate_tool_reference.py:27-139](file://scripts/generate_tool_reference.py#L27-L139)

### 工作流三：安装路径发现与 host target 识别

**安装路径**  
`doctor` 通过 `tools_root()` 定位安装根目录，随后检查二进制目录、Python 包、native_build、android binaries、renderdoc native path、SPIR-V 工具等。

**host target 识别**  
`host_target()` 统一输出 `windows-x64`、`linux-arm64` 等标准化字符串；preview 失败错误也携带该 host_target，供上层做能力展示。

**Section sources**
- [cli.py:393-401](file://rdc_tool/cli.py#L393-L401)
- [host.py:12-24](file://rdc_tool/platform/host.py#L12-L24)
- [runtime_paths.py:24-58](file://rdc_tool/runtime_paths.py#L24-L58)

### 工作流四：host tool 可用性检查

host tools 包括 ADB、spirv-as、spirv-dis 等，路径由 `host_layout().host_tools` 提供。

| 步骤 | 说明 |
|---|---|
| 读取 layout | `runtime_paths.host_layout()` 给出 `adb/spirv_as/spirv_dis` 相对路径 |
| 查找可执行文件 | `host_tools_status()` 遍历已知 host tool names |
| 校验 bundled 完整性 | `validate_bundled_host_tools()` 返回布尔值和 failures |
| 报告 doctor | CLI 把结果合并到 `host_tools`、`host_tools_failures`、`shader_tools` |

```mermaid
flowchart TD
    Layout["host_layout().host_tools"] --> Status["host_tools_status()"]
    Status --> Validate["validate_bundled_host_tools()"]
    Validate --> Doctor["doctor 聚合结果"]
```

**图示来源**
- [runtime_paths.py:24-58](file://rdc_tool/runtime_paths.py#L24-L58)
- [host_tools.py:21-73](file://rdc_tool/host_tools.py#L21-L73)
- [cli.py:430-466](file://rdc_tool/cli.py#L430-L466)

**Section sources**
- [runtime_paths.py:24-58](file://rdc_tool/runtime_paths.py#L24-L58)
- [host_tools.py:21-73](file://rdc_tool/host_tools.py#L21-L73)
- [cli.py:430-466](file://rdc_tool/cli.py#L430-L466)

## 依赖与边界分析

### “查看宿主信息”与“进入 Replay Session”的边界

| 类别 | 代表操作 | 是否需要活跃 session | 返回值是否保证能回放 .rdc |
|---|---|---:|---|
| 宿主与版本 | `rd.core.get_version`、`rd.core.get_capabilities` | 否 | 否 |
| 环境健康 | `rd.core.healthcheck` | 否 | 否 |
| 工具目录 | `rd.core.list_tools`、CLI `tools *` | 否 | 否 |
| 进程身份 | `rd.session.get_context` + `process_identity` | 视 context | 否 |
| 预览能力 | `preview_window.available` | 通常配合 context/session | 否 |
| 会话回放 | `rd.capture.open_file`、`rd.capture.open_replay` | 是 | 更贴近问题域，但仍可能返回 `local_replay_unsupported` |

关键结论：

- `get_capabilities` 的 replay 能力条目通常是 bundled RenderDoc replay runtime 可用；但这不代表该 capture 的图形 API 能在当前 host 回放。
- `process_identity.available` 证明 worker 知道其 daemon parent，不证明当前 event/capture 可读。
- `session_probe.verified` 表示 controller 当前可达；`unavailable` 表示 probe 失败；`not_currently_probed` 仅是 summary 或未选 session。
- Preview window unavailable 不代表无法观测；headless `rd.session.observe` 和图像导出仍可能可用。

**Section sources**
- [core_operations.py:147-220](file://rdc_tool/runtime/operations/core.py#L147-L220)
- [core_operations.py:236-333](file://rdc_tool/runtime/operations/core.py#L236-L333)
- [runtime_process_identity.py:11-30](file://rdc_tool/runtime_process_identity.py#L11-L30)
- [tools.md:15-38](file://docs/tools.md#L15-L38)
- [agent-integration.md:27-45](file://docs/agent-integration.md#L27-L45)

### 结果来源区分

| 来源 | 典型输出字段 | 适合回答的问题 |
|---|---|---|
| CLI install side | `tools_root`、`platform`、`python_cli_exists` | 当前命令行可执行的安装是否正确 |
| Daemon state | `daemon.pid/birth` | daemon 进程是否存活 |
| Worker identity | `process_identity.daemon/worker` | worker 是否由 daemon 创建并可验证其生命周期 |
| Runtime session | `current_session_id`、`sessions[]`、`backend_type` | 当前 context 选择了哪次 capture/replay |
| Capabilities | `replay`、`preview_window` | 本安装具备哪些能力 |

**Section sources**
- [cli.py:529-549](file://rdc_tool/cli.py#L529-L549)
- [operation_definitions.py:2660-2680](file://rdc_tool/operation_definitions.py#L2660-L2680)
- [runtime_process_identity.py:11-30](file://rdc_tool/runtime_process_identity.py#L11-L30)

## 性能特征

- `rd.core.list_tools` 是 catalog 扫描与过滤，通常较快，不需要回放或远程设备。
- `rd.core.get_capabilities(summary)` 是轻量能力枚举。
- `rd.core.get_capabilities(full)` 若选中 session，可能会尝试取得 session controller；代价高于 summary。
- `rd.core.healthcheck` 会创建临时文件写入 artifact_dir，但立即清理；不会长期占用文件系统。
- `doctor` 会在 CLI 侧做多项路径检查、Python 校验、host tools 扫描和 catalog 查询，是较重的诊断操作。

[本节为通用性能讨论，不直接分析具体行号]

## 常见问题

### Python runtime mismatch

**现象**  
Bundled Python 找不到、layout 不可用，或 Agent 使用系统 Python 而非捆绑 Python。

**排查顺序**

1. 运行 `rdc-tool --json doctor`。
2. 查看 `python.current`、`python.bundled`、`python.bundled_python_ok`。
3. 确认 Agent 通过安装包内的 `binaries/windows/x64/python/python.exe` 调用 `cli/run_cli.py`。
4. 不要让 shell wrapper 跨安装混用不同版本的 Tool。

**对应源码线索**
- Bundled Python executable：`python_runtime.py`
- Doctor 聚合：`cli.py:_cmd_doctor`

**Section sources**
- [cli.py:441-450](file://rdc_tool/cli.py#L441-L450)
- [python_runtime.py:36-95](file://rdc_tool/python_runtime.py#L36-L95)
- [agent-integration.md:27-45](file://docs/agent-integration.md#L27-L45)

### Bundled Python missing

**现象**  
`validate_bundled_python_layout()` 返回失败；doctor 报告中 bundled Python 部分不完整。

**恢复建议**

1. 不要用 `pip uninstall rdc-tool` 后再自行重新安装不同位置的运行时来绕过此校验。
2. 以正式安装包或源码包方式修复安装根。
3. Agent 不应替换捆绑 Python 解释器，而应保持同一安装目录。

**Section sources**
- [cli.py:405-418](file://rdc_tool/cli.py#L405-L418)
- [agent-integration.md:27-45](file://docs/agent-integration.md#L27-L45)

### RenderDoc native path 不正确

**现象**  
`doctor` 报告 `renderdoc.layout_ok=false` 或缺少 native library/binding module。

**影响范围**  
此时 `rd.core.get_version`、`rd.core.healthcheck`、replay 和 preview 能力都可能失效，即使 CLI 本身仍能运行。

**恢复建议**

1. 确认 `tools_root/binaries/<platform>/<arch>/renderdoc` 下的 native 组件未被解压错误或移动。
2. 不要手动重命名 bindmodule/native 路径。
3. 重新安装或修复安装包。

**Section sources**
- [cli.py:405-411](file://rdc_tool/cli.py#L405-L411)
- [renderdoc_api.py:74-78](file://rdc_tool/runtime/renderdoc_api.py#L74-L78)

### 非 Windows preview 限制

**现象**  
打开 preview 返回 `preview_unsupported_platform`，`rd.core.get_capabilities.preview_window.available=false`。

**正确理解**

- 这不是 bug；preview 窗口目前只在 Windows 提供。
- 无窗口观察 `rd.session.observe` 和其他 headless 操作仍可能可用。
- Agent 应从 `preview.display` 读取几何，而不必假定原生窗口必然存在。

**Section sources**
- [tools.md:20-34](file://docs/tools.md#L20-L34)
- [agent-integration.md:27-38](file://docs/agent-integration.md#L27-L38)

### 宿主工具缺失或不可用

**现象**  
ADB 无法使用、SPIR-V 工具缺失，导致 shader 编译/反编译或 Android helper bootstrap 失败。

**恢复顺序**

1. 运行 doctor。
2. 检查 `host_tools_failures` 和 `shader_tools.spirv_as`。
3. 确认安装内 `spirv-tools/spirv-as.exe`、`android/.../adb` 等可执行文件存在。
4. 清除错误的显式覆盖，使 `host_layout()` 回到默认 bundled paths。

**Section sources**
- [host_tools.py:21-73](file://rdc_tool/host_tools.py#L21-L73)
- [runtime_paths.py:24-58](file://rdc_tool/runtime_paths.py#L24-L58)
- [cli.py:430-466](file://rdc_tool/cli.py#L430-L466)
- [troubleshooting.md:130-141](file://docs/troubleshooting.md#L130-L141)

## 从 tools describe 开始的阅读示例

Agent 和高级用户建议按照以下顺序阅读一个操作：

1. `rdc-tool tools describe rd.core.get_capabilities --json`
   - 先看 `group`、`namespace` 是否属于 Core & Environment。
   - 再看 `input_schema.properties.detail_level`，确认默认值是否为 summary。
   - 注意 `returns_raw` 中的 `capabilities` 结构。
   - 检查是否有 prerequisites（这里通常为无）。

2. 再读运行时实现：
   - 在 `rdc_tool/runtime/operations/core.py` 中找 `action == "get_capabilities"` 分支。
   - 查看如何构建 `summary` 或 `full` capabilities。
   - 观察何时调用 `_get_controller` 触发 session probe。

3. 如果怀疑 .rdc 回放能力，继续检查：
   - `capabilities.replay` 表示 runtime 能力；
   - 真正的回放失败由 `rd.capture.open_replay` 的结构化错误表达，例如 `local_replay_unsupported`；
   - 不要将 `preview_window.available=false` 当作整个回放失败。

4. 如果只需要工具清单，用：
   - `rdc-tool tools list --namespace core --json`
   - 或用搜索定位关键词，再用 `describe` 精确收敛。

**Section sources**
- [cli.py:1378-1384](file://rdc_tool/cli.py#L1378-L1384)
- [cli.py:1604-1618](file://rdc_tool/cli.py#L1604-L1618)
- [operation_definitions.py:577-610](file://rdc_tool/operation_definitions.py#L577-L610)
- [core_operations.py:147-220](file://rdc_tool/runtime/operations/core.py#L147-L220)
- [tools.md:5-38](file://docs/tools.md#L5-L38)

## 结论

Core & Environment 工具的核心价值在于把“宿主平台、安装布局、RenderDoc 版本、可用能力、进程身份、工具目录”变成结构化 JSON，使 Agent 能在打开捕获前完成环境规划，并在使用 `rd.capture.open_file` / `rd.capture.open_replay` 之前做好降级或远端切换决策。

最重要的区分有三点：

1. **Doctor/Catalog/Capabilities 是安装和环境视图**，不等于 `.rdc` 回放结果。
2. **process_identity 是进程生命周期验证**，不等于资源回放验证。
3. **Preview 是可选 UI 能力**，不替代 headless 观察、事件索引和资源导出。

对工程自动化而言，最佳实践是先跑 `rdc-tool --json doctor`，用 `tools list --full` 冻结 catalog，再通过 `rd.core.get_capabilities(full)` 和 `rd.session.get_context` 判断是否具备所需能力与 session；只有在确认必要的前置条件后，才进入具体的 capture、event、pipeline、shader 或 texture 工作流。