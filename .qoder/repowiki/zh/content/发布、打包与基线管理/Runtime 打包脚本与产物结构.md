# Runtime 打包脚本与产物结构

<cite>
**本文引用的文件**
- [scripts/package_runtime.py](file://scripts/package_runtime.py)
- [binaries/native_build.json](file://binaries/native_build.json)
- [binaries/windows/x64/manifest.runtime.json](file://binaries/windows/x64/manifest.runtime.json)
- [scripts/distribution_metadata.py](file://scripts/distribution_metadata.py)
- [rdc_tool/runtime_paths.py](file://rdc_tool/runtime_paths.py)
- [rdc_tool/python_runtime.py](file://rdc_tool/python_runtime.py)
- [rdc_tool/runtime_identity.py](file://rdc_tool/runtime_identity.py)
- [scripts/release_runtime.py](file://scripts/release_runtime.py)
</cite>

## 目录
1. [简介](#简介)
2. [项目结构与定位](#项目结构与定位)
3. [脚本总览：输入、处理管线与输出](#脚本总览输入处理管线与输出)
4. [Windows x64 运行时布局](#windows-x64-运行时布局)
5. [详细构建步骤分析](#详细构建步骤分析)
6. [运行时发现与验证契约](#运行时发现与验证契约)
7. [错误处理行为](#错误处理行为)
8. [实际命令行示例与常见问题](#实际命令行示例与常见问题)
9. [性能与体积特征](#性能与体积特征)
10. [结论与排障建议](#结论与排障建议)

## 简介

`scripts/package_runtime.py` 是 RDC-Tool 的**目标平台运行时打包脚本**。它不负责源码编译，而是基于已产出的 native 构建清单、Python 解释器归档、宿主工具目录和可选 DXC 归档，组装一个可被 rdc-tool 运行时发现的单平台 runtime 目录，并写入 `manifest.runtime.json`。

其核心设计原则是：

- **分所有权装配**：native 二进制、捆绑 Python 解释器和第三方宿主工具分别由不同输入管理。
- **不可变替换**：每个部分替换时只覆盖对应目录；整体先暂存、校验，再原子发布。
- **双向校验**：既通过 SHA-256 校验 native 文件和依赖 wheel，也检查打包后的 runtime 不再多出未登记文件。
- **可重建元数据**：manifest 记录所有受管文件的相对路径、大小与摘要，供运行时或发布者进一步使用。

本文件严格依据 `package_runtime.py` 的实现逻辑及仓库中已有的 binaries metadata 编写，不臆造未在代码中出现的 manifest 字段。

## 项目结构与定位

```mermaid
graph TB
    Script["打包脚本<br/>scripts/package_runtime.py"]
    Manifest["宿主工具清单<br/>binaries/native_build.json"]
    WindowsManifest["Windows x64 manifest.runtime.json<br/>binaries/windows/x64/manifest.runtime.json"]
    Paths["平台布局<br/>rdc_tool/runtime_paths.py"]
    Identity["运行时身份校验<br/>rdc_tool/runtime_identity.py"]
    PythonRuntime["已捆绑 Python 契约<br/>rdc_tool/python_runtime.py"]
    DistMeta["发行包元数据生成<br/>scripts/distribution_metadata.py"]
    ReleaseState["隔离验证状态<br/>scripts/release_runtime.py"]

    Script --> Paths
    Script --> Identity
    Script --> DistMeta
    Script --> WindowsManifest
    Script --> Manifest
    Script --> Paths
    Paths --> WindowsManifest
    Identity --> Manifest
    PythonRuntime --> WindowsManifest
    ReleaseState --> Paths
```

**图表来源**
- [scripts/package_runtime.py:12-58](file://scripts/package_runtime.py#L12-L58)
- [rdc_tool/runtime_paths.py:19-67](file://rdc_tool/runtime_paths.py#L19-L67)
- [rdc_tool/runtime_identity.py:17-28](file://rdc_tool/runtime_identity.py#L17-L28)
- [scripts/distribution_metadata.py:5-45](file://scripts/distribution_metadata.py#L5-L45)
- [scripts/release_runtime.py:34-77](file://scripts/release_runtime.py#L34-L77)

该脚本位于 `scripts/`，而不是普通运行时模块；运行时入口位于 `cli/` 和 `rdc_tool/cli.py`，因此它更像是 CI 和构建者使用的内部工具。当前仓库同时存在 Windows 已打包示例，以及 Linux 平台在 layout 中的描述，但未必存在对应现成构建物。

**章节来源**
- [scripts/package_runtime.py:12-58](file://scripts/package_runtime.py#L12-L58)
- [rdc_tool/runtime_paths.py:1-22](file://rdc_tool/runtime_paths.py#L1-L22)
- [rdc_tool/runtime_identity.py:1-18](file://rdc_tool/runtime_identity.py#L1-L18)

## 脚本总览：输入、处理管线与输出

### 主要命令行参数

| 参数 | 含义 | 是否必填 | 默认值或约束 |
|---|---|---:|---|
| `--host` | 要打包的目标 host，如 `windows-x64`、`linux-x64` | 否 | 当前主机目标 |
| `--source` | native 构建输出根目录（含 `binaries/<platform>/...`） | 条件必填 | 空字符串表示不替换 native 集 |
| `--build-receipt` | 构建清单路径，通常为 `binaries/native_build.json` | 同 `--source` 必填 | 空字符串 |
| `--arm32-apk` | 与 Android arm32 helper APK 配对 | 视 receipt 而定 | 空字符串 |
| `--arm64-apk` | 与 Android arm64 helper APK 配对 | 视 receipt 而定 | 空字符串 |
| `--python-archive` | 受 pinned 解释器归档的绝对或仓库相对路径 | 条件必填 | 空字符串表示沿用已有捆绑 Python |
| `--host-tools` | 包含 `bundled_tools.json` 的宿主工具目录 | 条件必填 | 空字符串表示沿用已有宿主工具 |
| `--dxc-archive` | DXC zip 归档路径 | 仅 Windows 可选 | 不提供则按固定 URL 下载 |
| `--output-root` | 新 runtime 输出根目录；不直接覆盖现有 `binaries` | 可选 | 空字符串表示直接写回 `tools_root()/binaries` |

关键判断发生在 main 流程：**若提供 `--source`，则必须提供 `--build-receipt`；反之亦然。若提供任一 Android APK，则必须同时提供 `--source`。**

**章节来源**
- [scripts/package_runtime.py:341-376](file://scripts/package_runtime.py#L341-L376)

### 处理管线

```mermaid
flowchart TD
    Start(["解析参数"]) --> HostCheck{"--host 是否为当前主机"}
    HostCheck -->|"否"| ExitHost["退出码 1，提示应分别在各主机打包"]
    HostCheck -->|"是"| NativeArg["校验 native 与 APK 参数"]
    NativeArg --> ResolveRoot["确定 tools_root 与 binaries 位置"]
    ResolveRoot --> OutputChoice{"是否指定 --output-root"}
    OutputChoice -->|"是"| StageIntermediate["创建中间 staging 目录"]
    OutputChoice -->|"否"| StageDirect["以 binaries 为目标目录创建 staging"]
    StageIntermediate --> Bundle
    StageDirect --> Bundle
    Bundle["组装运行时"]
```

**图表来源**
- [scripts/package_runtime.py:334-419](file://scripts/package_runtime.py#L334-L419)

### 主要输出

| 位置 | 内容 | 说明 |
|---|---|---|
| `binaries/<platform>/manifest.runtime.json` | 受管文件清单 | 包含 file_count、files，可能包含 bundled_python 和 bundled_tools |
| `binaries/native_build.json` | 配对 native receipt | 仅在重新安装 native 集时重写 |
| `binaries/android/<abi>/<apk>` | Android helper APK | 由 receipt 决定需要哪几个 ABI |
| 临时 staging 目录 | `.runtime-stage-*` 目录树 | 成功发布后通常删除，失败时可按保留策略清理 |
| `intermediate/...` | 运行时验证和测试用的中间空间 | 由 `RDC_TOOL_INTERMEDIATE_ROOT` 或 `runtime_paths.py` 控制 |
| `binaries/<platform>/python/*.dist-info` | rdc-tool 发行包元数据 | 由 `distribution_metadata.py` 生成 |

`manifest.runtime.json` **不是**运行时加载时的原生层描述文件；原生 Vulkan layer 的配置仍然来自内置的 `renderdoc.json`。打包脚本本身并不写入 `renderdoc.json`。

**章节来源**
- [scripts/package_runtime.py:321-340](file://scripts/package_runtime.py#L321-L340)
- [scripts/package_runtime.py:341-419](file://scripts/package_runtime.py#L341-L419)
- [scripts/distribution_metadata.py:5-45](file://scripts/distribution_metadata.py#L5-L45)
- [binaries/windows/x64/renderdoc.json](file://binaries/windows/x64/renderdoc.json)

## Windows x64 运行时布局

`rdc_tool/runtime_paths.py` 定义了 Windows x64 的关键布局：

| 角色 | 相对于 runtime_dir 的路径 | 含义 |
|---|---|---|
| `runtime_dir` | `binaries/windows/x64` | 完整 runtime 根 |
| native_library | `renderdoc.dll` | 原生层动态库 |
| binding_module | `pymodules/renderdoc.pyd` | Python 绑定模块 |
| executable | `python/python.exe` | 解释器可执行 |
| stdlib | `python/Lib` | 标准库目录 |
| site_packages | `python/Lib/site-packages` | 依赖安装目录 |
| extension_modules | `python/DLLs` | CPython 扩展模块目录 |
| adb | `adb/adb.exe` | 安卓调试桥 |
| spirv_as | `spirv-tools/spirv-as.exe` | SPIR-V 汇编工具 |
| spirv_dis | `spirv-tools/spirv-dis.exe` | SPIR-V 反汇编工具 |
| dxc | `dxc/dxc.exe` | DirectX Shader Compiler |
| dxcompiler | `dxc/dxcompiler.dll` | DXC 编译器 DLL |

```mermaid
graph LR
    Runtime["binaries/windows/x64"]
    Native["renderdoc.dll<br/>pymodules/renderdoc.pyd"]
    PythonDir["python/"]
    PythonExe["python.exe"]
    Stdlib["python/Lib"]
    Site["python/Lib/site-packages"]
    Dlls["python/DLLs"]
    Adb["adb/"]
    Spirv["spirv-tools/"]
    Dxc["dxc/"]
    Manifest["manifest.runtime.json"]

    Runtime --> Native
    Runtime --> PythonDir
    Runtime --> Adb
    Runtime --> Spirv
    Runtime --> Dxc
    Runtime --> Manifest
    PythonDir --> PythonExe
    PythonDir --> Stdlib
    PythonDir --> Site
    PythonDir --> Dlls
```

**图表来源**
- [rdc_tool/runtime_paths.py:29-52](file://rdc_tool/runtime_paths.py#L29-L52)
- [binaries/windows/x64/manifest.runtime.json:1-15](file://binaries/windows/x64/manifest.runtime.json#L1-L15)

从仓库已有的 `manifest.runtime.json` 头部可见，该产物是一个扁平的文件清单，包含：

- `file_count`：统计受管文件总数。
- `files`：数组项含 `path`、`size`、`sha256`。

此外，如果本次打包包含了 Python 或宿主工具，还会追加顶层字段：

- `bundled_python`
- `bundled_tools`

这些字段的生成点分别位于 `_bundle_python` 与 `_install_host_tools` 返回值汇总处。

**章节来源**
- [rdc_tool/runtime_paths.py:29-52](file://rdc_tool/runtime_paths.py#L29-L52)
- [scripts/package_runtime.py:321-340](file://scripts/package_runtime.py#L321-L340)
- [binaries/windows/x64/manifest.runtime.json:1-25](file://binaries/windows/x64/manifest.runtime.json#L1-L25)

## 详细构建步骤分析

### 第一步：平台目标校验

脚本启动时会用当前主机目标匹配 `--host`。不支持跨主机异步打包——日志明确指出“应分别在各自主机上装配”。

这意味着：

- Windows 上无法直接以 `--host linux-x64` 正常结束。
- 每个 platform 的 runtime 应在对应 OS 上运行打包脚本。

**章节来源**
- [scripts/package_runtime.py:341-347](file://scripts/package_runtime.py#L341-L347)
- [rdc_tool/runtime_paths.py:30-67](file://rdc_tool/runtime_paths.py#L30-L67)

### 第二步：native 集装配

当 `--source` 与 `--build-receipt` 一起提供时，脚本进入 `_install_native_set`。

主要逻辑包括：

1. 解析并读取 `--build-receipt`。
2. 校验 receipt source 字段集合是否恰好等于 `SOURCE_FIELDS`。
3. 将 receipt builds 映射到目标 target，并限制为 `NATIVE_TARGETS`。
4. 校验 `--arm32-apk` 和 `--arm64-apk` 是否与 receipt 中的 Android targets 匹配。
5. 校验 `--source` 对应的目录不为符号链接。
6. 比较 native source 中的所有运行时文件与其 `runtime_files` 列表是否完全一致。
7. 逐一校验每个 native 运行时文件的 size 和 sha256。
8. 清空旧的 native 运行时文件，删除 `lib` 和 `pymodules` 子目录后重新拷贝。
9. 将 APK 复制到 staging 目录下约定的 `binaries/android/<abi>/<apk>` 路径。
10. 针对每个 build：
    - 校验 configuration 为非空字符串。
    - 校验 toolchain 是非空对象。
    - 本地构建的输出与 staged 构建产物都必须匹配 hash。
    - Android helper APK 会附加 `apk_native_identity` 生成的 apk identity，而非直接使用 APK 本身的原始哈希。
11. 最终形成 packed receipt，包含 source、builds，并把 Windows/Linux 平台的 native runtime files 转为 `runtime_dir` 前缀路径。

#### Native 构建清单输入

`binaries/native_build.json` 当前包含：

- `source`：仓库地址、revision、base_revision、upstream_revision、tree_sha256。
- 三个 builds：
  - `windows-x64`
  - `android-arm32`
  - `android-arm64`

每个 build 有：

- `target`
- `configuration`
- `toolchain`
- `inputs_sha256`
- `outputs`
- `runtime_files`（Windows/Linux 平台用于运行时 native 集合）

Android build 的 outputs 还包含 `apk` 块，其中记录 package_name、version_code、version_name、apk_sha256、signer_certificate_sha256、signature_validation 以及两个 ELF 库的 path、size、sha256、build_id。

**注意**：packaging 阶段对 Android APK 做额外验证，把 APK 内 lib 的 SHA-256 和 ELF build_id 纳入打包清单。不能认为 manifest.runtime.json 的顶层 files 列表就是整个 APK 的唯一证据。

```mermaid
sequenceDiagram
    participant Packager as "package_runtime"
    participant Receipt as "native_build.json"
    participant Source as "RenderDoc 源输出目录"
    participant APK as "helper APK"
    participant Stage as "staged root"
    participant ReceiptOut as "输出的 paired receipt"

    Packager->>Receipt: 解析构建清单
    Receipt-->>Packager: 多 target builds
    Packager->>Source: 校验 runtime_files 名称、大小、SHA-256
    Source-->>Packager: 实际 native 文件
    Packager->>APK: 复制臂架构 APK
    APK-->>Stage: binaries/android/<abi>/<apk>
    Packager->>Stage: 写入各 target 输出产物
    Packager->>Stage: 写出 binaries/native_build.json
    Stage-->>ReceiptOut: paired receipt
```

**图表来源**
- [scripts/package_runtime.py:79-167](file://scripts/package_runtime.py#L79-L167)
- [rdc_tool/runtime_identity.py:37-49](file://rdc_tool/runtime_identity.py#L37-L49)

**章节来源**
- [scripts/package_runtime.py:60-167](file://scripts/package_runtime.py#L60-L167)
- [rdc_tool/runtime_identity.py:28-49](file://rdc_tool/runtime_identity.py#L28-L49)
- [rdc_tool/runtime_identity.py:74-146](file://rdc_tool/runtime_identity.py#L74-L146)
- [binaries/native_build.json:1-167](file://binaries/native_build.json#L1-L167)

### 第三步：捆绑 Python 环境

当 `--python-archive` 非空时，脚本执行以下流程：

1. 从 `scripts/python-runtimes.json` 中查找当前 host 的 pin。
2. 验证解释器 archive 的 SHA-256。
3. 解压到 staging work 目录，并根据 pin 中 `archive_root` 定位 `home`。
4. 调用真实解释器执行 Python 查询版本，确保 `sys.version_info[:3]` 与 pin 期望一致。
5. 根据 pin 的 include 列表复制解释器条目。
6. 跳过 symlink、cache、文档、tkinter、config- 开头的 stdlib top-level 等无关内容。
7. 在 `site-packages` 中使用 pip 安装锁定的 wheel。
8. 要求 `--only-binary=:all:`、`--require-hashes`、`--no-deps`、`--no-compile`。
9. 删除 console script 的 bin 目录，因为它们指向临时构建解释器。
10. 生成 rdc-tool 自己的 dist-info 元数据，而不是依赖第三方 wheel 自带的 installer。
11. 写出 `path_config`，即 PEP 453 `._pth` 文件，让解释器找到 python、Lib、DLLs 和 site-packages。

如果未来某个 host 没有 `--python-archive`，则会沿用已有 `manifest.runtime.json` 中的 `bundled_python` 信息，但这要求该运行时已经存在且完整。

**章节来源**
- [scripts/package_runtime.py:207-256](file://scripts/package_runtime.py#L207-L256)
- [scripts/distribution_metadata.py:5-45](file://scripts/distribution_metadata.py#L5-L45)
- [rdc_tool/python_runtime.py:15-56](file://rdc_tool/python_runtime.py#L15-L56)

### 第四步：宿主工具与 DXC

Windows x64 的宿主工具包括：

- `adb`
- `spirv_as`
- `spirv_dis`
- `dxc`
- `dxcompiler`

脚本的行为如下：

1. 从 `--host-tools` 目录读取 `bundled_tools.json`。
2. 校验 provenance 中的 key/value 必须完整：version、source_url、source_sha256、license。
3. 校验 `license_path` 必须是 layout 的 `host_tool_files` 之一。
4. 只拷贝 layout 声明的宿主工具路径。
5. 对 `dxc`/`dxcompiler` 进行特殊处理：
   - 如果没有 `--dxc-archive`，则按 `DXC_URL` 下载到 `work/dxc.zip`。
   - 必须满足 `DXC_SHA256`。
   - 从 zip 内拷贝 `bin/x64/dxc.exe`、`bin/x64/dxcompiler.dll`、`LICENSE-LLVM.txt`。
   - 生成 fixed DXC provenance，version 来自常量 `DXC_VERSION`。
6. 返回每个宿主工具的路径与 provenance 记录。

当前 Linux layout 不需要 `dxc`，因此 Linux runtime 的宿主工具不包含 `dxc`/`dxcompiler`。

**章节来源**
- [scripts/package_runtime.py:259-320](file://scripts/package_runtime.py#L259-L320)
- [rdc_tool/runtime_paths.py:29-67](file://rdc_tool/runtime_paths.py#L29-L67)

### 第五步：受管文件集合与 manifest 写入

组装完成后，脚本收集三类受管文件：

- native_runtime_files：dll、pyd、so、json，以及 `lib` 和 `pymodules` 下非 cache 文件。
- bundled_host_files：layout 定义的宿主工具及其 license 文件。
- python 目录中的全部文件：wheel 必须字节级保留，不允许拒绝后缀过滤。

其余规则：

- `manifest.runtime.json` 自身不参与遍历检查。
- `__pycache__`、`.pyc` 不参与清单。
- `.pdb`、`.lib`、`.exp`、`.ilk`、`.h` 等构建期文件会被拒绝。
- 未知文件会导致打包失败，不会静默忽略。

最终 manifest 至少包含：

```json
{
  "file_count": 数字,
  "files": [
    {
      "path": "相对路径",
      "size": 字节数,
      "sha256": "十六进制哈希"
    }
  ]
}
```

可选字段：

- `bundled_python`：包含 python_version、package、source_url、source_sha256、dependency_lock_sha256。
- `bundled_tools`：键名为主机工具名，值是 provenance + path + license_path。

**章节来源**
- [scripts/package_runtime.py:301-340](file://scripts/package_runtime.py#L301-L340)

## 运行时发现与验证契约

### `manifest.runtime.json` 的作用

这个 manifest 本质上是**发行产物索引**，不是运行时 API。它在打包阶段由脚本生成，并被发布流程进一步消费。

其已知用途包括：

1. **文件级完整性证明**：每个受管文件的 path、size、sha256。
2. **bundled_python 来源追踪**：哪个 Python 归档、哪个 source_url、source_sha256、哪个 dependency lock。
3. **bundled_tools 来源追踪**：哪些宿主工具经过 bundling，它们的 version、source_url、source_sha256、license。
4. **release verification 中的运行时清理与验证辅助**：CI 可能借助 rdc-tool 对发布的 runtime 执行上下文清理和进程终结，而隔离验证态存放在 `RDC_TOOL_INTERMEDIATE_ROOT`。

需要注意的是，`python_runtime.validate_bundled_python_layout` 只是验证运行时 layout 是否可读、解释器是否存在、stdlib marker 是否存在；它并不读取或比较 `manifest.runtime.json` 中每个文件 sha256。换言之，运行时健康检查更偏“路径与目录契约”，而不是逐文件校验发行 manifest。

### Windows x64 示例如何影响运行时发现

`binaries/windows/x64/manifest.runtime.json` 中的文件路径反映的是相对 runtime_dir 的 flat 视图：

- `adb/adb.exe` 表明 ADB 在 runtime 根的 `adb/` 子目录。
- `dxc/dxc.exe` 表明 DXC 在 `dxc/`。
- `python/DLLs/_ssl.pyd` 表明 CPython 扩展模块位于 `python/DLLs`。
- `pymodules/renderdoc.pyd` 是被包装的 native binding。

`python_runtime` 实际查找 bundled interpreter 的方式是通过 layout 的 `python.executable`：

```text
binaries/windows/x64/python/python.exe
```

因此，即使 manifest 列出了 `python/DLLs/_ssl.pyd`，真正决定哪个解释器会被当作 bundled interpreter 的是 layout 定义的 executable 路径；manifest 只是记录“确实存在哪些打包文件”。

**章节来源**
- [scripts/package_runtime.py:301-340](file://scripts/package_runtime.py#L301-L340)
- [rdc_tool/python_runtime.py:15-56](file://rdc_tool/python_runtime.py#L15-L56)
- [rdc_tool/runtime_paths.py:30-52](file://rdc_tool/runtime_paths.py#L30-L52)
- [binaries/windows/x64/manifest.runtime.json:1-20](file://binaries/windows/x64/manifest.runtime.json#L1-L20)

## 错误处理行为

### 找不到 native binary

当 `--source` 不为空但目录不存在时：

- `_install_native_set` 抛出异常，最终统一打印 `[pack] ...` 并返回退出码 1。
- 不会创建新的 runtime，除非之前成功完成了部分 staging；不过由于 staging 最终会在 finally 中删除（除非明确 retain），常见情况是原始 `binaries` 保持不变。

对于 native output，如果 receipt 记录的 output 在 staging 中的路径不存在或哈希不匹配：

- 抛出 `ValueError`，例如 “Build output changed after receipt” 或 “Runtime input differs from build output”。

### Hash 不匹配

脚本多处硬性校验 SHA-256：

| 输入 | 校验位置 | 失败语义 |
|---|---:|---|
| native runtime 文件 | `_host_runtime_inputs` | “native input changed after receipt” |
| native output | `_install_native_set` | “Build output changed after receipt” / “Runtime input differs from build output” |
| Python archive | `_bundle_python` | “Interpreter archive does not match the ... pin” |
| Python interpreter 版本号 | `_interpreter_version` | “Pinned interpreter reports Python ..., pinned ...” |
| Dependency lock | pip 子过程退出码 | “Locked dependency installation failed” |
| DXC archive | `_install_host_tools` | “DXC archive does not match the pinned SHA-256” |
| Android APK libs/buildID | `apk_native_identity` / packing stage | APK 签名、包名或库 ELF build id 无效时抛出异常 |

这些都是**致命错误**，不会降级继续。

**章节来源**
- [scripts/package_runtime.py:60-88](file://scripts/package_runtime.py#L60-L88)
- [scripts/package_runtime.py:129-167](file://scripts/package_runtime.py#L129-L167)
- [scripts/package_runtime.py:207-240](file://scripts/package_runtime.py#L207-L240)
- [scripts/package_runtime.py:259-318](file://scripts/package_runtime.py#L259-L318)
- [rdc_tool/runtime_identity.py:94-146](file://rdc_tool/runtime_identity.py#L94-L146)

### 目标目录不存在或被破坏

脚本对目标的处理比较严格：

- 默认目标 `tools_root()/binaries` 不能是符号链接或 junction。
- 如果使用了 `--output-root`，则不能与任何构建输入重叠。
- 如果 `--output-root` 指向的 destination 已存在，则拒绝覆盖。
- 否则会把已有 destination 重命名为 backup，然后尝试写入新 tree。
- 如果 publish 失败，会尽力恢复 backup。
- 如果清理 backup 失败，脚本仍会继续报错，但会保留备份路径。
- 常规失败会打印异常信息并返回 1。

```mermaid
flowchart TD
    Start["准备发布目标"] --> CheckLink{"binaries 是链接或 junction？"}
    CheckLink -->|"是"| FailLink["失败：运行时输出不得为链接"]
    CheckLink -->|"否"| HasOld{"已有旧 runtime？"}
    HasOld -->|"否"| StageWrite["写入 staging tree"]
    HasOld -->|"是"| RenameBack["原目录重命名为 backup"]
    RenameBack --> MoveNew{"移动新 tree 为新 runtime？"}
    MoveNew -->|"是"| CleanBackup["尝试删除 backup"]
    CleanBackup --> Success["打印 published verified runtime"]
    MoveNew -->|"否"| RestoreBackup["尝试恢复 backup"]
    RestoreBackup --> Error["保留 backup 并抛出错误"]
```

**图表来源**
- [scripts/package_runtime.py:347-419](file://scripts/package_runtime.py#L347-L419)

**章节来源**
- [scripts/package_runtime.py:347-432](file://scripts/package_runtime.py#L347-L432)

### POSIX 与 Linux 包的现状

从 layout 看，Linux x64 是受支持的 host，但它与 Windows x64 有两点差异：

- 不需要 `dxc`/`dxcompiler`。
- Python 布局通过独立路径配置 (`python/lib/python3.14/site-packages/rdc_tool_root.pth`) 而不是 `python/Lib/site-packages`。
- `HOST_TOOL_PROVENANCE` 文件名统一要求宿主工具目录提供 `bundled_tools.json`；仓库中没有给出 Linux 宿主工具目录的实际样例，只有 Windows binaries 中存在的 ADB 和 SPIR-V Tools。

因此，Linux 端的完整打包目前更接近“具备构建脚本和目标布局”，而不在仓库中以同等的现成 packaged runtime 形式出现。这是理解“Linux/POSIX 包现状”的关键：**不要假设现有 binaries/linux/x64 目录结构与 Windows 完全一致。**

**章节来源**
- [rdc_tool/runtime_paths.py:53-72](file://rdc_tool/runtime_paths.py#L53-L72)
- [scripts/package_runtime.py:282-318](file://scripts/package_runtime.py#L282-L318)

## 实际命令行示例与常见问题

### 基本命令形态

由于不同运行环境和仓库快照不同，这里给出基于当前代码逻辑的命令模式，而不是宣称某个固定 CI 指令一定存在。

在 Windows 构建机器上执行：

```bash
python scripts/package_runtime.py ^
  --host windows-x64 ^
  --source <RenderDoc-native-staging-dir> ^
  --build-receipt <repo-root>/binaries/native_build.json ^
  --python-archive <python314-win-amd64-archive-path> ^
  --host-tools <host-tools-source-directory> ^
  --dxc-archive <local-dxc-v192609.zip>
```

关键点：

- `--host` 必须等于 `platform_host.host_target()`。
- `--build-receipt` 指向构建产物的 frozen manifest。
- `--source` 提供 RenderDoc native 构建目录。
- `--python-archive` 必须是 `scripts/python-runtimes.json` 中对应 host pin 的 source。
- `--host-tools` 需要提供 layout 声明的所有 host tool files。
- `--dxc-archive` 提供可离线构建 DXC 的 zip。
- 如果不传 `--output-root`，脚本会尝试覆盖 `tools_root()/binaries`。

如果想生成独立的中间产物而不替换现有运行时：

```bash
python scripts/package_runtime.py ^
  --host windows-x64 ^
  --source <RenderDoc-native-staging-dir> ^
  --build-receipt <repo-root>/binaries/native_build.json ^
  --python-archive <python-archive> ^
  --host-tools <host-tools-source-directory> ^
  --dxc-archive <local-dxc-zip> ^
  --output-root <some-temp-runtime-output>
```

### 常见失败原因对照表

| 现象 | 可能原因 | 对应脚本逻辑 |
|---|---|---|
| 立即提示 host 不一致 | 在 Linux 上跑了 `--host windows-x64`，或在交叉主机环境下执行 | main 中的 host_target 比对 |
| “缺少 source directory” | native source 路径不存在或拼写错误 | `_install_native_set` |
| “native source file set differs...” | `runtime_files` 与实际 native 目录文件不一致 | `_host_runtime_inputs` |
| “Build output changed after receipt” | receipt 记录的 output hash 与 staged 文件不一致 | `_install_native_set` |
| “Runtime input differs from build output” | staging 产物与预期 role 的 hash 不匹配 | `_install_native_set` |
| “Interpreter archive does not match...” | `--python-archive` 与 pin 的 source_sha256 不一致 | `_bundle_python` |
| “Pinned interpreter does not run...” | 临时解释器版本或运行环境异常 | `_interpreter_version` |
| “Locked dependency installation failed” | `runtime-dependencies.lock` 不兼容当前 pinned Python | `_install_dependencies` |
| “Missing host tool input” | `bundled_tools.json` 或宿主工具目录缺少 layout 需要的文件 | `_install_host_tools` |
| “DXC archive does not match the pinned SHA-256” | DXC zip 被更换但未更新 pin | `_install_host_tools` |
| “Runtime directory holds a file no part owns” | 运行时根存在未被 native、Python 或 host tools 拥有者登记的未知文件 | `_assemble_runtime` |
| “no runtime files found to package” | staging 运行时没有任何合法受管文件 | `_assemble_runtime` |
| “Refusing to overwrite runtime output root” | `--output-root` 指向已存在的目录 | `main` |

**章节来源**
- [scripts/package_runtime.py:60-88](file://scripts/package_runtime.py#L60-L88)
- [scripts/package_runtime.py:129-167](file://scripts/package_runtime.py#L129-L167)
- [scripts/package_runtime.py:207-256](file://scripts/package_runtime.py#L207-L256)
- [scripts/package_runtime.py:259-340](file://scripts/package_runtime.py#L259-L340)
- [scripts/package_runtime.py:347-419](file://scripts/package_runtime.py#L347-L419)

## 性能与体积特征

脚本没有压缩为单一 archive，也没有创建 tar.gz 或 zip 包。它的输出仍是目录树，并由 `manifest.runtime.json` 承担“发布产物快照”的角色。这种设计带来以下特征：

- **优点**：便于 CI 增量替换、验证具体文件、对比 diff、部署任意操作系统上的目标目录结构。
- **代价**：打包产物体积较大，因为包含完整 CPython Lib、DLLs 和多个 host tools。
- **复制开销**：native 和 host tools 使用 `shutil.copy2`，会尽量保留元数据；Python entry copy 遍历递归目录，会跳过 symlink、cache、document、unused stdlib packages，减少体积。
- **网络风险**：如果未提供 `--dxc-archive`，它会在线下载 DXC zip，这在离线 CI 环境中可能失败。
- **确定性优先于速度**：checksum 验证和 strict layout 检查会增加构建时间，但降低可复现性偏差。

关于 SBOM 或发布元数据：

- 打包脚本本身不生成传统 SBOM（如 CycloneDX、SPDX）。
- 它生成的是面向 RDC-Tool 自身的 distribution metadata，也就是 rdc_tool 自身的 `.dist-info`。
- `distribution_metadata.py` 写入 METADATA、WHEEL、INSTALLER、top_level.txt、entry_points.txt 和 RECORD。
- `write_distribution_metadata` 只负责替换“由 rdc-tool runtime packaging 生成”的 metadata 目录；对非 rdc-tool 生成的目录直接拒绝。

这意味着：**不要把 runtime manifest 当成全仓库 SBOM。**它只描述“该 host runtime 内受管文件”。完整依赖追踪更体现在 `dependencies.lock`、pin 文件、build receipt 和 distribution metadata 的组合中。

**章节来源**
- [scripts/package_runtime.py:301-340](file://scripts/package_runtime.py#L301-L340)
- [scripts/distribution_metadata.py:5-45](file://scripts/distribution_metadata.py#L5-L45)
- [rdc_tool/runtime_paths.py:140-178](file://rdc_tool/runtime_paths.py#L140-L178)

## 结论与排障建议

### 总结

`scripts/package_runtime.py` 的职责非常聚焦：

1. 从 `native_build.json` 中取得目标 platform 的 native 构建契约。
2. 复制 native 运行时集与配套 Android helper APK。
3. 从 pinned Python archive 提取解释器、安装锁定依赖、生成 rdc-tool dist-info。
4. 复制 hosted tools 与 DXC 资源，并在 manifest 中记录 provenance。
5. 扫描运行时根，拒绝未知文件与构建期残留文件。
6. 写出 `manifest.runtime.json` 与 paired native receipt。
7. 在 staging 中完成所有操作，成功后原子切换 runtime 输出。

### 排障建议

- 如果 manifest 中缺失某工具：首先确认 `bundled_tools.json` 中是否声明了该 host，并且 `bundled_tools.json` 与 layout 的 host tool files 一致。
- 如果 native 构建报哈希错误：不要手动替换 `native_build.json`；应从 RenderDoc 同源构建产物重新生成 receipt，并重新运行 pack。
- 如果 Python 安装失败：先确认 `python-runtimes.json` 中的 version、source_url、source_sha256、include 与真实解释器归档一致。
- 如果在 CI 中 DXC 下载失败：提供预下载的 `--dxc-archive`，并确保其内容与 pin 常量一致。
- 如果 Linux 打包失败：先确认提供了符合 layout 要求的 host tools 目录及其 `bundled_tools.json`；不要复制 Windows 的 host tool 目录。
- 如果要安全试构建：始终使用 `--output-root`；避免直接在开发机器上覆盖 `binaries`，除非你准备好备份。

**章节来源**
- [scripts/package_runtime.py:301-432](file://scripts/package_runtime.py#L301-L432)
- [scripts/release_runtime.py:34-77](file://scripts/release_runtime.py#L34-L77)
- [rdc_tool/runtime_paths.py:140-178](file://rdc_tool/runtime_paths.py#L140-L178)
- [rdc_tool/runtime_identity.py:28-49](file://rdc_tool/runtime_identity.py#L28-L49)
- [binaries/native_build.json:1-167](file://binaries/native_build.json#L1-L167)