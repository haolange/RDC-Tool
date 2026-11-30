# Agent 生命周期与 Catalog 校验

<cite>
**本文引用的文件**   
- [README.md](file://README.md)
- [docs/agent-integration.md](file://docs/agent-integration.md)
- [docs/public-contract.md](file://docs/public-contract.md)
- [spec/tool_catalog.json](file://spec/tool_catalog.json)
- [pyproject.toml](file://pyproject.toml)
- [cli/run_cli.py](file://cli/run_cli.py)
- [install.cmd](file://install.cmd)
- [rdc_tool/runtime_catalog.py](file://rdc_tool/runtime_catalog.py)
- [rdc_tool/cli.py](file://rdc_tool/cli.py)
</cite>

## 目录
1. [引言](#引言)
2. [项目结构与契约边界](#项目结构与契约边界)
3. [Agent 生命周期六个阶段](#agent-生命周期六个阶段)
4. [Catalog 发现与指纹冻结策略](#catalog-发现与指纹冻结策略)
5. [Schema/Capability 兼容规则](#schemacapability-兼容规则)
6. [安装选择器行为](#安装选择器行为)
7. [人类用户隔离：daemon-context](#人类用户隔离daemon-context)
8. [推荐命令序列](#推荐命令序列)
9. [失败决策树](#失败决策树)
10. [架构总览图](#架构总览图)
11. [依赖关系分析](#依赖关系分析)
12. [常见失败排查](#常见失败排查)
13. [结论](#结论)

## 引言
本文从 Agent 自动化视角，定义 RDC-Tool 的完整生命周期：**探测 → catalog 冻结 → 选择安装 → 调用 → 校验指纹 → 清理**。它不描述 GPU 回放内部算法，而是说明 Agent 如何在不信任宿主环境变量、PATH、系统 Python 的前提下，安全选择一个 rdc-tool 安装，并用 schema_version 和 fingerprint 验证能力契约，避免只凭包版本号授权操作。

核心原则：
- 公开契约面是 shell 命令 `rdc-tool`；真实入口由安装根的 Python 执行 `cli/run_cli.py`。
- 能力来源是实际安装的 runtime catalog（`operation_definitions.py`）及其内容指纹，不是二进制版本字符串。
- 每个 Agent 任务使用独立的 `--daemon-context`；不要与人类手动 CLI 共享 default context。

**章节来源**
- [README.md:23-46](file://README.md#L23-L46)
- [docs/agent-integration.md:3-33](file://docs/agent-integration.md#L3-L33)

## 项目结构与契约边界

RDC-Tool 对 Agent 的可观察入口并不复杂：

```mermaid
flowchart TD
    Agent["Agent 进程"] --> Launcher["Launcher<br/>bin/rdc-tool.cmd 或 bin/rdc-tool"]
    Launcher --> BundledPython["捆绑 Python"]
    BundledPython --> CLIEntrypoint["cli/run_cli.py"]
    CLIEntrypoint --> PyModule["rdc_tool.cli.main"]
    PyModule --> RuntimeDiscovery["runtime_catalog.py"]
    PyModule --> DaemonClient["daemon.client.*"]
```

图表来源
- [README.md:23-46](file://README.md#L23-L46)
- [cli/run_cli.py:1-16](file://cli/run_cli.py#L1-L16)
- [rdc_tool/cli.py:25-60](file://rdc_tool/cli.py#L25-L60)
- [rdc_tool/runtime_catalog.py:7-20](file://rdc_tool/runtime_catalog.py#L7-L20)

关键点：
- `pyproject.toml` 中 `project.scripts.rdc-tool` 指向 `rdc_tool.cli:main`，这是 Python 包安装后的可观测脚本名；但在发行包和 Agent 集成语境中，Agent 调用的是 launcher 包装出的 `rdc-tool` 命令行。
- `cli/run_cli.py` 通过解析自身位置确定源码根，并强制将源码根插入 `sys.path`，避免回退到系统 Python。
- README 明确说明：launcher 没有私有参数，只把参数原样交给同安装的捆绑 Python；缺少捆绑 Python 时直接失败。

| 层级 | 职责 | 可观察契约 |
|---|---|---|
| Launcher | 查找同安装运行目录与捆绑 Python | 不存在时报错 |
| `cli/run_cli.py` | 把源码根加入路径后调用 `rdc_tool.cli` | 无独立参数语义 |
| `rdc_tool.cli` | 解析 `--json doctor`、`tools list`、`call`、daemon、context 等命令 | canonical JSON |
| `runtime_catalog` | 从 `operation_definitions.py` 构建工具清单与指纹 | `schema_version=1`、`fingerprint` |
| daemon/worker | 执行具体回放操作 | canonical error/success envelope |

**章节来源**
- [README.md:23-46](file://README.md#L23-L46)
- [pyproject.toml:1-15](file://pyproject.toml#L1-L15)
- [pyproject.toml:17-23](file://pyproject.toml#L17-L23)
- [cli/run_cli.py:1-16](file://cli/run_cli.py#L1-L16)
- [rdc_tool/cli.py:36-115](file://rdc_tool/cli.py#L36-L115)

## Agent 生命周期六个阶段

### 1. detect：发现候选安装
目标：找到可能可用的 rdc-tool 安装根，并确认它是一个“同安装”的产物，而不是任意 PATH 上的残留可执行文件。

可观察线索：
- Windows 发行包中的 `install.cmd`；若存在，则预期其 PowerShell 安装脚本存在并可执行。
- `bin/rdc-tool.cmd`（Windows）或 `bin/rdc-tool`（Linux launcher）。
- `binaries/windows/x64` 与 `binaries/native_build.json`；这些是运行时必需库，不能被删除或仅保留 Git LFS 指针。
- 捆绑 Python 布局是否可被 `validate_bundled_python_layout` 接受。
- 当前工作目录不应被当作安装根；应优先检查已解压发行包目录或其父级 PATH 项。

detect 输出应是候选安装根列表及来源类型（发行包 vs 源码），以及初步错误原因：找不到 launcher、缺少捆绑 Python、缺少 native 运行库。

**章节来源**
- [README.md:23-46](file://README.md#L23-L46)
- [docs/agent-integration.md:42-61](file://docs/agent-integration.md#L42-L61)
- [install.cmd:1-10](file://install.cmd#L1-L10)

### 2. catalog freeze：冻结 catalog
在继续比较多个安装之前，先对一个候选安装执行 catalog 发现并冻结结果。冻结的数据必须包含：
- `schema_version`：当前为 `"1"`。
- `source_path`：操作定义源路径。
- `fingerprint`：基于 operations 内容计算的 SHA-256。
- `tool_count`、`groups`、tools。

注意：`operation_definitions.py` 是唯一真源，生成的 `spec/tool_catalog.json` 只在代码侧供生成流程参考，不在运行时作为权威来源。

冻结时应保存拒绝证据（rejection proof），例如原始 JSON 文本、哈希前缀、tool_count、groups 键集合、无法解析的原因。

```mermaid
flowchart TD
    Detect["detect 完成：<br/>候选安装集"] --> RunCatalog["运行 catalog 发现<br/>tools describe/list/json doctor"]
    RunCatalog --> ParseCatalog["解析 catalog JSON"]
    ParseCatalog --> ExtractFingerprint["提取 schema_version / fingerprint / tool_count / groups"]
    ExtractFingerprint --> Freeze["冻结本安装能力视图"]
    Freeze --> Compare["按版本 + 指纹排序候选"]
    Compare --> Choose["选择最佳安装"]
```

图表来源
- [docs/agent-integration.md:42-61](file://docs/agent-integration.md#L42-L61)
- [rdc_tool/runtime_catalog.py:20-43](file://rdc_tool/runtime_catalog.py#L20-L43)

**章节来源**
- [spec/tool_catalog.json:1-15](file://spec/tool_catalog.json#L1-L15)
- [rdc_tool/runtime_catalog.py:7-43](file://rdc_tool/runtime_catalog.py#L7-L43)

### 3. choose installation：选择安装
当检测出多个候选安装时，Agent 应按以下顺序决策：

1. **跳过非本项目的安装**：如果 candidate 的 source_path、bundled python 布局或 native files 不属于同一个 RDC-Tool 项目快照，拒绝该候选。
2. **比较 package version**：可用 pyproject 元数据或 launcher 报告的工具版本进行分组；但版本号只是安装信息，不是能力证书。
3. **比较 fingerprint**：在同版本内优先使用 fingerprint 更精确地匹配；不同指纹意味着操作定义或 group 变化。
4. **能力预检**：对需要特定工具的任务，用 `tools describe <op>` 或 `tools list --namespace` 确认 operation 是否存在。
5. **最终选择**：若 capability 不足，不得降级到旧安装，除非明确业务语义允许；否则应返回 rejection proof。

关键错误处理：
- 如果无法解析 catalog JSON，记录 raw stderr/stdout、exit code、JSON 切片，而不是仅记录“catalog not found”。
- 如果 fingerprint 与期望不一致，记录期望指纹、实际指纹、tool_count 差异和 group 差异。
- 如果需要 `rd.pipeline.get_state` 而 catalog 缺失该工具，应拒绝本次尝试，而非静默改调其他命令。

**章节来源**
- [docs/public-contract.md:18-29](file://docs/public-contract.md#L18-L29)
- [docs/agent-integration.md:42-61](file://docs/agent-integration.md#L42-L61)
- [rdc_tool/runtime_catalog.py:28-43](file://rdc_tool/runtime_catalog.py#L28-L43)

### 4. call：调用前的准备
在选择安装并完成 catalog freeze 之后，调用前应完成：
- 固定 launcher、捆绑 Python 和 `cli/run_cli.py`。
- 固定 `--daemon-context <task-id>`，不允许默认上下文。
- 构造 operation 名称和参数，并按 `input_schema` 做轻量校验；这可以提前区分 validation 错误和 runtime 错误。
- 设置 `--request-id`、`--progress-stream`，用于取消、心跳和 stuck worker 追踪。
- 设置合理的 `--no-progress-ms`，不得超过 catalog 所定义的预算范围。

调用本身通常由 `rdc-tool call rd.<operation> ... --format json` 触发，或通过 CLI 提供的子命令形式发起。无论哪种形式，stdout 必须是 canonical JSON，stderr 用于进度流和诊断信息。

**章节来源**
- [docs/public-contract.md:89-154](file://docs/public-contract.md#L89-L154)
- [rdc_tool/cli.py:115-170](file://rdc_tool/cli.py#L115-L170)

### 5. verify fingerprint：校验指纹
Agent 不应每次调用都重新下载另一个 catalog；但应在首次调用前保证所选安装的实际能力与其冻结快照一致。推荐做法：

- 在 `choose installation` 前读取一次 catalog fingerprint，并与期望指纹比对。
- 如果 Agent 支持多轮 turn，可将同一 turn 内读到的 catalog 再次冻结，并确认没有加载第二份 catalog。
- 如果 install 根被外部修改（如误覆盖）、打包过程出错、或代理选择了错误 PATH 中的旧安装，指纹应拒绝。

注意：文档明确指出 “catalog 只取自实际调用的同一安装，不加载第二份 catalog，也不翻译已删除的名称。”这意味着 Agent 不能假设某个工具仍然存在，也不能自动跳转到另一份 catalog。

```mermaid
flowchart TD
    Start(["verify fingerprint"]) --> Load["读取当前安装 actual_fingerprint"]
    Load --> CompareFp{"actual == expected ?"}
    CompareFp -->|"是"| Allow["允许调用"]
    CompareFp -->|"否"| RejectRecord["记录 rejection proof<br/>expected / actual / tool_count / groups"]
    RejectRecord --> Abort["拒绝本次调用"]
```

图表来源
- [docs/agent-integration.md:42-61](file://docs/agent-integration.md#L42-L61)
- [rdc_tool/runtime_catalog.py:34-43](file://rdc_tool/runtime_catalog.py#L34-L43)
- [docs/public-contract.md:18-29](file://docs/public-contract.md#L18-L29)

**章节来源**
- [docs/agent-integration.md:42-61](file://docs/agent-integration.md#L42-L61)
- [rdc_tool/runtime_catalog.py:34-43](file://rdc_tool/runtime_catalog.py#L34-L43)

### 6. cleanup：释放命名空间
清理不等于只删除中间文件，它还涉及 daemon 上下文的生命周期控制：

- 成功或失败后，优先记录哪些步骤已完成、哪些步骤不确定。
- 如需停止 daemon，应通过 `context clear` 释放命名空间中的 replay、preview、remote 与快照，再通过 `owner-pid` 配合 `daemon stop` 终止该上下文。
- `context clear` 成功不代表 daemon 进程退出；进程退出证明仍需额外核查。
- 若主机上可能有 stale daemon state，可使用 `cleanup_stale_daemon_states` 这类机制，但需确认锁、所有权和身份约束。

Agent 还应保留 rejection proof 与 context status 结果，而不是只在失败时打印一句话。

**章节来源**
- [docs/agent-integration.md:21-35](file://docs/agent-integration.md#L21-L35)
- [docs/public-contract.md:57-87](file://docs/public-contract.md#L57-L87)
- [rdc_tool/cli.py:31-54](file://rdc_tool/cli.py#L31-L54)

## Catalog 发现与指纹冻结策略

### Catalog describe 的作用
Agent 应避免解析人类可读的错误文本；catalog describe 或等价流程的用途是机器可读地发现：
- `schema_version`：当前为 `"1"`，表示 tools 描述结构使用的 schema。
- `fingerprint`：基于 operation definitions 内容的稳定摘要。
- `effective_operation_count` / `tool_count`：实际操作数量。
- `groups`：按类别组织的工具分组键集合。
- tools：每个工具的 name、description、input_schema、scope、effects 等元数据。

Agent 在 choose installation 阶段至少应冻结：
- `schema_version`
- `fingerprint`
- `tool_count`
- `groups` 的键集合
- 本次任务所需的 key operations（例如 pipeline、capture、session、vfs 相关工具）是否存在。

### 为什么 fingerprint 比 package version 更重要
- `pyproject.toml` 中的 version 是 packaging 元数据；catalog fingerprint 才是能力契约的内容摘要。
- 同一 package version 可能对应不同提交或不同本地开发产物；相反，发布流程会保证 package 与 runtime、catalog、native 同源。
- 文档明确规定：包版本号不授权操作；能否调用某个操作由 catalog 定义与 fingerprint 决定。

### Catalog 复杂度
- `load_tool_catalog()` 复制整个 operations 列表，时间复杂度 O(n)。
- `_index()` 以 O(n) 构建 name→definition 映射，并检查重复定义。
- `catalog_payload()` 会对 tools 排序序列化后计算 SHA-256，因此排序稳定性直接影响 fingerprint。
- 对于 Agent 来说，n 约为 catalog 中工具数量（示例 spec 中 tool_count 为 129），属于一次性冷启动开销。

```mermaid
classDiagram
    class Catalog {
        +str source_path
        +str fingerprint
        +int tool_count
        +dict~str,int~ groups
        +list tools
    }

    class OperationRuntime {
        +describe_operation(name) dict
        +validate_operation_arguments(name, arguments) void
        +load_tool_catalog() list
        +catalog_payload() dict
    }

    Catalog <-- OperationRuntime : "构建"
```

图表来源
- [spec/tool_catalog.json:1-15](file://spec/tool_catalog.json#L1-L15)
- [rdc_tool/runtime_catalog.py:20-43](file://rdc_tool/runtime_catalog.py#L20-L43)

**章节来源**
- [spec/tool_catalog.json:1-15](file://spec/tool_catalog.json#L1-L15)
- [rdc_tool/runtime_catalog.py:20-43](file://rdc_tool/runtime_catalog.py#L20-L43)
- [docs/public-contract.md:18-29](file://docs/public-contract.md#L18-L29)

## Schema/Capability 兼容规则

### schema_version
- 当前 catalog schema_version 为 `"1"`。
- Agent 应在 detect 阶段校验 catalog 的 schema_version 是否在自身可解析范围内。
- 若未来引入新的 catalog 结构，新版本可能被 Agent 视为不可解析，而不应隐式忽略所有字段。

### capabilities
- 某些能力由原生环境提供，例如 preview window 是否支持。
- `rd.core.get_capabilities` 报告 capability 摘要，full 模式会在回放线程上探测原生能力。
- 未知参数或未实现操作在执行前失败，分类通常是 validation 或 runtime；capability 不足的返回值应包含 category、code、details 与 recovery_hint。

### 兼容性建议
- 向后兼容：新增可选字段时，Agent 应能忽略未知字段。
- 向前兼容：遇到更高 catalog schema_version，应拒绝执行，因为 Agent 未声明理解新结构。
- capability 缺失：如果任务强依赖某工具或原生能力，应以 rejection 返回，附带 reason、code、details 和推荐恢复步骤。

**章节来源**
- [spec/tool_catalog.json:1-5](file://spec/tool_catalog.json#L1-L5)
- [docs/public-contract.md:140-153](file://docs/public-contract.md#L140-L153)
- [docs/agent-integration.md:35-40](file://docs/agent-integration.md#L35-L40)

## 安装选择器行为

### 已安装发行包
发行包结构预期：
- 顶层有 launcher（Windows 为 `bin/rdc-tool.cmd`，Linux 为 `bin/rdc-tool`）。
- `binaries/windows/x64` 包含 bundled Python 和其他本机组件。
- `binaries/native_build.json` 提供 native build receipt。
- `install.cmd` 负责调用 PowerShell 安装脚本，支持安装到 PATH。

选择器行为：
- 如果 `bin/rdc-tool.cmd` 或 `bin/rdc-tool` 可执行，且能找到同安装的 `cli/run_cli.py`，则认为它是一个有效候选。
- 如果 bundler Python 不存在，不能回退到系统 Python；应记录缺失文件和路径。
- 如果 native build receipt 与实际 native files 不一致，应拒绝该安装。

### 源码路径
源码路径下要求：
- 拉取 Git LFS，确保 binaries 不为空指针。
- 使用仓库自带的 launcher，即 `bash bin/rdc-tool`。
- 若用 PATH 中的 Python 执行源码，需注意 `run_cli.py` 会把自身所在目录的父目录加入 sys.path，从而绑定源码 tree。

```mermaid
flowchart TD
    Candidate["候选安装根"] --> HasLauncher{"是否有 launcher？"}
    HasLauncher -->|"否"| RejectNoLauncher["拒绝：找不到可观测入口"]
    HasLauncher --> CheckBundled["检查捆绑 Python 布局"]
    CheckBundled --> BundledOK{"布局有效？"}
    BundledOK -->|"否"| RejectBadLayout["拒绝：捆绑 Python 缺失或布局无效"]
    BundledOK --> CheckNative["检查 native_build.json 与 native files"]
    CheckNative --> NativeOK{"native 一致性？"}
    NativeOK -->|"否"| RejectNative["拒绝：native 构建凭证不一致"]
    NativeOK --> RunDoctor["运行 --json doctor"]
    RunDoctor --> DoctorOK{"doctor JSON 可解析？"}
    DoctorOK -->|"否"| RejectDoctor["拒绝：doctor 不可解析"]
    DoctorOK --> BuildInstall["构建安装证据链"]
```

图表来源
- [README.md:23-46](file://README.md#L23-L46)
- [docs/agent-integration.md:42-61](file://docs/agent-integration.md#L42-L61)
- [install.cmd:1-10](file://install.cmd#L1-L10)

**章节来源**
- [README.md:23-46](file://README.md#L23-L46)
- [docs/agent-integration.md:42-61](file://docs/agent-integration.md#L42-L61)
- [install.cmd:1-10](file://install.cmd#L1-L10)

## 人类用户隔离：daemon-context

Agent 必须始终传 `--daemon-context`，不能使用默认的 `default`。原因如下：
- default context 可能与人类手动执行的 CLI 共享状态，包括 capture、preview、remote session 和 worker 生命周期。
- `--daemon-context` 只是选择隔离的运行时命名空间，不是所有权移交协议；Agent 仍需管理 task id、owner_pid 和清理流程。
- 清理时必须分别理解：
  - `context clear`：释放命名空间内的回放、预览、远程连接和快照。
  - `daemon stop`：停止该命名空间的 daemon 与 worker。
  - `--owner-pid`：帮助宿主在意外退出后回收租约。
- `context clear` 成功 ≠ 进程已经退出。日志或状态核查仍可用于证明 daemon 已释放。

此外，daemon 状态可能因为宿主进程崩溃而处于 stale；Agent 可通过 `cleanup_stale_daemon_states` 清理旧的 pipe_name 或状态文件，但不能在未确认所有权和进程退出的前提下删除现场。

```mermaid
sequenceDiagram
    participant Agent as "Agent"
    participant CLI as "rdc-tool CLI"
    participant Daemon as "Daemon"
    participant Worker as "Worker"

    Agent->>CLI: "--daemon-context task-123 --json doctor"
    CLI->>Daemon: ensure_daemon(task-123)
    Daemon-->>CLI: context status
    Agent->>CLI: capture open --file ...
    CLI->>Daemon: execute request
    Daemon->>Worker: dispatch operation
    Note over Agent,Worker: 后续查询都应沿用相同 --daemon-context
    Agent->>CLI: owner-pid + context clear
    Agent->>CLI: owner-pid + daemon stop
```

图表来源
- [docs/agent-integration.md:13-33](file://docs/agent-integration.md#L13-L33)
- [rdc_tool/cli.py:31-54](file://rdc_tool/cli.py#L31-L54)

**章节来源**
- [docs/agent-integration.md:3-33](file://docs/agent-integration.md#L3-L33)
- [docs/public-contract.md:57-87](file://docs/public-contract.md#L57-L87)

## 推荐命令序列

以下序列面向“首次检测到安装并通过第一次 catalog/fingerprint 校验”的 Agent，不包含具体捕获文件路径。

| 阶段 | 推荐命令 | 目的 |
|---|---|---|
| detect | `rdc-tool --daemon-context task-123 --json doctor` | 确认安装可进入 JSON mode |
| catalog | `rdc-tool --daemon-context task-123 --json version` | 获取 package version、安装根、入口信息 |
| catalog | `rdc-tool --daemon-context task-123 tools list --full --json` | 获取完整 catalog 和 fingerprint |
| describe | `rdc-tool --daemon-context task-123 tools describe rd.pipeline.get_state --json` | 验证关键能力契约 |
| verify | 手工或自动化校验 schema_version=1、fingerprint 匹配、tool_count 正常 | 冻结能力视图 |
| readiness | `rdc-tool --daemon-context task-123 context status --json` | 确认没有脏的 old context |
| call | `rdc-tool --daemon-context task-123 --request-id req-001 --progress-stream capture open --file ... --format json` | 首次业务调用 |
| cleanup | `rdc-tool --owner-pid %PID% --daemon-context task-123 context clear --json` | 释放会话资源 |
| shutdown | `rdc-tool --owner-pid %PID% --daemon-context task-123 daemon stop` | 停止 daemon/worker |

说明：
- 若只需要批量只读目录扫描，可使用 batch queries 流程，但仍应使用独立 `--daemon-context`。
- 每个 Agent 任务的 daemon-context 应由编排层生成，不应复用人类用户会话。
- `context status --json` 是只读查询，不会启动 daemon 或 worker，适合故障隔离时先探测。

**章节来源**
- [README.md:23-46](file://README.md#L23-L46)
- [docs/agent-integration.md:3-20](file://docs/agent-integration.md#L3-L20)
- [docs/public-contract.md:89-154](file://docs/public-contract.md#L89-L154)

## 失败决策树

```mermaid
flowchart TD
    Start(["Agent 启动"]) --> Detect["检测 rdc-tool 安装"]
    Detect --> Found{"发现候选？"}
    Found -->|"否"| FailNotFound["返回 INSTALL_NOT_FOUND<br/>记录 PATH、launcher 路径、binary layout"]
    Found --> Doctor["执行 --json doctor"]
    Doctor --> DoctorOK{"JSON 可解析？"}
    DoctorOK -->|"否"| FailDoctor["返回 DOCTOR_PARSE_ERROR<br/>记录 exit_code / stderr / stdout"]
    DoctorOK --> Catalog["执行 tools list/catalog"]
    Catalog --> CatalogOK{"catalog JSON 可解析？"}
    CatalogOK -->|"否"| FailCatalog["返回 CATALOG_PARSE_ERROR<br/>记录 schema_version 前缀、raw JSON 切片"]
    CatalogOK --> SchemaCheck["校验 schema_version"]
    SchemaCheck --> VersionOK{"schema_version 可接受？"}
    VersionOK -->|"否"| FailVersion["返回 SCHEMA_VERSION_UNSAFE"]
    VersionOK --> Fingerprint["比较 expected fingerprint"]
    Fingerprint --> FPOK{"fingerprint 匹配？"}
    FPOK -->|"否"| FailFP["返回 CATALOG_FINGERPRINT_MISMATCH<br/>记录 expected / actual / tool_count / groups"]
    FPOK --> Capability["检查所需 operation/capability"]
    Capability --> CapOK{"capability 足够？"}
    CapOK -->|"否"| FailCapability["返回 CAPABILITY_MISSING<br/>记录 required operation / missing capability / recovery_hint"]
    CapOK --> Call["执行 first call"]
    Call --> CallOK{"返回 success？"}
    CallOK -->|"否"| HandleError["根据 category/code 记录 rejection proof"]
    HandleError --> Cleanup["context clear + daemon stop"]
    Cleanup --> End(["结束"])
```

图表来源
- [docs/public-contract.md:18-29](file://docs/public-contract.md#L18-L29)
- [docs/public-contract.md:89-154](file://docs/public-contract.md#L89-L154)
- [docs/agent-integration.md:42-61](file://docs/agent-integration.md#L42-L61)

**章节来源**
- [docs/public-contract.md:18-29](file://docs/public-contract.md#L18-L29)
- [docs/public-contract.md:89-154](file://docs/public-contract.md#L89-L154)

## 架构总览图

```mermaid
graph TB
    subgraph "Agent"
        A1["安装选择器"]
        A2["Catalog 冻结器"]
        A3["能力校验器"]
        A4["Call 编排器"]
        A5["清理器"]
    end

    subgraph "RDC-Tool 进程"
        B1["Launcher"]
        B2["捆绑 Python"]
        B3["cli/run_cli.py"]
        B4["rdc_tool.cli"]
        B5["daemon/worker"]
    end

    subgraph "文件系统与运行时"
        C1["operation_definitions.py"]
        C2["binaries/*"]
        C3["Context 状态"]
    end

    A1 --> B1
    A2 --> B4
    A3 --> B4
    A4 --> B4
    A5 --> B5

    B3 --> C1
    B4 --> C2
    B5 --> C3
```

图表来源
- [docs/agent-integration.md:42-61](file://docs/agent-integration.md#L42-L61)
- [cli/run_cli.py:1-16](file://cli/run_cli.py#L1-L16)
- [rdc_tool/runtime_catalog.py:7-43](file://rdc_tool/runtime_catalog.py#L7-L43)

## 依赖关系分析

- Agent 外层逻辑不直接导入 RDC-Tool 源码；它是外部进程编排者。
- RDC-Tool 内层依赖 `operation_definitions.py` 作为唯一操作来源。
- CLI 依赖 daemon client、python_runtime、runtime_catalog、runtime_paths 等模块。
- catalog fingerprint 的计算依赖 operations 的稳定序列化顺序。
- public contract 对 canonical JSON、error envelope、rejection proof、execution budget 提供跨进程契约。

```mermaid
graph LR
    OP["operation_definitions.py"] --> RC["runtime_catalog.py"]
    RC --> CLI_PY["cli/run_cli.py"]
    CLI_PY --> CLIMOD["rdc_tool.cli"]
    CLIMOD --> DC["daemon.client"]
    CLIMOD --> PR["python_runtime"]
    CLIMOD --> RP["runtime_paths"]
```

图表来源
- [rdc_tool/runtime_catalog.py:7-43](file://rdc_tool/runtime_catalog.py#L7-L43)
- [cli/run_cli.py:1-16](file://cli/run_cli.py#L1-L16)
- [rdc_tool/cli.py:31-65](file://rdc_tool/cli.py#L31-L65)

**章节来源**
- [rdc_tool/runtime_catalog.py:7-43](file://rdc_tool/runtime_catalog.py#L7-L43)
- [rdc_tool/cli.py:31-65](file://rdc_tool/cli.py#L31-L65)
- [docs/public-contract.md:18-56](file://docs/public-contract.md#L18-L56)

## 常见失败排查

| 失败现象 | 可能原因 | 应该记录的证据 | 建议处置 |
|---|---|---|---|
| `--json doctor` 不输出合法 JSON | PATH 指向旧安装、launcher 损坏、捆绑 Python 缺失 | exit code、完整 stderr、stdout、安装根、launcher 路径 | 更换候选安装；记录 installer / install.cmd 是否成功 |
| tools list 不可解析 | catalog 生成不一致或写入中断 | schema_version 前几个字符、raw JSON、length、encoding | 返回 `CATALOG_PARSE_ERROR` |
| fingerprint 不匹配 | 源码被修改、release 包混用、不同 commit 混装 | expected、actual、tool_count、group keys | 拒绝调用，不 fallback 到其他安装 |
| 所需操作不存在 | catalog 变化、升级后旧 Agent 尚未同步 | required operation、available tools | 返回 `CAPABILITY_MISSING` 并更新期望 catalog |
| context status 显示老 worker | previous process crash | daemon pid、start_generation、request_id | 使用 owner-pid 清理，不再复用 stale session |
| call 返回 worker_stuck | 无进展预算超时 | request_id、failure_stage、no_progress_ms、stack_log_tail | 记录 rejection proof，不自动重试同一 request_id |
| daemon_owner_unavailable | owner lock 持有、state 丢失、IPC 失败 | context_id、reason、lock/path | 不替换或重试 playback；走 recovery hint |

特别注意：
- Rejection proof 必须在副作用未生效或可核验时提供 `category=validation`、`effects_attempted=false`、`context_preserved=true`。
- 如果已经尝试 session recovery、preview 同步、event application、shader replacement 或导出写盘，拒绝分类应降级为 `runtime`，而不是虚假保全。
- 对 Android 设备，“本地 PNG 导出成功”不等同于“设备画面呈现”，不能作为能力满足证据。

**章节来源**
- [docs/public-contract.md:18-29](file://docs/public-contract.md#L18-L29)
- [docs/public-contract.md:57-87](file://docs/public-contract.md#L57-L87)
- [docs/public-contract.md:89-154](file://docs/public-contract.md#L89-L154)
- [docs/agent-integration.md:23-33](file://docs/agent-integration.md#L23-L33)

## 结论

安全的 Agent 调用路径并不是“找到 rdc-tool 然后直接 call”，而是一条受约束的证据链：

1. 通过 launcher 和 bundled Python 定位同安装。
2. 执行 catalog discovery 并冻结 schema_version、fingerprint、tool_count 和 groups。
3. 不依赖 package version 授权操作。
4. 在选择安装后立即校验 fingerprint；调用前校验所需 capability。
5. 使用独立的 `--daemon-context` 隔离人类用户状态。
6. 对所有可观察失败记录 rejection proof，避免只返回通用报错。
7. 清理时同时考虑 context 资源和 daemon/worker 进程生命周期。

这样，Agent 就能在一个可信的安装快照内，以最小权限调用 RDC-Tool，并在能力变化或进程身份变化时作出可审计、可复现的拒绝决策。