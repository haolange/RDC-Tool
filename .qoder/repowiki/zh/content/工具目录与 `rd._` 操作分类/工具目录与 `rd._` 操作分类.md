# 工具目录与 `rd.*` 操作分类

<cite>
**本文引用的文件**   
- [rdc_tool/operation_definitions.py](file://rdc_tool/operation_definitions.py)
- [rdc_tool/operation_arguments.py](file://rdc_tool/operation_arguments.py)
- [rdc_tool/runtime_catalog.py](file://rdc_tool/runtime_catalog.py)
- [spec/tool_catalog.json](file://spec/tool_catalog.json)
- [spec/build_catalog.py](file://spec/build_catalog.py)
- [scripts/generate_tool_reference.py](file://scripts/generate_tool_reference.py)
- [docs/tools.md](file://docs/tools.md)
- [docs/tool-reference.md](file://docs/tool-reference.md)
- [rdc_tool/runtime/operations/export.py](file://rdc_tool/runtime/operations/export.py)
</cite>

## 目录
1. [简介](#简介)
2. [项目结构与职责边界](#项目结构与职责边界)
3. [`rd.*` 操作的唯一真源](#rd操作步骤的唯一真源)
4. [Catalog 构建流程](#catalog-构建流程)
5. [分组概览](#分组概览)
6. [代表性操作说明](#代表性操作说明)
7. [参数准备与可选参数的丢弃规则](#参数准备与可选参数的丢弃规则)
8. [用户阅读路径：`tools list`、`tools search`、`tools describe`](#用户阅读路径)
9. [维护者扩展指南](#维护者扩展指南)
10. [依赖关系与一致性校验](#依赖关系与一致性校验)
11. [故障排查](#故障排查)
12. [结论](#结论)

## 简介
RDC-Tool 的公开工具 API 是 `rd.*` 操作集合。这些操作并非零散实现，而是以结构化 JSON Schema 形式集中声明于单个模块中；运行时 catalog、文档和用户命令都从该定义派生出来。对于维护者，这个模型保证了“一个来源、多份产物”的一致性；对于普通用户，它提供了稳定、可检索的操作语义。

此外，内部操作在相互组合调用时还会经过一次公共的参数预处理阶段：调用方把 `{session_id, ...}` 这样的完整字典传给 `dispatch`，由预处理层剔除值为 `None` 的键，从而避免把未显式赋值的可选参数以 `null` 形式继续向下游传递。

## 项目结构与职责边界
RDC-Tool 围绕“操作定义 → 参数预处理 → catalog 产物 → 用户界面/文档”这条主线组织：

```mermaid
flowchart TD
    Ops["rdc_tool/operation_definitions.py<br/>OPERATIONS 列表"] --> Catalog["rdc_tool/runtime_catalog.py<br/>catalog_payload() + fingerprint"]
    Cat["runtime/catalog<br/>load / describe / validate"] --> Pre["operation_arguments.omit_none<br/>剔除 None 值"]
    Pre --> Impl["runtime/operations/*.py<br/>dispatch(action, args)"]
    Catalog --> Spec["spec/tool_catalog.json<br/>schema_version/source_path/fingerprint/groups/tools"]
    Catalog --> Docs["docs/tool-reference.md<br/>生成式分组表与参数摘要"]
    Ops --> Scripts["scripts/generate_tool_reference.py"]
    Spec --> Users["用户: tools list/search/describe"]
    Docs --> Users
```

**图表来源**
- [rdc_tool/operation_definitions.py](file://rdc_tool/operation_definitions.py)
- [rdc_tool/operation_arguments.py](file://rdc_tool/operation_arguments.py)
- [rdc_tool/runtime_catalog.py](file://rdc_tool/runtime_catalog.py)
- [spec/build_catalog.py](file://spec/build_catalog.py)
- [scripts/generate_tool_reference.py](file://scripts/generate_tool_reference.py)
- [docs/tool-reference.md](file://docs/tool-reference.md)
- [rdc_tool/runtime/operations/export.py](file://rdc_tool/runtime/operations/export.py)

本仓库中的关键边界是：
- `operation_definitions.py`：所有 `rd.*` 操作的定义真源。
- `operation_arguments.py`：内部操作组合场景下的参数预处理器，提供 `omit_none()`。
- `runtime_catalog.py`：加载 OPERATIONS、构造 payload、计算 SHA-256 fingerprint、验证参数 schema。
- `runtime/operations/*.py`：每个 namespace 暴露 `dispatch(action, args)`，负责把已处理好的 args 路由到底层能力。
- `spec/tool_catalog.json`：由 build 脚本生成的持久化 catalog。
- `scripts/generate_tool_reference.py`：从 catalog payload 生成可读参考文档。
- `docs/tool-reference.md` 与 `docs/tools.md`：面向用户的导航入口。

**章节来源**
- [rdc_tool/operation_definitions.py:1-10](file://rdc_tool/operation_definitions.py#L1-L10)
- [rdc_tool/operation_arguments.py:1-10](file://rdc_tool/operation_arguments.py#L1-L10)
- [rdc_tool/runtime_catalog.py:1-99](file://rdc_tool/runtime_catalog.py#L1-L99)
- [spec/build_catalog.py:1-25](file://spec/build_catalog.py#L1-L25)
- [docs/tools.md:1-38](file://docs/tools.md#L1-L38)

## `rd.*` 操作的唯一真源
每个 `rd.*` 操作在 `OPERATIONS` 列表中是一条完整的元数据对象。它同时表达以下契约维度：

| 字段 | 含义 | 示例领域 |
|---|---|---|
| `name` | 稳定操作标识符，格式为 `namespace.name` | `rd.buffer.get_data`、`rd.capture.open_file` |
| `group` | 人类可读的分类名称，用于目录与文档分组 | “3.2，捕获文件与 Replay Session (Capture & Replay)” |
| `description` | 一句话说明作用范围 | 读取 buffer 原始字节 |
| `parameter_raw` / `returns_raw` | 面向读者的输入输出说明文本 | JSON envelope 中 data/artifacts/error/meta 等结构 |
| `param_names` | 序列化参数顺序 | 用于 CLI 调用定位 |
| `prerequisites` | 前置资源与其创建方式 | 需要 `session_id`，经由 `rd.capture.open_replay` |
| `namespace` | 代码内部命名空间分区 | buffer/capture/event/mesh/shader/texure/session 等 |
| `input_schema` | JSON Schema，描述类型、必填项、枚举、上下界 | string/int/object/array/oneOf/not |
| `scope` | 操作作用域 | `global`、`replay` 等 |
| `effects` | 副作用集合 | lifecycle、replay_position、artifact_write 等 |
| `evidence_kind` | 产生的证据类别或 None | 多数分析型工具为 None |
| `path_inputs` | 外部文件访问路径及读写权限 | output_path 标记 write |
| `execution_budget` | 耗时控制预算规则 | no_progress_ms 区间、是否上报进度等 |

当前已发布 catalog 包含 129 个工具、18 个分组。操作数量的权威视图来源于运行时的 discovery 与生成的 catalog fingerprint，不应手工记忆。

**章节来源**
- [rdc_tool/operation_definitions.py:1-120](file://rdc_tool/operation_definitions.py#L1-L120)
- [spec/tool_catalog.json:1-50](file://spec/tool_catalog.json#L1-L50)

## Catalog 构建流程
`spec/tool_catalog.json` 并不是手工维护的真实接口；它是通过 `catalog_payload()` 把 `operation_definitions.py` 转成规范化 JSON，再写出到磁盘。

```mermaid
sequenceDiagram
    participant Def as "operation_definitions<br/>OPERATIONS"
    participant RC as "runtime_catalog<br/>catalog_payload()"
    participant BC as "build_catalog.py<br/>main()"
    participant File as "tool_catalog.json"

    Def->>RC: 提供 OPERATIONS
    RC->>RC: sort_keys=True, ensure_ascii=False 序列化
    RC->>RC: sha256(payload) -> fingerprint
    RC-->>BC: {schema_version, source_path,<br/>fingerprint, tool_count, groups, tools}
    BC->>File: 写入 spec/tool_catalog.json
    Note over BC,File: --check 时可比对并返回非零退出码
```

**图表来源**
- [rdc_tool/runtime_catalog.py:22-46](file://rdc_tool/runtime_catalog.py#L22-L46)
- [spec/build_catalog.py:15-25](file://spec/build_catalog.py#L15-L25)

关键点：
- `load_tool_catalog()` 返回拷贝后的 OPERATIONS。
- `catalog_payload()` 按固定键顺序序列化后计算 SHA-256，因此修改任意操作都可能改变 fingerprint。
- `groups` 使用 Counter 统计每个 group 出现的次数。
- `describe_operation(name)` 暴露基于 name 的查找能力。
- `validate_operation_arguments()` 把 `input_schema` 作为运行时校验约束：支持 oneOf、not、required、additionalProperties False、minimum/maximum、enum、数组 length 等逻辑。

**章节来源**
- [rdc_tool/runtime_catalog.py:10-46](file://rdc_tool/runtime_catalog.py#L10-L46)
- [rdc_tool/runtime_catalog.py:48-99](file://rdc_tool/runtime_catalog.py#L48-L99)
- [spec/build_catalog.py:1-25](file://spec/build_catalog.py#L1-L25)

## 分组概览
catalog 和生成的参考文档将 129 个 `rd.*` 操作划分成 18 个分组。编号前缀（例如 `3.2`）属于仓库内部的排序标签，不是公开的协议版本号；公开契约应以 `name`、`group` 文本和 schema 为准。

| 分组 | 含义 | 典型职责 |
|---|---|---|
| 3.1，核心与环境管理 | 工具发现、版本、配置、日志、健康检查、工具图 | `rd.core.*` |
| 3.2，捕获文件与 Replay Session | .rdc 打开/关闭、Replay session 生命周期、事件 active 切换 | `rd.capture.*`、`rd.event.*`、`rd.replay.*` |
| 3.3，事件导航与 API 检查 | 事件树、动作详情、调用栈、pass 列表、API 调用查询 | `rd.event.*` |
| 3.4，管线状态查询 | pipeline state、stage state、shader、绑定、顶点/索引缓冲 | `rd.pipeline.*` |
| 3.5，资源探查 | texture/buffer/mesh 等资源的 ID、使用量、内存估计、描述 | `rd.resource.*` |
| 3.6，纹理数据访问与分析 | 像素值、区域值、直方图、diff、overlay、stats | `rd.texture.*` |
| 3.7，缓冲区与网格数据访问 | buffer 原始数据、结构化解码、pattern 搜索、mesh post-transform | `rd.buffer.*`、`rd.mesh.*` |
| 3.8，Shader 探查、反射与替换 | shader 源码、反汇编、常量缓冲、替换、调试启动 | `rd.shader.*` |
| 3.9，Shader Debugger 与像素/顶点级调试 | 断点、单步、变量、表达式、回调执行 | `rd.debug.*` |
| 3.10，性能计数器与测量 | counter 枚举、采样、事件耗时、frame timing | `rd.perf.*` |
| 3.10，性能与高级分析 | 更广泛的高级性能工具与度量汇总 | `rd.perf.*` 下的其他条目 |
| 3.11，导出、报告与可复现打包 | screenshot、texture、buffer、mesh、shader bundle、cbuffer dump | `rd.export.*` |
| 3.12，远程连接与自动化抓帧 | remote connect/ping/disconnect、launch_app、trigger_capture、copy/delete/list | `rd.remote.*` |
| 3.14，诊断工具 | 启发式健康扫描 | `rd.diag.scan_common_issues` |
| 3.15，专家级宏工作流 | 复杂工作流编排辅助 | `rd.macro.find_state_change_point` |
| 3.16，通用辅助工具 | artifact 清理、图像 diff、artifact 列表 | `rd.util.*` |
| 3.17，上下文快照工具 | context create/get/update/close/list/clear，session observe/open_preview | `rd.session.*` |
| 3.18，VFS 导航工具 | vfs cat/ls/tree/resolve | `rd.vfs.*` |

注意：分组总数显示为 18，但其中两个分组名都以“3.10”开头，分别对应不同语义。参考文档也直接保留这些名称作为查询锚点。

**章节来源**
- [spec/tool_catalog.json:1-30](file://spec/tool_catalog.json#L1-L30)
- [docs/tool-reference.md:12-45](file://docs/tool-reference.md#L12-L45)

## 代表性操作说明
下列条目按主要领域组织，展示真实 operation name、所属 group、namespace 与输入输出语义。为避免重复复制完整 JSON Schema，具体参数约束请以 `tool-reference.md` 或直接查看 `operation_definitions.py` 对应条目。

### 3.1，核心与环境管理
| 操作名 | 组 | namespace | 职责范围 |
|---|---|---|---|
| `rd.core.get_capabilities` | 核心与环境管理 | core | 查询运行时能力，例如 preview window 可用性 |
| `rd.core.get_config` / `rd.core.set_config` | 核心与环境管理 | core | 读取或设置全局运行时配置 |
| `rd.core.get_logs` | 核心与环境管理 | core | 获取运行时日志 |
| `rd.core.get_version` | 核心与环境管理 | core | 返回 RDC-Tool 版本信息 |
| `rd.core.healthcheck` | 核心与环境管理 | core | 健康检查入口 |
| `rd.core.init` / `rd.core.shutdown` | 核心与环境管理 | core | 进程或服务初始化与关闭 |
| `rd.core.list_tools` | 核心与环境管理 | core | 列出可用工具 |
| `rd.core.set_log_level` | 核心与环境管理 | core | 调整日志级别 |
| `rd.core.get_runtime_metrics` / `rd.core.get_tool_graph` | 核心与环境管理 | core | 运行时指标与工具调用图 |

这些操作通常是上层 agent、daemon 或用户会话的生命周期基础，不直接解析 GPU 资源。

**章节来源**
- [spec/tool_catalog.json:577-1080](file://spec/tool_catalog.json#L577-L1080)

### 3.2，捕获文件与 Replay Session
| 操作名 | 作用 |
|---|---|
| `rd.capture.open_file` | 打开 .rdc 捕获文件，返回 capture_file_id |
| `rd.capture.close_file` | 关闭捕获文件句柄 |
| `rd.capture.open_replay` | 创建可回放 replay session；可选走 remote backend |
| `rd.capture.close_replay` | 释放 replay session |
| `rd.capture.get_info` | 获取捕获元数据 |
| `rd.replay.get_api_properties` / `rd.replay.get_driver_info` | 查询 API 属性与 driver 信息 |
| `rd.replay.get_frame_info` / `rd.replay.set_frame` | 查询帧信息与切换到目标帧 |

`open_replay` 会返回 session_id、capture_file_id、active_event_id、frame_count、api_properties、recovery_status 等信息，是后续绝大多数分析类工具的前置条件。

**章节来源**
- [spec/tool_catalog.json:338-576](file://spec/tool_catalog.json#L338-L576)

### 3.3，事件导航与 API 检查
| 操作名 | 作用 |
|---|---|
| `rd.event.get_action_tree` | 有界浏览渲染事件树与动作节点 |
| `rd.event.get_action_details` | 获取某个 action 的详细结构 |
| `rd.event.get_active` / `rd.event.set_active` | 读写当前 active event |
| `rd.event.get_parent_chain` | 获取父级事件链 |
| `rd.event.get_callstack` | 获取调用栈 |
| `rd.event.get_resource_usage` | 查看资源使用变化 |
| `rd.event.list_passes` | 列出 pass |
| `rd.event.search_actions` | 按条件搜索动作 |
| `rd.event.diff_pipeline_state` | 比较两次 pipeline 状态差异 |
| `rd.event.get_api_calls` | 查询底层 API 调用记录 |

这些操作聚焦“第几帧、哪个 drawcall/call、发生了什么”。

**章节来源**
- [spec/tool_catalog.json:1630-2289](file://spec/tool_catalog.json#L1630-L2289)

### 3.4，管线状态查询
| 操作名 | 作用 |
|---|---|
| `rd.pipeline.get_state` | 统一读取 pipeline state，可选择 summary/full 及 sections |
| `rd.pipeline.get_stage_state` | 读取特定 stage 的状态 |
| `rd.pipeline.get_shader` | 获取当前绑定的 shader |
| `rd.pipeline.get_vertex_buffers` / `rd.pipeline.get_index_buffer` | 读取顶点/索引缓冲绑定 |
| `rd.pipeline.get_constant_buffers` | 读取常量缓冲布局与信息 |
| `rd.pipeline.get_resource_bindings` | 查看资源绑定关系 |

**章节来源**
- [spec/tool_catalog.json:3384-3851](file://spec/tool_catalog.json#L3384-L3851)

### 3.5，资源探查
| 操作名 | 作用 |
|---|---|
| `rd.resource.list_all` | 发现 texture/buffer/mesh 等资源 |
| `rd.resource.get_details` | 查看某个资源详情 |
| `rd.resource.get_usage` | 查看资源使用统计 |
| `rd.resource.estimate_memory` | 估算显存或宿主侧内存占用 |
| `rd.resource.set_alias` | 设置资源别名 |
| `rd.resource.get_descriptors` | 查询 descriptor 相关信息 |

**章节来源**
- [spec/tool_catalog.json:4759-5051](file://spec/tool_catalog.json#L4759-L5051)

### 3.6，纹理数据访问与分析
| 操作名 | 作用 |
|---|---|
| `rd.texture.get_pixel_value` | 读取指定坐标像素值 |
| `rd.texture.get_region_values` | 读取矩形区域像素 |
| `rd.texture.get_pixel_history` | 查看像素历史 |
| `rd.texture.get_histogram` | 像素直方图 |
| `rd.texture.diff` | 对比两个纹理 |
| `rd.texture.compute_stats` | 纹理统计（读入内存，不写 disk） |
| `rd.texture.get_data` | 下载纹理数据 |
| `rd.texture.render_overlay` | 生成 overlay 可视化结果 |

**章节来源**
- [spec/tool_catalog.json:6815-7639](file://spec/tool_catalog.json#L6815-L7639)

### 3.7，缓冲区与网格数据访问
| 操作名 | 作用 |
|---|---|
| `rd.buffer.get_data` | 读取 buffer 原始字节，默认输出文件以避免 JSON 过大 |
| `rd.buffer.get_structured_data` | 按 stride/fields 布局解码结构化缓冲 |
| `rd.buffer.search_pattern` | 搜索 hex/base64 pattern |
| `rd.mesh.decode_index_data` | 解码索引缓冲 |
| `rd.mesh.get_drawcall_mesh_config` | 获取 drawcall 使用的 VB/IB/topology 等 |
| `rd.mesh.get_post_transform_data` | 获取 VS/GS post-transform 顶点数据 |

**章节来源**
- [spec/tool_catalog.json:1-50](file://spec/tool_catalog.json#L1-L50)

### 3.8，Shader 探查、反射与替换
| 操作名 | 作用 |
|---|---|
| `rd.shader.get_source` | 获取 shader 源码 |
| `rd.shader.get_disassembly` | 获取反汇编 |
| `rd.shader.get_reflection` | shader 反射信息 |
| `rd.shader.get_bindpoint_mapping` | 查看 bindpoint 映射 |
| `rd.shader.get_constant_block_layout` / `get_constant_buffer_contents` | 常量缓冲布局与内容 |
| `rd.shader.compile` | 编译 shader |
| `rd.shader.edit_and_replace` / `revert_replacement` | 编辑并替换 shader 或回滚 |
| `rd.shader.get_debug_state` / `get_messages` | 查看调试状态与消息 |
| `rd.shader.extract_binary` | 提取二进制 |
| `rd.shader.list_entry_points` / `list_replacements` | 列举 entry point 或已注册的替换 |
| `rd.shader.debug_start` | 启动 shader 调试 |

**章节来源**
- [spec/tool_catalog.json:5563-6814](file://spec/tool_catalog.json#L5563-L6814)

### 3.9，Shader Debugger 与像素/顶点级调试
| 操作名 | 作用 |
|---|---|
| `rd.debug.set_breakpoints` / `clear_breakpoints` | 设置或清除断点 |
| `rd.debug.step` / `continue` / `finish` / `run_to` | 步进、继续、执行到结束或位置 |
| `rd.debug.get_callstack` / `get_variables` / `evaluate_expression` | 调用栈、局部变量、表达式求值 |

**章节来源**
- [spec/tool_catalog.json:1080-1629](file://spec/tool_catalog.json#L1080-L1629)

### 3.10，性能计数器与测量 / 性能与高级分析
| 操作名 | 作用 |
|---|---|
| `rd.perf.enumerate_counters` | 列举性能计数器 |
| `rd.perf.describe_counter` | 查询计数器描述 |
| `rd.perf.sample_counters` | 采样性能计数器 |
| `rd.perf.get_event_durations` | 获取事件耗时 |
| `rd.perf.get_frame_timing` | 获取 frame timing |

这部分既是计数器工具，也是高级性能分析的入口。

**章节来源**
- [spec/tool_catalog.json:3143-3383](file://spec/tool_catalog.json#L3143-L3383)

### 3.11，导出、报告与可复现打包
| 操作名 | 作用 |
|---|---|
| `rd.export.screenshot` | 截图导出 |
| `rd.export.texture` | 导出纹理 |
| `rd.export.buffer` | 导出 buffer 数据 |
| `rd.export.mesh` | 导出 mesh |
| `rd.export.shader_bundle` | 导出 shader bundle |
| `rd.export.cbuffer_dump` | 导出常量缓冲 dump |

其中 `rd.export.screenshot` 内部会通过 `ommit_none()` 把 `render_overlay` 调用中的未赋值可选参数剔除，详见下一节。

**章节来源**
- [spec/tool_catalog.json:2290-2824](file://spec/tool_catalog.json#L2290-L2824)
- [rdc_tool/runtime/operations/export.py:10-150](file://rdc_tool/runtime/operations/export.py#L10-L150)

### 3.12，远程连接与自动化抓帧
| 操作名 | 作用 |
|---|---|
| `rd.remote.connect` / `ping` / `disconnect` | 连接远端 target、探测、断开 |
| `rd.remote.launch_app` / `trigger_capture` / `queue_capture` | 启动被测应用与触发抓取 |
| `rd.remote.copy_capture` / `delete_capture` / `list_captures` | 远端捕获文件管理 |
| `rd.remote.list_targets` / `inspect_installation` | 远端环境与安装检查 |
| `rd.remote.set_capture_options` | 设置录制选项 |

**章节来源**
- [spec/tool_catalog.json:3851-4563](file://spec/tool_catalog.json#L3851-L4563)

### 3.14，诊断工具
| 操作名 | 作用 |
|---|---|
| `rd.diag.scan_common_issues` | 扫描常见运行问题 |

**章节来源**
- [spec/tool_catalog.json:1630-1685](file://spec/tool_catalog.json#L1630-L1685)

### 3.15，专家级宏工作流
| 操作名 | 作用 |
|---|---|
| `rd.macro.find_state_change_point` | 帮助专家宏找到流水线状态变更点 |

**章节来源**
- [spec/tool_catalog.json:2825-2907](file://spec/tool_catalog.json#L2825-L2907)

### 3.16，通用辅助工具
| 操作名 | 作用 |
|---|---|
| `rd.util.cleanup_artifacts` | 清理临时 artifact |
| `rd.util.list_artifacts` | 列出 artifact |
| `rd.util.diff_images` | 图像差异比较 |

**章节来源**
- [spec/tool_catalog.json:7640-7851](file://spec/tool_catalog.json#L7640-L7851)

### 3.17，上下文快照工具
| 操作名 | 作用 |
|---|---|
| `rd.session.create_context` / `list_contexts` | 创建与管理上下文 |
| `rd.session.get_context` / `update_context` / `clear_context` | 读取、更新或清理上下文快照 |
| `rd.session.list_sessions` / `select_session` | 列出与选择 session |
| `rd.session.observe` | 观察 session 状态变化 |
| `rd.session.open_preview` / `close_preview` | 打开或关闭 preview 窗口 |
| `rd.session.resume` | 恢复会话状态相关操作 |

这是 Agent 与上层工具常用的高层交互面。

**章节来源**
- [spec/tool_catalog.json:5052-5562](file://spec/tool_catalog.json#L5052-L5562)

### 3.18，VFS 导航工具
| 操作名 | 作用 |
|---|---|
| `rd.vfs.ls` | 列出 VFS 目录 |
| `rd.vfs.cat` | 读取节点内容 |
| `rd.vfs.tree` | 生成 VFS 树摘要 |
| `rd.vfs.resolve` | 解析虚拟路径 |

`docs/tools.md` 强调，不要无界展开 `/resources`、`/textures`、`/buffers` 等宽目录，应优先使用定向 canonical 工具。

**章节来源**
- [spec/tool_catalog.json:7852-8000](file://spec/tool_catalog.json#L7852-L8000)
- [docs/tools.md:14-32](file://docs/tools.md#L14-L32)

## 参数准备与可选参数的丢弃规则
除 `rd.*` 的对外 schema 之外，内部操作之间还有第二层约定：**调用方不需要自行判断某可选参数是否需要传 `None`**。这一职责被收拢进 `rdc_tool/operation_arguments.omit_none()`，它对内部跨 namespace 的组合调用生效。

### 规则
- **输入形参**：`omit_none(args: dict[str, Any]) -> dict[str, Any]`。
- **剔除策略**：遍历 `args.items()`，仅保留值不为 Python `None` 的键。
- **保 true/false 不变**：`False`、`0`、空字符串等 falsy 值会被保留，因为 `value is not None` 只对 `None` 返回假。这意味着显式传入 `false` 不会被吞掉，而“完全没赋值因而为 None”的键会被移除。
- **返回新字典**：不会就地修改传入的 `args`。

### 为什么这样设计
很多 `rd.<namespace>.<op>` 的 `input_schema` 都会把若干辅助字段标为 optional（不写 required），但底层的实际接收函数未必能正确处理 `null`。如果调用方始终透传整个 args 字典，就可能在“既想调用，又确实没有填该可选参数”时，把 `null` 送到期望只接收空值或根本不存在的键的位置。`omit_none()` 让调用方可以安全地传一个包含全部候选字段的 dict，而未赋值者会自动消失。

当前在仓库中的落地方式是 `rd.export` 内部转发：`rd.export.screenshot` 组装好包含 `session_id`、`texture_id`、`event_id`、`overlay`、`output_path`、`file_format`、`include_alpha` 等的字典后，先用 `omit_none()` 过滤，再把干净的结果交给 `texture_ops.dispatch("render_overlay", ...)`。这代表该行为是**跨 namespace 组合调用的公共预处理惯例**，而不是 `rd.export` 私有特性。

### 对用户和维护者的影响

| 场景 | 行为 |
|---|---|
| 调用方未提供某个 schema 中 optional 的字段 | 调用层不产生该键，底層调用自然不感知 |
| 调用方显式传入 `false` / `0` / `""` | 键仍然保留，底层必须能够处理这些 truthy 以外的值 |
| 调用方显式传入 `null` / Python `None` | 键会被剔除，等价于“省略该参数” |
| `input_schema` 声明为 optional，但底层接收函数并未兼容 `null` | 使用 `omit_none()` 可以避免把 `null` 传递下去，这是推荐做法 |
| 底层函数自身做了防御性检查（如 `if size is None:`） | 即使没有 `omit_none()`，也能接受缺失或 `null`，两者互为冗余保护 |

### 在各命名空间的实践要点

- **buffer**：`dispatch` 自身对 `size`、`pattern_value` 等字段做了 `is None` 分支检查，因此可选字段缺失或为空都能向下兼容；新增操作若复用相同模式，可在缺少合适默认值时改用 `omit_none()` 确保键不存在。
- **event**：`dispatch` 接收的是完整 args 字典；若未来要组合转发，应明确哪些 key 允许遗漏并使用 `omit_none()`。
- **export**：当前已经使用 `omit_none()` 把 `render_overlay` 的转发参数做清理，是规范示例。
- **macro**：专家级宏通常由上游拼装大量可选关键字参数，应沿用同一约定。
- **pipeline / resource / shader / util**：它们各自 expose 独立的 `dispatch(action, args)`，在互相调用时可同样采用 `operation_arguments.omit_none()`，使 schema 中的 optional 语义与底层实现保持一致。

### 补充说明
不要把“省略可选参数”等同于“底层必然使用默认值”。`omit_none()` 只是移除 key；真正决定默认值的仍然是下游调度函数本身的默认参数或内部分支。因此维护者在为新操作添加新的可选字段时，必须在 `operation_definitions.py` 的 schema 和底层 `dispatch` 里同步给出一致的处理逻辑。

**章节来源**
- [rdc_tool/operation_arguments.py:1-10](file://rdc_tool/operation_arguments.py#L1-L10)
- [rdc_tool/runtime/operations/export.py:145-155](file://rdc_tool/runtime/operations/export.py#L145-L155)

## 用户阅读路径
普通用户不必直接从 Python 源码开始了解工具，推荐路径如下：

1. **发现工具**：`rdc-tool tools list`
   - 可配合 `--json`、`--full`、`--namespace` 缩小范围。
2. **搜索工具**：`rdc-tool tools search <query>`
   - 匹配名称、分组、描述与参数文本。
3. **查看单个工具**：`rdc-tool tools describe rd.<namespace>.<op> --json`
   - 查看该工具的完整 schema、effects、evidence、prerequisites。
4. **调用工具**：`rdc-tool call rd.<namespace>.<op> [--args-json|--args-file] --format json`
5. **阅读参考文档**：`docs/tool-reference.md`
   - 该文件由 `scripts/generate_tool_reference.py` 自动刷新，不应手工编辑。
6. **探索运行时**：结合 `rdc-tool vfs ls/cat/tree` 理解当前 session 的结构。

`docs/tools.md` 还指出，CLI 是公开传输协议，真正稳定的数据协议是 JSON；TSV 只是列表和导航输出的表格投影。

**章节来源**
- [docs/tools.md:1-38](file://docs/tools.md#L1-L38)
- [scripts/generate_tool_reference.py:17-139](file://scripts/generate_tool_reference.py#L17-L139)

## 维护者扩展指南

### 添加新 `rd.*` 操作
推荐步骤：
1. 在 `rdc_tool/operation_definitions.py` 的 OPERATIONS 列表中添加新的 dict。
2. 给出稳定、唯一的 `name`（建议使用已有 namespace 或新增合理 namespace）。
3. 填写人类可读的 `group` 和 `description`。
4. 用 JSON Schema 写明 `input_schema`：至少包括 required、properties、type、description；必要时加 enum、minimum、maximum、oneOf、not 与 additionalProperties false。
5. 明确 `scope`：全局生命周期还是 replay 范围内操作。
6. 填写 `effects`：例如 lifecycle、replay_position、artifact_write。
7. 填写 `evidence_kind`：若无特殊证据类别，可为 None。
8. 如有外部文件输入输出，使用 `path_inputs` 标明 name 与 access。
9. 如可能长时间无进度，定义 `execution_budget`，让上游知道如何保护 UI 与调用者。
10. 生成 catalog：`python scripts/build_catalog.py`。
11. 生成参考文档：`python scripts/generate_tool_reference.py`。
12. 如启用了文档检查，运行 `python scripts/generate_tool_reference.py --check`。
13. 运行 `python spec/build_catalog.py --check` 确认指纹与 commit 目录一致。

注意：
- 不要在用户可见的 schema 中使用未来规划术语；catalog 已是正式工件。
- 如果新操作引入新的 execution budget 策略，应在定义处引用 `execution_budget` 并提供合理上限，避免阻塞长任务。
- 如果新操作在内部转发到其他 `rd.*` 子操作，请使用 `omit_none()` 处理可选字段，避免把未赋值的 `None` 透传到下游。

### 添加新分组
1. 为该操作分配一个新的 `group` 字符串。
2. 建议保持“主区号+细分名称”的人类可读命名风格。
3. 重新生成 catalog 与 doc，使 `groups` 字典与 `tool-reference.md` 分组表同步。
4. 若该分组是全新主题，考虑是否复用现有 namespace 还是新增 namespace；命名与业务边界应保持一致。

### 更新 Catalog 与 Fingerprint
- `catalog_payload()` 每次都会对工具列表进行稳定序列化并计算 SHA-256。
- `tool_catalog.json` 中的 `fingerprint` 一旦与运行时 payload 不一致，就表示定义和归档不同步。
- 建议在 CI 中加入 `spec/build_catalog.py --check`，阻止未刷新的 catalog。

**章节来源**
- [rdc_tool/runtime_catalog.py:22-46](file://rdc_tool/runtime_catalog.py#L22-L46)
- [spec/build_catalog.py:15-25](file://spec/build_catalog.py#L15-L25)
- [scripts/generate_tool_reference.py:101-139](file://scripts/generate_tool_reference.py#L101-L139)

## 依赖关系与一致性校验
```mermaid
graph TB
    OP["operational_definitions.py<br/>OPERATIONS"]
    OA["operation_arguments.py<br/>omit_none()"]
    RC["runtime_catalog.py<br/>describe_operation / validate_operation_arguments"]
    SP["spec/tool_catalog.json<br/>fingerprint + groups + tools"]
    DOC["tool-reference.md<br/>分组表格"]

    OP --> RC
    OP --> OA
    RC --> SP
    RC --> DOC
    SP --> DOC
    OA --> OPS["runtime/operations/*.py<br/>内部组合转发"]
```

- `OPERATIONS` 不允许重复 name：`_index()` 会抛出 `RuntimeError("Duplicate public operation definition")`。
- 运行时使用 `OPERATION_INDEX` 快速查找操作定义，并在此校验传入 arguments。
- `validate_operation_arguments()` 会把错误位置形如 `<name>.property[index].field` 传给调用方，有利于精确排查 schema。
- catalog 的 `groups` 计数和 `tool_count` 反映的是当前 OPERATIONS 的实际数量与分组分布。
- 内部 `dispatch` 之间的调用链通过 `operation_arguments.omit_none()` 保证可选字段不会以 `null` 泄露到下游。

**章节来源**
- [rdc_tool/runtime_catalog.py:17-25](file://rdc_tool/runtime_catalog.py#L17-L25)
- [rdc_tool/runtime_catalog.py:48-99](file://rdc_tool/runtime_catalog.py#L48-L99)
- [rdc_tool/operation_arguments.py:1-10](file://rdc_tool/operation_arguments.py#L1-L10)

## 故障排查

### `Unknown operation: <name>`
可能原因：
- operation name 写错或缺少 `rd.` 前缀。
- 新操作还没有添加到 `operation_definitions.py`。
- catalog 与源代码不一致。

处理建议：
- 先用 `rdc-tool tools list` 或 `rdc-tool tools describe` 验证 name。
- 确保已经执行 catalog 和文档构建。

**章节来源**
- [rdc_tool/runtime_catalog.py:40-46](file://rdc_tool/runtime_catalog.py#L40-L46)

### `missing parameters` / `unknown parameters`
可能原因：
- 缺少 input_schema 中标记为 required 的参数。
- 传入了 additionalProperties 为 false 时不允许的字段。
- JSON Schema 中的嵌套对象缺失子字段。

处理建议：
- 查看 `tools describe rd.<op>` 的 input_schema。
- 将复杂参数写到 JSON 文件并通过 `--args-file` 传递。

**章节来源**
- [rdc_tool/runtime_catalog.py:48-99](file://rdc_tool/runtime_catalog.py#L48-L99)
- [docs/tools.md:31-38](file://docs/tools.md#L31-L38)

### `oneOf` 或 `not` 验证失败
某些操作的 `state` 与 `event_id` 组合必须恰好满足一种允许模式。例如 buffer 读取中不允许同时选择 capture_initial 与 event_id。

**章节来源**
- [rdc_tool/operation_definitions.py:14-73](file://rdc_tool/operation_definitions.py#L14-L73)

### 内部调用把未赋值的可选参数传成了 `null`
现象：外部 schema 允许 optional，但底层函数不接受 `null`，导致无效字段报错或静默退化为非预期默认值。

排查方向：
- 确认转发层是否在 `omit_none()` 之后才调用底层 `dispatch`。
- 区分“未传”（Python `None`）与“显式传 false”，前者会被剔除，后者保留。
- 如果下游需要真正的默认值，请在转发函数的参数默认值或内部分支上显式处理，不要把“留空”等同于“使用默认值”。

**章节来源**
- [rdc_tool/operation_arguments.py:8-10](file://rdc_tool/operation_arguments.py#L8-L10)
- [rdc_tool/runtime/operations/export.py:145-155](file://rdc_tool/runtime/operations/export.py#L145-L155)

### catalog fingerprint 不匹配
可能原因：
- 更新了 `OPERATIONS` 但没有重新生成 `spec/tool_catalog.json`。
- 手动改过 `spec/tool_catalog.json`，而不是通过 `build_catalog.py`。
- 序列化顺序或编码差异导致指纹变化。

处理建议：
- 删除手工更改，改为运行 `python spec/build_catalog.py`。
- 使用 `python spec/build_catalog.py --check` 验证。

**章节来源**
- [rdc_tool/runtime_catalog.py:22-46](file://rdc_tool/runtime_catalog.py#L22-L46)
- [spec/build_catalog.py:15-25](file://spec/build_catalog.py#L15-L25)

### 参考文档过时
可能原因：
- 只更新了代码或 catalog，没有运行文档生成器。
- 使用了 `--check` 模式下存在差异但未刷新。

处理建议：
- 运行 `python scripts/generate_tool_reference.py`。
- 使用 `--check` 确认生成内容与仓库一致。

**章节来源**
- [scripts/generate_tool_reference.py:101-139](file://scripts/generate_tool_reference.py#L101-L139)

## 结论
RDC-Tool 的工具体系以 `rdc_tool/operation_definitions.py` 为唯一真源，通过 `runtime_catalog.py` 生成带 fingerprint 的 stable catalog，再由 `spec/tool_catalog.json` 与 `docs/tool-reference.md` 向用户开放。18 个分组覆盖从环境管理、捕获回放、事件导航、pipeline/resource/shader 探查到像素级调试、性能测量、远程 target、context snapshot、VFS 和导出工作流。

在公开契约之上，内部操作组合通过 `operation_arguments.omit_none()` 形成统一的可选参数预处理约定：`None` 被视为“未赋值”并从参与调用的参数字典中被剔除，而显式的 `false`、`0`、空串等 falsy 值被原样保留。这样既能调用“需要可选参数但不显式赋值”的操作，也不会把显式 `false` 误当作空值丢弃。`rd.export.screenshot` 是当前规范的实现样例，其他 namespace 在向子操作转发时应遵循相同的做法。

对维护者而言，新增或修改 `rd.*` 操作的核心原则是：**修改定义、重建 catalog、刷新文档、保持 fingerprint 与 schema 一致；内部转发一律使用 `omit_none()` 处理可选参数**。对用户而言，应先通过 `tools list`、`tools search`、`tools describe` 和生成的 `tool-reference.md` 理解操作契约，再用 `rdc-tool call` 稳定地调用它们。