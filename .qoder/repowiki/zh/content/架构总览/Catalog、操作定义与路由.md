# Catalog、操作定义与路由

<cite>
**本文引用的文件**
- [rdc_tool/operation_definitions.py](file://rdc_tool/operation_definitions.py)
- [rdc_tool/runtime_catalog.py](file://rdc_tool/runtime_catalog.py)
- [spec/tool_catalog.json](file://spec/tool_catalog.json)
- [spec/validate_catalog.py](file://spec/validate_catalog.py)
- [scripts/generate_tool_reference.py](file://scripts/generate_tool_reference.py)
- [rdc_tool/runtime/dispatch.py](file://rdc_tool/runtime/dispatch.py)
- [rdc_tool/runtime/routing.py](file://rdc_tool/runtime/routing.py)
- [rdc_tool/runtime/operations/core.py](file://rdc_tool/runtime/operations/core.py)
- [specs/distribution_metadata.py](file://scripts/distribution_metadata.py)
</cite>

## 目录
1. [引言](#引言)
2. [项目结构与关键边界](#项目结构与关键边界)
3. [操作定义真源](#操作定义真源)
4. [Catalog 生成与指纹](#catalog-生成与指纹)
5. [发现流程：安装到已验证工具](#发现流程安装到已验证工具)
6. [运行时路由分发](#运行时路由分发)
7. [操作声明字段在系统中的使用](#操作声明字段在系统中的使用)
8. [分组索引与当前分类](#分组索引与当前分类)
9. [新增操作的实现路径](#新增操作的实现路径)
10. [版本与能力发布](#版本与能力发布)
11. [架构总览图](#架构总览图)
12. [故障排查](#故障排查)
13. [结论](#结论)

## 引言
本文件说明 RDC-Tool 的“操作目录”和“操作路由”机制。其核心原则是：**操作定义唯一来源于 `rdc_tool/operation_definitions.py`，其余产物都是派生或校验结果**。该设计使公开 API、工具参考文档、目录快照和调用方能力判断都围绕同一份定义展开，避免手工同步造成的漂移。

## 项目结构与关键边界
RDC-Tool 在此主题下的职责划分如下：

| 层次 | 主要文件或产物 | 职责 |
|---|---|---|
| 真源层 | `rdc_tool/operation_definitions.py` | 维护 `OPERATIONS` 列表；每个条目是一个操作的完整声明 |
| 目录层 | `rdc_tool/runtime_catalog.py`、`spec/tool_catalog.json` | 把真源转换为目录 payload + SHA-256 指纹；JSON 是供消费方查看的只读快照 |
| 文档层 | `scripts/generate_tool_reference.py`、`docs/tool-reference.md` | 从 catalog payload 生成面向用户的 Markdown 工具参考 |
| 调用层 | `rdc_tool/runtime/dispatch.py`、`rdc_tool/runtime/routing.py` | 处理请求上下文、验证参数、按命名空间路由并调用操作实现 |
| 实现层 | `rdc_tool/runtime/operations/<namespace>.py` | 根据 operation name 中的 namespace 与 action 分派到具体逻辑 |
| 服务层 | `rdc_tool/core/*` | 真实的数据访问、回放、管线、调试等后端能力 |

```mermaid
graph TB
    A["操作定义<br/>operation_definitions.py"] --> B["目录生成<br/>runtime_catalog.py"]
    B --> C["目录快照<br/>spec/tool_catalog.json"]
    B --> D["文档生成<br/>generate_tool_reference.py"]
    D --> E["工具参考<br/>docs/tool-reference.md"]
    F["调用入口<br/>dispatch_operation()"] --> G["参数与前置条件检查<br/>runtime_catalog.py + routing.py"]
    G --> H["命名空间路由<br/>routing.py"]
    H --> I["操作模块<br/>operations/<namespace>.py"]
    I --> J["核心服务<br/>core/*"]
```

**图表来源**
- [rdc_tool/runtime_catalog.py:1-63](file://rdc_tool/runtime_catalog.py#L1-L63)
- [scripts/generate_tool_reference.py:1-74](file://scripts/generate_tool_reference.py#L1-L74)
- [rdc_tool/runtime/dispatch.py:1-72](file://rdc_tool/runtime/dispatch.py#L1-L72)
- [rdc_tool/runtime/routing.py:1-56](file://rdc_tool/runtime/routing.py#L1-L56)

**章节来源**
- [rdc_tool/runtime_catalog.py:1-21](file://rdc_tool/runtime_catalog.py#L1-L21)
- [scripts/generate_tool_reference.py:13-74](file://scripts/generate_tool_reference.py#L13-L74)

## 操作定义真源
所有公开操作都集中在 `OPERATIONS` 列表中。每个操作至少包括以下字段：

| 字段 | 作用 |
|---|---|
| `name` | 全局唯一的 `rd.<namespace>.<action>` 标识，也是用户直接调用的工具名 |
| `group` | 分组标签，用于工具参考和组织目录 |
| `description` | 自然语言描述 |
| `parameter_raw` / `returns_raw` | 人类可读的参数与返回值说明，被文档生成器转成表格 |
| `param_names` | 显式列出输入参数名称，辅助投影、文档和校验 |
| `prerequisites` | 声明运行前置状态，如必须有 `session_id`、`capture_file_id` 或远程连接 |
| `namespace` | 路由到 `operations/<namespace>.py` 的名称 |
| `input_schema` | JSON Schema 风格描述，控制参数类型、必填项、枚举、范围以及禁止组合 |
| `scope` | 影响范围语义，例如 `global` 或 `replay` |
| `effects` | 副作用清单，如生命周期变更、事件位置变化、artifact 写入等 |
| `evidence_kind` | 证明/证据分类，便于错误归类和审计 |
| `path_inputs` | 指明哪些字符串参数代表文件系统访问及其权限方向 |

`OPERATIONS` 中同一个 `name` 若出现重复，会在导入真源时被目录层拒绝，这是第一道防御。

```mermaid
flowchart TD
    Start(["新增一条操作"]) --> Define["在 OPERATION_DEFINITIONS 中添加字典条目"]
    Define --> Fields{"字段是否齐全？"}
    Fields -->|否| FixFields["修正 name、namespace、schema、effects 等"]
    Fields -->|是| VerifySchema["验证 input_schema 可被解析"]
    VerifySchema --> GenerateCatalog["运行 catalog 与工具参考生成"]
    GenerateCatalog --> AddTest["补充行为测试或回归数据"]
    AddTest --> UpdateDoc["更新 spec/tool_catalog.json 与 docs/tool-reference.md"]
    UpdateDoc --> Done(["完成"])
```

**章节来源**
- [rdc_tool/operation_definitions.py:1-6](file://rdc_tool/operation_definitions.py#L1-L6)
- [rdc_tool/operation_definitions.py:1-24](file://rdc_tool/operation_definitions.py#L1-L24)
- [rdc_tool/runtime_catalog.py:16-29](file://rdc_tool/runtime_catalog.py#L16-L29)

## Catalog 生成与指纹
目录由 `rdc_tool/runtime_catalog.py` 构建，过程如下：

1. **加载真源**：通过 `load_tool_catalog()` 复制一份 `OPERATIONS` 列表。
2. **计算工具计数与分组**：统计工具总数和各 `group` 下工具数量。
3. **序列化并计算指纹**：使用固定选项对工具数组做稳定 JSON 序列化（排序键、ASCII 编码、紧凑分隔），再计算 SHA-256。
4. **输出 payload**：包含 `schema_version`、`source_path`、`fingerprint`、`tool_count`、`groups` 与 `tools`。

`spec/tool_catalog.json` 不是运行时读取的配置，而是这个 payload 的持久快照。它的职责是向外部调用者和自动化流水线提供稳定的发布契约。

```mermaid
sequenceDiagram
    participant Def as "operation_definitions.py"
    participant Cat as "runtime_catalog.py"
    participant JSON as "spec/tool_catalog.json"
    participant Doc as "generate_tool_reference.py"

    Callers->>Cat: 调用 catalog_payload()
    Cat->>Def: 读取 OPERATIONS
    Cat->>Cat: 深度复制并统计 group
    Cat->>Cat: JSON.dumps 排序后计算 SHA-256
    Cat-->>Callers: {schema_version, fingerprint, groups, tools}
    Cat->>JSON: 写出目录快照
    Doc->>Cat: 读取 catalog_payload()
    Doc->>Doc: 按 group 生成分组与工具参考表
```

**图表来源**
- [rdc_tool/runtime_catalog.py:31-63](file://rdc_tool/runtime_catalog.py#L31-L63)
- [scripts/generate_tool_reference.py:60-105](file://scripts/generate_tool_reference.py#L60-L105)

**章节来源**
- [rdc_tool/runtime_catalog.py:31-63](file://rdc_tool/runtime_catalog.py#L31-L63)
- [spec/tool_catalog.json:1-24](file://spec/tool_catalog.json#L1-L24)

## 发现流程：安装到已验证工具
典型的 agent 或 caller 发现流程为：

| 步骤 | 参与方 | 说明 |
|---|---|---|
| 选择安装 | `discovery` 与平台代码 | 根据目标、CPU 架构、Python 环境和依赖决定本地 Python runtime、native binary 或远端代理 |
| 获取 catalog | `runtime_catalog.py` 或已发布 JSON | 调用方能通过目录接口获得当前能力的完整列表 |
| 校验指纹 | catalog consumer | 比较接收到的 payload 的 `fingerprint` 与预期值，防止目录篡改或旧目录混用新能力 |
| 列出可用工具 | `rd.core.list_tools`、`rd.core.get_tool_graph` | 在已知合法 tool names 基础上过滤 namespace、group、capability、角色等维度 |
| 调用工具 | `dispatch_operation` → `routing` → `operations` | 只允许已通过目录暴露且签名匹配的名称进入执行路径 |

需要注意，“能力发布”不能等同于“包版本”。一个包版本可以包含多个 capability 集合，而 capability 本身也可能随上下文（例如是否开启 remote、能否 replay）变化。`rd.core.get_capabilities` 返回的是运行时视角的真实能力矩阵，而不是 `pyproject.toml` 里的版本号。

```mermaid
sequenceDiagram
    participant Agent as "agent/caller"
    participant Dist as "安装/分发层"
    participant Runtime as "rdc-tool 运行时"
    participant Catalog as "catalog payload"
    participant Dispatch as "dispatch_operation"

    Agent->>Dist: 选择安装目标
    Dist-->>Agent: 部署 Python runtime 与 native 组件
    Agent->>Runtime: 获取目录或已发布目录
    Runtime-->>Agent: Catalog payload + fingerprint
    Agent->>Agent: 校验 fingerprint 与期望一致
    Agent->>Dispatch: 仅发送 catalog 中出现过的 rd.* 名称
    Dispatch->>Dispatch: 执行参数校验、前置条件、路由
    Dispatch-->>Agent: canonical_success 或 canonical_error
```

此图为概念图，未直接映射具体文件，因此不提供图表来源。

**章节来源**
- [rdc_tool/runtime_discovery.py](file://rdc_tool/runtime/discovery.py)
- [rdc_tool/runtime/operations/core.py:148-166](file://rdc_tool/runtime/operations/core.py#L148-L166)
- [rdc_tool/runtime_catalog.py:31-63](file://rdc_tool/runtime_catalog.py#L31-L63)

## 运行时路由分发
调用入口 `dispatch_operation` 负责上下文、进度、错误规范化与生命周期管理；真正的位置无关路由发生在 `routing.route`。

```mermaid
flowchart TD
    Enter(["dispatch_operation(operation, args)"]) --> StartCtx["建立 ExecutionContext 与跟踪信息"]
    StartCtx --> NormalizeArgs["统一 context_id 与 trace_id"]
    NormalizeArgs --> Route["routing.route(operation, args)"]
    Route --> ValidateArgs["runtime_catalog.validate_operation_arguments"]
    ValidateArgs --> CheckPre{"前置条件是否满足？"}
    CheckPre -->|否| ReturnFail["返回 missing_prerequisite_* 错误"]
    CheckPre -->|是| Effects{"是否 effects 含 lifecycle？"}
    Effects -->|是| ModuleDispatch["调用 module.dispatch(action, args)"]
    Effects -->|否| ReplayGuard["进入 replay 健康守卫后调用 dispatch"]
    ModuleDispatch --> Envelope["标准化为 Success/Failure envelope"]
    ReplayGuard --> Envelope
    Envelope --> PostProcess["artifacts、预览同步、日志与完成记录"]
    PostProcess --> Return(["返回标准响应体"])
```

**图表来源**
- [rdc_tool/runtime/dispatch.py:29-124](file://rdc_tool/runtime/dispatch.py#L29-L124)
- [rdc_tool/runtime/routing.py:41-105](file://rdc_tool/runtime/routing.py#L41-L105)

### 路由关键规则
1. **名称必须存在**：不在 `OPERATION_INDEX` 中的操作会触发未找到错误。
2. **名称拆分为三部分**：`operation.split(".")` 取出 namespace 与 action。
3. **模块白名单**：只有 `buffer、capture、core、debug、diag、event、export、macro、mesh、perf、pipeline、remote、replay、resource、session、shader、texture、util、vfs` 能被动态定位。
4. **参数校验优先**：无效参数会被包装成 `validation_error`。
5. **前置条件校验**：不满足则返回带 `via_tools` 的可恢复错误。
6. **lifecycle 特殊通道**：声明了 `lifecycle` effect 的操作绕过普通 replay 健康守卫，以支持初始化、关闭等环境管理动作。

**章节来源**
- [rdc_tool/runtime/routing.py:24-105](file://rdc_tool/runtime/routing.py#L24-L105)
- [rdc_tool/runtime/dispatch.py:72-152](file://rdc_tool/runtime/dispatch.py#L72-L152)

## 操作声明字段在系统中的使用
### `name`
- 作为公开工具名；必须由 `rd.` 开头，并在 `spec/tool_catalog.json` 校验中被要求唯一。
- 路由时拆出 namespace 和 action；action 通常对应模块内的 `dispatch` 分支。

### `group`
- 用于 catalog 的 `groups` 摘要。
- 工具参考生成器将工具按 `group` 分组，并为每个分组统计数量。
- 查询工具时可按 group 过滤。

### `scope`
- 表明操作的作用域语义，如 `global`、`replay`。
- 主要用于人类理解和工具参考展示；运行时核心没有据此自动隔离资源。

### `effects`
- 声明副作用集合，例如生命周期、事件位置变化、artifact 写入等。
- 含 `lifecycle` 时会走特殊路由分支。
- 工具参考会显示 “scope + effects + evidence” 的组合。

### `input_schema`
- 在调度阶段被 `runtime_catalog.validate_operation_arguments` 完全执行。
- 支持对象类型、数组、字符串、整数、布尔、枚举、最小/最大长度、最小/最大值、required、additionalProperties=false、oneOf、not 等模式。
- 失败返回结构化 validation error，而不是直接交给业务模块。

### `prerequisites`
- 每个前置条件有 `requires`、可选 `when` 和 `via_tools`。
- 支持 `capture_file_id`、`session_id`、`remote_id`、`active_event_id` 和 `capability.remote`。
- `when: options.remote_id_present` 表示仅在传入 remote 相关选项时激活。
- 未满足时返回含推荐工具链的错误。

### `evidence_kind`
- 属于操作证据元数据；工具参考会一并显示。
- 可用于错误分类、取证或审计线索，不应把它当作访问控制开关。

### `path_inputs`
- 标记字符串参数是否代表文件系统访问及读写方向。
- 对于需要严格访问控制的宿主来说，这是一条比 `input_schema` 更具体的边界契约。

**章节来源**
- [rdc_tool/runtime_catalog.py:31-99](file://rdc_tool/runtime_catalog.py#L31-L99)
- [rdc_tool/runtime/routing.py:31-92](file://rdc_tool/runtime/routing.py#L31-L92)
- [scripts/generate_tool_reference.py:90-110](file://scripts/generate_tool_reference.py#L90-L110)
- [spec/validate_catalog.py:18-143](file://spec/validate_catalog.py#L18-L143)

## 分组索引与当前分类
当前 `spec/tool_catalog.json` 中的分组已经体现真实工具的组织方式。下面是提取出的分组索引（来源于 JSON 的 `groups` 字段）：

| 分组 | 当前工具数 | 典型职责 |
|---|---:|---|
| 3.1，核心与环境管理 | 13 | 版本、配置、能力、日志、工具查询 |
| 3.2，捕获文件与 Replay Session | 12 | 打开/关闭 rdc、创建与管理 replay session |
| 3.3，事件导航与 API 检查 | 9 | 活动事件、帧跳转、API 历史 |
| 3.4，管线状态查询 | 7 | pipeline object、draw call、状态检查 |
| 3.5，资源探查 | 6 | 资源身份、清单、历史记录 |
| 3.6，纹理数据访问与分析 | 8 | 像素、图像、mipmap、导出等 |
| 3.7，缓冲区与网格数据访问 | 6 | buffer 原始数据、结构化布局、pattern 搜索、mesh |
| 3.8，Shader 探查、反射与替换 | 13 | shader 诊断、DXIL 编辑、替换、反射 |
| 3.9，Shader Debugger 与像素/顶点级调试 | 11 | 着色器调试、断点、变量、渲染细节 |
| 3.10，性能计数器与测量 | 4 | performance counter、GPU/CPU 指标 |
| 3.11，导出、报告与可复现打包 | 6 | export、report、release packaging 相关 |
| 3.12，远程连接与自动化抓帧 | 12 | remote connect、target、capture 自动化 |
| 3.14，诊断工具 | 1 | 诊断性检测、启发式检查 |
| 3.15，专家级宏工作流 | 1 | macro workflow |
| 3.16，通用辅助工具 | 3 | 可选 utility 工具 |
| 3.17，上下文快照工具 | 12 | 上下文状态保存、恢复、观察 |
| 3.18，VFS 导航工具 | 4 | VFS tree、文件浏览、虚拟文件 |

这些分组不是硬编码路由；它们来自每个操作的 `group` 字段，并被 `runtime_catalog.catalog_payload()` 统计到 `groups` 摘要中。

注意：当前分组编号并不保证连续，例如缺失 3.13、3.16 之后的连续顺序也不作为兼容约束。添加新分组时应优先保持人可读，并确保所有相关工具归类清晰。

**章节来源**
- [spec/tool_catalog.json:1-24](file://spec/tool_catalog.json#L1-L24)
- [rdc_tool/runtime_catalog.py:46-50](file://rdc_tool/runtime_catalog.py#L46-L50)
- [scripts/generate_tool_reference.py:96-107](file://scripts/generate_tool_reference.py#L96-L107)

## 新增操作的实现路径
### 第一步：定义操作
在 `rdc_tool/operation_definitions.py` 中的 `OPERATIONS` 列表增加一个字典条目，确保：
- `name` 遵循 `rd.<namespace>.<action>`，且不与其他操作冲突。
- `namespace` 指向现有或新模块。
- `input_schema` 表达全部参数约束，包括 required、enum、minimum、maximum、array/items 和禁止组合。
- `prerequisites` 精确描述需要什么前置状态，并用 `via_tools` 给出建议工具。
- `scope`、`effects`、`evidence_kind` 准确描述行为边界。
- 如需访问文件，加入 `path_inputs`。

### 第二步：创建或扩展 operations 模块
- 若是已有 namespace，在 `rdc_tool/runtime/operations/<namespace>.py` 的 `dispatch(action, args)` 中添加分支。
- 如果是新 namespace，需要修改 `rdc_tool/runtime/routing.py` 的导入和白名单 `OPERATION_MODULES`，并把实现模块加入该映射。

### 第三步：实现核心调用
操作实现应该调用 `rdc_tool/core/*` 提供的服务，并通过 `envelope.success` 或 `envelope.failure` 返回结构化的结果，不要直接抛出未映射异常，也不要手动构造响应信封。

### 第四步：生成并验证 catalog 与文档
运行以下脚本或等效 CI 步骤：
- 生成目录：由目录消费者调用 `runtime_catalog.catalog_payload()` 或将结果写入 `spec/tool_catalog.json`。
- 生成文档：`python scripts/generate_tool_reference.py [--out <path>] [--check]`。

CI 的 release gate 会检查 `docs/tool-reference.md` 是否与定义一致。

### 第五步：更新规格与测试
- 在 `spec/tool_catalog.json` 中包含新条目。
- 在 `spec/validate_catalog.py` 的检查能通过。
- 补充单元测试或集成测试，覆盖正常路径、非法参数、前置条件不足、文件访问、远程/remote 条件分支。

```mermaid
flowchart TD
    A["编写 operation_definitions.py 条目"] --> B["在 operations/<namespace>.py 实现 dispatch"]
    B --> C["必要时更新 routing.py 白名单"]
    C --> D["运行 generate_tool_reference.py --check"]
    D --> E{"工具参考最新？"}
    E -->|否| FixGen["重新生成 docs/tool-reference.md"]
    E -->|是| F["更新 spec/tool_catalog.json"]
    F --> G["运行 spec/validate_catalog.py"]
    G --> H["补充 tests/*"]
    H --> I["提交前确保 CI 通过"]
```

**章节来源**
- [rdc_tool/operation_definitions.py:1-6](file://rdc_tool/operation_definitions.py#L1-L6)
- [rdc_tool/runtime/routing.py:17-38](file://rdc_tool/runtime/routing.py#L17-L38)
- [scripts/generate_tool_reference.py:112-139](file://scripts/generate_tool_reference.py#L112-L139)
- [spec/validate_catalog.py:112-153](file://spec/validate_catalog.py#L112-L153)

## 版本与能力发布
这里要区分三个常被混淆的概念：

| 概念 | 位置 | 含义 | 是否可以掩盖能力差异 |
|---|---|---|---|
| 包版本 | `pyproject.toml`、`distribution_metadata.py` | Python 发行包的版本元信息 | 不可以；包版本只标记发布物，不改变运行时能力合约 |
| catalog fingerprint | `spec/tool_catalog.json`、`runtime_catalog.payload.fingerprint` | 当前所有公开操作的稳定哈希 | 不建议；它是发布工件的一部分，应随能力一起升级 |
| capability | `rd.core.get_capabilities`、`capabilities` | 实际运行时是否支持 replay、remote、shader debug、preview 等 | 不可忽略；它随主机、进程、远端连接和会话变化 |

`distribution_metadata.py` 负责生成 Python 包的 dist-info 元数据，其中 `Version` 来自 `pyproject.toml`。这与 RDC-Tool 工具的公开操作能力不同。如果把 capability 差异隐藏到 package version 中，会导致下游无法依据能力做出正确决策，也违反 catalog 作为公开契约的职责。

推荐发布策略：
1. 每次公开操作发生破坏性变更时，升级 catalog 或 schema 版本，并重建指纹。
2. 将 catalog payload 写入 `spec/tool_catalog.json`，让发布流水线能比对指纹。
3. 通过 `rd.core.get_capabilities` 暴露运行时能力矩阵，让上游决定是否启用某工具。
4. 不要把 capability 判断写成“只要 package version ≥ X 就开放”，而是基于真实上下文探测。

**章节来源**
- [rdc_tool/runtime/operations/core.py:124-139](file://rdc_tool/runtime/operations/core.py#L124-L139)
- [scripts/distribution_metadata.py:7-45](file://scripts/distribution_metadata.py#L7-L45)
- [rdc_tool/runtime_catalog.py:42-50](file://rdc_tool/runtime_catalog.py#L42-L50)

## 架构总览图
下面从代码级关系展示关键类与模块之间的依赖：

```mermaid
classDiagram
    class OperationDefinitions {
        +list OPERATIONS
        +dict name : definition index
    }

    class RuntimeCatalog {
        +catalog_payload() dict
        +describe_operation(name) dict
        +validate_operation_arguments(name, arguments) void
    }

    class ToolCatalogJson {
        +string schema_version
        +string source_path
        +string fingerprint
        +int tool_count
        +dict groups
        +list tools
    }

    class ToolReferenceGenerator {
        +generate_tool_reference() string
    }

    class Dispatch {
        +async dispatch_operation(operation, args) dict
    }

    class Routing {
        +async route(operation, args) Outcome
    }

    class OperationModules {
        +buffer
        +capture
        +core
        +...其他命名空间
    }

    class CoreServices {
        <<core/* modules>>
    }

    OperationDefinitions --> RuntimeCatalog : "提供 OPERATIONS"
    RuntimeCatalog --> ToolCatalogJson : "生成快照与指纹"
    RuntimeCatalog --> ToolReferenceGenerator : "提供 catalog payload"
    Dispatch --> Routing : "分发"
    Routing --> OperationModules : "按命名空间查找"
    OperationModules --> CoreServices : "调用底层服务"
```

**图表来源**
- [rdc_tool/operation_definitions.py:1-6](file://rdc_tool/operation_definitions.py#L1-L6)
- [rdc_tool/runtime_catalog.py:16-63](file://rdc_tool/runtime_catalog.py#L16-L63)
- [scripts/generate_tool_reference.py:60-105](file://scripts/generate_tool_reference.py#L60-L105)
- [rdc_tool/runtime/dispatch.py:29-152](file://rdc_tool/runtime/dispatch.py#L29-L152)
- [rdc_tool/runtime/routing.py:17-105](file://rdc_tool/runtime/routing.py#L17-L105)

## 故障排查
### 无法识别某个 rd.* 工具名
可能原因：
- 名称未添加到 `OPERATIONS`。
- `spec/tool_catalog.json` 尚未重建或指纹不匹配。
- 调用方使用的是旧 catalog。

修复方法：
- 确认真源中是否存在该 `name`。
- 运行 catalog 与文档生成脚本。
- 校验 `spec/tool_catalog.json` 的工具名唯一性和命名空间。

**章节来源**
- [rdc_tool/runtime_catalog.py:16-21](file://rdc_tool/runtime_catalog.py#L16-L21)
- [spec/validate_catalog.py:123-143](file://spec/validate_catalog.py#L123-L143)

### 参数校验失败
表现为 `validation_error`，常见原因：
- 缺少 required 字段。
- 类型不符合 `input_schema`。
- 使用了 `additionalProperties=False` 下未知的参数。
- 同时触发了 `not` 或 `oneOf` 禁止组合。

修复方法：以 `input_schema` 为准重写客户端参数，并运行 `runtime_catalog.validate_operation_arguments` 对应的逻辑检查。

**章节来源**
- [rdc_tool/runtime_catalog.py:51-99](file://rdc_tool/runtime_catalog.py#L51-L99)
- [rdc_tool/runtime/routing.py:80-87](file://rdc_tool/runtime/routing.py#L80-L87)

### 缺少前置条件
表现为缺少 `session_id`、`capture_file_id`、`remote_id` 或 active event。应查看错误详情中的 `via_tools`，先调用推荐的初始化工具。

**章节来源**
- [rdc_tool/runtime/routing.py:31-76](file://rdc_tool/runtime/routing.py#L31-L76)

### 工具参考与定义不一致
`scripts/generate_tool_reference.py --check` 会拒绝过时文档。修复方式是重新生成，并确认没有手工改动生成的 `docs/tool-reference.md`。

**章节来源**
- [scripts/generate_tool_reference.py:118-139](file://scripts/generate_tool_reference.py#L118-L139)

### Catalog 校验失败
`spec/validate_catalog.py` 会检查：
- 工具总数与 `tool_count` 一致。
- 工具名唯一并以 `rd.` 开头。
- prerequisite 的 `requires` 必须是允许的集合。
- prerequisite 的 `when` 必须是允许的集合。
- `via_tools` 不得为空且不能自我引用。
- 可读文本不含疑似乱码。

**章节来源**
- [spec/validate_catalog.py:18-153](file://spec/validate_catalog.py#L18-L153)

## 结论
RDC-Tool 的操作目录与路由体系围绕一个简单但严格的契约展开：`operation_definitions.py` 是唯一权威，`runtime_catalog.py` 将其序列化为可传播的目录并附带指纹；`dispatch` 与 `routing` 负责在进入具体操作之前完成参数、前置条件和生命周期边界的安全校验；真正的业务逻辑下沉到 `operations/<namespace>.py` 并委托给 `core/*` 服务。

对于维护者，最重要的约束是：**任何新的公开行为都应首先作为操作定义出现，然后同步 catalog、文档和测试，而不是分散在 CLI、文档或包版本注释中**。这样可以保证 discovery、validation、routing、tool reference 和能力查询始终对齐。