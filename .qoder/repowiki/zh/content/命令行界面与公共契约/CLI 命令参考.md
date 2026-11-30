# CLI 命令参考

<cite>
**本文引用的文件**   
- [README.md](file://README.md)
- [pyproject.toml](file://pyproject.toml)
- [bin/rdc-tool.cmd](file://bin/rdc-tool.cmd)
- [cli/run_cli.py](file://cli/run_cli.py)
- [rdc_tool/cli.py](file://rdc_tool/cli.py)
- [rdc_tool/cli_batch.py](file://rdc_tool/cli_batch.py)
- [docs/public-contract.md](file://docs/public-contract.md)
- [docs/tool-reference.md](file://docs/tool-reference.md)
</cite>

## 目录
1. [引言](#引言)
2. [项目入口与安装位置](#项目入口与安装位置)
3. [全局选项](#全局选项)
4. [统一输出信封](#统一输出信封)
5. [`call` 子命令](#call-子命令)
6. [`batch` 子命令](#batch-子命令)
7. [`tools list / search / describe`](#tools-list-search-describe)
8. [`context status / update / list / clear`](#context-status-update-list-clear)
9. [`daemon status / start / stop / cancel`](#daemon-status-start-stop-cancel)
10. [辅助命令：`vfs`、`completion`、`doctor`](#辅助命令vfscompletiondoctor)
11. [可复现的 Shell 示例](#可复现的-shell-示例)
12. [错误处理与退出码](#错误处理与退出码)
13. [结论](#结论)

## 引言
`rdc-tool` 是面向人类用户和 Agent 的 RenderDoc `.rdc` 回放命令行工具。它通过一个同安装内捆绑的 Python 程序加载 RDC-Tool 包，并在需要时连接或启动一个上下文隔离的守护进程（daemon），由 worker 执行 `rd.*` 操作。本参考文档仅描述命令接口本身，不展开底层协议契约。

## 项目入口与安装位置
- `pyproject.toml` 声明 `rdc-tool` 脚本入口为 `rdc_tool.cli:main`；发行包的 Windows CMD launcher 调用的是 `bin/rdc-tool.cmd`。
- Windows launcher 会先检查捆绑 Python 是否存在；如果缺少则直接报错并返回非零退出码，不回退到系统 Python。
- 源码打包后，`bin/rdc-tool.cmd` 与任意平台上的 `bin/rdc-tool`（仓库中用于说明 Unix 风格的 launcher）都把参数原样传给同一安装的捆绑 Python 和 `cli/run_cli.py`。
- `cli/run_cli.py` 将安装根目录加入模块搜索路径，再导入 `rdc_tool.cli.main`。
- 人类 Agent 通常直接调用 `rdc-tool`；自动化集成者也可显式使用 `bash bin/rdc-tool`（或 Windows 对应的 launcher）来确保运行环境来自已解压的安装目录。

```mermaid
flowchart TD
    User["人类用户或自动化脚本"] --> Launcher["bin/rdc-tool.cmd 或其他入口"]
    Launcher --> Python["bundled Python python.exe"]
    Python --> Runner["cli/run_cli.py"]
    Runner --> CLI["rdc_tool.cli.main"]
    CLI --> Daemon["Context 隔离的守护进程"]
    Daemon --> Worker["RDC-Tool worker"]
    Worker --> Runtime["本地 Replay 或远端目标"]
```

**图表来源**
- [pyproject.toml:1-42](file://pyproject.toml#L1-L42)
- [bin/rdc-tool.cmd:1-10](file://bin/rdc-tool.cmd#L1-L10)
- [cli/run_cli.py:1-16](file://cli/run_cli.py#L1-L16)
- [rdc_tool/cli.py:1597-1781](file://rdc_tool/cli.py#L1597-L1781)

**章节来源**
- [README.md:1-77](file://README.md#L1-L77)
- [pyproject.toml:1-42](file://pyproject.toml#L1-L42)
- [bin/rdc-tool.cmd:1-10](file://bin/rdc-tool.cmd#L1-L10)
- [cli/run_cli.py:1-16](file://cli/run_cli.py#L1-L16)

## 全局选项
以下选项出现在顶层 `rdc-tool <subcommand>` 调用上，会影响整个进程的行为或 daemon/client 交互方式。

| 选项 | 必需/可选 | 行为与影响 |
|---|---|---|
| `--version` | 可选 | 立即输出 `rdc-tool <版本号>`；在 JSON 模式下也仍走 `version` 结果路径。通常用于快速确认入口是否可用。 |
| `--json` | 可选 | 要求可机器读取的输出。某些命令默认已经总是输出 JSON；该标志在内部解析器中多为“隐藏开关”，但作为公共接口应稳定保留。 |
| `--daemon-context <id>` | 可选 | 选择守护进程的命名空间，省略时为 `default`。不同 context 隔离运行时状态、session、preview、上下文快照与 owner 信息。 |
| `--owner-pid <pid>` | 可选 | 向守护进程暴露宿主进程 PID，用于 daemon 自动停止相关机制。CLI 不把它当作所有权声明。 |
| `--no-progress-ms <毫秒>` | 可选 | 覆盖长操作的无进展预算；有效范围为 30,000–3,600,000 毫秒，默认 300,000。超出范围在执行前以 `invalid_no_progress_ms` 拒绝。 |
| `--request-id <字符串>` | 可选 | 给一次请求指定 ID；长度 1–128，字符集为 `[A-Za-z0-9._:-]`。省略时 CLI 生成。用于进度流、取消和诊断详情。 |
| `--progress-stream` | 可选 | 把心跳、进度和原生调用帧写成 NDJSON 输出到标准错误；最终 canonical envelope 仍只写标准输出。 |
| `--args-json '<对象>'` | 可选 | 给 `call` 提供参数字典。与 `--args-file` 互斥；支持 shell 转义的 JSON。若从命令行读取失败，CLI 还会尝试重新解析原始命令行中的 args-json 片段。 |
| `--args-file <路径>` | 可选 | 从 UTF-8 文件或带 BOM 的文件读取参数字典。与 `--args-json` 互斥。用于多行 shader 源等大体积 JSON。 |

这些参数的发现规则如下：

1. 顶层参数进入 `argparse.ArgumentParser`，由 `main()` 解析。
2. `_ensure_daemon_state(context)` 在需要 worker 的操作之前调用 `ensure_daemon(context=context, owner_pid=_cli_owner_pid)`。
3. `ensure_daemon` 负责寻找已有 daemon、检查锁与所有权、必要时启动新 daemon，并把 `state` 回传 CLI。
4. 实际 `rd.*` 操作通过 `daemon_request("exec", ...)` 转发；`--request-id`、`--no-progress-ms` 和 `--progress-stream` 都经过 `_execution_options` 校验后注入执行请求。

**章节来源**
- [rdc_tool/cli.py:20-60](file://rdc_tool/cli.py#L20-L60)
- [rdc_tool/cli.py:200-280](file://rdc_tool/cli.py#L200-L280)
- [rdc_tool/cli.py:280-420](file://rdc_tool/cli.py#L280-L420)
- [rdc_tool/cli.py:1763-1781](file://rdc_tool/cli.py#L1763-L1781)
- [docs/public-contract.md:6-42](file://docs/public-contract.md#L6-L42)
- [docs/public-contract.md:102-223](file://docs/public-contract.md#L102-L223)

## 统一输出信封
除交互式提示和少数纯文本版本外，`rdc-tool` 的结果都遵循 canonical JSON 信封，结构固定：

| 字段 | 含义 |
|---|---|
| `tool_version` | 当前 `rdc-tool` 版本。 |
| `schema_version` | 信封模式版本，默认为 `3.0.0`。 |
| `result_kind` | 标识此次调用的语义来源，例如某个 `rd.*` 操作名、`rdc_tool.tools.list`、`rdc_tool.daemon.start` 等。 |
| `ok` | 本次调用是否成功。 |
| `data` | 成功结果的数据对象。 |
| `artifacts` | 导出的产物列表。 |
| `error` | 失败时的结构化错误，包含 `code`、`category`、`message`、`details`。 |
| `meta` | 元数据，例如 batch index、process_identity、trace_id 等。 |
| `projections` | 可选投影数据；当使用 TSV 输出时可能包含 `tabular.tsv_text`。 |

关键行为：
- 所有正常返回值都以 `canonical_success` 包装。
- 参数解析失败、catalog 拒绝、worker 故障等都会以 `canonical_error` 包装。
- 未识别操作返回 `operation_not_found`、`category=not_found`。
- 对前端的人类可读输出与非 TSV 工具，`_render_result` 直接打印整个信封；TSV 只在工具支持 tabular projection 时才按行输出表格。

**章节来源**
- [docs/public-contract.md:6-42](file://docs/public-contract.md#L6-L42)
- [rdc_tool/cli.py:60-180](file://rdc_tool/cli.py#L60-L180)
- [rdc_tool/cli.py:360-460](file://rdc_tool/cli.py#L360-L460)

## `call` 子命令

### 用途
`rdc-tool call <rd.* 操作>` 是把任意 catalog 定义的工具调用封装成 catalog + request 的统一入口。它适合人类直接驱动特定操作，也适合自动化系统通过 `operation` + `args` 精确控制回放、导出、管线状态、着色器等能力。

### 位置
- 人类 Agent：适合执行单个明确操作，如 `capture open`、`pipeline show`、`event list`、`shader get_source` 等。
- 自动化系统：结合 `--args-json`、`--args-file`、`--remote`、`--request-id` 和 `--progress-stream` 建立可观测的请求通道。

### 必要参数
- `<operation>`：必须以 `rd.` 开头的 catalog 操作名。不存在时返回 `operation_not_found`。

### 可选参数
| 参数 | 类型/值域 | 作用 |
|---|---|---|
| `--args-json '<JSON 对象>'` | 单行 JSON 对象 | 提供工具参数字典。不能与 `--args-file` 同时出现。 |
| `--args-file <路径>` | 文件路径 | 从 UTF-8 文件读取参数字典，适合大体积或多行输入。 |
| `--format json\|tsv` | 枚举 | 默认 `json`；`tsv` 只在操作声明了 tabular projection 时使用。 |
| `--remote` | 布尔 | 标记请求通过远程后端发送（具体语义由被调用的工具决定）。 |
| `--request-id` | 1–128 字符，`[A-Za-z0-9._:-]` | 关联进度、取消和错误细节。 |
| `--no-progress-ms` | 30,000–3,600,000 毫秒 | 设置“无进展即卡住”的预算；默认 300,000。 |
| `--progress-stream` | 布尔 | 把 NDJSON 进度帧写到 stderr。 |

### 如何处理 JSON 输入
1. 如果 `--args-json` 提供值，直接解析为 JSON 对象。
2. 如果 `--args-file` 提供路径，读取 UTF-8 内容；文件不存在、无法读取或 JSON 无效都会产生验证错误。
3. 如果两个参数都提供，抛出“二者互斥”的参数级错误。
4. 都未提供时，传给工具的参数字典为空对象。
5. 如果命令行中的 `--args-json` 值难以解析，CLI 会从进程原始命令行中再次提取原始片段，以便 shell 复杂引号场景仍可恢复。

```mermaid
sequenceDiagram
    participant Caller as "调用方"
    participant CLI as "rdc-tool call"
    participant Catalog as "catalog 描述器"
    participant Options as "执行选项校验"
    participant Daemon as "守护进程执行层"

    Caller->>CLI: "call rd.session.get_context --request-id R"
    CLI->>Catalog: "describe_operation(operation)"
    Catalog-->>CLI: "input_schema / effects / scope"
    CLI->>Options: "validate request-id / no-progress-ms"
    Options-->>CLI: "valid options or error envelope"
    CLI->>Daemon: "exec {operation, args, request_id, no_progress_ms}"
    Daemon-->>CLI: "ok/result/error"
    CLI-->>Caller: "canonical JSON on stdout"
```

**图表来源**
- [rdc_tool/cli.py:200-280](file://rdc_tool/cli.py#L200-L280)
- [rdc_tool/cli.py:420-520](file://rdc_tool/cli.py#L420-L520)

### stdout 输出类型
- 成功：包含操作真实结果的 canonical envelope，`ok=true`，结果通常在 `data` 中。
- TSV：当且仅当 `--format tsv` 且工具声明了 tabular projection 时才输出制表符分隔文本；否则回落到 JSON 并打印建议恢复消息。
- 失败：canonical envelope，`ok=false`，`error.code` 常见包括：
  - `operation_not_found`
  - `invalid_request_id`
  - `invalid_no_progress_ms`
  - `tabular_projection_missing`
  - 或由 daemon/worker 返回的具体错误。

### Shell 示例
```sh
rdc-tool call rd.session.get_context --json
rdc-tool --json call rd.core.get_capabilities
echo '{"session_id": "'$SESSION'"}' | rdc-tool call rd.capture.get_info --args-json "$(cat)"
rdc-tool call rd.shader.get_disassembly --stage vs --args-file ./disasm_args.json --json
```

**章节来源**
- [rdc_tool/cli.py:60-180](file://rdc_tool/cli.py#L60-L180)
- [rdc_tool/cli.py:420-520](file://rdc_tool/cli.py#L420-L520)
- [docs/tool-reference.md:1-61](file://docs/tool-reference.md#L1-L61)

## `batch` 子命令

### 用途
`rdc-tool batch <source.jsonl>` 在一个客户端进程内顺序读取并执行预先确定的只读 catalog 操作。它适用于自动化批量查询、报告生成和对确定行为的幂等测试。

### 必要参数
| 参数 | 含义 |
|---|---|
| `source` | JSONL 输入文件的绝对或相对路径。每一行必须是一个有效的 JSON 对象。 |

### 每行格式
每行必须是恰好包含两个字段的 JSON 对象：
| 字段 | 必需 | 类型 | 含义 |
|---|---|---|---|
| `operation` | 是 | 字符串 | 要执行的 catalog 操作名。 |
| `args` | 是 | JSON 对象 | 该操作的参数字典。 |

任何不是这两字段的对象都会被拒绝。每行的结果会被注入 `meta.batch.index` 与 `meta.batch.operation`。

### 执行语义
- 逐行顺序处理，不使用线程池或并发调度。
- 对每个条目先做 catalog 存在性校验和参数校验。
- 只允许 read-only 效果集合，即 `replay_position` 与 `replay_position_temporary`；生命周期、写效果和其他副作用操作会被拒绝。
- 遇到第一个失败的条目就停止；不会重试，也不会跳过失败项。
- 接收中断信号后，当前条目的完成结果会写入 `meta.batch.cancelled` 与 `in_flight_completion`，然后立刻结束。

### stdout 输出类型
- 主输出是 **NDJSON**：每处理一行输出一条 JSON 行。
- 每条都是 canonical envelope，带 batch index 和 operation name。
- 成功：`ok=true`，结果在 `data`。
- 失败：`ok=false`，`error.code` 为：
  - `batch_input_failed`：JSONL 文件不存在、无法打开或不可读。
  - `batch_failed`：行解析失败、缺少字段、非只读操作、参数无效或调用失败。
  - `batch_cancelled`：收到中断信号。

### 退出码
- 全部成功：0。
- 遇到第一个失败：1。
- 被中断：130。
- JSONL 文件读取失败：2。

```mermaid
flowchart TD
    Start["开始读取 JSONL"] --> Line{"下一行存在？"}
    Line -->|否| ExitOK["返回成功"]
    Line -->|是| Parse["解析 JSON 对象"]
    Parse --> ValidKeys{"只有 operation 与 args？"}
    ValidKeys -->|否| ErrorValidation["写入 batch_failed 信封"]
    ValidKeys -->|是| ValidateOp["检查 catalog 与 args"]
    ValidateOp --> Readonly{"effects 属于只读集合？"}
    Readonly -->|否| ErrorValidation
    Readonly -->|是| Exec["_daemon_exec(operation, args)"]
    Exec --> OkResult{"ok ?"}
    OkResult -->|是| NextLine["继续下一行"]
    OkResult -->|否| Stop["写入失败信封并返回 1"]
    NextLine --> Line
```

**图表来源**
- [rdc_tool/cli_batch.py:1-61](file://rdc_tool/cli_batch.py#L1-L61)
- [rdc_tool/cli.py:1717-1724](file://rdc_tool/cli.py#L1717-L1724)

### Shell 示例
```sh
echo '[{"operation":"rd.core.get_capabilities","args":{}}]' > batch.jsonl
rdc-tool batch batch.jsonl
printf '%s\n' \
  '{"operation":"rd.core.get_capabilities","args":{}}' \
  '{"operation":"rd.core.get_capabilities","args":{"detail_level":"summary"}}' \
  | cat > run.jsonl
rdc-tool batch run.jsonl
```

**章节来源**
- [rdc_tool/cli_batch.py:1-61](file://rdc_tool/cli_batch.py#L1-L61)
- [rdc_tool/cli.py:1717-1724](file://rdc_tool/cli.py#L1717-L1724)

## `tools list / search / describe`

这三个命令只消费 catalog 定义，通常不需要 worker，也不执行回放副作用。它们适合自动化构建人类可读的工具清单，或让上层系统根据 group、namespace、name、description、effects 和 execution_budget 过滤可用的操作。

### `tools list`
- **用途**：列出 catalog 中的 `rd.*` 工具。
- **可选参数**：
  - `--full`：返回完整 schema、effects、scope、evidence_kind、execution_budget 等。
  - `--namespace <命名空间>`：按 `rd.<namespace>` 命名空间过滤，例如 `capture`、`pipeline`、`resource`。
  - `--limit N`：限制返回数量；默认 0 表示不限。
  - `--json`：机器可读 JSON。
- **stdout**：always JSON。
- **结果**：`result_kind="rdc_tool.tools.list"`，返回 `tool_count`、catalog fingerprint、schema_version 和 `tools` 数组。

### `tools search`
- **用途**：基于 query 在 name、namespace、group 和 description 中做大小写不敏感的子串检索。
- **必要参数**：`query`；空查询返回 `query_required`。
- **可选参数**：`--limit N`（默认 20）、`--json`。
- **stdout**：always JSON。
- **结果**：`result_kind="rdc_tool.tools.search"`，返回输入的 `query`、匹配数 `tool_count` 与 `tools`。

### `tools describe`
- **用途**：查看指定操作的完整 catalog 定义。
- **必要参数**：`operation`，必须是 catalog 中的 `rd.*` 名称。
- **stdout**：always JSON。
- **结果**：
  - 存在时：`result_kind="rdc_tool.tools.describe"`，`data` 中包含 catalog 描述。
  - 不存在时：`result_kind="rdc_tool.tools.describe"`，`error.code="operation_not_found"`。

#### describe 返回的关键字段
根据生成的 tool reference 和 catalog 模型，`describe` 至少可用于确认以下契约能力：
| 字段 | 含义 |
|---|---|
| `input_schema` | Pydantic/JSON Schema 定义的参数字段、必填性、枚举、数值范围、类型约束。 |
| `effects` | 操作可能造成的运行时影响，如 `none`、`replay_position`、`replay_position_temporary`、`lifecycle`、`artifact_write` 等。 |
| `scope` | 作用域，通常为 `global`、`replay` 或会话相关范围。 |
| `evidence_kind` | 可提供的证据类型，常用于审计与回溯。 |
| `execution_budget` | 无进展超时规则，形式通常为 `rule=no_progress`，包含默认、最小与最大 `no_progress_ms`。 |

```mermaid
flowchart TD
    Cmd["tools list/search/describe"] --> Catalog["加载 catalog"]
    Catalog --> Filter{"list namespace / limit？"}
    Catalog --> Search{"search 全文匹配？"}
    Catalog --> Describe{"describe 单一 operation？"}
    Filter --> ResultList["rdc_tool.tools.list"]
    Search --> ResultSearch["rdc_tool.tools.search"]
    Describe --> NotFound{"找到 catalog entry？"}
    NotFound -->|是| ResultDescribe["rdc_tool.tools.describe"]
    NotFound -->|否| NotFoundErr["operation_not_found"]
```

**图表来源**
- [rdc_tool/cli.py:573-680](file://rdc_tool/cli.py#L573-L680)
- [docs/tool-reference.md:1-61](file://docs/tool-reference.md#L1-L61)

**章节来源**
- [rdc_tool/cli.py:573-680](file://rdc_tool/cli.py#L573-L680)
- [docs/tool-reference.md:1-61](file://docs/tool-reference.md#L1-L61)

## `context status / update / list / clear`

### 总述
`context` 命令操作的是 daemon 管理的上下文元数据，而非直接发起 `rd.*` 回放操作。上下文由 `--daemon-context` 选择，默认 `default`。它是一个命名空间，不充当跨编排者的任务交接机制。

### `context status`
- **用途**：只读查看 daemon 与 worker 身份、当前活动请求、排队请求、回放 session 的恢复状态与 context 快照。
- **必需参数**：无。
- **可选参数**：`--daemon-context <id>`、`--json`。
- **重要行为**：它是只读查询；实现明确不启动 daemon、不启动 worker、也不写入状态。
- **stdout**：canonical JSON，`result_kind="rdc_tool.context.status"`。
- **典型消费者**：人类运维人员与自动化系统在清理/重启前先判断上下文是否安全清空。

### `context update`
- **用途**：更新 Agent 可见的上下文字段，例如 notes、focus_pixel、focus_resource_id、focus_shader_id。
- **必需参数**：`--key`、`--value`。
- **可选参数**：`--daemon-context`、`--json`。
- **stdout**：canonical JSON，result kind 由底层 `rd.session.update_context` 返回。
- **退出码**：成功为 0；失败为非零。

### `context list`
- **用途**：列出当前 daemon 所知道的上下文。
- **stdout**：canonical JSON，由 `rd.session.list_contexts` 结果包装。
- **退出码**：成功 0，失败非零。

### `context clear`
- **用途**：清空当前上下文的状态。适合在修复损坏 session、清除 stale handle 或回收资源后重建上下文的自动化流程中调用。
- **可选参数**：`--daemon-context`、`--json`。
- **stdout**：成功时 `result_kind="rdc_tool.context.clear"`，data 包含 message、cleared 详情和 context_id；失败时返回 `runtime_error` envelope。

```mermaid
flowchart TD
    Status["context status"] --> OnlyRead["只读读取状态"]
    Update["context update"] --> SessionAPI["rd.session.update_context"]
    ListCmd["context list"] --> ListAPI["rd.session.list_contexts"]
    Clear["context clear"] --> CleanState["清除上下文状态"]
```

**图表来源**
- [rdc_tool/cli.py:680-780](file://rdc_tool/cli.py#L680-L780)
- [rdc_tool/cli.py:1684-1715](file://rdc_tool/cli.py#L1684-L1715)

**章节来源**
- [docs/public-contract.md:42-78](file://docs/public-contract.md#L42-L78)
- [rdc_tool/cli.py:680-780](file://rdc_tool/cli.py#L680-L780)
- [rdc_tool/cli.py:1684-1715](file://rdc_tool/cli.py#L1684-L1715)

## `daemon status / start / stop / cancel`

### 总述
`daemon` 子命令管理 RDC-Tool 守护进程的存活状态、所有权、心跳、取消与清理。大多数命令返回 canonical JSON，而不是直接抛出异常。

### `daemon status`
- **用途**：检查 daemon 是否正在运行并读取其公开状态。
- **stdout**：成功返回 `ok=true`，data 中包含 `running`、`state`；失败时返回 `ok=false` 的错误信封，可能包含 state 与 cleaned 信息。
- **语义**：status 自身是短期限定控制方法，不执行 long-running 回放操作。

### `daemon start`
- **用途**：确保对应 context 的 daemon 正在运行；如果不存在则启动。
- **stdout**：成功返回 `result_kind="rdc_tool.daemon.start"`，包含 message、`public_view(state)`、context_id 和 owner_pid；失败返回错误信封。
- **注意**：即使结果为错误信封，函数仍可能返回 0，因为“成功发现失败原因”不同于“操作本身成功”。

### `daemon stop`
- **用途**：停止当前 context 的 daemon。
- **stdout**：成功返回 `result_kind="rdc_tool.daemon.stop"`，包含 message、context_id 与 stopped；失败返回错误信封。

### `daemon cancel`
- **用途**：取消一个排队中或运行中的请求。
- **必要参数**：`--request-id`。
- **校验**：请求 ID 必须符合 `[A-Za-z0-9._:-]{1,128}`，否则返回 `invalid_request_id`。
- **stdout**：`result_kind="rdc_tool.daemon.cancel"`，data 为回执 `{request_id, trace_id, outcome, worker_exit?, settled_at_ms}`。
- **outcome**：
  - `cancelled`：排队取消或运行中收敛。
  - `completed`：取消前已结束。
  - `terminated`：worker 被终止。
  - `not_found`：没有找到相关回执。

```mermaid
sequenceDiagram
    participant User as "调用方"
    participant CLI as "rdc-tool daemon"
    participant State as "context 状态文件"
    participant Client as "client IPC"

    User->>CLI: "daemon status"
    CLI->>State: "load_state()"
    State-->>CLI: "state or None"
    CLI->>Client: "status RPC"
    Client-->>CLI: "running state"
    CLI-->>User: "canonical JSON"

    User->>CLI: "daemon cancel --request-id R"
    CLI->>Client: "cancel_request(R)"
    Client-->>CLI: "{outcome, trace_id, worker_exit...}"
    CLI-->>User: "result_kind=rdc_tool.daemon.cancel"
```

**图表来源**
- [rdc_tool/cli.py:280-420](file://rdc_tool/cli.py#L280-L420)
- [rdc_tool/cli.py:1621-1682](file://rdc_tool/cli.py#L1621-L1682)

**章节来源**
- [docs/public-contract.md:102-223](file://docs/public-contract.md#L102-L223)
- [rdc_tool/cli.py:280-420](file://rdc_tool/cli.py#L280-L420)
- [rdc_tool/cli.py:1621-1682](file://rdc_tool/cli.py#L1621-L1682)

## 辅助命令：`vfs`、`completion`、`doctor`

### `vfs`
- **用途**：提供只读的虚拟文件系统导航辅助，常用于回放或远端目标的文件系统探查。
- **子命令**：`ls`、`cat`、`resolve`、`tree`。
- **常用参数**：
  - `--path <路径>`：默认 `/`。
  - `--session-id <会话ID>`：针对特定 session 的文件系统视图。
  - `--format json\|tsv`：默认 `json`；TSV 目前主要用于 `vfs ls`；其他子命令不支持 TSV。
  - `tree` 专属：`--depth`、`--max-nodes`。
- **stdout**：
  - JSON：canonical envelope。
  - TSV（受支持场景）：TSV 文本优先输出；若无 tabular projection，则转为带提示的错误信封。

**章节来源**
- [rdc_tool/cli.py:969-1020](file://rdc_tool/cli.py#L969-L1020)
- [rdc_tool/cli.py:1430-1465](file://rdc_tool/cli.py#L1430-L1465)

### `completion`
- **用途**：为 shell 生成 `rdc-tool` 自动补全脚本。
- **必要参数**：`shell`，取值包括 `powershell`、`bash`、`zsh`、`fish`。
- **stdout**：可直接 eval 的 shell 补全脚本。
- **实现行为**：枚举 parser 中的选项与子命令组合，返回对应 shell 的 completion 正文。

**章节来源**
- [rdc_tool/cli.py:600-640](file://rdc_tool/cli.py#L600-L640)
- [rdc_tool/cli.py:1412-1430](file://rdc_tool/cli.py#L1412-L1430)

### `doctor`
- **用途**：健康检查 CLI 环境，包括 bundled Python、RenderDoc 原生库、Android APK、host tools、SPIR-V 工具、catalog fingerprint、日志目录、launcher 与 daemon 状态。
- **可选参数**：`--json`（内部隐藏开关）。
- **stdout**：
  - 环境完整：`result_kind="rdc_tool.doctor"`，`ok=true`，data 包含详细的 environment 状态。
  - 环境不完整：`ok=false`，code=`setup_incomplete`，data 仍包含诊断 details。
- **典型用例**：Smoke 测试、CI 初始化、Agent 启动前的依赖确认。

**章节来源**
- [README.md:1-50](file://README.md#L1-L50)
- [rdc_tool/cli.py:520-600](file://rdc_tool/cli.py#L520-L600)
- [pyproject.toml:1-42](file://pyproject.toml#L1-L42)

## 可复现的 Shell 示例

| 场景 | 命令 | 预期输出类型 |
|---|---|---|
| 查看安装根与诊断 | `rdc-tool --json doctor` | JSON |
| 查看工具版本 | `rdc-tool version --json` | JSON |
| 搜索纹理相关工具 | `rdc-tool --json tools search texture` | JSON |
| 描述某个操作 | `rdc-tool tools describe rd.pipeline.get_state --json` | JSON |
| 只读上下文状态 | `rdc-tool context status --json` | JSON |
| 启动一次简单 `call` | `rdc-tool --json call rd.core.get_capabilities` | JSON |
| 批量只读查询 | `echo '[{"operation":"rd.core.get_capabilities","args":{}}]' \| rdc-tool batch` | JSONL |
| 生成 bash 补全 | `rdc-tool completion bash` | shell 脚本文本 |
| VFS 列出 | `rdc-tool vfs ls --path / --format json` | JSON |
| 取消请求 | `rdc-tool daemon cancel --request-id req_a1b2c3` | JSON |
| Smoke（Linux 风格入口） | `bash bin/rdc-tool --json doctor` | JSON |

**章节来源**
- [README.md:20-77](file://README.md#L20-L77)
- [rdc_tool/cli.py:1412-1465](file://rdc_tool/cli.py#L1412-L1465)

## 错误处理与退出码

| 情况 | 典型代码 | 输出 | 典型退出码 |
|---|---|---|---|
| 普通成功 | `ok=true` | canonical JSON | 0 |
| 常规运行时错误 | `category=runtime` | canonical JSON | 1 (`EXIT_RUNTIME_ERR`) |
| 用法/参数错误 | `category=validation` | canonical JSON | 1 或 2（参数解析或批处理 IO 错误） |
| 断言比较失败 | diff/assert 不符合阈值 | canonical JSON | 1 (`EXIT_ASSERT_FAIL`) |
| `call` 不支持 TSV | `tabular_projection_missing` | canonical JSON | 1 |
| `batch` 文件不可读 | `batch_input_failed` | NDJSON envelope | 2 |
| `batch` 遇到首个失败 | `batch_failed` | NDJSON envelope | 1 |
| `batch` 被中断 | `batch_cancelled` | NDJSON envelope | 130 |
| 未知操作 | `operation_not_found` | canonical JSON | 1 |
| 未知 `request-id` | `invalid_request_id` | canonical JSON | 1 |
| `--no-progress-ms` 越界 | `invalid_no_progress_ms` | canonical JSON | 1 |

额外要点：
- 所有顶层未捕获异常最终被包装为 `rdc_tool.cli` 的错误信封。
- 长操作在 worker stuck、lost、unavailable、operation_cancelled 等情况下都回到 result_kind 为该操作名的错误信封，而不是抽象命令信封。
- TSV 失败不会静默丢弃结果，而是输出结构化错误并建议改用 `--format json`。

**章节来源**
- [rdc_tool/cli.py:60-120](file://rdc_tool/cli.py#L60-L120)
- [rdc_tool/cli.py:420-520](file://rdc_tool/cli.py#L420-L520)
- [rdc_tool/cli.py:1763-1781](file://rdc_tool/cli.py#L1763-L1781)
- [docs/public-contract.md:102-223](file://docs/public-contract.md#L102-L223)

## 结论
`rdc-tool` 的命令层围绕 canonical JSON envelope 设计：`call` 提供通用 `rd.*` 调用接口，`batch` 提供顺序安全的只读 JSONL 流水线，`tools` 暴露 catalog discovery，`context` 和 `daemon` 维护上下文与守护进程状态，`vfs`、`completion`、`doctor` 提供基础设施与运维能力。对于人类用户，默认 JSON 输出足够阅读；对于自动化系统，应始终以 `ok`、`result_kind` 与 `error.code` 为决策依据，并结合 `request-id`、`no-progress-ms` 和 `progress-stream` 获得可诊断的执行轨迹。