# Texture 数据访问与分析

<cite>
**本文引用的文件**   
- [texture.py](file://rdc_tool/runtime/operations/texture.py)
- [texture_export.py](file://rdc_tool/runtime/texture_export.py)
- [render_service.py](file://rdc_tool/core/render_service.py)
- [tool-reference.md](file://docs/tool-reference.md)
- [tool_catalog.json](file://spec/tool_catalog.json)
- [test_texture_and_shader_event_binding.py](file://tests/test_texture_and_shader_event_binding.py)
- [test_texture_typeless.py](file://tests/test_texture_typeless.py)
</cite>

## 目录
1. [引言](#引言)
2. [项目结构与定位](#项目结构与定位)
3. [核心操作概述](#核心操作概述)
4. [系统架构与组件关系](#系统架构与组件关系)
5. [详细接口参考](#详细接口参考)
6. [事件与纹理绑定、像素读取正确性](#事件与纹理绑定像素读取正确性)
7. [纹理类型、格式、维度与数据布局](#纹理类型格式维度与数据布局)
8. [导出、命名与产物路径](#导出命名与产物路径)
9. [输入字段、返回值与约束表](#输入字段返回值与约束表)
10. [性能、内存与错误处理](#性能内存与错误处理)
11. [典型使用模式](#典型使用模式)
12. [故障诊断建议](#故障诊断建议)
13. [结论](#结论)

## 引言
本文面向需要在 RDC Tool 中读取、分析和导出 GPU 纹理数据的研究者和工程师，围绕 `rd.texture` 中的纹理数据访问能力提供完整参考。重点覆盖：

- 纹理列表与基础身份解析。
- `get_data` / readback 行为、像素数组表示与大对象存储策略。
- `capture_initial` 语义、结构化 texture data 与 event → texture 绑定关系。
- structured vertex data 与 post-transform vertex data 的关系。
- 纹理 view、命名、导出到 PNG/NPZ/BIN 的规则。
- numpy/Pillow/base64 payload 之间的关系。
- 错误模型：not_found、invalid_resource、unsupported_format、pixel_access_failure、stale_session_requires_restart。
- 使用模式：从 event 属性取出纹理，通过 `get_data` 导出为 PNG 或转为分析数组，再对比前后帧。

为避免混淆，需要特别区分两类“结构化数据”：
- **纹理结构化解码**：指对 buffer/StructuredBuffer/顶点缓冲区等按 layout 进行结构化读取的通用工具族，如 `rd.buffer.get_structured_data`。
- **post-transform vertex data（后变换顶点数据）**：位于网格/顶点输出管线，由 `rd.mesh.get_post_transform_data` 读取；它不是普通纹理像素数据的重复封装，而是顶点阶段后的流式顶点记录。

```mermaid
flowchart LR
    A["调用方脚本"] --> B["rdc-tool 命令层"]
    B --> C["Texture 操作分发器<br/>texture.dispatch()"]
    C --> D{"action 类型"}
    D -->|get_data| E["读回原始字节或 numpy 数组"]
    D -->|get_pixel_value| F["单像素查询"]
    D -->|get_region_values| G["区域采样 + npz 存储"]
    D -->|diff/compute_stats| H["两帧/统计计算"]
    D -->|其他|r["向后兼容分支"]
    E --> I["artifact-store 或 base64"]
    F --> J["truth metadata"]
    G --> K["region.npz + stats"]
    H --> L["metrics"]
```

[无图表来源，因为此图用于表达总体思路]

## 项目结构与定位
本节聚焦与 Texture 相关的主要源码位置：

- `rdc_tool/runtime/operations/texture.py`：暴露 `rd.texture.*` 操作的异步 dispatch 入口，处理参数校验、event 恢复、像素/区域直读、结果打包。
- `rdc_tool/runtime/texture_export.py`：统一纹理导出路径；把 channels、flip_y、remap、subresource、推荐格式、文件名命名和 artifact_path 逻辑集中在一个导出层。
- `rdc_tool/core/render_service.py`：headless render/readback service；负责与 RenderDoc API 交互、将阻塞调用 offload 到 replay 线程、编码 PNG/JPG/EXR/HDR/Raw。
- `docs/tool-reference.md`：自动生成文本参考；`rd.texture.get_data`、`rd.export.texture`、`rd.mesh.get_post_transform_data` 等在该文档中有正式说明。
- `spec/tool_catalog.json`：catalog 源；声明了 129 个工具及 8 个 texture group entry，是参考文档与执行契约的来源。

**Section sources**
- [texture.py:1-80](file://rdc_tool/runtime/operations/texture.py#L1-L80)
- [texture_export.py:1-120](file://rdc_tool/runtime/texture_export.py#L1-L120)
- [render_service.py:1-60](file://rdc_tool/core/render_service.py#L1-L60)
- [tool-reference.md:1-30](file://docs/tool-reference.md#L1-L30)
- [tool_catalog.json:1-20](file://spec/tool_catalog.json#L1-L20)

## 核心操作概述
`rd.texture` 提供的关键能力可归纳为：

| 类别 | 操作或能力 | 用途 | 主要产物 |
|---|---|---|---|
| 直接像素读取 | `get_pixel_value` | 获取单个像素坐标下的值 | 标量 pixel + truth metadata |
| 区域数值读取 | `get_region_values` | 按矩形取样并返回采样数组或 npz artifact | pixels/numpy list + stats + values_path |
| 全部纹理数据 | `get_data` | 取回整个 subresource，支持 numeric/raw 与 base64/output_path | bytes 或 npz；可选 inline base64、artifact_path/saved_path |
| 直方图 | `get_histogram` | 对选择 channel 做分箱统计 | histogram dict |
| 比较/统计 | `diff` / `compute_stats` | 双纹理形状对比、均值方差等 | metrics/stats |
| 可视化输出 | `render_overlay` | 基于某个 event + source texture 生成展示截图 | image artifact + image_mapping |
| 导出 API | `rd.export.texture` | 以目标图像格式保存纹理 | artifact_path + meta + saved_path |
| 结构化缓冲顶点 | `rd.buffer.get_structured_data` | StructuredBuffer/SSBO/顶点缓存的结构化解释 | elements/projections |
| 后变换顶点 | `rd.mesh.get_post_transform_data` | VS/GS 后变换顶点输出窗口 | vertex_rows + index_window |

其中，用户最常用的主流程是：

1. 打开 capture/replay。
2. 用 `rd.event.get_active` 或 `rd.event.set_active` 确定 event。
3. 从 event 描述中拿到关联纹理 `texture_id`。
4. 调用 `rd.texture.get_data` 得到字节、stats、dimensions 或 npz。
5. 需要小体积时启用 `as_base64`；大图优先写 `output_path` 或通过 artifact_store。
6. 如需图像预览，使用 `render_overlay` 或 `rd.export.texture`。

**Section sources**
- [tool-reference.md:1-40](file://docs/tool-reference.md#L1-L40)
- [tool_catalog.json:6815-7121](file://spec/tool_catalog.json#L6815-L7121)

## 系统架构与组件关系

```mermaid
graph TB
    Client["调用方进程<br/>Python/CLI/Agent"] --> Dispatch["texture.dispatch()<br/>参数校验与失败包装"]
    Dispatch --> Reuse["捕获状态上下文<br/>_read_at_capture_state"]
    Reuse --> EnsureEvent["_ensure_event(session_id, event_id)"]
    EnsureEvent --> ReplayAccess["_resolve_texture_id/_get_controller"]
    ReplayAccess --> ReadArray["render_service.read_texture_array"]
    ReadArray --> Offload["native_calls.offload<br/>阻塞渲染驱动读写"]
    Offload --> EncodeOrSave["保存为 bytes/<br/>base64 或 artifact-store"]
    Client --> Export["rd.export.texture"]
    Export --> RenderService["RenderService.render/save_texture_file"]
    RenderService --> Display["TextureDisplay + ReadbackOutputTexture"]
    Display --> Encoder["Pillow/imageio<br/>PNG/JPEG/EXR/HDR"]
    Encoder --> Artifact["artifact_store<br/>临时文件 + 摘要"]
```

**图示来源**
- [texture.py:10-120](file://rdc_tool/runtime/operations/texture.py#L10-L120)
- [texture_export.py:1-200](file://rdc_tool/runtime/texture_export.py#L1-L200)
- [render_service.py:1-200](file://rdc_tool/core/render_service.py#L1-L200)

**Section sources**
- [texture.py:10-120](file://rdc_tool/runtime/operations/texture.py#L10-L120)
- [render_service.py:61-150](file://rdc_tool/core/render_service.py#L61-L150)
- [texture_export.py:140-220](file://rdc_tool/runtime/texture_export.py#L140-L220)

## 详细接口参考

### `rd.texture.get_data`
`get_data` 是一个通用的纹理子资源读回入口，其核心职责是把渲染驱动中的原始纹理数据转成 Python 侧可用的字节或 numpy 容器。

#### 输入关键字段
| 字段 | 必需 | 含义 | 默认或规则 |
|---|---:|---|---|
| `session_id` | 是 | 活跃的 replay session id | 字符串 |
| `texture_id` | 是 | 纹理资源标识；通常是事件属性中的 resource ID | 字符串或原生ResourceId |
| `subresource` | 否 | subresource 视图 | `mip`、`slice`、`sample`，默认都为 0 |
| `representation` | 否 | 读取表示 | `"numeric"` 或 `"raw"`；缺省一般走 numeric |
| `as_base64` | 否 | 是否内联返回 base64 | false；大于 1 MiB 时会拒绝 |
| `output_path` | 否 | 直接写入目标文件路径 | 不填时写入 artifact_store |
| `channel` | 参考后续章节 | 部分上层导出流程会解析；`get_data` 当前主要关注 representation | — |
| `format` | 参考后续章节 | 导出侧 format；`get_data` 的 direct 路径主要依赖纹理自身 descriptor | — |
| `box` | 参考后续章节 | 通常属于更上层的 region/export 组合语义；`get_data` 内部按 subresource 和 region 组织读取 | — |

**注意：** `get_data` 在 `_guarded_texture_dispatch` 内部还定义了一个私有辅助 `read_array(texture_id, subresource, *, event_id, region)`，这表明该模块同时支持更精细的区域访问语义，但公开 `get_data` 对外只显式接收 `subresource`；若需要 box/rect 区域，应优先使用 `get_region_values` 或由更高层 export 组合。

#### 输出字段
`get_data` 返回成功信封中包含如下关键字段：

| 字段 | 含义 |
|---|---|
| `texture_id` | 解析后的纹理 resourceId，字符串形式 |
| `byte_size` | 读回的原始字节数 |
| `width` | 对应 mip 级别下的宽度 |
| `height` | 对应 mip 级别下的高度 |
| `format` | 原始纹理格式，来自 descriptor |
| `content_kind` | `"texture_readback_container"` 表示 numeric npz；`"texture_raw_bytes"` 表示 raw |
| `container_format` | `"npz"` 或 `"raw"` |
| `base64` | 仅当 `as_base64=true` 且大小不超过限制时存在 |
| `artifact_path` | 非内联时 artifact 持久化路径 |
| `saved_path` | 若显式指定 `output_path`，也写入实际保存路径 |
| `target_metadata` | 包含 `texture_id`、`subresource`、`region` |
| `stats` | texture readback 统计（取决于 backend 实现） |

#### Numeric vs Raw
- `numeric`：底层先通过 render service 解码为 numpy 多维数组，再用 `numpy.savez_compressed(pixels=...)` 压入 `BytesIO`，最后作为 npz artifact 存储。
- `raw`：直接从驱动层取回 raw texture bytes；适用于希望跳过中间 dtype 转换的场景，例如后续自行转换为 Pillow 或其他图像处理库的数据。

```mermaid
sequenceDiagram
    participant Call as "调用者"
    participant Disp as "texture.dispatch"
    participant State as "_read_at_capture_state"
    participant RD as "RenderDoc controller"
    participant Store as "artifact_store"

    Call->>Disp: "get_data(...)"
    Disp->>State: "按 session_id/texture_id/event_id 定位"
    State->>RD: "GetTextures / GetTextureData"
    RD-->>State: "descriptor + bytes"
    alt "as_base64 且大小 ≤ 1MiB"
        State-->>Call: "含 base64 的成功响应"
    else "有 output_path"
        State->>Store: "写二进制文件"
        Store-->>Call: "artifact_path/saved_path"
    else "写入 artifact"
        State->>Store: "存 npz 或 raw"
        Store-->>Call: "artifact_path"
    end
```

**图示来源**
- [texture.py:45-140](file://rdc_tool/runtime/operations/texture.py#L45-L140)

#### 大纹理内联限制
代码明确检测：

> 如果内联 base64 的请求长度超过 1 MiB（1048576 字节），返回输出预算超限错误。

这意味着对大型纹理不应使用 `as_base64=true`；应当优先：

- 设置 `output_path` 写出本地文件；
- 或者接受默认 artifact-store 路径，随后用 artifact URI/路径读取。

**Section sources**
- [texture.py:45-140](file://rdc_tool/runtime/operations/texture.py#L45-L140)

### `get_region_values` / `get_histogram` / `get_pixel_value`
这三个接口分别对应不同粒度的像素访问。

| 接口 | 最小输入 | 输出重点 | 约束 |
|---|---|---|---|
| `get_pixel_value` | `texture_id`、`x`、`y` | `pixel`、`resolved_event_id`、`target_metadata` | `stride/as_type` 不直接使用；value type 由 `as_type` 控制 float/uint/int |
| `get_region_values` | `texture_id`、`rect` | `values` 或 `values_path`、`stats` | `stride≥1`；`as_type` 可为 `float`、`uint`、`int`；非有限浮点数无法转为整数 |
| `get_histogram` | `texture_id` | `histogram` dict per channel | `bins>0`、channels ∈ {"r","g","b","a"}、range[min,max] 有效、样本有限 |

`get_region_values` 内部会把 ndarray 按 stride 间隔采样，并把最终数据存入 `.npz` artifact；只有在样本数量 ≤ 256 时才以 JSON 列表形式返回 `values`，否则返回 `values_status="omitted_limit"`。

**Section sources**
- [texture.py:140-185](file://rdc_tool/runtime/operations/texture.py#L140-L185)
- [texture.py:201-240](file://rdc_tool/runtime/operations/texture.py#L201-L240)

### `diff` 与 `compute_stats`
- `diff` 要求两个 textures 的解码形状一致，都是三维数组且非空，且两个 sample 都必须是有限数值。
- 指标包括 `mse`、`max_abs`、`psnr`、`identical`、`psnr_peak`、`psnr_status`。
- `compute_stats` 基于 sampled stride 的数组计算统计信息，并通过 `_sampled_texture_stats` 更新。

这两个操作都适合前后帧对比、回归检查、动画差异监控。

**Section sources**
- [texture.py:242-441](file://rdc_tool/runtime/operations/texture.py#L242-L441)

### `rd.export.texture`
`rd.export.texture` 不直接返回像素数组，而是把纹理保存到磁盘上的图像文件或 raw 资源，并返回 artifact path、meta、以及可能的 `saved_path`。它会：

1. 根据 texture descriptor、binding names 与别名组装 name info。
2. 根据纹理属性推荐可用格式。
3. 尝试通过 display-controlled 导出路径或底层 SaveTexture/raw 导出。
4. 如果编码器降级，返回 `format_error`。

这个 API 更适合“导出一张能打开的图”，而不是“继续做 numpy 计算”。

**Section sources**
- [tool-reference.md:540-600](file://docs/tool-reference.md#L540-L600)
- [texture_export.py:220-420](file://rdc_tool/runtime/texture_export.py#L220-L420)
- [tool_catalog.json:2717-2800](file://spec/tool_catalog.json#L2717-L2800)

### 列表与基础身份：资源探查
虽然本参考聚焦 Texture，但与 `texture_id` 最常配合的是资源列表或 identity inventory。`tool_catalog.json` 表明有一个工具能够列出 `texture/buffer/descriptor-store` 资源行，并在 `kind=all` 时返回完整的身份清单。这样可以在不知道 exact resource id 的情况下，通过名称、event、绑定名或资源类型找到正确的 `texture_id`。

**Section sources**
- [tool_catalog.json:4926-4968](file://spec/tool_catalog.json#L4926-L4968)

## 事件与纹理绑定、像素读取正确性
这是 Texture 数据访问中最容易出错的部分。`rdc-tool` 的核心设计要点如下：

1. 每个 `get_*` 类纹理读取都会先从当前 session 中确认 active event，必要时恢复到调用者请求的 `event_id`。
2. 纹理资源需要通过 `_resolve_texture_id` 解析。
3. 如果底层 decode 失败，dispatch 会尝试恢复原始 active event；若还原失败，返回 `texture_readback_restore_failed`。
4. 如果 restore 成功但格式本身不支持，则返回 `texture_readback_decode_failed`，category 标记为 capability，并建议改用 `rd.texture.get_pixel_value` 或 `rd.export.texture`。

这一语义可通过测试验证：当 readback 抛出 `TextureDecodeError` 时，active event 会被恢复到初始值，并且错误详情包含 `replay_state_restored` 与 `restored_event_id`。

```mermaid
sequenceDiagram
    participant Caller as "调用者"
    participant TD as "TextureDispatch"
    participant RA as "replay_access"
    participant RS as "render_service"
    participant TS as "truth_matrix"

    Caller->>TD: "get_data/get_region_values/..."
    TD->>RA: "_ensure_event(session,event_id)"
    TD->>RS: "read_texture_array(...)"
    RS-->>TD: "TextureDecodeError"
    TD->>RA: "检查原 active event 是否仍可恢复"
    alt "无法恢复"
        TD-->>Caller: "texture_readback_restore_failed"
    else "已恢复"
        TD-->>Caller: "texture_readback_decode_failed<br/>suggested: get_pixel_value / export.texture"
    end
```

**图示来源**
- [texture.py:15-40](file://rdc_tool/runtime/operations/texture.py#L15-L40)
- [test_texture_typeless.py:95-146](file://tests/test_texture_typeless.py#L95-L146)

**Section sources**
- [texture.py:10-40](file://rdc_tool/runtime/operations/texture.py#L10-L40)
- [test_texture_and_shader_event_binding.py:90-180](file://tests/test_texture_and_shader_event_binding.py#L90-L180)

## 纹理类型、格式、维度与数据布局

### 纹理维度和 Subresource
纹理读取使用的 subresource 视图包含：

- `mip`：mipmap 层级；宽度/高度按 `width >> mip` 缩放。
- `slice`：纹理数组层或 3D texture 切片。
- `sample`：多重采样 (MSAA) 样本编号。

`get_data` 中对 descriptor 做了范围校验，非法 mip/slice/sample 会返回 invalid subresource 语义的错误。这体现了底层对纹理维度边界的尊重。

**Section sources**
- [texture.py:72-100](file://rdc_tool/runtime/operations/texture.py#L72-L100)

### Format、Channel 与 Channel 可见性
- 纹理自身有一个 `format`，来源于渲染后端或捕获元数据。
- `get_data` 返回的 `format` 字段反映底层 texture descriptor 格式。
- 导出层 `channels` 可以配置 r/g/b/a 通道的可见性与翻转策略；这些属于“显示映射”控制，常用于 `rd.export.texture` 或 overlay 预览，不代表物理纹理一定只有三个通道。
- `get_histogram` 的 channel 参数只允许 `r`、`g`、`b`、`a`，并对解码后数组的第三维做索引校验；如果纹理格式无法解码为三维 channel array，会返回 layout unsupported。

### Typeless 与 View 格式的交互
Typeless 纹理是关键边界：同一资源既可以是 “typeless”，也可以通过不同 view 被解释为 UNORM、UINT、FLOAT 等。

`test_texture_typeless.py` 覆盖了两种重要场景：

1. 当 bound view 是可识别的类型格式（例如 `UNORM`）时：区域读取会按 view 格式解码。
2. 当没有 bound view 或 view 未知时：像素值保留为原始无符号整型，并提供解读说明。

`get_region_values` 和 `get_pixel_history` 在 structuring path 中通过 view 或 compType 决定颜色值是按 float RGBA 还是原始 uint 呈现。

**Section sources**
- [test_texture_typeless.py:1-95](file://tests/test_texture_typeless.py#L1-L95)

### 像素布局与 Numpy/Pillow/base64 的关系
- 底层 Readback 输出通常被建模为 width × height × channels 的多维像素缓冲。
- `numeric` 表示法使用 `np.savez_compressed(pixels=...)` 将 numpy 数组序列化到 bytes，并最终成为 npz artifact；加载后可用 `numpy.load(file).arrays()` 或 `dict` key `pixels` 取值。
- `raw` 表示法保留原始字节，适合交给 Pillow 或其他库重新解释宽高、通道数和数据类型。
- `as_base64` 是对原始字节流的 ASCII 编码，适合短数据通过 JSON payload 直接消费，但不适合大纹理。

需要注意：Pillow 主要用于 JPEG/PNG/EXR/HDR 等外部图像编码；内部的 numeric path 主要使用 numpy。二者不是同一个 pipeline：

- `render_service._encode_image` 使用 Pillow/imageio 编码为 PNG/JPG/EXR/HDR。
- `texture.get_data(numeric)` 使用 numpy+npz。
- `texture.get_data(raw)` 使用 driver 原始 texture bytes。

**Section sources**
- [texture.py:50-120](file://rdc_tool/runtime/operations/texture.py#L50-L120)
- [render_service.py:170-250](file://rdc_tool/core/render_service.py#L170-L250)

## 导出、命名与产物路径

### Artifact 与 output_path
| 情形 | 产物路径 |
|---|---|
| 未提供 `output_path` | 写入 artifact store，并返回 `artifact_path` |
| 提供 `output_path` | 写入该路径，并返回 `artifact_path` 与 `saved_path` |
| `as_base64=true` 且 ≤ 1 MiB | 不在目录写文件，payload 中出现 `base64` |
| `as_base64=true` 且 > 1 MiB | 报错 `output_budget_exceeded` |

对于 `get_data(numeric)`，artifact MIME 是 `application/x-npz`；`raw` 是 `application/octet-stream`。

### Image 导出格式
`rd.export.texture` 支持的文件格式包含 PNG、JPEG、EXR、HDR、DDS、TGA、BMP、RAW 等，具体可用性受 RenderDoc 后端影响。当显示映射、频道过滤或 remap 参数被使用时，仅支持 `png`、`jpg`、`exr`、`hdr` 等少数图像编码格式。

导出失败时的降级信息会包含：

- `requested_format`
- `actual_format`
- `artifact_path`
- `reason` 通常为 encoder fell back to different format

### 纹理命名与 Naming Info
导出和 overlay 过程中会使用 texture naming 工具，把以下信息拼接为人类可读的 name stem：

- texture resource id
- 资源描述中的名称（如果存在）
- event 绑定的 binding names
- runtime aliases

这使自动化脚本可以把抽象 `ResourceId::xxx` 转换成更具可观测性的产物名，例如 `ev{event_id}_{name_stem}_{width}x{height}` 这类 token。

**Section sources**
- [texture_export.py:300-420](file://rdc_tool/runtime/texture_export.py#L300-L420)
- [tool-reference.md:520-600](file://docs/tool-reference.md#L520-L600)

## 输入字段、返回值与约束表

### `rd.texture.get_data`
| 分类 | 字段 | 说明 |
|---|---|---|
| 输入 | `session_id` | replay session id |
| 输入 | `texture_id` | 纹理资源 id；可从 event 属性中提取 |
| 输入 | `subresource.mip` | mipmap level，默认 0 |
| 输入 | `subresource.slice` | 数组/层，默认 0 |
| 输入 | `subresource.sample` | MSAA sample，默认 0 |
| 输入 | `representation` | `"numeric"` 或 `"raw"` |
| 输入 | `as_base64` | 内联 base64；默认 false |
| 输入 | `output_path` | 二进制或 npz 目标路径 |
| 返回值 | `texture_id` | 解析后的纹理 id |
| 返回值 | `width` | mip 级别的宽 |
| 返回值 | `height` | mip 级别的高 |
| 返回值 | `format` | 原始纹理格式 |
| 返回值 | `byte_size` | 原始字节长度 |
| 返回值 | `base64` | 内联 payload |
| 返回值 | `artifact_path` | artifact 存储地址 |
| 返回值 | `saved_path` | 显式 output_path 的结果路径 |
| 返回值 | `target_metadata.subresource` | 实际使用的子资源视图 |
| 返回值 | `content_kind/container_format` | 数据容器形态 |

### `rd.texture.get_region_values`
| 分类 | 字段 | 说明 |
|---|---|---|
| 输入 | `rect.x/y/w/h` | 矩形区域 |
| 输入 | `stride` | 行/列采样步长，必须 ≥ 1 |
| 输入 | `as_type` | `"float"`、`"uint"` 或 `"int"` |
| 输入 | `event_id` | 可选择 event |
| 返回值 | `values` | 小规模时可内联数组列表 |
| 返回值 | `values_path` | 大型结果 npz artifact |
| 返回值 | `stats` | 采样后统计 |
| 返回值 | `resolved_event_id` | 实际读取的 event |

### `rd.texture.compute_stats`
| 分类 | 字段 | 说明 |
|---|---|---|
| 输入 | `texture_id` | 纹理 id |
| 输入 | `stride` | 正采样步长 |
| 输入 | `event_id` | 可选 event |
| 返回值 | `stats` | 含事件信息的统计结构 |
| 返回值 | `resolved_event_id` | 实际读取 event |

### `rd.texture.diff`
| 分类 | 字段 | 说明 |
|---|---|---|
| 输入 | `tex_a.texture_id` | 纹理 A |
| 输入 | `tex_b.texture_id` | 纹理 B |
| 输入 | `metric` | `"mse"`、`"max_abs"`、`"psnr"` |
| 返回值 | `diff` | 各指标结果 |
| 返回值 | `event_a/event_b` | 参与比较的两个 event |

### `rd.buffer.get_structured_data`
| 分类 | 字段 | 说明 |
|---|---|---|
| 输入 | `buffer_id` | 缓冲区 id |
| 输入 | `layout` | stride 与 fields 的结构化布局 |
| 输入 | `offset/count/max_elements/size` | 读区与数量控制 |
| 返回值 | `data.elements` | 结构化元素列表 |
| 返回值 | `artifacts/meta/projections` | 中间产物与投影信息 |

### `rd.mesh.get_post_transform_data`
| 分类 | 字段 | 说明 |
|---|---|---|
| 输入 | `stage` | `"vs"` 或 `"gs"` |
| 输入 | `view_index` | 多选框或多视图 view 序号 |
| 输入 | `first_index/index_count` | 索引窗口 |
| 输入 | `max_vertices` | 最大顶点行数 |
| 返回值 | `vertex_rows` | 后变换顶点行 |
| 返回值 | `index_window` | native index、映射、restart、truncated 证据 |
| 说明 | 不适用 | 这不是纹理像素 data；它是 VS/GS 输出的 stream-zero 顶点记录 |

**Section sources**
- [tool-reference.md:1-200](file://docs/tool-reference.md#L1-L200)
- [tool_catalog.json:7027-7544](file://spec/tool_catalog.json#L7027-L7544)

## 性能、内存与错误处理

### 阻塞性与成本
`render_service` 的注释明确指出：所有阻塞的 RenderDoc 调用都会通过 `native_calls.offload` 分派到 replay 线程，避免阻塞 async event loop。但“异步调度不等于免费”：

- GPU readback 通常触发 driver 同步或重映射。
- 大纹理可能消耗大量 CPU、GPU VRAM、系统内存和网络带宽（如果是远程 replay）。
- `get_data(numeric)` 还会额外创建 numpy 数组与压缩后的 npz。
- `as_base64` 会产生约 33% 体积膨胀，因此只建议短 payload。

### 内存与 JSON 体积约束
- 纹理 readback inline base64 限制为 1 MiB；超过则必须使用 `output_path` 或 artifact_store。
- `get_region_values` 中 numpy 数组仅在 size ≤ 256 时以 `values` 列表形式嵌入；更大结果进入 values_path。
- 对于全局纹理 diff 或跨帧对比，尽量先在低分辨率 mip 或小 region 上验证算法，再扩大范围。

### 错误类型速查
| 错误 | 来源 | 含义 | 建议 |
|---|---|---|---|
| `not_found` | `_offload(GetTextures)` 找不到纹理 descriptor | 指定纹理在当前快照不可见 | 检查 texture_id 是否为该 event 的资源 id |
| `invalid_resource` | `_resolve_resource_id`/`_resolve_texture_id` | 传入的纹理标识无效 | 检查 session/event 是否正确 |
| `unsupported_format` / `texture_readback_decode_failed` | `TextureDecodeError` 或后端不支持该纹理格式 | pixel access 不能安全解码 | 改调 `get_pixel_value`、`export.texture` 或导出 PNG 观察 |
| `pixel_access_failure` | 像素级 API 调用失败 | 通常是 driver/backend 层面错误 | 查看 category 与 details 中的 stage；必要时重启会话 |
| `stale_session_requires_restart` | `rd.capture.open_replay` stale session | 回放 session 失效需重启 | 关闭并重新打开 capture/session |

**Section sources**
- [render_service.py:1-30](file://rdc_tool/core/render_service.py#L1-L30)
- [texture.py:15-40](file://rdc_tool/runtime/operations/texture.py#L15-L40)
- [tool-reference.md:40-120](file://docs/tool-reference.md#L40-L120)

## 典型使用模式

### 模式一：通过 event 属性获取纹理并导出 PNG
适用场景：快速确认某一 draw call 或 frame 对应的纹理内容。

步骤：
1. 调用 `rd.capture.open_file` 和 `rd.capture.open_replay`。
2. 调用 `rd.event.get_active`，获得当前 event id。
3. 通过 event 相关资源探查拿到纹理 `texture_id`。
4. 调用 `rd.texture.get_data`，设置 `representation="raw"`，并指定 `output_path`。
5. 如果需要可直接看到的图片，再调用 `rd.export.texture`，设置 `file_format="png"`。

注意：若只需要调试截图，`render_overlay` 也可以从 final output 或指定 source texture 生成 png。

### 模式二：`get_data` 转为 numpy 分析数组
适用场景：前后帧差异分析、PSNR/MSE 比较、异常像素检测。

步骤：
1. 先用 `get_data(representation="numeric")` 得到 npz artifact。
2. 用 numpy 读取 `pixels` 数组。
3. 根据纹理 `format` 和 `channels` 判断数据是否已经是 float 区间或需要缩放。
4. 使用 `rd.texture.diff` 或直接计算差值。
5. 如果某 mip/channel 支持不佳，退回 raw 字节或单像素/小区域读回。

### 模式三：对比前后帧变化
适用场景：动画稳定性、着色器替换、材质修复验证。

步骤：
1. 分别切换到前帧 event 和后帧 event。
2. 对同一 `texture_id` + `subresource` 调用 `get_data(numeric)`。
3. 使用 `rd.texture.diff` 得到 mse、max_abs、psnr。
4. 若 psnr 无限或 identical=true，表示数值完全相等；否则结合直方图 `get_histogram` 分析分布变化。

### 模式四：structured data 与 post-transform vertex data 的区别
| 目的 | 工具 | 数据来源 |
|---|---|---|
| 解释 StructuredBuffer/SSBO/顶点缓冲区内容 | `rd.buffer.get_structured_data` | buffer memory |
| 解释 VS/GS 后变换顶点输出 | `rd.mesh.get_post_transform_data` | post-transform vertex stream |
| 读出纹理像素 | `rd.texture.get_data` / `get_region_values` | gpu texture readback |

这三者虽然都可能出现在“mesh 分析”话题里，但纹理 `texture_id` 不是 vertex stream 的直接等价物。

**Section sources**
- [texture.py:100-441](file://rdc_tool/runtime/operations/texture.py#L100-L441)
- [tool-reference.md:1-200](file://docs/tool-reference.md#L1-L200)
- [test_texture_and_shader_event_binding.py:120-180](file://tests/test_texture_and_shader_event_binding.py#L120-L180)

## 故障诊断建议
遇到问题时，可按以下顺序排查：

1. **确认 session 状态**：如果不是首次连接，确认是否存在 `stale_session_requires_restart`；遇到旧 session 清理失败时，必须关闭并重新打开 capture/session。
2. **确认 event 是否正确**：纹理属于某个 draw call 或 event，必须保证读取时处于同帧上下文。可先用 `rd.event.get_active` 确认。
3. **确认 texture_id 是否真实绑定**：使用资源列表工具或 `_get_texture_descriptor` 等效查询确认该 id 在 event 中存在。
4. **先试像素级访问**：如果整体 readback 失败，优先使用 `get_pixel_value`；如果能成功，说明只是格式或 subresource 支持问题。
5. **导出为 PNG**：若 `get_data` 报 unsupported_format，优先导出图像文件来确认肉眼可见的问题。
6. **检查 mip/slice/sample 范围**：多 mip/3D/array/MSAA 纹理很容易越界。
7. **避免内联大纹理**：base64 限制 1 MiB，应该用 `output_path` 或 artifact。
8. **注意 channel 与 dtype 语义**：typeless 纹理在没有绑定 view 时，值是原始 unsigned integer，不要当成归一化 float。

**Section sources**
- [test_texture_typeless.py:95-146](file://tests/test_texture_typeless.py#L95-L146)
- [test_texture_and_shader_event_binding.py:90-180](file://tests/test_texture_and_shader_event_binding.py#L90-L180)

## 结论
Texture 数据访问并不是简单的“读一张图”；它的正确性建立在五个层次之上：

1. **Session 生命周期**：必须通过 `open_file` 和 `open_replay` 建立有效的 replay session。
2. **Event 绑定**：纹理是 event 上下文中的资源，event → texture 绑定直接影响 readback 语义。
3. **Resource Identity**：texture_id 必须真实存在于所选 event 上下文中。
4. **Format、Dimension 与 Subresource**：mip、slice、sample 与底层 format 共同决定像素布局。
5. **Payload 模型**：raw 字节、base64、npz、外部图像格式各有适用场景。

正确使用方式是以 event 为锚点，先确认纹理身份，再按需选择像素级、区域级、全尺寸 raw、numeric 或导出 PNG；对大纹理禁用内联 base64，对不支持 format 回退到逐像素或图像导出。这样既能保证数据正确性，又能控制内存与 JSON 体积风险。