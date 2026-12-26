# 预览、观察与会话退出语义

<cite>
**本文引用的文件**
- [platform/preview.py](file://rdc_tool/platform/preview.py)
- [platform/_windows_preview.py](file://rdc_tool/platform/_windows_preview.py)
- [preview_geometry.py](file://rdc_tool/preview_geometry.py)
- [runtime/live_state.py](file://rdc_tool/runtime/live_state.py)
- [runtime/observation.py](file://rdc_tool/runtime/observation.py)
- [runtime/preview_sync.py](file://rdc_tool/runtime/preview_sync.py)
- [core/render_service.py](file://rdc_tool/core/render_service.py)
- [runtime/operations/capture.py](file://rdc_tool/runtime/operations/capture.py)
- [runtime/operations/session.py](file://rdc_tool/runtime/operations/session.py)
- [operation_definitions.py](file://rdc_tool/operation_definitions.py)
- [cli_batch.py](file://rdc_tool/cli_batch.py)
</cite>

## 目录

1. [文档目标与适用范围](#文档目标与适用范围)
2. [系统总览：三种可视化路径](#系统总览三种可视化路径)
3. [Preview 窗口生命周期](#preview-窗口生命周期)
4. [Observe 无窗口像素导出](#observe-无窗口像素导出)
5. [Render Service 与 Live State 复用](#render-service-与-live-state-复用)
6. [资源绑定、会话状态与释放语义](#资源绑定会话状态与释放语义)
7. [错误、局限与平台差异](#错误局限与平台差异)
8. [兼容性对比表](#兼容性对比表)
9. [故障排查指南](#故障排查指南)
10. [结论](#结论)

## 文档目标与适用范围

本文件系统解释 `rd.session.open_preview`（或命令层 `session preview on/off`）、`rd.session.observe` 以及会话与资源的回收边界，主要面向以下三类读者：

| 读者 | 需要理解的核心问题 |
|---|---|
| 终端用户 | “我打开了预览窗口后关闭它；PNG 导出成功；重开录制；为什么某个行为不同？” |
| 自动化脚本维护者 | “headless 环境能否使用 observe？`final_output=true` 失败时如何判断是渲染问题还是设备呈现问题？” |
| 平台/原生开发维护者 | “Windows preview window” 几何缩放、可见性检查和线程事件流是否符合预期；“未实现 native preview” 的能力声明是否一致。 |

## 系统总览：三种可视化路径

系统中存在三条容易混淆但职责不同的路径：

```mermaid
flowchart TD
    A["调用入口<br/>CLI 或远程操作"] --> B{"是否需要显示窗口"}
    B -->|否| C["rd.session.observe<br/>全主机无窗口 PNG 导出"]
    B -->|是| D["Windows PreviewWindowHost<br/>原生窗口消息循环"]
    D --> E["应用 Framebuffer 几何与缩放"]
    C --> F["RenderService.save_texture_file<br/>选择纹理并写入 PNG"]
    E --> G["预览状态写入 Context Snapshot"]
    F --> H["返回图像元数据与错误信息"]
    G --> I["context.get_snapshot / get_replay_events"]
```

这三条路径共享 RenderDoc replay 上下文和 Texture/Frame API，但对 GUI、GPU 呈现和设备可见性的依赖程度完全不同。

**图表来源**
- [runtime/observation.py:1-30](file://rdc_tool/runtime/observation.py#L1-L30)
- [platform/_windows_preview.py:1-30](file://rdc_tool/platform/_windows_preview.py#L1-L30)
- [platform/preview.py:1-57](file://rdc_tool/platform/preview.py#L1-L57)
- [core/render_service.py:1-30](file://rdc_tool/core/render_service.py#L1-L30)

**章节来源**
- [runtime/observation.py:1-30](file://rdc_tool/runtime/observation.py#L1-L30)
- [platform/preview.py:1-57](file://rdc_tool/platform/preview.py#L1-L57)
- [platform/_windows_preview.py:1-30](file://rdc_tool/platform/_windows_preview.py#L1-L30)
- [core/render_service.py:1-30](file://rdc_tool/core/render_service.py#L1-L30)

## Preview 窗口生命周期

### Windows 原生 preview 窗口

`platform.preview.PreviewWindow` 是一个协议，而 `platform._windows_preview.PreviewWindowHost` 提供 Windows 上的具体实现。其关键设计如下：

- 窗口类在进程内注册一次，并由 `_WNDPROC_REGISTRY` 通过句柄索引到宿主实例。
- 窗口运行在一个独立 daemon 线程上，循环处理 `PeekMessageW`，而不是阻塞主 event loop。
- `start()` 会在首次调用时创建线程；如果已 alive 且已有 `hwnd`，则直接返回现有句柄，避免重复创建窗口。
- `apply_framebuffer_geometry()` 会根据当前工作区尺寸、framebuffer 宽高和 `screen_cap_ratio` 计算客户区大小，并通过 `MoveWindowW` 调整窗口。
- 用户手动拖拽窗口后，框架会标记 `_manual_size_override=True`，避免自动缩放覆盖用户选择。

```mermaid
sequenceDiagram
    participant App as "调用方"
    participant Platform as "platform.preview"
    participant Host as "PreviewWindowHost"
    participant OS as "Win32 消息循环"
    
    App->>Platform: 创建预览窗口
    Platform->>Platform: 检查 host.IS_WINDOWS
    Platform->>Host: new PreviewWindowHost()
    Host->>OS: 启动新线程
    Host->>OS: RegisterClassW / CreateWindowExW
    OS-->>Host: WM_SHOW / 初始消息
    Host-->>App: start() 返回 hwnd
    App->>Host: apply_framebuffer_geometry(frame_width, frame_height)
    Host->>OS: MoveWindowW(根据工作区缩放)
    OS-->>Host: WM_SIZE / WM_ENTERSIZEMOVE / WM_EXITSIZEMOVE
    Host->>Host: 更新 client 与 window 几何
    App->>Host: close(timeout_s)
    Host->>OS: PostMessageWM_CLOSE
    OS-->>Host: WM_DESTROY
    Host-->>App: 后台线程结束
```

**图表来源**
- [platform/_windows_preview.py:100-170](file://rdc_tool/platform/_windows_preview.py#L100-L170)
- [platform/_windows_preview.py:180-350](file://rdc_tool/platform/_windows_preview.py#L180-L350)
- [platform/_windows_preview.py:350-435](file://rdc_tool/platform/_windows_preview.py#L350-L435)
- [platform/preview.py:25-57](file://rdc_tool/platform/preview.py#L25-L57)

### Preview on/off 对当前 session 的影响

从命令入口看：

- `session preview on` 最终调用 `rd.session.open_preview`。
- `session preview off` 最终调用 `rd.session.close_preview`。
- `session preview status` 走的是上下文快照查询流程，用于读取当前 preview 状态，而不是打开或关闭窗口。

因此：

1. **on** 不是普通的状态开关；它会尝试为当前 context 的选中 session 绑定一个原生预览窗口。
2. **off** 才会触发 preview binding 关闭与原生窗口销毁流程。
3. preview 绑定本身是 per-context 的，并不等价于“打开 capture”。
4. 如果在没有有效当前 session 的情况下开启 preview，底层会拒绝非当前 session 或没有可用 session。

需要注意：**preview on/off 控制的是“是否有预览窗口输出当前 session”，而不是“是否启用回放能力”**。observe 是无窗口的；即使 preview unsupported，observe 仍可使用。

**章节来源**
- [cli.py:1164-1177](file://rdc_tool/cli.py#L1164-L1177)
- [operation_definitions.py:2801-2860](file://rdc_tool/operation_definitions.py#L2801-L2860)
- [platform/preview.py:25-57](file://rdc_tool/platform/preview.py#L25-L57)

### `preview_unsupported_platform` 的含义

`platform.preview.preview_window_supported()` 返回 `host.IS_WINDOWS`。若非 Windows，`create_preview_window()` 会抛出 `PreviewWindowUnsupported(host_target)`。

该异常表达的是：**当前主机缺少原生预览窗口实现**。它并不意味着：

- 无法加载 capture；
- 无法开启 replay；
- 无法执行 `rd.session.observe`；
- 无法导出 PNG；
- 无法列举帧或查看 event graph。

这是能力分层设计的核心点：GUI 预览是可选平台能力，headless observation 是更基础的可恢复能力。

**章节来源**
- [platform/preview.py:1-23](file://rdc_tool/platform/preview.py#L1-L23)
- [platform/preview.py:25-43](file://rdc_tool/platform/preview.py#L25-L43)
- [platform/_windows_preview.py:1-30](file://rdc_tool/platform/_windows_preview.py#L1-L30)

## Observe 无窗口像素导出

### 工作机制

`rd.session.observe` 的设计明确说明：**原子地对一个事件应用更改，并导出颜色输出，不使用桌面窗口**。

核心步骤：

1. 解析 `session_id`、`event_id`、`final_output`、`target`、`out_path`。
2. 加载 action index，建立 event-to-ancestor 映射。
3. 若请求 `final_output=true`，则在 action 中查找明确的 Present 动作，并定位 `copyDestination` 指向的唯一 swap-buffer texture。
4. 若未请求 `final_output`，则先尝试按 `target.texture_id`、`target.rt_index` 或首个 color output 匹配；如存在 Present 事件且未被显式替换，会回退到 present 的输出。
5. 调用 `SetFrameEvent(event_id, True)` 切换 replay 位置。
6. 计算输出目标列表，选择要写入 PNG 的 texture。
7. 对于 remote backend，尝试提交远程呈现；本地 backend 则为 `not_applicable`。
8. 调用 `RenderService.save_texture_file(..., output_format="png", output_path=...)`。
9. 如果输出路径为空或零字节，抛出“PNG export did not produce a complete image”。

```mermaid
flowchart TD
    Start["传入 out_path / event_id / final_output / target"] --> Validate["校验路径、event、target"]
    Validate --> FinalFlag{"final_output 已设置？"}
    FinalFlag -->|是| ResolvePresent["查找 Present 中的唯一 SwapBuffer"]
    FinalFlag -->|否| SelectTarget["选择 color output / rt_index / default"]
    ResolvePresent --> SetFrame["SetFrameEvent(event_id)"]
    SelectTarget --> SetFrame
    SetFrame --> ListTargets["_output_target_resource_ids"]
    ListTargets --> MissingCheck{"是否存在颜色输出？"}
    MissingCheck -->|否| NoColor["image_error=missing_target/no_color_output"]
    MissingCheck -->|是| SavePng["RenderService.save_texture_file(PNG)"]
    SavePng --> CompleteCheck{"PNG 存在且非空？"}
    CompleteCheck -->|否| Fail["image_error=export_failure"]
    CompleteCheck -->|是| Success["返回 image_path / width / height"]
```

**图表来源**
- [runtime/observation.py:10-173](file://rdc_tool/runtime/observation.py#L10-L173)

### Final Output Detection

`_final_target` 只接受满足以下条件的事件结果：

- action 具有 Present 标志；
- 存在至少一个 Present；
- `copyDestination` 指向的 resource 同时具备 `TextureCategory.SwapBuffer`；
- 符合描述的 swap-buffer 有且仅有一个。

否则返回 `final_output_unavailable`。这意味着：

- **Final output 检测基于 ReplayDoc metadata，不依赖物理 GPU 已经向显示器绘制了像素。**
- 即使 PNG 生成失败，也不能反推设备 GPU 一定没有渲染出图像；可能只是纹理格式、mip/slice/sample 不可用、readback 失败或磁盘写盘失败。
- 反之，PNG 成功也不保证远端 device presentation 成功——remote presentation 状态独立返回。

**章节来源**
- [runtime/observation.py:10-78](file://rdc_tool/runtime/observation.py#L10-L78)

### Framebuffer 与 `framebuffer_history`

代码库中与“最终输出检测”相关的字段包括：

- `is_final_output`：是否通过 final output 逻辑命中 swap-buffer Present。
- `final_output_error`：final output 解析失败时的结构化原因。
- `targets`：当前事件中可供选择的渲染目标集合。
- `target.target_source`：值来自 “swapchain_present” 或 “event_output”。
- 渲染服务负责纹理保存和 PNG 产物；observe 在成功后使用纹理描述符宽度和高度填充结果。

仓库中没有名为 `framebuffer_history` 的结构化属性进入 observe 返回结构；真正的 framebuffer 相关几何信息属于 preview display state 中的 `framebuffer_extent`，由 `preview_sync.py` 的 display 状态管理。二者用途不同：

| 字段/概念 | 所属模块 | 含义 |
|---|---|---|
| `is_final_output` | observation | 表示是否通过 Present + SwapBuffer 推导最终输出 |
| `final_output_error` | observation | final output 解析失败的错误详情 |
| `targets` | observation | 可选择的纹理输出槽 |
| `display.framebuffer_extent` | preview_sync / live_state | 预览显示用的 framebuffer 宽高 |
| `window_rect` / `client_rect` | windows preview host | Windows 窗口几何快照 |
| `framebuffer_history` | 未在 observe 返回模型中出现 | 文档要求区分此名称与真实字段 |

**章节来源**
- [runtime/observation.py:100-173](file://rdc_tool/runtime/observation.py#L100-L173)
- [runtime/preview_sync.py:250-330](file://rdc_tool/runtime/preview_sync.py#L250-L330)
- [runtime/live_state.py:140-180](file://rdc_tool/runtime/live_state.py#L140-L180)

## Render Service 与 Live State 复用

`RenderService` 封装 RenderDoc 的纹理显示、readback 和像素检查 API，将阻塞调用分派到 replay 线程，从而允许异步调用路径不阻塞 event loop。preview、observe、texture export 都可能间接依赖这一服务。

共同复用关系：

| 组件 | preview 的作用 | observe 的作用 |
|---|---|---|
| `RenderService.save_texture_file` | preview 展示时需要读取帧内容并在预览窗口绘制 | observe 需要将选定的纹理保存为 PNG |
| `Renderdoc API 延迟导入` | 仅在 renderdoc 可用时启用 | 同左 |
| `artifact-store` | preview 通常不需要 artifact persistence | observe 可持久化 PNG 产物 |
| `live_state._render_service` | 由 runtime state 持有全局引用 | 由 observe 使用 |
| `replay_access` | 用于获取 selected context/session/event 相关信息 | 直接设置 frame event、列出 targets |
| `renderdoc_api._offload` | 在远程或阻塞场景下调度 RenderDoc 调用 | 远程呈现时使用 |

重要实现约束：

- RenderDoc Python module 使用延迟导入；不可用时报告缺失，而不是立即失败。
- 所有阻塞 RenderDoc 调用应通过 `native_calls.offload` 或 `_get_rd()._offload` 调度，避免阻塞 async 协程。
- PNG 格式在 `_save_texture_result` 中会检查 result code 是否为 `Succeeded`。

```mermaid
graph TB
    OBS["observe"] --> RA["replay_access"]
    OBS --> RD["renderdoc_api"]
    OBS --> RS["RenderService.save_texture_file"]
    PREVIEW["preview 状态管理"] --> RA
    PREVIEW --> LD["_load_action_index"]
    PREVIEW --> RT["texture event / view binding"]
    RS --> RD
    RS --> FS["文件 IO / artifact store"]
```

**图表来源**
- [runtime/observation.py:60-173](file://rdc_tool/runtime/observation.py#L60-L173)
- [runtime/preview_sync.py:1-60](file://rdc_tool/runtime/preview_sync.py#L1-L60)
- [core/render_service.py:1-80](file://rdc_tool/core/render_service.py#L1-L80)
- [runtime/live_state.py:110-180](file://rdc_tool/runtime/live_state.py#L110-L180)

**章节来源**
- [core/render_service.py:1-30](file://rdc_tool/core/render_service.py#L1-L30)
- [core/render_service.py:300-420](file://rdc_tool/core/render_service.py#L300-L420)
- [runtime/live_state.py:110-180](file://rdc_tool/runtime/live_state.py#L110-L180)
- [runtime/observation.py:100-173](file://rdc_tool/runtime/observation.py#L100-L173)
- [runtime/preview_sync.py:1-80](file://rdc_tool/runtime/preview_sync.py#L1-L80)

## 资源绑定、会话状态与释放语义

### Preview 绑定的数据结构

preview 状态以 `PreviewBinding` 存储在 `RuntimeState.previews` 中。关键字段包括：

| 字段 | 类型 | 含义 |
|---|---|---|
| `context_id` | string | preview 归属的上下文 |
| `host` | platform_preview.PreviewWindow | 原生预览窗口实现 |
| `output` | Any \| None | 底层输出对象 |
| `bound_session_id` | string | preview 绑定的 session id |
| `bound_capture_file_id` | string | preview 绑定的 capture file id |
| `bound_event_id` | int | preview 绑定的事件 |
| `backend` | string | local 或 remote |
| `last_error` | string | 最近错误信息 |
| `display` | dict | 包括 viewport、scissor、effective region、window geometry 等 |
| `updated_at_ms` | timestamp | 预览状态更新时间 |

当上下文清理时，`clear_context` 会调用 `preview_sync._close_preview_binding(context_id)`，然后尝试关闭 session、释放 remote handle，并处理 ADB forward 的清理。

**章节来源**
- [runtime/live_state.py:120-180](file://rdc_tool/runtime/live_state.py#L120-L180)
- [runtime/operations/session.py:140-210](file://rdc_tool/runtime/operations/session.py#L140-L210)

### Capture Close、Replay Close 与 Preview Close

仓库中并没有名为 `capture_close` 或 `replay_close` 的统一函数名出现在 grep 搜索范围内；但生命周期语义由操作定义、上下文清理和 session manager 共同体现：

- `open_replay`：打开 replay session。如果已有相同 capture file 的 replay，返回重用结果；否则清理可能存在的 stale session。
- `stale_session_requires_restart`：如果旧的 replay session 无法关闭，则返回该错误，并给出 recovery steps。
- `clear_context`：关闭 context 下的所有 session，释放 remote handles，并处理可能的远程连接与 ADB forward。
- `close_preview`：关闭 preview binding，销毁原生窗口。

因此，正确的外部行为顺序应是：

1. 停止预览：`close_preview`。
2. 关闭 replay session：通过相应的 session/capture 关闭操作。
3. 关闭 capture handle：如果没有其他 session 引用该 capture。
4. 关闭 context：清理远端句柄、forward 和其他上下文级资源。

**章节来源**
- [runtime/operations/capture.py:150-230](file://rdc_tool/runtime/operations/capture.py#L150-L230)
- [runtime/operations/session.py:110-210](file://rdc_tool/runtime/operations/session.py#L110-L210)
- [operation_definitions.py:2609-2860](file://rdc_tool/operation_definitions.py#L2609-L2860)

### Rebind、Stale Session 与 Recover/Restart

`rebind_count` 和 `recovered_from_session_id` 表明 preview 可能在 session 变化或恢复后进行重新绑定。preview_sync 会为每次 enable/绑定修改生成标准化 payload，包括：

- `enabled`
- `state`
- `bound_session_id`
- `bound_capture_file_id`
- `bound_event_id`
- `recovered_from_session_id`
- `rebind_count`
- `last_error`
- `display`
- `updated_at_ms`

当 open replay 遇到 stale session：

- 先尝试关闭 stale session；
- 如果失败，返回 `stale_session_requires_restart`；
- recovery steps 包含查看 context status、显式关闭 replay、停止 daemon context。

这与 preview 恢复语义不同：preview 可以通过 rebind 恢复到一个新的 live session；但 capture 的 old native handle 如果不释放，可能阻塞 reopen。

**章节来源**
- [runtime/preview_sync.py:1-60](file://rdc_tool/runtime/preview_sync.py#L1-L60)
- [runtime/operations/capture.py:180-230](file://rdc_tool/runtime/operations/capture.py#L180-L230)

### Remote Handle 消费语义

`RemoteHandle` 和 `ConsumedRemoteHandle` 是两个不同的资源形态：

- `RemoteHandle`：表示仍在持有的远端连接资源，包含 session leases、known targets、server info 等。
- `ConsumedRemoteHandle`：表示已被某个 session 消费的资源，记录 `consumed_by_session_id` 和 `consumed_at_ms`。

当 `clear_context` 检测到丢失的远端 session ownership，且远端处于 `expired` 或 `session_owned` 状态时，它会根据 bootstrap 信息校验 ADB forward、device serial、端口和 forward spec，确保资源不会泄漏。

**章节来源**
- [runtime/live_state.py:55-130](file://rdc_tool/runtime/live_state.py#L55-L130)
- [runtime/operations/session.py:140-320](file://rdc_tool/runtime/operations/session.py#L140-L320)

## 错误、局限与平台差异

### Preview 相关错误与局限

| 类别 | 表现 | 可能原因 | 建议处理方式 |
|---|---|---|---|
| `preview_unsupported_platform` | 打开 preview 时抛出能力错误 | 非 Windows 或平台无原生实现 | 改用 headless observe 或迁移到支持平台 |
| 窗口启动失败 | `start()` 超时或运行时错误 | Win32 `CreateWindowExW`、`ShowWindow`、消息循环启动失败 | 检查操作系统、图形子系统权限、进程可见性 |
| 用户关闭窗口 | `on_closed(by_user=True)` | 用户点击关闭按钮 | 上游应将 preview binding 置为 disabled，并更新 last error |
| 用户拖动窗口 | `apply_framebuffer_geometry` 跳过强制缩放 | `_manual_size_override=True` | 不要再次强制 resize，保持用户意图 |
| 无活动 session | preview on/off/status 无效或报错 | 当前上下文没有有效 session | 先 `select_session` 或打开 replay |
| 非当前 session | `open_preview` 被拒绝 | session_id 与当前上下文不一致 | 使用上下文当前 session 或在调用前 select session |

### Observe 相关错误与局限

| 类别 | 表现 | 含义 | 建议处理方式 |
|---|---|---|---|
| `observation_path_invalid` | `out_path` 不是绝对 `.png` | 路径验证失败 | 使用绝对路径并使用 `.png` 后缀 |
| `observation_path_exists` | 输出路径已存在 | 防止复用旧图片 | 删除或换出新路径 |
| `observation_selection_conflict` | 同时提供 `final_output` 和 `event_id`/`target` | 选择冲突 | 二选一 |
| `observation_event_invalid` | `event_id` 不在 capture 中 | 事件过期或不存在 | 重新列举 events 或使用 active event |
| `observation_target_invalid` | `target` 不是 object | 参数类型错误 | 传递有效的纹理或渲染槽 |
| `final_output_unavailable` | Present 找不到唯一 swap-buffer | 捕获不包含期望的呈现资源 | 检查 capture 是否包含 Present，或使用普通 target 选择 |
| `present_output_unavailable` | 局部 present 解析失败 | Present 与目标不匹配 | 使用显式 `target.texture_id` 或 `rt_index` |
| `missing_target` / `no_color_output` | 当前事件无颜色输出 | 该帧可能被 clear 或其他 pass 替代 | 选择一个有 color output 的 event |
| `export_failure` | save_texture_file 抛错或 PNG 为空 | readback/GPU/disk/格式错误 | 单独检查 PNG 文件大小和 render service 日志 |
| `remote_presentation_unsupported` / `unavailable` | 远端呈现不可用 | 远端不支持呈现、设备丢失或呈现失败 | 参考 `remote_display.status` 和 reason |

### PNG 成功不等于 GPU 呈现成功

observe 返回两个维度：

1. **PNG 导出维度**：`image_path`、`width`、`height`、`image_error`。
2. **远端呈现维度**：`remote_display.status`、`sequence`、`reason`。

对于本地 backend，远端呈现是 `not_applicable`；对于远端 backend，呈现成功要求成功的 native GPU 呈现和正 sequence。因此：

- PNG 为空 → 不一定代表设备 GPU 没有输出。
- PNG 成功 → 不一定代表远端 device presentation 成功。
- Presentation unavailable → 可能是 surface cleared、remote presentation 失败或设备不可用。
- Present unsupported → 远端能力不支持呈现，而不是 PNG 编码失败。

### VFS Artifact Export 与观察/预览的关系

VFS artifact export 主要用于读取和导出捕获文件内的虚拟文件系统 artifact，例如中间资源、着色器产物或调试文件。它与 preview/observe 的区别在于：

- VFS artifact export 关注的是“捕获文件中可用的 artifact 文件”。
- observe 关注的是“replay 某一帧后的像素输出”。
- preview 关注的是“在当前 context 中以窗口形式反馈帧几何和内容”。

batch 模式也只允许读取型操作，不允许生命周期写入效果；这进一步强调 observe/export/preview 的副作用层次不同。

**章节来源**
- [runtime/observation.py:30-173](file://rdc_tool/runtime/observation.py#L30-L173)
- [platform/preview.py:25-57](file://rdc_tool/platform/preview.py#L25-L57)
- [platform/_windows_preview.py:350-435](file://rdc_tool/platform/_windows_preview.py#L350-L435)
- [cli_batch.py:1-61](file://rdc_tool/cli_batch.py#L1-L61)

## 兼容性对比表

下表对比 `session.preview`、`session.observe out_path`、VFS artifact export：

| 项目 | `rd.session.open_preview` | `rd.session.observe out_path` | VFS artifact export |
|---|---|---|---|
| **主要目标** | 在宿主平台上打开原生预览窗口，显示当前 session 帧 | 在无桌面窗口环境中导出指定事件的 PNG | 从 capture 的虚拟文件系统中读取/导出 artifact |
| **是否需要图形 UI** | 是，至少在 host 上有原生窗口能力 | 否，头设备即可 | 否 |
| **是否需要 Present 动作** | 通常希望有 Present，但不是严格必需；preview 更多绑定当前帧/输出 | 若 `final_output=true`，必须有唯一的 Present SwapBuffer | 否，依赖 VFS 中的 artifact |
| **目标产物** | 原生预览窗口；窗口几何/标题/区域由 preview state 反映 | 一个全新 `.png` 文件，附带 image_path、width、height | artifact 文件或二进制字节 |
| **平台限制** | 目前仅限 Windows 原生实现；非 Windows 返回 `preview_unsupported_platform` | 通用；remote backend 可能受远端呈现能力影响 | 取决于 capture 内是否包含所需 VFS artifact |
| **性能影响** | 创建窗口、消息循环、几何计算；可能随帧更新绘制 | CPU/GPU readback + PNG 编码 + 磁盘写入；每次调用独立导出 | 读取 capture 中已存在的 artifact，不涉及 frame export |
| **对 session 的生命周期影响** | 绑定/解绑 preview，但不等同于打开/关闭 session | 改变 replay position 并写出图像，可能更新 remote display receipt | 通常是只读 artifact 访问 |
| **远程呈现语义** | 非 preview 的直接主题；预览主要通过窗口显示本地帧 | 远端呈现状态独立于 PNG 导出结果 | 不适用 |
| **典型失败** | 窗口创建失败、platform unsupported、用户关闭窗口、非当前 session | 路径非法、event 不存在、final output unavailable、PNG 为空 | artifact 不存在或 virtual file 不可访问 |
| **推荐用途** | 交互式调试、开发者实时确认帧内容 | 自动化测试、CI、无头导出、比较图像 | 分析 capture 中缓存/中间资源、shader binary、trace data |

**章节来源**
- [operation_definitions.py:2750-2860](file://rdc_tool/operation_definitions.py#L2750-L2860)
- [runtime/observation.py:1-30](file://rdc_tool/runtime/observation.py#L1-L30)
- [platform/preview.py:1-23](file://rdc_tool/platform/preview.py#L1-L23)

## 故障排查指南

### 一、“预览窗口打不开”

**检查顺序：**

1. 是否在 Windows 上运行？非 Windows 必须使用 observe。
2. 当前 context 是否选择了有效 session？
3. 是否是首屏 preview 打开后立即超时？
4. 是否在同一进程中重复创建预览？
5. 用户是否提前关闭了窗口？

**关键判断点：**

- `_ensure_window_class` 失败可能由于 Win32 窗口类注册受限。
- `CreateWindowExW`/`ShowWindow` 失败会导致 startup error。
- 窗口不可见会被主动销毁并报告失败。
- `on_closed(by_user=True)` 说明用户手动关闭，而不是内部 runtime 终止。

### 二、“PNG 已写入，但图像为空或损坏”

**检查顺序：**

1. `out_path.is_file()` 是否为真。
2. `out_path.stat().st_size == 0` 是否为真。
3. 是否正确设置了 `event_id` 或 `final_output`。
4. 所选 event 是否确实有 color output。
5. texture descriptor 的 width、height 是否为零。
6. remote backend 的 `remote_display` 是否为 `unavailable` 或 `unsupported`。

**注意：**  
PNG 生成错误会将已创建的临时 PNG 删除；但如果外层调用方自行创建了输出路径，则需要根据返回结果决定是否保留或忽略该文件。

### 三、“Final Output 不可用”

常见原因：

- capture 中没有任何 Present 动作；
- Present 的 `copyDestination` 不存在；
- Present destination 不是 swap-buffer；
- Present destination 指向多个 texture；
- 指定了普通 event 而非 final output path，但仍希望依赖 present logic；
- 使用了错误的 `event_id`。

**推荐策略：**

- 如果需要 swap-chain final output，只使用 `final_output=true`，不要同时传 `event_id` 或 `target`。
- 如果只需要某一路颜色缓冲，使用 `target.rt_index` 或 `target.texture_id`。
- 如果帧被 clear，expected behavior 是无颜色输出；此时 should choose another event。

### 四、“重复打开 capture 失败：`stale_session_requires_restart`”

这说明历史 replay session 无法正常关闭。应按 recovery steps 操作：

1. 检查 `rdc-tool context status --json`。
2. 显式关闭老 replay。
3. 必要时停止并重启 daemon context。

不要绕过该错误继续 reuse同一个 capture file；因为旧的 native session 持有者可能尚未释放资源。

### 五、“Context cleanup failed”

可能由以下原因导致：

- 无法关闭某个 session；
- 远端句柄断开失败；
- 丢失的远端 session ownership 无法确认；
- ADB forward 不符合 expected identity。

这类错误说明清理过程中部分资源可能仍未释放，应记录完整 cleanup errors，并考虑重启 daemon 或人工确认远端连接。

**章节来源**
- [runtime/observation.py:30-173](file://rdc_tool/runtime/observation.py#L30-L173)
- [platform/_windows_preview.py:350-435](file://rdc_tool/platform/_windows_preview.py#L350-L435)
- [runtime/operations/capture.py:180-230](file://rdc_tool/runtime/operations/capture.py#L180-L230)
- [runtime/operations/session.py:140-320](file://rdc_tool/runtime/operations/session.py#L140-L320)

## 结论

预览、观察和资源释放是 RDC-Tool 中最容易误用的一组能力，因为它们共享 replay 上下文、Texture/Frame API，却处于不同的责任层次：

- `open_preview` 是平台相关的窗口体验，适合交互式调试。
- `observe` 是无窗口、可重复、可批量化处理的像素导出接口，适合自动化。
- VFS artifact export 是另一种只读 artifact 导出路径。
- `final_output` 和 PNG 写入是两个独立的成功维度，不应互相代替证据。
- preview window 的几何缩放和用户交互必须在 Windows native lifecycle 里理解。
- stale session、preview binding、remote handle 和 context cleanup 必须按释放顺序正确处理，以避免资源泄漏或后续打开失败。

维护者在扩展功能时应始终遵循以下原则：

1. 把 GUI 预览能力视为可选平台能力。
2. 把 observe 当作 headless 首选路径。
3. 不要把 PNG 写入成功解释为设备呈现成功。
4. 不要把“打开 preview”当成“打开 capture”。
5. 在所有资源关闭路径中显式处理失败，而不是吞掉异常。