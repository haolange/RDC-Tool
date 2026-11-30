# VFS 导航工具

<cite>
**本文引用的文件**   
- [rdc_tool/runtime/operations/vfs.py](file://rdc_tool/runtime/operations/vfs.py)
- [rdc_tool/runtime/vfs_tree.py](file://rdc_tool/runtime/vfs_tree.py)
- [rdc_tool/core/tsv_projection.py](file://rdc_tool/core/tsv_projection.py)
- [rdc_tool/cli.py](file://rdc_tool/cli.py)
- [tests/test_vfs.py](file://tests/test_vfs.py)
- [docs/tools.md](file://docs/tools.md)
</cite>

## 目录
1. [简介](#简介)
2. [定位与入口](#定位与入口)
3. [什么是 VFS 虚拟文件系统](#什么是-vfs-虚拟文件系统)
4. [可用操作总览](#可用操作总览)
5. [路径解析规则](#路径解析规则)
6. [条目类型与返回结构](#条目类型与返回结构)
7. [tsv/json 投影说明](#tsvjson-投影说明)
8. [递归 tree 的限制与规模控制](#递归tree的限制与规模控制)
9. [常用工作流](#常用工作流)
10. [失败场景与排查](#失败场景与排查)
11. [性能与容量约束](#性能与容量约束)
12. [结论与设计边界](#结论与设计边界)

## 简介
VFS（虚拟文件系统）导航工具不是操作系统根文件系统，也不是一个通用文件 API。它是围绕一次 RDC 回放会话构建的虚拟节点视图，把捕获时的运行时信息、树状事件结构、管线状态、资源清单和导出产物组织成 `/`、`/draws`、`/passes`、`/resources`、`/textures`、`/buffers`、`/pipeline`、`/shaders`、`/artifacts`、`/context`、`/debug` 等路径，让浏览和分析流程更直观。

核心目标是：先通过 VFS 了解当前上下文中有哪些可视化的“文件夹”和“对象”，再用对应的 canonical 工具读取详细数据。它适合发现、筛选和批读，不适合当成 `open/read/write/close` 式的普通文件系统实现使用。

## 定位与入口
VFS 的 CLI 命令位于 `rdc-tool vfs <action>`，其中常用子命令为：
- `rdc-tool vfs ls`：列出指定路径下的条目。
- `rdc-tool vfs tree`：递归浏览层级。
- `rdc-tool vfs cat`：读取某个节点的数据摘要。
- `rdc-tool vfs resolve`：解析路径并返回标准化节点。

这些参数最终经过命令行解析器传给底层 dispatch，再由 `rdc_tool/runtime/operations/vfs.py` 中的统一分发函数根据 action 分支处理。tree 命令额外接受 `--depth` 和 `--max-nodes`；ls 在支持表格投影时会输出 tsv 结果。

**本节参考来源**
- [cli.py:1470-1484](file://rdc_tool/cli.py#L1470-L1484)
- [docs/tools.md:17-27](file://docs/tools.md#L17-L27)

## 什么是 VFS 虚拟文件系统
VFS 的路径映射的是“运行时视角”，而不是宿主 OS 上的磁盘路径。关键差异如下：

| 特性 | 操作系统文件系统 | VFS 虚拟文件系统 |
|---|---|---|
| 根含义 | 主机根分区或驱动器挂载点 | RDC-Tool 虚拟命名空间起始符 |
| 写入能力 | open/write/close 等 | 导航与查询为主；不包含通用写文件语义 |
| 数据来源 | 内核与驱动文件系统接口 | replay、上下文快照、事件树、资源清单、导出制品 |
| session 要求 | 通常由进程权限控制 | 多数路径需要会话；缺失时明确报错 |
| 典型用途 | 系统管理与脚本 I/O | 分析渲染、管线、资源和制品 |

例如：
- `/context`：不访问磁盘，而是取当前上下文快照。
- `/draws`：来自动作树，表示一次抓取中的可导航事件。
- `/resources` / `/textures` / `/buffers`：来自资源清单，是捕获期间发现的图形资源视图。
- `/pipeline` / `/shaders`：基于管道状态与绑定着色器构造的可浏览视图。
- `/artifacts`：最近的导出和制品，而不是任意目录。

因此，不要把 `/foo/bar.png` 当作绝对磁盘路径，除非它是 artifact 的真实路径且该位置确实作为制品被注册到上下文中；一般也不要把 VFS 当成可以随意创建、移动或删除文件的 API。

**本节参考来源**
- [vfs_tree.py:14-65](file://rdc_tool/runtime/vfs_tree.py#L14-L65)
- [vfs_tree.py:112-149](file://rdc_tool/runtime/vfs_tree.py#L112-L149)
- [vfs_tree.py:150-200](file://rdc_tool/runtime/vfs_tree.py#L150-L200)

## 可用操作总览

### `vfs ls`
列出当前路径下的条目。返回结构包括：
- `path`：标准化后的 VFS 路径。
- `node`：当前节点的元信息。
- `entries`：直接子条目的列表。
- `projections`：当启用 tabular projection 时，包含列头、行数据和 TSV 文本。

重要约束：
- 仅 `ls` 支持 tabular projection。其他操作若传 `projection` 会直接返回校验错误。
- entries 的顺序依赖上游数据的顺序，而不是按 name 排序；VFS 没有声明按名称排序的稳定约定。
- 对于大集合（如 `/resources`、`/textures`、`/buffers`），不建议全量展开，应先用列表筛选，再定向获取详情。

输入参数：
- `path`：必需，用于确定当前目录。
- `projection`：可选，tabular projection 请求。
- `include_tsv_text`：可选，决定是否在 projection 中追加完整 TSV 文本。
- `session_id`：对需要会话的路径有效；部分路径会从运行上下文中提取默认会话 ID。

返回字段示例结构：
```
{
  "path": "/draws",
  "node": { ... },
  "entries": [
    { "name": "...", "path": "...", "kind": "object" }
  ],
  "projections": {
    "tabular": {
      "header": [...],
      "rows": [[...], ...],
      "tsv_text": "..." 
    }
  }
}
```

**参考实现位置**
- [operations/vfs.py:12-37](file://rdc_tool/runtime/operations/vfs.py#L12-L37)

### `vfs tree`
递归查看 VFS 层级，但带严格限制。它会调用底层 tree 构建逻辑，并维护预算计数：
- `depth`：递归深度，未提供时为 `2`。
- `/draws/<event_id>` 在 tree 模式下不会立即加载完整的 action details，而是返回摘要节点，标记 `detail_deferred=true` 并提示下一步工具。
- `max_nodes`：全局可发射节点预算，默认值为 `2000`。
- `truncated` 与 `truncation_reason`：用于标识是否达到预算或被上游分页截断。

tree 的典型返回结构：
```
{
  "path": "/",
  "tree": { "name": ..., "children": [...] },
  "max_nodes": 2000,
  "emitted_nodes": 4,
  "truncated": true,
  "truncation_reason": "max_nodes_exceeded"
}
```

注意：`truncation_reason` 为 `upstream_pagination_truncated` 时表示上游数据结构本身有分页截断，而不是本地 `max_nodes` 耗尽；而 `max_nodes_exceeded` 表示达到了 VFS 自己的节点预算。

**参考实现位置**
- [operations/vfs.py:40-48](file://rdc_tool/runtime/operations/vfs.py#L40-L48)
- [test_vfs.py:139-171](file://tests/test_vfs.py#L139-L171)

### `vfs cat`
读取目标节点的抽象数据，常用于：
- 查看当前上下文：`/context`。
- 查看 draws 路径下某个事件的 pipeline/shaders 摘要。
- 查看纹理或 buffer 的 data readback container 或 usage 视图。

`cat` 不输出 `entries`，而是返回包含 `node.data` 的结构化内容。对 shader 不可用或未被绑定的情况，会以 unavailable node 的形式返回错误信息。

**参考实现位置**
- [operations/vfs.py:38-39](file://rdc_tool/runtime/operations/vfs.py#L38-L39)
- [vfs_tree.py:66-85](file://rdc_tool/runtime/vfs_tree.py#L66-L85)

### `vfs resolve`
规范化路径并返回稳定节点元信息，便于下游检查路径是否有效、是否需要会话、canonical tools 是什么。它返回 `node`，但不强制遍历整个子树。

**参考实现位置**
- [operations/vfs.py:40-48](file://rdc_tool/runtime/operations/vfs.py#L40-L48)

### 关于 `ls_raw`
在当前源码中，没有名为 `ls_raw` 的独立 VFS action。VFS 对“原始条目”的定义体现在以下层次：

1. 外层 VFS dispatcher 对 `ls` 返回 `entries`。
2. 如果请求了 tsv projection，则进一步生成 `projections.tabular` 以及可选的 `tsv_text`。
3. `_vfs_entry` / `_vfs_node` 生成的条目是稳定键：`name`、`path`、`kind`、`title`、`summary`、`exists`、`requires_session`、`canonical_tools`。

如果你希望拿到下游可直接消费的原始表记录：
- 优先用 `vfs ls` + TSV projection。
- 或者用 `vfs ls` 获取结构化 entries，并在下游代码中对每个 entry 调用对应 tool 进行批读取。
- 不要把“无 projection 就是 raw，有 projection 就是 transformed”简单理解为同一 JSON 对象的两种展示；TSV projection 会经过列规范化和转义。

**参考实现位置**
- [operations/vfs.py:23-37](file://rdc_tool/runtime/operations/vfs.py#L23-L37)
- [vfs_tree.py:22-42](file://rdc_tool/runtime/vfs_tree.py#L22-L42)

**本节参考来源**
- [operations/vfs.py:12-48](file://rdc_tool/runtime/operations/vfs.py#L12-L48)
- [vfs_tree.py:22-42](file://rdc_tool/runtime/vfs_tree.py#L22-L42)
- [test_vfs.py:12-18](file://tests/test_vfs.py#L12-L18)
- [test_vfs.py:139-171](file://tests/test_vfs.py#L139-L171)

## 路径解析规则
VFS 路径解析的核心逻辑位于 `_vfs_normalize_path` 与 `_vfs_parts`：

| 输入形式 | 归一化行为 | 示例 |
|---|---|---|
| 空值 | 归一化为 `/` | `None` → `/` |
| 空字符串 | 归一化为 `/` | `""` → `/` |
| 前导反斜杠 | 替换为正斜杠 | `\foo\bar` → `/foo/bar` |
| 无前导斜杠 | 自动加前导斜杠 | `foo` → `/foo` |
| 多个连续斜杠 | 分割后过滤空段，重建规范路径 | `//draws//42//` → `/draws/42` |
| 纯斜杠 | 返回根路径 | `///` → `/` |

路径段的类型判断在 VFS dispatcher 中进行：
- 对 `draws` 根目录做特殊处理：如果是多级路径且第一个段为 `draws`，会解析第二个段为数字 event_id，并对后续 tree/resolve 等动作执行必要的会话校验。
- `/context` 返回上下文快照对象。
- `/artifacts`、`/debug`、`/pipeline`、`/shaders`、`/resources`、`/textures`、`/buffers` 分别映射到相应的 runtime tool。
- `/passes` 是推断的 render pass 列表。
- `/draws` 和 `/draws/<id>` 是事件树和 draw 对象视图。

错误路径：
- 不支持的子路径段会抛出 `ValueError`。
- `/passes/<index>` 的 index 必须是数值，超出范围会报错。
- 资源类路径若找不到 resource_id，会报 not found 类错误。

```mermaid
flowchart TD
    Start["收到 path"] --> Normalize["规范化路径：<br/>替换反斜杠、补前导斜杠、去空段"]
    Normalize --> Parts{"是否属于 draws 多段路径？"}
    Parts -->|是| RequireSession["验证并提取 session_id<br/>解析 event_id"]
    Parts -->|否| DispatchAction{"分发到 ls/tree/cat/resolve"}
    RequireSession --> BuildNode["构建 draws 子视图"]
    DispatchAction --> BuildNode
    BuildNode --> ErrorCheck{"路径或索引非法？"}
    ErrorCheck -->|是| Fail["抛出无效路径或越界错误"]
    ErrorCheck -->|否| Success["返回节点与 entries"]
```

**图示来源**
- [vfs_tree.py:14-20](file://rdc_tool/runtime/vfs_tree.py#L14-L20)
- [vfs_tree.py:22-65](file://rdc_tool/runtime/vfs_tree.py#L22-L65)
- [vfs_tree.py:150-199](file://rdc_tool/runtime/vfs_tree.py#L150-L199)
- [operations/vfs.py:12-22](file://rdc_tool/runtime/operations/vfs.py#L12-L22)

**本节参考来源**
- [vfs_tree.py:14-65](file://rdc_tool/runtime/vfs_tree.py#L14-L65)
- [vfs_tree.py:150-424](file://rdc_tool/runtime/vfs_tree.py#L150-L424)
- [operations/vfs.py:12-22](file://rdc_tool/runtime/operations/vfs.py#L12-L22)

## 条目类型与返回结构

### 节点与条目模型
VFS 内部使用两类对象：
- 条目 `_vfs_entry(name, path, kind, title, summary, requires_session, canonical_tools)`
- 节点 `_vfs_node(path, kind, title, summary, requires_session, canonical_tools, data, entries)`

稳定的条目字段包括：

| 字段 | 类型 | 含义 |
|---|---|---|
| `name` | string | 可见名称，用于显示与筛选 |
| `path` | string | 标准化的 VFS 路径 |
| `kind` | string | 一般为 `directory` 或 `object` |
| `title` | string | 人类可读标题 |
| `summary` | string | 摘要，通常来源于 title 或数据描述 |
| `exists` | boolean | 当前构造的条目是否为存在视图 |
| `requires_session` | boolean | 访问该条目是否必须提供会话 |
| `canonical_tools` | string[] | 推荐用于读取该条目的 canonical 工具 |
| `data` | object? | 节点附加的领域数据 |
| `entries` | array? | 直接子条目 |
| `available` | boolean? | 可用于标记 shader 等可能不可用的对象 |
| `error` | object? | 与领域错误同构的结构，如 shader 未绑定 |
| `pagination` | object? | 用于 /draws 动作树的分页提示 |

### 主要路径分类

| 路径 | kind | 是否需要会话 | 主要用途 | 下游 canonical 工具示例 |
|---|---|---:|---|---|
| `/context` | object | 否（但内部读取 context snapshot） | 查看上下文、当前 session、focus | `rd.session.get_context` |
| `/artifacts` | directory | 否 | 查看最近 artifacts 与导出 | `rd.util.list_artifacts` |
| `/draws` | directory/object | 是 | 查看 draw/action 事件树 | `rd.event.get_action_tree`、`rd.event.get_action_details` |
| `/passes` | directory/object | 是 | 查看推断渲染 pass 及其 draw 列表 | `rd.event.list_passes`、`rd.event.search_actions` |
| `/resources` | directory | 是 | 全部 texture/buffer 资源视图 | `rd.resource.list_all`、`rd.resource.get_details` |
| `/textures` | directory | 是 | 纹理清单 | `rd.texture.get_data` |
| `/buffers` | directory | 是 | buffer 清单 | `rd.buffer.get_data` |
| `/pipeline` | object | 是 | 当前管线快照 | `rd.pipeline.get_state` |
| `/shaders` | object/directory | 是 | 已绑定着色器 | `rd.pipeline.get_shader` |
| `/debug` | object | 否 | debug focus 与入口提示 | `rd.session.get_context`、`rd.texture.get_pixel_history` |

对于 shader，如果 stage 没有绑定，VFS 不会向上抛领域错误，而是构造 `available=false` 的节点，并把错误放入 `data.error`，以便 tree 仍可继续遍历。

**参考实现位置**
- [vfs_tree.py:22-65](file://rdc_tool/runtime/vfs_tree.py#L22-L65)
- [vfs_tree.py:66-85](file://rdc_tool/runtime/vfs_tree.py#L66-L85)
- [vfs_tree.py:112-149](file://rdc_tool/runtime/vfs_tree.py#L112-L149)
- [vfs_tree.py:150-200](file://rdc_tool/runtime/vfs_tree.py#L150-L200)
- [vfs_tree.py:200-270](file://rdc_tool/runtime/vfs_tree.py#L200-L270)
- [vfs_tree.py:314-372](file://rdc_tool/runtime/vfs_tree.py#L314-L372)

**本节参考来源**
- [vfs_tree.py:22-65](file://rdc_tool/runtime/vfs_tree.py#L22-L65)
- [vfs_tree.py:112-424](file://rdc_tool/runtime/vfs_tree.py#L112-L424)

## tsv/json 投影说明

### `ls` 的 tabular projection
只有 `rd.vfs.ls` 支持 tabular projection。dispatcher 会检查：
- 如果传入 `projection` 但不是 `ls`，返回 `projection_not_supported` 错误。
- `ls` 会根据 projection 决定生成 projections 字段。

Tabular projection 的结果包含：
- `columns`：稳定列名序列。
- `rows`：每行是一个按 header 顺序对齐的字符串数组。
- `format_version`：TSV 投影格式版本字段。
- `tsv_text`：可选，当 `include_tsv_text=true` 时由 CLI 或上层注入，并由 `to_tsv_string` 生成。

TSV 生成规则：
- 每个单元格值都会转为字符串。
- 空白值和 `null` 会被保留为空字段。
- 制表符与换行符会进行转义，避免破坏 TSV 列结构。
- 列顺序稳定，由投影头定义，不因输入行顺序变化。

### `ls` 的 JSON 结构
如果不启用 tabular projection，`ls` 返回结构化对象：
- `path`
- `node`
- `entries`
- 可选的 `projections`

这个 JSON 更适合程序消费嵌套结构；TSV 更适合轻量表格扫描和下游批量处理。

```mermaid
sequenceDiagram
    participant CLI as "CLI"
    participant Ops as "vfs 分发器"
    participant Tree as "VFS tree 层"
    participant Projection as "TSV 投影器"

    CLI->>Ops: "dispatch(\"ls\", args)"
    Ops->>Tree: "解析 path 并构造节点"
    Tree-->>Ops: "返回 node 与 entries"
    alt "请求了 tabular projection"
        Ops->>Projection: "生成 header、row、tsv_text"
        Projection-->>Ops: "projections.tabular"
        Ops-->>CLI: "{path,node,entries,projections}"
    else "仅 JSON"
        Ops-->>CLI: "{path,node,entries}"
    end
```

**图示来源**
- [operations/vfs.py:12-37](file://rdc_tool/runtime/operations/vfs.py#L12-L37)
- [core/tsv_projection.py:13-52](file://rdc_tool/core/tsv_projection.py#L13-L52)
- [cli.py:316-336](file://rdc_tool/cli.py#L316-L336)

**本节参考来源**
- [operations/vfs.py:12-37](file://rdc_tool/runtime/operations/vfs.py#L12-L37)
- [core/tsv_projection.py:13-52](file://rdc_tool/core/tsv_projection.py#L13-L52)
- [cli.py:316-352](file://rdc_tool/cli.py#L316-L352)

## 递归 tree 的限制与规模控制

### 深度限制
`depth` 从用户参数转换为非负整数：
- 小于 0 的值会被修正为 0。
- 默认值为 2。

### 节点预算
每次 tree 调用有一个 budget 对象：
- `max_nodes`：最大允许发射节点数，默认 `2000`。
- `emitted_nodes`：已经发射的节点数量。
- `truncated`：是否因预算或上游分页被截断。
- `upstream_truncated`：上游数据源自身发生分页截断。

budget 的行为确保：
- 树不会无限增长。
- 大型 VFS 视图（如根路径或 `/resources`）不会因为一次性展开而导致过大内存或响应。
- 调用方可以通过降低 `depth` 或 `max_nodes` 控制输出规模。

### `/draws` 的特殊延迟策略
对 `/draws` 的 tree 模式：
- 不立刻拉取每个 draw 的完整细节，而是返回带 `detail_deferred=true` 的摘要节点。
- 建议后续通过 `rd.event.get_action_details` 或定向的 `vfs cat` 查看单个 draw。

```mermaid
flowchart TD
    Start["接收 tree 参数"] --> Depth["计算 depth：至少为 0"]
    Depth --> Budget["初始化 budget：<br/>max_nodes、emitted_nodes、truncated"]
    Budget --> Build["递归构建节点"]
    Build --> CheckBudget{"已达到 max_nodes？"}
    CheckBudget -->|是| Truncate["设置 truncated=true<br/>truncation_reason=max_nodes_exceeded"]
    CheckBudget -->|否| Upstream{"上游分页已截断？"}
    Upstream -->|是| MarkUpstream["truncation_reason=upstream_pagination_truncated"]
    Upstream -->|否| Return["返回 tree 与 budget"]
    Truncate --> Return
    MarkUpstream --> Return
```

**图示来源**
- [operations/vfs.py:40-48](file://rdc_tool/runtime/operations/vfs.py#L40-L48)
- [test_vfs.py:139-171](file://tests/test_vfs.py#L139-L171)

**本节参考来源**
- [operations/vfs.py:40-48](file://rdc_tool/runtime/operations/vfs.py#L40-L48)
- [test_vfs.py:139-171](file://tests/test_vfs.py#L139-L171)

## 常用工作流

### 工作流一：定位文件
1. 先使用 `vfs ls --path /` 查看顶层命名空间。
2. 如果知道 artifact 或资源位置，进入 `/artifacts`、`/textures`、`/buffers`、`/resources`。
3. 使用 TSV projection 快速扫描名称、类型、ID。
4. 确认目标后，用 `vfs cat` 或对应 canonical tool 精确读取。

优点：
- 避免一次性加载大型资源列表。
- TSV 列头稳定，适合流水线过滤。

风险：
- 不要在 `/resources`、`/textures`、`/buffers` 上直接大规模 tree。

### 工作流二：查看 draw 层级
1. `vfs tree --path /draws --depth 2 --max-nodes 2000`
2. 观察哪些 draw 与问题相关。
3. 对具体 draw 执行 `vfs cat --path /draws/<id>/pipeline` 或 `vfs cat --path /draws/<id>/shaders/<stage>`。
4. 如果需要详细信息，调用 `rd.event.get_action_details`。

注意：
- `/draws` 的宽 tree 只给事件摘要，不展开完整 action details。
- Shader 未绑定时，返回 unavailable 节点，但仍能继续导航。

### 工作流三：拿原始条目交给下游分析工具或 Artifact Store
1. 使用 `vfs ls --path /xxx`，并通过 `--format tsv` 取得稳定列和行。
2. 如果需要文本体，确保 projection 包含 `tsv_text`。
3. 将 TSV 或 entries JSON 交给下游脚本进行分析。
4. 对于需要写入产物的流程，应使用 Artifact Store 或导出工具；不要假设 VFS 本身提供 `write to disk`。

**本节参考来源**
- [docs/tools.md:17-43](file://docs/tools.md#L17-L43)
- [test_vfs.py:78-104](file://tests/test_vfs.py#L78-L104)

## 失败场景与排查

### not_found
适用场景：
- 资源路径不存在，例如 `/resources/<missing_id>`。
- passes index 超出范围。
- 资源 id 在清单里匹配不到。

建议处理：
- 先 ls 父目录确认合法 ID。
- 对资源类路径，使用 `rd.resource.get_details` 等工具确认真实 ID。
- 不要把任意文件名当成资源 ID。

**参考实现位置**
- [vfs_tree.py:350-365](file://rdc_tool/runtime/vfs_tree.py#L350-L365)
- [vfs_tree.py:270-313](file://rdc_tool/runtime/vfs_tree.py#L270-L313)

### invalid_path
适用场景：
- 使用了 VFS 不支持的尾段子路径。
- draws/passes/resource 的路径段不符合预期结构。
- 把任意路径当作操作系统根路径传入。

建议处理：
- 使用 `vfs resolve --path <path>` 检查路径是否稳定。
- 使用 `vfs ls` 逐级向下，直到找到支持的下一段。

**参考实现位置**
- [vfs_tree.py:266-270](file://rdc_tool/runtime/vfs_tree.py#L266-L270)
- [vfs_tree.py:313-314](file://rdc_tool/runtime/vfs_tree.py#L313-L314)

### permission denied
在 VFS layer 中没有显式返回 “permission denied” 的标准分支。权限问题通常通过上游操作的 envelope 错误码传播，例如上游工具返回 `ok=false` 时，VFS 会将 `error.code`、`category`、`message`、`details` 封装为 `CoreError` 并继续向上传递。

实际排查时：
- 看最终返回的 `error.code` 与 `error.category`。
- 关注是否需要会话、是否需要有效的 capture/replay。
- 不要把权限失败简化为单一字符串；它可能携带 upstream tool 的错误码。

**参考实现位置**
- [vfs_tree.py:87-111](file://rdc_tool/runtime/vfs_tree.py#L87-L111)

### 缺少 session_id
当 VFS 需要会话但未提供 `session_id`，也无法从运行上下文推导时，会返回 `session_required` 错误，并提示如何打开 capture 或使用 `--session-id`。

```mermaid
flowchart TD
    A["VFS 路径需要会话"] --> B{"是否显式提供 session_id？"}
    B -->|否| C["尝试读取上下文快照中的 session_id"]
    C --> D{"能否得到 session_id？"}
    D -->|是| E["继续执行 VFS 操作"]
    D -->|否| F["抛出 session_required 错误"]
    B -->|是| E
```

**图示来源**
- [vfs_tree.py:112-149](file://rdc_tool/runtime/vfs_tree.py#L112-L149)

### tree_depth 超限
当前实现没有单独的 `tree_depth_exceeded` 错误；`depth` 会被修正为非负整数，真正的规模控制靠：
- `depth`：限制递归层级。
- `max_nodes`：限制发射节点总数。
- 上游分页：例如 `/draws` 的 action tree 本身可能被截断。

如果 tree 很小却意外结束，应检查 `truncation_reason`：
- `max_nodes_exceeded`：本地 budget 不足。
- `upstream_pagination_truncated`：上游数据已被截断。
- 空字符串：未触发已知截断原因。

**参考实现位置**
- [operations/vfs.py:40-48](file://rdc_tool/runtime/operations/vfs.py#L40-L48)
- [test_vfs.py:139-171](file://tests/test_vfs.py#L139-L171)

### projection_not_supported
当非 `ls` 的 VFS 操作携带 tabular projection 时，返回 `projection_not_supported`，并指出：
- `tool_name`：实际的 rd.vfs.<action>。
- `supported_projection`：tabular。
- `supported_actions`：只有 `ls`。

**参考实现位置**
- [operations/vfs.py:13-22](file://rdc_tool/runtime/operations/vfs.py#L13-L22)

**本节参考来源**
- [vfs_tree.py:87-149](file://rdc_tool/runtime/vfs_tree.py#L87-L149)
- [vfs_tree.py:266-372](file://rdc_tool/runtime/vfs_tree.py#L266-L372)
- [operations/vfs.py:12-48](file://rdc_tool/runtime/operations/vfs.py#L12-L48)
- [test_vfs.py:78-104](file://tests/test_vfs.py#L78-L104)

## 性能与容量约束

| 操作 | 主要成本 | 推荐约束 |
|---|---|---|
| `vfs ls` | 读取目标节点的所有直接子条目 | 大数据集路径使用 TSV projection 快速过滤 |
| `vfs tree` | 递归构建子节点；可能调用上游工具 | 设置合理的 `depth` 与 `max_nodes` |
| `/draws` tree | 事件树枚举、摘要构建 | 只对候选 draw 使用 detail 查询 |
| `/resources` / `/textures` / `/buffers` | 遍历资源清单 | 不要全量展开，使用列表+定向查询 |
| shader 可用性检查 | 管线状态与着色器查询 | 未绑定时返回 unavailable node，不影响遍历 |

关键点：
- 默认 `max_nodes=2000` 不是硬性上限，而是 budget；它仍可与上游分页共同作用。
- TSV 投影会转义包含制表符或换行的单元格，适合逐行列出，但二进制资源不应当作纯文本 TSV。
- VFS 不适合直接导出大图、大 buffer；对应资源应以专用工具导出为 artifact。

**本节参考来源**
- [operations/vfs.py:40-48](file://rdc_tool/runtime/operations/vfs.py#L40-L48)
- [vfs_tree.py:314-372](file://rdc_tool/runtime/vfs_tree.py#L314-L372)
- [core/tsv_projection.py:13-52](file://rdc_tool/core/tsv_projection.py#L13-L52)

## 结论与设计边界

VFS 导航工具的契约是：
- **浏览优先**：`ls` 看同级，`tree` 看层级，`cat` 看具体节点。
- **虚拟视图优先**：路径是回放、事件、管线、资源与制品的视图，不是 OS 根文件系统。
- **结构优先于文件系统语义**：返回结构包含 `node`、`entries`、`tree`、`projections` 等，而非统一的 open/read/write/close。
- **规模可控**：通过 `depth`、`max_nodes` 和上游分页防止膨胀。
- **与 canonical tools 协作**：VFS 负责导航与摘要，实际领域数据通过 `rd.*` 工具读取。
- **TSV 是投影，不是通用 API**：仅 `ls` 支持 tabular projection，JSON 是更稳定、更富结构的协议。

不建议把 VFS 扩展成通用文件系统 API。它的职责是帮助你在正确的上下文中找到正确的数据，然后把数据交给专门的分析工具、导出工具或 Artifact Store。

**本节参考来源**
- [docs/tools.md:17-43](file://docs/tools.md#L17-L43)
- [operations/vfs.py:12-48](file://rdc_tool/runtime/operations/vfs.py#L12-L48)
- [vfs_tree.py:112-149](file://rdc_tool/runtime/vfs_tree.py#L112-L149)