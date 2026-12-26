# 上下文快照工具

<cite>
**本文引用的文件**   
- [context_snapshot.py](file://rdc_tool/context_snapshot.py)
- [session.py](file://rdc_tool/runtime/operations/session.py)
- [operation_definitions.py](file://rdc_tool/operation_definitions.py)
- [live_state.py](file://rdc_tool/runtime/live_state.py)
- [test_context_snapshot.py](file://tests/test_context_snapshot.py)
</cite>

## 目录
1. [简介](#简介)
2. [项目结构与定位](#项目结构与定位)
3. [核心组件](#核心组件)
4. [架构总览](#架构总览)
5. [详细操作说明](#详细操作说明)
6. [字段与作用域](#字段与作用域)
7. [读取与写入 Effects](#读取与写入-effects)
8. [恢复、重启与所有权变更](#恢复重启与所有权变更)
9. [性能与存储特征](#性能与存储特征)
10. [故障排查](#故障排查)
11. [结论](#结论)

## 简介
Context Snapshot（上下文快照）是 RDC Tool 中用于持久化“轻量会话上下文”的记录。它保存可被重新加载和审计的状态片段，例如焦点像素、资源标识、着色器标识、用户备注以及最近产生的工件路径等。其设计目标是方便在 daemon 生命周期内或跨调用之间复现 UI 上下文，而不是保存整个中间运行状态。

关键约束如下：
- 快照不包含裸二进制纹理数据；大体积二进制内容应通过 buffer/mesh 导出到独立 artifact 文件，并仅在 snapshot 中记录工件元信息。
- 快照不适合当作“完整进程状态”或“强一致性状态机”备份；daemon restart、owner change、session 关闭后仍可能无法直接还原连接，通常仍需重新打开 capture、preview 或 remote。
- 快照适合用于轻量的会话上下文或配置复现，例如保留 notes、focus_pixel、最后产生的工件列表和 preview 显示设置。

## 项目结构与定位
Context Snapshot 的实现集中在 `rdc_tool/context_snapshot.py`，并在以下位置使用：
- `rdc_tool/runtime/operations/session.py` 实现 `get_context`、`update_context`、`create_context`、`list_contexts`、`clear_context` 等操作。
- `rdc_tool/runtime/live_state.RuntimeState` 在内存中缓存每个 context 的 snapshot，以便快速访问。
- `tests/test_context_snapshot.py` 验证了更新、读取、默认值保护及多 context_id 的使用方式。

```mermaid
graph TB
    Client["客户端或工具调用者"]
    SessionOps["会话操作: session.py"]
    Snapshot["上下文快照: context_snapshot.py"]
    LiveState["运行时状态: live_state.py"]
    Disk["磁盘: context_snapshot.json<br/>context_snapshot_<id>.json"]
    OtherOps["其他工具<br/>buffer/mesh/export 等"]

    Client --> SessionOps
    SessionOps --> Snapshot
    SessionOps --> LiveState
    Snapshot --> Disk
    OtherOps --> LiveState
    OtherOps --> Snapshot
```

**图表来源**
- [session.py:33-90](file://rdc_tool/runtime/operations/session.py#L33-L90)
- [session.py:238-250](file://rdc_tool/runtime/operations/session.py#L238-L250)
- [context_snapshot.py:199-210](file://rdc_tool/context_snapshot.py#L199-L210)
- [context_snapshot.py:431-465](file://rdc_tool/context_snapshot.py#L431-L465)
- [live_state.py:155-180](file://rdc_tool/runtime/live_state.py#L155-L180)

**章节来源**
- [context_snapshot.py:199-210](file://rdc_tool/context_snapshot.py#L199-L210)
- [session.py:33-90](file://rdc_tool/runtime/operations/session.py#L33-L90)
- [live_state.py:155-180](file://rdc_tool/runtime/live_state.py#L155-L180)

## 核心组件
| 组件 | 职责 | 关键点 |
|---|---|---|
| `context_snapshot_path` | 计算指定 context 的文件路径 | 默认 context 对应 `context_snapshot.json`；非默认 context 以 token 化后缀区分。 |
| `default_context_snapshot` | 生成未初始化时的上下文快照结构 | 包含 context_id、backend、runtime、remote、focus、notes、last_artifacts、preview、device_transfers 和更新时间。 |
| `normalize_context_snapshot` | 把外部 payload 规范化为内部快照 | 只接受白名单字段；对 pixel、rect、artifact、preview 等进行严格转换；不引入 schema_version 字段。 |
| `load_context_snapshot` | 从磁盘读取快照 | 文件不存在或 JSON 解析失败时回退到默认快照。 |
| `save_context_snapshot` | 原子写入规范化后的快照 | 使用锁和 atomic_write_json。 |
| `update_user_context` | 允许更新受支持的 user-controlled key | 仅允许 `focus_pixel`、`focus_resource_id`、`focus_shader_id`、`notes`；拒绝 runtime-owned key。 |
| `merge_recent_artifacts` | 追加并修剪最近工件记录 | 按源工具去重、按类型限制数量。 |

```mermaid
classDiagram
    class ContextSnapshot {
        +string context_id
        +string backend
        +Runtime runtime
        +RemoteInfo remote
        +Focus focus
        +string notes
        +list artifacts
        +PreviewState preview
        +list device_transfers
        +int updated_at_ms
    }

    class Runtime {
        +string session_id
        +string capture_file_id
        +int frame_index
        +int active_event_id
        +string backend_type
    }

    class RemoteInfo {
        +string state
        +string remote_id
        +string origin_remote_id
        +string endpoint
        +string consumed_by_session_id
        +list active_session_ids
        +string origin_context_id
        +string context_locality
        +string reuse_policy
        +string transport
        +object requested
        +object options
        +object bootstrap
        +string device_serial
    }

    class Focus {
        +Pixel pixel
        +string resource_id
        +string shader_id
    }

    class PreviewState {
        +bool enabled
        +string state
        +string view_mode
        +string bound_session_id
        +string bound_capture_file_id
        +int bound_event_id
        +string backend
        +string recovered_from_session_id
        +int rebind_count
        +string last_error
        +Display display
        +int updated_at_ms
    }

    ContextSnapshot --> Runtime : "包含"
    ContextSnapshot --> RemoteInfo : "包含"
    ContextSnapshot --> Focus : "包含"
    ContextSnapshot --> PreviewState : "包含"
```

**图表来源**
- [context_snapshot.py:212-257](file://rdc_tool/context_snapshot.py#L212-L257)
- [context_snapshot.py:260-430](file://rdc_tool/context_snapshot.py#L260-L430)

**章节来源**
- [context_snapshot.py:212-465](file://rdc_tool/context_snapshot.py#L212-L465)

## 架构总览

### 快照生命周期

```mermaid
flowchart TD
    Start(["开始"]) --> ChooseOp["选择操作"]
    ChooseOp --> LoadOrDefault{"是否需要读取快照?"}
    LoadOrDefault -->|是| LoadFile["load_context_snapshot"]
    LoadFile --> FileExists{"文件存在且可解析?"}
    FileExists -->|是| Normalize["normalize_context_snapshot"]
    FileExists -->|否| UseDefault["使用 default_context_snapshot"]
    Normalize --> UpdateStep["可选: update_user_context 或 merge_recent_artifacts"]
    UseDefault --> UpdateStep
    UpdateStep --> SaveIfWrite{"是否要持久化?"}
    SaveIfWrite -->|是| Save["save_context_snapshot"]
    SaveIfWrite -->|否| Finish(["结束"])
    Save --> Finish
```

**图表来源**
- [context_snapshot.py:431-465](file://rdc_tool/context_snapshot.py#L431-L465)
- [context_snapshot.py:467-522](file://rdc_tool/context_snapshot.py#L467-L522)

### 上下文 ID 与多上下文支持
- 当前上下文由调用层决定：显式 `context_id` 优先，否则使用运行时上下文，最终回退到环境变量或默认值。
- `default` 或空字符串会被归一化为 `default`。
- 非默认 context 会在运行时目录下生成独立的 `context_snapshot_<token>.json` 文件。

**章节来源**
- [context_snapshot.py:172-210](file://rdc_tool/context_snapshot.py#L172-L210)
- [live_state.py:15-48](file://rdc_tool/runtime/live_state.py#L15-L48)
- [test_context_snapshot.py:78-104](file://tests/test_context_snapshot.py#L78-L104)

## 详细操作说明

### 获取上下文：`rd.session.get_context`
该操作返回当前上下文快照及其关联的会话、远程能力矩阵、活跃操作等信息。它还会尝试自动同步已启用的 preview。

| 输入 | 作用域要求 | 说明 |
|---|---|---|
| `context_id`（可选） | 全局上下文范围 | 如果不提供，则使用当前运行的上下文 ID。 |
| 无其他强制参数 | — | 返回值不依赖必须存在的 active session。 |

返回值中的关键字段：
- 来自快照的字段：`context_id`、`backend`、`runtime`、`remote`、`focus`、`notes`、`last_artifacts`、`preview`、`updated_at_ms` 等。
- 附加投影：`session_locator`、`current_session_id`、`sessions`、`recovery`、`limits`、`active_operation`、`process_identity`、`recent_operations`、`remote_capability_matrix`、`remote_context_locality`、`remote_handle_origin_context`、`remote_handle_reuse_policy`。

```mermaid
sequenceDiagram
    participant Client as "调用方"
    participant SessionOps as "session.py"
    participant Snapshot as "context_snapshot.py"
    participant LiveState as "live_state.py"
    participant Daemon as "daemon.state"
    
    Client->>SessionOps: 调用 get_context
    SessionOps->>Snapshot: _sync_context_metrics(读取上下文指标)
    SessionOps->>Snapshot: load_context_snapshot()
    SessionOps->>Daemon: load_state(context)
    SessionOps-->>Client: 成功返回上下文快照与附加信息
```

**图表来源**
- [session.py:46-90](file://rdc_tool/runtime/operations/session.py#L46-L90)

**章节来源**
- [session.py:33-90](file://rdc_tool/runtime/operations/session.py#L33-L90)
- [context_snapshot.py:431-465](file://rdc_tool/context_snapshot.py#L431-L465)

### 更新上下文：`rd.session.update_context`
该操作用于更新 user-owned 上下文字段。只有四类 key 被允许：
- `focus_pixel`
- `focus_resource_id`
- `focus_shader_id`
- `notes`

其余 key 将被拒绝；属于 runtime-owned 的 key 会明确报错。

| 输入 | 作用域要求 | 说明 |
|---|---|---|
| `context_id`（可选） | 全局上下文范围 | 更新目标上下文。 |
| `key`（必填） | 用户可控字段范围 | 必须是上述四个 key 之一。 |
| `value` | 随 key 变化 | pixel 接受逗号坐标或对象；note 是字符串；resource/shader id 是文本。 |

典型交互：
1. 调用 `rd.session.update_context` 写入 notes。
2. 后续 `rd.session.get_context` 读取同一上下文时取得该 note。
3. 其他工具可通过 `context_records._postprocess_context_snapshot` 把近期工件写入 `last_artifacts`，从而在下次获取上下文时可见。

```mermaid
flowchart TD
    Input["收到 rd.session.update_context"] --> ValidateKey["校验 key"]
    ValidateKey --> Allowed{"是否是受允许的 key?"}
    Allowed -->|否| Error["返回 validation_error"]
    Allowed -->|是| Normalize["normalize_context_snapshot"]
    Normalize --> ApplyKey["应用具体字段: notes/pixel/resource_id/shader_id"]
    ApplyKey --> Persist["_store_context_snapshot"]
    Persist --> Success["返回更新后的快照"]
```

**图表来源**
- [session.py:238-250](file://rdc_tool/runtime/operations/session.py#L238-L250)
- [context_snapshot.py:467-522](file://rdc_tool/context_snapshot.py#L467-L522)

**章节来源**
- [session.py:238-250](file://rdc_tool/runtime/operations/session.py#L238-L250)
- [context_snapshot.py:467-522](file://rdc_tool/context_snapshot.py#L467-L522)
- [test_context_snapshot.py:9-41](file://tests/test_context_snapshot.py#L9-L41)

### 保存与加载快照
- **保存**：快照通过 `save_context_snapshot` 写入 `context_snapshot.json` 或 `context_snapshot_<token>.json`。写前会规范化 payload，并覆盖 `updated_at_ms`。
- **加载**：`load_context_snapshot` 如果找不到文件或 JSON 不合法，不会抛出异常向上冒泡，而是直接返回默认快照。这是为了提升鲁棒性，但意味着“schema 兼容问题”通常表现为部分字段为空或取默认值，而不是固定错误码。
- **清理**：`clear_context_snapshot` 会删除该 context 的持久文件。

需要注意：
- 源码中没有定义固定的 `schema_version` 常量。兼容性检查不是通过比较版本号进行。
- 旧版本写入的未知字段会被忽略；新字段缺失时使用默认值。
- 若期望明确的 schema 版本断裂保护，不能把当前的 `context_snapshot.py` 作为稳定合约来依赖；应以“增量兼容、默认回退”的实际行为为准。

```mermaid
flowchart TD
    ReadStart["read context snapshot file"] --> Exists{"是否存在"}
    Exists -->|否| DefaultReturn["返回默认快照"]
    Exists -->|是| ParseJSON["解析 JSON"]
    ParseJSON --> ParseOk{"是否成功?"}
    ParseOk -->|否| DefaultReturn
    ParseOk -->|是| NormalizeSnapshot["normalize_context_snapshot"]
    NormalizeSnapshot --> ReturnNormalized["返回规范化后的快照"]
```

**图表来源**
- [context_snapshot.py:431-465](file://rdc_tool/context_snapshot.py#L431-L465)
- [context_snapshot.py:310-430](file://rdc_tool/context_snapshot.py#L310-L430)

**章节来源**
- [context_snapshot.py:199-210](file://rdc_tool/context_snapshot.py#L199-L210)
- [context_snapshot.py:431-522](file://rdc_tool/context_snapshot.py#L431-L522)

## 字段与作用域

### 快照顶层字段概览

| 字段 | 类型/结构 | 可读场景 | 可写场景 | 语义与注意事项 |
|---|---|---|---|---|
| `context_id` | 字符串 | 需要 | 不应由普通 user-context API 修改 | 当前上下文标识；`default`、空白会被归一化。 |
| `backend` | 字符串 | 需要 | 快照重建或内部初始化使用 | 通常为 `local`，也可表示远端后端模式。 |
| `runtime` | 对象 | 需要 | 内部维护 | 保存 `session_id`、`capture_file_id`、`frame_index`、`active_event_id`、`backend_type`。注意这些字段属于运行时拥有，不被 `update_context` 暴露给用户。 |
| `remote` | 对象 | 需要 | 内部维护；`clear_context` 会基于远端快照尝试释放 ADB forward 等资源 | 包含远端连接元信息、策略、bootstrap 数据和设备序列号等。 |
| `focus` | 对象 | 需要 | 通过 `focus_pixel` / `focus_resource_id` / `focus_shader_id` | 用于记录调试焦点。 |
| `notes` | 字符串 | 需要 | 通过 `update_context` | 用户自定义备注，适合记录和迁移简要上下文。 |
| `last_artifacts` | 数组 | 需要 | 由 export/buffer 等工具 post-process 追加 | 只保留元信息，不含实际二进制内容；有数量和类型上限。 |
| `preview` | 对象 | 需要 | 内部与 preview 同步 | 记录窗口矩形、视口、截图比例、绑定 session/capture/event 等显示状态。 |
| `device_transfers` | 数组 | 需要 | 内部维护 | 保留设备侧捕获传输目录以便恢复；`clear_context` 会参与清理。 |
| `updated_at_ms` | 数字 | 只读参考 | 内部或加载时写入 | 表示最近一次快照更新时间。 |

**章节来源**
- [context_snapshot.py:212-257](file://rdc_tool/context_snapshot.py#L212-L257)
- [context_snapshot.py:310-430](file://rdc_tool/context_snapshot.py#L310-L430)

### input/output 的作用域判定
- `rd.session.get_context`：不需要 active session/capture/preview/remote，但会尽力返回已存在的相关投影。如果某个 session 不存在，它会尽量返回快照中记录的上下文与相关字段。
- `rd.session.update_context`：也不需要 active session/capture/preview/remote，只需要有效的 context。
- 大多数真正操作 capture/replay/remote/preview 的工具会由自己的 `scope`、`prerequisites` 和运行时实现做更强绑定，snapshot 只是承载上下文字段。

因此：**快照本身是轻量的、近似状态的容器；不要把它当成“必须有 open session 才能读写”的资源。**

**章节来源**
- [session.py:46-90](file://rdc_tool/runtime/operations/session.py#L46-L90)
- [session.py:238-250](file://rdc_tool/runtime/operations/session.py#L238-L250)
- [live_state.py:105-145](file://rdc_tool/runtime/live_state.py#L105-L145)

## 读取与写入 Effects
这里的 Effects 指“工具契约层面的效果”，不是 Python 代码里直接声明的属性。`rd.session.get_context` 和 `rd.session.update_context` 并不是以 large I/O 或二进制读写为主要目标；它们主要读写轻量 JSON 上下文和运行时状态。

更完整的 tool effects 应由 operation catalog 描述，而文档应强调：
- `update_context` 是用户级小改动，适合记录笔记、焦点、最近工件来源等轻属性。
- `load_context_snapshot` 的行为是“尽量恢复已知轻量上下文”，不是“恢复完整运行期”。
- `save_context_snapshot` 不会主动复制大二进制；如果需要保留大产物，应先由其他工具写出 artifact，再通过 `last_artifacts` 或类似机制记录元信息。
- buffer/mesh/texture 等真实二进制读取应使用专用工具并输出到文件，避免使 snapshot 膨胀。

```mermaid
flowchart LR
    Update["user context update"] --> SmallFile["小 JSON 快照"]
    Export["二进制导出工具"] --> Artifact["独立 artifact 文件"]
    Artifact --> MetaOnly["snapshot 只保存路径/来源/时间戳"]
    Metadata["notes/focus/artifact_meta"] --> Lightweight["轻量上下文恢复"]
```

[此图为概念流程说明，不对应单一源码文件，因此不提供图表来源]

**章节来源**
- [context_snapshot.py:310-390](file://rdc_tool/context_snapshot.py#L310-L390)
- [context_snapshot.py:522-522](file://rdc_tool/context_snapshot.py#L522-L522)

## 恢复、重启与所有权变更

### daemon restart
- `get_context` 在返回时会尝试加载 daemon state，如果不可用则返回空 `active_operation`。
- snapshot 本身可以存在，但其中指向的 `session_id`、`capture_file_id`、`remote_id` 在新 daemon 中可能失效。
- 典型修复步骤：读取 snapshot 取得 notes 和工件链接；重新打开 capture；重新创建或恢复 replay session；必要时重新建立 remote。

### owner change
- 快照文件存储在 CLI runtime 状态目录中，并以 context token 命名。
- 如果上下文所有者变化，新的持有者可能需要重新执行 `create_context`、`list_contexts`、`get_context` 等操作，并可能需要重新获得 capture/preview/remote 的所有权或权限。
- `clear_context` 会尝试关闭会话、释放远端句柄和设备传输，再重置快照；但如果某些原生资源已经不属于当前 owner，该操作也可能失败。

### 常见恢复顺序建议
1. 调用 `list_contexts` 确认期望的 context_id 是否存在。
2. 调用 `get_context` 获取 notes、last_artifacts、preview 和会话摘要。
3. 根据 `session_locator` 和 captured file 信息重新打开 capture。
4. 如有远端连接，根据 remote metadata 重新建立 remote 或使用已有 session（仅当连接仍然有效）。
5. 如需恢复 UI 状态，可将 `focus`、`notes` 等轻量信息应用到新会话的上下文中。

**章节来源**
- [session.py:68-90](file://rdc_tool/runtime/operations/session.py#L68-L90)
- [session.py:112-236](file://rdc_tool/runtime/operations/session.py#L112-L236)
- [context_snapshot.py:199-210](file://rdc_tool/context_snapshot.py#L199-L210)

## 性能与存储特征
- 快照文件是轻量 JSON，默认包括 notes、focus、artifacts、preview 和少量运行/远端元信息。
- `last_artifacts` 会进行去重、排序并按 `total_limit` 与 `per_type_limit` 裁剪，防止无限增长。
- `normalize_preview_display_state` 和 `normalize_preview_state` 会将无效几何参数归一化为安全默认值，降低历史 snapshot 造成崩溃的风险。
- 文件写操作使用 `atomic_write_json` 和 `.lock` 文件减少并发写入风险。

不过，这并不意味着 snapshot 是无限制安全的：
- 若大量工具持续产生 `last_artifacts`，仍应理解每类 artifact 都有保留上限。
- notes 过大也会增加 JSON 大小；生产环境应控制笔记长度。
- 不应利用 snapshot 存储二进制纹理或长日志；这些内容应由专用导出工具写到 artifact 目录。

**章节来源**
- [context_snapshot.py:257-390](file://rdc_tool/context_snapshot.py#L257-L390)
- [context_snapshot.py:391-465](file://rdc_tool/context_snapshot.py#L391-L465)

## 故障排查

| 错误场景 | 现象 | 原因 | 建议处理 |
|---|---|---|---|
| snapshot file not found | 读取 snapshot 得到默认快照，notes、focus、artifacts 为空或默认值 | 从未保存过、被清理、或 context_id 不同导致文件名不同。 | 检查是否使用了不同的 `context_id`；首次调用 `update_context` 会生成快照。 |
| schema version 不兼容 | 某些字段为空、非法 geometry 变为默认值；没有专门的 `schema_version` 校验错误 | 源码没有硬编码的 `schema_version` 字段，兼容性通过 normalize + 默认回退实现。 | 对比期望字段；将快照视为增量兼容而非严格版本合约；必要时重建快照。 |
| 无法解析 note | `update_context` 传入非允许 key 时报错；或者预期值不是字符串 | 仅允许 `focus_pixel`、`focus_resource_id`、`focus_shader_id`、`notes`。 | 确认 key；对于 note，确保值是字符串；避免传入 runtime-owned 字段。 |
| session 状态冲突 | `get_context` 返回空 current_session 或恢复信息不正确；clear_context 报清理失败 | daemon 重启、session 已关闭、remote 生命周期不一致或远端资源丢失。 | 先列出 contexts，重新打开 capture，按需重建 session/remote；必要时重试或清除上下文。 |
| preview 显示异常 | viewport/window/screen_cap 参数异常 | 历史记录中包含非法几何或格式字段。 | 系统会归一化为默认 preview 显示状态；手动设置 preview 时可传规范值。 |

补充说明：
- “无法解析 note” 不一定是 JSON 文件损坏：更多时候是因为 key 不在允许集合中，或 value 不符合 pixel/note 的规范化规则。
- “schema 不兼容”在当前实现中等价于“字段被忽略或降级为默认值”。如果业务逻辑依赖某一字段一定存在，请在上层调用方加断言。
- `session` 状态冲突更可能是 runtime 生命周期问题，而不是单纯快照错误；应结合 `clear_context`、重新打开 capture、重新连接 remote 来处理。

**章节来源**
- [session.py:93-109](file://rdc_tool/runtime/operations/session.py#L93-L109)
- [session.py:112-250](file://rdc_tool/runtime/operations/session.py#L112-L250)
- [context_snapshot.py:431-522](file://rdc_tool/context_snapshot.py#L431-L522)
- [test_context_snapshot.py:9-41](file://tests/test_context_snapshot.py#L9-L41)

## 结论
Context Snapshot 是一个轻量、偏向 UI 和配置的可恢复状态记录。它最适合保存和传播以下内容：
- notes
- focus_pixel、focus_resource_id、focus_shader_id
- 最近 artifact 的路径、来源工具和时序元信息
- preview 的可视展示配置
- 少量运行时和远端标识符

它不适合作为“完整运行时快照”，也不应该被理解为 guarantee 能无缝恢复到任意远端 session、open capture、渲染预览或远端连接。在生产使用中，最佳实践是：
- 用 snapshot 保存可复现的会话上下文。
- 把大体积二进制放到独立 artifact 中。
- 在 daemon restart 或 owner change 后，重新打开必要的 capture、replay、preview 和 remote。
- 只通过 `update_context` 修改 user-owned 字段，不直接构造 runtime-owned 状态。