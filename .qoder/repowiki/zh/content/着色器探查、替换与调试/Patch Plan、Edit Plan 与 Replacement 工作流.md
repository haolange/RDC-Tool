# Patch Plan、Edit Plan 与 Replacement 工作流

<cite>
**本文引用的文件 **   
- [rdc_tool/core/patch_engine.py](file://rdc_tool/core/patch_engine.py)
- [rdc_tool/runtime/shader_patches.py](file://rdc_tool/runtime/shader_patches.py)
- [docs/public-contract.md](file://docs/public-contract.md)
- [docs/session-model.md](file://docs/session-model.md)
- [docs/tool-reference.md](file://docs/tool-reference.md)
- [rdc_tool/platform/dxc.py](file://rdc_tool/platform/dxc.py)
- [tests/test_shader_replace_contracts.py](file://tests/test_shader_replace_contracts.py)
- [tests/test_dxil_edit_plan.py](file://tests/test_dxil_edit_plan.py)
</cite>

## 目录

1. [目标与适用范围](#目标与适用范围)
2. [输入假设：replacement input 与目标上下文](#输入假设replacement-input-与目标上下文)
3. [Edit Plan：编辑意图，不是二进制差异](#edit-plan编辑意图不是二进制差异)
4. [Patch Plan 生成与可替换性分类](#patch-plan-生成与可替换性分类)
5. [核心职责边界：patch_engine 与 shader_patches](#核心职责边界patch_engine-与-shader_patches)
6. [端到端工作流：发现变化到最终观察](#端到端工作流发现变化到最终观察)
7. [Replacement 作用域与资源约束](#replacement-作用域与资源约束)
8. [回滚策略与失败边界](#回滚策略与失败边界)
9. [外部工具链依赖与阻断条件](#外部工具链依赖与阻断条件)
10. [用户输出契约：plan JSON、签名与诊断](#用户输出契约plan-json签名与诊断)
11. [完整用例：常量缓冲值异常修复](#完整用例常量缓冲值异常修复)
12. [排查指南](#排查指南)

## 目标与适用范围

本章节聚焦“着色器补丁计划、edit plan、patch 应用与 replacement 恢复”的单一主线流程。它面向的目标是：

- 使用者已有目标 capture/replay context 下的有效 shader binary（SPIR-V、DXIL 或其汇编表示）。
- 使用者希望描述结构化的修改意图，而不是直接拼接二进制字节。
- 执行路径必须保证：原始着色器可被识别、修改可重复构建、替换可回滚、失败时不污染全局进程状态。

工作流的阶段顺序如下：

```mermaid
flowchart TD
    Start["开始"] --> Discover["发现着色器与反汇编源<br/>确认当前事件和管线绑定"]
    Discover --> EditPlan["生成 edit plan<br/>说明可编辑内容与允许操作"]
    EditPlan --> Validate{"can_replace 是否可用？"}
    Validate -->|否| StopBlocked["使用只读诊断或完整源替换入口"]
    Validate -->|是| PatchPlan["生成并校验 patch/spec"]
    PatchPlan --> Apply["在 replay session 内编译并替换着色器"]
    Apply --> CheckEvent["重绑定帧事件<br/>检查颜色输出目标"]
    CheckEvent --> Observe["观察对比原图像与修正后图像"]
    CheckEvent --> Rollback["失败则回滚到旧着色器并释放临时资源"]
    Observe --> End["完成；session 生命周期结束后清理替代资源"]
    Rollback --> End
```

该流程的关键语义是：所有真正改动 RenderDoc replay controller 的阶段都发生在单个 replay session 的作用域内；成功结果应附带 source_before_text/source_after_text、encoding、disassembly_target、compile_flags 等可审计元信息，以便后续比较或重新回放。

[本节不直接分析具体代码行]

## 输入假设：replacement input 与目标上下文

一个可用的 replacement input 至少需要建立以下事实：

| 假设 | 要求 | 后果 |
|---|---|---|
| 已打开 capture | 能够定位 frame/event | 无法确定绑定的 shader_id |
| 已打开本地 replay session | 可在 worker 中访问 renderdoc 控制器 | 远程会话需要走远端能力校验 |
| 当前事件已设置为目标 draw/call | 否则管线状态可能来自其他 API 调用 | 可能产生错误的 patch 目标 |
| stage 指定为 PS/GS/HLSL/GLSL/SPIR-V/DXIL 对应的 stage | `PatchEngine` 通过 RenderDoc 枚举映射解析 stage | 未支持的 stage 会被拒绝 |
| shader binary 属于 SPIR-V 或 DXIL | 工作流基于反汇编/源码可构造 build target | 未知编码会进入受限 edit plan |
| replacement 是 session 级热替换 | 不应把新资源写入全局进程状态 | 必须通过 `ReplaceResource` + `RemoveReplacement` 管理 |

`shader_patches.py` 负责接收更高层的 replacement 参数，包括 event_id、stage、shader_id、source/target/encoding、ops、diff、hash 等，并把它们组装成 `PatchSpec`；`patch_engine.py` 则是真正对渲染上下文中的 shader 进行解析、验证、构建和替换的实现层。

特别重要的输入断言是：

- 一次 replacement 只能选择一个源码输入来源：文本形式的源码或路径形式源码不能同时存在。
- 如果只给 binary/disassembly，而缺乏 debug source，系统应提示改用只读反汇编入口 inspect edit_plan，而不是直接把 disassembly 当作可替换源码。
- 如果提供了 `expected_source_hash`，则必须对真实调试源码计算摘要，避免“用另一个版本的源码修补同一个二进制”。

**Section sources**
- [rdc_tool/runtime/shader_patches.py:119-176](file://rdc_tool/runtime/shader_patches.py#L119-L176)
- [rdc_tool/runtime/shader_patches.py:210-239](file://rdc_tool/runtime/shader_patches.py#L210-L239)
- [rdc_tool/core/patch_engine.py:262-345](file://rdc_tool/core/patch_engine.py#L262-L345)

## Edit Plan：编辑意图，不是二进制差异

### 语义含义

Edit plan 回答的不是“怎样改二进制字节”，而是“从这次选择的反汇编或源码视图来看，我允许哪些结构化编辑方式”：

- `input_kind`：当前实际输入是源码、文本 IR、RenderDoc 反汇编、不可用的源码还是不支持的类型。
- `can_edit_text`：是否可直接对反汇编/源码文本做 diff 或统一增量编辑。
- `can_build`：是否能把修改后的文本再送回去构造新的 shader binary。
- `can_replace`：是否能在当前上下文中安全地把新 shader 替换回原绑定位置。
- `allowed_ops`：允许使用的补丁操作名集合，例如 `force_full_precision`、`insert_guard` 等受控语义。
- `allowed_edit_inputs`：允许的编辑输入类型，如 `source_text`、`diff_text`、`source_path`。
- `blocked_reason`：当 `can_replace=False` 时的可解释原因。
- `recommended_next_tool`：下一步推荐的只读探索工具，例如获取 SPIR-V ASM 或 DXIL ASM。
- `fallback_tools`：可用于辅助调查的工具列表。

### SPIR-V 与 DXIL 的区别

| 输入情况 | edit plan 行为 |
|---|---|
| SPIR-V / SPIR-V ASM | 若没有原始源码，通常返回 `input_kind=source_unavailable`，并建议先拿 `SPIR-V ASM` 的 edit_plan 再决定是否 replacement |
| DXIL | 若 Debug Source 不可用，明确提示请求 `DXIL ASM`，不要直接拿 DXIL/DXBC disassembly text 去 editable replacement |
| DXIL 有 debug source | 文本编辑受限；测试确认允许 `source_text`/`diff_text`，但不支持通用 `allowed_ops` 替换类操作 |
| GLSL/HLSL 源码 | 由 `_apply_full_source_replace` 分支处理，重点匹配 captured entry source 并验证 `expected_source_hash` |
| 二进制容器或其他 unknown encoding | 标记为 `input_kind=unsupported`，引导到只读诊断 |

因此，edit plan 是 pipeline 的第一道语义屏障：它让上层编排逻辑不必猜测“这个 binary 能否补进 patch 逻辑”，而是用结构化字段表达能力边界。

**Section sources**
- [rdc_tool/runtime/shader_patches.py:119-195](file://rdc_tool/runtime/shader_patches.py#L119-L195)
- [tests/test_dxil_edit_plan.py:13-33](file://tests/test_dxil_edit_plan.py#L13-L33)

## Patch Plan 生成与可替换性分类

`PatchSpec` 是用户与内部实现的中间契约，承载以下关键内容：

| 字段类别 | 示例键 | 用途 |
|---|---|---|
| 身份标识 | `patch_id` | 追踪一次 patch 的生命周期与回滚 |
| 目标绑定 | `target_event_id`、`target_stage`、`target_shader_id` | 确保替换发生在正确的事件与着色器阶段 |
| 编辑输入 | `source_text`、`diff_text`、`source_target`、`source_encoding` | 选择如何得到待构建源码 |
| 完整性约束 | `expected_source_hash` | 防止不同版本源码误修补 |
| 受控操作 | `ops[]` | 结构化指令序列 |
| 渲染契约 | `preserve_outputs`、`emit_patch_artifacts` | 控制像素输出目标保留与日志 artifact 产出 |
| 预算与规模 | `max_diff_ops` | 限制 diff 转换的操作规模 |
| 元信息 | `artifacts` | 保存 before/after/diff 等产物路径，供人类审计 |

`shader_patches.py` 在高层 replacement API 中把普通 Python args 或模型对象转成 patch spec payload，并把 `ops`、`source_text`、`diff_text`、`source_target`、`source_encoding`、`expected_source_hash`、`max_diff_ops`、`preserve_outputs` 合并进去；`PatchSpec.model_validate` 承担结构校验责任，使运行时能区分“非法参数错误”和“渲染过程失败”。

### Safe / Dangerous / Cannot Replace 的分类

代码中没有硬编码名为 `safe`、`dangerous`、`cannot_replace` 的状态，但它的实现已经通过组合字段表达了同一语义：

| 用户直觉分类 | 对应实现字段/路径 | 判断依据 |
|---|---|---|
| can replace | `edit_plan.can_replace == True`，且 `validate_edit_plan`、`validate_source`、`validate_patch_ops` 通过 | 允许继续编译、替换并记录 patch |
| 不安全或被阻止 | `can_replace=False`，或 `blocked_reason` 非空 | 直接以 validation/runtime 错误返回 |
| cannot replace | `input_kind=unsupported`，或缺少 toolchain、缺少调试源 | 应停止自动化替换，转为诊断或完整源码替换 |
| 危险操作 | `force_full_precision`、`insert_guard` 等需精确匹配目标 | 通过 `allowed_ops` 和白名单强制校验 |
| 无效 diff | `diff_text` 应用失败 | `shader_patch_diff_failed`，`replacement_attempted=false`，可重试 |

尤其需要注意：`PatchEngine._apply_patch` 显式检查 `edit_plan.get("can_replace")`；即使外部传入 ops，如果底层编辑计划不允许 replacement，也会直接阻断。

```mermaid
flowchart TD
    Input["PatchSpec 与源输入"] --> Resolve["解析反汇编/源码"]
    Resolve --> EditPlan["调用 PatchEngine._edit_plan_for_source"]
    EditPlan --> CanReplace{"can_replace ?"}
    CanReplace -->|False| Blocked["blocked_reason + recommended_next_tool"]
    CanReplace -->|True| AllowedOps["过滤 allowed_ops"]
    AllowedOps --> ApplyOp["应用 force_full_precision/insert_guard/diff/source_text"]
    ApplyOp --> HashCheck["校验 expected_source_hash"]
    HashCheck --> Compile["BuildTargetShader"]
    Compile --> Replace["ReplaceResource + SetFrameEvent"]
    Replace --> OutputCheck["保护颜色输出目标"]
    OutputCheck --> Success["记录 PatchRecord 并可回滚"]
```

**Diagram sources**
- [rdc_tool/core/patch_engine.py:433-475](file://rdc_tool/core/patch_engine.py#L433-L475)
- [rdc_tool/core/patch_engine.py:512-609](file://rdc_tool/core/patch_engine.py#L512-L609)
- [rdc_tool/core/patch_engine.py:676-701](file://rdc_tool/core/patch_engine.py#L676-L701)
- [rdc_tool/core/patch_engine.py:800-1080](file://rdc_tool/core/patch_engine.py#L800-L1080)

**Section sources**
- [rdc_tool/runtime/shader_patches.py:210-239](file://rdc_tool/runtime/shader_patches.py#L210-L239)
- [rdc_tool/core/patch_engine.py:433-475](file://rdc_tool/core/patch_engine.py#L433-L475)
- [rdc_tool/core/patch_engine.py:676-701](file://rdc_tool/core/patch_engine.py#L676-L701)

## 核心职责边界：patch_engine 与 shader_patches

### `core/patch_engine.PatchEngine`

它是渲染侧的执行引擎，主要负责：

1. 解析 `PatchSpec`，支持 full-source replacement、SPIR-V assembly 二进制路径以及 diff/text 路径。
2. 将 `ShaderStage` 映射到 RenderDoc C++ enum，并在不覆盖 stage 时报错。
3. 定位当前事件的 shader、reflection、pipeline output targets。
4. 按 encoding 获取最佳反汇编或源码，计算 original hash。
5. 根据 `edit_plan` 校验可替换性、allowed ops 和 guard 表达式。
6. 调用 host toolchain 或 RenderDoc `BuildTargetShader`。
7. 调用 `ReplaceResource` 与 `SetFrameEvent`。
8. 检查像素着色器的 framebuffer output targets 是否仍保留。
9. 成功后记录 `PatchRecord`，用于回滚。
10. 失败时尽量清理新资源、还原事件，并写出详细 error_details。

`PatchRecord` 维护的核心数据是：

```mermaid
classDiagram
    class PatchEngine {
        -_patches : "字典"
        +apply_patch()
        +revert_patch()
        +list_patches()
    }

    class PatchRecord {
        +patch_id : "字符串"
        +session_id : "字符串"
        +original_shader_id : "ResourceId"
        +replacement_shader_id : "ResourceId"
        +original_shader_hash : "SHA-256"
        +spec : "PatchSpec"
        +created_at : "时间戳"
    }

    class PatchSpec {
        +patch_id : "字符串"
        +target_event_id : "事件ID"
        +target_stage : "着色器阶段"
        +target_shader_id : "ResourceId"
        +source_text : "可选源码"
        +diff_text : "可选diff"
        +ops : "操作列表"
        +preserve_outputs : "布尔值"
        +expected_source_hash : "可选哈希"
    }

    PatchEngine --> PatchRecord : "跟踪活动替换"
    PatchEngine --> PatchSpec : "消费输入"
```

**Diagram sources**
- [rdc_tool/core/patch_engine.py:185-230](file://rdc_tool/core/patch_engine.py#L185-L230)
- [rdc_tool/core/patch_engine.py:262-345](file://rdc_tool/core/patch_engine.py#L262-L345)

### `runtime/shader_patches`

它更偏向 orchestration：

- 规范化 source_text/source_path/include_dirs。
- 选择 SPIR-V、DXIL、HLSL、GLSL 的编码名称与后缀。
- 封装 `_shader_edit_plan`，统一处理 debug source 不可用时的 blocked 理由。
- 把高层 replacement 包装成 PatchSpec 并持久化 metadata。
- 在 replay 重建时对 `status=applied` 的替换执行 reapply。
- 同步上下文 snapshot 中的 `shader_replacements`。
- 对于 remote backend，在 preserve_outputs=True 时探测 live framebuffer output targets。

关键点在于：`shader_patches` 并不直接调用 RenderDoc 底层 API；它依赖 `live_state._patch_engine.apply_patch` 返回的 `PatchResult`，并根据 success/failure 更新 replacement metadata、messages、compile 元信息和 artifacts。

**Section sources**
- [rdc_tool/core/patch_engine.py:228-505](file://rdc_tool/core/patch_engine.py#L228-L505)
- [rdc_tool/runtime/shader_patches.py:119-195](file://rdc_tool/runtime/shader_patches.py#L119-L195)
- [rdc_tool/runtime/shader_patches.py:244-381](file://rdc_tool/runtime/shader_patches.py#L244-L381)
- [rdc_tool/runtime/shader_patches.py:384-441](file://rdc_tool/runtime/shader_patches.py#L384-L441)

## 端到端工作流：发现变化到最终观察

### 推荐步骤顺序

| 步骤 | 目标 | 成功标志 |
|---|---|---|
| 1. 打开 capture 和 replay | 获得 session、frame、event、pipeline | `open_replay` 返回 session_id |
| 2. 检查当前事件 | 确认绑定的是预期 draw/call | active event_id 符合预期 |
| 3. 检查当前着色器 | 确认 stage、shader_id、encoding | 与问题复现一致 |
| 4. 取反汇编或源码 | SPIR-V ASM 或 DXIL ASM | 获得可分析的文本 |
| 5. 生成 edit_plan | 确认 can_edit_text / can_replace | blocked_reason 为空或合理 |
| 6. 设计 patch_ops 或 diff | 改变常量值、精度或守卫表达式 | allowed_ops 包含所用操作 |
| 7. 校验 source hash | 确保不会跨版本错位修补 | expected_source_hash 匹配 |
| 8. 执行 edit_and_replace | 构建、替换、重绑定 | result.success=true |
| 9. observe 图片对比 | 验证像素输出差异 | 新旧 PNG 差异符合预期 |
| 10. 正常关闭 session | 释放 replacement 与临时资源 | replay 关闭后无残留 |

### 主流程时序图

```mermaid
sequenceDiagram
    participant User as "调用方"
    participant ShaderAPI as "着色器高阶API"
    participant Patches as "shader_patches"
    participant Engine as "PatchEngine"
    participant RD as "RenderDoc Controller"

    User->>ShaderAPI: "发现 CB 值异常，选择事件与阶段"
    ShaderAPI->>RD: "获取当前管线与着色器"
    ShaderAPI->>ShaderAPI: "生成 get_disassembly 请求"
    ShaderAPI->>Patches: "生成 edit_plan"
    Patches->>Engine: "_edit_plan_for_source(编码器, 目标)"
    Engine-->>Patches: "editable/can_replace/allowed_ops"
    User->>ShaderAPI: "提交 edit_plan 确认后生成 patch_spec"
    ShaderAPI->>Patches: "封装 PatchSpec"
    Patches->>Engine: "apply_patch"
    Engine->>RD: "BuildTargetShader"
    RD-->>Engine: "新着色器 ResourceId"
    Engine->>RD: "ReplaceResource(original,new)"
    Engine->>RD: "SetFrameEvent(event,true)"
    Engine-->>Patches: "PatchResult(success)"
    Patches-->>User: "replacement.applied + compile 元信息"
    User->>User: "observe 对比 PNG 或纹理"
```

**Diagram sources**
- [rdc_tool/runtime/shader_patches.py:210-239](file://rdc_tool/runtime/shader_patches.py#L210-L239)
- [rdc_tool/core/patch_engine.py:676-701](file://rdc_tool/core/patch_engine.py#L676-L701)
- [rdc_tool/core/patch_engine.py:800-1080](file://rdc_tool/core/patch_engine.py#L800-L1080)
- [tests/test_shader_replace_contracts.py:166-210](file://tests/test_shader_replace_contracts.py#L166-L210)

**Section sources**
- [docs/tool-reference.md:1-20](file://docs/tool-reference.md#L1-L20)
- [tests/test_shader_replace_contracts.py:166-210](file://tests/test_shader_replace_contracts.py#L166-L210)

## Replacement 作用域与资源约束

### 为什么 replacement 不应污染全局进程状态

项目明确采用 daemon → worker 三层模型：worker 是唯一加载 RenderDoc 的地方，所有阻塞原生调用都应通过原生调用边界进入 replay executor。因此：

- replacement 仅作用于当前 worker 上的 live replay controller。
- 每个 worker 退出都可能丢失原生句柄，所以 replacement 元数据要序列化到 context/snapshot，才能在会话恢复时重新 apply。
- 正常 session 关闭会移除 replacement 并重绑定事件；worker 意外丢失会导致 session 标记为 `requires_restart`，不能自动静默重启后再执行 replacement。

`patch_engine` 把成功的 patch 记录在内存 `_patches` 字典中，key 是 `patch_id`，value 是 `PatchRecord`。这保证了：

- `list_patches(session_id)` 能枚举活动替换。
- `revert_patch(session_id, patch_id, session_manager)` 能移除 replacement 并重绑原事件。
- 同一 patch_id 不会重复创建新记录。

```mermaid
flowchart TD
    App["应用变更"] --> Record["创建 PatchRecord"]
    Record --> Live["加入 _patches"]
    Live --> ApplyRep["ReplaceResource + SetFrameEvent"]
    ApplyRep --> SessionMeta["更新 context snapshot 中的 shader_replacements"]
    SessionMeta --> Observe["渲染对比"]
    Observe --> Close{"会话结束？"}
    Close -->|是| Revert["RemoveReplacement + 释放 replacement_shader_id"]
    Close -->|否| Keep["保持 session 内热替换"]
    Revert --> Clean["清除局部状态"]
```

**Diagram sources**
- [rdc_tool/core/patch_engine.py:185-210](file://rdc_tool/core/patch_engine.py#L185-L210)
- [rdc_tool/core/patch_engine.py:960-1080](file://rdc_tool/core/patch_engine.py#L960-L1080)
- [rdc_tool/runtime/shader_patches.py:372-381](file://rdc_tool/runtime/shader_patches.py#L372-L381)

**Section sources**
- [docs/session-model.md:1-36](file://docs/session-model.md#L1-L36)
- [docs/session-model.md:120-150](file://docs/session-model.md#L120-L150)
- [rdc_tool/core/patch_engine.py:228-236](file://rdc_tool/core/patch_engine.py#L228-L236)
- [rdc_tool/runtime/shader_patches.py:372-381](file://rdc_tool/runtime/shader_patches.py#L372-L381)

## 回滚策略与失败边界

### 失败阶段与回滚动作

`patch_engine` 在每个高风险阶段都设置了明确的 catch 路径：

| 失败阶段 | 主要尝试的动作 | 典型 error_code / failure_reason |
|---|---|---|
| 验证 edit plan | 不修改任何原生状态 | `validate_edit_plan` |
| 验证源码哈希 | 不调用构建 | `shader_source_mismatch` / `expected_source_hash_missing` |
| 应用 diff | 放弃本次替换 | `apply_patch` / `diff_apply_failed` |
| 验证 ops | 不进行渲染构建 | `validate_patch_ops` |
| 构建 shader | 如已获得新 resource，则 FreeTargetResource | `build` / `compiler_failed` |
| 应用 replacement | 尝试 FreeTargetResource(new_id) | `apply_replacement` / `replace_resource_failed` |
| 重绑定事件 | RemoveReplacement(original) + FreeTargetResource(new_id) | `rebind_event` / `set_frame_event_failed` |
| 像素输出目标丢失 | RemoveReplacement + Free + 尝试重绑原事件 | `preserve_outputs` / `event_output_targets_missing_after_replacement` |
| 运行时异常 | 尽量保留上下文_preserved 信息 | `shader_replace_runtime_error` |

### 回滚流程

```mermaid
flowchart TD
    Begin["检测到替换失败"] --> Stage{"失败发生在哪个阶段？"}
    Stage -->|diff 失败| NoBuild["不构建，丢弃 diff"]
    Stage -->|编译器失败| MaybeFree{"已有 new_id ?"}
    MaybeFree -->|是| FreeNew["FreeTargetResource(new_id)"]
    MaybeFree -->|否| SkipFree["跳过释放"]
    Stage -->|替换失败| TryFree["尝试 FreeTargetResource(new_id)"]
    Stage -->|重绑定失败| RemoveOrig["RemoveReplacement(original)"]
    RemoveOrig --> TryFree
    Stage -->|输出目标丢失| RemoveOrig2["RemoveReplacement(original)"]
    RemoveOrig2 --> TryFree2["尝试 FreeTargetResource(new_id)"]
    TryFree --> ReturnError["返回带 cleanup_attempted 的错误"]
    TryFree2 --> RestoreEvent["再次 SetFrameEvent 恢复事件"]
    RestoreEvent --> ReturnError
```

**Diagram sources**
- [rdc_tool/core/patch_engine.py:800-1124](file://rdc_tool/core/patch_engine.py#L800-L1124)

### 会话恢复与持久化 replacement

`shader_patches` 在 context snapshot 中保存 `shader_replacements`，每次回放重建时会读取 `status=applied` 的记录并调用 `apply_patch` 进行 reapply。如果重放失败，它会抛出带有 code、category、details 的 `RuntimeToolError`，而不是静默跳过。

需要注意：重放并不是自动在所有场景下立即恢复；只有下一个请求需要 worker 时才启动新 worker，此时会将相关 session 标记为 `requires_restart`。消费者必须在上下文层面协调重开 capture/replay，而不是盲目重试 replacement。

**Section sources**
- [rdc_tool/core/patch_engine.py:800-1124](file://rdc_tool/core/patch_engine.py#L800-L1124)
- [rdc_tool/runtime/shader_patches.py:276-344](file://rdc_tool/runtime/shader_patches.py#L276-L344)
- [docs/session-model.md:120-150](file://docs/session-model.md#L120-L150)

## 外部工具链依赖与阻断条件

代码中涉及的主要外部依赖如下：

| 依赖 | 用途 | 缺失或失败的语义 |
|---|---|---|
| RenderDoc (`renderdoc` 模块) | 获取 shader reflection、BuildTargetShader、ReplaceResource、GetPipelineState 等 | 通过延迟导入 `_get_rd()` 在 worker/渲染环境加载 |
| SPIR-V assembler (`spirv-as`) | 某些 SPIR-V assembly 路径需要打包成二进制传给 BuildTargetShader | 找不到时触发 `HostToolUnavailableError` |
| DXC / HLSL 工具链 | 构建或验证 DXIL/DirectX 相关内容 | 通过 `platform.dxc.DxcError` 暴露 diagnostics |
| SPIR-V Tools、RenderDoc 原版能力 | 反汇编/二进制解析依赖 RenderDoc 后端能力 | 不可用时表现为 unsupported 或 capability 受限 |

`platform/dxc.py` 把 DXIL 汇编和验证委托给平台后端：`assemble_and_validate_dxil` 调用 `host.backend().assemble_and_validate_dxil(...)`。如果主机缺少 DXC 或 SPIR-V assemblers，`resolve_host_tool` 会在上游抛出 `HostToolUnavailableError`，`PatchEngine` 捕获后将 `failure_stage` 标为 toolchain 相关阶段，并把 diagnostics 放入错误详情。

因此，“何时阻断”的基本规则是：

- 如果只需要 read-only inspection，可以先走 `rd.shader.get_disassembly`，不一定需要工具链构建。
- 如果需要把修改后的源码再 build，主机必须支持目标语言的反向构建链。
- 如果缺少工具链，replacement 不应隐式降级；应该返回明确的缺失信息，让用户补全依赖。

```mermaid
flowchart TD
    NeedsBuild{"是否需要构建？"}
    NeedsBuild -->|否| ReadPath["只读 inspect / edit_plan"]
    NeedsBuild -->|是| CheckSPIRV["检查 SPIR-V 工具链"]
    CheckSPIRV --> CheckDXC["检查 DXC/HLSL 工具链"]
    CheckDXC --> Available{"全部可用？"}
    Available -->|是| Build["BuildTargetShader / assemble_and_validate_dxil"]
    Available -->|否| ToolchainError["HostToolUnavailableError/DxcError"]
    ToolchainError --> Fail["返回 toolchain 缺失的诊断"]
```

**Diagram sources**
- [rdc_tool/core/patch_engine.py:704-739](file://rdc_tool/core/patch_engine.py#L704-L739)
- [rdc_tool/platform/dxc.py:1-18](file://rdc_tool/platform/dxc.py#L1-L18)

**Section sources**
- [rdc_tool/core/patch_engine.py:701-755](file://rdc_tool/core/patch_engine.py#L701-L755)
- [rdc_tool/platform/dxc.py:1-18](file://rdc_tool/platform/dxc.py#L1-L18)

## 用户输出契约：plan JSON、签名与诊断

### 标准化信封

公共契约要求所有命令和操作返回 canonical JSON 信封，包含：

- `tool_version`
- `schema_version`
- `result_kind`
- `ok`
- `data`
- `artifacts`
- `error`：含 `code`、`category`、`message`、`details`
- `meta`
- `projections`

这意味着 edit_plan、patch_result、replacement、diagnostics 都必须可编码为 JSON，且不输出非标准裸数值 NaN / Infinity；原生 nonfinite 值应以 `"NaN"`、`"Infinity"`、`"-Infinity"` 字符串报告。

### Edit Plan 输出关键字段

虽然 schema 细节因版本与 catalog fingerprint 而演化，但从代码和测试可知 edit_plan 至少需要提供：

| 字段 | 类型 | 含义 |
|---|---|---|
| `input_kind` | string | 源码不可用、RenderDoc 反汇编、文本 IR、user full source、unsupported |
| `can_edit_text` | boolean | 是否可以接受 source_text / diff_text |
| `can_build` | boolean | 是否能重新编译 |
| `can_replace` | boolean | 是否能走 edit_and_replace |
| `allowed_edit_inputs` | array | source_text、diff_text、source_path 的白名单 |
| `allowed_ops` | array | 可接受的 PatchOperation.op 名称 |
| `build_input_kind` | string | 构建输入的抽象分类 |
| `requires_toolchain` | array | 需要的宿主工具 |
| `recommended_next_tool` | string | 下一步推荐操作 |
| `fallback_tools` | array | 辅助工具 |
| `blocked_reason` | string | 当不能 replace 时的解释 |

### Patch Result 输出关键字段

successful patch result 至少应提供：

| 字段 | 含义 |
|---|---|
| `success` | 是否成功 |
| `patch_id` | 标识本次补丁 |
| `original_shader_hash` | 被替换前的源码摘要 |
| `applied_to_shader_hash` | 修改后源码摘要 |
| `source_before_text` | 便于 diff 审计 |
| `source_after_text` | 便于审计与重现 |
| `encoding` | 构建编码 |
| `disassembly_target` | 所选反汇编目标 |
| `entry_point` | 入口点 |
| `compile_flags` | 构建参数字符串列表 |
| `build_input` / `build_input_bytes` | 构建输入证明 |
| `messages` | 人类可读的中间诊断 |

failure result 应在 `error.details` 中尽可能保留 `event_id`、`stage`、`session_id`、`shader_id`、`replacement_shader_id`、`failure_stage`、`failure_reason`、`replacement_attempted`、`cleanup_attempted`、`context_preserved`。

### 指纹与可恢复错误分类

项目文档强调：catalog 指纹、fingerprint、错误分类和证据类型应作为稳定契约的一部分检查。因此：

- 不能依赖包版本号推断操作能力。
- `validation` 错误通常意味着请求尚未尝试副作用。
- `runtime` 错误可能已经尝试了部分原生效果，必须结合 `replacement_attempted`、`cleanup_attempted`、`context_preserved` 判断。
- `capability` 错误适合能力不足（例如解码格式支持）的可恢复场景。
- 对于 replacement，失败时应优先检查 `error_code` 和 `failure_stage`，然后决定是重试 patch、修正 edit_plan、回滚 replacement，还是重开 session。

**Section sources**
- [docs/public-contract.md:1-32](file://docs/public-contract.md#L1-L32)
- [rdc_tool/core/patch_engine.py:137-167](file://rdc_tool/core/patch_engine.py#L137-L167)
- [rdc_tool/core/patch_engine.py:704-864](file://rdc_tool/core/patch_engine.py#L704-L864)
- [rdc_tool/runtime/shader_patches.py:276-381](file://rdc_tool/runtime/shader_patches.py#L276-L381)

## 完整用例：常量缓冲值异常修复

### 问题背景

某次 drawcall 输出的图像出现色偏。通过 renderdoc/rdc-tool 调查发现：

1. 目标 pixel shader 从某个 constant buffer 读取颜色偏移值。
2. 该值在当前 capture 中被赋为一个不正确浮点常量。
3. 由于没有完整 HLSL，只有 RenderDoc 生成的 SPIR-V 或 DXIL 反汇编，因此需要通过 edit_plan 判断可编辑范围。

### 步骤一：确认目标事件与着色器

| 期望 | 当前观察 |
|---|---|
| 当前事件是已知复现的 draw | active event = 该 draw |
| 阶段是 PS | stage = Pixel Shader |
| shader_id 固定 | 使用 `target_shader_id` 绑定验证 |
| 编码器是 SPIR-V 或 DXIL | 反汇编目标为 SPIR-V ASM 或 DXIL ASM |

此时不需要立刻写补丁，先运行 `rd.shader.get_disassembly`，取得结构化 edit_plan。

### 步骤二：确认 can_replace

- 若 `can_replace == False`：查看 `blocked_reason`。
- 若是 SPIR-V/DXIL debug source unavailable：先用 `rd.shader.get_disassembly` 拿到 text_ir，再在该结果的 edit_plan 上审查 allowed_edit_inputs 与 allowed_ops。
- 若是 unsupported：只能退化为观察或更高阶的全量源码替换路径。
- 若能替换：确认 `allowed_ops` 是否包含所需的 `force_full_precision` 或 `insert_guard`，或者是否接受 `diff_text`。

### 步骤三：生成 edit_plan 和 patch_ops

假设 edit_plan 允许 `diff_text`：

1. 复制当前 SPIR-V 或 DXIL disassembly。
2. 找到常量缓冲字段对应的字面常量或寄存器装载。
3. 生成一份合法的 unified diff，只修改目标浮点值。
4. 设置 `source_target` 与 `source_encoding`，使其与反汇编目标一致。
5. 如有 debug source，计算并填写 `expected_source_hash`。
6. 如不确定 diff 的安全性，先用只读 diff 比对 line count 与影响常量数量。

### 步骤四：提交 patch 并校验

调用 edit_and_replace 后，应检查：

| 字段 | 正确表现 |
|---|---|
| `success` | true |
| `error_category` | null 或不存在 |
| `original_shader_hash` | 非空 |
| `applied_to_shader_hash` | 与修改后的 source_after_text 对应 |
| `compile.encoding` | 与实际构建编码一致 |
| `compile.disassembly_target` | 与实际反汇编目标一致 |
| `compile.entry_point` | 与 shader reflection 的入口点一致 |
| `artifacts.source_before` | 存在且指向审计文件 |
| `artifacts.source_after` | 存在且指向审计文件 |
| `artifacts.patch_diff` | 存在且描述变更 |

### 步骤五：观察对比最终输出

成功应用后：

1. 使用 `rd.session.observe` 导出 baseline PNG。
2. 应用 replacement。
3. 再次 observe 得到 intervention/restored 对比结果。
4. 对两个 PNG 做像素差异比较，确认色偏修复且未造成额外崩坏区域。
5. 如果是远程 replay，还要确保 output_target_probe 不为空；否则走 remote replacement persistence 错误路径。

### 步骤六：失败时回滚

若 application 返回 `shader_replace_preserve_outputs_failed` 或 `shader_replace_rebind_failed`：

1. 不认为 replacement 已成功。
2. 检查 `cleanup_attempted`：如果为 false，应重试清理或重启 session。
3. 调用 revert_replacement：移除 replacement，恢复原事件绑定。
4. 删除或归档临时 diff、before/after 文本，避免遗留 partial replacement metadata。
5. 如 context snapshot 中仍有 applied 替换，重新 open_replay 时验证 reapply 是否正确，否则隔离该 session。

### 端到端流程总览

```mermaid
flowchart LR
    A["捕获到像素色偏"] --> B["定位 draw 与 PS"]
    B --> C["取 SPIR-V/DXIL 反汇编"]
    C --> D["生成 edit_plan"]
    D --> E{"can_replace ?"}
    E -->|否| F["改为只读调查或使用完整源码替换入口"]
    E -->|是| G["构造 diff 或 ops"]
    G --> H["校验 expected_source_hash"]
    H --> I["提交 patch"]
    I --> J{"观察输出差异可接受？"}
    J -->|是| K["归档 artifacts；关闭 session"]
    J -->|否| L["revert_replacement；清理 partial state"]
    F --> End["结束"]
    K --> End["结束"]
    L --> End["结束"]
```

**Diagram sources**
- [rdc_tool/core/patch_engine.py:433-609](file://rdc_tool/core/patch_engine.py#L433-L609)
- [rdc_tool/runtime/shader_patches.py:276-441](file://rdc_tool/runtime/shader_patches.py#L276-L441)
- [tests/test_shader_replace_contracts.py:166-301](file://tests/test_shader_replace_contracts.py#L166-L301)

**Section sources**
- [tests/test_dxil_edit_plan.py:13-33](file://tests/test_dxil_edit_plan.py#L13-L33)
- [tests/test_shader_replace_contracts.py:166-301](file://tests/test_shader_replace_contracts.py#L166-L301)

## 排查指南

### 常见问题与处置

| 现象 | 可能原因 | 建议检查 | 建议动作 |
|---|---|---|---|
| `edit_plan.can_replace == False` | debug source 不可用或不支持 | `input_kind`、`blocked_reason` | 改用只读反汇编或 full source replacement |
| `expected_source_hash` 不匹配 | 源码版本不一致 | original_hash vs expected | 重新计算哈希，或切换到 diff-only 模式 |
| `shader_patch_op_unsupported_for_encoding` | ops 不在 allowed_ops | allowed_ops vs requested op | 使用 diff_text，或改为 force_full_precision/insert_guard |
| `shader_patch_diff_failed` | unified diff 无法应用到 source | diff_hunk / rejected lines | 减少 diff 粒度或修正 diff |
| `shader_build_failed` | spirv-as / DXC / RenderDoc 编译器失败 | compiler_output、diagnostics | 补齐工具链，或检查源码语法 |
| `shader_replace_apply_failed` | ReplaceResource 失败 | exception_type、replacement_shader_id | 不重试 replacement；检查 session 健康 |
| `shader_replace_rebind_failed` | SetFrameEvent 失败 | failure_stage=rebind_event | 立即回滚 replacement 并检查渲染上下文 |
| `shader_replace_preserve_outputs_failed` | replacement 后没有颜色附件 | output_targets_before/after | 撤销替换；确认 pixel shader 输出 |
| remote replacement 验证失败 | live framebuffer probe 无输出 | failure_stage=validate_live_remote_outputs | 不要静默忽略；检查远端事件和呈现 |

### 安全原则总结

1. **先用只读诊断**：能只用 `get_disassembly` 解决的问题，不要立即替换。
2. **始终校验 can_replace**：不要绕过 edit plan。
3. **保留 source_before_text/source_after_text**：这是可追溯审计的核心证据。
4. **只信任 allowed_ops**：避免把任意 diff 当作安全变更。
5. **尊重 expected_source_hash**：防止跨版本源码误修补。
6. **把 replacement 当成临时状态**：永远准备好 revert。
7. **按 failure_stage 决定重试策略**：validation 错误通常可修正参数后重试；runtime 失败需要先检查 cleanup_attempted/context_preserved。
8. **区分 session 级替换与全局进程状态**：replacement 不应污染跨 session、跨 worker 的全局对象。

**Section sources**
- [rdc_tool/core/patch_engine.py:433-1124](file://rdc_tool/core/patch_engine.py#L433-L1124)
- [rdc_tool/runtime/shader_patches.py:384-441](file://rdc_tool/runtime/shader_patches.py#L384-L441)
- [docs/public-contract.md:1-32](file://docs/public-contract.md#L1-L32)

## 结论

SPIR-V / DXIL 着色器补丁机制的核心不是二进制 patch，而是一条以 edit_plan 为中心的意图驱动流水线：

- `shader_patches.py` 负责把高层 replacement 语义转换为 patch_spec 和 replacement metadata。
- `patch_engine.PatchEngine` 负责在 live replay 上下文中解析、校验、编译、替换和记录回滚信息。
- edit_plan 是第一道语义门：它将 safe/dangerous/cannot_replace 的表达落在 `can_edit_text`、`can_build`、`can_replace`、`allowed_ops`、`blocked_reason` 等字段上。
- patch 应用是一个有明确失败阶段的流程，每个阶段都要尽量释放临时资源并尝试恢复事件绑定。
- replacement 是 session 级热替换，不是全局进程副作用；成功时必须记录 `PatchRecord`，失败时必须考虑 revert。
- 外部工具链（spirv-as、DXC、RenderDoc）是构建阶段的硬性依赖，缺失时不应静默降级，而应通过 structured error 阻断不安全路径。
- 最终的成功判定必须以 observable 输出为准：compare original vs patched image，并以 canonical JSON 信封中的 fingerprint、hash、messages 和 artifacts 作为审计依据。

只要坚持“变化检测 → edit_plan → patch → application → rollback/observe”这一主线，就能在保持可审计性和可回滚性的前提下，安全地对 SPIR-V / DXIL 着色器进行可控修改。