# 原生构建清单、LFS 二进制与平台布局

<cite>
**本文引用的文件**   
- [binaries/native_build.json](file://binaries/native_build.json)
- [.gitattributes](file://.gitattributes)
- [binaries/windows/x64/manifest.runtime.json](file://binaries/windows/x64/manifest.runtime.json)
- [rdc_tool/runtime_paths.py](file://rdc_tool/runtime_paths.py)
- [scripts/native_source_digest.py](file://scripts/native_source_digest.py)
- [scripts/package_runtime.py](file://scripts/package_runtime.py)
- [scripts/package_release.py](file://scripts/package_release.py)
- [scripts/release_gate.py](file://scripts/release_gate.py)
- [scripts/verify_release_package.py](file://scripts/verify_release_package.py)
- [docs/install.md](file://docs/install.md)
- [.github/workflows/ci.yml](file://.github/workflows/ci.yml)
- [rdc_tool/cli.py](file://rdc_tool/cli.py)
- [THIRD_PARTY_NOTICES.md](file://THIRD_PARTY_NOTICES.md)
</cite>

## 目录
1. [引言](#引言)
2. [项目结构](#项目结构)
3. [核心组件](#核心组件)
4. [架构总览](#架构总览)
5. [详细组件分析](#详细组件分析)
6. [依赖关系分析](#依赖关系分析)
7. [性能与体积特征](#性能与体积特征)
8. [故障排查指南](#故障排查指南)
9. [结论](#结论)
10. [附录：提交前检查清单](#附录提交前检查清单)

## 引言

本仓库包含一个自包含的图形帧抓取、回放与诊断工具包。它把 Python CLI、RenderDoc 原生运行时、Android 辅助 APK、Python 解释器及 ADB、SPIR-V 工具等捆绑在一起，并通过 `doctor --json` 和打包流程对齐源码提交、编译产物版本、ABI 与实际加载结果。

本文重点说明三件事：
- 如何理解并维护 `binaries/native_build.json` 这个原生构建清单；
- 如何通过 `.gitattributes` 管理 `.rdc`、原生 DLL/so、APK、Python stdlib 等大文件或二进制；
- 什么是当前正式支持的 Windows x64 平台布局，以及 Android helper 的位置约定与注意事项。

此外还要明确：当前可见的 native 目标只有 `windows-x64`、`android-arm32` 与 `android-arm64`；Linux 相关路径虽然存在布局常量，但不应被写成 GA 发行产物或 Windows 用户应获取的资源。Preview 仅针对 Windows，不能把 GPU 驱动能力或设备调试权限归为普通安装即可满足的条件。

**Section sources**
- [docs/install.md:1-88](file://docs/install.md#L1-L88)

## 项目结构

从发布与本地验收视角，最重要的根级条目是：

| 路径 | 作用 |
| --- | --- |
| `binaries/native_build.json` | 记录原生源码摘要、各 target 的工具链、输出、运行时文件及 APK 内库哈希 |
| `binaries/android/{arm32, arm64}/...` | RenderDocCmd 辅助 APK 及其 ABI 变体 |
| `binaries/windows/x64/...` | Windows x64 运行集：RenderDoc 动态库、绑定模块、捆绑 Python、ADB、SPIR-V Tools、DXC 资源 |
| `binaries/windows/x64/manifest.runtime.json` | 描述该运行集内所有文件的哈希、大小与来源工具 |
| `.gitattributes` | LFS 规则、Windows 行尾保护、第三方工具与 README |
| `scripts/package_runtime.py` | 在本机装配 `binaries/` 下的运行目录，并校验 receipt 与原生成清单一致 |
| `scripts/package_release.py` | 把 Python 源码与选中的 binaries 组成自包含 ZIP |
| `scripts/release_gate.py` | CI 源门禁：manifest、catalog、文档、bundle、paired native runtime |
| `scripts/verify_release_package.py` | 验证解压后的正式 ZIP，包括 SBOM、清单、sha256、native manifest 状态 |
| `docs/install.md` | 面向用户的安装、doctor、升级、PATH 与 release identity 说明 |
| `.github/workflows/ci.yml` | Windows 和 Linux 代码契约测试、doctor smoke，最终只上传已验证的 Windows x64 ZIP |

```mermaid
graph TB
    Source["Git 仓库<br/>源码与文档"] --> RuntimeBuild["运行目录装配脚本<br/>package_runtime.py"]
    Receipt["原生构建清单<br/>native_build.json"] --> RuntimeBuild
    RuntimeBuild --> Binaries["binaries/<host>/..."]
    Binaries --> ReleaseZip["ZIP 发布包<br/>RELEASE_MANIFEST.json"]
    RuntimeBuild --> RuntimeManifest["runtime manifest<br/>manifest.runtime.json"]
    Binaries --> Doctor["doctor --json<br/>CLI 健康检查"]
    Source --> Gate["CI 门禁<br/>release_gate.py"]
    ZipFile["压缩归档 SHA256SUMS"] --> Verify["发布者验证脚本<br/>verify_release_package.py"]
```

**Diagram sources**
- [scripts/package_runtime.py:1-100](file://scripts/package_runtime.py#L1-L100)
- [scripts/package_release.py:1-L80](file://scripts/package_release.py#L1-L80)
- [scripts/release_gate.py:1-L100](file://scripts/release_gate.py#L1-L100)
- [scripts/verify_release_package.py:1-L120](file://scripts/verify_release_package.py#L1-L120)
- [.github/workflows/ci.yml:1-L94](file://.github/workflows/ci.yml#L1-L94)
- [docs/install.md:1-L88](file://docs/install.md#L1-L88)

**Section sources**
- [.gitattributes:1-L20](file://.gitattributes#L1-L20)
- [rdc_tool/runtime_paths.py:12-L84](file://rdc_tool/runtime_paths.py#L12-L84)
- [binaries/native_build.json:1-L167](file://binaries/native_build.json#L1-L167)
- [.github/workflows/ci.yml:1-L94](file://.github/workflows/ci.yml#L1-L94)

## 核心组件

### 原生构建清单 `binaries/native_build.json`

这个 JSON 是 native 产物的“基线合同”。它有两条主线：

1. **源码端**：记录原生上游仓库地址、commit revision、base revision、upstream revision 以及通过 Git tree 计算出的 `tree_sha256`。
2. **构建端**：对每个 `target` 列出配置、toolchain、输入摘要、输出制品以及（在宿主运行时）运行时文件集合。

关键字段关系如下：

| 字段段 | 语义 |
| --- | --- |
| `source.repository` | RenderDoc 上游仓库地址 |
| `source.revision / base_revision / upstream_revision` | 用于追踪具体构建所使用的上游源码提交 |
| `source.tree_sha256` | 同一 Git 提交的稳定 tree 摘要，不随工作区行尾或未跟踪文件变化而改变 |
| `builds[*].target` | 目标标识，当前为 `windows-x64`、`android-arm32`、`android-arm64` |
| `builds[*].configuration` | Visual Studio、NDK、CMake 等组合的构建描述 |
| `builds[*].toolchain` | Python ABI、MSVC/NDK、SDK、证书指纹等可复现信息 |
| `builds[*].inputs_sha256` | 必须与 `source.tree_sha256` 一致 |
| `builds[*].outputs[*]` | 本机需要复制进包的产出，如 `native_library`、`binding_module`、`helper_apk` |
| `builds[*].runtime_files` | 宿主运行时所使用的一组运行时文件；Linux/macOS 可能为空或不完整 |
| APK 内 `libraries` | Android 层层捕获所需的 Vulkan 层、命令行进程等库及其 BuildID |

重要约束：
- `inputs_sha256` 应该等于同一个 `source.tree_sha256`，从而证明该构建确实来自同一份 frozen source。
- Android APCK 不仅记录自身 sha256，还记录包名、version_code、version_name、签名证书指纹、签名校验结果，以及内嵌共享库的相对路径、大小、sha256 与 ELF build_id。
- 该文件不是运行时动态扫描的结果，而是构建后写入、发布前冻结的记录。

它与 `doctor --json` 的关系是：**`native_build.json` 表示预期构建，`loaded_runtime` 表示实际加载的原生环境与绑定**。如果磁盘文件散列不同、绑定的 Python 不同、或 DLL 没有被实际加载，doctor 应能报告 `unavailable`、`invalid`、`partial` 或 `mismatch`。

**Section sources**
- [binaries/native_build.json:1-L167](file://binaries/native_build.json#L1-L167)
- [scripts/native_source_digest.py:1-L70](file://scripts/native_source_digest.py#L1-L70)
- [rdc_tool/cli.py:430-L470](file://rdc_tool/cli.py#L430-L470)

### LFS 与二进制生命周期

`.gitattributes` 把以下类型标记为 Git LFS：
- `*.so`
- `*.dll`
- `*.dylib`
- `*.apk`
- `*.exe`
- `*.pyd`

这些后缀通常来自渲染后端、绑定模块、宿主工具、Android APK 以及 Python extension modules。对于它们，Git diff/merge 会保留 LFS pointer，而不是把二进制放进普通 blob。

不过有几个特殊例外：

| 路径范围 | LFS/文本策略 | 原因 |
| --- | --- | --- |
| `binaries/windows/x64/python/**` | `-text`，禁止换行转换 | Python 分发物由打包脚本生成并被 manifest.sha256 校验 |
| `binaries/windows/x64/python/**/*.pyd` | 关闭 filter/diff/merge | CPython 扩展模块以普通 blob 存储，仅阻止换行重写 |
| `binaries/windows/x64/python/**/*.exe` | 同上 | CPython 可执行同样保持字节稳定 |
| `binaries/windows/x64/pymodules/**` | `-text` | Python 绑定的二进制扩展应保持行尾不变 |
| `binaries/windows/x64/renderdoc.json` | text + cr-at-eol 白名单 | Windows 渲染清单需按固定回车格式维护 |
| `binaries/windows/x64/adb/**` | `-text` | ADB 分发物不可换行改写 |
| `binaries/windows/x64/spirv-tools/**` | `-text` | SPIR-V 工具的二进制与许可证也应保持字节稳定 |

另外，发布打包时 `.rdc` 作为 fixture 后缀会被排除（见 `EXCLUDE_FILE_SUFFIXES`），且正式发布 zip 不得暴露 `.rdc` 文件。因此不要把捕获文件或测试 fixture 误当成发布产物。

普通开发者 push 前的注意事项：

- 不要直接修改 `.gitattributes`，除非新增的二进制确实符合上述分类。
- 不要手动编辑 LFS pointer；如果指针错乱，优先用 `git lfs pull` 恢复。
- 不要提交 `dist/`、`intermediate/`、`.venv/`、`.mypy_cache/` 等忽略目录。
- 新增 platform 时，要同时考虑 `.gitattributes`、`HOST_LAYOUTS`、`manifest.runtime.json`、CI、install 文档与 release script。

**Section sources**
- [.gitattributes:1-L20](file://.gitattributes#L1-L20)
- [scripts/package_release.py:55-L76](file://scripts/package_release.py#L55-L76)
- [scripts/verify_release_package.py:122-L156](file://scripts/verify_release_package.py#L122-L156)

### 平台布局定义

`rdc_tool/runtime_paths.py` 集中声明宿主运行时位置。当前代码中至少定义了两个 layout：

| host_target | runtime_dir | native_library | binding_module | launcher | 主机工具 |
| --- | --- | --- | --- | --- | --- |
| `windows-x64` | `binaries/windows/x64` | `renderdoc.dll` | `pymodules/renderdoc.pyd` | `bin/rdc-tool.cmd` | `adb`、`spirv_as`、`spirv_dis`、`dxc`、`dxcompiler` |
| `linux-x64` | `binaries/linux/x64` | `lib/librenderdoc.so` | `pymodules/renderdoc.so` | `bin/rdc-tool` | `adb`、`spirv_as`、`spirv_dis` |

Windows x64 的主要角色：

| 路径 | 职责 |
| --- | --- |
| `binaries/windows/x64/renderdoc.dll` | RenderDoc 注入层与运行时核心 |
| `binaries/windows/x64/pymodules/renderdoc.pyd` | Python 绑定模块 |
| `binaries/windows/x64/python/python.exe` | 自包含解释器入口 |
| `binaries/windows/x64/python/Lib` | Python stdlib |
| `binaries/windows/x64/python/DLLs` | 标准扩展模块 |
| `binaries/windows/x64/python/Lib/site-packages` | 通过 hash-locked pip 安装的第三方 wheel |
| `binaries/windows/x64/adb` | ADB 36.0.2、USB 驱动 API 及声明属性 |
| `binaries/windows/x64/spirv-tools` | spirv-as / spirv-dis 与许可证 |
| `binaries/windows/x64/dxc` | DXC 编译器与 DirectX Shader Compiler 许可证 |
| `binaries/windows/x64/d3dcompiler_47.dll` | D3D compiler 支持文件 |
| `binaries/windows/x64/dbghelp.dll` | 符号与调试辅助 |
| `binaries/windows/x64/symsrv.dll` | 符号服务器帮助程序 |
| `binaries/windows/x64/manifest.runtime.json` | 运行目录内所有有归属文件的清单 |

需要注意：Android 并不由 `binaries/windows/x64` 加载。Android Helper APK 独立位于 `binaries/android/arm32` 与 `binaries/android/arm64`，由 RDC-Tool 通过 adb 推送至设备并运行 RenderDocCmd。

```mermaid
flowchart TD
    Start["安装目录根"] --> BinRoot["binaries/windows/x64"]
    BinRoot --> Native["renderdoc.dll"]
    BinRoot --> Binding["pymodules/renderdoc.pyd"]
    BinRoot --> Py["python/python.exe"]
    Py --> Lib["python/Lib"]
    Py --> DLLs["python/DLLs"]
    BinRoot --> ToolsADB["adb/*"]
    BinRoot --> ToolsSPIRV["spirv-tools/*"]
    BinRoot --> ToolsDXC["dxc/*"]
    BinRoot --> Manifest["manifest.runtime.json"]
```

**Diagram sources**
- [rdc_tool/runtime_paths.py:20-L58](file://rdc_tool/runtime_paths.py#L20-L58)

**Section sources**
- [rdc_tool/runtime_paths.py:12-L116](file://rdc_tool/runtime_paths.py#L12-L116)

## 架构总览

从“提交 → 构建 → 安装 → 运行”的全链路看：

```mermaid
sequenceDiagram
    participant Dev as "开发者"
    participant Git as "Git 与 LFS"
    participant Build as "package_runtime.py"
    participant Pack as "package_release.py"
    participant Gate as "release_gate.py"
    participant Doc as "doctor --json"
    participant Runtime as "运行时加载"

    Dev->>Git: 提交源码与原生receipt
    Git-->>Dev: .gitattributes + LFS pointer
    Dev->>Git: git lfs pull
    Git-->>Dev: 大型二进制内容
    Dev->>Build: 组装本机 binaries/ 运行目录
    Build->>Build: 校验native_build.json与inputs_sha256
    Build-->>Pack: 本机binary目录+配对的APK
    Pack->>Gate: 生成ZIP与发布清单
    Gate->>Pack: 校验manifest.runtime.json与bundled tools
    Pack-->>Doc: 安装包可用
    Doc->>Runtime: 探测native_library/binding_module/Python
    Runtime-->>Doc: loaded_runtime状态
```

**Diagram sources**
- [scripts/package_runtime.py:60-L220](file://scripts/package_runtime.py#L60-L220)
- [scripts/package_release.py:80-L220](file://scripts/package_release.py#L80-L220)
- [scripts/release_gate.py:110-L200](file://scripts/release_gate.py#L110-L200)
- [rdc_tool/cli.py:430-L509](file://rdc_tool/cli.py#L430-L509)

**Section sources**
- [.github/workflows/ci.yml:21-L94](file://.github/workflows/ci.yml#L21-L94)
- [docs/install.md:56-L88](file://docs/install.md#L56-L88)

## 详细组件分析

### 原生源码摘要与 receipt 一致性

`scripts/native_source_digest.py` 通过 Git 遍历提交树、对每个 blob 的 sha256 进行排序合并，生成稳定的 `tree_sha256`。这意味着：

- 工作区脏数据不会改变 digest；
- 未提交的工作变更不会被当作同源证据；
- subproject commit 也会参与稳定 tree 计算；
- 它应该成为 `native_build.json` 中 `source.tree_sha256` 的唯一可信来源。

`scripts/package_runtime.py` 在执行本机运行时装配时要求：
- receipt 的 `source` 字段必须恰好包含预期的五个字段；
- receipt 的目标必须唯一且属于已知 native target；
- 本机目标必须出现在 receipt 中；
- `inputs_sha256` 必须与 receipt 内统一的 tree 摘要一致；
- `runtime_files` 中的每个文件必须真实存在且大小、sha256 与 receipt 相同；
- APK 输入的数量、ABI 必须与 receipt 内 paired Android targets 严格匹配。

```mermaid
flowchart TD
    A["接收receipt"] --> B["校验source字段"]
    B --> C["校验targets是否唯一且在已知集合内"]
    C --> D{"是否为当前主机target？"}
    D -- 否 --> E["拒绝"]
    D -- 是 --> F["读取本机native源码runtime_files"]
    F --> G["逐文件比较size和sha256"]
    G --> H["校验APK个数与ABI与receipt配对一致"]
    H --> I["复制本机native输出到staged root"]
    I --> J["生成packaged receipt并写回构建目录"]
```

**Diagram sources**
- [scripts/native_source_digest.py:20-L66](file://scripts/native_source_digest.py#L20-L66)
- [scripts/package_runtime.py:72-L180](file://scripts/package_runtime.py#L72-L180)

**Section sources**
- [scripts/native_source_digest.py:1-L70](file://scripts/native_source_digest.py#L1-L70)
- [scripts/package_runtime.py:60-L196](file://scripts/package_runtime.py#L60-L196)

### 运行时 manifest `manifest.runtime.json`

`binaries/windows/x64/manifest.runtime.json` 不是 native_build 的副本，而是运行时目录的“字节清单”。它由 Python 运行时的包装过程生成，并包含：

- Python stdlib 与 extension modules；
- `pymodules/renderdoc.pyd`；
- ADB 及相关 dll；
- D3DCompiler、dbghelp；
- dxcompilers 与 DXC 工具；
- SPIR-V Tools 可执行文件与许可证；
- bundled_tools 元数据，包含版本号、来源 URL、sha256 和 license_path。

发布流程中，`release_gate.py` 会：
- 查找 `binaries/windows/x64/manifest.runtime.json`；
- 解析 files 数组；
- 逐个比对 `rel`、`size`、`sha256`；
- 拒绝 build-only 后缀；
- 报告缺少文件或哈希不一致。

这保证了即使开发者在 Windows 上替换某个 dll 而不更新 manifest，发布门禁仍可失败。

**Section sources**
- [binaries/windows/x64/manifest.runtime.json:1-L100](file://binaries/windows/x64/manifest.runtime.json#L1-L100)
- [scripts/release_gate.py:150-L190](file://scripts/release_gate.py#L150-L190)

### doctor 与 loaded_runtime 的一致性

`rdc_tool/cli.py` 在 doctor 流程中会收集：

- 当前 Python；
- 本机 binary 根目录；
- pymodules 目录；
- `loaded_runtime_identity(binaries_root(), pymodules_dir())`；
- Android APK 可用性；
- `android_apk_failures`；
- `native_manifest_status(root)`。

关键点：
- `loaded_runtime.status` 可以是 `verified`、`unavailable`、`not_loaded`、`partial` 或 `mismatch`；
- DLL 与绑定均未加载时为 `not_loaded`；
- 只有 DLL 加载而绑定未加载时为 `partial`；
- 观察到的 DLL/binding 路径与预期不同则为 `mismatch`；
- `renderdoc.loaded_runtime` 与 worker 实际运行环境各自记录 observed path 和 disk checksum，但不承诺内存镜像与源码等价。

因此，当 developer 遇到 native library 找不到或 ABI 不匹配时，应先查看 doctor 的 `renderdoc.native_build` 和 `renderdoc.loaded_runtime`，而不是只看 zip 是否存在。

**Section sources**
- [rdc_tool/cli.py:400-L509](file://rdc_tool/cli.py#L400-L509)
- [docs/install.md:56-L88](file://docs/install.md#L56-L88)

### 发布流程与已知发布现状

CI 目前只在 Windows 上运行：
- contract 检查；
- catalog 构建检查；
- pytest；
- markdown health；
- identity check；
- doctor 无 capture smoke；
- 最后用 `package_release.py` 生成 zip 并上传 verified artifact。

`verify_release_package.py` 会校验：
- RELEASE_MANIFEST/SBOM；
- entrypoints；
- pyproject/tool version；
- CHANGELOG；
- 清单中的 sha256 与 size；
- CANDIDATE_MANIFEST 的 candidate source snapshot；
- native manifest status；
- ZIP SHA256SUMS。

根据当前证据，Windows x64 是当前主要的正式版打包目标；Linux 布局常量存在，但没有看到 Linux runner 上的完整发布流水线。因此，文档只能说 Linux/macOS 的发行物现状是“尚未像 Windows 一样公开验证发布”，而不能宣称它们是官方发布的 GA 平台。

**Section sources**
- [.github/workflows/ci.yml:1-L94](file://.github/workflows/ci.yml#L1-L94)
- [scripts/verify_release_package.py:120-L240](file://scripts/verify_release_package.py#L120-L240)
- [rdc_tool/runtime_paths.py:48-L84](file://rdc_tool/runtime_paths.py#L48-L84)

### Preview、驱动与 GPU 能力限制

文档与安装说明强调：
- Preview 功能仅适用于 Windows；
- USB/GPU 驱动及设备调试授权是系统与设备前置条件；
- 工具存在不代表驱动、显卡或 GPU 能力就绪；
- 未开启设备时，模拟器不应冒充安装损坏；
- 软件驱动缺少的能力应以 capability 类错误出现，而非模糊的崩溃。

这是区分“部署成功”和“硬件能力具备”的关键点。

**Section sources**
- [docs/install.md:73-L88](file://docs/install.md#L73-L88)

## 依赖关系分析

### 组件耦合图

```mermaid
graph LR
    NativeBuild["native_build.json"] --> PackageRuntime["package_runtime.py"]
    PackageRuntime --> RuntimeManifest["manifest.runtime.json"]
    RuntimeManifest --> ReleaseGate["release_gate.py"]
    PackageRuntime --> ReleasePackage["package_release.py"]
    ReleasePackage --> VerifyRelease["verify_release_package.py"]
    CLI["cli.py doctor"] --> RuntimePaths["runtime_paths.py"]
    CLI --> RuntimeIdentity["runtime_identity.py"]
    Paths["runtime_paths.py"] --> Layout["HOST_LAYOUTS"]
```

**Diagram sources**
- [binaries/native_build.json:1-L167](file://binaries/native_build.json#L1-L167)
- [scripts/package_runtime.py:60-L220](file://scripts/package_runtime.py#L60-L220)
- [binaries/windows/x64/manifest.runtime.json:1-L60](file://binaries/windows/x64/manifest.runtime.json#L1-L60)
- [scripts/release_gate.py:140-L220](file://scripts/release_gate.py#L140-L220)
- [scripts/package_release.py:80-L180](file://scripts/package_release.py#L80-L180)
- [scripts/verify_release_package.py:100-L240](file://scripts/verify_release_package.py#L100-L240)
- [rdc_tool/cli.py:430-L509](file://rdc_tool/cli.py#L430-L509)
- [rdc_tool/runtime_paths.py:20-L84](file://rdc_tool/runtime_paths.py#L20-L84)

**Section sources**
- [scripts/package_runtime.py:1-L120](file://scripts/package_runtime.py#L1-L120)
- [scripts/package_release.py:1-L120](file://scripts/package_release.py#L1-L120)
- [scripts/release_gate.py:1-L120](file://scripts/release_gate.py#L1-L120)
- [scripts/verify_release_package.py:1-L120](file://scripts/verify_release_package.py#L1-L120)

## 性能与体积特征

从 manifest 行数和大二进制条目可知，Windows x64 运行集非常庞大，包含数千个 Python stdlib、extension module 和工具文件；APK 本身也达到数十 MB 级别，其中 Vulkan 层更是上百 MB 规模。因此：

- 不要通过 `git diff` 比较大型二进制或完整 Python stdlib；
- 优先比较 `native_build.json` 的 `tree_sha256`、`inputs_sha256`、产物 sha256、APK sha256 与 apk 内库的 sha256；
- 发布前校验 ZIP 中所有文件的 sha256 与 SIZE，避免增量复制引入静默漂移；
- LFS 拉取会影响首次 clone 或大文件缺失体验，但 CI 已通过 `lfs: true` 启用；
- 本机开发时如果只关心某个 Windows x64 功能，可以先跳过 Android device smoke，但仍要确保 binary layout 正确。

[本节为通用指导，不涉及特定代码片段]

## 故障排查指南

### 1. native library 找不到

症状：
- doctor 报告 DLL/binding unavailable；
- Python 导入绑定失败；
- `UnsupportedHost` 或运行期无法定位 `binaries/windows/x64`。

排查步骤：
1. 确认 ZIP 中包含 `binaries/windows/x64`，而不是只复制了源码。
2. 确认 `renderdoc.dll` 和 `pymodules/renderdoc.pyd` 都存在。
3. 检查 `runtime_paths` 判断的 host target 与安装目录是否一致。
4. 不要依赖系统 RenderDoc；安装文档明确说明 pip 安装的 RenderDoc 不能代替自包含二进制。
5. 如果是在候选目录验证，请确保 intermediate 下生成的 runtime 包含完整的 paired native set。

**Section sources**
- [rdc_tool/runtime_paths.py:20-L116](file://rdc_tool/runtime_paths.py#L20-L116)
- [docs/install.md:65-L88](file://docs/install.md#L65-L88)
- [scripts/package_runtime.py:150-L220](file://scripts/package_runtime.py#L150-L220)

### 2. ABI 不匹配或 mismatch

症状：
- `loaded_runtime.status` 为 `partial` 或 `mismatch`；
- Python 绑定与 DLL 路径不同；
- 多个 rdc-tool 安装互相污染 PATH。

原因：
- PATH 中存在其他版本的 Python 或绑定；
- 升级后旧安装残留；
- 安装目录中的 Python 和 binaries 不是同一批构建；
- 显式设置的 `RDC_TOOL_ANDROID_ADB_PATH` 或 SPIRV_TOOLS 路径无效。

排查建议：
- 先用 `install.cmd -Action doctor` 检测安装布局；
- 确认 `./install.cmd -Action doctor` 输出与 `rdc-tool --json doctor` 一致；
- 清理 PATH 中旧的安装目录；
- 确保 `bin/rdc-tool.cmd` 使用的 Python 与该安装 `binaries/windows/x64/python/python.exe` 是同一组。

**Section sources**
- [rdc_tool/cli.py:407-L463](file://rdc_tool/cli.py#L407-L463)
- [docs/install.md:37-L88](file://docs/install.md#L37-L88)

### 3. LFS pointer mismatch

症状：
- `git checkout` 后 binaries 缺失；
- `git diff` 显示大量 LFS pointer 变化；
- CI 因缺少 `.so/.dll/.apk/.pyd/.exe` 失败。

处理建议：
- 确保 `.gitattributes` 未被覆盖；
- 重新执行 `git lfs pull`；
- 不要手写 LFS pointer；
- 不要提交非受管的大二进制；
- 如果本地没有完整 LFS，优先在 CI 或 GitHub Actions 中验证。

**Section sources**
- [.gitattributes:1-L20](file://.gitattributes#L1-L20)
- [.github/workflows/ci.yml:9-L28](file://.github/workflows/ci.yml#L9-L28)

### 4. 原生构建与 receipts 不一致

症状：
- 运行 `package_runtime.py` 时报“native input changed after receipt”“helper APK inputs ... must match the receipt's Android builds”等；
- verify_release_package 报 native runtime not verified。

原因：
- 修改了 `binaries/native_build.json` 但没有同步对应 APK/sha256；
- 替换了本机 native 目录但未重新 run package_runtime；
- receipt 的 `inputs_sha256` 与实际 native 源码 tree 不一致；
- APK 数字证书发生变化，导致 `signer_certificate_sha256` 与新构建不匹配。

解决路径：
- 重新生成 receipt：先确定原生源码 revision，再用 `native_source_digest.py` 获得 stable tree digest；
- 确保 APK 的 package_name/version_code/signature/libraries sha256 与构建一致；
- 用 `scripts/package_release.py --candidate-dir ...` 做本地验证；
- 再次运行 CI identity gate。

**Section sources**
- [scripts/native_source_digest.py:36-L70](file://scripts/native_source_digest.py#L36-L70)
- [scripts/package_runtime.py:90-L196](file://scripts/package_runtime.py#L90-L196)
- [scripts/verify_release_package.py:200-L260](file://scripts/verify_release_package.py#L200-L260)

### 5. 第三方许可证缺失

症状：
- 发布或验证脚本报 third-party provenance missing、license_path 不在 `host_tool_files`、或 LICENSE_INVENTORY 不完整。

背景：
- 每个 bundled tool 的 provenance 必须包含 version、source_url、source_sha256、license 和 license_path；
- `package_runtime.py` 会把 license_path 转为包内路径并纳入 runtime_manifest；
- `package_release.py` 会从 site_packages METADATA 和 bundled_tools 汇总 SBOM；
- THIRD_PARTY_NOTICES 作为仓库级第三方通知补充项，应与打包清单共同维护。

**Section sources**
- [scripts/package_runtime.py:260-L340](file://scripts/package_runtime.py#L260-L340)
- [scripts/package_release.py:170-L240](file://scripts/package_release.py#L170-L240)
- [THIRD_PARTY_NOTICES.md:1-L200](file://THIRD_PARTY_NOTICES.md#L1-L200)

### 6. 本地没有完整 CI 环境时如何验证 native paths

推荐的最小本地流程：

1. 克隆仓库并 `git lfs pull`。
2. 用本机 Python 3.14 安装 dev 依赖。
3. 如果已有本机原生目录，运行 `scripts/package_release.py` 生成发布候选包。
4. 提取 ZIP 后使用脚本根路径下的 install/cmd 或 public command `rdc-tool --json doctor` 检查。
5. 如需隔离验证，可使用 `scripts/package_runtime.py --output-root intermediate/<task>/runtime`，再用 `package_release.py --candidate-dir intermediate/<task>/candidate`。
6. 若测试允许，运行 `tests/test_fixture_integration.py --fixture-integration --fixture-root ...`，但注意这需要有效的设备或回放能力；软件驱动能力不足时应表现为 capability error。

**Section sources**
- [docs/install.md:76-L88](file://docs/install.md#L76-L88)
- [scripts/verify_release_package.py:160-L220](file://scripts/verify_release_package.py#L160-L220)
- [.github/workflows/ci.yml:29-L94](file://.github/workflows/ci.yml#L29-L94)

## 结论

`binaries/native_build.json` 是整个 native 构建的可复现锚点：它连接上游源码提交、构建产物 ABI、运行时目录与 Android helper APK。`.gitattributes` 则把二进制与大分发物交给 Git LFS 管理，防止普通 diff 污染提交历史，同时保留少数 Python runtime 文件为 blob 以便精确字节级校验。

对于日常贡献者，最重要的原则是：
- 不直接 diff 大型二进制；比较 digest、manifest 与 identifier。
- 不假设 `binaries/` 存在就代表驱动就绪。
- 不把 Preview、Linux/macOS 布局等同于当前正式 GA 发布目标。
- 新增平台时必须同步更新 manifest、release script、CI、install 文档与第三方通知。
- 本地验证优先使用 installed doctor 和 `doctor --json`，并结合 candidate 目录完成端到端 sanity check。

**Section sources**
- [binaries/native_build.json:1-L167](file://binaries/native_build.json#L1-L167)
- [.gitattributes:1-L20](file://.gitattributes#L1-L20)
- [docs/install.md:1-L88](file://docs/install.md#L1-L88)
- [scripts/package_runtime.py:1-L220](file://scripts/package_runtime.py#L1-L220)
- [scripts/package_release.py:1-L220](file://scripts/package_release.py#L1-L220)
- [scripts/release_gate.py:1-L220](file://scripts/release_gate.py#L1-L220)
- [scripts/verify_release_package.py:1-L260](file://scripts/verify_release_package.py#L1-L260)
- [.github/workflows/ci.yml:1-L94](file://.github/workflows/ci.yml#L1-L94)
- [rdc_tool/runtime_paths.py:1-L178](file://rdc_tool/runtime_paths.py#L1-L178)
- [rdc_tool/cli.py:400-L509](file://rdc_tool/cli.py#L400-L509)

## 附录：提交前检查清单

- [ ] `native_build.json` 的 `source.tree_sha256` 与 `builds[*].inputs_sha256` 一致。
- [ ] `builds[*].outputs` 的 role、path、sha256 与本机 artifacts 一致。
- [ ] Android APK 的 package_name、version_code、signer certificate、apk_sha256、library sha256 与签名一致。
- [ ] Windows x64 `manifest.runtime.json` 中所有 file rel 与 sha256 存在并可校验。
- [ ] `.gitattributes` 已包含新二进制后缀，且没有意外切换 `.pyd`、`.exe`、stdlib 的策略。
- [ ] 未提交 `.rdc` 夹具、`dist/`、`intermediate/`、`.venv/`。
- [ ] `docs/install.md` 没有暗示 Linux/macOS 为正式 GA 发布目标。
- [ ] preview 相关描述没有夸大驱动能力。
- [ ] 第三方工具的 license、license_path 与 bundled_tools 齐全。
- [ ] 本地使用 `install.cmd -Action doctor` 或 `rdc-tool --json doctor` 确认加载状态。

[本节为维护实践总结，不直接分析具体代码段]