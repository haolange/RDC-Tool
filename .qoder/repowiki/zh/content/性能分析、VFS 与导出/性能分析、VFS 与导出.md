# 性能分析、VFS 与导出

<cite>
**本文引用的文件**
- [perf_service.py](file://rdc_tool/core/perf_service.py)
- [perf 操作实现](file://rdc_tool/runtime/operations/perf.py)
- [vfs 操作实现](file://rdc_tool/runtime/operations/vfs.py)
- [vfs 树实现](file://rdc_tool/runtime/vfs_tree.py)
- [TSV 投影](file://rdc_tool/core/tsv_projection.py)
- [合约与产物收集](file://rdc_tool/core/contracts.py)
- [ArtifactStore](file://rdc_tool/utils/artifact_store.py)
- [artifact 载荷](file://rdc_tool/runtime/artifact_payloads.py)
- [导出操作](file://rdc_tool/runtime/operations/export.py)
- [工具参考](file://docs/tool-reference.md)
- [Agent 集成说明](file://docs/agent-integration.md)
- [Agent 模型说明](file://docs/agent-model.md)
- [测试用例：帧计时](file://tests/test_frame_timing.py)
</cite>

## 目录

1. [引言](#引言)
2. [项目结构与范围](#项目结构与范围)
3. [核心功能概览](#核心功能概览)
4. [性能计数器与帧计时](#性能计数器与帧计时)
5. [VFS 导航与路径解析](#vfs-导航与路径解析)
6. [Artifact Store 规则](#artifact-store-规则)
7. [导出报告与归档](#导出报告与归档)
8. [与 Agent 和自动化管道的关系](#与-agent-和自动化管道的关系)
9. [依赖关系图](#依赖关系图)
10. [性能注意事项](#性能注意事项)
11. [故障排查指南](#故障排查指南)
12. [典型用例](#典型用例)
13. [结论](#结论)

## 引言

本文面向运维工程师、性能分析师和自动化管道维护者，聚焦 RDC-Tool 在回放环境中的三项能力：

- **性能计数与帧计时**：使用原生 GPU 计数器获取完整回放帧的 GPU 时间、采样行为、可用性检查和统计收敛。
- **VFS 导航**：以 `rd.vfs.ls/tree/cat/resolve` 形式浏览 capture、draw、pass、资源与管线视图，并理解 tsv/json 投影与大型目录的性能约束。
- **导出与 Artifact Store**：texture、buffer、mesh、截图、shader bundle 等导出产物的存储、命名、可观测性和清理策略；正式归档何时适合作为证据、何时应改为路径引用或部分数据。

需要特别注意：**`artifacts` 字段是运行时导出的临时产物或内容寻址对象的引用，不等于 CI/release 构建的正式 release artifact。**

## 项目结构与范围

该仓库是一个 CLI + daemon/worker runtime 系统：

- CLI 通过 shell 命令暴露能力；Agent 不直接调用内部 Python 模块。
- 运行时以会话为单位打开 `.rdc` capture，并在 replay controller 之上执行 `rd.*` 操作。
- VFS 是会话状态的统一导航层，把事件、管线、资源和调试视图抽象为虚拟节点。
- PerfService 是对 RenderDoc 原生性能 API 的封装。
- Export 操作负责截图、纹理、buffer、mesh、shader bundle 等导出。
- ArtifactStore 是以 SHA256 为键的内容寻址存储，用于缓存和去重实际二进制产物。
- contracts 定义标准 JSON 信封，并为下游系统收集导出产物路径。

```mermaid
graph TB
    Client["外部调用者<br/>CLI、Agent 或自动化脚本"] --> Cmd["rdc-tool 命令入口"]
    Cmd --> Op["rd.* 操作分发层"]
    Op --> Perf["性能计数器<br/>perf.py / perf_service.py"]
    Op --> Vfs["VFS 导航<br/>vfs.py / vfs_tree.py"]
    Op --> Export["导出操作<br/>export.py"]
    Vfs --> Ops["其他 rd.* 工具调用"]
    Export --> Tex["纹理/Buffer/Mesh 导出"]
    Export --> Store["ArtifactStore"]
    Store --> Disk["分片磁盘存储<br/>sha256[:2]/sha256[2:4]/sha256"]
    Client --> Con["标准契约<br/>artifacts/projections/meta"]
```

**图表来源**
- [perf 操作实现:1-87](file://rdc_tool/runtime/operations/perf.py#L1-L87)
- [perf_service.py:28-130](file://rdc_tool/core/perf_service.py#L28-L130)
- [vfs 操作实现:1-52](file://rdc_tool/runtime/operations/vfs.py#L1-L52)
- [vfs 树实现:100-160](file://rdc_tool/runtime/vfs_tree.py#L100-L160)
- [导出操作:1-120](file://rdc_tool/runtime/operations/export.py#L1-L120)
- [ArtifactStore:90-170](file://rdc_tool/utils/artifact_store.py#L90-L170)

**章节来源**
- [tool-reference.md:1-40](file://docs/tool-reference.md#L1-L40)
- [Agent 模型说明:1-54](file://docs/agent-model.md#L1-L54)

## 核心功能概览

| 领域 | 主要入口 | 主要职责 | 适合自动化的输出 | 不适合直接当作完整证据的情况 |
|---|---|---|---|---|
| 性能计数器 | `rd.perf.get_frame_timing`、`sample_counters` | 枚举 GPU counter、采样 per-event 值、检测热点、测量整帧 GPU 时长 | per-counter 统计摘要、hotspot event_id、帧 timing samples | 驱动 unavailable、仅 warmup 值、非正数、incomplete sample |
| VFS | `rd.vfs.ls/tree/cat/resolve` | 标准化路径、校验 session、展开事件树和资源列表 | tsv、分页信息、节点元数据、canonical_tools | `/resources`、`/textures`、`/buffers` 全量展开体积巨大 |
| Artifact Store | `rd.util.list_artifacts/cleanup_artifacts` | sha256 CAS、去重、扫描、清理 | URI、sha256、MIME、字节数、时间戳 | 已删除临时文件后 URI 仍存在但本地不存在 |
| 导出 | `rd.export.screenshot/texture/buffer/mesh/shader_bundle` | 渲染回读、保存图像、生成包、写入 artifact store | artifact_path、saved_path、meta、provenance | 远端捕获的 PNG 不能证明 Android 设备最终呈现；原始二进制可能过大 |

**章节来源**
- [perf 操作实现:10-87](file://rdc_tool/runtime/operations/perf.py#L10-L87)
- [vfs 操作实现:10-52](file://rdc_tool/runtime/operations/vfs.py#L10-L52)
- [util 操作实现:88-120](file://rdc_tool/runtime/operations/util.py#L88-L120)
- [导出操作:1-120](file://rdc_tool/runtime/operations/export.py#L1-L120)

## 性能计数器与帧计时

### `perf.get_frame_timing` 原理

`rd.perf.get_frame_timing` 的行为由三个层级组成：

1. **操作分发层**：验证 `session_id`，取得当前 active event，然后异步执行一次完整的 GPU 帧测量，并把回放状态恢复到 original event。
2. **调度保护层**：通过 `preserving_event` 包装测量过程；如果底层 replay restore 失败，上下文记录更新为 `requires_restart`，并抛出带 `replay_restore_failed` 的标准错误。
3. **性能服务层**：从原生 RenderDoc API 读取 `FrameGPUDuration`，跳过 warmup，只保留用户请求的有效 samples。

```mermaid
sequenceDiagram
    participant Caller as "调用方"
    participant PerfOp as "rd.perf.get_frame_timing"
    participant Replay as "replay_access"
    participant Service as "measure_frame_gpu"
    participant Driver as "RenderDoc 原生控制器"

    Caller->>PerfOp: 传入 session_id、samples、warmup
    PerfOp->>Replay: 读取活跃事件
    PerfOp->>Service: preserving_event(wrapper)
    Service->>Driver: EnumerateCounters()
    Driver-->>Service: GPUCounter 集合
    Service->>Driver: DescribeCounter(FrameGPUDuration)
    Service->>Driver: GetRootActions()
    loop warmup + samples
        Service->>Driver: FetchCounters([FrameGPUDuration])
        Driver-->>Service: CounterValue
        alt warmup
            Service->>Service: 丢弃样本
        else 有效样本
            Service->>Service: 校验正数、有限浮点
        end
    end
    Service-->>PerfOp: {method,samples,range}
    Replay-->>Caller: 恢复原事件并返回结果
```

**图表来源**
- [perf 操作实现:10-38](file://rdc_tool/runtime/operations/perf.py#L10-L38)
- [perf_service.py:28-130](file://rdc_tool/core/perf_service.py#L28-L130)

### Counter 可用性条件

`get_frame_timing` 并不对任意驱动做自动降级。它要求以下条件全部成立：

| 条件 | 检查位置 | 失败含义 |
|---|---:|---|
| 参数合法：`samples ∈ [1,16]`、`warmup ∈ [0,4]` | measure_frame_gpu 开头 | Python 层 ValueError |
| 原生接口包含 `GPUCounter.FrameGPUDuration` | 枚举后比较枚举成员名 | 能力缺失 |
| `EnumerateCounters()` 返回的整数集合中包含该 counter | 枚举循环判断 | “未枚举” |
| `DescribeCounter` 的单位是秒、结果是 8 字节类型且结构匹配 | `_extract_counter_value` | 格式无效 |
| Capture 至少有一个 root action | `GetRootActions()` | 无回放事件范围 |
| 每次 fetch 返回一个 row，counter 正确、eventId 为 0 | sample 完整性检查 | incomplete sample |
| 所有非 warmup 样本为正数 | value <= 0 拒绝 | non-positive GPU timestamp |

这意味着：

- **能信任 GPU timestamp 的场景**：runtime 枚举到 `FrameGPUDuration`、fetch 返回完整一行、eventId 对应根事件、value > 0。
- **会退化的场景**：不是 fallback；只要任一必要前置不满足，整个调用失败并给出精确原因。
- **不要误用 Event duration 或 CPU time 作为 FrameGPU timestamp 替代**：代码明确声明“never aggregate event durations”，没有降级路径。

**章节来源**
- [perf_service.py:28-130](file://rdc_tool/core/perf_service.py#L28-L130)
- [测试用例：帧计时:17-77](file://tests/test_frame_timing.py#L17-L77)

### Sample Failure 分类

| 情形 | 错误码 | category | key detail | 处理建议 |
|---|---|---|---|---|
| 原生渲染库缺失 | CoreError | capability | 无 renderdoc module | 修复安装或运行时，而不是重试抓取 |
| 枚举不包含 FrameGPUDuration | frame_timing_unavailable | capability | reason=counter_missing_from_runtime_enum | 更换 runtime 或 capture/config |
| 枚举存在但不是该 counter | frame_timing_unavailable | capability | reason=counter_not_enumerated | 该 replay 配置不支持 |
| FetchCounters 抛异常 | frame_timing_sample_failed | runtime | reason=counter_fetch_failed | 不泄露 driver 内部细节，重试通常无用 |
| FetchCounters 返回值不完整 | frame_timing_sample_failed | runtime | reason=incomplete_counter_sample | 表明底层未完成采样，应视为本次回放不可用 |
| value 为零或负数 | ValueError（向上转为 runtime error） | 数值无效 | whole-replay duration must be positive | 排除 |
| value 非有限数 | ValueError | 数值无效 | nan/inf/underflow/overflow | 排除 |

自动化管道应当根据 category 区分“capability”和“runtime”错误，而不是统一重试。capability 错误通常是环境或不支持的问题；runtime 错误可能是 transient driver/fetch 异常，但仍应避免无限重试。

**章节来源**
- [perf_service.py:37-130](file://rdc_tool/core/perf_service.py#L37-L130)
- [测试用例：帧计时:27-77](file://tests/test_frame_timing.py#L27-L77)

### 统计收敛与 hotspots

当需要针对 per-event 性能做分析时，使用 `sample_counters` 和 `detect_hotspots`：

- `enumerate_counters` 返回每个 GPU counter 的 id、name、description、unit、result_type。
- `sample_counters` 过滤指定 eventId 区间，按 counter 聚合出 min/max/mean/p95/hotspot event，并对每个 counter 计算总体标准差。
- z-score 超过 `mean + 3 * std` 的 eventId 被标记为 anomaly_events。
- 对于只有一个样本的 counter，p95/std 不会报错；std 为 0 时跳过异常检测。
- hotspot 是该 counter 最大值对应的 eventId。

这些统计属于“辅助定位”，不应在没有反查 draw/event 明细的情况下直接认定为性能瓶颈。

```mermaid
flowchart TD
    Start["开始采样"] --> Enumerate["枚举可用的 GPU counter"]
    Enumerate --> Filter["过滤目标 counter_id 到原生枚举"]
    Filter --> Fetch["FetchCounters 获取 raw results"]
    Fetch --> Project{"是否在 [lo, hi] 范围内"}
    Project -->|否| NextSample["下一个采样点"]
    Project -->|是| BuildSamples["构建 per-event/per-counter 样本"]
    BuildSamples --> Summary["计算 per-counter min/max/mean/p95/hotspot"]
    Summary --> Std{"标准差大于零？"}
    Std -->|否| Hotspot["记录热点"]
    Std -->|是| Anomaly["标记高于 mean + 3*std 的事件"]
    Anomaly --> Hotspot
    Hotspot --> Result["返回 PerfResult"]
```

**图表来源**
- [perf_service.py:273-492](file://rdc_tool/core/perf_service.py#L273-L492)

**章节来源**
- [perf_service.py:224-492](file://rdc_tool/core/perf_service.py#L224-L492)

## VFS 导航与路径解析

### 支持的命令

VFS 相关的主要动作包括：

| 命令 | 主要用途 | 重要约束 |
|---|---|---|
| `vfs ls` | 列出当前节点的条目 | 是唯一接受 tabular projection 的动作 |
| `vfs tree` | 有界遍历目录树 | 默认最多 2000 节点，可通过 `max_nodes` 调整 |
| `vfs cat` | 查看某节点元数据/子入口 | 不返回 entries 列表 |
| `vfs resolve` | 解析路径对应的节点结构 | 可用于诊断路径是否可识别 |
| `vfs ls_raw` | 不在当前 API 实现中 | 当前 dispatch 只处理上述 action，其他 action 返回 unsupported vfs action |

当前 `dispatch` 实现没有 `ls_raw` 分支；未知 action 会被视为未支持的 vfs action。实践中应按需使用 `ls`、`tree`、`cat`、`resolve`。

**章节来源**
- [vfs 操作实现:10-52](file://rdc_tool/runtime/operations/vfs.py#L10-L52)

### 路径规范化与语义

`vfs_tree._vfs_normalize_path` 会把空路径和相对路径归一化为以 `/` 开头的路径，并把反斜杠替换为正斜杠。例如：

- `null`、空字符串 → `/`
- `draws/0` → `/draws/0`
- `\draws\0` → `/draws/0`
- `/draws//0` → `/draws/0`

节点分类包括：

| 顶层节点 | 是否需要 session | 内容 |
|---|---:|---|
| `/context` | 否 | 当前 context 快照 |
| `/artifacts` | 否 | artifact store 内容 |
| `/draws` | 是 | action tree、draw、children、pipeline、shaders |
| `/passes` | 是 | pass 列表及其 draw 范围 |
| `/resources` | 是 | 所有 texture 和 buffer |
| `/textures` | 是 | texture 清单 |
| `/buffers` | 是 | buffer 清单 |
| `/pipeline` | 是 | 当前 pipeline 快照 |
| `/shaders` | 是 | 当前绑定 shader |
| `/debug` | 否 | 调试焦点与入口提示 |

**章节来源**
- [vfs 树实现:17-33](file://rdc_tool/runtime/vfs_tree.py#L17-L33)
- [vfs 树实现:100-157](file://rdc_tool/runtime/vfs_tree.py#L100-L157)

### Session 校验与 draws 特殊语义

`rd.vfs` 在两条关键路径上强制校验 session：

1. 任何路径若需要会话且参数中没有 `session_id`，则尝试从 context snapshot 取出默认 session。
2. 如果仍无法获得 session，抛出 `session_required`，并提示通过 `capture open` 或显式 session 参数打开。

`/draws/<event_id>` 会进入专门的处理分支，解析索引并使用 replay_access 校验该 event。这保证 VFS 不只是字符串拼接，而是对回放状态做一定验证。

**章节来源**
- [vfs 树实现:159-198](file://rdc_tool/runtime/vfs_tree.py#L159-L198)

### tsv/json 投影

TSV 是“表格导航投影”，只在 `rd.vfs.ls` 中允许。其他 action 如果使用 projection 参数，会立即返回 validation 错误，说明哪些 action 支持 tabular projection。

TSV 行由 `project_rows` 生成，具备稳定 header、固定 format_version，并对 cell 内容进行制表符和换行转义。

关键点：

- `rd.vfs.ls` 支持 `projections.include_tsv_text`。
- `rd.util.list_artifacts` 同样支持 artifact 列表的 tsv 投影。
- JSON 仍是 canonical 协议；TSV 只是可选的列表投影。
- 深层嵌套运行时状态不要用 TSV；复杂结构继续使用 JSON。

**章节来源**
- [vfs 操作实现:10-26](file://rdc_tool/runtime/operations/vfs.py#L10-L26)
- [tsv 投影:1-52](file://rdc_tool/core/tsv_projection.py#L1-L52)
- [Agent 模型说明:27-40](file://docs/agent-model.md#L27-L40)

### 大型目录浏览注意事项

以下目录可能非常大：

- `/resources`：所有纹理和 buffer。
- `/textures`：texture 清单。
- `/buffers`：buffer 清单。
- `/draws`：事件树的根级别或深层 children。
- `/passes/<index>/draws`：某个 pass 内的 draw 搜索。

最佳实践：

1. 始终先用 `vfs ls --path /` 确认可用入口。
2. 对 draws 使用 `depth` 和 `max_nodes`，不要展开到叶子。
3. 对资源清单使用 `vfs ls` 或定向 `vfs cat`，而不是一次性加载完整 JSON。
4. 对 large drawtree，只取需要的 `event_id`，再调用 `rd.event.get_action_details`。
5. 对 pass draws，设置合理的 `max_results`，避免一次检索数百甚至数千个 draw。
6. 对资源只读属性查询即可，不要把大 resource data 当作普通导航字段。

**章节来源**
- [vfs 树实现:200-336](file://rdc_tool/runtime/vfs_tree.py#L200-L336)
- [Agent 模型说明:27-47](file://docs/agent-model.md#L27-L47)

## Artifact Store 规则

### 存储布局

ArtifactStore 使用 SHA256 作为内容地址，目录结构类似对象存储：

```
<store_root>/<sha256[:2]>/<sha256[2:4]>/<sha256>
```

每条 artifact 可通过 `rdc-tool://artifacts/<prefix1>/<prefix2>/<sha256>` URI 引用。相同内容的多个写入会去重。

### 写入流程

- `store(data)` 对内存字节计算 SHA256，创建两级分片目录，先写 `.tmp` 再原子 rename。
- `store_file(path)` 对流式文件进行分段 hash，再以 64 KiB chunk 拷贝到 CAS。
- 若目标 sha256 已存在，直接跳过写入，复用现有文件。
- 写入异常时会尝试删除临时文件，避免残留 `.tmp`。
- 元数据包含 MIME、suffix、byte length、stored_ts。

**章节来源**
- [ArtifactStore:1-170](file://rdc_tool/utils/artifact_store.py#L1-L170)

### 可观测性与查询

`list_artifacts(prefix="")` 递归扫描 store，忽略 `.tmp` 后缀，并按 modified_ts 倒序返回：

| 返回字段 | 含义 |
|---|---|
| `path` | 存储根下的绝对路径 |
| `relative_path` | 相对于 store_root 的路径 |
| `byte_size` | 文件大小 |
| `created_ts` / `modified_ts` | 毫秒时间戳 |

这使自动化可以基于前缀过滤、年龄上限和总大小限制做治理。

**章节来源**
- [ArtifactStore:180-253](file://rdc_tool/utils/artifact_store.py#L180-L253)
- [util 操作实现:88-120](file://rdc_tool/runtime/operations/util.py#L88-L120)

### 清理策略

`cleanup_artifacts(older_than_ms=None, prefix="", max_total_bytes=None)` 支持两种约束：

1. **年龄上限**：删除修改时间早于阈值的所有 artifact。
2. **空间上限**：按 oldest-first 顺序删除，直到总量小于等于阈值。

两次删除会在同一次调用中独立执行，因此“older_than_ms”可以先缩小候选集，“max_total_bytes”再进一步压缩。

建议自动化策略：

- 长期运行任务使用后缀前缀隔离不同 job 的 artifacts。
- 定期清理旧于任务生命周期上限的文件，例如多小时前或更久。
- 设定 CI runner 上 artifact store 的最大容量，防止单次大数据导出占满磁盘。
- 不在清理后立即假设所有 `rdc-tool://` URI 仍然可访问；URI 表示过去成功存盘的内容，但不承诺远程可达性或进程存活。

```mermaid
flowchart TD
    Start["cleanup_artifacts"] --> Scan["scan store.rglob('*', ignore .tmp)"]
    Scan --> AgeFilter{"older_than_ms 已设置？"}
    AgeFilter -->|是| DeleteOld["删除超龄 artifact"]
    AgeFilter -->|否| SizeCheck{"max_total_bytes 已设置？"}
    DeleteOld --> SizeCheck
    SizeCheck -->|是| SortOldest["按 modified_ts 升序排列"]
    SizeCheck -->|否| End["返回已删除列表和释放字节数"]
    SortOldest --> TrimLoop{"总量仍超过上限？"}
    TrimLoop -->|是| DeleteOldest["删除最旧的 artifact"]
    TrimLoop -->|否| End
    DeleteOldest --> TrimLoop
```

**图表来源**
- [ArtifactStore:247-295](file://rdc_tool/utils/artifact_store.py#L247-L295)

**章节来源**
- [ArtifactStore:247-321](file://rdc_tool/utils/artifact_store.py#L247-L321)
- [util 操作实现:108-120](file://rdc_tool/runtime/operations/util.py#L108-L120)

## 导出报告与归档

### 导出类型

当前 export operation 覆盖：

| 操作 | 输入重点 | output artifacts | 体积/观测注意 |
|---|---|---|---|
| `screenshot` | session、target、event、format、output_path、include_alpha | PNG/JPG/EXR/HDR 图像 | 分辨率越大体积越大；多格式导出会产生多个 saved_path |
| `texture` | session、texture_id、subresource、output_path | 纹理 readback 或容器元数据 | 可能非常大，不建议 base64 入响应体 |
| `buffer` | session、buffer_id、offset、size、output_path | buffer 数据文件 | 应明确 size，否则读回完整 buffer 成本极高 |
| `mesh` | session、event、mesh config | mesh export 产物 | 取决于 draw 顶点数和面片数 |
| `shader_bundle` | event_id、output_dir、flag 控制 | binary/reflection/disassembly 文件和 bundle.json | 反汇编可能很大；二进制导出可能产生不可编辑 IR/DXIL |
| `cbuffer_dump` | stages、slots、output_dir、max_bytes | constant buffer 结构和可选 raw bin | 默认 1 MiB 窗口；raw 可截断 |

**章节来源**
- [导出操作:1-120](file://rdc_tool/runtime/operations/export.py#L1-L120)
- [导出操作:317-440](file://rdc_tool/runtime/operations/export.py#L317-L440)

### Screenshot 与 Texture 导出

`screenshot` 会：

- 解析目标 texture，包括 framebuffer、render target、present target。
- 选择用户请求和推荐格式的交集。
- 根据 event、output slot 和资源名生成稳定的 stem。
- 调用纹理导出保存图像，填充 width、height、binding_truth_level、visual_truth_level、evidence_truth_level 等字段。
- 单格式返回单个 artifact_path/saved_path/image_path，多格式返回 exports 数组。

需要注意：

- 远端捕获上的本地 PNG 导出不能作为“Android 设备已经绘制目标画面”的最终证据。
- 视觉质量和证据质量要分开看待：quality 和 evidence truth level 都是描述字段，消费者仍需结合 capture 身份、driver 和 replay 条件判断。
- 如果 visual_target 解析失败，调度器会尽量恢复原 event，并附带 `original_error_code` 和 restoration 标记。

**章节来源**
- [Agent 集成说明:44-47](file://docs/agent-integration.md#L44-L47)
- [导出操作:25-241](file://rdc_tool/runtime/operations/export.py#L25-L241)

### Shader Bundle 和 Cbuffer Dump

`shader_bundle` 会为每个 stage 导出：

- binary（可选）
- reflection（可选）
- disassembly（可选），并包含 target、encoding、is_raw_spirv_asm、source_hash 和 edit_plan

bundle 写入 `shader_bundle.json`，标记 complete 和 failure 列表。失败不会中断整个调度；某些 kind 可 partial 不可用。

`cbuffer_dump`：

- 默认最大窗口 1 MiB。
- 如果 `include_raw=true`，会对每个 buffer 尝试截取 window。
- truncated 的 raw export coverage 是合规部分退化信号。
- decode_error 表示结构化解码不可用，但 raw bytes 可能仍存在。

**章节来源**
- [导出操作:317-440](file://rdc_tool/runtime/operations/export.py#L317-L440)

### Initial Provenance 与 Inline Byte Size

`initial_provenance` 反映资源初始 contents 的可追溯性：

- 它来自回放后端保存的 resource 初始化记录。
- 对某些 D3D12 资源或 partial subresource 情况，可能拒绝或只能映射部分 chunk。
- 它在纹理导出和 buffer 查询中用作 `replay_state_restored=true, initial_provenance` 的一部分事实描述。

关于“inline byte size”：当前仓库中未见名为 `inline_byte_size` 的统一导出字段。与 inline 相关的语义更常见的是“base64/base64 长度/内联 payload”这类设计；文档中明确存在的限制出现在 buffer read 的契约说明——当请求 base64 内联时存在 1 MiB 限制，避免 JSON 响应膨胀。导出二进制时，通常应写入 artifact store 并通过 artifact_path、sha256、mime 和 size_bytes 引用，而不是把整个图像或 buffer 放入 JSON。

**章节来源**
- [replay_read initial_provenance 使用位置:389-418](file://rdc_tool/runtime/texture_export.py#L389-L418)
- [合约：基础 artifact 构造:39-86](file://rdc_tool/core/contracts.py#L39-L86)
- [artifact 载荷:10-44](file://rdc_tool/runtime/artifact_payloads.py#L10-L44)
- [工具参考：buffer.read 契约:27-46](file://docs/tool-reference.md#L27-L46)

### Artifact 与产物收集的边界

`core.contracts.collect_artifact_candidates` 会从如下字段收集产物：

- `artifact_path`
- `saved_path`
- `image_path`
- `diff_path`
- `values_path`
- `report_path`
- `artifact_url`
- `details_json_url`
- `url`
- `exports` 中符合条件的项

因此，导出操作的 `artifact_path`、`saved_path`、`image_path`、`width`、`height`、`meta` 等字段不仅供上层人类阅读，还参与下游系统的 artifact 发现。

**章节来源**
- [合约：产物收集:110-200](file://rdc_tool/core/contracts.py#L110-L200)
- [导出操作:180-241](file://rdc_tool/runtime/operations/export.py#L180-L241)

## 与 Agent 和自动化管道的关系

### 适合的证据

- **frame timing result**：当 method 为 gpu_timestamp_full_replay、valid=True、includes_initial_contents=False、scope=single_queue_complete_replay，并且 samples 来源于实际 GPU 帧时，适合作为“整帧 GPU 工作持续时间”的证据。
- **hotspot event_id + action details**：性能热点需要先定位到 draw/event，再通过事件级工具验证 draw 名称、topology、shader 和 pipeline state。
- **texture screenshot + provenance + truth level**：可说明“该 texture 在给定 replay event 的渲染回读结果”。
- **artifact_uri + sha256 + mime + bytes**：可作为去重、校验和审计链证据。
- **shader bundle metadata + edited plan**：配合 edit_plan 可判断可编辑性和安全替换步骤。

### 不适合或需谨慎的证据

- **local PNG on host captured from remote execution**：Agent 集成说明明确提示，本地 PNG 导出不能证明 Android 设备已呈现画面。
- **超大 artifact**：full texture readback、unbounded buffer dump、disassembly、raw shader content 可能显著增大 artifact store 和传输体积。
- **VFS full listings**：`/resources`、`/textures`、`/buffers` 不适合一次性展开；应采用 `vfs ls` 筛选后定向读取。
- **仅凭 p95/hotspot 结论**：这些只是统计信号，不是根因证明。

### 何时选择 Partial 或 Path-Only

| 场景 | 推荐方式 | 理由 |
|---|---|---|
| texture 超过几兆像素 | 导出为 artifact file，引用 sha256 和 path | 避免内联 image 数据 |
| large buffer 仅需偏移片段 | 用 offset/size 明确 window，必要时开启 truncated coverage | 避免不必要的全量回读 |
| shader disassembly 极大 | 禁用二进制或不需要的 kind，或限定 disassembly target | 降低包体积 |
| 远端截图仅用于快速差异 | 生成 PNG 后走 diff_images，同时保存 report artifact | 差异指标小，原始图像另存 |
| long-running CI job 积累 artifact | 使用 `cleanup_artifacts(older_than_ms, max_total_bytes)` | 控制 disk growth |

**章节来源**
- [Agent 集成说明:1-47](file://docs/agent-integration.md#L1-L47)
- [Agent 模型说明:27-54](file://docs/agent-model.md#L27-L54)
- [util 操作实现:88-120](file://rdc_tool/runtime/operations/util.py#L88-L120)

## 依赖关系图

```mermaid
classDiagram
    class PerfOperation {
        +dispatch(action, args) Outcome
        +_guard_rejection()
    }

    class PerfService {
        +enumerate_counters(session_id, session_manager)
        +sample_counters(session_id, range, counter_ids, session_manager)
        +detect_hotspots(session_id, session_manager)
        -_lazy_import_renderdoc()
    }

    class VfsOperation {
        +dispatch(action, args) Outcome
        +_guard_rejection()
    }

    class VfsTree {
        +_vfs_normalize_path(path)
        +_vfs_require_session_id(path, args)
        +_vfs_call(tool_name, args)
    }

    class ExportOperation {
        +dispatch(action, args) Outcome
        +screenshot(...)
        +texture(...)
        +buffer(...)
        +mesh(...)
        +shader_bundle(...)
    }

    class ArtifactStore {
        +store(data, mime, suffix, meta)
        +store_file(path, mime, suffix, meta)
        +list_artifacts(prefix)
        +cleanup_artifacts(...)
        +get_path(sha256)
    }

    class Contracts {
        +make_artifact_from_path(...)
        +collect_artifact_candidates(payload)
        +canonical_success(...)
        +canonical_error(...)
    }

    PerfOperation --> PerfService : "调用"
    VfsOperation --> VfsTree : "解析路径"
    VfsTree --> ExportOperation : "间接委托 rd.*"
    ExportOperation --> ArtifactStore : "存储产物"
    Contracts --> ExportOperation : "产物收集"
```

**图表来源**
- [perf 操作实现:1-87](file://rdc_tool/runtime/operations/perf.py#L1-L87)
- [perf_service.py:224-627](file://rdc_tool/core/perf_service.py#L224-L627)
- [vfs 操作实现:1-52](file://rdc_tool/runtime/operations/vfs.py#L1-L52)
- [vfs 树实现:100-253](file://rdc_tool/runtime/vfs_tree.py#L100-L253)
- [导出操作:1-241](file://rdc_tool/runtime/operations/export.py#L1-L241)
- [ArtifactStore:90-321](file://rdc_tool/utils/artifact_store.py#L90-L321)
- [合约：产物收集:90-200](file://rdc_tool/core/contracts.py#L90-L200)

## 性能注意事项

### 性能计数器

- `get_frame_timing` 只做一次完整 replay GPU timestamp 查询，不会聚合 per-event 时长。
- Warmup 样本不参与 final values。
- samples 越多越稳健，但每额外样本会增加一次 native FetchCounters 调用。
- `sample_counters` 会枚举 counter、描述 counter、fetch 所有 event 的数据，然后过滤区间；对长 capture 开销较高。
- detect_hotspots 是全 capture 扫描 GPU duration counter，应限制 top_k 并在明确目的下调用。

### VFS

- VFS 节点会触发真实 rd.* 调用，例如 event/action/pipeline/resource。
- `/draws`、`/passes`、`/resources`、`/textures`、`/buffers` 都可能返回大量条目。
- tree 模式受 `max_nodes` 控制，超出预算时返回 truncated 标记。
- tsv 只适用于扁平行数据，嵌套结构应保持 JSON。

### 导出

- screenshot 的多格式导出会并行保存多个图像；多 format request 会增加 I/O 和体积。
- texture/buffer 导出必须明确 subresource、offset 和 size。
- shader_bundle 的二进制、reflection、disassembly 都可能在单一 task 中累计较大。
- cbuffer_dump 的 raw window 默认 1 MiB；即使结构化展示较小，raw dump 也可增长 artifact store。
- ArtifactStore 虽然去重，但如果同一 run 多次生成不同内容或不同 suffix，仍会重复占用磁盘。

[本节为通用性能指导，未直接分析具体代码片段]

## 故障排查指南

### 帧计时失败

| 现象 | 先检查 | 常见修复 |
|---|---|---|
| capability=failure，reason=counter_missing_from_runtime_enum | RenderDoc runtime 版本是否与 capture 匹配 | 升级到支持 FrameGPUDuration 的 runtime |
| capability=failure，reason=counter_not_enumerated | 当前 replay 配置是否包含该 counter | 保持与原始 capture/enumeration 一致 |
| runtime failure，reason=counter_fetch_failed | 底层 FetchCounters 是否抛异常 | 不暴露 driver 细节，一般不靠重试解决 |
| runtime failure，reason=incomplete_counter_sample | fetch 返回行数是否为 1，eventId 是否为 0 | 判定该次回放采样不完整 |
| ValueError/value<=0 | GPU duration 是否为非正数 | 排除样本或判定 capture/backend 异常 |

此外，若 replay restore 失败，上下文会变为 requires_restart；应关闭并重新打开 session，而不是继续采样后续事件。

**章节来源**
- [perf_service.py:28-130](file://rdc_tool/core/perf_service.py#L28-L130)
- [测试用例：帧计时:27-77](file://tests/test_frame_timing.py#L27-L77)

### VFS 路径或 session 问题

| 现象 | 原因 | 修复 |
|---|---|---|
| `session_required` | 路径需要 session，但没有传递 session_id 也没有活跃 context | 打开 capture 或使用 --daemon-context/--session-id |
| `projection_not_supported` | 对 tree/cat/resolve 传了 projection | 只对 ls 使用 tsv 投影 |
| unsupported vfs action | action 不是 ls/tree/cat/resolve | 使用已实现的 action |
| invalid path segment | draws/index 非整数 | 传入数字 event_id |
| upstream truncated | 下层工具返回分页截断 | 用 pagination 或 next page token 再次调用 |
| upstream max_nodes exceeded | VFS tree 自身达到预算 | 调小 depth 或 max_nodes |

**章节来源**
- [vfs 操作实现:10-52](file://rdc_tool/runtime/operations/vfs.py#L10-L52)
- [vfs 树实现:159-198](file://rdc_tool/runtime/vfs_tree.py#L159-L198)

### Artifact Store 不可见或删除

| 现象 | 解释 | 处理方式 |
|---|---|---|
| `list_artifacts` 为空 | store 根目录不存在或没有非 `.tmp` 文件 | 先确认 artifact_store 启动路径 |
| 有 URI 但本地路径丢失 | 文件已被 cleanup 或其他进程删除 | 不假定 URI=永远可访问，可重新导出 |
| `.tmp` 未出现在列表 | 正常：清理扫描忽略临时后缀 | 检查是否存在写入半完残文件 |
| 重复写入没有增加体积 | 相同 sha256 已存在 | 这是预期去重行为 |
| 清理后 frees_bytes 很小 | 未命中 older_than_ms 或未达 max_total_bytes | 确认时间戳与阈值 |

**章节来源**
- [ArtifactStore:219-321](file://rdc_tool/utils/artifact_store.py#L219-L321)
- [util 操作实现:88-120](file://rdc_tool/runtime/operations/util.py#L88-L120)

### 导出产物不一致

- 如果 `summary_degraded_reasons` 非空，可视化或证据链条存在已知退化。
- screenshot 的 binding_truth_level、visual_truth_level、evidence_truth_level 分层描述可信度，不要把它们等同于“完全正确”。
- shader disassembly 的 target/source_encoding 必须与 edit_plan 一致。
- cbuffer_dump 的 truncated raw export 是故意裁剪的信号，不代表 buffer 一定损坏。

**章节来源**
- [导出操作:180-241](file://rdc_tool/runtime/operations/export.py#L180-L241)
- [导出操作:317-440](file://rdc_tool/runtime/operations/export.py#L317-L440)

## 典型用例

下面给出一条在一次回放中完成 performance analysis、resource navigation、texture export 和 artifact archival 的自动化流程。

```mermaid
sequenceDiagram
    participant Orchestrator as "编排脚本"
    participant Cli as "rdc-tool CLI"
    participant Daemon as "daemon/context"
    participant Vfs as "VFS 层"
    participant Perf as "perf_service"
    participant Export as "export 操作"
    participant Store as "ArtifactStore"

    Orchestrator->>Cli: context status / doctor
    Orchestrator->>Cli: capture open --file case.rdc
    Orchestrator->>Cli: capture open replay
    Orchestrator->>Cli: perf get_frame_timing(samples=4,warmup=1)
    Perf->>Daemon: Enumerate/Fetch counters
    Daemon-->>Perf: GPU timestamp samples
    Perf-->>Orchestrator: {samples,valid,range,counter_id}
    Orchestrator->>Cli: vfs tree --path /draws --depth 1 --max-nodes 1000 --format json
    Orchestrator->>Cli: vfs ls --path /resources --format tsv
    Orchestrator->>Cli: export screenshot --event-id TARGET_EVENT
    Export->>Store: 保存图像 artifact
    Orchestrator->>Cli: export texture --texture-id TEXTURE_ID
    Export->>Store: 保存纹理 artifact
    Orchestrator->>Cli: util list_artifacts --format tsv
    Store-->>Orchestrator: artifacts 列表/sha256/大小/时间
    Orchestrator->>Cli: util cleanup_artifacts --older-than-ms --prefix task-123
```

**图表来源**
- [perf 操作实现:10-38](file://rdc_tool/runtime/operations/perf.py#L10-L38)
- [vfs 操作实现:10-52](file://rdc_tool/runtime/operations/vfs.py#L10-L52)
- [导出操作:1-241](file://rdc_tool/runtime/operations/export.py#L1-L241)
- [util 操作实现:88-120](file://rdc_tool/runtime/operations/util.py#L88-L120)

### 分步说明

1. **准备上下文**  
   先执行 doctor 和 context status，确认可用 tool catalog、daemon context、capture 和 replay 状态。

2. **打开 capture 与 replay**  
   使用 `capture open` 打开 `.rdc`，再使用 `capture open replay` 建立 session。如果需要远端主机回放，应在 open replay 选项中明确 remote_id。

3. **采集帧计时**  
   使用 `perf get_frame_timing`，优先用多个 sample 与少量 warmup。只接受 valid=True 且 method=_GPU timestamp_full_replay 的结果；category=capability 的错误应视为本次回放无法提供本机 GPU timestamp。

4. **枚举 draw 与资源**  
   使用 `vfs tree --path /draws --max-nodes` 找到目标 event；使用 `vfs ls --path /resources --format tsv` 或 `/textures`/`/buffers` 缩小范围，再用定向 `vfs cat` 读取具体资源的元数据。

5. **导出 texture 与 screenshot**  
   对目标 texture 调用 `export texture`，同时对需要可视证据的位置调用 `export screenshot`。让结果写入 artifact store，并通过 artifact_path、sha256、mime、bytes 引用，而不是把二进制内联到 JSON。

6. **归档证据**  
   使用 `util list_artifacts` 收集最终产物，并记录 uri/sha256/mime/size/metadata。如果产物来自该次 agent task 的中间态，使用前缀或上下文 ID 区分；如果是正式发布归档，应由上层流水线复制到发布位置并重签名。

7. **清理临时产物**  
   任务结束后可调用 `cleanup_artifacts`，按 older_than_ms 或 max_total_bytes 收缩 artifact store。不要在尚未完成报告前清理最新产物。

**章节来源**
- [Agent 模型说明:1-54](file://docs/agent-model.md#L1-L54)
- [perf_service.py:28-130](file://rdc_tool/core/perf_service.py#L28-L130)
- [vfs 树实现:100-200](file://rdc_tool/runtime/vfs_tree.py#L100-L200)
- [导出操作:1-241](file://rdc_tool/runtime/operations/export.py#L1-L241)
- [ArtifactStore:219-321](file://rdc_tool/utils/artifact_store.py#L219-L321)

## 结论

这套体系的关键在于“可观测且有限的自动化”：

- 性能方面，整帧 GPU 时间必须依赖原生 `FrameGPUDuration` 的能力检查；当能力不足或 fetch 不完整时，不应伪装成可用，也不应盲目退化为 CPU/time/event 合计。
- VFS 提供了统一的 capture/navigation 视角，但对 large 目录必须限深、限节点、限定向读取。
- 导出产物通过 artifact store 去重与哈希化，但 artifact store 是运行时产物层，不等同于 release 产物；自动化应以 sha256、URI、MIME 和 size_bytes 作为可审计标识。
- Agent/Automation 应优先保存 path-only 引用或小体积 metadata，仅对真正需要的证据落盘完整二进制；必要时使用 partial、truncated coverage 或 windowed read 来控制体积。
- 最后，任何性能与导出结论都必须关联 session、capture、driver、event、provenance 和 degradation reasons，才能构成可信证据。