# Artifact Store 与导出报告

<cite>
**本文引用的文件**   
- [artifact_store.py](file://rdc_tool/utils/artifact_store.py)
- [models.py](file://rdc_tool/models.py)
- [live_state.py](file://rdc_tool/runtime/live_state.py)
- [artifact_payloads.py](file://rdc_tool/runtime/artifact_payloads.py)
- [export.py](file://rdc_tool/runtime/operations/export.py)
- [texture.py](file://rdc_tool/runtime/operations/texture.py)
- [buffer.py](file://rdc_tool/runtime/operations/buffer.py)
- [pipeline.py](file://rdc_tool/runtime/operations/pipeline.py)
- [capture.py](file://rdc_tool/runtime/operations/capture.py)
- [session-model.md](file://docs/session-model.md)
- [agent-integration.md](file://docs/agent-integration.md)
- [public-contract.md](file://docs/public-contract.md)
</cite>

## 目录

1. [引言](#引言)
2. [项目结构](#项目结构)
3. [核心组件](#核心组件)
4. [架构总览](#架构总览)
5. [详细组件分析](#详细组件分析)
6. [依赖关系分析](#依赖关系分析)
7. [性能注意事项](#性能注意事项)
8. [故障排查指南](#故障排查指南)
9. [结论](#结论)

## 引言

RDC-Tool 的输出不是“当前运行时产生的任意文件”，而是分层明确的产物：

| 类别 | 典型示例 | 是否属于 release artifact |
|---|---|---|
| 捕获输入 | `.rdc` 捕获文件、应用二进制、资源包 | 通常是生产证据或构建输入，但必须与回放会话绑定 |
| 中间运行时状态 | daemon/context 状态、worker 日志、临时 replay buffer、replay session 内部缓存 | debug evidence，不应作为发布产物 |
| 诊断导出 | texture bin、shader 反汇编、framebuffer PNG、JSON textdump | diagnostic export；用于排障或局部验证 |
| Artifact store item | 基于 SHA-256 的内容寻址 blob | 可复用的诊断或证据载体，需由 consumer 保留策略决定 |
| Agent 工作产物 | report、archive、CI artifacts、截图与 trace | automation pipeline 最终证据 |
| Release binary | 应用 APK、可执行文件或平台原生产物 | 最终 release artifact，通常不等于诊断导出 |

消费者最关键的判断是：**导出成功并不等于设备呈现成功；debug evidence 不等同于 release proof**。Agent 应只引用经过显式导出并进入 artifact store 的产物，且必须区分 .rdc 本地回放能力、PNG 观察路径和远程设备最终呈现。

## 项目结构

Artifact Store 与导出相关代码集中在 `rdc_tool/utils/artifact_store.py`、`rdc_tool/runtime/artifact_payloads.py` 与 `runtime/operations/*` 系列操作文件中；生命周期、上下文、daemon、worker、回放会话与预览模型在 `docs/session-model.md` 中描述；对外结果信封、错误分类与边界在 `docs/public-contract.md` 与 `docs/agent-integration.md` 声明。

```mermaid
graph TB
    Operator["导出与资源操作<br/>export/texture/buffer/shader/pipeline"]
    ArtifactsUtil["Artifact payloads<br/>写入 saved_path / artifact_path"]
    Store["ArtifactStore CAS<br/>sha256 分片存储"]
    Models["ArtfactRef<br/>URI / sha256 / mime / bytes / meta"]
    LiveState["Live state<br/>_artifact_store 引用"]
    Docs["文档契约<br/>会话 / Agent / 公共契约"]

    Operator --> ArtifactsUtil
    ArtifactsUtil --> Store
    Store --> Models
    Operator --> LiveState
    Docs --> Operator
    Docs --> LiveState
```

**图示来源**
- [artifact_store.py:1-200](file://rdc_tool/utils/artifact_store.py#L1-L200)
- [artifact_payloads.py:1-65](file://rdc_tool/runtime/artifact_payloads.py#L1-L65)
- [models.py:1-200](file://rdc_tool/models.py#L1-L200)
- [live_state.py:171-176](file://rdc_tool/runtime/live_state.py#L171-L176)

## 核心组件

### Artifact Store 模型

`ArtifactStore` 实现内容寻址存储：

- **持久化位置**：由构造时传入的根目录 `root` 决定；首次写入会递归创建目录。
- **命名约定**：每个 blob 使用 SHA-256 十六进制摘要作为文件名，并按两级前缀组织为 `<store_root>/<sha[:2]>/<sha[2:4]>/<sha>`。这样避免单目录下对象过多。
- **URI 引用**：通过 `rdc-tool://artifacts/{2}:{2}/` 形式表示，consumer 不应把它当作普通 HTTP URL，而应按约定解码 `sha256` 并从 artifact store 根解析实际文件。
- **元数据**：每次写入返回 `ArtifactRef`，包含 `uri`、`sha256`、`mime`、`bytes` 以及 `meta`（包括可选 `suffix` 和服务器记录时间 `stored_ts`）。
- **去重**：同一 `sha256` 不会重复写入；已存在则跳过 IO。
- **原子写保护**：写入临时文件后 `rename`，失败时清理 `.tmp`，防止损坏的 partial object。
- **列表与清理**：`list_artifacts` 扫描所有非 `.tmp` 文件并按修改时间倒序排序；`cleanup_artifacts` 支持按年龄阈值、路径前缀和最大总字节数删除，适合自动化任务周期性维护。
- **生命周期建议**：
  - 短期任务：可在任务结束后根据 `older_than_ms` 清理。
  - CI evidence：保留完整 store 或按 build id 前缀归档，不要在导出后立即清理。
  - 并行隔离：每个 daemon context 建议使用独立的 store root，避免不同任务的 hash 冲突语义不清；虽然 hash 本身可去重，但 metadata、prefix 清理策略可能跨任务互扰。

**Section sources**
- [artifact_store.py:1-60](file://rdc_tool/utils/artifact_store.py#L1-L60)
- [artifact_store.py:61-180](file://rdc_tool/utils/artifact_store.py#L61-L180)
- [artifact_store.py:201-321](file://rdc_tool/utils/artifact_store.py#L201-L321)
- [models.py:70-90](file://rdc_tool/models.py#L70-L90)

### ArtifactRef 与 JSON artifacts 字段

`ArtifactRef` 是 artifact store 的内存描述：

| 字段 | 含义 | Consumer 用途 |
|---|---|---|
| `uri` | `rdc-tool://.../sha256` 引用 | 便于人类或上层系统统一记录 |
| `sha256` | 内容的 SHA-256 十六进制哈希 | 校验是否存在、比较重复项、归档指纹 |
| `mime` | MIME 类型，如 image/png、application/octet-stream、application/x-npz | 选择下载器、渲染器或反序列化方式 |
| `bytes` | 二进制大小 | 判断 payload 是否过大 |
| `meta` | 任意附加信息，含 suffix、stored_ts | 辅助溯源；不可当签名或安全凭证 |

对于 API 结果中的 `data.artifacts` 数组，consumer 应先确认该操作定义明确将 artifact 引用放入该字段；否则不能假设某个文本输出也会自动生成一个 artifact。多数导出操作默认会同时更新 `artifact_path` 或 `saved_path`，但这些字段的位置取决于具体操作的返回值契约，而不是统一的 artifacts 数组。

**Section sources**
- [models.py:70-90](file://rdc_tool/models.py#L70-L90)
- [artifact_payloads.py:1-65](file://rdc_tool/runtime/artifact_payloads.py#L1-L65)

### Live state 中的 Artifact Store

`live_state._artifact_store` 是全局可达的 artifact store 实例。它可能是 `None`，所以所有导出逻辑都要接受“没有 artifact store”的情况：

- 如果 store 存在，导出会调用 `store(data, mime=..., suffix=...)` 生成 `ArtifactRef`。
- `_artifact_path` 通过 `sha256 -> get_path(sha256)` 映射到文件系统路径，并在找不到时安全返回空字符串。
- `ArtifactRef.meta.stored_ts` 是毫秒时间戳，可用于清理策略，但不能代表 capture 时间或呈现时间。

**Section sources**
- [live_state.py:171-176](file://rdc_tool/runtime/live_state.py#L171-L176)
- [artifact_payloads.py:8-22](file://rdc_tool/runtime/artifact_payloads.py#L8-L22)
- [artifact_store.py:286-321](file://rdc_tool/utils/artifact_store.py#L286-L321)

## 架构总览

导出链路一般分为三层：

1. **操作层**：用户调用 `rd.export.*`、`rd.texture.*`、`rd.buffer.*`、`rd.shader.*`、`rd.pipeline.*` 等操作。
2. **payload 适配层**：把 bytes 写入磁盘、artifact store，并构造 `saved_path`、`artifact_path`、`title`、`type="saved_path"` 等 payload。
3. **存储层**：`ArtifactStore` 计算 SHA-256、去重落盘，并返回 `ArtifactRef`。

```mermaid
sequenceDiagram
    participant Caller as "调用方"
    participant Operation as "导出/资源操作"
    participant Payload as "_store_bytes_artifact_payload"
    participant Store as "ArtifactStore.store"
    participant Files as "分片目录"

    Caller->>Operation: "请求导出纹理/缓冲区等数据"
    Operation->>Payload: "构造 title/suffix/output_dir/mime"
    Payload->>Files: "若提供 output_dir 则写 saved_path"
    Payload->>Store: "store(data, mime, suffix)"
    Store->>Store: "计算 sha256"
    alt "内容不存在"
        Store->>Files: "原子写入 tmp -> rename"
    else "内容已存在"
        Store->>Store: "跳过写入"
    end
    Store-->>Payload: "ArtifactRef(uri, sha256, mime, bytes, meta)"
    Payload-->>Operation: "artifact_path / saved_path / type"
    Operation-->>Caller: "成功信封 + data.artifacts（视操作）"
```

**图示来源**
- [export.py:1-120](file://rdc_tool/runtime/operations/export.py#L1-L120)
- [artifact_payloads.py:23-65](file://rdc_tool/runtime/artifact_payloads.py#L23-L65)
- [artifact_store.py:61-180](file://rdc_tool/utils/artifact_store.py#L61-L180)

## 详细组件分析

### `.rdc` 本地回放与 session state

打开 `.rdc` 并不是直接把 capture 文件复制进 artifact store。其关键行为如下：

1. `rd.capture.open_file` 检查文件路径、大小限制、最多活动 capture 数量，然后打开文件句柄。
2. `rd.capture.open_replay` 基于 capture file id 创建可回放 session，并可复用已有 session。
3. session、event、frame、preview geometry、remote handle、shader replacement 等都保存在 daemon/worker 的状态和 live state 中。
4. 这些状态是调试运行时数据，不应被误认为是 release artifact。

Session model 明确指出：`--daemon-context <id>` 选择的是持续运行时命名空间；多个 daemon context 相互隔离；`context clear` 释放 replay、preview、remote 与快照状态，但不一定停止 daemon 或 worker；worker 异常退出后回放必须重新打开。

因此，本地 replay 的证据应包括：

- 原始 `.rdc` 文件或其内容指纹。
- capture 元数据。
- session_id、事件编号、回放 API 属性、driver 信息。
- 显式导出的 textures/PNG/JSON/diagnostic export。
- Agent 工作产物（report/archive），但不要把中间 daemon 状态直接当作 release evidence。

**Section sources**
- [capture.py:17-135](file://rdc_tool/runtime/operations/capture.py#L17-L135)
- [session-model.md:1-40](file://docs/session-model.md#L1-L40)
- [session-model.md:41-75](file://docs/session-model.md#L41-L75)
- [public-contract.md:1-30](file://docs/public-contract.md#L1-L30)

### PNG/截图导出

`rd.export.screenshot` 的工作方式是：

1. 校验 `file_format`，允许 `png`、`jpg`、`exr`、`hdr`，并处理 `auto`、`smart`、`all`、`*` 等特殊值。
2. 通过 visual target 解析目标纹理、slot、binding truth/evidence truth level。
3. 根据推荐格式与实际允许格式组合，逐个调用 `rd.texture.dispatch("render_overlay", ...)`。
4. 从纹理渲染结果的 meta 中获取宽度与高度；缺失则返回 runtime 错误。
5. 对每个输出填写 `file_format`、`artifact_path`、`saved_path`、`image_path`、`width`、`height`、`meta`、truth level 等信息。

重要约束：

- 如果最终图像尺寸不可信，screenshot 会拒绝继续输出。
- PNG 导出依赖底层纹理渲染与读回；这不是 Android 设备最终 Present 的直接证明，只是主机端可见的渲染路径结果。
- 截图可以输出多种格式，但真正写入磁盘还是进入 artifact store 取决于纹理渲染与 artifact payload 的具体分支。
- 多格式导出会使输出体积增加，CI 中应避免无节制地导出 `all` 或 `*`。

需要区分三类“图”：

| 类别 | 典型来源 | 证据等级 |
|---|---|---|
| Capture 缩略图 | `rd.capture.get_thumbnail` | 弱证据，仅来自捕获文件内嵌缩略图 |
| Texture 导出 | `rd.texture.render_overlay` / `export.texture` | 中等证据，说明纹理读回可用 |
| Final PNG | `rd.session.observe(final_output=true)` 或 screenshot final output | 接近视觉证据，但仍受主机呈现路径影响 |

**Section sources**
- [export.py:25-118](file://rdc_tool/runtime/operations/export.py#L25-L118)
- [capture.py:160-215](file://rdc_tool/runtime/operations/capture.py#L160-L215)
- [session-model.md:75-120](file://docs/session-model.md#L75-L120)
- [agent-integration.md:45-70](file://docs/agent-integration.md#L45-L70)

### Texture 导出

`rd.texture.get_data` 的行为受 `representation`、`output_path` 与 `as_base64` 共同控制：

| 条件 | 行为 |
|---|---|
| `representation=numeric` | 读取像素数组并以压缩 npz 容器保存；`as_base64` 超过 1 MiB 会被拒绝 |
| `representation=raw` | 直接取纹理原始字节；`as_base64` 超过 1 MiB 同样被拒绝 |
| 提供 `output_path` | 写出文件，并在结果中设置 `artifact_path` 与 `saved_path` |
| 未提供 `output_path` 且未启用 `as_base64` | 写入 artifact store，返回 `artifact_path` |
| 启用 `as_base64` | 把 bytes 编码为 base64，不自动进入 artifact store |
| 大于 1 MiB 且 inline | 返回 `output_budget_exceeded` |

这意味着：

- 小纹理可以快速 inline 传回给 Agent，但仍有上限。
- 大纹理应优先导出到文件或使用 artifact store。
- `base64` 字段会增加约 33% 文本体积，还可能触发上层 JSON 解析失败。
- npz/raw byte_size、format、width、height 与 subresource 应一起核验，因为数字表示和 raw 表示的 `container_format` 不同。

**Section sources**
- [texture.py:72-165](file://rdc_tool/runtime/operations/texture.py#L72-L165)

### Buffer 导出

`rd.buffer.get_data` 类似地有 inline limit：

- 如果 `as_base64=true` 且待读取范围超过 1 MiB，立即返回 `validation_error`，错误分类为 `validation`，并带有完整的 `failure_stage` 与 `context_preserved` 标记。
- 正常成功结果始终包含 `byte_size`。
- 未指定 inline 或未写文件时，会把原始 buffer 字节存入 artifact store，并通过 `artifact_payloads._artifact_path` 返回路径。
- 结构化缓冲与 pattern search 返回结构化数据；pattern search 返回匹配偏移，`max_results` 默认限制为 256。

**Section sources**
- [buffer.py:26-105](file://rdc_tool/runtime/operations/buffer.py#L26-L105)

### Shader 导出

Shader 相关操作主要位于 `rdc_tool/runtime/operations/shader.py`。它支持 source input normalization、encoding 选择、target 探测、disassembly、compile、edit plan 与替换流程。对 artifact 的影响通常是：

- 源文件、反汇编文本或编译中间产物可能写入外部文件。
- 如果是 text dump，通常会走 `_store_text_artifact_payload`，从而进入 artifact store。
- Shader 编辑/替换的 `edit_plan` 是机器可读契约，指示是否可编辑、需要什么工具链、是否支持 full replace。
- DXIL/DXBC 以二进制容器为主，不应直接当作可编辑文本。

由于 `shader.py` 非常大且覆盖 compile、replace、debug、extract_binary 等多种场景，Consumer 应优先查看对应 catalog 条目的返回契约，尤其关注：

- 返回的是源码还是二进制容器。
- 输出是否通过 artifact store。
- `edit_plan` 是否允许文本编辑。
- 失败阶段是否为纯 validation，还是可以安全回滚。

**Section sources**
- [shader.py:1-120](file://rdc_tool/runtime/operations/shader.py#L1-L120)
- [agent-model.md:28-54](file://docs/agent-model.md#L28-L54)

### Pipeline 导出

`rd.pipeline.*` 主要用于查询管线状态、着色器绑定点、常量缓冲与资源绑定：

- `get_state(detail=summary|full)` 返回合成后的 pipeline snapshot，并可限制 selected sections。
- `get_shader` 只返回 stage、shader_id、entry、encoding 等标识信息。
- `get_resource_bindings`、`get_constant_buffers` 返回绑定和常量缓冲状态。
- 常量缓冲读取默认 `max_bytes=1048576`，避免大型 descriptor/cbuffer 把整个结果膨胀到 JSON。

Pipeline 数据一般不包含完整 GPU buffer 镜像；它是反射、快照、绑定信息的混合体。因此，pipeline snapshot 不等于 release bundle。

**Section sources**
- [pipeline.py:20-194](file://rdc_tool/runtime/operations/pipeline.py#L20-L194)

### Export Report / Archive

在当前仓库源码中，我没有找到名为 `export report` 或 `export archive` 的独立 `rd.*` 操作实现；`tool-reference.md` 指出“导出、报告与可复现打包”属于第 3.11 组，但其实际入口和完整参数契约应由 `rdc_tool/operation_definitions.py` 生成的 catalog 为准。代码级可见的核心是：

- 单个资源导出：`rd.texture.get_data`、`rd.texture.render_overlay`、`rd.buffer.get_data`。
- 截图导出：`rd.export.screenshot`。
- 资源访问结果：通过 `data.artifacts`、`data.saved_path`、`data.artifact_path` 携带产物。
- 文本/bytes 通用封装：`_store_bytes_artifact_payload` 和 `_store_text_artifact_payload`，它们会填充 `title`、`artifact_path`、`saved_path`、`type="saved_path"`。

如果要实现“一次导出 report”，推荐的自动化链路是在编排侧：

1. 选择一个 replay session。
2. 列出需要的 resources。
3. 对关键 texture/buffer 执行导出。
4. 导出 screenshot 或 final PNG。
5. 收集结果中的 `artifact_path`、`saved_path`、`byte_size`、`mime`、`width`、`height`、truth level 等。
6. 用编排脚本生成 JSON report，并把必要 artifact store items 归档。

这种 report 的体积增长预期：

- PNG/JPG：常见几十 KB 到几 MB，取决于分辨率和 alpha。
- npz/raw texture：可能很大。
- buffer bin：可能非常大。
- shader disassembly/textdump：文本可大可小，但通常小于 GPU buffer。
- capture 文件本身：通常最大。
- Pipeline snapshot：通常较小，除非包含了全部常量缓冲内容。

**Section sources**
- [artifact_payloads.py:23-65](file://rdc_tool/runtime/artifact_payloads.py#L23-L65)
- [tool-reference.md:1-40](file://docs/tool-reference.md#L1-L40)
- [export.py:1-120](file://rdc_tool/runtime/operations/export.py#L1-L120)

### Evidence 与生产产物对比

| 类别 | 典型产出 | 能否证明部署/呈现 | 建议保留策略 |
|---|---|---|---|
| Debug evidence | 中间状态、日志、partial stack trace、未压缩 buffer | 不能 | 按问题修复与恢复周期清理 |
| Diagnostic export | texture/bin/json/PNG | 可定位，但不是发布证明 | 按工单或测试用例保留 |
| Artifact store item | sha256 blob | 可作为稳定中间证据，仍需绑定 session/capture ID | CI evidence 可长期归档 |
| Release binary | 应用 APK/二进制 | 是产物主体，但不是图形行为证据 | 版本化发布产物 |
| Final screenshot/observe PNG | 主机端 PNG | 近似可视化证据，不代表远程设备最终帧 | 回归测试保留基线 |
| Report/archive | report JSON + artifacts | 聚合证据 | CI artifacts，带 run id |

Agent 的最佳实践是：只选择必要的 evidence，并用 capture sha256、session_id、resolved_event_id、artifact sha256 建立链接；不要把所有运行时临时文件都上传或归档。

**Section sources**
- [agent-integration.md:45-70](file://docs/agent-integration.md#L45-L70)
- [public-contract.md:1-30](file://docs/public-contract.md#L1-L30)
- [session-model.md:75-120](file://docs/session-model.md#L75-L120)

### 清理与维护

推荐的清理策略：

| 问题 | 策略 |
|---|---|
| 导出产物残留 | 每个任务结束时删除 `saved_path` 指向的任务目录；仅保留 report 和 artifact store 中的必要项 |
| 中间目录膨胀 | 对 intermediate 目录使用 prefix 清理，例如只保留最近 N 天或最大总字节数 |
| 重复 artifact | 利用 SHA-256 去重；如果业务上确需区分版本号，建议在 `meta` 中添加 stable task id |
| 并行 daemon/context 污染 | 每个 context 或任务分配独立 artifact store root |
| 未完成临时文件 | `ArtifactStore` 已避免提交 `.tmp`，但外部 `output_path` 仍可能被中断任务留下 |
| CI 归档 | 在 job 成功后再归档 artifact store 或报告，失败时不要传播脏中间状态 |

`ArtifactStore.cleanup_artifacts` 只删除符合年龄或总量阈值的项目；它不会自动识别哪些 artifact 仍被其他 report 引用，因此编排层必须保留引用关系。

**Section sources**
- [artifact_store.py:223-285](file://rdc_tool/utils/artifact_store.py#L223-L285)
- [session-model.md:16-40](file://docs/session-model.md#L16-L40)

### 实际链路示例

一个典型的 CI 链路如下：

```mermaid
flowchart TD
    Start(["开始"]) --> OpenRDC["打开 .rdc<br/>rd.capture.open_file"]
    OpenRDC --> OpenReplay["打开 replay session<br/>rd.capture.open_replay"]
    OpenReplay --> ListResources["列出资源<br/>resource list / vfs ls"]
    ListResources --> SelectTexture["选择关键 texture"]
    SelectTexture --> ExportTexture["导出纹理<br/>rd.texture.get_data 或 render_overlay"]
    ExportTexture --> ChoosePath{"数据较大？"}
    ChoosePath -->|是| UseArtifactStore["写入 artifact store<br/>返回 artifact_path"]
    ChoosePath -->|否| SmallInline["可接受的小 inline<br/>注意 1 MiB 限制"]
    UseArtifactStore --> Screenshot["导出 PNG / final output<br/>rd.export.screenshot 或 observe"]
    SmallInline --> Screenshot
    Screenshot --> Collect["收集 artifact_path / saved_path / width / height"]
    Collect --> GenerateReport["生成 report / archive"]
    GenerateReport --> KeepEvidence["保留必要证据"]
    KeepEvidence --> Cleanup["清理中间目录与临时产物"]
    Cleanup --> End(["结束"])
```

在步骤中需要特别强调：

- **open_replay** 成功后才进行 resource/list/event 查询。
- **列出资源** 要加预算；不要无界遍历 `/resources`。
- **导出纹理** 优先走 file 或 artifact store，尽量不使用 base64。
- **导出 PNG** 要校验 width/height，并把 `final_output` 的语义与设备呈现区别开。
- **生成 report** 时记录 capture path、session_id、event_id、artifact sha256、文件大小。
- **CI 保留** artifact store 作为 build evidence；**cleanup** 只移除不再被 report 引用、且超出保留策略的临时产物。

**图示来源**
- [capture.py:17-135](file://rdc_tool/runtime/operations/capture.py#L17-L135)
- [texture.py:72-165](file://rdc_tool/runtime/operations/texture.py#L72-L165)
- [export.py:25-180](file://rdc_tool/runtime/operations/export.py#L25-L180)
- [artifact_store.py:223-285](file://rdc_tool/utils/artifact_store.py#L223-L285)

## 依赖关系分析

导出路径对 artifact store 的依赖是可选择的：大多数导出代码先尝试写入 `output_path`，再写入 artifact store；但如果 `live_state._artifact_store` 为空，`artifact_path` 可能变为空字符串，只有 `saved_path` 仍可用。因此，消费方不应无条件假设每条输出都有 artifact store entry。

```mermaid
classDiagram
    class ArtifactStore {
        +root
        +store(data, mime, suffix, meta)
        +store_file(path, mime, suffix, meta)
        +list_artifacts(prefix)
        +cleanup_artifacts(older_than_ms, prefix, max_total_bytes)
        +get_path(sha256)
        +exists(sha256)
    }

    class ArtifactRef {
        +string uri
        +string sha256
        +string mime
        +int bytes
        +dict meta
    }

    class ArtifactPayloads {
        +"_artifact_path(artifact_ref) : string?"
        +"_store_bytes_artifact_payload(...) : dict"
        +"_store_text_artifact_payload(...) : dict"
    }

    class Operations {
        +"texture.get_data"
        +"buffer.get_data"
        +"export.screenshot"
        :"导出结果"
    }

    Operations --> ArtifactPayloads : "组装 payload"
    ArtifactPayloads --> ArtifactStore : "写入 CAS"
    ArtifactStore --> ArtifactRef : "返回引用"
```

**图示来源**
- [artifact_store.py:61-180](file://rdc_tool/utils/artifact_store.py#L61-L180)
- [artifact_payloads.py:1-65](file://rdc_tool/runtime/artifact_payloads.py#L1-L65)
- [models.py:70-90](file://rdc_tool/models.py#L70-L90)
- [texture.py:72-165](file://rdc_tool/runtime/operations/texture.py#L72-L165)
- [buffer.py:26-105](file://rdc_tool/runtime/operations/buffer.py#L26-L105)

## 性能注意事项

| 风险点 | 建议 |
|---|---|
| 把大 buffer 或纹理作为 `base64` 字段 inline | 优先设置 `output_path` 或让操作写入 artifact store |
| 同时导出多格式 screenshot | 只在必要场景中用 `all` 或多选，避免重复放大体积 |
| 导出原始纹理 raw bytes | 只对诊断必要时使用，必要时限定 mip/region |
| 导出结构化 buffer 的完整数据 | 限定 offset/size 或 `as_base64=false` 并使用 artifact store |
| 报告里包含完整 binary/base64 | 报告应保持轻量；binary 只引用 artifact_path |
| 多次导出相同 content | 依赖 SHA-256 去重，避免重复落盘 |
| 并行任务共享同一 artifact store | 如需共享，确保 cleanup 策略不互相删除对方证据 |

特别注意：`texture.get_data`、`buffer.get_data` 对 inline 的限制是 1 MiB，但这指的是“未经过 base64 膨胀前的原始数据”。一旦编码成 base64，传输体可能达到约 1.33 MiB，再加上 JSON overhead，很容易使 JSON 整体接近 Agent 或上层通信层的合理上限。

**Section sources**
- [texture.py:122-150](file://rdc_tool/runtime/operations/texture.py#L122-L150)
- [buffer.py:39-65](file://rdc_tool/runtime/operations/buffer.py#L39-L65)
- [public-contract.md:70-102](file://docs/public-contract.md#L70-L102)

## 故障排查指南

| 症状 | 可能原因 | 处置 |
|---|---|---|
| 结果中有 `artifact_path` 但没有对应的 store 条目 | artifact store 未初始化，或 `_artifact_store` 为 None | 检查是否通过期望的生命周期初始化了 live state；fallback 到 `saved_path` |
| 纹理读取返回 decode 失败 | 纹理格式不支持数值解码或 subresource 无效 | 改用 pixel 级读取、导出 image 或缩小 mip/region |
| buffer/get_data 报 `output_budget_exceeded` | 试图 inline 读取超过 1 MiB 的 buffer | 去掉 `as_base64`，或指定更小范围 |
| screenshot 报维度不可用 | 底层渲染器未能报告宽高 | 检查 visual target、framebuffer slot 和 event |
| PNG 导出成功但不能证明远端呈现 | PNG 由主机端观察路径生成 | 结合 remote preview/device display 契约单独判定 |
| 清理后 report 关联 artifact 丢失 | 清理策略过于激进，未考虑引用关系 | 保留 report 引用树后再清理 |
| report 太大导致 CI 失败 | report 直接嵌入 binary/base64 | 改为只引用 artifact store path；二进制走 artifacts |
| 并行 tasks 互相干扰 | 使用了同一个 artifact store 并共享 cleanup 策略 | 按 context/task 拆分 store root 或严格前缀隔离 |

**Section sources**
- [texture.py:20-70](file://rdc_tool/runtime/operations/texture.py#L20-L70)
- [buffer.py:26-70](file://rdc_tool/runtime/operations/buffer.py#L26-L70)
- [export.py:150-200](file://rdc_tool/runtime/operations/export.py#L150-L200)
- [session-model.md:75-120](file://docs/session-model.md#L75-L120)

## 结论

RDC-Tool 的 artifact 体系应该被理解为一套“稳定、可重复、可清理”的诊断证据基础设施：`.rdc` 和 session state 是回放输入与上下文，texture/buffer/shader/pipeline 导出是诊断中间产物，PNG/screenshot 是可视化近似证据，而 artifact store 中的 sha256 blob 是可以跨调用、跨进程复用的证据单元。Agent 和 automation pipeline 的职责是把这四个层面正确拼装起来，而不是简单地把运行时临时文件当成 release artifact。

最佳实践可总结为：

1. **先打开 capture → open replay → 有界导航 → 显式导出。**
2. **大字节数据绝不 inline；优先 artifact store 或 explicit output path。**
3. **report 只聚合必要事实，binary 只引用 artifact_path。**
4. **PNG 证据注明来源：final output、texture snapshot 或 device presentation。**
5. **清理按任务边界和前缀进行，不要让 CI 日志或临时目录成为发布产物。**
6. **最终 release binary 与 debug evidence 分离；前者是产品，后者是调查材料。**