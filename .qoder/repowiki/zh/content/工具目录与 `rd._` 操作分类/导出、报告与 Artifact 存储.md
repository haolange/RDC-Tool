# 导出、报告与 Artifact 存储

<cite>
**本文引用的文件**   
- [rdc_tool/utils/artifact_store.py](file://rdc_tool/utils/artifact_store.py)
- [rdc_tool/runtime/artifact_index.py](file://rdc_tool/runtime/artifact_index.py)
- [rdc_tool/runtime/artifact_payloads.py](file://rdc_tool/runtime/artifact_payloads.py)
- [rdc_tool/runtime/texture_export.py](file://rdc_tool/runtime/texture_export.py)
- [rdc_tool/runtime/operations/export.py](file://rdc_tool/runtime/operations/export.py)
- [rdc_tool/runtime/operations/util.py](file://rdc_tool/runtime/operations/util.py)
- [rdc_tool/runtime/routing.py](file://rdc_tool/runtime/routing.py)
- [rdc_tool/core/render_service.py](file://rdc_tool/core/render_service.py)
- [rdc_tool/core/capture_queries.py](file://rdc_tool/core/capture_queries.py)
- [rdc_tool/runtime_paths.py](file://rdc_tool/runtime_paths.py)
- [rdc_tool/cli.py](file://rdc_tool/cli.py)
- [rdc_tool/cli_batch.py](file://rdc_tool/cli_batch.py)
- [rdc_tool/operation_definitions.py](file://rdc_tool/operation_definitions.py)
- [docs/tool-reference.md](file://docs/tool-reference.md)
- [docs/public-contract.md](file://docs/public-contract.md)
- [docs/troubleshooting.md](file://docs/troubleshooting.md)
</cite>

## 目录
1. [引言](#引言)
2. [项目结构与相关模块](#项目结构与相关模块)
3. [核心组件](#核心组件)
4. [架构总览](#架构总览)
5. [详细组件分析](#详细组件分析)
6. [依赖关系分析](#依赖关系分析)
7. [性能与传输考量](#性能与传输考量)
8. [Agent/Human 工作流](#agenthuman-工作流)
9. [导出产物输出类型与作用域](#导出产物输出类型与作用域)
10. [常见错误与排查](#常见错误与排查)
11. [结论](#结论)

## 引言
本文围绕 RDC-Tool 中的 Export 能力与 Artifact Store 机制编写，目标是帮助 Agent、Human 操作者与自动化系统正确理解：
- `rd.export.*` 如何生成 screenshot、纹理、缓冲、网格和 shader bundle 等产物。
- 小结果可以直接放在调用信封中，大产物应写入 artifacts 目录并通过引用返回摘要。
- artifacts 目录的持久化结构、SHA-256 内容寻址、metadata 字段与 CI/验收校验方式。
- 为什么大型 payload、二进制 buffer、大量截图或视频不宜以 inline base64 形式跨进程传输。
- `rd.util.list_artifacts` 如何在“无 session_id（全局扫描）”与“带 session_id（按上下文过滤）”两种语义之间切换。

特别强调一个关键原则：**不要在 NDJSON 或批量传输中把 large data 以 base64 内联**。应该：
- 将字节产物落盘到 artifacts 目录；
- 对外只暴露 `artifact_path`、`saved_path`、尺寸、hash、mime、provenance 等摘要；
- 在 CI 或验收脚本中根据 artifact path 校验存在性、大小与可预期格式。

## 项目结构与相关模块
与本主题直接相关的实现分为四层：
- **工具接口层**：CLI、tool reference、public contract，说明外部可见命令和信封契约。
- **Export 调度层**：`rd.export.screenshot` / `texture` / `buffer` / `mesh` / `shader_bundle` / `cbuffer_dump` 的分发与汇总。
- **产物与导出层**：纹理、缓冲、网格、着色器产物解析、编码、保存路径构建以及与 render service 交互。
- **Artifact Store 层**：CAS（内容寻址存储），基于 SHA-256 的两级分片目录结构和 `rdc-tool://artifacts/{sha[:2]}/{sha[2:4]}/{sha}` URI 引用；以及记录成功操作所产出文件归属的 `artifact_index`。

```mermaid
graph TB
    CLI["命令行<br/>rdc-tool"] --> PublicContract["公共契约<br/>canonical 信封"]
    CLI --> ToolRef["工具参考文档"]
    CLI --> RuntimeOps["运行时操作<br/>runtime.operations.export"]
    RuntimeOps --> TextureExport["纹理/缓冲/网格导出<br/>runtime.texture_export"]
    RuntimeOps --> RenderService["渲染服务<br/>core.render_service"]
    TextureExport --> ArtifactPayloads["产物摘要封装<br/>runtime.artifact_payloads"]
    RenderService --> ArtifactStore["内容寻址存储<br/>utils.artifact_store"]
    RuntimeOps --> UtilOp["list_artifacts<br/>runtime.operations.util"]
    UtilOp --> ArtifactIndex["产物归属索引<br/>runtime.artifact_index"]
    ArtifactStore --> ArtifactsDir["磁盘 artifacts 目录<br/>runtime_paths.artifacts_dir"]
    ArtifactIndex --> OwnershipFile["artifact_ownership.json"]
```

**图示来源**
- [rdc_tool/runtime/operations/export.py:1-200](file://rdc_tool/runtime/operations/export.py#L1-L200)
- [rdc_tool/runtime/texture_export.py:1-160](file://rdc_tool/runtime/texture_export.py#L1-L160)
- [rdc_tool/core/render_service.py:330-660](file://rdc_tool/core/render_service.py#L330-L660)
- [rdc_tool/utils/artifact_store.py:1-200](file://rdc_tool/utils/artifact_store.py#L1-L200)
- [rdc_tool/runtime/artifact_index.py:1-140](file://rdc_tool/runtime/artifact_index.py#L1-L140)
- [rdc_tool/runtime_paths.py:156-178](file://rdc_tool/runtime_paths.py#L156-L178)

**章节来源**
- [docs/tool-reference.md:1-61](file://docs/tool-reference.md#L1-L61)
- [docs/public-contract.md:1-60](file://docs/public-contract.md#L1-L60)
- [rdc_tool/runtime/operations/export.py:1-60](file://rdc_tool/runtime/operations/export.py#L1-L60)

## 核心组件
- **`ArtifactStore`**：将 `bytes` 或外部文件写入 CAS 目录，计算 SHA-256，跳过重复内容，返回包含 URI、摘要、MIME、长度与附加 metadata 的 `ArtifactRef`；同时提供 `list_artifacts(prefix)` 遍历当前 store 根目录下的所有非 `.tmp` 文件。
- **`artifact_index`**：私有归属索引，负责把成功操作产出的文件路径（含嵌套字典/数组内的显式键）登记到 `cli_runtime_dir()/artifact_ownership.json`，并在 `list_artifacts()` 中合并 store 目录扫描、归属记录和 optional historical paths。
- **`artifact_payloads`**：根据是否有显式 `output_dir` 和是否配置 `live_state._artifact_store`，决定同时写临时文件或持久化 artifact，并统一为 `{type, title?, saved_path?, artifact_path?}` 载荷。
- **Export 操作**：`export.py` 负责截图、纹理、缓冲、网格、shader bundle 与常量缓冲导出，汇总每个子产物的 `artifact_path`、`saved_path`、尺寸、元数据、provenance 与失败原因。
- **RenderService**：从回放状态读取纹理帧、编码图像、调用底层 SaveTexture，并把图片/导出文件存入 artifact store。
- **Artifacts 目录定位**：`intermediate_root()` + `artifacts`，可由 `--artifact-dir` 或配置覆盖。

**章节来源**
- [rdc_tool/utils/artifact_store.py:60-190](file://rdc_tool/utils/artifact_store.py#L60-L190)
- [rdc_tool/runtime/artifact_index.py:1-140](file://rdc_tool/runtime/artifact_index.py#L1-L140)
- [rdc_tool/runtime/artifact_payloads.py:1-65](file://rdc_tool/runtime/artifact_payloads.py#L1-L65)
- [rdc_tool/runtime/operations/export.py:200-450](file://rdc_tool/runtime/operations/export.py#L200-L450)
- [rdc_tool/core/render_service.py:500-660](file://rdc_tool/core/render_service.py#L500-L660)
- [rdc_tool/runtime_paths.py:120-178](file://rdc_tool/runtime_paths.py#L120-L178)

## 架构总览
导出过程通常经历三个阶段：
1. **参数与范围校验**：解析 session、event、资源身份、目标格式与输出路径。
2. **渲染/读取/解码**：读取图形管线、纹理、缓冲或结构化捕获数据。
3. **产物落地与摘要返回**：将大图或二进制写入 artifacts，并在 envelope 中只返回摘要引用。

```mermaid
sequenceDiagram
    participant Caller as "调用方"
    participant ExportOp as "导出调度<br/>runtime.operations.export"
    participant TexExport as "纹理/缓冲/网格导出<br/>runtime.texture_export"
    participant RenderSvc as "渲染服务<br/>core.render_service"
    participant Store as "ArtifactStore<br/>utils.artifact_store"
    participant Disk as "artifacts 目录<br/>runtime_paths.artifacts_dir"

    Caller->>ExportOp: "调用 rd.export.*"
    ExportOp->>TexExport: "处理 texture/buffer/mesh"
    TexExport->>RenderSvc: "render_event / save_texture_file"
    RenderSvc->>Store: "store() / store_file()"
    Store->>Disk: "写入两级分片目录<br/>按 SHA-256 命名"
    Store-->>RenderSvc: "ArtifactRef(uri, sha256, mime, bytes, meta)"
    RenderSvc-->>ExportOp: "产物元数据 + artifact_path"
    ExportOp-->>Caller: "成功信封: artifact_path, saved_path, width/height/meta"
```

**图示来源**
- [rdc_tool/runtime/operations/export.py:100-240](file://rdc_tool/runtime/operations/export.py#L100-L240)
- [rdc_tool/runtime/texture_export.py:60-150](file://rdc_tool/runtime/texture_export.py#L60-L150)
- [rdc_tool/core/render_service.py:500-660](file://rdc_tool/core/render_service.py#L500-L660)
- [rdc_tool/utils/artifact_store.py:120-230](file://rdc_tool/utils/artifact_store.py#L120-L230)

## 详细组件分析

### Artifact Store：内容寻址的持久层
`ArtifactStore` 是 Export 体系对“大产物”的核心抽象。它的关键设计包括：
- 使用 SHA-256 hex 作为 key。
- 采用类似 git object storage 的两级分片目录 `<root>/<sha[:2]>/<sha[2:4]>/<sha>`。
- 先写 `.tmp` 文件再原子 rename，异常时清理未完成的临时文件。
- 相同 hash 的内容不会重复写入。
- 提供 `list_artifacts(prefix)`、`cleanup_artifacts(...)` 和 `get_path`/`exists` 等运维方法。

该层并不关心“这是截图还是纹理”，也不关心内存开销；真正控制内存的是上游把 large data 传给它之前所做的判断。因此，**Artifact Store 本身不阻止把整张超大图像读入内存，但会避免磁盘上写两份一样内容的副本。**

```mermaid
classDiagram
    class ArtifactStore {
        +Path root
        +async store(data, mime, suffix, meta) ArtifactRef
        +async store_file(path, mime, suffix, meta) ArtifactRef
        +list_artifacts(prefix) List~Dict~
        +cleanup_artifacts(older_than_ms, prefix, max_total_bytes) Dict
        +get_path(sha256) Path
        +exists(sha256) bool
    }
    class ArtifactRef {
        +string uri
        +string sha256
        +string mime
        +int bytes
        +Dict meta
    }
    ArtifactStore --> ArtifactRef : "创建并返回"
```

**图示来源**
- [rdc_tool/utils/artifact_store.py:1-200](file://rdc_tool/utils/artifact_store.py#L1-L200)
- [rdc_tool/utils/artifact_store.py:200-321](file://rdc_tool/utils/artifact_store.py#L200-L321)

**章节来源**
- [rdc_tool/utils/artifact_store.py:1-321](file://rdc_tool/utils/artifact_store.py#L1-L321)

### Artifact Payloads：内联数据与持久引用的桥梁
`_store_bytes_artifact_payload` 的职责很明确：
- 如果 data 为空，返回空字典。
- 若提供了 `output_dir`，则先把字节写入 `output_dir/stem+suffix`，得到 `saved_path`。
- 若配置了 `live_state._artifact_store`，则将同样的 data 写入 CAS，并得到 `artifact_path`。
- 默认把 `artifact_path` 也填充为 `saved_path`，以便下游即使没有独立 output dir 也能通过统一键消费。
- 始终设置 `type="saved_path"`，让外层知道结果不是 inline 文本或字节。

这对 Agent 很有价值：无论底层走哪种路径，上层都可以依赖 `artifact_path` 指向持久产物；`saved_path` 仅表达“本次显式输出目录的结果”。

```mermaid
flowchart TD
    Start(["收到字节或文本"]) --> Empty{"data 是否为空?"}
    Empty -->|是| ReturnEmpty["返回空字典"]
    Empty -->|否| HasOutputDir{"是否提供 output_dir?"}
    HasOutputDir -->|是| WriteSaved["写入 output_dir/stem + suffix<br/>得到 saved_path"]
    HasOutputDir -->|否| SkipSaved["不写 saved_path"]
    WriteSaved --> CheckStore{"是否启用 artifact store?"}
    SkipSaved --> CheckStore
    CheckStore -->|是| StoreCAS["写入 CAS -> 得到 artifact_path"]
    CheckStore -->|否| UseSavedOrArtifact["使用 saved_path 或空 artifact"]
    StoreCAS --> BuildPayload["构造 type/saved_path/artifact_path/title"]
    UseSavedOrArtifact --> BuildPayload
    BuildPayload --> End(["返回简化产物摘要"])
    ReturnEmpty --> End
```

**图示来源**
- [rdc_tool/runtime/artifact_payloads.py:1-65](file://rdc_tool/runtime/artifact_payloads.py#L1-L65)

**章节来源**
- [rdc_tool/runtime/artifact_payloads.py:1-65](file://rdc_tool/runtime/artifact_payloads.py#L1-L65)

### Artifact 索引与 `list_artifacts` 语义
`rd.util.list_artifacts` 现在由两层配合完成：

- `ArtifactStore.list_artifacts(prefix)`（`utils/artifact_store.py`）——纯 CAS 目录扫描：递归枚举 store 根目录，忽略 `.tmp` 文件，按相对路径前缀过滤，返回 `{path, relative_path, byte_size, created_ts, modified_ts}` 列表并按修改时间倒序排列。它不知道任何 session/context 概念。
- `artifact_index.list_artifacts(store, prefix=..., context_id=..., session_id=..., historical_paths=())`（`runtime/artifact_index.py`）——在上一层之上做归属合并与过滤：
  1. 读取 `cli_runtime_dir()/artifact_ownership.json`（由 `record_outputs` 写入），只保留 `store_root` 匹配当前 store 的记录。
  2. 当传入的 `session_id` 非空时，进一步要求记录的 `context_id` 和 `session_id` 都相等；否则不做 context/session 过滤。
  3. 用 `_file_stat` 校验磁盘上的文件仍然存在，且 `(size, mtime_ns)` 与记录一致；不一致的记录被丢弃（例如文件被替换或删除）。
  4. 当 `session_id` 为空时，直接扫描 store 根目录（即调用 `store.list_artifacts(prefix)`）并把结果一并加入。
  5. 同样只在 `session_id` 为空时，接受额外的 `historical_paths` 输入（来自 context snapshot 的 `last_artifacts`），将其视为已知存在的历史绝对路径。
  6. 最终按 `modified_ts` 倒序去重合并结果。

由此形成两类语义清晰的路径：
- **无 `session_id`（Agent 项目级资产扫描）**：不应用 context/session 过滤，同时读取 store 根、`artifact_ownership.json` 与传入的 `historical_paths`；适合 CI 中列举最近生成的所有产物。
- **有 `session_id`**：仅列出该会话在归属索引中有记录、且当前磁盘上确实存在未被替换的文件；用于精确复盘某次操作产生的 outputs。

`rd.util.list_artifacts` 操作入口在 `runtime/operations/util.py` 中显式绕过了 catalog 中该工具的无条件 `session_id` 前置约束（见 `routing._unmet_prerequisite` 中针对 `rd.util.list_artifacts` 的特殊分支），因此省略 `session_id` 是合法的“全局扫描”模式，而显式给出但未知的 `session_id` 仍会抛 `session_not_found`。

```mermaid
flowchart TD
    Entry(["list_artifacts(prefix, session_id, context_id, historical_paths)"]) --> ReadIndex["读取 artifact_ownership.json<br/>过滤 store_root 匹配"]
    ReadIndex --> Branch{"session_id 是否为空?"}
    Branch -->|否| FilterRecords["仅保留 context_id 与 session_id 相符的记录"]
    Branch -->|是| SkipFilter["跳过 context/session 过滤"]
    FilterRecords --> StatCheck["_file_stat 校验 size/mtime_ns 一致"]
    SkipFilter --> StatCheck
    StatCheck --> CollectStored["收集符合条件的 item"]
    Branch --> ScanStore{"session_id 为空?"}
    ScanStore -->|是| StoreScan["store.list_artifacts(prefix)<br/>合并 store 根扫描结果"]
    ScanStore -->|否| NoStoreScan["不扫描 store"]
    Branch --> HistBranch{"session_id 为空?"}
    HistBranch -->|是| AddHistorical["追加 historical_paths<br/>经 _file_stat 确认"]
    HistBranch -->|否| NoHistorical["忽略 historical_paths"]
    StoreScan --> SortItems["按 modified_ts 倒序排序"]
    AddHistorical --> SortItems
    SortItems --> Result(["返回合并后的 artifact 清单"])
```

**图示来源**
- [rdc_tool/runtime/artifact_index.py:112-140](file://rdc_tool/runtime/artifact_index.py#L112-L140)
- [rdc_tool/runtime/operations/util.py:106-134](file://rdc_tool/runtime/operations/util.py#L106-L134)
- [rdc_tool/runtime/routing.py:80-92](file://rdc_tool/runtime/routing.py#L80-L92)
- [rdc_tool/utils/artifact_store.py:222-247](file://rdc_tool/utils/artifact_store.py#L222-L247)

#### 归属登记：哪些键被视为“产物输出路径”
`record_outputs` 只登记明确属于输出产物的字符串路径。判定规则集中在两个白名单集合里：

- `_PATH_FIELDS = {"artifact_path", "saved_path", "image_path", "diff_path", "values_path", "report_path", "bundle_path", "raw_path"}`：单值形式的产物路径键。
- `_PATH_LIST_FIELDS = {"saved_paths", "image_paths", "dumped_paths", "saved_files"}`：列表形式的产物路径键。
- 除此之外还识别 `{"path": ..., "available": True, "sha256": ...}` 这种通用描述符对象。

递归下钻规则由 `_output_paths(value)` 实现：`dict` 遍历所有键并按上述白名单收集，`list` 直接逐元素递归，其它标量或不含这些键的结构被忽略。此外有两处特殊处理：
- 含 `"://"` 的字符串（如 `rdc-tool://artifacts/...` URI）一律跳过，避免远程或虚拟句柄污染本地清单。
- 若结果本身带有 `bundle_path`（shader bundle 场景），会额外打开该 JSON manifest 并对其中所有内容再次调用 `_output_paths`，把 bundle 内部实际生成的 stage 文件也一并登记。

登记过程中会用 `state_file_lock` 保护 `artifact_ownership.json` 的读改写；对于同一路径但 `(size, mtime_ns)` 已发生变化的旧记录会被主动剔除，避免陈旧归属误伤新的产物。任何无法读取或解析索引文件的错误都会归一化为 `CoreError(code="artifact_index_unreadable")` 或 `code="artifact_index_invalid"`，而不是静默吞掉。

**章节来源**
- [rdc_tool/runtime/artifact_index.py:14-36](file://rdc_tool/runtime/artifact_index.py#L14-L36)
- [rdc_tool/runtime/artifact_index.py:62-110](file://rdc_tool/runtime/artifact_index.py#L62-L110)
- [rdc_tool/runtime/artifact_index.py:112-140](file://rdc_tool/runtime/artifact_index.py#L112-L140)
- [rdc_tool/runtime/operations/util.py:106-134](file://rdc_tool/runtime/operations/util.py#L106-L134)

### Export 调度：report/screen/shader bundle 汇总逻辑
`runtime/operations/export.py` 是外部导出动作的统一入口。其关键行为包括：
- `screenshot`：解析 visual target、事件、允许格式、可选 overlay、alpha、多格式输出，并把每个子图聚合为 `exports`。
- 返回的单截图或截图数组中包含 `artifact_path`、`saved_path`、`image_path`、`meta`、宽高、texture_id、resolved/present/requested event 及 truth/evidence truth level。
- `texture` / `buffer` / `mesh` 直接委托给 `texture_export`。
- `shader_bundle`：导出 binary/reflection/disassembly，并在输出目录写 `shader_bundle.json`；其路径与内部生成的各 stage 文件都会被 `record_outputs` 沿 manifest 展开登记为归属项。
- `cbuffer_dump`：列出常量缓冲，并可按窗口导出原始 .bin 片段。

这说明 export 的输出不只是“图片路径”，而是带 provenance、证据级别、事件还原信息和失败的完整产物清单，同时每一条 `saved_path`/`artifact_path`/`image_path` 都会被 artifact 索引自动追踪。

**章节来源**
- [rdc_tool/runtime/operations/export.py:1-200](file://rdc_tool/runtime/operations/export.py#L1-L200)
- [rdc_tool/runtime/operations/export.py:200-450](file://rdc_tool/runtime/operations/export.py#L200-L450)

### 纹理/缓冲/视频导出与 RenderService
纹理导出流程主要经过 `texture_export.py` → `render_service.py` → `artifact_store.py`：
- `render_event` 负责把渲染结果编码为 PNG/EXR/HDR/JPG，并调用 `artifact_store.store`。
- `save_texture_file` 更贴近“直接保存纹理文件”的场景，可能使用 RenderDoc 的 `SaveTexture` 或 raw 纹理数据读取。
- 两种路径都会记录 `event_id`、`texture_id`、子资源、实际 format、byte_size 等元数据。

当前仓库中未发现通用的“video”导出处理器；若未来需要视频导出，应复用此模式：渲染帧序列 → 写出 video 文件或压缩归档 → 由 artifact store 或 external output dir 管理，而不把整个视频帧序列 base64 回传。

**章节来源**
- [rdc_tool/runtime/texture_export.py:1-200](file://rdc_tool/runtime/texture_export.py#L1-L200)
- [rdc_tool/core/render_service.py:330-660](file://rdc_tool/core/render_service.py#L330-L660)

### 结构化查询与缓冲区产物：inline 预算
对于 capture 的结构化对象，`structured_object` 提供有界投影：
- 限制 node budget、object depth、字符串 value_offset。
- Buffer 节点标记 `contents_status = not_inlined`，而不是直接把缓冲区内容展开到 JSON。
- 对 API call 行切片，配合 `next_offset` 做续读。

这体现了同一个主题：**结构化/缓冲数据应限制内联体积，并使用明确的上下文索引、chunk_index、offset 等指针来访问，而不是无界展开。**

**章节来源**
- [rdc_tool/core/capture_queries.py:1-118](file://rdc_tool/core/capture_queries.py#L1-L118)

### 输出位置：artifacts_dir、CLI --artifact-dir 与健康检查
- `artifacts_dir()` 基于 `intermediate_root() / "artifacts"`，并由 `ensure_runtime_dirs()` 确保存在。
- CLI 的 `capture open` 子命令接受 `--artifact-dir`。
- 配置也可覆盖 artifact store 根。
- `healthcheck` 会尝试向 artifact directory 写入临时文件验证可写性。

**章节来源**
- [rdc_tool/runtime_paths.py:120-178](file://rdc_tool/runtime_paths.py#L120-L178)
- [rdc_tool/cli.py:1440-1460](file://rdc_tool/cli.py#L1440-L1460)
- [rdc_tool/runtime/operations/core.py:180-235](file://rdc_tool/runtime/operations/core.py#L180-L235)

## 依赖关系分析

```mermaid
graph LR
    ExportOp["runtime.operations.export"] --> TextureExport["runtime.texture_export"]
    ExportOp --> ShaderOps["shader operations"]
    TextureExport --> RenderService["core.render_service"]
    TextureExport --> ArtifactPayloads["runtime.artifact_payloads"]
    RenderService --> ArtifactStore["utils.artifact_store"]
    ArtifactStore --> Models["models.ArtifactRef"]
    ArtifactPayloads --> LiveState["runtime.live_state"]
    UtilOp["runtime.operations.util<br/>list_artifacts / cleanup_artifacts"] --> ArtifactIndex["runtime.artifact_index"]
    ArtifactIndex --> ArtifactStore
    ArtifactIndex --> OwnershipJson["cli_runtime_dir/<br/>artifact_ownership.json"]
```

**图示来源**
- [rdc_tool/runtime/operations/export.py:1-60](file://rdc_tool/runtime/operations/export.py#L1-L60)
- [rdc_tool/runtime/texture_export.py:1-60](file://rdc_tool/runtime/texture_export.py#L1-L60)
- [rdc_tool/core/render_service.py:330-370](file://rdc_tool/core/render_service.py#L330-L370)
- [rdc_tool/utils/artifact_store.py:1-40](file://rdc_tool/utils/artifact_store.py#L1-L40)
- [rdc_tool/runtime/artifact_payloads.py:1-20](file://rdc_tool/runtime/artifact_payloads.py#L1-L20)
- [rdc_tool/runtime/artifact_index.py:1-40](file://rdc_tool/runtime/artifact_index.py#L1-L40)
- [rdc_tool/runtime/operations/util.py:100-135](file://rdc_tool/runtime/operations/util.py#L100-L135)

耦合要点：
- Export 调度和纹理/缓冲导出之间存在功能耦合，但对 artifact 的语义是松耦合：它们只关心最终返回 `artifact_path`/`saved_path`。
- RenderService 通过注入 `ArtifactStore` 保持可测试性，不自行管理全局路径。
- `artifact_payloads` 依赖 `live_state._artifact_store`；当 agent/Human 没有在 context 中配置 artifact store 时，仍可通过显式 `output_dir` 获得 `saved_path`。
- `artifact_index` 与 `util` 操作耦合较紧：索引文件损坏会导致 `list_artifacts` 直接失败（`artifact_index_unreadable` / `artifact_index_invalid`），而不是退回到只扫 store 根目录。
- public contract 保证所有调用都走 canonical 信封，错误不应吞掉 context 恢复状态。

**章节来源**
- [docs/public-contract.md:1-60](file://docs/public-contract.md#L1-L60)
- [rdc_tool/runtime/artifact_payloads.py:1-65](file://rdc_tool/runtime/artifact_payloads.py#L1-L65)
- [rdc_tool/runtime/artifact_index.py:41-110](file://rdc_tool/runtime/artifact_index.py#L41-L110)
- [rdc_tool/core/render_service.py:355-520](file://rdc_tool/core/render_service.py#L355-L520)

## 性能与传输考量

### 为什么大型结果不适合 inline base64
- Base64 会把二进制放大约 33%。
- 单个 NDK/NDJSON 消息过大可能超出 JSON 编解码或 IPC 管道限制。
- CLI、daemon、worker 之间已经通过 stdout/stderr、心跳、progress frame 和 canonical error 进行通信，再叠加巨大的 base64 会干扰日志与进度分析。
- 对缓存去重无效：同一纹理的不同 base64 表示仍会被当作不同值反复传输。

因此，应将：
- 图像像素序列；
- buffer dump；
- mesh index/vertex 数据；
- shader disassembly 大文本；
- 未来扩展的视频片段或帧集；
优先写入 artifacts 目录。

### Inline 何时合理
当前代码中存在受控 inline 策略：例如 buffer structured query 的 value 分页、call 行的有界续读，以及某些小文本/小 buffer 可按配置内联。这类场景适用于体积可预测、预算明确的数据。

### Artifact Store 的去重与 I/O 特性
- 相同字节不会产生第二个磁盘文件。
- 写盘走两步：`.tmp` + rename，降低部分写入残留风险。
- `store_file` 针对大文件流式读取源文件并拷贝到 CAS，避免一次性把所有源文件读入内存。
- 列表和清理 API 支持按更新时间、前缀和总字节数回收旧产物。

### `list_artifacts` 的 I/O 特征
- 无 `session_id` 时会执行一次 store 根目录全量扫描，同时读取归属索引 JSON 并逐一 `_file_stat`；扫描规模与 artifacts 目录累积量成正比，建议 CI 定期运行 `cleanup_artifacts`。
- 显式传入 `prefix` 只影响 store 扫描与历史/归属条目的相对路径过滤，仍能命中不同层的产物，代价与全量扫描接近。
- 有 `session_id` 时不再扫描 store 根，只根据归属索引条目逐个 stat，成本更低。

**章节来源**
- [rdc_tool/utils/artifact_store.py:60-230](file://rdc_tool/utils/artifact_store.py#L60-L230)
- [rdc_tool/runtime/artifact_index.py:41-110](file://rdc_tool/runtime/artifact_index.py#L41-L110)
- [rdc_tool/core/capture_queries.py:55-118](file://rdc_tool/core/capture_queries.py#L55-L118)

## Agent/Human 工作流

### 典型工作流
```mermaid
flowchart TD
    A["执行操作<br/>rd.capture.open_file / rd.capture.open_replay"] --> B["选择事件和资源<br/>session_id, event_id, texture_id/buffer_id"]
    B --> C{"data 是否较大?"}
    C -->|否| D["读取后可内联<br/>注意 size 预算"]
    C -->|是| E["导出到 artifact store<br/>artifact_path + metadata"]
    D --> F["返回完整 data"]
    E --> G["对外只提供摘要<br/>artifact_path, saved_path,<br/>size, mime, sha256"]
    G --> H["CI/验收脚本:<br/>检查 artifact 存在、大小、checksum"]
    H --> I["项目级资产扫描:<br/>rd.util.list_artifacts (省略 session_id)"]
```

**图示来源**
- [docs/public-contract.md:1-60](file://docs/public-contract.md#L1-L60)
- [rdc_tool/runtime/artifact_payloads.py:1-65](file://rdc_tool/runtime/artifact_payloads.py#L1-L65)
- [rdc_tool/utils/artifact_store.py:60-230](file://rdc_tool/utils/artifact_store.py#L60-L230)
- [rdc_tool/runtime/operations/util.py:106-134](file://rdc_tool/runtime/operations/util.py#L106-L134)

### Agent 建议
- 始终打印并校验 `ok`、`result_kind`、`error`。
- 对截图/纹理/缓冲导出，优先期望 `artifact_path` 存在，而不是依赖 `data` 里的 base64。
- 使用 `saved_path` 区分“显式输出目录产物”和“内部 artifact store 产物”。
- 不要假设 artifact store 一定可用；如果没有启用，应回退到 `saved_path` 或显式 `output_path`。
- 在 CI 中使用 `artifact_path` 或 `saved_path` 再次读取文件校验 checksum，而非仅检查 JSON 成功。
- 项目级资产盘点时使用省略 `session_id` 的 `rd.util.list_artifacts`，得到 store 根目录、`artifact_ownership.json` 记录以及 history 快照的合并视图；需要精确定位某个 session 的产物时才传入 `session_id`。
- 批量模式下（`rdc-tool batch`）`rd.util.list_artifacts` 属于只读操作（`effects=none`），可以安全纳入批处理。

### Human 建议
- 用 `rdc-tool --json doctor` 确认安装布局与运行目录。
- 使用 `rdc-tool context status --json` 确认正确的 session 与 event。
- 查看 `healthcheck` 中 `artifact_dir_writable` 是否成功。
- 如果产物不在期望目录，先用 `export texture/buffer` 指定 `output_path`，再查看对应 `saved_path`。

**章节来源**
- [docs/tool-reference.md:1-61](file://docs/tool-reference.md#L1-L61)
- [docs/troubleshooting.md:1-128](file://docs/troubleshooting.md#L1-L128)
- [rdc_tool/runtime/operations/core.py:180-235](file://rdc_tool/runtime/operations/core.py#L180-L235)
- [rdc_tool/cli_batch.py:1-61](file://rdc_tool/cli_batch.py#L1-L61)

## 导出产物输出类型与作用域

### 截图 screenshot
- 输出包含 `artifact_path`、`saved_path`、`image_path`、`width`、`height`、`texture_id`、`requested_event_id`、`resolved_event_id`、`present_event_id`、格式集合和 truth/evidence 层级。
- 作用域：replay，可能影响 replay position 和 artifact write。
- 证据：视觉证据来自 render service，绑定关系/呈现事件由 visual target 与 truth meta 记录。

### 纹理 texture
- 输入通常为 `session_id`、`texture_id`、`output_path`、`file_format`、`event_id`、`subresource`。
- 输出包含 `artifact_path`、`saved_path`、`meta.format`、dimensions、subresource 等。
- 若 encoder fallback 与实际 requested format 不一致，返回 `format_error`，并提供 requested/actual 格式和 artifact path。

### 缓冲 buffer
- 可读取原始字节；默认保存到文件以避免 JSON 过大。
- 若请求 base64，有 1 MiB 限制且不自动写入 artifact。
- 元数据包括 resource identity、byte_size、state、resolved/restored event、initial_provenance。
- 若为初始状态读取，恢复原事件后仍需提供 initial provenance，否则属于恢复失败。

### 网格 mesh
- 支持索引解码与 drawcall mesh config；网格顶点与索引数据也可能很大，应通过 artifact 或输出文件承载。
- action 路由指向 `_export_mesh_file`，语义与 texture/buffer 类似。

### Shader bundle 与 constant buffer dump
- `shader_bundle` 在当前输出目录生成 `shader_bundle.json` 和对应 stage 的二进制/reflection/disassembly；manifest 内被列出的产物会沿 `bundle_path` 一并进入 artifact 归属索引。
- `cbuffer_dump` 列举常量缓冲，可选择性导出每个 slot 的原始字节片段，并以 `cbuffer_{stage}_slot{index}.bin` 命名。

### Artifact store metadata
- `ArtifactRef.meta` 至少包含 `stored_ts`。
- 纹理/图像 meta 通常包含 `event_id`、`texture_id`、`format`、`width/height`、subresource、overlay、channel 等。
- RenderService 还会记录导出方法、byte_size、backend_type、subresource 等诊断信息。

**章节来源**
- [rdc_tool/runtime/operations/export.py:200-450](file://rdc_tool/runtime/operations/export.py#L200-L450)
- [rdc_tool/runtime/texture_export.py:1-160](file://rdc_tool/runtime/texture_export.py#L1-L160)
- [docs/tool-reference.md:1-61](file://docs/tool-reference.md#L1-L61)
- [rdc_tool/core/render_service.py:500-660](file://rdc_tool/core/render_service.py#L500-L660)
- [rdc_tool/runtime/artifact_index.py:14-36](file://rdc_tool/runtime/artifact_index.py#L14-L36)

## 常见错误与排查

| 现象或错误名称 | 实现中的对应情况 | 含义与影响 | 排查建议 |
|---|---|---|---|
| 未配置 artifacts 目录 | `_artifact_store is None` | artifact store 未启用，无法获得 `artifact_path`；仍可依赖 `saved_path` 或显式输出目录。 | 检查是否启动了能初始化 `live_state._artifact_store` 的流程；必要时传入 `output_dir`；使用 healthcheck 验证 artifact 目录可写。 |
| 文件写入失败 | 磁盘写入异常、父目录不可写、临时文件未清理 | 可能返回 runtime 错误，或导致后续 read/backtrace 找不到文件。 | 检查 `--artifact-dir`、磁盘配额、权限、antivirus 拦截；查看 worker 日志和 stack_log.tail。 |
| 不支持格式 | `screenshot_format_unsupported`、`texture_export_format_unsupported` | 请求的格式不在允许集合，例如截图不支持除 png/jpg/exr/hdr 外的格式。 | 使用允许的格式列表；对 HDR/EXR/DDS 等特殊格式确认后端能力。 |
| 输出已存在 | `output_path` 写入时可能覆盖已有文件 | 并非总是硬错误；调用方需确认幂等需求。 | 在编排层检测 `saved_path` 是否存在，或由上层决定是否删除并重试。 |
| 还原事件失败 | 回放恢复、事件应用、replace 过程中出错 | 分类可能为 validation，也可能为 runtime；只有满足严格条件才给出 `effects_attempted=false` 与 `context_preserved=true`。 | 用 `rdc-tool context status --json` 核对会话；如需重试要关闭并重新打开 capture/session。 |
| DataNotAvailable / SaveTexture 失败 | RenderDoc 原生读取失败 | 不表示成功图像；可能由驱动、远程连接空闲超时或数据不可用引起。 | 检查第一个原生传输失败原因，不要用旧图像掩盖。 |
| 结构化节点预算耗尽 | `node_budget_exhausted` | 结构化对象投影达到 node 上限。 | 减少 `max_nodes` 或改用分页 `next_offset`。 |
| 未知 session_id | `session_not_found` | `list_artifacts` 显式传入的 `session_id` 不在当前 context 的 sessions 中。 | 用 `context status` 校对 ID；或直接省略 `session_id` 走全局扫描模式。 |
| 归属索引损坏 | `artifact_index_unreadable` / `artifact_index_invalid` | `artifact_ownership.json` 无法读取，或缺少必需字段（`path`/`store_root`/`context_id`/`session_id`/`size`/`mtime_ns`）。 | 检查 `cli_runtime_dir()/artifact_ownership.json` 是否被截断、篡改或与运行时目录错位；必要时删除该文件让其重建。 |
| `list_artifacts` 结果少于预期 | 记录被 `_file_stat` 或 size/mtime 一致性检查过滤 | 文件已被替换、删除或未真正落盘。 | 用 `rd.util.list_artifacts` 对比 `relative_path`，并对照原操作的 `saved_path`/`artifact_path` 复核。 |

其中，“no_artifacts_directory”在当前实现里更多表现为：artifact store 为空或未启用；“file_write_failed”通常由文件系统异常触发；“invalid_format”会映射到 `validation` 或 `runtime` 错误类别；“output_exists”不必然抛错，而应由上层决定是否需要幂等保护；“URI 型路径”（含 `://`）不会被登记到归属索引，因此不出现在 `list_artifacts` 结果中。

**章节来源**
- [docs/public-contract.md:1-100](file://docs/public-contract.md#L1-L100)
- [docs/troubleshooting.md:1-128](file://docs/troubleshooting.md#L1-L128)
- [rdc_tool/runtime/operations/export.py:1-120](file://rdc_tool/runtime/operations/export.py#L1-L120)
- [rdc_tool/runtime/artifact_index.py:41-110](file://rdc_tool/runtime/artifact_index.py#L41-L110)
- [rdc_tool/runtime/operations/util.py:106-134](file://rdc_tool/runtime/operations/util.py#L106-L134)
- [rdc_tool/core/render_service.py:600-660](file://rdc_tool/core/render_service.py#L600-L660)
- [rdc_tool/core/capture_queries.py:1-118](file://rdc_tool/core/capture_queries.py#L1-L118)

## 结论
RDC-Tool 的 Export 与 Artifact Store 共同构成一个清晰的可追溯数据流水线：
- 小型、可控结果可以在信封内传递，但要严格遵守公共契约中的大小、预算与格式化约定。
- 图像像素、buffer 字节、mesh 数据、shader 文本和潜在视频产物应写入 artifacts 目录。
- Artifact Store 提供 SHA-256 内容寻址、URI 引用和 metadata，便于在不同进程、任务或主机间去重和复核。
- `artifact_index` 在此基础上补充了归属维度：`_PATH_FIELDS`/`_PATH_LIST_FIELDS` 白名单界定什么算作“本操作产物”，`record_outputs` 把嵌套 dict/list 中的路径连同 `bundle_path` manifest 一起登记，而 `list_artifacts` 在无 `session_id` 时把 store 根扫描、归属记录与历史路径合并成一个项目级视图，在有 `session_id` 时严格限定到该会话。
- 成功的调用应被理解为“摘要可靠 + 产物可重建 + 归属可追溯”，而不是“一次 base64 传输完成即证明全部正确”。

推荐规范：
- **Agent/Human 操作后优先校验 `ok`、`error`、`artifact_path`、`saved_path`、`width/height`、`meta.format`。**
- **对二进制产物额外校验 size 与 sha256。**
- **在 CI 中把 artifacts 目录纳入可观察工件集，而不是只保留 JSON 信封。**
- **不要把 large result 转成 base64 塞进 NDJSON 或 batch 消息。**
- **项目级资产盘点使用省略 `session_id` 的 `list_artifacts`；精细定位某次会话产物时再传 `session_id`。**

这样既能充分利用 Artifact Store 的去重与证据能力，又能避免 envelope 过大导致传输或解析失败，同时让 Agent 具备稳定的项目级产物发现与生命周期管理能力。