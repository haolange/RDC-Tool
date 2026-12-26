# Python Runtime 锁定与依赖基线

<cite>
**本文引用的文件**
- [scripts/python-runtimes.json](file://scripts/python-runtimes.json)
- [scripts/runtime-dependencies.lock](file://scripts/runtime-dependencies.lock)
- [scripts/package_runtime.py](file://scripts/package_runtime.py)
- [scripts/release_runtime.py](file://scripts/release_runtime.py)
- [scripts/smoke_cli.sh](file://scripts/smoke_cli.sh)
- [pyproject.toml](file://pyproject.toml)
- [tests/test_python_runtime.py](file://tests/test_python_runtime.py)
- [docs/install.md](file://docs/install.md)
- [binaries/windows/x64/manifest.runtime.json](file://binaries/windows/x64/manifest.runtime.json)
</cite>

## 目录

1. [简介](#简介)
2. [项目结构定位](#项目结构定位)
3. [核心组件](#核心组件)
4. [架构总览](#架构总览)
5. [详细组件分析](#详细组件分析)
6. [依赖关系分析](#依赖关系分析)
7. [性能与可重复性特征](#性能与可重复性特征)
8. [升级流程](#升级流程)
9. [兼容性风险](#兼容性风险)
10. [常见问题排查](#常见问题排查)
11. [结论](#结论)
12. [附录：关键校验清单](#附录关键校验清单)

## 简介

本文件为 rdc-tool 的 Python 运行时锁定与依赖基线文档，面向维护者、打包人员和负责第三方依赖的管理员。它不解释 RenderDoc 渲染逻辑，而是聚焦以下内容：

- 固定选择的具体 Python 版本及来源。
- 通过 `python-runtimes.json` 和 `runtime-dependencies.lock` 实现的确定性构建。
- 为什么发布产物需要包含完整的 bundled stdlib，而不是只安装 `rdc-tool` 的依赖。
- 如何通过 smoke 测试验证已打包 CLI。
- 更新 minor 版本、升级依赖 lock 和 stdlib bundle 的安全步骤。
- Python 标准库差异对 replay、NDJSON、output 等行为可能造成的影响。

## 项目结构定位

与 Python runtime 基线直接相关的代码和资产位于下列位置：

| 类别 | 仓库路径 | 作用 |
|---|---:|---|
| Python 运行时 pin 表 | `scripts/python-runtimes.json` | 记录 Windows 和 Linux x64 的解释器版本、源归档 URL、SHA-256、解包根路径、必须保留的文件清单。 |
| 第三方 Python 依赖锁 | `scripts/runtime-dependencies.lock` | 以 pip 风格冻结每个包的精确版本和所有可选 hash；由 `package_runtime.py` 用于只安装已编译 wheel 且强制校验哈希。 |
| 运行目录组装脚本 | `scripts/package_runtime.py` | 读取 pin 表，安装 locked 依赖，写入 `path_config._pth`，生成 `manifest.runtime.json`。 |
| Release 环境清理脚本 | `scripts/release_runtime.py` | 为发布验证创建隔离中间状态并清理守护进程上下文。 |
| Smoke CLI 脚本 | `scripts/smoke_cli.sh` | 执行入口、doctor、tools list/search、capture open/replay/vfs 等端到端冒烟用例。 |
| Python 项目元信息 | `pyproject.toml` | 声明 rdc-tool 运行时要求 `>=3.14` 以及开发期所需 Python 依赖的上界约束。 |
| 运行时布局测试 | `tests/test_python_runtime.py` | 验证 bundled Python layout、stdlib 标记文件和 provenance 字段完整性。 |
| 用户安装说明 | `docs/install.md` | 描述 self-contained 包、PATH 行为、Windows 入口点选择和发行构建规范。 |
| 实际产物清单 | `binaries/windows/x64/manifest.runtime.json` | 记录真实发布的捆绑 Python、文件集合与哈希，是 smoke 和 doctor 检查的运行时事实来源之一。 |

```mermaid
graph TB
    Pins["Python 运行时 pin<br/>scripts/python-runtimes.json"] --> Packager["运行目录组装<br/>scripts/package_runtime.py"]
    DepsLock["第三方依赖锁<br/>scripts/runtime-dependencies.lock"] --> Packager
    PyProject["应用依赖声明<br/>pyproject.toml"] --> DepsLock
    Archive["解释器源码归档"] --> Packager
    Packager --> Manifest["运行时清单<br/>manifest.runtime.json"]
    Manifest --> Installer["用户安装程序<br/>install.cmd / install.md"]
    Manifest --> Smoke["Smoke 测试<br/>scripts/smoke_cli.sh"]
    Manifest --> Docs["安装与维护说明<br/>docs/install.md"]
```

图表来源
- [scripts/python-runtimes.json:1-31](file://scripts/python-runtimes.json#L1-L31)
- [scripts/runtime-dependencies.lock:1-318](file://scripts/runtime-dependencies.lock#L1-L318)
- [scripts/package_runtime.py:1-432](file://scripts/package_runtime.py#L1-L432)
- [pyproject.toml:1-42](file://pyproject.toml#L1-L42)
- [docs/install.md:1-88](file://docs/install.md#L1-L88)
- [scripts/smoke_cli.sh:1-263](file://scripts/smoke_cli.sh#L1-L263)

小节来源
- [scripts/python-runtimes.json:1-31](file://scripts/python-runtimes.json#L1-L31)
- [scripts/package_runtime.py:1-100](file://scripts/package_runtime.py#L1-L100)
- [docs/install.md:1-88](file://docs/install.md#L1-L88)

## 核心组件

本节按维护者职责分组，不展开完整实现细节，但给出关键行为、输入契约和校验点。

### `scripts/python-runtimes.json`

该 JSON 是每个平台目标的“解释器基线”，当前包含：

| 目标 | 固定版本 | 来源 | 用途 |
|---|---:|---|---|
| `windows-x64` | `3.14.3` | official CPython NuGet `python.3.14.3.nupkg` | Windows 打包与自包含分发。 |
| `linux-x64` | `3.14.6` | python-build-standalone CPython tar.gz | Linux x64 目标。 |

关键字段含义如下：

| 字段 | 类型 | 含义 |
|---|---|---|
| `python_version` | 字符串 | 解释器运行时报告的完整三位版本号。 |
| `package` | 字符串 | 人类可读的来源描述。 |
| `source_url` | 字符串 | 可复现下载的解释器归档地址。 |
| `source_sha256` | 字符串 | 解释器归档的唯一 SHA-256。 |
| `archive_root` | 字符串 | 解包后的解释器 home 子目录。 |
| `include` | 字符串数组 | 从 archive 中复制进 `binaries/<target>/python/` 的文件或目录。 |

该脚本没有使用抽象稳定 ABI 接口；它直接通过具体 DLL 名称识别所需的 Python ABI 产物：

- Windows 固定 `python.exe`、`pythonw.exe`、`python3.dll`、`python314.dll`、VCRuntime `vcruntime140.dll` 和 `vcruntime140_1.dll`。
- 同时固定 `DLLs`、`Lib` 作为整个标准库目录。

因此，ABI/stable abis 的选择策略体现为：**固定 Python 3.14 系列 + 显式包含 `python314.dll` 和 `python3.dll`**。这不是选择通用 stable ABI 兼容范围，而是将 Python 自身 ABI 与打包过程完全绑定到某个具体发行版。

小节来源
- [scripts/python-runtimes.json:1-31](file://scripts/python-runtimes.json#L1-L31)
- [scripts/package_runtime.py:208-238](file://scripts/package_runtime.py#L208-L238)

### `scripts/runtime-dependencies.lock`

这是一个 pip-compatible 风格的锁定文件，内容形式包括：

- 包名加精确版本，例如 aiofiles、numpy、Pillow、pydantic、pydantic-core。
- 一个或多个 `--hash=sha256:` 条目。
- 行末注释中的 `# via rdc-tool (pyproject.toml)`，表明这些包最终受 `pyproject.toml` 的应用依赖驱动。

该 lock 的作用是：

| 方面 | 行为 |
|---|---|
| 确定性 | 任何能访问相同 PyPI 索引的构建环境都会安装完全相同的 wheel 字节。 |
| 安全性 | `--require-hashes --only-binary=:all:` 阻止未命中哈希的 wheel、源代码安装或可变二进制。 |
| 边界 | 它锁定的是 rdc-tool 的**第三方 Python 依赖**，不包含 Python 标准库。 |
| 生成责任 | 由维护者在更新应用依赖后重新生成，并在 CI 中保持 diff-only 语义。 |
| 测试契约 | 测试保证 lock 的根依赖与 `pyproject.toml` 一致。 |

小节来源
- [scripts/runtime-dependencies.lock:1-194](file://scripts/runtime-dependencies.lock#L1-L194)
- [scripts/package_runtime.py:174-188](file://scripts/package_runtime.py#L174-L188)
- [docs/install.md:1-88](file://docs/install.md#L1-L88)

### `scripts/package_runtime.py`

这是 Python runtime 基线的实际装配者。它对三个部分分别负责：

1. **原生集合**：native library、RenderDoc binding 模块和 Android helper APK。
2. **捆绑 Python**：固定解释器、bundled stdlib 和 locked 第三方依赖。
3. **主机工具**：adb、SPIR-V Tools、DXC 及 license/bundled_tools provenance。

其中与 Python runtime 相关的关键处理包括：

| 步骤 | 实现要点 |
|---|---|
| 校验解释器归档 | 先计算归档 SHA-256，再与 `python-runtimes.json` 对应平台的 `source_sha256` 比较。 |
| 校验解释器版本 | 用解释器自身以 `-I` 模式查询 `sys.version_info[:3]`，必须等于 `python_version`。 |
| 拷贝解释器文件 | 只复制 `pin.include` 列出的条目；跳过符号链接、缓存、`.pyc`、docs、unused stdlib 顶层包等。 |
| 安装第三方依赖 | 在空 `site-packages` 中，使用该解释器自身运行 `pip install -r runtime-dependencies.lock --require-hashes --only-binary=:all: --no-deps`。 |
| 生成 `_pth` | 根据 host layout 写 `path_config`，使解释器发现扩展模块、stdlib 和 site_packages。 |
| 写入 manifest | 输出 `bundled_python` 的 version、package、source_url、source_sha256 与 `dependency_lock_sha256`。 |

小节来源
- [scripts/package_runtime.py:1-100](file://scripts/package_runtime.py#L1-L100)
- [scripts/package_runtime.py:170-251](file://scripts/package_runtime.py#L170-L251)
- [scripts/package_runtime.py:253-432](file://scripts/package_runtime.py#L253-L432)

### `scripts/smoke_cli.sh`

smoke 脚本不使用 Python 解释器的源码仓库本身，而是对已经打包完成的 `bin/rdc-tool` 做端到端验证。其流程可概括为：

1. 解析命令行参数。
2. 找到 `TOOLS_ROOT/bin/rdc-tool`。
3. 设置 `MSYS_NO_PATHCONV` 等环境变量。
4. 依次执行：
   - `--json doctor`
   - `tools list --json --limit 5`
   - `tools search pipeline --json`
   - 如传入 `.rdc`：依次执行 capture open/status/update/vfs/daemon lifecycle。
5. 把命令日志和结果写入 `intermediate/logs/tool_smoke_findings.md`。
6. 超时失败时退出非零码并写 fail finding。

这表明：**smoke 验证的是“已打包运行时的行为”**，而不是 Python 源仓库的行为。它是部署后验证基线最直接的入口。

小节来源
- [scripts/smoke_cli.sh:1-200](file://scripts/smoke_cli.sh#L1-L200)
- [scripts/smoke_cli.sh:201-263](file://scripts/smoke_cli.sh#L201-L263)

### `scripts/release_runtime.py`

该脚本不是日常打包入口，而是“仅拥有 release verification 的环境生命周期”：

- 使用临时目录作为 `RDC_TOOL_INTERMEDIATE_ROOT`。
- 启动隔离上下文。
- 在 finally 中清理守护进程上下文，调用 `context clear` 和 `daemon stop`。
- 如果清理失败，保留临时 state 并附加恢复信息。

它的存在说明：release 阶段的 smoke 或验证不应复用调用者的 daemon context，也不应让失败残留守护进程。

小节来源
- [scripts/release_runtime.py:1-77](file://scripts/release_runtime.py#L1-L77)

### `docs/install.md`

安装说明明确：

- GA artifact 是自包含的 Windows x64 包。
- 用户不需要安装系统 Python、虚拟环境或包管理器。
- Windows launcher `bin/rdc-tool.cmd` 会选相邻 bundled Python。
- 缺失 bundled Python 不会回退到系统 Python。
- RDC-Agent 必须使用绝对 bunded Python 路径。

这与 Python runtime 锁定策略一致：**生产用户看到的是一个封闭、不可变、经过哈希校验的 Python 环境，而非系统上的任意 Python。**

小节来源
- [docs/install.md:1-88](file://docs/install.md#L1-L88)

## 架构总览

下图展示维护者视角下的“锁定 → 打包 → 运行 → smoke”闭环：

```mermaid
flowchart TD
    Dev["维护者变更 pyproject.toml"] --> Compile["生成 runtime-dependencies.lock"]
    Dev --> UpdatePins["更新 scripts/python-runtimes.json"]
    UpdatePins --> Download["获取指定 Python 源归档<br/>校验 source_sha256"]
    Compile --> Package["scripts/package_runtime.py 装配运行目录"]
    Download --> Package
    Package --> ManifestOut["写入 binaries/*/manifest.runtime.json"]
    ManifestOut --> SmokeCli["scripts/smoke_cli.sh 验证 rdc-tool"]
    SmokeCli --> Gate["CI / 人工验证 gate"]
```

图表来源
- [scripts/python-runtimes.json:1-31](file://scripts/python-runtimes.json#L1-L31)
- [scripts/runtime-dependencies.lock:1-318](file://scripts/runtime-dependencies.lock#L1-L318)
- [scripts/package_runtime.py:253-432](file://scripts/package_runtime.py#L253-L432)
- [scripts/smoke_cli.sh:1-263](file://scripts/smoke_cli.sh#L1-L263)

## 详细组件分析

### 版本选择策略：为何固定 Python 3.14 系列

#### 平台差异

`python-runtimes.json` 并不为所有平台固定相同 minor 版本：

- Windows x64 固定 `3.14.3`。
- Linux x64 固定 `3.14.6`。

这反映不同平台使用的发行渠道不同：Windows 使用官方 NuGet CPython 包，Linux 使用 python-build-standalone。两者的补丁级差异允许来自不同上游发布渠道的二进制在各自平台上保持最新可用状态，但仍然限制在同一 major.minor 分支内。

#### ABI 和稳定 ABI 策略

脚本中没有引用 “stable ABI”、“abi3” 或类似机制。相反，它通过：

- 在 `include` 列表中包含 `python314.dll`。
- 在 Windows 上包含 `python3.dll` 与 VC Runtime。
- 在 Linux 上只保留 `bin/python3.14` 和 `lib/python3.14`。

这意味着 ABI 稳定性来源于**将运行环境的 Python 自身 ABI 也冻结为一个已知二进制**，而不是依赖未来任意 Python 3.14.x 都能兼容。这也解释了为什么 `_interpreter_version` 会再次校验解释器报出的版本：归档被替换、损坏或被错误镜像替换时，即使文件名匹配也可能产生不同 ABI。

小节来源
- [scripts/python-runtimes.json:1-31](file://scripts/python-runtimes.json#L1-L31)
- [scripts/package_runtime.py:191-238](file://scripts/package_runtime.py#L191-L238)

### 安装器使用逻辑

`package_runtime.py` 的安装器逻辑分为两层：

1. **解释器层**：校验归档摘要、解压到暂存目录，再按 `archive_root` 定位 home。
2. **依赖层**：用已安装的 Python 自身去安装 `runtime-dependencies.lock` 中的 wheel。

关键点：

- 归档必须先匹配 `source_sha256`。
- 解释器运行成功后才能报告 `python_version`。
- `_copy_interpreter_entry` 会排除 `__pycache__`、`.pyc`、docs、unused stdlib top-level、`.md`、`.rst`、`.chm`，以及 `site-packages`、`test`、`tests`、`idlelib`、`turtledemo`、`ensurepip`、`venv`、`tkinter`、`config-*` 等。
- 第三方 wheel 安装在干净的 `site_packages` 中，之后删除 `bin` 目录，因为这些 console script 指向临时构建解释器，不属于发布产物。

```mermaid
flowchart TD
    Start(["开始打包"]) --> ReadPin["读取 platform/host 的 pin"]
    ReadPin --> VerifyArchive["校验解释器归档 SHA-256"]
    VerifyArchive --> Extract["解包 archive_root"]
    Extract --> RunInterpreter["用解释器确认 python_version"]
    RunInterpreter --> CopyFiles["复制 include 列表中的文件"]
    CopyFiles --> CreateSitePackages["创建空白 site_packages"]
    CreateSitePackages --> InstallLock["pip 安装 runtime-dependencies.lock"]
    InstallLock --> WritePth["写入 path_config._pth"]
    WritePth --> Manifest(["写入 bundled_python 元数据"])
```

图表来源
- [scripts/package_runtime.py:170-251](file://scripts/package_runtime.py#L170-L251)

小节来源
- [scripts/package_runtime.py:156-251](file://scripts/package_runtime.py#L156-L251)
- [docs/install.md:1-88](file://docs/install.md#L1-L88)

### 为什么需要完整 bundled stdlib

常见误解是：既然 `pyproject.toml` 只声明了 aiofiles、numpy、Pillow、pydantic 等依赖，为什么还要打包 asyncio、typing、json、pathlib、http、urllib、datetime、socket、subprocess、ssl、zipfile、xml、encodings、importlib 等 stdlib。

原因如下：

| 因素 | 说明 |
|---|---|
| Python 解释器本身需要 stdlib | 普通 Python 程序通常依赖 `site.py`、`encodings`、`os.py`、`sysconfig` 等标准库才能正常导入。 |
| rdc-tool 依赖 stdlib 基础设施 | 捕获、replay、VFS、daemon IPC、NDJSON、工具列表都广泛使用 `json`、`pathlib`、`concurrent.futures`、`http`、`subprocess`、`ssl` 等。 |
| 安全边界 | 若只安装 rdc-tool 依赖，则无法获得完整运行的 Python；若想避免额外 stdlib，就会破坏 Python 基础运行模型。 |
| 打包策略 | 打包器直接复制解释器自带的 `Lib` 或 `lib/python3.14`，并按规则裁剪无用 top-level，而不是重建一套最小 stdlib。 |
| ABI 一致性 | stdlib 与 CPython ABI 一一对应；混用不同版本的 stdlib 可能带来导入错误或 ABI mismatch。 |

因此，`python-runtimes.json` 的 `include` 列表并不是选择“只需要的 stdlib 子集”，而是选择**解释器中可安全复制的标准库目录**，并由 `package_runtime.py` 进一步去掉测试、文档和无用顶层包。

小节来源
- [scripts/python-runtimes.json:1-31](file://scripts/python-runtimes.json#L1-L31)
- [scripts/package_runtime.py:156-206](file://scripts/package_runtime.py#L156-L206)
- [tests/test_python_runtime.py:1-78](file://tests/test_python_runtime.py#L1-L78)

### Lockfile 如何维持确定性

`runtime-dependencies.lock` 由维护者基于 `pyproject.toml` 生成。安装时使用以下策略组合：

| pip 选项 | 效果 |
|---|---|
| `-I`（isolated） | 避免使用全局或当前环境的 site-packages，确保只安装 lock 中指定的 wheel。 |
| `-m pip install` | 使用该解释器自身安装依赖，避免跨解释器 ABI 问题。 |
| `-r runtime-dependencies.lock` | 读取精确版本。 |
| `--require-hashes` | 拒绝未带预期 sha256 的包。 |
| `--only-binary=:all:` | 只接受预编译 wheel，防止源码安装导致不可重复构建。 |
| `--no-deps` | 不在 lock 之外解析或拉取额外依赖。 |
| `--no-compile` | 减少 `.pyc` 产出，降低构建噪声。 |
| `--target site_packages` | 把 wheel 安装到打包产物内的 `pymodules/site-packages`。 |

小節來源
- [scripts/package_runtime.py:174-188](file://scripts/package_runtime.py#L174-L188)
- [scripts/runtime-dependencies.lock:1-194](file://scripts/runtime-dependencies.lock#L1-L194)
- [docs/install.md:1-88](file://docs/install.md#L1-L88)

### Smoke CLI 与发布基线

Smoke 脚本并不关心内部是哪个 Python 解释器版本；它关心的是 `bin/rdc-tool` 能否：

- 执行 `--json doctor`。
- 列出并搜索 tools。
- 打开 `.rdc`、查询 status、读取 VFS、读写 context metadata。
- 正确终止守护进程上下文。

当提供 `.rdc` 时，它还会记录文件大小与 SHA-256，这样回归失败可以判断是否因为捕获样本变更，还是运行时行为变更。

这使 smoke 成为“发布基线”的自然守卫：如果新的 Python minor 或 dependency lock 改变了 NDJSON 字段顺序、replay 能力、tool 列表或错误语义，smoke 日志应能暴露退化。

小节来源
- [scripts/smoke_cli.sh:1-200](file://scripts/smoke_cli.sh#L1-L200)
- [scripts/smoke_cli.sh:201-263](file://scripts/smoke_cli.sh#L201-L263)

### 构建类关系图

```mermaid
classDiagram
    class PythonRuntimePins {
        +"windows-x64"
        +"linux-x64"
        +"python_version"
        +"package"
        +"source_url"
        +"source_sha256"
        +"archive_root"
        +"include"
    }

    class DependencyLock {
        +"packages"
        +"sha256 hashes"
        +"via rdc-tool markers"
    }

    class PackageRuntime {
        +"_bundle_python()"
        +"_install_dependencies()"
        +"_copy_interpreter_entry()"
        +"_assemble_runtime()"
    }

    class SmokeCli {
        +"doctor JSON"
        +"tools list"
        +"tools search"
        +"capture open/status/vfs"
    }

    PythonRuntimePins --> PackageRuntime : "读取目标平台 pin"
    DependencyLock --> PackageRuntime : "安装 third-party wheels"
    PackageRuntime --> SmokeCli : "产物由 smoke 验证"
```

图表来源
- [scripts/python-runtimes.json:1-31](file://scripts/python-runtimes.json#L1-L31)
- [scripts/runtime-dependencies.lock:1-318](file://scripts/runtime-dependencies.lock#L1-L318)
- [scripts/package_runtime.py:156-432](file://scripts/package_runtime.py#L156-L432)
- [scripts/smoke_cli.sh:1-263](file://scripts/smoke_cli.sh#L1-L263)

## 依赖关系分析

本节分析各文件之间的耦合关系。

```mermaid
graph LR
    PyProject["pyproject.toml"] --> DepsLock["runtime-dependencies.lock"]
    DepsLock --> PackageRuntime["package_runtime.py"]
    PythonRuntimes["python-runtimes.json"] --> PackageRuntime
    PackageRuntime --> Manifest["manifest.runtime.json"]
    Manifest --> SmokeCli["smoke_cli.sh"]
    Manifest --> Docs["install.md"]
```

图表来源
- [pyproject.toml:1-42](file://pyproject.toml#L1-L42)
- [scripts/python-runtimes.json:1-31](file://scripts/python-runtimes.json#L1-L31)
- [scripts/runtime-dependencies.lock:1-318](file://scripts/runtime-dependencies.lock#L1-L318)
- [scripts/package_runtime.py:253-432](file://scripts/package_runtime.py#L253-L432)
- [scripts/smoke_cli.sh:1-263](file://scripts/smoke_cli.sh#L1-L263)
- [docs/install.md:1-88](file://docs/install.md#L1-L88)

### 直接依赖链

| 文件 | 依赖 |
|---|---|
| `pyproject.toml` | 定义应用 Python 依赖和 `requires-python = ">=3.14"`。 |
| `runtime-dependencies.lock` | 冻结上述依赖的 wheel 版本与哈希。 |
| `python-runtimes.json` | 锁定宿主 Python 解释器 ABI、版本、来源和文件集合。 |
| `package_runtime.py` | 消费以上两者，并写入 `manifest.runtime.json`。 |
| `smoke_cli.sh` | 消费已打包产物，不直接消费 lock 或 pin 表。 |
| `tests/test_python_runtime.py` | 消费 HOST_LAYOUTS 并校验 bundled Python layout。 |

### 可能的循环依赖

当前结构不存在直接循环依赖：

- Python 运行时 pin 表和 lock 是静态数据。
- `package_runtime.py` 是唯一消费方。
- `smoke_cli.sh` 消费的是最终产物。
- `test_python_runtime.py` 通过 pytest fixture 注入 mock layout，不影响运行时。

潜在风险在于人为修改 `manifest.runtime.json` 与实际 `binaries` 内容不一致，或手动向 `binaries` 中追加不受管制的 Python 文件；但 `_owned_files` 会拒绝不属于 native、host tools 或 installed wheels 的文件。

小节来源
- [scripts/package_runtime.py:266-328](file://scripts/package_runtime.py#L266-L328)
- [tests/test_python_runtime.py:1-78](file://tests/test_python_runtime.py#L1-L78)

## 性能与可重复性特征

### 可重复性保证

| 层级 | 锚定物 |
|---|---|
| Python 解释器 | `python-runtimes.json` 中的 exact `python_version`、`source_url`、`source_sha256`。 |
| 解释器内容 | `archive_root` + `include`，并通过 `_extract` 禁止绝对路径成员。 |
| 标准库 | 随绑定版本的标准库树，而不是 PyPI 动态抓取。 |
| 第三方 wheel | `runtime-dependencies.lock` 的精确版本和哈希。 |
| 输出清单 | `manifest.runtime.json` 记录所有被认证文件的大小和 SHA-256。 |
| 发布工件 | install 说明强调不应重新打包已签名 ZIP，而应复用正式 ZIP。 |

### 性能特性

- `_only-binary=:all:` 避免源码编译带来的平台和版本不确定性。
- `--no-deps` 避免每次构建重复解析依赖图。
- `--no-compile` 减少 `.pyc` 生成。
- stdlib 复制跳过 `__pycache__`、`.pyc`、docs、unused packages，减少输出体积。
- `skip suffixes` 过滤 `.pdb`、`.lib`、`.exp`、`.ilk`、`.h`、`.pyc`、`.md`、`.rst`、`.chm`。
- Smoke 默认最多列出 5 个 tool，避免长列表阻塞。

小节来源
- [scripts/package_runtime.py:156-206](file://scripts/package_runtime.py#L156-L206)
- [scripts/smoke_cli.sh:232-255](file://scripts/smoke_cli.sh#L232-L255)

## 升级流程

下面给出一套面向维护者的“安全升级流水线”。每一步都必须产生可回溯变更，不能只做“试一下能用就行”。

### A. 确定是否需要升级 Python minor

优先判断：

1. rdc-tool 是否仍满足 `requires-python >= 3.14`。
2. 是否有 Python 3.14 minor 的安全修复、stdlib API 修复、ABI 改进或上游平台支持需求。
3. Windows 与 Linux 是否需要同步升级；若只有 Linux 受影响，可在 `python-runtimes.json` 中只更新 linux-x64。
4. ABI 是否变化。由于本次策略绑定具体 `python314.dll`，minor 升级通常需要重新评估所有受支持的宿主 ABI。

注意：

- `python-runtimes.json` 当前 Windows 与 Linux 使用不同 Python patch 版本，属于可接受的平台差异。
- 升级 Python 后，必须运行 `package_runtime.py` 重新捆绑 stdlib 和 locked dependencies，不能只改 lock 不改 Python。

### B. 更新 `runtime-dependencies.lock`

步骤建议：

1. 保持原 lock 提交，单独新增一份变更 commit。
2. 使用文档中描述的命令重新生成：
   - `uv pip compile pyproject.toml --universal --python-version 3.14 --generate-hashes --no-header -o scripts/runtime-dependencies.lock`
3. 审查变更：只接受必要第三方 wheel 的版本迁移，不接受未知来源。
4. 保留哈希；lock 必须以哈希锁定。
5. 本地用当前解释器跑依赖相关测试和 smoke。

警告：

- 不要手工编辑单个 hash 来绕过不匹配。
- 不要在缺少网络的情况下静默回退到旧 lock。
- 如果 CI 的 `uv pip compile` 失败，应先修复 `pyproject.toml` 或依赖约束，再重新 generate。

小节来源
- [docs/install.md:1-88](file://docs/install.md#L1-L88)
- [pyproject.toml:1-42](file://pyproject.toml#L1-L42)

### C. 重新生成 bundled stdlib

新 Python minor 可能改变 stdlib 行为，特别是：

- `asyncio`、`concurrent.futures`、`multiprocessing`、`threading` 的并发语义。
- `json`、`pathlib`、`io`、`collections`、`re` 的序列化或路径行为。
- `ssl`、`urllib`、`http` 的网络和证书处理。
- `datetime`、`zoneinfo`、`locale` 的时间行为。
- `struct`、`pickle`、`zipfile` 的二进制兼容性。

因此，每次升级 Python 时必须：

1. 更换 `python-runtimes.json` 中目标平台对应的 Python 版本、`source_url` 与 `source_sha256`。
2. 用 `scripts/package_runtime.py` 重新打包。
3. 校验生成的 `manifest.runtime.json` 中 `bundled_python.python_version` 是否与 pin 一致。
4. 校验所有 stdlib marker 文件仍存在：至少包括 `os.py`、`site.py`、`encodings/__init__.py`。
5. 运行 `python -m pytest tests/test_python_runtime.py`。

小节来源
- [scripts/package_runtime.py:208-251](file://scripts/package_runtime.py#L208-L251)
- [tests/test_python_runtime.py:10-48](file://tests/test_python_runtime.py#L10-L48)

### D. 校验哈希

需校验的对象至少包括：

| 对象 | 校验依据 |
|---|---|
| Python 源归档 | `python-runtimes.json` 的 `source_sha256`。 |
| Python 版本 | 解释器返回的 `sys.version_info[:3]` 必须等于 pin。 |
| `runtime-dependencies.lock` | pip 使用 `--require-hashes` 校验每个 wheel。 |
| `manifest.runtime.json` | 打包器对所有 owned file 计算 size+sha256。 |
| 正式 ZIP | install 文档要求复用已验证 ZIP，不重新打包。 |

小节来源
- [scripts/package_runtime.py:208-238](file://scripts/package_runtime.py#L208-L238)
- [scripts/package_runtime.py:329-432](file://scripts/package_runtime.py#L329-L432)
- [docs/install.md:1-88](file://docs/install.md#L1-L88)

### E. 更新 smoke 与 doctor 输出

升级后应执行：

1. 在隔离环境中安装新的 rdc-tool 目录。
2. 运行 `bin/rdc-tool --json doctor`，检查：
   - Python 版本显示是否为预期版本。
   - bundled Python、绑定模块、native library 的状态。
   - dll 加载是否匹配预期安装。
3. 运行 `scripts/smoke_cli.sh`：
   - entry-only smoke。
   - 如有 `.rdc`，覆盖 capture open、status、vfs ls/tree、daemon cleanup。
4. 保存 smoke log 和 findings 以供回归比对。

若 doctor 输出中出现了新的 `bundled_python` 版本、dll 路径变化或 native build 状态，应在 changelog 和 release notes 中说明，而不是只记录 Python minor。

小节来源
- [docs/install.md:1-88](file://docs/install.md#L1-L88)
- [scripts/smoke_cli.sh:220-263](file://scripts/smoke_cli.sh#L220-L263)

## 兼容性风险

### 不同 Python 版本下 stdlib 差异

即便同为 Python 3.14，minor 升级也可能影响以下方面：

| 组件 | 风险 |
|---|---|
| asyncio | event loop、scheduler、timeout、error handling 行为变化可能影响并发任务。 |
| typing | type hints 和泛型行为变化可能影响运行时行为，尤其依赖反射或使用特殊形式的代码。 |
| json | 键排序、NaN/Infinity、错误处理、encoder/decoder 行为。 |
| pathlib | 路径拼接、相对路径、权限语义、操作系统适配差异。 |
| datetime/zoneinfo | 时区、夏令时、格式化、精度行为。 |
| ssl/certifi | TLS 握手、证书链、协议版本、算法支持。 |
| subprocess/os | 子进程信号、返回值、平台扩展。 |

对小改动而言，这些差异可能被 unit test 和 contract test 捕获；对广播行为而言，应以 smoke 和 fixture integration 为主。特别需要注意：

- 如果 JSON 序列化顺序发生变化，下游消费者如果依赖字段次序而非字典语义，可能出现“语义等价但日志不同”的问题。
- 如果 pathlib 的路径行为变化，VFS 路径表现可能发生外观变化。
- 如果 asyncio 调度行为变化，replay 多阶段任务的时序观察可能不同，但不应改变最终回放事实。

```mermaid
flowchart TD
    StdlibChange["Python 3.14.x stdlib 变化"] --> Audit["审计 asyncio/json/pathlib/ssl/datetime 使用点"]
    Audit --> LocalTest["本地单元测试与合约测试"]
    LocalTest --> BundleRebuild["重新打包 bundled stdlib 与 dependencies"]
    BundleRebuild --> Smoke["运行 smoke 与 fixture integration"]
    Smoke --> Doctor["检查 doctor 输出"]
    Doctor --> Gate{"全部验证通过？"}
    Gate -->|否| Regression["记录回归并回滚或修复"]
    Gate -->|是| Publish["更新 pin 与 lock 并发布"]
```

图表来源
- [scripts/package_runtime.py:156-251](file://scripts/package_runtime.py#L156-L251)
- [scripts/smoke_cli.sh:220-263](file://scripts/smoke_cli.sh#L220-L263)
- [docs/install.md:1-88](file://docs/install.md#L1-L88)

小节来源
- [scripts/package_runtime.py:156-251](file://scripts/package_runtime.py#L156-L251)
- [scripts/smoke_cli.sh:201-263](file://scripts/smoke_cli.sh#L201-L263)
- [docs/install.md:1-88](file://docs/install.md#L1-L88)

## 常见问题排查

### 问题 1：系统 Python 与 bundled Python 混用

**症状：**

- `rdc-tool` 使用了系统 Python 而不是安装包中的 `binaries/windows/x64/python/python.exe`。
- `doctor` 报告的绑定模块、dll 路径与安装目录不一致。
- 某些依赖在系统 Python 中可以导入，但 packaged runtime 中没有。

**原因：**

`docs/install.md` 明确指出 Windows launcher 会选择相邻 bundled Python，并且缺失 bundled Python 不回退到系统 Python。但若 PATH、Agent 配置、RDC-Agent 内置的 Python 路径指向外部环境，可能出现“工具能找到 Python，但不是预期 bundle”。

**排查步骤：**

1. 确认实际执行的 `bin/rdc-tool` 位于预期安装目录。
2. 查看 `doctor --json` 输出的 Python 路径、loaded runtime、binding module。
3. 如果是 RDC-Agent，确认其使用的是绝对 bunded Python 路径。
4. 删除过时安装后再安装正式 ZIP。
5. 不要把源码、virtualenv 或系统 Python 复制到已有安装目录中。

小节来源
- [docs/install.md:1-88](file://docs/install.md#L1-L88)

### 问题 2：PATH 优先级造成不确定执行

**症状：**

- 同一台机器上存在多个 rdc-tool 安装。
- 终端 `which` 或 PATH 顺序导致调用到旧版本。
- CI 或部署脚本在不同环境下得到不同 `doctor` 结果。

**建议：**

- 在 CI 中使用安装目录中的绝对路径执行 `bin/rdc-tool`，而不是依赖 PATH。
- 升级脚本应替换安装目录和 PATH 条目，而不是静默叠加多个安装。
- 对 Agent 配置，应使用绝对 bunded Python 路径，而不是 shell wrapper 的 PATH 解析结果。

小节来源
- [docs/install.md:1-88](file://docs/install.md#L1-L88)
- [scripts/smoke_cli.sh:1-80](file://scripts/smoke_cli.sh#L1-L80)

### 问题 3：缺少 DLL 或 ABI 文件

**症状：**

- Windows 上找不到 `python314.dll`、`python3.dll`、`vcruntime140.dll`。
- Python 无法启动或导入扩展模块。
- doctor 报告 loaded runtime 或 DLL mismatch。

**原因：**

`python-runtimes.json` 明确包含上述 DLL；打包器只复制 pin 列表中的条目。若人工复制不完整、安装时 zip 损坏，或从其他 Python 3.14 安装拷贝了不完整 subset，就会出现 ABI 不匹配。

**解决：**

1. 不要混拷其他安装目录中的 Python 文件。
2. 重新运行 installer，或使用 `package_runtime.py` 重新打包。
3. 检查 `manifest.runtime.json` 中 bundled Python 版本和 source URL。
4. 确认 `binaries/windows/x64/python/python314.dll` 与打包 pin 一致。
5. 检查是否有杀毒软件清除了 DLL。

小节来源
- [scripts/python-runtimes.json:1-31](file://scripts/python-runtimes.json#L1-L31)
- [scripts/package_runtime.py:208-238](file://scripts/package_runtime.py#L208-L238)
- [docs/install.md:1-88](file://docs/install.md#L1-L88)

### 问题 4：third-party dependency 安装失败

**症状：**

- `pip` 报告 hash 不匹配、wheel not found、binary not available。
- CI 在首次构建时报错，本地却能通过。
- 安装目录中出现意外的 `.git` 源码或非 wheel 文件。

**原因：**

`package_runtime.py` 强制 `--only-binary=:all:` 和 `--require-hashes`。任何不符合 lock 的文件都会被拒绝。

**解决：**

1. 不要改用旧的 lock。
2. 运行 `uv pip compile` 重新生成 `runtime-dependencies.lock`。
3. 确认生成命令使用 Python 3.14。
4. 只接受 CI 返回的确定性轮子和哈希。
5. 如果某包不再提供 binary，则必须升级到提供 binary 的版本，而不是关闭 hash 要求。

小节来源
- [scripts/package_runtime.py:174-188](file://scripts/package_runtime.py#L174-L188)
- [scripts/runtime-dependencies.lock:1-194](file://scripts/runtime-dependencies.lock#L1-L194)
- [docs/install.md:1-88](file://docs/install.md#L1-L88)

### 问题 5：std mark 文件或 bundled layout 校验失败

**症状：**

- `tests/test_python_runtime.py` 报 missing stdlib marker。
- validate_bundled_python_layout 返回 failure。
- Provenance 字段缺失。

**原因：**

test 明确要求 bunded Python layout 具备：

- executable。
- stdlib marker：`os.py`、`site.py`、`encodings/__init__.py`。
- `bundled_python` 的 provenance 字段完整。

**解决：**

1. 不要只复制 `python.exe`。
2. 确保 `_path_config_lines` 生成的 `._pth` 指向正确 stdlib 和 site_packages。
3. 使用 `package_runtime.py` 重新打包，不要手动裁剪 stdlib。
4. 校验 `manifest.runtime.json` 中 `bundled_python` 字段包含 version、package、source_url、source_sha256。

小节来源
- [tests/test_python_runtime.py:1-78](file://tests/test_python_runtime.py#L1-L78)
- [scripts/package_runtime.py:216-251](file://scripts/package_runtime.py#L216-L251)
- [scripts/package_runtime.py:216-251](file://scripts/package_runtime.py#L216-L251)

## 结论

rdc-tool 的 Python runtime 基线由三层锁定组成：

1. **Python 解释器 ABI 与 stdlib：** `python-runtimes.json` 固定 CPython 3.14 系列的具体发行版、下载地址、摘要和目录条目，确保运行时标准库和行为始终绑定到可复现的 Python 二进制。
2. **第三方 Python 依赖：** `runtime-dependencies.lock` 固定 wheel 版本和 SHA-256，由 `package_runtime.py` 通过严格 pip 选项安装，防止源码构建、随机网络和未签名二进制进入生产 runtime。
3. **产物清单与 smoke：** `manifest.runtime.json` 记录打包文件集合，smoke 和 doctor 验证该产物能否启动、打开捕获、列出工具并干净退出。

对于维护者而言，最重要的原则是：

- **不要假设任何运行环境自带可用的 Python。**
- **不要混入系统 Python、虚拟环境或未锁定 wheel。**
- **任何 Python 升级都必须同时校验 pinned version、std lib、third-party lock、smoke 和 doctor 输出。**
- **发布 ZIP 必须是 CI 生成的已验证产物，不重新打包、不混拷。**

## 附录：关键校验清单

### 升级前自检

- [ ] 是否确实需要升级 Python 3.14 minor？
- [ ] Windows 与 Linux 是否都需要升级？
- [ ] ABI 是否发生变化？
- [ ] `pyproject.toml` 中的 `dependencies` 是否仍然合理？
- [ ] 是否能生成一致的 `runtime-dependencies.lock`？
- [ ] 是否能成功下载并校验 `source_sha256`？
- [ ] `_interpreter_version` 是否会返回预期的 `python_version`？

### 打包后自检

- [ ] `manifest.runtime.json` 是否存在？
- [ ] `bundled_python.python_version` 是否正确？
- [ ] `bundled_python.package/source_url/source_sha256/dependency_lock_sha256` 是否完整？
- [ ] `manifest.runtime.json` 中的所有文件 sha256 是否一致？
- [ ] stdlib marker 文件是否存在？
- [ ] 是否没有多余的非 owned 文件？
- [ ] `bin/rdc-tool --json doctor` 是否通过？
- [ ] `scripts/smoke_cli.sh` 是否通过？
- [ ] RDC-Agent 使用的新安装 Python 路径是否为绝对 bunded 路径？

### 回滚建议

- [ ] 保留上一次成功的 `python-runtimes.json`、`runtime-dependencies.lock`、`manifest.runtime.json`。
- [ ] 不覆盖未经确认的 production ZIP。
- [ ] 保留 intermediate staging 目录，直到 smoke 与 release 验证通过。
- [ ] 若 release cleanup 失败，根据 `release_runtime.py` 报错中的临时目录恢复上下文状态。

小节来源
- [scripts/python-runtimes.json:1-31](file://scripts/python-runtimes.json#L1-L31)
- [scripts/runtime-dependencies.lock:1-318](file://scripts/runtime-dependencies.lock#L1-L318)
- [scripts/package_runtime.py:156-432](file://scripts/package_runtime.py#L156-L432)
- [scripts/smoke_cli.sh:201-263](file://scripts/smoke_cli.sh#L201-L263)
- [scripts/release_runtime.py:1-77](file://scripts/release_runtime.py#L1-L77)
- [tests/test_python_runtime.py:1-78](file://tests/test_python_runtime.py#L1-L78)
- [docs/install.md:1-88](file://docs/install.md#L1-L88)