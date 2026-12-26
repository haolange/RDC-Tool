# Buffer、Mesh 与二进制数据访问

<cite>
**本文引用的文件 **
- [rdc_tool/runtime/operations/buffer.py](file://rdc_tool/runtime/operations/buffer.py)
- [rdc_tool/runtime/operations/mesh.py](file://rdc_tool/runtime/operations/mesh.py)
- [rdc_tool/core/mesh_data.py](file://rdc_tool/core/mesh_data.py)
- [docs/tool-reference.md](file://docs/tool-reference.md)
- [rdc_tool/utils/artifact_store.py](file://rdc_tool/utils/artifact_store.py)
- [tests/test_mesh_data.py](file://tests/test_mesh_data.py)
</cite>

## 目录
1. [引言](#引言)
2. [项目结构与职责边界](#项目结构与职责边界)
3. [核心组件总览](#核心组件总览)
4. [Buffer 数据访问参考](#buffer-数据访问参考)
5. [Mesh 数据访问参考](#mesh-数据访问参考)
6. [数据表示选择指南](#数据表示选择指南)
7. [序列化大小与带宽成本](#序列化大小与带宽成本)
8. [调试流程](#调试流程)
9. [常见错误与诊断](#常见错误与诊断)
10. [依赖关系分析](#依赖关系分析)
11. [性能建议](#性能建议)
12. [结论](#结论)

## 引言
本说明聚焦 `rd.buffer.*` 与 `rd.mesh.*` 工具在捕获回放场景中对原始字节和顶点索引数据的访问方式。内容覆盖：
- Buffer 的字节范围读取、结构化字段解码、模式搜索。
- Mesh 的绘制调用输入、VS/GS 后变换输出、原生 index window 切片。
- raw bytes、structured_data、mesh projection 的选择条件。
- offset、length、stride、format 约束及二进制序列化的成本。
- 从事件到 buffer、mesh、pipeline/input layout 的诊断顺序。
- 常见问题如 invalid_resource、out_of_range、format_mismatch、too_large、replay not ready 的定位方法。

## 项目结构与职责边界
本项目将缓冲区和网格能力拆为两层：
- 运行时操作层负责解析请求、校验参数、定位 replay controller、读取资源，并返回统一信封结构。
- 核心处理层负责根据 RenderDoc API 提取输入布局、顶点值、拓扑、后变换 mesh 对象和 shader 反射。

```mermaid
graph TB
    Client["调用方<br/>CLI 或上层逻辑"] --> Ops_Buffer["缓冲区操作<br/>runtime/operations/buffer.py"]
    Client --> Ops_Mesh["网格操作<br/>runtime/operations/mesh.py"]
    Ops_Buffer --> ReadAccess["回放读取<br/>replay_access / renderdoc_api"]
    Ops_Mesh --> ReadAccess
    Ops_Mesh --> CoreMesh["核心网格逻辑<br/>core/mesh_data.py"]
    Ops_Buffer --> Export["纹理/导出协调<br/>texture_export"]
    Ops_Buffer --> Artifact["Artifact 存储<br/>utils/artifact_store.py"]
    Ops_Mesh --> ToolRef["工具参考文档<br/>docs/tool-reference.md"]
```

图表来源
- [rdc_tool/runtime/operations/buffer.py:1-145](file://rdc_tool/runtime/operations/buffer.py#L1-L145)
- [rdc_tool/runtime/operations/mesh.py:1-177](file://rdc_tool/runtime/operations/mesh.py#L1-L177)
- [rdc_tool/core/mesh_data.py:1-232](file://rdc_tool/core/mesh_data.py#L1-L232)
- [rdc_tool/utils/artifact_store.py:1-200](file://rdc_tool/utils/artifact_store.py#L1-L200)
- [docs/tool-reference.md:24-85](file://docs/tool-reference.md#L24-L85)

章节来源
- [docs/tool-reference.md:1-85](file://docs/tool-reference.md#L1-L85)

## 核心组件总览
| 组件 | 主要职责 | 关键行为 |
|---|---|---|
| `rdc_tool/runtime/operations/buffer.py` | 定义 `rd.buffer.get_data`、`search_pattern`、`get_structured_data` | 验证 session、buffer、offset/size；支持 base64、本地输出、artifact store；按 stride 解释 struct |
| `rdc_tool/runtime/operations/mesh.py` | 定义 mesh 配置、post-transform 数据、index 解码 | 绑定 event、snapshot pipeline、读取 VS/GS output、处理 native MeshFormat 窗口 |
| `rdc_tool/core/mesh_data.py` | 顶点输入解码、OBJ 生成、后变换 vertex/index 窗口校验 | 校验顶点 format、stride、instance rate、vertex 绑定和索引界内 |
| `rdc_tool/utils/artifact_store.py` | 基于 SHA256 的内容寻址二进制存储 | 去重、分片路径、URI 引用、流式文件写入 |
| `docs/tool-reference.md` | 生成的工具契约 | 明确参数、返回值、错误类别、范围与影响 |
| `tests/test_mesh_data.py` | 格式、窗口、Vulkan 输出签名等测试 | 暴露 stride、format、window bounds、unbounded size 的行为边界 |

章节来源
- [rdc_tool/runtime/operations/buffer.py:1-145](file://rdc_tool/runtime/operations/buffer.py#L1-L145)
- [rdc_tool/runtime/operations/mesh.py:1-177](file://rdc_tool/runtime/operations/mesh.py#L1-L177)
- [rdc_tool/core/mesh_data.py:1-232](file://rdc_tool/core/mesh_data.py#L1-L232)
- [rdc_tool/utils/artifact_store.py:1-200](file://rdc_tool/utils/artifact_store.py#L1-L200)
- [docs/tool-reference.md:24-85](file://docs/tool-reference.md#L24-L85)
- [tests/test_mesh_data.py:1-200](file://tests/test_mesh_data.py#L1-L200)

## Buffer 数据访问参考

### 支持的 action
| Action | 输入要点 | 输出语义 |
|---|---|---|
| `rd.buffer.get_data` | `session_id`、`buffer_id`、可选 `offset`、`size`、`as_base64`、`output_path`、state 相关参数 | 返回 `byte_size`、`buffer_id`、`base64` 或 artifact/output_path |
| `rd.buffer.search_pattern` | `pattern`（字符串 hex 列表） | 匹配偏移列表，可限最大结果数 |
| `rd.buffer.get_structured_data` | 带 `fields`、`stride`、可选 `count`/`max_elements` 的 `layout` | 按元素和字段解码出的结构体数组 |

### 资源身份与绑定
- `buffer_id` 先通过 `session_id` 映射到实际渲染资源 ID。
- 若无法解析到已存在的 buffer descriptor，会返回 `resource_not_found`。
- buffer 的实际长度来自描述符的 `length`，而不是任意传入的大小。
- 因此，“invalid resource”本质上是资源未建立关联、生命周期不存在或 lookup miss。

```mermaid
sequenceDiagram
    participant U as "调用方"
    participant B as "Buffer 操作"
    participant R as "Replay 控制器"
    participant D as "RenderDoc API"
    participant A as "Artifact Store"

    U->>B: "rd.buffer.get_data(session_id, buffer_id, offset, size)"
    B->>R: "解析 resource id"
    R-->>B: "resourceId"
    B->>D: "查询所有 buffer 描述符"
    D-->>B: "descriptor with length"
    B->>B: "校验 offset/size 不超过 length"
    alt "需要 base64 且数据超过限制"
        B-->>U: "输出预算不足"
    else "正常读取"
        B->>D: "GetBufferData(resourceId, offset, expected)"
        D-->>B: "原始字节"
        opt "base64"
            B-->>U: "包含 base64"
        end
        opt "未请求 base64"
            B->>A: "写入 artifact store"
            A-->>B: "artifact URI/path"
            B-->>U: "返回 artifact_path"
        end
    end
```

图表来源
- [rdc_tool/runtime/operations/buffer.py:1-145](file://rdc_tool/runtime/operations/buffer.py#L1-L145)
- [rdc_tool/utils/artifact_store.py:1-200](file://rdc_tool/utils/artifact_store.py#L1-L200)

### 字节数据与 range 访问
- 默认读回的是 `bytes`。
- 当 `size` 为空时，默认计算 `length - offset`。
- 任何负 `offset` 或 `offset + size > length` 都视为超出资源范围。
- 如果底层返回的字节长度不等于预期长度，则报告不完整读取。
- 使用 `output_path` 时会直接把二进制写入该路径。
- 不指定 base64 也不指定 output_path 时，数据进入内存中的 artifact store，并返回 artifact path。

### base64 与 artifact payload
- `as_base64=true` 时，响应直接包含 ASCII base64 文本。
- 实现中显式限制 inline base64 数据大小不超过 1 MiB。
- 不启用 base64 时，大二进制数据应通过 artifact path 获取，以避免 JSON payload 膨胀。

### structured_data 布局
- `layout.stride` 必须为正。
- 每个 field 有 `name`、`type`、可选 `offset`、`count`。
- 支持的字段类型包括 `u32`、`i32`、`f32`、`u16`、`i16`、`u8`、`i8`。
- `field.offset + size * count` 不能超过一个元素的 `stride`。
- `count` 控制希望解码的元素个数，但会被 `max_elements` 上限限制。
- 这适用于 StructuredBuffer、SSBO 或以固定 stride 组织的顶点/索引型字节块。

```mermaid
flowchart TD
    Start["结构化数据解码入口"] --> CheckStride["检查 stride 是否为正整数"]
    CheckStride --> StrideOK{"stride 有效？"}
    StrideOK -->|否| ErrorStride["返回 validation_error"]
    StrideOK -->|是| LoopElements["循环最多 max_elements 个元素"]
    LoopElements --> ElementOffset["计算当前元素基础偏移"]
    ElementOffset --> BoundsCheck{"基础偏移 + stride <= 数据长度？"}
    BoundsCheck -->|否| EndTruncated["结束循环；已到达尾部"]
    BoundsCheck -->|是| Fields["逐个字段解析 name/type/offset/count"]
    Fields --> FieldBounds{"字段范围不超 stride？"}
    FieldBounds -->|否| ErrorField["返回 structured field exceeds stride"]
    FieldBounds --> Decode["按小端格式 unpack 值"]
    Decode --> NextElement["继续下一个元素"]
    EndTruncated --> Result["返回 elements 列表"]
    ErrorStride --> Result
    ErrorField --> Result
```

图表来源
- [rdc_tool/runtime/operations/buffer.py:1-145](file://rdc_tool/runtime/operations/buffer.py#L1-L145)

章节来源
- [rdc_tool/runtime/operations/buffer.py:1-145](file://rdc_tool/runtime/operations/buffer.py#L1-L145)
- [docs/tool-reference.md:24-85](file://docs/tool-reference.md#L24-L85)

## Mesh 数据访问参考

### 支持的 mesh action
| Action | 用途 |
|---|---|
| `rd.mesh.get_drawcall_mesh_config` | 按 draw event 重建顶点/索引输入：topology、bindings、vertex input、indexed 状态和原始坐标空间值 |
| `rd.mesh.get_post_transform_data` | 按 VS 或 GS stage 拉取后变换 vertex data，可附加 index window |
| `rd.mesh.decode_index_data` | 使用 `rd.buffer.get_data` 解码指定 index buffer 的 u16/u32 index 列表 |

### mesh config：绘制调用输入
`get_drawcall_mesh_config` 的工作流程如下：
1. 校验 session_id，并通过 event_id 确定目标 draw call。
2. 通过 pipeline service 抓取 pipeline snapshot。
3. 从 controller 取出顶点输入、管线绑定的 vertex buffer 和 index buffer。
4. 按实例数和顶点头语义拉取原始顶点输入行。
5. 位置、法线、UV 只根据语义名称做有限匹配；其他语义标记为 unsupported。

```mermaid
sequenceDiagram
    participant U as "调用方"
    participant M as "Mesh 操作"
    participant P as "Pipeline Snapshot"
    participant C as "Replay Controller"
    participant RD as "RenderDoc API"

    U->>M: "get_drawcall_mesh_config(event_id, instance)"
    M->>P: "snapshot_pipeline(session_id, event_id)"
    P-->>M: "topology/bindings"
    M->>RD: "vertex_input(controller, rd, event_id, instance, max_vertices)"
    RD-->>C: "遍历 actions、读取 IB/VB"
    C-->>RD: "顶点字节数据和 indexed index 数据"
    RD-->>M: "vertex_rows, attributes, layout, topology"
    M-->>U: "mesh_config"
```

图表来源
- [rdc_tool/runtime/operations/mesh.py:1-177](file://rdc_tool/runtime/operations/mesh.py#L1-L177)
- [rdc_tool/core/mesh_data.py:1-232](file://rdc_tool/core/mesh_data.py#L1-L232)

#### Vertex Input 关键约束
- 顶点属性必须存在于 `inputs.used` 的集合中。
- `byteOffset + componentSize` 不得超过 vertex buffer stride。
- 若 `perInstance` 为真，instance rate 必须大于 0。
- 最终地址会加上 `action.instanceOffset`，并按 per-instance step 计算。
- 如果顶点 buffer 未绑定、format 不支持或值非有限数，对应属性会降级为 unsupported。

章节来源
- [rdc_tool/runtime/operations/mesh.py:1-177](file://rdc_tool/runtime/operations/mesh.py#L1-L177)
- [rdc_tool/core/mesh_data.py:1-232](file://rdc_tool/core/mesh_data.py#L1-L232)
- [tests/test_mesh_data.py:1-200](file://tests/test_mesh_data.py#L1-L200)

### Post-transform vertex data：VS / GS 输出
`get_post_transform_data` 读取的是渲染管线输出缓冲区的原始顶点数据，不是 shader 输入的推测值。

关键分支：
- 当 stage 为 vs 或 gs 时才允许处理。
- 如果顶点资源 ID 无效，说明该 draw 没有可用的 post-transform 顶点资源。
- 对 GS stage，还可能因未绑定几何着色器而显式报告“无 shader 绑定”。
- 对 VS stage，若无可用资源，会返回不可用原因与 mesh_format，但不会把输入属性当作真实输出。
- vertex_stride 必须为正，vertex_size 不能为负。
- 若不请求 index window，则按整块或 `max_vertices` 限制读取 vertex buffer。
- 如果读取不完整且不是 unbounded view，返回失败。

#### Index window：原生 MeshFormat 子集读取
当同时提供 `first_index` 和 `index_count` 时：
- stage 必须是 vs。
- `index_count` 取值范围为 1 到 4096。
- `max_vertices` 取值范围为 1 到 256。
- 若 mesh 有 index resource，则 index stride 只能为 1、2 或 4。
- 读取的 index 数量与顶点行数受 window 限制。
- 每个被引用 vertex 的输出行只保留一次，即使 index 重复。
- 如果 index 值为 restart primitive marker，vertex_index 可为 null。
- 窗口模式的完整性仅针对请求范围判断；draw 本身是否完整仍由 truncated 反映。

```mermaid
flowchart TD
    Start["get_post_transform_data(stage, first_index?, index_count?)"] --> StageCheck{"stage 是 vs 或 gs？"}
    StageCheck -->|否| ErrStage["validation_error"]
    StageCheck --> WindowArgs{"是否请求 index window？"}
    WindowArgs -->|是| VsOnly{"stage 是否为 vs？"}
    VsOnly -->|否| ErrVs["validation_error：index window 要求 VS"]
    VsOnly --> ValidateWindow["校验 first_index、index_count、max_vertices"]
    WindowArgs -->|否| FetchMesh["调用 GetPostVSData 或 GS 阶段接口"]
    ValidateWindow --> FetchMesh
    FetchMesh --> HasResource{"vertexResourceId 是否有效？"}
    HasResource -->|否| Unavailable["post_transform_unavailable 或 stage bound 信息"]
    HasResource -->|是| LayoutOK{"stride>0 且 size>=0？"}
    LayoutOK -->|否| InvalidLayout["invalid layout / unavailable"]
    LayoutOK --> MaybeWindow{"是否请求 index window？"}
    MaybeWindow -->|是| ReadWindow["读取原生 index + referenced vertices"]
    MaybeWindow -->|否| ReadVertex["按 vertexByteOffset + readSize 读取原始数据"]
    ReadWindow --> BuildRows["生成顶点输出行 + 窗口映射"]
    ReadVertex --> Rows["构建 vertex_rows"]
    BuildRows --> Outputs["尝试通过 reflection 推断 outputs"]
    Rows --> Outputs
    Outputs --> Result["返回 mesh_data、truncated、attributes、outputs"]
```

图表来源
- [rdc_tool/runtime/operations/mesh.py:1-177](file://rdc_tool/runtime/operations/mesh.py#L1-L177)
- [rdc_tool/core/mesh_data.py:201-232](file://rdc_tool/core/mesh_data.py#L201-L232)

章节来源
- [rdc_tool/runtime/operations/mesh.py:1-177](file://rdc_tool/runtime/operations/mesh.py#L1-L177)
- [rdc_tool/core/mesh_data.py:1-232](file://rdc_tool/core/mesh_data.py#L1-L232)
- [tests/test_mesh_data.py:150-363](file://tests/test_mesh_data.py#L150-L363)

## 数据表示选择指南

### 何时使用 raw bytes
适合以下场景：
- 只想确认某个 buffer 的二进制内容是否存在 magic number、padding 或特定字节模式。
- 需要把数据写到磁盘，避免通过 JSON 传输大 blob。
- 不确定 GPU 数据类型布局，应先拿到原始字节再离线分析。
- 调用 `rd.buffer.get_data`，并省略 `as_base64`，让系统返回 artifact path。

### 何时使用 structured_data
适合以下场景：
- Buffer 由应用以固定 stride 组织成结构体数组。
- 已知字段名、类型、偏移和 count。
- 希望直接得到 Python 数值，而不自己解析 base64。
- 典型用途：StructuredBuffer、SSBO、uniform array 或对齐后的顶点常量缓存。

约束重点：
- stride 必须等于一个元素在 GPU/CPU layout 下的字节宽度。
- 字段偏移不得越出单个元素范围。
- 数据类型必须属于内置类型映射；未知扩展类型不会被自动猜测。

### 何时使用 mesh projection
分为两类：

#### drawcall mesh config
用于检查绘制调用使用了哪些 VB/IB、primitive topology、顶点/索引 offset、base vertex、instanceCount 和每 attribute 的 binding。  
适合问题：为什么某个顶点颜色不对、哪个 shader input semantic 被驱动绑定。

#### post-transform mesh data
用于检查 VS 或 GS 输出的顶点数据。  
适合问题：顶点坐标是否正确转换、position/system value 是否落在 stream zero、Vulkan/D3D11/D3D12 的 packing 是否符合 shader 反射。

不建议在没有 shader 反射或 layout 证明的情况下，把 POSITION、TEXCOORD、NORMAL 语义随意互推。代码只接受明确的输入语义或经反射确证的输出位置/变量名。

章节来源
- [rdc_tool/runtime/operations/buffer.py:1-145](file://rdc_tool/runtime/operations/buffer.py#L1-L145)
- [rdc_tool/runtime/operations/mesh.py:1-177](file://rdc_tool/runtime/operations/mesh.py#L1-L177)
- [docs/tool-reference.md:24-85](file://docs/tool-reference.md#L24-L85)

## 序列化大小与带宽成本

### Buffer 操作
| 场景 | 二进制成本 | 传输成本 |
|---|---|---|
| 默认 `get_data` | 原始字节写入 artifact；内存中可能保留副本以便存储 | JSON response 只携带 artifact path，开销很小 |
| `as_base64=true` | 原始字节编码为 ASCII base64 | 体积增大约三分之一；同时仍有原字节临时存在 |
| `output_path` 指定 | 写磁盘，不走 JSON payload | 零网络 payload |
| `search_pattern` | pattern 通常很小 | 返回偏移列表 |
| `get_structured_data` | 返回解析后的结构化 JSON；每个元素、字段、数值都会进入 response | 随 element × fields × components 增长 |

### Base64 限制
实现中限制 inline base64 不超过 1 MiB 的期望读取数据。  
这意味着：
- 不要对大型 buffer 或大批 vertex 打开 `as_base64`。
- 若需要大 buffer 内容，优先使用 `output_path` 或默认 artifact。
- 若只需要一部分，务必缩小 offset/size。

### Artifact Store 存储模型
ArtifactStore 对传入的字节数据计算 SHA256，并以两级分片目录存储：
- key 是 SHA256。
- 路径形式类似 `<root>/<sha256[:2]>/<sha256[2:4]>/<sha256>`。
- 相同内容的 binary 不会重复写入。
- `store_file` 对流式文件使用 64 KiB 分块读写。

这使二进制数据可以跨调用、跨任务去重，但对每次新内容仍需产生完整哈希、写入磁盘。

```mermaid
flowchart TD
    In["raw bytes 或文件"] --> Hash["计算 SHA256"]
    Hash --> ShardedPath["形成分片路径"]
    ShardedPath --> Exists{"磁盘已存在？"}
    Exists -->|是| Skip["跳过写入"]
    Exists -->|否| Write["原子写入临时文件后 rename"]
    Write --> Ref["返回 ArtifactRef：<br/>URI、sha256、mime、bytes"]
```

图表来源
- [rdc_tool/utils/artifact_store.py:1-200](file://rdc_tool/utils/artifact_store.py#L1-L200)

### 带宽估算建议
假设单次批量查询需要 N 条记录，每条记录的 vertex count 为 V，每条顶点占 B 字节：
- 若全部 base64 拉入 JSON，传输量约为 `N × V × B × 4/3`，再加上 JSON overhead。
- 使用 artifact 存储时，JSON 只携带 metadata；后续按需读取 artifact。
- 使用 index window 时，可只读取被 index 引用的顶点行；窗口顶点数最多 256，且索引和顶点联合读取也应有 1 MiB 级别的整体考虑。

章节来源
- [rdc_tool/runtime/operations/buffer.py:1-145](file://rdc_tool/runtime/operations/buffer.py#L1-L145)
- [rdc_tool/utils/artifact_store.py:1-200](file://rdc_tool/utils/artifact_store.py#L1-L200)

## 调试流程
推荐按照“从上下文到原始字节，再到解析语义”的顺序排查。

### 通用步骤
1. 使用 `rd.event.get_active` 或已知 `event_id` 确定调用的帧与事件。
2. 若检查输入语义，使用 `rd.mesh.get_drawcall_mesh_config`：
   - 查看 topology、bindings、vertex input layout。
   - 检查 position/normal/uv 的 semantic 是否唯一且 present。
3. 若检查 GPU 输出，使用 `rd.mesh.get_post_transform_data`：
   - 选择 stage=vs 或 gs。
   - 对大 mesh 设置合理的 `max_vertices`。
   - 若只关心少量顶点，使用 `first_index` 和 `index_count`。
4. 如果 mesh data 不完整，切换到 `rd.buffer.get_data`：
   - 用 resource identity 和 buffer 描述的 byteOffset/byteStride/byteSize 重新构造范围。
   - 先把原始字节保存到 file 或 artifact，再以结构化或十六进制工具分析。
5. 对照 pipeline/input layout：
   - 确认 buffer slot、stride、byteOffset 与 shader input semantic 一致。
   - 对 post-transform 数据，还要看 stream、location、systemValue、componentCount、alignment。

```mermaid
flowchart TD
    Evt["确认事件"] --> Config["查 mesh 配置"]
    Config --> InputsOK{"输入布局合理？"}
    InputsOK -->|否| FixInputs["修复 VB/IB、stride、semantic、binding"]
    InputsOK -->|是| TransformOK{"需要检查 transform 输出？"}
    TransformOK -->|否| Pattern["用 search_pattern 或 get_structured_data 验证 buffer"]
    TransformOK -->|是| PostVS["查 VS/GS post-transform data"]
    PostVS --> WindowOK{"Index window 能覆盖目标顶点？"}
    WindowOK -->|是| Analyze["分析 row、attributes、outputs"]
    WindowOK -->|否| RawBytes["用 buffer.get_data 拉取原始字节"]
    Pattern --> Done["定位格式 mismatch 或 padding"]
    Analyze --> Done
    RawBytes --> Done
```

章节来源
- [rdc_tool/runtime/operations/mesh.py:1-177](file://rdc_tool/runtime/operations/mesh.py#L1-L177)
- [rdc_tool/core/mesh_data.py:1-232](file://rdc_tool/core/mesh_data.py#L1-L232)
- [rdc_tool/runtime/operations/buffer.py:1-145](file://rdc_tool/runtime/operations/buffer.py#L1-L145)

## 常见错误与诊断

| 错误现象 | 含义 | 根因线索 | 处置 |
|---|---|---|---|
| invalid_resource / resource_not_found | buffer 或 resource identity 无法找到 | `buffer_id` 未解析、capture 中没有该 descriptor | 确认 session、打开 capture/replay；核对 buffer 的 resource identity |
| out_of_range / validation_error | offset/size/stride 越界 | `offset < 0` 或 `offset+expected > length`，或 stride/field 越界 | 使用 buffer descriptor 的 length/stride/bindingOffset 重新计算 range |
| format_mismatch | struct type 不支持或 vertex format 无法解码 | structured_data 的 field type 不在映射；vertex attribute 的类型/分量不支持 | 确认 CPU/GPU layout 使用的类型；必要时退回 raw bytes 分析 |
| too_large / output_budget_exceeded | inline base64 超过 1 MiB | 请求作为 base64 的数据太大 | 改用 artifact_path 或缩小 size；避免在所有 batch query 中无差别 base64 拉取 |
| replay not ready / missing event | 无法定位事件或未处于正确 replay 上下文 | 未确保 active event 或 event_id 对应作用域 | 先确保 open_replay 成功；使用 set_active 或 ensure_event |
| mesh_post_transform_unavailable | VS/GS 没有可读取的后变换资源 | 渲染平台不支持、draw 不输出、stage 无 shader | 检查 stage、shader 绑定、API 能力；回到 input mesh config 验证 |
| mesh_input_failed | vertex input 解析失败 | 索引越界、缺少输入语义、截断、格式异常 | 检查 indexed 状态、vertex_count、truncated、attribute status |
| incomplete readback | 底层读回的字节数小于预期 | driver/readback 只返回了部分 | 不重试前先看是否触发了 unbounded size；确认范围正确 |
| unsupported (vertex input/post-transform outputs) | 无法自动解释语义或 layout | 语义歧义、非标准 stream/rate/location、reflection 缺失 | 先用 raw bytes；对 Vulkan/D3D11/D3D12 需确认 reflection 有效 |

特别说明：
- “invalid_resource”在 Buffer API 中对应 `resource_not_found`。
- “out_of_range”对应缓冲区范围验证失败。
- “format_mismatch”通常发生在 structured_data 字段类型或 vertex format 不被内部映射接受。
- “too_large”对应 inline base64 限制。
- “replay not ready”涉及尚未进入可用 replay 上下文或缺少有效 event。

章节来源
- [rdc_tool/runtime/operations/buffer.py:1-145](file://rdc_tool/runtime/operations/buffer.py#L1-L145)
- [rdc_tool/runtime/operations/mesh.py:1-177](file://rdc_tool/runtime/operations/mesh.py#L1-L177)
- [rdc_tool/core/mesh_data.py:1-232](file://rdc_tool/core/mesh_data.py#L1-L232)
- [docs/tool-reference.md:24-85](file://docs/tool-reference.md#L24-L85)

## 依赖关系分析

```mermaid
classDiagram
    class BufferOperation {
        +dispatch(action, args)
        +get_data()
        +search_pattern()
        +get_structured_data()
    }

    class MeshOperation {
        +dispatch(action, args)
        +get_drawcall_mesh_config()
        +get_post_transform_data()
        +decode_index_data()
    }

    class MeshDataCore {
        +vertex_input()
        +input_obj()
        +read_post_transform_window()
        +validate_post_transform_window()
        +decode_format()
    }

    class ArtifactStore {
        +store(data, mime, suffix, meta)
        +store_file(path, mime, suffix, meta)
    }

    class TextureExport {
        +_mesh_format_payload(mesh)
        +_mesh_vertex_rows(raw, stride, max_vertices)
        +_export_buffer_file(...)
        +_export_mesh_file(...)
    }

    BufferOperation --> MeshOperation : "decode_index_data 复用"
    MeshOperation --> MeshDataCore : "vertex_input / window"
    BufferOperation --> TextureExport : "read_at_capture_state / export"
    BufferOperation --> ArtifactStore : "存储二进制"
```

图表来源
- [rdc_tool/runtime/operations/buffer.py:1-145](file://rdc_tool/runtime/operations/buffer.py#L1-L145)
- [rdc_tool/runtime/operations/mesh.py:1-177](file://rdc_tool/runtime/operations/mesh.py#L1-L177)
- [rdc_tool/core/mesh_data.py:1-232](file://rdc_tool/core/mesh_data.py#L1-L232)
- [rdc_tool/utils/artifact_store.py:1-200](file://rdc_tool/utils/artifact_store.py#L1-L200)

## 性能建议

1. **不要在 batch query 中无差别拉取大 buffer。**
   - 优先缩小 offset/size。
   - 只在确实需要 JSON 嵌入数据时使用 `as_base64`。
   - 对大对象使用 artifact store 或 output_path。

2. **对 mesh 输出限定顶点数。**
   - 使用 `max_vertices` 控制拉取顶点行数。
   - 对 post-transform 数据，未证明的 native unbounded size 要主动限制，防止全量复制。

3. **使用 index window 做增量分析。**
   - 只提供 `first_index` 和 `index_count`，让系统只读取相关 index 及对应输出行。
   - 注意 window 的最大 index_count 和 max_vertices 上限。

4. **先查 context/snapshot，再拉数据。**
   - 通过 pipeline snapshot 和 vertex input layout 缩小 range。
   - 确认 stride、format、stream、location、rate 后再决定是否 decode_structured 或 decode_post_transform。

5. **重视 artifact store 的去重优势。**
   - 相同二进制只会存一次。
   - 批量导出多个 buffer 时，artifacts 可以避免重复网络和网络侧序列化负载。

6. **区分 input 与 output。**
   - Input mesh config 是 shader 输入空间；不保证经过顶点/几何着色器的投影。
   - Post-transform 数据是输出空间；不能反过来当成输入。

章节来源
- [rdc_tool/runtime/operations/buffer.py:1-145](file://rdc_tool/runtime/operations/buffer.py#L1-L145)
- [rdc_tool/runtime/operations/mesh.py:1-177](file://rdc_tool/runtime/operations/mesh.py#L1-L177)
- [rdc_tool/core/mesh_data.py:1-232](file://rdc_tool/core/mesh_data.py#L1-L232)
- [rdc_tool/utils/artifact_store.py:1-200](file://rdc_tool/utils/artifact_store.py#L1-L200)

## 结论
`rd.buffer.*` 和 `rd.mesh.*` 的共同原则是：**先在上下文中定位资源，再在已知 layout 下最小化读取，最后才进行二进制解析。**

- Buffer 操作以 `length` 为准约束 range，以 stride 为准约束 structured layout，以 base64 预算控制在线传输大小。
- Mesh 操作区分 draw-input 与 VS/GS output；只有带可证格式的 input semantic 或 shader reflection 时才给出高级投影。
- 对于大对象，artifact store 和文件输出比 JSON base64 更合适。
- 调试时应遵循 event → pipeline/input layout → mesh/config → buffer/raw bytes → structured 或 indexed mesh 的顺序，逐步缩小故障范围。