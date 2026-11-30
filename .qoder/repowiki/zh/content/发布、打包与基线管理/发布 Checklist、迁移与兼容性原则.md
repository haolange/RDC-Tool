# 发布 Checklist、迁移与兼容性原则

<cite>
**本文引用的文件**   
- [docs/release-notes.md](file://docs/release-notes.md)
- [docs/public-contract.md](file://docs/public-contract.md)
- [docs/stability.md](file://docs/stability.md)
- [docs/troubleshooting.md](file://docs/troubleshooting.md)
- [pyproject.toml](file://pyproject.toml)
- [.github/workflows/ci.yml](file://.github/workflows/ci.yml)
- [scripts/package_release.py](file://scripts/package_release.py)
- [scripts/verify_release_package.py](file://scripts/verify_release_package.py)
- [scripts/release_gate.py](file://scripts/release_gate.py)
- [scripts/native_source_digest.py](file://scripts/native_source_digest.py)
- [rdc_tool/runtime_catalog.py](file://rdc_tool/runtime_catalog.py)
</cite>

## 目录
1. [适用范围与目标](#适用范围与目标)
2. [最终发布 Checklist](#最终发布-checklist)
3. [版本号与 Breaking Change 分类](#版本号与-breaking-change-分类)
4. [公共契约与稳定性约束](#公共契约与稳定性约束)
5. [Catalog Fingerprint 与工具定义变更](#catalog-fingerprint-与工具定义变更)
6. [Schema Version 与信封协议变更](#schema-version-与信封协议变更)
7. [Stability 政策矩阵](#stability-政策矩阵)
8. [发行包构建与验证流程](#发行包构建与验证流程)
9. [客户端发现与迁移处理](#客户端发现与迁移处理)
10. [Release Notes 编写模板](#release-notes-编写模板)
11. [常见问题与回退策略](#常见问题与回退策略)
12. [版本经理核对清单](#版本经理核对清单)

## 适用范围与目标
本文面向 release manager，把仓库现有门禁脚本、CI job、公共契约文档和故障排查约定转化为可执行的发布步骤，并给出破坏性兼容的命名、通知与回退建议。它不是普通开发工作流说明；最终发布必须满足“源码可复现、产物可验证、ABI 与原生运行环境配对、Agent 可见契约一致”的前提。

**本节来源**
- [docs/public-contract.md:1-30](file://docs/public-contract.md#L1-L30)
- [docs/stability.md:1-25](file://docs/stability.md#L1-L25)

## 最终发布 Checklist
以下清单按发布顺序组织；每项都应留有 CI 或命令行输出证据，而不是仅凭“本地通过”。

### 一、语义化版本管理
- 确认 `pyproject.toml` 中的 `version` 是本次发布的唯一真实来源。
- 如果只修复 bug：minor/patch（见后文分类）。
- 如果引入稳定 API 新增但不破坏旧调用方：考虑 minor。
- 如果 catalog fingerprint、canonical envelope、Agent 稳定命令或 public contract 行为发生变化：必须评估为 major。
- 不要只改文件名而不更新语义版本。

**本节来源**
- [pyproject.toml:5-11](file://pyproject.toml#L5-L11)

### 二、Changelog 与 Release Notes
- 在 `docs/release-notes.md` 中新增对应版本条目，至少包含：
  - 版本号与平台标题；
  - 主机布局或二进制产物变更；
  - CLI / daemon / worker / Agent 相关变更；
  - breaking changes 与回退策略；
  - known issues；
  - upgrade notes。
- 确保新版本标题格式与现有条目一致，例如以 `## <版本>` 开头。
- 当前 CI 会读取 `CHANGELOG.md`，因此若同时使用该项目根级 changelog 文件，也必须包含该版本标记。

**本节来源**
- [docs/release-notes.md:1-40](file://docs/release-notes.md#L1-L40)
- [scripts/verify_release_package.py:82-90](file://scripts/verify_release_package.py#L82-L90)

### 三、测试与 Smoke
- 在所有受支持的主机上运行 pytest。
- 执行 catalog 校验、catalog 生成检查与工具参考文档检查。
- 执行 markdown 健康检查与 identity 检查。
- 在 Windows 上运行无捕获的 doctor，确认 `ok=true`。
- 如需覆盖 Android/远程链路，应单独在 release gate 或人工验证阶段执行。

**本节来源**
- [.github/workflows/ci.yml:1-94](file://.github/workflows/ci.yml#L1-L94)

### 四、Lint、Format 与代码健康
项目没有显式 ruff/mypy 命令出现在当前 CI 或 release gate 中，但 release gate 仍会严格校验：
- 源树必需目录与文件；
- README、install、quickstart、agent-integration、troubleshooting、public-contract、stability、release-notes 等用户文档存在且不含受限安装引导词；
- catalog JSON 内容一致性；
- 捆绑 Python、RenderDoc、ADB 与 SPIR-V 工具链状态。

因此发布前应自行运行这些脚本，避免把 linter/formatter 结果漏到最后才失败。

**本节来源**
- [scripts/release_gate.py:20-67](file://scripts/release_gate.py#L20-L67)
- [scripts/release_gate.py:121-200](file://scripts/release_gate.py#L121-L200)

### 五、SBOM、许可证清单与源码快照
- 构建前确认为干净 checkout，因为发布打包脚本拒绝脏源码。
- 由 `scripts/package_release.py` 生成：
  - `RELEASE_MANIFEST.json` 或 `CANDIDATE_MANIFEST.json`；
  - `SBOM.json`；
  - `LICENSE_INVENTORY.json`；
  - `SHA256SUMS`。
- SBOM 记录组件名、版本、许可证与路径，其中顶层组件应为 Apache-2.0。

**本节来源**
- [scripts/package_release.py:12-31](file://scripts/package_release.py#L12-L31)
- [scripts/package_release.py:131-159](file://scripts/package_release.py#L131-L159)
- [scripts/package_release.py:173-192](file://scripts/package_release.py#L173-L192)

### 六、Native Digest 与 Native Build Receipt
- native build receipt 使用的 tree digest 来自 `scripts/native_source_digest.py`，它以提交对象、排序后的 git tree entry 与 blob sha256 计算，不依赖未跟踪文件或行尾转换。
- package 阶段要求 paired native runtime 状态为 `verified`；verify 阶段对候选包可能要求更窄的目标集合。
- 如果 native 端变更导致 fingerprint 变化，应在 release notes 中说明 ABI 或原生能力是否变化，并列出受影响平台和回退方式。

**本节来源**
- [scripts/native_source_digest.py:1-66](file://scripts/native_source_digest.py#L1-L66)
- [scripts/verify_release_package.py:165-205](file://scripts/verify_release_package.py#L165-L205)

### 七、验证发布包
发布前必须用待发布的 zip 文件执行 `scripts/verify_release_package.py`。它至少应完成：
- ZIP 内只有一个含 `cli/run_cli.py` 的包根；
- 公开命令白名单匹配；
- entrypoints 与实际文件匹配；
- 不泄漏 tests 目录或 `.rdc` fixture；
- LICENSE 字节与原源码一致；
- manifest、SBOM、license inventory、pyproject、打包 dist 中的 distribution 元数据、CHANGELOG 中的版本一致；
- source_revision 是完整 Git commit；
- manifest、SBOM、候选源码快照字段相互一致；
- 每个文件的 size 与 sha256 与清单一致；
- 配对 native 运行环境 `verified`；
- ZIP SHA256SUMS 与归档文件一致。

**本节来源**
- [scripts/verify_release_package.py:26-41](file://scripts/verify_release_package.py#L26-L41)
- [scripts/verify_release_package.py:93-165](file://scripts/verify_release_package.py#L93-L165)
- [scripts/verify_release_package.py:208-300](file://scripts/verify_release_package.py#L208-L300)

### 八、CI Tag Identity 与 Artifact
- 当 CI 收到 `v*` tag 时，tag 名称必须等于 `v` + 包版本，即 tag `v1.2.0` 必须对应 `pyproject.toml` 中的 `1.2.0`。
- 当前 release-package job 基于 Windows runner 打包 `windows-x64` 产物。
- 上传的 artifact 应至少包含：
  - `dist/rdc-tool-*-windows-x64.zip`；
  - `dist/SHA256SUMS`；
  - `dist/release_report.md`；
  - `intermediate/logs/release_package_source_gate.md`。

**本节来源**
- [.github/workflows/ci.yml:1-17](file://.github/workflows/ci.yml#L1-L17)
- [.github/workflows/ci.yml:59-94](file://.github/workflows/ci.yml#L59-L94)

### 九、Archives 与发布归档
- 不要把中间构建产物、IDE 缓存、untracked 文件或测试样本随正式发布。
- `package_release.py` 默认跳过 `tests`、`.git`、`.pytest_cache`、`.mypy_cache`、`.ruff_cache`、`__pycache__`、`.venv`、`dist`、`intermediate` 以及若干二进制后缀文件。
- release notes 中的签名信息、ZIP sha256 与归档文件 sha256 必须由已验证的 artifact 填写，不得手工臆造。

**本节来源**
- [scripts/package_release.py:34-50](file://scripts/package_release.py#L34-L50)
- [docs/release-notes.md:26-41](file://docs/release-notes.md#L26-L41)

## 版本号与 Breaking Change 分类
### Major、Minor、Patch 决策规则
| 变更类型 | 推荐版本 | 理由 |
|---|---|---|
| catalog fingerprint 变化、删除工具、改名工具、改变 tool group/name | major | catalog 指纹与工具集属于公开可见的 operation definitions。 |
| canonical envelope schema 从当前值变化 | major | 所有命令与操作共用结果信封；下游 SDK 可能解析 `schema_version`。 |
| stable agent commands (`context status|update|list|clear`、`vfs ...`、`diff ...`、`assert ...`) 的输入输出变化 | major | stability.md 明确列为面向 Agent 的稳定命令。 |
| 新增稳定 CLI 参数、返回值字段或能力探测项，且不破坏旧调用方 | minor | 可视为向后兼容扩展。 |
| bug 修复、性能优化、诊断输出增强 | patch | 不改变公开 API 语义。 |
| native ABI 或原生行为变化，可能影响回放/渲染准确性 | major | 可能破坏 Agent 校验、replay 正确性与 ABI 假设。 |
| platform-only behavior 差异（例如 preview 窗口） | 视是否破坏调用方预期而定；通常 minor 或 patch | 若无新 error code 或契约不变，可不视为 major。 |

### Catalog Fingerprint 变更何时算 breaking
`runtime_catalog.py` 通过排序的 JSON 序列化 `OPERATIONS` 列表生成 `fingerprint`。只要任一操作的 name、group、input_schema、description、parameter_raw、returns_raw、prerequisites 等参与序列化内容的字段发生变动，fingerprint 就可能变化。这不是单纯的实现细节，而是用于 catalog discovery 与确定性对比的数据契约。

因此：
- 重命名工具、改变 group 标签或修正描述内容，应先评估对外部使用者是否有契约含义。
- 如果只是内部重构但没有暴露给 catalog discover，则不一定需要 major。
- 一旦 catalog fingerprint 变化，release notes 应明确说明哪些工具集、组或能力模型发生了变化。

**本节来源**
- [rdc_tool/runtime_catalog.py:8-36](file://rdc_tool/runtime_catalog.py#L8-L36)
- [spec/validate_catalog.py:1-32](file://spec/validate_catalog.py#L1-L32)

### Schema Version 与 Envelope 协议变更
当前文档指出 canonical JSON 信封的 `schema_version` 为 `3.0.0`，公共入口和错误结构属于稳定契约。Envelope 变化可能影响：
- RDC-Agent；
- 任何自动化解析 JSON result 的工具；
- 断言类操作（`assert pipeline|image`）的消费者；
- replay API、remote bootstrap、daemon IPC 下游。

若必须升级 envelope：
- 标记为 major；
- 列出 `schema_version` 的旧值与新值；
- 说明新增字段、废弃字段与旧值解释；
- 给出下游消费者如何探测 `schema_version` 并选择解析分支；
- 提供回退策略，例如禁止未知 schema 自动降级。

**本节来源**
- [docs/public-contract.md:11-16](file://docs/public-contract.md#L11-L16)
- [docs/stability.md:10-24](file://docs/stability.md#L10-L24)

## Public Contract 约束
public-contract 定义的边界不能随意改动，尤其包括：
- 公开命令只有 `rdc-tool`；
- 结果信封字段 `tool_version`、`result_kind`、`ok`、`data`、`artifacts`、`error`、`meta`、`projections`；
- 前端拒绝只有在真正未尝试原生副作用时才返回带 proof 结构的 `category=validation`；
- catalog 真源在 `operation_definitions.py`，`tool_catalog.json` 是生成的静态快照；
- 删除的操作没有 alias 或转发处理器；
- context 隔离命名空间的行为、daemon/worker 生命周期、执行预算与进度帧形状；
- Android 远端连接、helper 归属与错误分类。

如需破坏性变更，release notes 必须包含：
1. 具体哪个公共契约发生变更；
2. 新行为的期望状态与旧行为；
3. 探测方式，例如查 error.code、capability 字段、schema_version、catalog fingerprint；
4. 回退策略，例如退回上一 compatible version、更换主机、切换远程回放；
5. 是否需要 Operator 先升级 Agent 或 CLI。

**本节来源**
- [docs/public-contract.md:1-16](file://docs/public-contract.md#L1-L16)
- [docs/public-contract.md:18-46](file://docs/public-contract.md#L18-L46)
- [docs/public-contract.md:48-56](file://docs/public-contract.md#L48-L56)

## Catalog Fingerprint 与工具定义变更
### 识别变更范围
- 查看 `rdc_tool/operation_definitions.py` 是否修改了工具名、group、input_schema 或 output 描述。
- 运行 `spec/validate_catalog.py` 确保 catalog JSON 名称唯一、无前缀错误、可读文本合法。
- 运行 `spec/build_catalog.py --check` 确保生成产物与源代码一致。
- 运行 `scripts/generate_tool_reference.py --check` 确保工具参考文档同步。

### 通知策略
- 对 Catalog Consumer：比较 catalog.fingerprint，而不是只比较包版本号。
- 对 Agent：由于 stable agent commands 固定，catalog 变化不一定破坏 Agent 命令；但如果 Agent 也消费通用工具集或 capability，需确认其实现仍接受新版 fingerprint。
- 对下游工具：建议读取 `version --json` 中的 catalog 身份，并在日志中记录 fingerprint 与工具数量，以便排查不一致问题。

**本节来源**
- [rdc_tool/runtime_catalog.py:38-45](file://rdc_tool/runtime_catalog.py#L38-L45)
- [specs/validate_catalog.py:65-153](file://spec/validate_catalog.py#L65-L153)
- [.github/workflows/ci.yml:13-33](file://.github/workflows/ci.yml#L13-L33)

## Schema Version 与信封协议变更
Envelope 是跨进程、跨 Agent、跨版本的统一契约。如果必须升级：

```mermaid
flowchart TD
    Start["解析响应"] --> CheckSchema["读取 schema_version"]
    CheckSchema --> IsCurrent{"是否与实现期望匹配？"}
    IsCurrent -->|"是"| ParseCurrent["按当前信封解析 data/error/meta"]
    IsCurrent -->|"否"| HandleUnknown["拒绝或降级为兼容模式"]
    ParseCurrent --> Success["继续调用链"]
    HandleUnknown --> UnknownErr["上报 incompatible_schema 或类似错误"]
```

**图示来源**
- [docs/public-contract.md:11-16](file://docs/public-contract.md#L11-L16)
- [docs/stability.md:10-24](file://docs/stability.md#L10-L24)

在 release notes 中必须说明：
- 旧 schema_version 是什么，新值是什么；
- 哪些字段被新增、重命名、移除或语义变化；
- 不支持新 schema 的消费者如何检测；
- 是否允许降级处理；
- 是否需要 Operator 升级所有节点才能滚动发布。

**本节来源**
- [docs/public-contract.md:11-16](file://docs/public-contract.md#L11-L16)
- [docs/release-notes.md:1-25](file://docs/release-notes.md#L1-L25)

## Stability 政策矩阵
| 组件 | 稳定程度 | 说明 |
|---|---|---|
| CLI 入口 `rdc-tool` | 高 | 明确列为稳定公开命令。 |
| Canonical JSON envelope | 高 | `schema_version` 及各核心字段稳定。 |
| Stable agent commands | 高 | `context status|update|list|clear`、`vfs ls|cat|tree|resolve`、`diff pipeline|image`、`assert pipeline|image`。 |
| Operation catalog | 中高 | 通过 generated catalog 与 fingerprint 暴露；名称与 group 具有契约意义。 |
| Internal models | 低 | 如 `SessionCapabilities`、`CaptureInfo`、`EventNode` 等主要用于运行时与测试。 |
| Daemon IPC 内部消息 | 低到中 | 虽有 HMAC 握手、心跳与进度帧约定，但稳定性优先于 CLI 与 envelope 契约。 |
| Replay API | 中高 | `rd.session.*` 属公开操作契约，行为须遵循 public-contract；实现细节可变。 |
| Remote bootstrap | 中到低 | Android/adb helper/bootstrap 链路复杂，更多以 structured error 和 session model 约束为主。 |
| Preview window | 低 | 仅在 Windows 可用，其他主机返回结构化 capability error。 |

**本节来源**
- [docs/stability.md:1-24](file://docs/stability.md#L1-L24)
- [docs/public-contract.md:96-118](file://docs/public-contract.md#L96-L118)

## 发行包构建与验证流程
```mermaid
sequenceDiagram
    participant Dev as "开发者"
    participant Gate as "发布门禁"
    participant Packager as "打包脚本"
    participant Verifier as "验证脚本"
    participant CI as "CI 工件"

    Dev->>Gate: 提交干净源码并触发发布流程
    Gate->>Gate: 校验必填文件、目录与用户文档
    Gate->>Gate: 校验运行时 manifest 与绑定工具
    Gate->>Packager: 调用 scripts/package_release.py
    Packager->>Packager: 生成 RELEASE/CANDIDATE MANIFEST、SBOM、LICENSE_INVENTORY
    Packager-->>Dev: 产出 dist/rdc-tool-*-windows-x64.zip
    Dev->>Verifier: 调用 scripts/verify_release_package.py
    Verifier->>Verifier: 校验入口、manifest、版本、checksum、native pairing
    Verifier-->>CI: 上传验证通过的工件
```

**图示来源**
- [.github/workflows/ci.yml:59-94](file://.github/workflows/ci.yml#L59-L94)
- [scripts/package_release.py:128-192](file://scripts/package_release.py#L128-L192)
- [scripts/verify_release_package.py:82-165](file://scripts/verify_release_package.py#L82-L165)

### 关键断点
- **Source gate**：release gate 会检查 src root 下的必需目录、README、docs、spec、tests 等结构，并校验 runtime manifest 中的 Python 与 binary file list。
- **Native packaging**：打包器读取 `binaries/native_build.json` 中的 receipt，决定携带哪组 Android helper 与 host runtime。
- **Candidate vs release manifest**：本地候选产物写 `CANDIDATE_MANIFEST.json`，release 写 `RELEASE_MANIFEST.json`，两者在 source_snapshot 与校验规则上有所区别。

**本节来源**
- [scripts/release_gate.py:20-67](file://scripts/release_gate.py#L20-L67)
- [scripts/package_release.py:57-105](file://scripts/package_release.py#L57-L105)
- [scripts/package_release.py:193-200](file://scripts/package_release.py#L193-L200)

## 客户端发现与迁移处理
### 场景一：Fingerprint Mismatch
**现象**
- Agent 或上游编排工具报告 catalog fingerprint 不一致；
- `tools list --json` 列出的工具集与期望版本或快照不同；
- CI 中 catalog validation 或 reference generation 失败。

**处理建议**
1. 读取 `version --json` 中的 catalog fingerprint 与 `tool_count`。
2. 与期望的 fingerprint 比较，不相等时视为不兼容。
3. 检查 release notes 是否记录了 tool name、group 或 definition 变更。
4. 不要依赖 `version` 字符串进行 compatibility 判断；使用 fingerprint。
5. 若为意外变更，应回滚到上一个 fingerprint 一致的版本。

**本节来源**
- [docs/release-notes.md:21-26](file://docs/release-notes.md#L21-L26)
- [rdc_tool/runtime_catalog.py:38-45](file://rdc_tool/runtime_catalog.py#L38-L45)

### 场景二：Operator Not Found
**现象**
- 调用某个已存在的操作名称却返回 not_found；
- `tools search`/`tools describe` 找不到目标；
- 升级后 Agent 或 CLI 无法找到原先可用的工具。

**处理建议**
1. 运行 `rdc-tool tools search <term>` 查找当前版本中的等价操作。
2. 用 `rdc-tool tools describe <name>` 确认 input schema、prerequisites 与 effect。
3. 若确实已被删除，应升级到兼容版本或在编排层切换到新工具名。
4. 注意：系统不会提供旧操作名别名；这是明确的 breaking change，不应掩盖为临时网络或启动问题。

**本节来源**
- [docs/troubleshooting.md:108-118](file://docs/troubleshooting.md#L108-L118)
- [docs/public-contract.md:56-66](file://docs/public-contract.md#L56-L66)

### 场景三：Result Schema Version Unsupported
**现象**
- 下游解析器遇到新的 `schema_version`；
- Agent、CLI 或自定义 consumer 无法解析 data/error/meta；
- 不同节点的 `version --json` 返回不同 envelope schema。

**处理建议**
1. 将 `schema_version` 作为兼容性路由键，而非只读诊断。
2. 不支持的新 schema：拒绝请求、中止 rollout 或回退到已知兼容版本，避免静默误解析。
3. 对 `data` 中新增字段保持向前兼容；对删除字段采用 undefined/null fallback 前的显式探测。
4. 对 `error.category` 为 `validation`、`capability`、`runtime` 的处理逻辑分别校验，不再仅依赖退出码。

**本节来源**
- [docs/public-contract.md:11-16](file://docs/public-contract.md#L11-L16)
- [docs/stability.md:16-36](file://docs/stability.md#L16-L36)

## Release Notes 编写模板
从 `docs/release-notes.md` 提取的最小必备章节如下：

- 版本标题
  - 必须写明版本与平台，例如 `Windows x64`。
- 主机布局与发行包
  - 如果 ZIP 结构、launcher、bundled Python、Android helper、native receipt 或 Linux/windows/macOS 支持度发生变化。
- CLI、Daemon 与配置
  - 新增、废弃或行为变化的公共命令；IPC、HMAC、context、config key 的变化。
- Catalog 与 Tool 接口
  - 工具名、group、schema、capability、rejection proof、progress/budget 行为。
- Agent 与 Remote
  - 稳定 agent commands、remote bootstrap、Android helper、forward、session recovery 变化。
- Native 与 RenderDoc 基线
  - ABI、原生回放、Pixel History、shader patch、driver/backend 兼容性变化。
- Known Issues
  - 已知失败组合、设备状态、capture API、平台能力限制。
- Upgrade Notes
  - 升级前必须执行的 operator action，例如重新 `daemon start`、清理 context、换主机、切换远端回放。
- Compatibility & Rollback
  - fingerprint mismatch、schema version mismatch、operator not found 时的回退策略。

示例模板骨架：

| 节 | 必填内容 |
|---|---|
| 版本 | `## X.Y.Z — 平台` |
| 主机布局与产物 | ZIP 文件名、entrypoint、bundled interpreter、native receipt、Linux/windows/macOS 支持状态 |
| 公共 CLI | 新增/删除命令、`--daemon-context`、`version --json` 字段变化 |
| Agent 命令 | stable agent commands 的变化 |
| Catalog 与 Protocol | fingerprint、schema_version、protocol 变化及兼容性探测 |
| Breaking Changes | 破坏性变更 + 回退策略 + 探测方式 |
| Known Issues | 不推广到未见测试的组合 |
| Upgrade Notes | 升级前必须做什么 |
| Archive Evidence | version、commit、ZIP checksum、SHA256SUMS checksum |

**本节来源**
- [docs/release-notes.md:1-90](file://docs/release-notes.md#L1-L90)

## 常见问题与回退策略
### 发布包包含测试或原始 capture
- verify_release_package.py 会拒绝 manifest 泄露 `tests/` 或 `.rdc` 文件。
- 解决方法：修复 `_should_skip`、`RELEASE_DIRS`、`EXCLUDE_DIRS`、`EXCLUDE_FILE_SUFFIXES` 的纳入逻辑，但不要直接加入二进制产物；应回到 packaging 过滤策略。

**本节来源**
- [scripts/verify_release_package.py:119-133](file://scripts/verify_release_package.py#L119-L133)

### CHANGELOG 或 version 不一致
- verify 脚本会校验：
  - SBOM version；
  - pyproject version；
  - rdc_tool distribution metadata version；
  - CHANGELOG.md 是否包含版本；
  - source_revision 是否为完整 40 位 hex。

**本节来源**
- [scripts/verify_release_package.py:82-165](file://scripts/verify_release_package.py#L82-L165)

### Native 目标不匹配
- 正式 release 与 local candidate 对 required native targets 的要求不同：candidate 可使用 paired targets，正式 release 可更强。
- 如果 native_manifest_status 不是 `verified`，发布包不能放行。

**本节来源**
- [scripts/package_release.py:57-72](file://scripts/package_release.py#L57-L72)
- [scripts/verify_release_package.py:165-205](file://scripts/verify_release_package.py#L165-L205)

### CI Tag 不匹配包版本
- 当前 CI 明确要求 tag 是 `v` + package version。
- 解决：确保 `pyproject.toml`、`CHANGELOG`、`docs/release-notes.md`、tag 三者一致后再打 tag。

**本节来源**
- [.github/workflows/ci.yml:68-72](file://.github/workflows/ci.yml#L68-L72)

## 版本经理核对清单
请逐项勾选并保留证据：

- [ ] 更新 `pyproject.toml` 的版本。
- [ ] 更新 `docs/release-notes.md` 的版本标题与章节。
- [ ] 如有破坏性变更，添加 breaking changes、回退策略、探测方式与 agent/downstream 通知。
- [ ] 运行 `spec/validate_catalog.py`、`spec/build_catalog.py --check`、`scripts/generate_tool_reference.py --check`。
- [ ] 运行 `python -m pytest tests`。
- [ ] 运行 markdown health 与 identity checks。
- [ ] 在 Windows 上运行 `rdc-tool --version` 与 `rdc-tool --json doctor`，确认成功。
- [ ] 运行 `scripts/package_release.py`，生成候选包。
- [ ] 运行 `scripts/verify_release_package.py`，确认无 leak、无版本漂移、native verified、checksum 一致。
- [ ] 如果变更涉及 native source tree，用 `scripts/native_source_digest.py` 核对 receipt 对应的 tree digest。
- [ ] 生成 `SHA256SUMS` 并校验归档 sha256。
- [ ] 将 artifact 归档到发布系统，并保留 release report、source gate log。
- [ ] 发布后在 `docs/release-notes.md` 归档 version、platform、breaking changes、known issues、upgrade notes。

**本节来源**
- [.github/workflows/ci.yml:59-94](file://.github/workflows/ci.yml#L59-L94)
- [scripts/package_release.py:128-192](file://scripts/package_release.py#L128-L192)
- [scripts/verify_release_package.py:82-205](file://scripts/verify_release_package.py#L82-L205)
- [scripts/native_source_digest.py:37-66](file://scripts/native_source_digest.py#L37-L66)