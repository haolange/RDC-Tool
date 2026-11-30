# Release 验证、完整性检查与 Gate

<cite>
**本文引用的文件 **
- [package_release.py](file://scripts/package_release.py)
- [verify_release_package.py](file://scripts/verify_release_package.py)
- [check_identity.py](file://scripts/check_identity.py)
- [release_gate.py](file://scripts/release_gate.py)
- [ci.yml](file://.github/workflows/ci.yml)
- [pyproject.toml](file://pyproject.toml)
</cite>

## 目录
1. [引言](#引言)
2. [项目结构](#项目结构)
3. [核心组件](#核心组件)
4. [体系结构总览](#体系结构总览)
5. [详细组件分析](#详细组件分析)
6. [依赖关系分析](#依赖关系分析)
7. [性能与可恢复性](#性能与可恢复性)
8. [失败分支语义与 Release Gate](#失败分支语义与-release-gate)
9. [典型工作流](#典型工作流)
10. [兼容性注意事项](#兼容性注意事项)
11. [故障排查指南](#故障排查指南)
12. [结论](#结论)

## 引言
本指南面向维护者，说明如何使用仓库中的三个关键脚本和一个 CI gate，构建、验证并发布 rdc-tool 的发布包。重点包括：

- `scripts/package_release.py`：构造候选发布包、生成 RELEASE_MANIFEST、SBOM、SHA256SUMS 和 release report。
- `scripts/verify_release_package.py`：对已提取或打包的发布内容进行完整性校验。
- `scripts/check_identity.py`：锁定废弃身份（rdx-tools / rdx）不再泄漏到文档与仓库条目中。
- `scripts/release_gate.py`：将源码契约、运行时 manifest、公共 CLI、catalog、测试证据和发布包检查整合为一个可报告门控。

文档严格依据脚本实际实现，不虚构额外产物格式。

## 项目结构
与 Release 相关的可执行逻辑主要集中在以下位置：

| 路径 | 职责 |
|---|---|
| `scripts/package_release.py` | 构建自包含 zip、生成 RELEASE_MANIFEST.json、CANDIDATE_MANIFEST.json、SBOM.json、LICENSE_INVENTORY.json、SHA256SUMS |
| `scripts/verify_release_package.py` | 校验压缩包、manifest、SBOM、checksum、入口点、公共命令、工具目录、运行时版本及 CLI contract |
| `scripts/check_identity.py` | 扫描文档并拒绝 rdx-tools 相关残留 |
| `scripts/release_gate.py` | 组合源码检查、catalog、manifest、bundle、CLI smoke、optional bash smoke 和发布包一致性 |
| `.github/workflows/ci.yml` | 在 GitHub Actions 中运行契约、测试、doctor 检查和正式 release zip |
| `pyproject.toml` | 定义 package 名称、版本号、入口点和 pytest 默认行为 |

```mermaid
graph TB
    subgraph "Release 构建与验证"
        PR["scripts/package_release.py"]
        VP["scripts/verify_release_package.py"]
        RG["scripts/release_gate.py"]
        CI[".github/workflows/ci.yml"]
    end

    subgraph "代码契约"
        PC["specs/tool_catalog.json"]
        PG["spec/build_catalog.py"]
        VC["spec/validate_catalog.py"]
        PRG["scripts/generate_tool_reference.py"]
    end

    subgraph "产物"
        ZIP["dist/rdc-tool-*-*.zip"]
        SHA["dist/SHA256SUMS"]
        RM["RELEASE_MANIFEST.json"]
        SBOM["SBOM.json"]
        LI["LICENSE_INVENTORY.json"]
        RR["dist/release_report.md"]
    end

    CI --> PR
    PR --> VP
    PR --> ZIP
    PR --> RM
    PR --> SBOM
    PR --> LI
    PR --> SHA
    PR --> RR
    RG --> PC
    RG --> VC
    RG --> PRG
```

**图表来源**
- [package_release.py:201-367](file://scripts/package_release.py#L201-L367)
- [verify_release_package.py:1-200](file://scripts/verify_release_package.py#L1-L200)
- [release_gate.py:1-200](file://scripts/release_gate.py#L1-L200)
- [ci.yml:1-94](file://.github/workflows/ci.yml#L1-L94)

**章节来源**
- [package_release.py:201-367](file://scripts/package_release.py#L201-L367)
- [verify_release_package.py:201-381](file://scripts/verify_release_package.py#L201-L381)
- [release_gate.py:201-495](file://scripts/release_gate.py#L201-L495)
- [ci.yml:1-94](file://.github/workflows/ci.yml#L1-L94)
- [pyproject.toml:1-42](file://pyproject.toml#L1-L42)

## 核心组件
### `scripts/package_release.py`
该脚本是发布包的主制造器。它负责：

- 从仓库顶层和选定的 binaries 子树拷贝发布内容。
- 排除测试目录、虚拟环境缓存、构建中间文件和只用于构建的二进制后缀。
- 根据 receipt 和 Android target 列表决定是否需要携带 Android helper APK。
- 生成 RELEASE_MANIFEST 或 CANDIDATE_MANIFEST。
- 生成 SBOM.json，其中包含 rdc-tool 及其 bundled tools 的许可证元信息。
- 生成 LICENSE_INVENTORY.json。
- 写入 dist 下的 zip、SHA256SUMS 和 release_report.md。

重要入口参数如下：

| 参数 | 默认值 | 作用 |
|---|---:|---|
| `--out-dir` | `dist` | 输出目录 |
| `--version` | Python package 真实版本 | 期望版本；与当前 `TOOL_VERSION` 不匹配时返回 2 |
| `--candidate-dir` | 空 | 构建本地候选目录 |
| `--runtime-root` | 空 | 仅候选模式下有效，指定已验证 runtime 根路径 |

注意：普通发布模式不接受 `--runtime-root`，只有 `--candidate-dir` 才能配合外部已验证 runtime。

#### 候选 Release Manifest 的构造方式
当使用 `--candidate-dir` 且提供 `--runtime-root` 时：

1. 检查外部 runtime 的 paired native status 是否为 verified。
2. 计算工作区快照：base revision 与 HEAD 二进制 diff 的 SHA-256。
3. 拷贝源文件和所选 binaries。
4. 再次确认拷贝前后源未变化、每个输入文件的 size 和 sha256 未变。
5. 生成 CANDIDATE_MANIFEST.json，其中 `kind` 为 `local_validation_candidate`，`source_snapshot` 包含 base revision、working_diff_sha256 和 shipped_source_sha256。
6. 同步更新 SBOM 的 `kind` 和 `source_snapshot`。
7. 内部调用验证函数自检候选包的 identity、manifest 和 license inventory。
8. 最终重命名为用户指定的 `intermediate/*` 或 `dist/*` 候选目录。

#### Expected Artifacts
完整发布模式下，主要产出如下：

| 产物 | 生成位置 | 是否由脚本写入 | 后续用途 |
|---|---|---|---|
| rdc-tool zip | `dist/rdc-tool-<version>-<host-target>.zip` | 是 | 正式发布 artifact |
| SHA256SUMS | `dist/SHA256SUMS` | 是 | 校验 zip 指纹 |
| release_report.md | `dist/release_report.md` | 是 | 记录 version、platform、package、sha256、files |
| RELEASE_MANIFEST.json | zip 内部 `rdc-tool/RELEASE_MANIFEST.json` | 是 | 归档内清单 |
| SBOM.json | zip 内部 `rdc-tool/SBOM.json` | 是 | 软件物料清单 |
| LICENSE_INVENTORY.json | zip 内部 `rdc-tool/LICENSE_INVENTORY.json` | 是 | 许可证库存 |
| CANDIDATE_MANIFEST.json | 仅候选目录 | 是 | 本地验证候选清单 |

**章节来源**
- [package_release.py:1-120](file://scripts/package_release.py#L1-L120)
- [package_release.py:121-200](file://scripts/package_release.py#L121-L200)
- [package_release.py:201-367](file://scripts/package_release.py#L201-L367)

### `scripts/verify_release_package.py`
该脚本用于“验证”而不是“构建”，支持两种输入：

- `--zip <path>`：验证一个 zip 文件。
- `--candidate-dir <path>`：验证本地候选目录。
- `--metadata-only`：跳过启动 CLI 的流程化校验，只做文件与元数据检查。

#### 验证清单

| 类别 | 检查项 | 失败语义 |
|---|---|---|
| 解压后结构 | 只找到一个含 `cli/run_cli.py` 的包根 | blocking |
| ZIP 指纹 | SHA256SUMS 必须包含该 zip，且哈希匹配 | blocking |
| 包根存在性 | RELEASE_MANIFEST.json、SBOM.json、LICENSE_INVENTORY.json 存在 | blocking |
| public_commands | RELEASE_MANIFEST 和 CLI version 都要求公开命令集合一致 | blocking |
| entrypoints | 发布 manifest 的 entrypoints 与实际物理文件一致 | blocking |
| tests 泄漏 | manifest 不得暴露 `tests` 或 `.rdc` 夹具 | blocking |
| 许可证 | rdc-tool 许可证必须是 Apache-2.0 | blocking |
| SBOM schema | schema 必须等于预期常量 | blocking |
| 版本号 | LICENSE、CHANGELOG、pyproject、bundle distribution、SBOM、RELEASE_MANIFEST 的版本必须一致 | blocking |
| Git commit | source_revision 必须为 40 位十六进制字符串 | blocking |
| 文件指纹 | manifest 中每个文件 size 与 sha256 必须匹配 | blocking |
| Candidate 元数据 | kind、source_snapshot、digest、base revision、shipped/source diff 一致性 | blocking |
| Native runtime | 非候选模式需要 paired native 状态 verified；候选模式按 receipt 配对检查 | blocking |
| 绑定加载器 | 内置 Python + native library + binding module 路径必须正确 | blocking |
| doctor | `--json doctor` 成功，result_kind 为 `rdc_tool.doctor` | blocking |
| 物理 launcher | 独立 launcher 文件也能 doctor | blocking |
| version payload | public_commands、tool_version、catalog fingerprint、entrypoints 完整 | blocking |
| tools catalog | `tools list --json` 的 tool_count 和工具名集合必须匹配 packaged catalog | blocking |
| CLI contract | 上下文、VFS 等正向与负向错误契约 | blocking |

对于 candidate 目录，默认进入 isolated release runtime 环境，再运行上述流程化验证；若传入 `--metadata-only`，则只执行基础 identity 与清单校验。

**章节来源**
- [verify_release_package.py:1-120](file://scripts/verify_release_package.py#L1-L120)
- [verify_release_package.py:121-240](file://scripts/verify_release_package.py#L121-L240)
- [verify_release_package.py:241-381](file://scripts/verify_release_package.py#L241-L381)

### `scripts/check_identity.py`
这是纯静态检查脚本，目的是防止历史身份 `rdx-tools`、`rdx` 通过文档、仓库文件、二进制或安装脚本回流。

它扫描：

- README.md
- AGENTS.md
- docs 下所有 Markdown

并在文本行中搜索非注释语义上的旧标识符；如果不在“Breaking:”行前缀上下文中匹配到旧标识符，还会报“retired identity”。随后还检查是否存在遗留目录或文件：

- `rdx`
- `bin/rdx`
- `bin/rdx.cmd`
- `scripts/rdx_install.ps1`

一旦检测到问题，打印失败位置并返回非零退出码。该脚本属于文档/仓库治理层面，不直接参与 zip 构建，但可作为 PR 合并门。

**章节来源**
- [check_identity.py:1-28](file://scripts/check_identity.py#L1-L28)

### `scripts/release_gate.py`
Release gate 是一个综合验证器。它在隔离 runtime 环境中逐项记录检查结果，并生成 Markdown 报告。关键模块包括：

- 源码结构检查：必要目录、pyproject、CHANGELOG、THIRD_PARTY_NOTICES、agent playbook、tool reference 等。
- Catalog surface 检查：spec/tool_catalog.json 的工具名集合与运行时 catalog payload 对比，fingerprint 必须相等。
- tool-reference 新鲜度：generated document 必须与 spec 保持一致。
- Runtime manifest integrity：检查 bundled runtime 中每个文件的 size 与 sha256。
- Paired native 工具：ADB、SPIR-V 等捆绑宿主工具。
- Bundled Python layout：解释器布局合法。
- Public command help：`usage: rdc-tool`。
- Doctor/version/tools list/context/status/vfs 等公共 API 与负向契约。
- Optional bash smoke log：`intermediate/logs/smoke_cli.log`。
- Optional release package verification：查找 dist 下最新 zip，校验 SHA256SUMS、verify_release_package、source vs archive 清单一致性。

其 `main()` 最终会将 `overall: PASS/FAIL` 写回报告，并以整体结果作为退出码。

**章节来源**
- [release_gate.py:1-200](file://scripts/release_gate.py#L1-L200)
- [release_gate.py:201-495](file://scripts/release_gate.py#L201-L495)

## 体系结构总览

```mermaid
sequenceDiagram
    participant Maintainer as "维护者"
    participant CI as "GitHub Actions"
    participant Package as "package_release.py"
    participant Gate as "release_gate.py"
    participant Verify as "verify_release_package.py"
    participant Artifact as "发布产物"

    CI->>Package: 触发构建
    Package->>Gate: --report=... (Source Qualification)
    Gate-->>Package: Source check result
    Package->>Package: copy + write RELEASE_MANIFEST + SBOM + LICENSE_INVENTORY
    Package->>Verify: --zip=<staged zip>
    Verify-->>Package: ZIP、identity、payload、contract 通过
    Package->>Artifact: 写入 zip、SHA256SUMS、release_report.md
    CI->>Artifact: 上传已验证 artifact
```

**图表来源**
- [ci.yml:57-94](file://.github/workflows/ci.yml#L57-L94)
- [package_release.py:241-367](file://scripts/package_release.py#L241-L367)
- [verify_release_package.py:320-381](file://scripts/verify_release_package.py#L320-L381)
- [release_gate.py:360-495](file://scripts/release_gate.py#L360-L495)

## 详细组件分析

### `package_release.py`：候选 Release Manifest 的入口与约束

该脚本的主入口接受四个参数：`--out-dir`、`--version`、`--candidate-dir`、`--runtime-root`。

- 普通发布模式：
  - 检查 `--version` 与当前 package 版本一致。
  - 执行 `_qualify_source`：先校验 paired native runtime，再调用 release_gate 的 `main` 做源码资格验证。
  - 确保 qualification 前后 source revision 不变。
  - 读取当前 HEAD revision，生成 zip、manifest、sha256sums 和 release report。
  - 调用 verify 完成第二次校验。
  - 再次检查 head revision 与原始输入文件的 size/sha256，避免异步任务修改源码。
  - 成功后以原子方式移动 zip、SHA256SUMS、release_report.md。

- 候选发布模式：
  - 必须同时提供 `--candidate-dir`。
  - 可选提供 `--runtime-root`；如果提供，则必须在 paired native verified 后才继续。
  - 生成 candidate source snapshot，然后调用验证函数确保 CANDIDATE_MANIFEST.json、SBOM.json、LICENSE_INVENTORY.json 与 identity 一致。
  - 输出目录允许位于 intermediate 或 dist，但要求 candidate output 不能与 runtime input root 重叠。

```mermaid
flowchart TD
    Start(["package_release.main"]) --> CheckVersion["检查 --version 与 TOOL_VERSION"]
    CheckVersion --> Mode{"是否候选模式"}
    Mode -->|否| QualifySource["_qualify_source：paired native + release_gate"]
    QualifySource --> ZipBuild["复制文件 + 生成 RELEASE_MANIFEST + SBOM + LICENSE_INVENTORY"]
    ZipBuild --> Zip["压缩 zip"]
    Zip --> Sum["生成 SHA256SUMS"]
    Sum --> VerifyZip["verify_release_package --zip"]
    VerifyZip --> Accept["原子移动产物"]

    Mode -->|是| ValidateRuntime["检查 paired native verified"]
    ValidateRuntime --> Snapshot["计算 base_revision + working_diff_sha256"]
    Snapshot --> CopyTree["拷贝源码与二进制"]
    CopyTree --> WriteCandidate["生成 CANDIDATE_MANIFEST + SBOM + LICENSE_INVENTORY"]
    WriteCandidate --> SelfCheck["内部验证 candidate 清单与 identity"]
    SelfCheck --> Rename["输出候选目录"]
```

**图表来源**
- [package_release.py:241-367](file://scripts/package_release.py#L241-L367)

#### Expected artifacts 的来源
zip 内部的 manifest 包含：

| 字段 | 含义 |
|---|---|
| name | `rdc-tool` |
| version | Python 包版本 |
| platform | host_target |
| source_revision | HEAD commit |
| public_commands | ["rdc-tool"] |
| entrypoints | 预定义的入口路径 |
| file_count | files 数组长度 |
| files | 每个文件的 path、size、sha256 |

SBOM 的 schema 为 `rdc-tool.sbom`，components 至少包含 rdc-tool，以及 bundled_tools 下的工具。

**章节来源**
- [package_release.py:121-200](file://scripts/package_release.py#L121-L200)
- [package_release.py:201-240](file://scripts/package_release.py#L201-L240)
- [package_release.py:300-367](file://scripts/package_release.py#L300-L367)

### `verify_release_package.py`：发布包校验流水线

它区分两类场景：

1. 针对 `--zip`：解压到临时目录，恢复权限，按清单逐文件校验，然后进入 isolated release runtime 运行运行时和 CLI contract。
2. 针对 `--candidate-dir`：直接在候选目录上检查 CANDIDATE_MANIFEST.json，并可跳过 CLI 流程式检查。

关键校验顺序如下：

```mermaid
flowchart TD
    A["开始"] --> B{"ZIP 还是候选目录"}
    B -->|ZIP| C["校验 SHA256SUMS"]
    C --> D["解压并找唯一包根"]
    B -->|候选| E["直接取候选目录"]
    D --> F["校验 RELEASE_MANIFEST"]
    E --> F
    F --> G["校验 LICENSE_INVENTORY + SBOM schema + licenses"]
    G --> H["校验版本号、Git commit、SBOM source_revision"]
    H --> I{"是否 metadata_only"}
    I -->|是| J["结束"]
    I -->|否| K["isolated_release_runtime"]
    K --> L["bundled native loader"]
    L --> M["doctor + launcher file doctor"]
    M --> N["version --json payload"]
    N --> O["tools list catalog"]
    O --> P["CLI positive/negative contract"]
    P --> Q["PASS"]
```

**图表来源**
- [verify_release_package.py:241-381](file://scripts/verify_release_package.py#L241-L381)

#### 与 checksum、Identity、ABI 的关系

| 概念 | 实现细节 |
|---|---|
| checksum | zip 级 SHA256SUMS；RELEASE_MANIFEST 中每个文件的 sha256；runtime manifest 中每个 bundle 文件 sha256 |
| identity | VERSION、source_revision、SBOM source_revision、license inventory、bundled distribution METADATA、CHANGELOG 必须一致 |
| ABI / native | 通过 paired native manifest status 判定；bundled Python 和 native loader 会验证 runtime_dir 下 executable、native library、binding_module 路径一致性 |
| catalog fingerprint | 仅在 release_gate 中比较 spec/tool_catalog.json 的 fingerprint 与 `catalog_payload()` |
| SBOM | schema、component、version、platform、source_revision、source_snapshot |

**章节来源**
- [verify_release_package.py:85-199](file://scripts/verify_release_package.py#L85-L199)
- [verify_release_package.py:241-381](file://scripts/verify_release_package.py#L241-L381)

### `check_identity.py`：文档身份治理
该脚本不是发布构建的必要条件，而是一个保护性 gate：

- 不允许文档出现 `rdx-tools`、`rdx`、`bin/rdx`、`rdx_install`。
- 特殊处理 `tool-convergence-tasks.md`：视为历史任务清单，不参与旧身份扫描。
- 如果发现旧二进制或安装脚本，直接报错。
- 输出为多个失败行加上 `[identity] N failures`。

CI 在 `contract`、`linux` job 中都执行了该脚本，说明它属于 pull request 强制门，而非仅 release 阶段。

**章节来源**
- [check_identity.py:1-28](file://scripts/check_identity.py#L1-L28)
- [ci.yml:20-47](file://.github/workflows/ci.yml#L20-L47)

### `release_gate.py`：Release Gate 的工作边界
Release gate 的核心不是“打 zip”，而是回答：**这个源码 checkout 和当前 runtime 是否满足发布质量标准。**

它负责：

- 检查 changelog 是否包含当前 version。
- 检查必需目录和文件。
- 禁止 user-facing 文档出现 venv、uv.lock、pip install 等 bootstrap 描述。
- 校验 catalog public surface：spec/tool_catalog.json 的 tool_count 必须等于数组长度，工具名集合和 fingerprint 必须与运行时 catalog payload 完全一致。
- 校验 docs/tool-reference.md 是否由 generate_tool_reference.py 生成。
- 校验 runtime manifest：python/ 以外不能包含 pdb/lib/exp/ilk/h 等 build-only suffix，每个文件必须存在，size 和 sha256 必须一致。
- 校验 bundled host tools、bundled python layout。
- 执行公共命令集：help、doctor、version、tools list、context status/list/update/clear、vfs ls、launcher file doctor。
- 执行负向契约：VFS tree TSV 投影不支持、call context TSV 投影缺失、diff pipeline/no session、assert no session。
- 运行 dev Python cli/run_cli.py help 与 bundled interpreter doctor。
- 运行 spec/validate_catalog.py 和 scripts/check_markdown_health.py。
- 可选检查 bash smoke report。
- 可选检查 release package。

**章节来源**
- [release_gate.py:1-115](file://scripts/release_gate.py#L1-L115)
- [release_gate.py:116-200](file://scripts/release_gate.py#L116-L200)
- [release_gate.py:201-359](file://scripts/release_gate.py#L201-L359)
- [release_gate.py:360-495](file://scripts/release_gate.py#L360-L495)

## 依赖关系分析

```mermaid
graph LR
    PR["scripts/package_release.py"]
    VP["scripts/verify_release_package.py"]
    RG["scripts/release_gate.py"]
    CIJ[".github/workflows/ci.yml"]
    PY["pyproject.toml"]

    PR --> RG
    PR --> VP
    CIJ --> PR
    CIJ --> PY
    RG --> PR
    RG --> VP
```

**图表来源**
- [package_release.py:241-367](file://scripts/package_release.py#L241-L367)
- [verify_release_package.py:320-381](file://scripts/verify_release_package.py#L320-L381)
- [release_gate.py:360-495](file://scripts/release_gate.py#L360-L495)
- [ci.yml:1-94](file://.github/workflows/ci.yml#L1-L94)
- [pyproject.toml:1-42](file://pyproject.toml#L1-L42)

耦合关系总结：

- `package_release.py` 依赖 `release_gate.py` 完成 source qualification，依赖 `verify_release_package.py` 完成 zip 最终验证。
- `verify_release_package.py` 依赖 `scripts.release_runtime.isolated_release_runtime` 创建隔离环境，并使用 `scripts.package_release.ENTRYPOINTS`、`SBOM_SCHEMA` 与 `certified_targets`。
- `release_gate.py` 依赖 `package_release.release_inputs` 做 source vs package manifest 对照，也复用 release packaging 的 runtime 结构与 tool catalog。
- CI 把 `spec/validate_catalog.py`、`spec/build_catalog.py`、`generate_tool_reference.py`、pytest、markdown health、identity check、release package 串联起来。

**章节来源**
- [package_release.py:241-367](file://scripts/package_release.py#L241-L367)
- [verify_release_package.py:1-200](file://scripts/verify_release_package.py#L1-L200)
- [release_gate.py:201-495](file://scripts/release_gate.py#L201-L495)
- [ci.yml:1-94](file://.github/workflows/ci.yml#L1-L94)

## 性能与可恢复性

### 时间特征
- `package_release.py` 的 zip 使用 ZIP_DEFLATED 压缩级别 9，意味着更保守但更稳定的发布产物。
- `verify_release_package.py` 会对每个文件重新读磁盘计算 sha256，并对 CLI 执行设置 180 秒超时。
- `release_gate.py` 在释放资源后会写入 cleanup 结果，使 failure report 仍可诊断。

### 可恢复性
- 普通 release 模式在 _accept_release 中保留先前 SHA256SUMS、release_report.md；如果原子移动失败，会尝试回滚已有文件，并把残留原始内容保存到 recovery temp 目录。
- candidate 模式不会覆盖已有发布 zip；即使目标存在也会抛出 `FileExistsError`。
- release gate 会在异常情况下尽可能追加 runtime cleanup 子项，避免掩盖上层错误。

**章节来源**
- [package_release.py:282-340](file://scripts/package_release.py#L282-L340)
- [verify_release_package.py:50-67](file://scripts/verify_release_package.py#L50-L67)
- [release_gate.py:447-495](file://scripts/release_gate.py#L447-L495)

## 失败分支语义与 Release Gate

### Blocking 失败
以下为应当阻止 release 的情况：

| 场景 | 脚本 | 原因 |
|---|---|---|
| ZIP SHA256SUMS 不匹配 | verify_release_package.py | 归档被篡改、传输错误或构建过程不一致 |
| RELEASE_MANIFEST 列出但不存在的 entrypoints | verify_release_package.py | 发布产物不完整 |
| manifest 泄露 tests 或 .rdc 夹具 | verify_release_package.py | 发布物混入测试数据 |
| SBOM schema 不正确 | verify_release_package.py | 物料清单不符合发行约定 |
| 版本号不一致 | verify_release_package.py | CHANGELOG、pyproject、distribution METADATA、SBOM、manifest 未同步 |
| source_revision 不是完整 git commit | verify_release_package.py | 无法关联源码 |
| file size 或 sha256 不一致 | verify_release_package.py | 包中某个文件损坏或变更 |
| Native paired runtime 未验证 | verify_release_package.py、package_release.py | Android helpers 或 binary receipt 不一致 |
| Version payload 缺少 fingerprint 或 public_commands | verify_release_package.py | CLI runtime identity 不完整 |
| tools list 与 packaged catalog 不一致 | verify_release_package.py | 动态工具列表漂移 |
| 公共 CLI contract 返回意外 exit 或 error code | verify_release_package.py、release_gate.py | 运行期行为发生变化 |
| Catalog fingerprint 与代码定义不一致 | release_gate.py | breaking change 未被 spec/catalog 同步 |
| Source package does not match source_manifest | release_gate.py | release package 比 clean checkout 陈旧或不一致 |

### 可恢复或非阻塞场景
| 场景 | 行为 | 建议操作 |
|---|---|---|
| bash smoke log 不存在且未开启 `--require-smoke-reports` | 通过 | 如果需要强证据，加 `--require-smoke-reports` 并运行 `smoke_cli.sh` |
| release package 未开启 `--require-release-package` | 跳过 | 手工或 CI 显式要求发布包时再检查 |
| 候选目录存在 `RELEASE_MANIFEST.json` | 校验失败 | candidate 不应包含正式 manifest；应由发布流程生成 |
| candidate source changed during copy | 失败 | 重新执行候选构建 |
| user docs 中包含 uv/pip/venv 引导文本 | gate 失败 | 删除或删除受控 bootstrap 指引 |
| CHANGELOG 缺少当前 version | gate 失败 | 添加 `## <version>` 标题 |
| `docs/tool-reference.md` 与生成的内容不一致 | gate 失败 | 执行 generate_tool_reference.py |

**章节来源**
- [verify_release_package.py:121-240](file://scripts/verify_release_package.py#L121-L240)
- [verify_release_package.py:241-381](file://scripts/verify_release_package.py#L241-L381)
- [release_gate.py:201-495](file://scripts/release_gate.py#L201-L495)

## 典型工作流

### 日常开发 + 契约门禁
适用于所有平台 PR：

```text
git clone ... && cd RDC-Tool
python -m pip install -e ".[dev]"
python spec/validate_catalog.py
python spec/build_catalog.py --check
python scripts/generate_tool_reference.py --check
python -m pytest tests -q --basetemp=intermediate/ci-tests
python scripts/check_markdown_health.py
python scripts/check_identity.py
```

其中 pytest 默认扫描 `tests`，不扫描 `.git`、`intermediate`、`binaries`；markers unit/contract/fixture_integration 可用于进一步筛选，但 CI 本身只是跑全部测试。

### 本地候选构建
适合维护者在引入改动后验证候选产物，而不产生正式 release：

```text
python scripts/package_release.py --candidate-dir intermediate/candidate --runtime-root intermediate/runtime_or_root
python scripts/verify_release_package.py --candidate-dir intermediate/candidate
```

如果只提供 `--candidate-dir` 而不传 `--runtime-root`，则不使用额外 runtime；如果提供了 `--runtime-root`，必须先经过 paired native verified。

### 本地完整版源 Gate
验证仓库源码、运行时 bundle、public CLI、catalog、可选 smoke 和可选 release package：

```text
python scripts/release_gate.py
python scripts/release_gate.py --require-smoke-reports
python scripts/release_gate.py --require-release-package
```

如果已经存在 `dist/rdc-tool-*-{host}.zip`，它会优先选取最新产物并与 SHA256SUMS、source manifest 一起校验。

### 正式发布
仓库 CI 在 tag push 时执行：

1. 校验 tag 与 `__version__` 一致。
2. 使用 package_release.py 打包提交的可信 checkout。
3. 上传 zip、SHA256SUMS、release_report.md 与 release gate source report。

```text
# 开发者准备
python -m pip install -e ".[dev]"
python scripts/release_gate.py --require-release-package
python scripts/package_release.py

# 提交后，在仓库标签处触发
git tag v1.2.0
git push origin v1.2.0
```

**章节来源**
- [ci.yml:20-94](file://.github/workflows/ci.yml#L20-L94)
- [package_release.py:300-367](file://scripts/package_release.py#L300-L367)
- [release_gate.py:360-495](file://scripts/release_gate.py#L360-L495)

## 兼容性注意事项

### major/minor 与 Breaking Change
该仓库通过两个层保护兼容性：

1. 代码层：`spec/tool_catalog.json`、`catalog_payload()`、`catalog fingeprint`。
2. 产物层：`version --json` 返回的 catalog fingerprint 必须稳定，client 消费 runtime 依赖该 fingerprint。

release gate 明确要求 catalog 的工具名集合与 fingerprint 必须与运行时 catalog payload 一致。这意味着，只要 catalog 或 tool identity 发生打破兼容的变动，就必须重新构建 spec/catalog，并确保 fingerprint 更新；否则 release gate 会失败。

### 防止旧 client 消费新版 runtime
虽然 verify_release_package.py 不模拟旧 client，但它会校验：

- `version --json` 中 catalog fingerprint 和 tool_count 存在。
- `tools list --json` 的输出与 packaged catalog 一致。
- release_gate 中 spec/tool_catalog.json 与运行时 catalog 的 fingerprint 一致。

因此，如果 runtime 增加了一个新的 tool 或改变 tool identity，而 spec 没有同步，gate 会在构建前失败；如果只有客户端升级策略有问题，应在产品侧的 client 兼容性矩阵中约束，而不能依赖发布脚本去猜测历史 client 能力。

### Catalog Payload 与 Client 消费的断言

```mermaid
flowchart TD
    Dev["开发者修改 tool 定义"] --> Spec["spec/tool_catalog.json"]
    Spec --> BuildCatalog["spec/build_catalog.py"]
    BuildCatalog --> Fingerprint["catalog fingerprint 变化"]
    Fingerprint --> Gate["release_gate：catalog fingerprint == runtime payload"]
    Gate --> Publish["通过时才允许发布"]
```

**图表来源**
- [release_gate.py:115-200](file://scripts/release_gate.py#L115-L200)

**章节来源**
- [release_gate.py:115-200](file://scripts/release_gate.py#L115-L200)
- [verify_release_package.py:291-340](file://scripts/verify_release_package.py#L291-L340)

## 故障排查指南

### checksum mismatch
**症状**：`verify_release_package.py` 报 archive checksum mismatch 或 manifest path bytes do not match。

**排查步骤**：

1. 确认 dist/SHA256SUMS 中包含正确的 zip 文件名和哈希。
2. 确认没有被其它进程重复写入 dist 目录。
3. 如果使用 candidate 模式，检查 `working_diff_sha256` 是否反映真实 HEAD 与 index/workspace diff。
4. 如果是 package vs source 不一致，查看 release_gate 的 `release package is stale relative to source tree` 输出，定位 missing/extra 路径。

关键检查位置：

- ZIP SHA256SUMS：`verify_release_package._verify_archive_checksum`
- File-level sha256：`verify_release_package._verify_release_identity`
- Source vs package manifest：`release_gate._check_package_matches_source`

**章节来源**
- [verify_release_package.py:178-199](file://scripts/verify_release_package.py#L178-L199)
- [verify_release_package.py:145-175](file://scripts/verify_release_package.py#L145-L175)
- [release_gate.py:263-332](file://scripts/release_gate.py#L263-L332)

### missing artifact
**症状**：找不到 zip、RELEASE_MANIFEST.json、CLI entrypoints 或 test paths leaked。

**排查步骤**：

1. 确认 `_should_skip` 没有误排除必要的 binaries；例如 Android helpers 是否来自 receipt 配对的 target。
2. 确认 candidate 模式没有在错误的 root 下拷贝 binaries。
3. 检查 RELEASE_MANIFEST.entrypoints 与 VERIFY 期望的 ENTRYPOINTS 常量是否一致。
4. 检查是否有 `.rdc` fixture 漏出到 manifest。

关键判断点：

- expected entrypoints：`VERIFY_EXPECT_ENTRYPOINTS` 和 `scripts.package_release.ENTRYPOINTS`
- tests/rdc leakage：`_verify_release_manifest`
- paired Android targets：`certified_targets`、`paired_targets`

**章节来源**
- [package_release.py:21-120](file://scripts/package_release.py#L21-L120)
- [verify_release_package.py:121-175](file://scripts/verify_release_package.py#L121-L175)

### unrecognized tool
**症状**：`tools list --json` 的工具集合与 packaged catalog 不同，或者 release gate 报 catalog differs from code-owned definitions。

**排查步骤**：

1. 重新执行 `python spec/build_catalog.py`，确认 spec/tool_catalog.json 与代码生成一致。
2. 检查 `python -m pytest tests` 是否通过了 contract-related 测试。
3. 使用 release gate 查看 catalog:public-surface 的 missing/extra 列表。
4. 检查 `tools list --json` 的 tool_count 是否等于 spec 的 tool_count。

**章节来源**
- [verify_release_package.py:311-340](file://scripts/verify_release_package.py#L311-L340)
- [release_gate.py:151-199](file://scripts/release_gate.py#L151-L199)

### fingerprint drift
**症状**：release_gate 报 catalog fingerprint differs from code-owned definitions。

**排查步骤**：

1. 明确是否有意做了 breaking change。
2. 如果 yes：更新 spec/tool_catalog.json，执行 build_catalog、validate_catalog、generate_tool_reference，并提交这些生成产物。
3. 如果 no：找出导致 fingerprint 变化的 tool 定义差异，通常是 tool name、operation count 或 interface 结构变化。
4. 在 product client 层面确认新 fingerprint 是否已被兼容策略接受。

**章节来源**
- [release_gate.py:151-199](file://scripts/release_gate.py#L151-L199)

### native loader failed
**症状**：verify 日志中出现 bundled native loader failed，或 bootstrap renderdoc runtime import 失败。

**排查步骤**：

1. 确认打包时 paired native runtime 已通过 `native_manifest_status`。
2. 检查 extracted runtime 目录中 executable、native library、binding module 路径是否与 host_layout 一致。
3. 确认没有继承外部 PYTHON、ANDROID_* 环境变量污染验证进程。
4. 对于 candidate，确认 `certified_targets` 要求的 Android targets 是否在 receipt 中配对。

**章节来源**
- [verify_release_package.py:241-288](file://scripts/verify_release_package.py#L241-L288)
- [package_release.py:61-79](file://scripts/package_release.py#L61-L79)

### 本地候选人包含正式 manifest
**症状**：候选目录出现 RELEASE_MANIFEST.json 或 candidate 被识别为 release identity。

**排查步骤**：

1. 不要手动放置 RELEASE_MANIFEST.json。
2. 确认 CANDIDATE_MANIFEST.json 和 SBOM.json 中的 kind 是 `local_validation_candidate`。
3. 确认 source_snapshot 有 base_revision、working_diff_sha256、shipped_source_sha256。
4. 重新运行 `package_release.py --candidate-dir`，让内部流程重写 metadata。

**章节来源**
- [package_release.py:215-240](file://scripts/package_release.py#L215-L240)
- [verify_release_package.py:155-175](file://scripts/verify_release_package.py#L155-L175)

## 结论
这个 Release 体系由四层防御组成：

1. **源码契约层**：catalog、tool reference、markdown health、test suite、identity check。
2. **Runtime Bundle 层**：runtime manifest、paired native、bundled Python、host tools。
3. **构建产物层**：RELEASE_MANIFEST、SBOM、LICENSE_INVENTORY、SHA256SUMS、release report。
4. **发布门禁层**：release_gate + verify_release_package + CI tag/version 检查。

维护者在本地应优先用 `release_gate.py` 做整体质量门，用 `package_release.py --candidate-dir` 验证候选产物，再用 `verify_release_package.py --candidate-dir` 或 `--zip` 确认最终完整性。正式发布应通过 tag 驱动 CI，以确保 tag、package version、artifact 三者不可混淆。