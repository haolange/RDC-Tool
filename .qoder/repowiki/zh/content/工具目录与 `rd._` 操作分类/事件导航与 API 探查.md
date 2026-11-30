# 事件导航与 API 探查

<cite>
**本文引用的文件**  
- [spec/tool_catalog.json](file://spec/tool_catalog.json)
- [docs/tool-reference.md](file://docs/tool-reference.md)
- [rdc_tool/operation_definitions.py](file://rdc_tool/operation_definitions.py)
- [rdc_tool/core/renderdoc_status.py](file://rdc_tool/core/renderdoc_status.py)
- [tests/test_server_event_pipeline_resource.py](file://tests/test_server_event_pipeline_resource.py)
</cite>

## 目录

1. [引言](#引言)
2. [工具范围与能力边界](#工具范围与能力边界)
3. [事件、帧与 active 状态](#事件帧与-active-状态)
4. [事件列表与查询](#事件列表与查询)
5. [action tree 结构](#action-tree-结构)
6. [API 调用层级访问](#api-调用层级访问)
7. [事件属性、child action 和绑定分析](#事件属性-child-action-和绑定分析)
8. [典型工作流](#典型工作流)
9. [输入输出领域含义](#输入输出领域含义)
10. [scope、effects 和错误分类](#scope-effects-和错误分类)
11. [常见问题与排错](#常见问题与排错)
12. [结论](#结论)

## 引言

本参考说明面向“事件导航与 API 探查”相关能力，重点关注以下内容：

- `event` 列表及按条件查询。
- `set_active_frame` / `set_frame` 与 `set_active` 的作用域、前后关系和上下文失效规则。
- `action_tree` 的用途及其如何辅助定位绘制、提交、marker 等关键调用。
- 通过 child action、call depth 和 `api_call` 层级数据访问资源绑定。
- `open replay → set_active_frame → set_event → 读取属性 → 遍历 child action → 定位 resource/shader/buffer 绑定` 的典型工作流。

需要明确：**这些能力依赖 RenderDoc 的回放 API**。工具只是把回放模型暴露为统一的 API；实际的事件树、动作分组、可获取字段和错误行为由渲染驱动及对应 `.rdc` 捕获数据决定。不同平台（DirectX、Vulkan、Metal 等）、不同 GPU 驱动、不同应用版本可能产生不同的事件图。不能假设所有捕获文件都完全一样。

**本节来源**  
- [docs/tool-reference.md:1-61](file://docs/tool-reference.md#L1-L61)

## 工具范围与能力边界

在生成的工具目录中，“事件导航与 API 检查”是一组与回放事件、action 和底层 API 调用相关的工具。其核心工具包括：

| 工具 | 主要责任 |
| --- | --- |
| `rd.event.get_action_details` | 读取单个 event 的动作摘要，例如 Drawcall 参数、marker 范围和输出目标等。 |
| `rd.event.get_action_tree` | 读取当前帧或指定节点范围内的 action 树。 |
| `rd.event.get_api_calls` | 读取某个 event 关联的 captured API call 数据，并按 chunk、offset 和 object_path 分页。 |
| `rd.event.search_actions` | 使用 name_regex、name_contains、flags_include、flags_exclude、event_id_min/event_id_max 筛选事件。 |
| `rd.capture.open_file` | 打开 `.rdc` 捕获文件，返回 capture_file_id。 |
| `rd.capture.open_replay` | 基于 capture_file_id 创建 replay session，并提供 frame_count、active_event_id、api_properties。 |
| `rd.replay.set_frame` | 切换当前帧；帧切换后会把 active event 重置到该帧起始。 |
| `rd.event.set_active` | 将当前 active event 设置为指定 event_id。 |
| `rd.event.get_active` | 读取当前 active event_id。 |

```mermaid
flowchart TD
    A["打开 .rdc 捕获文件"] --> B["创建 Replay Session"]
    B --> C["获取帧统计或目标帧索引"]
    C --> D{"是否需要固定帧？"}
    D -->|是| E["设置 active frame"]
    D -->|否| F["直接在当前 active event 上操作"]
    E --> G["设置 active event"]
    F --> H["读取 event 信息或 action 树"]
    G --> H
    H --> I["定位 drawcall / marker"]
    I --> J["遍历 child action 或 api_call 层次"]
    J --> K["提取 resource / shader / buffer 绑定"]
```

上述流程中的关键约束来自 catalog 的前置条件、scope 和 effects 描述：capture/open_replay 提供 session_id；事件类与帧类工具作用域多为 `replay`，部分会临时改变回放位置；只有真正拥有 live handle 的工具才要求 `rd.capture.open_replay`。

**本节来源**  
- [spec/tool_catalog.json:1753-1806](file://spec/tool_catalog.json#L1753-L1806)
- [spec/tool_catalog.json:1803-1919](file://spec/tool_catalog.json#L1803-L1919)
- [spec/tool_catalog.json:1921-2267](file://spec/tool_catalog.json#L1921-L2267)
- [spec/tool_catalog.json:4656-4686](file://spec/tool_catalog.json#L4656-L4686)
- [specs/tool_catalog.json:8122-8241](file://spec/tool_catalog.json#L8122-L8241)

## 事件、帧与 active 状态

### active event 是什么

`active event` 是回放模型中的当前焦点事件。它并不是任意“渲染帧”，而是回放序列中的一个事件；frame、drawcall、marker、present 等都可能以 event 形式出现在回放序列中。

- `rd.event.get_active` 返回当前 `active_event_id`。
- `rd.event.set_active` 接收 `session_id` 和 `event_id`；成功后 runtime 与 context snapshot 必须同步到同一个已解析 event。
- `rd.capture.open_replay` 的返回值包含 `active_event_id`，表示刚打开回放时的初始 active event。

因此，open replay 之后不一定处于你关注的绘制调用；通常需要显式切换 frame 并设置具体 event，再读取 API 层细节。

### set_active_frame 与 set_active 的关系

catalog 提供的 API 名称是 `rd.replay.set_frame`，而不是字面意义上的 `set_active_frame`。它的职责是切换当前回放帧，并将 active event 重置为该帧的起始 event。

典型时序如下：

```mermaid
sequenceDiagram
    participant 客户端 as "客户端"
    participant 会话 as "Replay Session"
    participant 事件 as "Active Event"

    客户端->>会话: "rd.capture.open_replay"
    会话-->>客户端: "active_event_id 和 frame_count"

    客户端->>会话: "rd.replay.set_frame(frame_index)"
    会话->>事件: "重置为帧起始 event"
    会话-->>客户端: "新的 active_event_id"

    客户端->>会话: "rd.event.set_active(event_id)"
    会话-->>客户端: "确认后的 active_event_id"
```

这里的关键语义是：

1. `set_frame(frame_index)` 影响的是**帧上下文**：选择要分析的帧，并把 active event 移动到该帧开头附近。
2. `set_active(event_id)` 影响的是**事件上下文**：精确选择一个 event，即使它不在 frame 起点。
3. 如果先 `set_frame` 再 `set_active`，最终 active event 由最后一步 `set_active(event_id)` 决定。
4. 若后续再次 `set_frame`，之前设置的 active event 可能被覆盖回新帧的初始位置；不应假定上一个具体 event_id 仍然有效。

### frame 切换后哪些上下文会失效

根据 catalog 对 `rd.replay.set_frame` 的描述，它“会重置 active event 到该帧起始”。由此可得以下失效规则：

| 项目 | 是否受帧切换影响 |
| --- | --- |
| 当前 active event | 是，通常被重置为帧起始 event |
| 之前选择的特定 `event_id` | 否会被直接销毁，但作为数值 ID 仍然存在；若该 event 属于另一帧，则应重新确认其有效性 |
| session_id | 否，除非关闭 replay |
| 当前 frame_index | 是，被切换到新帧 |
| 上次读取的 action_tree、attribute、descriptor 数据 | 否；它们是本次操作的结果对象，但仍需确保对应的 event_id/film/session 仍可用 |
| 某些需要“当前 event 上下文”的内部视图 | 可能失效，因为内部快照和回放位置可能随 active event 变化 |
| 其他工具缓存的数据 | 应由调用方维护生命周期，不应盲目复用 |

注意：tool catalog 只承诺“重置 active event 到该帧起始”；不要据此推断它会清空所有外部进程状态、本地文件或其他独立快照。如果需要强一致性，建议在帧切换后重新读取必要的元数据。

**本节来源**  
- [docs/tool-reference.md:62-120](file://docs/tool-reference.md#L62-L120)
- [spec/tool_catalog.json:1921-1951](file://spec/tool_catalog.json#L1921-L1951)
- [spec/tool_catalog.json:2237-2267](file://spec/tool_catalog.json#L2237-L2267)
- [spec/tool_catalog.json:4656-4686](file://spec/tool_catalog.json#L4656-L4686)

## 事件列表与查询

事件不是单纯的一个线性数组；它们组织为回放框架的可视化结构。工具通过两类方式处理事件集合：

| 能力 | 说明 |
| --- | --- |
| `rd.event.search_actions` | 搜索一组 actions，支持名称正则、名称包含、RenderDoc ActionFlags 过滤以及 event_id_min/event_id_max。 |
| `rd.event.get_action_tree` | 获取 action 树的根节点，并可按 max_depth、offset、limit、max_nodes、event_id、include_markers、include_drawcalls 控制结果。 |
| `rd.event.get_action_details` | 读取单个 event 的动作详细信息摘要。 |
| `rd.replay.get_frame_info` | 获取某帧的统计信息，如 drawcall 数量、marker 数量和耗时等，用于定位可疑帧。 |
| `rd.replay.set_frame` | 切换到目标帧并重置 active event。 |

```mermaid
flowchart TD
    A["get_frame_info"] --> B{"找到问题帧"}
    B -->|是| C["set_frame(目标帧索引)"]
    B -->|否| D["扩大搜索范围"]
    C --> E["search_actions(name_regex / flags / range)"]
    E --> F{"找到目标类型"}
    F -->|是| G["get_action_tree(offset, limit)"]
    F -->|否| E
    G --> H["get_action_details(event_id)"]
```

#### query 和 filter

`search_actions` 接受 `query` 对象，包含：

- `name_regex`
- `name_contains`
- `flags_include`
- `flags_exclude`
- `event_id_min`
- `event_id_max`

`flags_include` 和 `flags_exclude` 对应 RenderDoc ActionFlags 的成员名，例如 Drawcall、Dispatch、Present。**注意**：这些是 API action 标志名，不是结果字段 `is_draw`。过滤器会先按名称或标记筛选，再应用 `max_results`。

`get_action_tree` 的 `filter.name_contains` 是针对 action 名称不区分大小写子串匹配，而不是对整个事件图的通用 search_actions 过滤。两者适用层级不同：前者更偏向 action 标签，后者更适合精确查找 Draw / Present 等类别。

**本节来源**  
- [docs/tool-reference.md:62-120](file://docs/tool-reference.md#L62-L120)
- [spec/tool_catalog.json:2207-2235](file://spec/tool_catalog.json#L2207-L2235)
- [spec/tool_catalog.json:1803-1919](file://spec/tool_catalog.json#L1803-L1919)
- [spec/tool_catalog.json:1753-1801](file://spec/tool_catalog.json#L1753-L1801)
- [spec/tool_catalog.json:4656-4686](file://spec/tool_catalog.json#L4656-L4686)

## action tree 结构

`rd.event.get_action_tree` 返回一个以 `root` 和 `pagination` 为主体的结构。它是分析渲染管线高层结构的入口，而不是直接等价于每一帧的所有原生 API 调用表。

### 基本组成

| 字段 | 含义 |
| --- | --- |
| `root` | action 树的顶层节点，代表当前帧或指定事件范围的入口。 |
| `pagination` | 分页信息，用于根节点偏移、深度限制和节点总数预算导致的截断。 |
| `children` | 节点的子 action，用于表示函数包装、marker、dispatch、draw、submit 等层次关系。 |
| `kind` | action 的类型标识，例如普通 API 调用、marker、drawcall、compute dispatch 等。 |
| `name` | action 的名称，便于搜索和定位上层逻辑。 |
| `event_id` | 与该 action 节点绑定的 event。 |
| `depth` | 节点在 action tree 中的递归深度，便于判断调用层级。 |
| `flags` | RenderDoc ActionFlags，指示该 action 是 drawcall、marker、present 等。 |

### 如何辅助定位绘制或提交

action tree 适合分层定位：

1. 通过 `flags` 快速识别 draw/dispatch/present/marker。
2. 通过 `name` 或自定义 filter 识别应用层函数。
3. 通过 `depth` 从应用代码向下进入 GPU 执行阶段。
4. 对于 drawcall 节点，进一步使用 `get_action_details` 或直接 `get_api_calls` 下钻到底层参数。
5. 通过 children 遍历 shader binding、buffer binding、descriptor、primitive topology 等信息。

```mermaid
graph TB
    Root["根 action"] --> M1["Marker"]
    Root --> App["应用封装函数"]
    App --> Draw["Draw / Dispatch"]
    Draw --> ChildA["子 action 一"]
    Draw --> ChildB["子 action 二"]
    Root --> MarkerEnd["结束标记"]
```

需要注意：

- `event_id` 仅用于选择该节点及其子树，不会把相邻事件一并加入结果。
- 根节点分页、最大深度、节点预算可能导致截断。
- 如果希望获取两个 event_id 之间的事件列表，应使用 `search_actions` 的 `event_id_min` 和 `event_id_max`，而不是期望 action_tree 返回跨区间所有相邻事件。

**本节来源**  
- [spec/tool_catalog.json:1803-1919](file://spec/tool_catalog.json#L1803-L1919)

## API 调用层级访问

### get_api_calls 的定位

`rd.event.get_api_calls` 提供的是“与某个 action 或显式 chunk_indices 关联的 captured calls”。它不是单纯返回一个扁平字符串，而是结构化地表达一次 API 调用的层次：

- 顶层 entry node 通常对应一个 API 函数调用。
- 参数、对象引用、字符串、数组、字典可以表现为不同子节点。
- 每次调用都会带有 `object_path`，以便回溯节点所在的位置。
- 大对象、长字符和深层结构通过 offset、limit、child_offset、value_offset、next_child_offset、next_value_offset 分片访问。

```mermaid
flowchart TD
    A["event_id"] --> B["api_call entry node"]
    B --> C["参数 1"]
    B --> D["参数 2：resource handle"]
    B --> E["参数 3：shader or sampler"]
    B --> F["参数 4：buffer or array"]
    B --> G["返回值 / status"]
```

### chunk_indices 与 object_path

`get_api_calls` 支持两种入口模式：

1. 使用 `event_id`：返回该 event 关联的 API call chunks。
2. 使用 `chunk_indices`：跳转到已有 replay data 中已知的一组 chunk。

这两者是互斥的，schema 用 oneOf 强制只选择其一。

当某个 chunk 特别庞大时，可以继续用：

| 参数 | 用途 |
| --- | --- |
| `offset` | 当前 chunk 的参数节点偏移 |
| `limit` | 单次返回的子节点数量 |
| `max_nodes` | 整体节点数预算上限 |
| `object_path` | 指向某个具体 child index 路径 |
| `child_offset` | 从某个 child 开始继续读取直儿子节点 |
| `value_offset` | 从某个字符串值或文本内容继续读取字符 |

响应中包含 `node_budget_exhausted`，表明已达到总节点数预算；还可能出现显式的 child、character 省略提示。

### call_depth 的使用

虽然该工具的 schema 中没有名为 `call_depth` 的直接参数，但 action tree 的 `depth` 与 api_call 对象的 `object_path` 共同体现调用层级：

- action tree 的 `depth` 反映上层 action 层级。
- api_call 的 `object_path` 是一个整数路径数组，指示在一个 chunk 内的逐层子节点。
- `child_offset` 可在同一层级继续展开 direct children，避免一次性展开整个巨大树。
- `value_offset` 可用于字符串或长序列化值的分段读取。

因此，“call depth”在这组能力中不是单一数字字段，而应理解为 **action tree depth + api_call object_path + chunk 分页**。

**本节来源**  
- [rdc_tool/operation_definitions.py:4379-4405](file://rdc_tool/operation_definitions.py#L4379-L4405)
- [spec/tool_catalog.json:8122-8241](file://spec/tool_catalog.json#L8122-L8241)

## 事件属性、child action 和绑定分析

### event attributes

“event attributes”指某个 event 的属性与状态。常见入口包括：

- `rd.event.get_action_details`：获得 action 摘要，例如 drawcall 参数、marker 范围和输出目标。
- `rd.event.set_active` + `rd.event.get_active`：确定并验证当前 active event。
- 对具体 event 调用 `get_api_calls`，查看该事件触发的 API 调用和原始参数。

由于不同 API 和渲染后端记录的结构不同，不能把所有 event 当成完全一致的对象字段表。应该优先使用工具返回的 `data`、`error`、`meta`、`artifacts` 字段做类型判断。

### child action

child action 属于 action tree 的组成部分：

- 使用 `get_action_tree(offset=..., limit=...)` 取根层或指定层的子节点。
- 使用 `event_id` 限定子树范围。
- 在 find draw / present / compute 节点后，继续对其 children 递归遍历。
- 遇到 marker，可以作为应用侧逻辑边界；遇到 draw/dispatch，则进入更底层的绑定检查。

### 定位 resource / shader / buffer 绑定

典型分析方法如下：

1. 通过 `search_actions` 或 `get_action_tree` 定位 draw/dispatch 节点。
2. 对该节点调用 `get_action_details`，观察输出目标和基础绑定摘要。
3. 调用 `get_api_calls(event_id=...)` 获取完整 API 参数。
4. 使用 `object_path` 追踪 shader、sampler、pipeline state、descriptor/table、resource handle、buffer、uniform block 等参数。
5. 必要时结合 `rd.resource.get_descriptors` 或 texture/buffer 查询工具进一步确认资源身份和数据。
6. 对非常庞大的节点使用 `child_offset` 和 `value_offset` 逐步加载。

```mermaid
flowchart TD
    A["搜索 draw / dispatch"] --> B["读 action details"]
    B --> C["读 api_call 根节点"]
    C --> D{"参数含 shader?"}
    D -->|是| E["记录 shader 句柄或资源 id"]
    D -->|否| F{"参数含 resource / buffer?"}
    F -->|是| G["记录 buffer / texture 句柄"]
    F -->|否| H["继续检查下一级对象 path"]
    E --> I["结合 resource API 读取元数据"]
    G --> I
```

**本节来源**  
- [spec/tool_catalog.json:1753-1801](file://spec/tool_catalog.json#L1753-L1801)
- [spec/tool_catalog.json:1803-1919](file://spec/tool_catalog.json#L1803-L1919)
- [spec/tool_catalog.json:8122-8241](file://spec/tool_catalog.json#L8122-L8241)
- [spec/tool_catalog.json:8244-8321](file://spec/tool_catalog.json#L8244-L8321)

## 典型工作流

### 工作流一：打开回放、固定帧、设 event、查绑定

```mermaid
sequenceDiagram
    participant U as "用户脚本"
    participant RDC as "RDC Tool"
    participant REPLAY as "Replay Session"
    participant EVENTS as "Event Tree / API Calls"

    U->>RDC: "rd.capture.open_file(file_path)"
    RDC-->>U: "capture_file_id"
    U->>RDC: "rd.capture.open_replay(capture_file_id)"
    RDC-->>U: "session_id, active_event_id, frame_count"
    U->>RDC: "rd.replay.set_frame(target_frame)"
    RDC-->>U: "重置后的 active_event_id"
    U->>RDC: "rd.event.search_actions(flags_include=[...], ...)"
    RDC-->>U: "目标 event_id 列表"
    U->>RDC: "rd.event.set_active(target_event_id)"
    RDC-->>U: "active_event_id 确认"
    U->>RDC: "rd.event.get_action_details(event_id)"
    RDC-->>U: "动作摘要"
    U->>RDC: "rd.event.get_api_calls(event_id)"
    RDC-->>U: "api_call 节点"
    U->>RDC: "继续 child_offset / value_offset 或 object_path"
    RDC-->>U: "resource / shader / buffer 绑定"
```

要点：

- `open file` 返回的是文件句柄，不是 replay session。
- `open replay` 才建立回放会话。
- `set_frame` 重置 active event，因此固定帧后再显式 `set_active` 可稳定锁定具体调用。
- `search_actions` 返回候选 event_id；`set_active` 把其中一个设为 active。
- `get_action_details` 给概览，`get_api_calls` 给细粒度参数。

### 工作流二：定位资源未更新原因

1. 用 `get_frame_info` 比较各帧 drawcount 或时间异常。
2. 对问题帧 `set_frame`。
3. 用 `search_actions` 找到相关 draw/dispatch。
4. 用 `get_action_details` 看输出目标、topology、binding 摘要。
5. 用 `get_api_calls` 定位 buffer 写入事件和读入该 draw 的 buffer/resource。
6. 对 buffer 数据使用 `rd.buffer.get_data` 或结构化读取能力验证写入是否正确。

```mermaid
flowchart TD
    Start(["开始"]) --> FrameInfo["查看每帧统计"]
    FrameInfo --> FindFrame["定位异常帧"]
    FindFrame --> SetFrame["set_frame(异常帧)"]
    SetFrame --> SearchAction["搜索 draw / dispatch"]
    SearchAction --> Details["读 action details"]
    Details --> ApiCalls["读 api_call"]
    ApiCalls --> VerifyBuffer["核对 resource / buffer 内容"]
    VerifyBuffer --> Report(["输出发现"])
```

**本节来源**  
- [docs/tool-reference.md:62-120](file://docs/tool-reference.md#L62-L120)
- [spec/tool_catalog.json:4656-4686](file://spec/tool_catalog.json#L4656-L4686)
- [spec/tool_catalog.json:4379-4405](file://spec/tool_catalog.json#L4379-L4405)

## 输入输出领域含义

下面列出与本参考密切相关的参数和返回域的领域含义，不粘贴具体实现源码。

### 输入领域

| 输入 | 含义 |
| --- | --- |
| `capture_file_id` | 由 `rd.capture.open_file` 返回的捕获文件句柄。 |
| `session_id` | 由 `rd.capture.open_replay` 返回的回话句柄，用于多数回放查询。 |
| `frame_index` | 帧索引；`set_frame` 切换当前帧。 |
| `event_id` | 回放事件编号；`set_active`、`get_api_calls`、`get_action_details` 等操作常用。 |
| `query` | 传给 `search_actions` 的过滤条件，包含名称、flag 和 event_id 范围。 |
| `filter` | 传给 `get_action_tree` 的节点级过滤，例如按 action 名称筛选。 |
| `offset / limit` | action tree 根层分页，或 api_call chunk 内节点分页。 |
| `max_depth` | action tree 的最大递归深度。 |
| `max_nodes` | 单次或整批请求最多返回的节点数。 |
| `object_path` | 在当前 chunk 内指向某个 child 的路径。 |
| `child_offset` | 从某个 child 继续读取直接子节点。 |
| `value_offset` | 从某个字符串值继续读取字符。 |

### 输出领域

| 输出项 | 含义 |
| --- | --- |
| `ok` | 工具是否成功执行。 |
| `data` | 业务数据；可能是 event info、frame info、action tree root、api_calls、resource identity 等。 |
| `artifacts` | 因导出、截图或大数据写入产生的外部产物列表。 |
| `error` | 结构化错误；应同时检查 `category`、`failure_stage`、`no_active_capture` 等字段。 |
| `meta` | 元数据，包括 provenance、restored_event、projections 等。 |
| `projections` | 可选投影输出格式。 |
| `active_event_id` | 当前或成功设置后的 active event。 |
| `pagination` | action tree 的分页元信息。 |
| `total / next_offset` | api_call 分页进度。 |
| `node_budget_exhausted` | api_call 节点预算耗尽标志。 |

**本节来源**  
- [spec/tool_catalog.json:1753-1801](file://spec/tool_catalog.json#L1753-L1801)
- [spec/tool_catalog.json:1803-1919](file://spec/tool_catalog.json#L1803-L1919)
- [spec/tool_catalog.json:1921-1951](file://spec/tool_catalog.json#L1921-L1951)
- [spec/tool_catalog.json:2237-2267](file://spec/tool_catalog.json#L2237-L2267)
- [spec/tool_catalog.json:4656-4686](file://spec/tool_catalog.json#L4656-L4686)
- [spec/tool_catalog.json:8122-8241](file://spec/tool_catalog.json#L8122-L8241)

## scope、effects 和错误分类

### 主要概念

| 字段 | 含义 |
| --- | --- |
| `scope` | 工具作用域，例如 `global`、`capture`、`replay`。 |
| `effects` | 副作用，例如生命周期变化、回放位置变化、artifact 写入等。 |
| `evidence_kind` | 证据类型，供自动化审查。 |
| `prerequisites` | 前置依赖工具，指明 session_id/capture_file_id 的来源。 |

常见组合：

- 打开/关闭文件或 replay：`scope=global`，`effects=lifecycle`。
- 读取 frame info、action details、api_calls：大多为 `scope=replay`，有些会带 `replay_position` 或 `replay_position_temporary`。
- 读取纹理、buffer、shader 数据：通常是 `scope=replay`，可能附带 artifact 写入。

### 错误分类

本项目的错误分类强调：

| 类别或场景 | 含义与处理建议 |
| --- | --- |
| `no_active_capture` | 尚未正确打开捕获文件或 replay session。应先检查 capture_file_id 与 session_id。 |
| `invalid event_id` | 传入的 event_id 不存在、无效或不属于当前活跃上下文。 |
| `stale_session_requires_restart` | 回放会话过期、不可复用时，需要先关闭并重开；清理失败也返回此错误类型，并给出恢复步骤。 |
| `replay not ready` | 回放内核尚未准备好；例如本地回放不支持、远程或内核状态异常。 |
| `validate_event` / `validate_query` | 参数校验阶段失败，通常发生在进入 native 回放效果之前。 |
| `category validation_only` | 在未触发 native effect 且上下文可保全的情况下，只保留验证级分类。 |
| `context_preserved=true` | 调用失败后可安全继续使用该上下文而不污染后续推理。 |
| `effects_attempted=false` | 没有执行预期回放副作用；可用于区分纯参数错误与真正运行期错误。 |

catalog 明确要求：**无法证明保全的失败必须隔离回放**。也就是说，如果一个错误不能被证明为“没有副作用且上下文保持”，就应按运行时错误处理，不再假定之前的 active event、snapshot 或 cache 仍然可靠。

### 帧切换和 active event 的错误风险

- `set_active` 的 missing-event rejection 说明：若无法证明 preserve，则失败应归为运行时错误。
- `set_frame` 会重置 active event，因此先设置好 event 再频繁换 frame 可能造成意外覆盖。
- `get_api_calls` 对无效 event/chunk、缺失结构化数据会失败；对 missing-event 的处理也遵循同样的 preserve 证明规则。

**本节来源**  
- [spec/tool_catalog.json:1921-1951](file://spec/tool_catalog.json#L1921-L1951)
- [spec/tool_catalog.json:2237-2267](file://spec/tool_catalog.json#L2237-L2267)
- [spec/tool_catalog.json:4656-4686](file://spec/tool_catalog.json#L4656-L4686)
- [spec/tool_catalog.json:8122-8241](file://spec/tool_catalog.json#L8122-L8241)
- [rdc_tool/core/renderdoc_status.py](file://rdc_tool/core/renderdoc_status.py)

## 常见问题与排错

### 报错：no active capture

**可能原因：**

- 未调用 `rd.capture.open_file`。
- 使用了错误的 `capture_file_id`。
- replay 已通过 `close_replay` 关闭，但仍尝试用旧的 `session_id`。
- 远程连接断开或远端会话已失效。

**排查步骤：**

1. 确认最近一次 `rd.capture.open_file` 返回值。
2. 确认 `rd.capture.open_replay` 返回了新的 `session_id`。
3. 若需要关闭，请先用 `rd.capture.close_replay`，再重新 open。
4. 若是远端，先确认远端连接状态。

### 报错：invalid event_id

**可能原因：**

- event_id 不存在于捕获文件中。
- event_id 属于另一个帧，而帧已经切换。
- 在 `set_frame` 之后没有重新确认 active event。

**排查步骤：**

1. 对目标 frame 调用 `get_action_tree` 或 `search_actions`。
2. 从中取得真实有效的 event_id。
3. 再调用 `set_active(event_id)` 并读取 `get_active()` 确认。

### 报错：stale_session_requires_restart

**可能原因：**

- 回放后端内核状态不一致。
- 远端会话被清理。
- 同 capture 的 same-context live session 不可用。

**处理建议：**

1. 按照错误中的 recovery 步骤操作。
2. 关闭现有 replay session。
3. 重新 `open_replay`。
4. 不要复用旧 session_id。

### 报错：replay not ready

**可能原因：**

- 本机 runtime 不支持回放该捕获文件的 API。
- 驱动或内核尚未就绪。
- 远端环境不支持本地 fallback。

**处理建议：**

1. 查看 `recovery_status`、`api_properties`。
2. 确认目标 platform/driver 能回放该 `.rdc`。
3. 如果是本地回放不被支持的 case，catalog 会在创建 replay 之前就返回明确的 unsupported 错误，且不创建回放。

### 找不到 shader 或 buffer 绑定

**排查思路：**

1. 先用 `search_actions` 缩小到 draw/dispatch 事件。
2. 用 `get_action_details` 看输出 target 和基础 binding。
3. 用 `get_api_calls(event_id=...)` 拿到具体 API 参数。
4. 利用 `object_path`、`child_offset`、`value_offset` 定位 shader、sampler、uniform buffer、vertex buffer、index buffer、descriptor。
5. 如果发现句柄合法但内容为空，检查是否有 buffer writeback、texture export、或 restore/replay-state restoration 相关的 provenance。

**本节来源**  
- [spec/tool_catalog.json:4656-4686](file://spec/tool_catalog.json#L4656-L4686)
- [spec/tool_catalog.json:8122-8241](file://spec/tool_catalog.json#L8122-L8241)
- [tests/test_server_event_pipeline_resource.py](file://tests/test_server_event_pipeline_resource.py)

## 结论

事件导航与 API 探查的核心思想是三层解耦：

1. **帧层**：`rd.replay.set_frame` 决定你在哪个录制帧中工作。
2. **事件层**：`rd.event.set_active` 决定你聚焦于哪个 event。
3. **调用层**：`rd.event.get_api_calls` 和 `rd.event.get_action_tree` 分别负责底层 API 参数与高层 action 层次。

实践时应始终牢记：

- 所有能力都基于 RenderDoc 回放 API。
- `.rdc` 文件和平台驱动会决定实际可视化的事件图。
- 帧切换会重置 active event；不要在隐含假设下复用之前的 event_id。
- 遇到 error 时必须按 `category`、`failure_stage`、`context_preserved`、`effects_attempted` 判断是参数校验失败、上下文保全的验证失败，还是真正的运行时回放错误。
- 大型 action 和 API 调用必须使用 `offset`、`limit`、`max_nodes`、`object_path`、`child_offset`、`value_offset` 控制内存和往返开销。
- 资源绑定分析要从 action type 入手，再深入 child action 和 `api_call` 节点，而不是猜测 event 字段。

**本节来源**  
- [docs/tool-reference.md:1-61](file://docs/tool-reference.md#L1-L61)
- [spec/tool_catalog.json:1753-1919](file://spec/tool_catalog.json#L1753-L1919)
- [spec/tool_catalog.json:2207-2267](file://spec/tool_catalog.json#L2207-L2267)
- [spec/tool_catalog.json:4656-4686](file://spec/tool_catalog.json#L4656-L4686)
- [spec/tool_catalog.json:8122-8241](file://spec/tool_catalog.json#L8122-L8241)