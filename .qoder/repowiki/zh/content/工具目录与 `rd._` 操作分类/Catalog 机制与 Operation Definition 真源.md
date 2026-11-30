# Catalog 机制与 Operation Definition 真源

<cite>
**本文引用文件**   
- [rdc_tool/operation_definitions.py](file://rdc_tool/operation_definitions.py)
- [rdc_tool/runtime_catalog.py](file://rdc_tool/runtime_catalog.py)
- [spec/build_catalog.py](file://spec/build_catalog.py)
- [spec/validate_catalog.py](file://spec/validate_catalog.py)
- [spec/tool_catalog.json](file://spec/tool_catalog.json)
- [scripts/generate_tool_reference.py](file://scripts/generate_tool_reference.py)
- [docs/tool-reference.md](file://docs/tool-reference.md)
- [scripts/release_gate.py](file://scripts/release_gate.py)
- [.github/workflows/ci.yml](file://.github/workflows/ci.yml)
</cite>

## 目录
1. [引言](#引言)
2. [项目结构总览](#项目结构总览)
3. [核心组件](#核心组件)
4. [架构总览](#架构总览)
5. [Operation Definition 字段与职责边界](#operation-definition-字段与职责边界)
6. [Catalog Payload、Fingerprint 与运行时行为](#catalog-payload-fingerprint-与运行时行为)
7. [维护流程：从源码到文档的完整链路](#维护流程从源码到文档的完整链路)
8. [依赖关系分析](#依赖关系分析)
9. [性能与正确性特征](#性能与正确性特征)
10. [故障排查指南](#故障排查指南)
11. [结论](#结论)

## 引言
RDC-Tool 的公开工具集合不通过“零散配置 + 手写文档”的方式维护，而是以 `rdc_tool/operation_definitions.py` 中的 Python 列表作为 **单一真源**。所有对外的 catalog payload、JSON catalog 和 docs/tool-reference.md 均由这些结构化定义生成。这样做的好处是：

- 工具的职责、参数模式、作用域、副作用证据、前置条件和分组信息集中在一个位置编辑。
- JSON catalog 不再是人工维护的自由文本，而是可被构建脚本重新生成的快照。
- SHA-256 fingerprint 将运行时的能力描述与特定源码快照绑定。
- CI、发布 gate 和用户端 tools list/search/describe 都依赖同一份一致性语义。

## 项目结构总览
围绕 Catalog 机制的相关文件可分为五类：

| 类别 | 文件 | 职责 |
| --- | --- | --- |
| 真源 | `rdc_tool/operation_definitions.py` | 声明全部公开操作的元数据与输入 schema。 |
| 运行时发现层 | `rdc_tool/runtime_catalog.py` | 从真源构建索引、catalog payload、操作描述与参数校验。 |
| 公共 Catalog 产物 | `spec/tool_catalog.json` | 由构建脚本写入的稳定 JSON；不是运行时直接消费的唯一入口。 |
| 构建与验证脚本 | `spec/build_catalog.py`、`spec/validate_catalog.py` | 重写或检查 JSON catalog 内容。 |
| 文档生成与发布门禁 | `scripts/generate_tool_reference.py`、`scripts/release_gate.py` | 生成 docs/tool-reference.md 并参与 release gate 校验。 |

```mermaid
graph TB
    Ops["Operation Definitions<br/>rdc_tool/operation_definitions.py"] --> RC["Runtime Catalog API<br/>rdc_tool/runtime_catalog.py"]
    RC --> Build["Build Catalog<br/>spec/build_catalog.py"]
    RC --> Gen["Generate Tool Reference<br/>scripts/generate_tool_reference.py"]
    Build --> JSON["Public Catalog<br/>spec/tool_catalog.json"]
    Gen --> Docs["Docs Tool Reference<br/>docs/tool-reference.md"]
    RC --> CLI["用户端调用<br/>tools list / search / describe / exec"]
    JSON --> Gate["Release Gate<br/>scripts/release_gate.py"]
    Docs --> Gate
    JSON --> Validate["Catalog Validation<br/>spec/validate_catalog.py"]
```

**图示来源**
- [rdc_tool/operation_definitions.py:1-20](file://rdc_tool/operation_definitions.py#L1-L20)
- [rdc_tool/runtime_catalog.py:1-99](file://rdc_tool/runtime_catalog.py#L1-L99)
- [spec/build_catalog.py:1-25](file://spec/build_catalog.py#L1-L25)
- [scripts/generate_tool_reference.py:1-139](file://scripts/generate_tool_reference.py#L1-L139)

**章节来源**
- [rdc_tool/operation_definitions.py:1-20](file://rdc_tool/operation_definitions.py#L1-L20)
- [rdc_tool/runtime_catalog.py:1-20](file://rdc_tool/runtime_catalog.py#L1-L20)

## 核心组件

### operation_definitions.py：唯一真源
该模块导出的 `OPERATIONS` 列表是公开操作定义的根节点。每条记录对应一个可用的 tool name；它同时描述：

- **名称与分组**：`name` 为公开调用名（例如 `rd.*`），`group` 用于分组展示与统计。
- **人类可读说明**：`description` 给出单句职责说明。
- **原始参数/返回说明**：`parameter_raw` 和 `returns_raw` 主要面向文档生成器。
- **参数名列表**：`param_names` 供参考，但实际约束由 `input_schema` 决定。
- **作用域与副作用**：`scope`、`effects`、`evidence_kind`、`path_inputs` 控制行为模型与观察范围。
- **执行预算**：`execution_budget` 声明工具的超时/进度策略限制。
- **前置条件**：`prerequisites` 表明某个参数必须由哪些其他 tool 暴露的能力提供。

在仓库快照中，已包含 129 个工具，并按缓冲区、捕获、事件、渲染管线、远程连接等主题分组。新增工具时，不应只写注释或扩展命令行帮助；必须向 `OPERATIONS` 增加一条符合现有字段的字典记录。

**章节来源**
- [rdc_tool/operation_definitions.py:1-20](file://rdc_tool/operation_definitions.py#L1-L20)
- [spec/tool_catalog.json:1-40](file://spec/tool_catalog.json#L1-L40)

### runtime_catalog.py：真源的运行时包装
`runtime_catalog.py` 只做三件事：从 `OPERATIONS` 建立不变索引、生成 catalog payload，并提供参数校验。

关键 API 语义如下：

| API | 行为 |
| --- | --- |
| `_index(operations)` | 按 `name` 去重建立映射；重复 name 抛出异常。 |
| `load_tool_catalog()` | 返回 `OPERATIONS` 的一份深拷贝，防止外部修改真源影响索引。 |
| `catalog_payload()` | 计算序列化后的 SHA-256 fingerprint，并返回稳定字段对象。 |
| `describe_operation(name)` | 查找单个操作定义，未知 name 抛出错误。 |
| `validate_operation_arguments(name, arguments)` | 使用 `input_schema` 校验调用方提供的参数字典。 |

```mermaid
classDiagram
    class RuntimeCatalog {
        "SOURCE_PATH"
        "OPERATION_INDEX : map<string, dict>"
        + load_tool_catalog() list
        + catalog_payload() dict
        + describe_operation(name) dict
        + validate_operation_arguments(name, arguments) void
        - _index(operations) map
    }
    RuntimeCatalog --> Operations : "读取 rdc_tool.operation_definitions.OPERATIONS"
```

**图示来源**
- [rdc_tool/runtime_catalog.py:15-35](file://rdc_tool/runtime_catalog.py#L15-L35)
- [rdc_tool/runtime_catalog.py:37-99](file://rdc_tool/runtime_catalog.py#L37-L99)

**章节来源**
- [rdc_tool/runtime_catalog.py:15-35](file://rdc_tool/runtime_catalog.py#L15-L35)
- [rdc_tool/runtime_catalog.py:37-99](file://rdc_tool/runtime_catalog.py#L37-L99)

### spec/build_catalog.py：生成 Public Catalog
该脚本从 `runtime_catalog.catalog_payload()` 获取当前源码定义，并以 UTF-8 JSON 写入 `spec/tool_catalog.json`。支持 `--check` 模式比较目标文件是否与本次构建结果完全一致。这是保持 JSON catalog 与 Python 真源同步的关键步骤。

**章节来源**
- [spec/build_catalog.py:1-25](file://spec/build_catalog.py#L1-L25)

### spec/validate_catalog.py：Catalog 结构健康检查
校验逻辑覆盖三类问题：

1. **可读性检查**：source_path 必须是相对路径且不能含绝对路径前缀；group label、description、parameter_raw、returns_raw 不能包含乱码片段或长占位符。
2. **Schema 检查**：prerequisites 必须仅使用白名单 requires 值，且每个 prerequisite 都要显式声明 via_tools；via_tools 不能自引用且必须指向存在 tool name；supports_projection.tabular 必须在 param_names 中包含 projection。
3. **Catalog 层级检查**：tool_count 必须与实际 tools 长度相等；tool name 必须唯一；必须以 `rd.` 开头。

注意：该校验器检查的是 `spec/tool_catalog.json` 的内容，而不是运行时直接从 Python 解析 schema。

**章节来源**
- [spec/validate_catalog.py:1-153](file://spec/validate_catalog.py#L1-L153)

### scripts/generate_tool_reference.py：文档生成器
该脚本同样调用 `catalog_payload()`，把工具按 group 排序并输出 Markdown 表格。每行展示：

- 工具名
- description
- input_schema 摘要
- returns_raw
- scope、effects、evidence_kind 组合串
- prerequisites

它会显示 catalog fingerprint，并在 `--check` 模式下拒绝未同步的 docs/tool-reference.md。

**章节来源**
- [scripts/generate_tool_reference.py:1-139](file://scripts/generate_tool_reference.py#L1-L139)
- [docs/tool-reference.md:1-40](file://docs/tool-reference.md#L1-L40)

### scripts/release_gate.py：发布门禁
release gate 明确要求 `docs/tool-reference.md` 存在于打包产物中，并读取 `spec/tool_catalog.json` 检查：

- JSON 是否合法；
- tools 是否为列表；
- tool_count 是否与数组长度一致；
- 工具名集合是否与 Python 侧 `catalog_payload()` 导出的一致。

因此，即使 JSON 文件格式合法，如果其中缺少某个新添加的操作，或在真源改名却忘记更新 JSON，发布流程仍可能失败。

**章节来源**
- [scripts/release_gate.py:1-90](file://scripts/release_gate.py#L1-L90)

### .github/workflows/ci.yml：持续集成入口
CI 调用了三个关键命令：

- `python spec/validate_catalog.py`
- `python spec/build_catalog.py --check`
- `python scripts/generate_tool_reference.py --check`

这表明官方期望开发者提交之前确保 JSON catalog 和工具参考文档都已再生成且无差异。

**章节来源**
- [.github/workflows/ci.yml:24-42](file://.github/workflows/ci.yml#L24-L42)

## 架构总览

```mermaid
flowchart TD
    Dev["开发者编辑 Operation Definition"] --> Check["本地验证与构建"]
    Check --> BuildCat["spec/build_catalog.py 生成 JSON"]
    Check --> GenDoc["scripts/generate_tool_reference.py 生成工具参考"]
    BuildCat --> Validate["spec/validate_catalog.py 校验 Catalog"]
    GenDoc --> DocFresh{"docs/tool-reference.md 已同步？"}
    DocFresh -->|"否"| Fail["构建失败：需要重新生成"]
    DocFresh -->|"是"| CICheck["CI 再次运行校验"]
    CICheck --> ReleaseGate["scripts/release_gate.py"]
    ReleaseGate --> Release["发布包"]
```

[此图为概念性维护流程；不映射具体代码实现]

## Operation Definition 字段与职责边界

下表按对外契约角度解释每个重要字段：

| 字段 | 类型或结构 | 职责边界 | 对调用方的影响 |
| --- | --- | --- | --- |
| `name` | string | 唯一公开操作名，必须以 `rd.` 命名空间前缀开头。 | 决定 `rdc-tool call <name>`、tools list/search、tools describe 的识别键。 |
| `group` | string | 分类标签，用于 grouping、计数和用户文档分组表。 | 改变分组统计、docs/tool-reference.md 分组顺序与数量。 |
| `scope` | string | 表示操作作用于全局状态还是 replay 会话。 | 影响调度模型、权限评估与上下文有效性检查。 |
| `effects` | string[] | 列出该工具可能产生的副作用类别，如回放定位变化、生命周期变更、artifact 写入等。 | 帮助用户理解工具是否具有侵入性或破坏性，并影响审计或隔离策略。 |
| `evidence_kind` | string 或空值 | 表示工具输出是否具备特定证据语义；None 在 JSON 中表示 `null`。 | 通常用于区分普通结果与需要额外证明的数据流。 |
| `input_schema` | JSON Schema 子集 | 描述参数的必填性、枚举、类型、最小/最大、对象属性约束以及 `oneOf` / `not` 等组合约束。 | `validate_operation_arguments` 在此阶段拒绝对非法入参调用 handler；也是 tool-reference 的参数摘要来源。 |
| `execution_budget` | object | 声明默认无进度超时毫秒数、允许的最小/最大时间窗口及执行进度规则。 | 限制长时间无反馈任务的上限，避免阻塞进程或会话。 |
| `prerequisites` | list<object> | 声明某个参数如何由另一个 tool 的能力提供，包括 requires、when、via_tools。 | 驱动 capability detection、CLI 智能补全和调用方能力探测；但不能替代运行时真实状态。 |
| `path_inputs` | list<object> | 描述路径类型的输入及其访问方向，例如 write。 | 帮助调用方识别会写磁盘的操作，但不代表安全授权已由 catalog 授予。 |

### 典型字段示例语义
- `scope=replay` 表示操作需要在有效 Replay Session 上下文中执行。
- `effects=['replay_position']` 表示操作会改变回放位置，属于潜在入侵行为。
- `effects=[]` 表示该操作没有标准副作用；但这不能证明实现完全幂等。
- `evidence_kind=null` 表示该工具不声明额外的证据类型。
- `input_schema.required` 决定哪些参数必须由调用方提供。
- `execution_budget.rule`、`_no_progress_ms` 和 `_min/max_ms` 共同约束工具的执行时间特性。

**章节来源**
- [rdc_tool/operation_definitions.py:20-120](file://rdc_tool/operation_definitions.py#L20-L120)
- [spec/tool_catalog.json:1-120](file://spec/tool_catalog.json#L1-L120)

## Catalog Payload、Fingerprint 与运行时行为

### catalog_payload 的结构
Python 侧 `catalog_payload()` 生成的数据结构包含：

| 顶层字段 | 含义 |
| --- | --- |
| `schema_version` | 当前 catalog schema 版本，当前固定为 `"1"`。 |
| `source_path` | 真源路径，始终为 `rdc_tool/operation_definitions.py`。 |
| `fingerprint` | 对工具列表做确定序列化后的 SHA-256。 |
| `tool_count` | 工具总数，必须与 `tools` 数组长度一致。 |
| `groups` | group -> 数量的统计映射。 |
| `tools` | 所有 operation definition 的复制列表。 |

```mermaid
flowchart TD
    Start(["开始"]) --> LoadOps["加载 OPERATIONS"]
    LoadOps --> Serialize["按排序键与紧凑分隔符序列化"]
    Serialize --> Hash["SHA-256 计算指纹"]
    Hash --> Groups["统计分组计数"]
    Groups --> Result["构造 {schema_version, source_path, fingerprint, tool_count, groups, tools}"]
```

**图示来源**
- [rdc_tool/runtime_catalog.py:37-50](file://rdc_tool/runtime_catalog.py#L37-L50)

### Fingerprint 为何重要
fingerprint 由工具列表的确定化序列化和 SHA-256 构成。若以下任一内容变化，指纹都会变化：

- tool name、group、scope、effects、input_schema 等元数据；
- operations 列表的顺序；
- `schema_version` 或 `source_path`；
- JSON 序列化细节（sort_keys、separators、ensure_ascii）。

这意味着：

- 同一个 catalog fingerprint 可被视为“同一组公开能力”的稳定标识；
- `docs/tool-reference.md` 内的 fingerprint 应与 spec/tool_catalog.json 一致；
- 若两者不一致，说明有人手动修改了 catalog 而未重新生成；
- fingerprint 本身不能保证运行环境中一定实现了该操作——它只固化 Python 侧的定义。

### runtime_catalog.py 的 discovery 与 validation 语义
`runtime_catalog` 负责：

1. **Discovery**：通过 `OPERATIONS` 列表发现全部公开操作。
2. **Indexing**：按 name 建索引并检测重复。
3. **Description**：通过 `describe_operation(name)` 提供单一操作的只读视图。
4. **Validation**：通过 `validate_operation_arguments(name, arguments)` 复现 catalog 的 `input_schema` 约束。

```mermaid
sequenceDiagram
    participant Caller as "调用方"
    participant RC as "runtime_catalog.py"
    participant Ops as "operation_definitions.py"

    Caller->>RC: describe_operation(name)
    RC->>Ops: 读取 OPERATION_INDEX[name]
    Ops-->>RC: operation definition
    RC-->>Caller: 操作定义副本

    Caller->>RC: validate_operation_arguments(name, arguments)
    RC->>RC: 解析 input_schema
    RC->>Caller: 成功或抛出参数错误
```

**图示来源**
- [rdc_tool/runtime_catalog.py:37-99](file://rdc_tool/runtime_catalog.py#L37-L99)

**章节来源**
- [rdc_tool/runtime_catalog.py:17-50](file://rdc_tool/runtime_catalog.py#L17-L50)
- [spec/tool_catalog.json:1-20](file://spec/tool_catalog.json#L1-L20)

## 维护流程：从源码到文档的完整链路

### 新增 Operation 的标准步骤

1. **编辑真源**
   - 在 `rdc_tool/operation_definitions.py` 的 `OPERATIONS` 中添加一条记录。
   - 填写 `name`、`group`、`description`、`input_schema`、`scope`、`effects`、`evidence_kind`、`execution_budget` 等必要字段。
   - 如需前置能力，填写 `prerequisites`；如需路径写入，填写 `path_inputs`。

2. **不要伪造未来能力**
   - catalog 条目只能描述当前已在 Python 中注册并可被运行时发现的能力。
   - 不要把“规划中”“即将支持”的功能加入 `OPERATIONS`。
   - 未来功能应保留在设计说明或 TODO 中，而不是公开工具契约里。

3. **刷新 JSON catalog**
   ```bash
   python spec/build_catalog.py
   ```

4. **运行 catalog 校验**
   ```bash
   python spec/validate_catalog.py
   ```

5. **重新生成工具参考文档**
   ```bash
   python scripts/generate_tool_reference.py
   ```

6. **检查指纹与文档一致性**
   - 确认 `spec/tool_catalog.json` 中的 `fingerprint`。
   - 确认 `docs/tool-reference.md` 顶部也报告相同 fingerprint。
   - 确认 group 数量、工具数量与预期一致。

7. **在 CI 环境下最终验证**
   - 如果本地可用，可在模拟 CI 步骤中运行：
     - `python spec/validate_catalog.py`
     - `python spec/build_catalog.py --check`
     - `python scripts/generate_tool_reference.py --check`

### 修改已有 Operation
如果需要更改已有工具的行为契约：

- 优先修改 `name`、`group`、`scope`、`effects`、`evidence_kind`、`input_schema`。
- 谨慎修改已有 `name`，因为这会破坏现有调用方和文档。
- 若确实需要改名字，应视作破坏性变更，并同步更新所有引用其名称的外部流程。
- 完成后仍需依次刷新 JSON 和文档，并检查 fingerprint 变化是否符合预期。

**章节来源**
- [spec/build_catalog.py:10-25](file://spec/build_catalog.py#L10-L25)
- [spec/validate_catalog.py:111-153](file://spec/validate_catalog.py#L111-L153)
- [scripts/generate_tool_reference.py:114-139](file://scripts/generate_tool_reference.py#L114-L139)

## 依赖关系分析

```mermaid
graph LR
    OPS["operation_definitions.py<br/>OPERATIONS"] --> RCT["runtime_catalog.py"]
    RCT --> BUILD["spec/build_catalog.py"]
    RCT --> GEN["scripts/generate_tool_reference.py"]
    BUILD --> CAT["spec/tool_catalog.json"]
    GEN --> DOC["docs/tool-reference.md"]
    CAT --> VALID["spec/validate_catalog.py"]
    CAT --> GATE["scripts/release_gate.py"]
    DOC --> GATE
```

**图示来源**
- [rdc_tool/operation_definitions.py:1-20](file://rdc_tool/operation_definitions.py#L1-L20)
- [rdc_tool/runtime_catalog.py:17-50](file://rdc_tool/runtime_catalog.py#L17-L50)
- [spec/build_catalog.py:10-25](file://spec/build_catalog.py#L10-L25)
- [scripts/generate_tool_reference.py:12-22](file://scripts/generate_tool_reference.py#L12-L22)
- [scripts/release_gate.py:18-33](file://scripts/release_gate.py#L18-L33)

### 耦合与内聚
- `operation_definitions.py` 高度内聚于操作元数据。
- `runtime_catalog.py` 是 Python 侧发现与校验的核心，耦合度低但重要性极高。
- `spec/tool_catalog.json` 与 `docs/tool-reference.md` 均为衍生产物，应避免手工长期持有差异化内容。
- `scripts/release_gate.py` 聚合多个发布检查，一旦 catalog 或文档失步，最容易在这里失败。

**章节来源**
- [scripts/release_gate.py:18-50](file://scripts/release_gate.py#L18-L50)

## 性能与正确性特征

### 运行时 catalog discovery
- `OPERATION_INDEX` 是一次性构建的只读映射，查找复杂度为 O(1)。
- `load_tool_catalog()` 每次调用返回深拷贝，因此不会污染内部状态，但会增加内存开销；适合序列化、输出和测试场景。
- fingerprint 计算需要对整个 tools 列表做 JSON 序列化，属于一次性构建成本。

### 参数校验复杂度
`validate_operation_arguments` 递归遍历输入树：

- 对于简单标量和对象，代价近似线性于输入树大小。
- `oneOf` 会对每个分支再调用验证函数，最坏情况下可能带来指数增长风险。
- 嵌套对象、数组和 deep schema 会增大校验成本。
- 因此，对于大型动态输入（例如巨型 array 或 deeply nested layout），调用方应在上游先做尺寸和结构限制。

**章节来源**
- [rdc_tool/runtime_catalog.py:37-99](file://rdc_tool/runtime_catalog.py#L37-L99)

## 故障排查指南

### 1. tool name 不一致或未以 `rd.` 开头
**现象：**
- `rdc-tool tools list` 缺少新工具。
- `spec/validate_catalog.py` 报告无效的 tool name 前缀。
- `rdc-tool tools describe rd.xxx` 提示未知操作。

**常见原因：**
- 没有在 `OPERATIONS` 中添加记录。
- 修改 name 但没有同步 JSON 和文档。
- JSON 中手动拼出错误名称。

**修复建议：**
- 先在 `rdc_tool/operation_definitions.py` 添加 true definition。
- 运行 `spec/build_catalog.py`。
- 运行 `spec/validate_catalog.py`。
- 运行 `scripts/generate_tool_reference.py`。

**章节来源**
- [spec/validate_catalog.py:131-147](file://spec/validate_catalog.py#L131-L147)
- [rdc_tool/runtime_catalog.py:60-68](file://rdc_tool/runtime_catalog.py#L60-L68)

### 2. group 名称或分组统计不一致
**现象：**
- `docs/tool-reference.md` 的分组数与预期不同。
- spec/tool_catalog.json 中 `groups` 数量与工具条目的分布不符。
- 分组顺序发生变化导致 diff 变大。

**常见原因：**
- 新增工具后没有重新生成 tool-reference。
- 手动调整了 JSON 中的 group 但未调整所有同组工具。
- 工具被移入了错误的 group。

**修复建议：**
- 确认工具 belongs 到业务上合适的 group。
- 重新执行 build_catalog 和 generate_tool_reference。
- 检查 docs/tool-reference.md 的分组表和首行汇总。

**章节来源**
- [specs/tool_catalog.json:9-40](file://spec/tool_catalog.json#L9-L40)
- [scripts/generate_tool_reference.py:62-97](file://scripts/generate_tool_reference.py#L62-L97)

### 3. input_schema 与实际参数行为不一致
**现象：**
- `rdc-tool exec` 在参数未达业务实现预期时报错。
- `validate_operation_arguments` 拒绝原本合法的参数。
- documentation 中的参数信息与运行时报错位置矛盾。

**常见原因：**
- 新增了参数但没加进 `input_schema.properties`。
- 改了 `required` 但没有同步 `param_names` 和文档期望。
- 使用了 `enum`，但传入值未同步更新。
- 复杂对象类型缺少 `properties` 或嵌套 items 类型。

**修复建议：**
- 将 `input_schema` 视为契约边界：任何运行时校验行为应首先在该 schema 中表达。
- 使用 `enum`、`minimum`/`maximum`、`additionalProperties: false`、`oneOf`、`not` 精确表达允许与禁止的组合。
- 对于大数组和深度对象，考虑在上游调用处截断或限制尺寸。

**章节来源**
- [rdc_tool/runtime_catalog.py:70-99](file://rdc_tool/runtime_catalog.py#L70-L99)

### 4. fingerprint 不匹配
**现象：**
- `docs/tool-reference.md` 顶部的 fingerprint 与 `spec/tool_catalog.json` 中的不同。
- 本地构建能通过但 CI 报告 stale。
- 有人在 JSON 中手动增删字段而没有更新真源。

**常见原因：**
- 修改了 `OPERATIONS` 但没有运行 `spec/build_catalog.py`。
- 修改了 JSON 但没有重新运行生成器。
- 修改了 schema 版本或序列化细节，导致 fingerprint 基准变化。

**修复建议：**
- 删除人为干预，重新运行 `spec/build_catalog.py`。
- 重新运行 `scripts/generate_tool_reference.py`。
- 检查两个文件中的 fingerprint 是否一致。
- 确认 fingerprint 变化是由预期变更引起。

**章节来源**
- [rdc_tool/runtime_catalog.py:44-50](file://rdc_tool/runtime_catalog.py#L44-L50)
- [scripts/generate_tool_reference.py:50-67](file://scripts/generate_tool_reference.py#L50-L67)

### 5. daemon exec 无法发现工具
**现象：**
- `rdc-tool tools list` 能列出工具。
- `rdc-tool exec` 仍然报未知 operation。

**常见原因：**
- 真源中定义了操作，但尚未生成 JSON 或通过发布 gate。
- 调用时使用错误 name。
- 运行时 side 没有找到匹配的 handler，而非 catalog 层问题。

**排查步骤：**
1. 用 `rdc-tool tools describe rd.xxxx` 确认工具是否在 catalog 中。
2. 检查 tool name 是否完全匹配。
3. 检查 `spec/tool_catalog.json` 中是否存在该 name。
4. 检查 `operate_definitions.py` 中的 `scope` 是否意味着需要会话前提。
5. 如果 catalog 中有但 exec 失败，进一步定位 handler 路由和 executor。

**章节来源**
- [rdc_tool/runtime_catalog.py:52-68](file://rdc_tool/runtime_catalog.py#L52-L68)

### 6. release gate 失败
**现象：**
- JSON catalog 存在但发布失败。
- 报告 tool_count mismatch 或 names set mismatch。
- 报错 missing catalog、invalid catalog json。

**常见原因：**
- Python 侧 `catalog_payload()` 产出的工具名集合与 `spec/tool_catalog.json` 不同。
- JSON 被手工篡改或删除了某个 tool entry。
- 添加了新工具但漏跑 `spec/build_catalog.py`。

**修复建议：**
- 重新运行 `python spec/build_catalog.py`。
- 运行 `python scripts/release_gate.py` 查看更完整的发布检查结果。
- 如果是在 CI 环境，确保 workflow 命令未被跳过。

**章节来源**
- [scripts/release_gate.py:18-50](file://scripts/release_gate.py#L18-L50)
- [.github/workflows/ci.yml:24-42](file://.github/workflows/ci.yml#L24-L42)

### 7. 前端 tools search 或 describe 不可用或不一致
**现象：**
- `rdc-tool tools list` 返回数量不符合预期。
- `rdc-tool tools search` 找不到预期关键词。
- `rdc-tool tools describe rd.xxxx` 显示错误或空白。

**常见原因：**
- 描述字段只存在于 JSON 但未更新到 Python 真源。
- tool 被分组到了非常规 group。
- 文档生成未重新执行，导致 UI 或后端依赖缓存基于旧文档。

**修复建议：**
- 确认 `description`、`group`、`name` 都在 `rdc_tool/operation_definitions.py` 正确设置。
- 重新生成 catalog 和 tool reference。
- 检查 `spec/validate_catalog.py` 可读性错误输出。

**章节来源**
- [spec/validate_catalog.py:26-63](file://spec/validate_catalog.py#L26-L63)

## 结论
RDC-Tool 的 Catalog 机制建立在“Python 源码即真源”的设计上：`rdc_tool/operation_definitions.py` 是公开能力的权威声明，`rdc_tool/runtime_catalog.py` 将其转换为 discovery、payload、description 和参数校验，而 `spec/tool_catalog.json` 与 `docs/tool-reference.md` 是可重复生成的下游产物。SHA-256 fingerprint 提供了跨构建的契约稳定性检查。

维护这条链的最佳实践是：

- 只编辑真源；
- 不假托未来能力进入 catalog；
- 每次变更后依次生成并校验 catalog 和文档；
- 把 fingerprint、tool_count、groups、unique name 和 tool name prefix 的一致性视为契约护栏；
- 让用户端 `tools list/search/describe` 和 daemon exec 的行为始终与真源对齐。