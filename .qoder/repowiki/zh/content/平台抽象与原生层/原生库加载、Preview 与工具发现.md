# 原生库加载、Preview 与工具发现

<cite>
**本文引用的文件**
- [platform/native.py](file://rdc_tool/platform/native.py)
- [_windows.py](file://rdc_tool/platform/_windows.py)
- [_posix.py](file://rdc_tool/platform/_posix.py)
- [platform/preview.py](file://rdc_tool/platform/preview.py)
- [_windows_preview.py](file://rdc_tool/platform/_windows_preview.py)
- [platform/dxc.py](file://rdc_tool/platform/dxc.py)
- [core/render_service.py](file://rdc_tool/core/render_service.py)
- [runtime/renderdoc_api.py](file://rdc_tool/runtime/renderdoc_api.py)
- [runtime_bootstrap.py](file://rdc_tool/runtime_bootstrap.py)
- [host_tools.py](file://rdc_tool/host_tools.py)
- [runtime_paths.py](file://rdc_tool/runtime_paths.py)
- [native_build.json](file://binaries/native_build.json)
- [package_runtime.py](file://scripts/package_runtime.py)
- [renderdoc.json](file://binaries/windows/x64/renderdoc.json)
</cite>

## 目录

1. [简介](#简介)
2. [项目结构](#项目结构)
3. [核心组件](#核心组件)
4. [系统架构总览](#系统架构总览)
5. [关键组件详解](#关键组件详解)
6. [依赖关系分析](#依赖关系分析)
7. [性能与安全注意事项](#性能与安全注意事项)
8. [故障排查指南](#故障排查指南)
9. [结论](#结论)
10. [附录：渲染服务调用时序](#附录渲染服务调用时序)

## 简介

本文聚焦 RDC-Tool 中“原生能力发现与渲染相关平台”的实现，尤其是以下问题：

- 如何在 Windows DLL 和 Linux/macOS `.so/.dylib` 上可靠地加载 RenderDoc native library 与其 Python binding。
- CLI 宿主进程、daemon 进程与 worker 进程之间为何以及如何在边界处加载原生绑定。
- Preview geometry 与窗口预览只在特定条件（当前主要为 Windows）下可用；headless 主机应使用 `session.observe` 结合 PNG 导出。
- DXC 与 SPIR-V Tools 如何被查找，缺失时如何给出结构化错误。
- 安装后的 runtime path、host layout、native build manifest 与打包脚本如何协同。
- 避免重复 load native、限制 DLL search path 风险，并保证打包产物哈希一致。

## 项目结构

与原生库、预览和工具发现直接相关的代码集中在几个层次：

| 层次 | 职责 | 代表性文件 |
|---|---|---|
| 运行时路径与布局 | 定义各宿主系统的 runtime_dir、native_library、binding_module、host_tools | [runtime_paths.py](file://rdc_tool/runtime_paths.py) |
| 原生模块抽象层 | 统一 prepare_loader / loaded_library_path / assemble_and_validate_dxil | [platform/native.py](file://rdc_tool/platform/native.py)、[platform/dxc.py](file://rdc_tool/platform/dxc.py) |
| 操作系统实现 | Windows 使用 `add_dll_directory` + PATH；POSIX 使用 RUNPATH，并拒绝预加载 | [_windows.py](file://rdc_tool/platform/_windows.py)、[_posix.py](file://rdc_tool/platform/_posix.py) |
| 渲染服务 | 在 RenderDoc replay context 中执行 texture display/readback，并使用延迟导入 renderdoc | [core/render_service.py](file://rdc_tool/core/render_service.py)、[runtime/renderdoc_api.py](file://rdc_tool/runtime/renderdoc_api.py) |
| Worker/Bootstrap | 解析 binaries_root，设置 pymodules_dir，探测实际加载的 runtime identity | [runtime_bootstrap.py](file://rdc_tool/runtime_bootstrap.py) |
| Preview 窗口 | 仅 Windows 暴露可交互 preview window；其他平台抛出 Capability Error | [platform/preview.py](file://rdc_tool/platform/preview.py)、[_windows_preview.py](file://rdc_tool/platform/_windows_preview.py) |
| Host tools | 发现 adb、spirv-as、dxc 等工具，支持环境变量覆盖 | [host_tools.py](file://rdc_tool/host_tools.py) |
| 打包与分发 | 组装 native、bundled Python、host tools，并校验哈希 | [scripts/package_runtime.py](file://scripts/package_runtime.py) |
| Native build manifest | 描述 source、build inputs、outputs、runtime_files | [binaries/native_build.json](file://binaries/native_build.json) |
| Vulkan layer | Windows 附带 RenderDoc Vulkan capture layer 配置 | [binaries/windows/x64/renderdoc.json](file://binaries/windows/x64/renderdoc.json) |

```mermaid
graph TB
    CL["调用方<br/>CLI / daemon / worker / preview"] --> RS["渲染服务<br/>render_service.py"]
    CL --> RA["RenderDoc API 包装<br/>renderdoc_api.py"]
    CL --> PT["路径与布局<br/>runtime_paths.py"]
    CL --> HT["Host Tools<br/>host_tools.py"]

    RS --> NB["原生模块发现<br/>platform/native.py"]
    RA --> NB
    RA --> RB["运行时引导<br/>runtime_bootstrap.py"]

    NB --> W["Windows 实现<br/>_windows.py"]
    NB --> P["POSIX 实现<br/>_posix.py"]

    CL --> PV["预览窗口<br/>platform/preview.py"]
    PV --> WP["_windows_preview.py"]
    HT --> DXC["DXC / SPIR-V 工具<br/>dxc.py / host_tools.py"]

    RB --> RT["Runtime Manifest<br/>manifest.runtime.json"]
    PT --> RT

    NBM["Native Build Manifest<br/>native_build.json"] --> PR["打包脚本<br/>package_runtime.py"]
    PR --> RT
```

**图示来源**
- [platform/native.py:12-32](file://rdc_tool/platform/native.py#L12-L32)
- [platform/preview.py:1-57](file://rdc_tool/platform/preview.py#L1-L57)
- [platform/dxc.py:1-18](file://rdc_tool/platform/dxc.py#L1-L18)
- [core/render_service.py:1-60](file://rdc_tool/core/render_service.py#L1-L60)
- [runtime/renderdoc_api.py:1-40](file://rdc_tool/runtime/renderdoc_api.py#L1-L40)
- [runtime_paths.py:14-77](file://rdc_tool/runtime_paths.py#L14-L77)
- [host_tools.py:1-84](file://rdc_tool/host_tools.py#L1-L84)
- [runtime_bootstrap.py:1-65](file://rdc_tool/runtime_bootstrap.py#L1-L65)
- [scripts/package_runtime.py:1-80](file://scripts/package_runtime.py#L1-L80)
- [binaries/native_build.json:1-60](file://binaries/native_build.json#L1-L60)

**章节来源**
- [runtime_paths.py:14-106](file://rdc_tool/runtime_paths.py#L14-L106)
- [platform/native.py:12-32](file://rdc_tool/platform/native.py#L12-L32)
- [platform/preview.py:1-57](file://rdc_tool/platform/preview.py#L1-L57)
- [host_tools.py:1-84](file://rdc_tool/host_tools.py#L1-L84)
- [runtime_bootstrap.py:1-65](file://rdc_tool/runtime_bootstrap.py#L1-L65)

## 核心组件

本节按功能划分四个关键主题。

### 原生库加载抽象层

`platform/native.py` 本身并不感知 Windows、Linux 或 macOS，而是委托给 `platform.host.backend()`：

| API | 作用 | 关键行为 |
|---|---|---|
| `prepare_loader(native_library, binding_dir)` | 准备一个或多个 native 目录，使后续 `import renderdoc` 能解析到对应 native module | 记录 `prepared` 与 `errors` |
| `loaded_library_path(file_name)` | 返回运行时实际映射到的动态库路径 | 找不到返回 `None`，多个匹配或不可观察时抛 `OSError` |

Windows 和 POSIX 实现分别位于 `_windows.py` 与 `_posix.py`。这一设计确保上层只关心“loader report”和“真实映射路径”，而不依赖具体操作系统 API。

**章节来源**
- [platform/native.py:12-32](file://rdc_tool/platform/native.py#L12-L32)
- [platform/_windows.py:66-106](file://rdc_tool/platform/_windows.py#L66-L106)
- [platform/_posix.py:22-35](file://rdc_tool/platform/_posix.py#L22-L35)

### RenderDoc bootstrap 与绑定导入

`runtime_bootstrap.bootstrap_renderdoc_runtime` 是连接 layout 与原生命令的关键入口：

1. 通过 `binaries_root()` 与 `pymodules_dir()` 取得 runtime 目录。
2. 将 `pymodules_dir` 插入 `sys.path`。
3. 根据 `host_layout().native_library` 调用 `platform.native.prepare_loader`。
4. 如果请求探测，再尝试导入 `renderdoc`，并验证已加载 runtime identity。

这样，真正 import 原生的时刻是受控的、晚于 runtime 路径解析之后的。

**章节来源**
- [runtime_bootstrap.py:17-65](file://rdc_tool/runtime_bootstrap.py#L17-L65)
- [runtime_paths.py:90-106](file://rdc_tool/runtime_paths.py#L90-L106)
- [runtime_paths.py:32-77](file://rdc_tool/runtime_paths.py#L32-L77)

### Preview Window 契约

`platform/preview.py` 定义了一个 `PreviewWindow` Protocol 与 `PreviewWindowUnsupported`：

- `preview_window_supported()` 基于 `host.IS_WINDOWS` 判断。
- `create_preview_window(...)` 在非 Windows 环境抛出结构化错误。
- 真正创建窗口对象的行为由 `_windows_preview.PreviewWindowHost` 提供。
- 文档明确指出：headless observation 与 image export 不应依赖该模块。

**章节来源**
- [platform/preview.py:10-57](file://rdc_tool/platform/preview.py#L10-L57)
- [platform/_windows_preview.py:200-435](file://rdc_tool/platform/_windows_preview.py#L200-L435)

### DXC 与 SPIR-V 工具发现

DXC 打包逻辑位于打包脚本和 layout 中：layout 将 `dxc`、`dxcompiler.dll` 列为主机工具，打包脚本从 Microsoft DirectXShaderCompiler release zip 中提取固定版本。SPIR-V 工具 `spirv-as`、`spirv-dis` 也存在于 Windows layout 的 `host_tools` 映射中。

`host_tools.resolve_host_tool(name)` 负责最终路径解析；`platform/dxc.assemble_and_validate_dxil` 则委托给平台后端，当前 POSIIX 后端不支持 DXIL 汇编，返回错误。

**章节来源**
- [runtime_paths.py:45-77](file://rdc_tool/runtime_paths.py#L45-L77)
- [scripts/package_runtime.py:262-338](file://scripts/package_runtime.py#L262-L338)
- [host_tools.py:48-70](file://rdc_tool/host_tools.py#L48-L70)
- [platform/dxc.py:1-18](file://rdc_tool/platform/dxc.py#L1-L18)
- [platform/_posix.py:9-16](file://rdc_tool/platform/_posix.py#L9-L16)

## 系统架构总览

下图展示高层调用链：上层服务不直接操纵 Windows `AddDllDirectory` 或 Linux `/proc/self/maps`，而是走 native/preview/dxc 接口；这些接口再通过 platform backend 访问操作系统。

```mermaid
graph TB
    subgraph "上层服务"
        RSC["core.render_service<br/>纹理读取、readback、artifact"]
        RWAPI["runtime.renderdoc_api<br/>RenderDoc API 包装"]
        PREV["platform.preview<br/>预览窗口契约"]
    end

    subgraph "平台抽象层"
        PNATIVE["platform.native<br/>prepare_loader、mapped path"]
        PDXC["platform.dxc<br/>assemble_and_validate"]
        PHOST["platform._windows.py / _posix.py"]
        PWINPREV["platform._windows_preview.py"]
    end

    subgraph "运行时代码"
        RB["runtime_bootstrap<br/>bootstrap_renderdoc_runtime"]
        RPATH["runtime_paths<br/>HOST_LAYOUTS"]
        HT["host_tools"]
        MPKG["scripts.package_runtime<br/>打包与校验"]
    end

    subgraph "外部资源"
        RDL["renderdoc.dll / librenderdoc.so"]
        PYMOD["pymodules/renderdoc.pyd 或 .so"]
        DXC_BIN["DirectXShaderCompiler"]
        SPIRV["SPIR-V Tools"]
        MAN["native_build.json"]
    end

    RSC --> RB
    RWAPI --> RB
    PREV --> PHOST
    PREV --> PWINPREV
    RB --> PNATIVE
    PNATIVE --> PHOST
    RWAPI --> RPATH
    HT --> RPATH
    HT --> DXC_BIN
    HT --> SPIRV
    MPKG --> MAN
    MPKG --> RPATH
    PHOST --> RDL
    PHOST --> PYMOD
```

**图示来源**
- [core/render_service.py:1-60](file://rdc_tool/core/render_service.py#L1-L60)
- [runtime/renderdoc_api.py:1-40](file://rdc_tool/runtime/renderdoc_api.py#L1-L40)
- [platform/preview.py:10-57](file://rdc_tool/platform/preview.py#L10-L57)
- [platform/native.py:12-32](file://rdc_tool/platform/native.py#L12-L32)
- [platform/_windows.py:66-106](file://rdc_tool/platform/_windows.py#L66-L106)
- [platform/_posix.py:22-35](file://rdc_tool/platform/_posix.py#L22-L35)
- [runtime_paths.py:32-106](file://rdc_tool/runtime_paths.py#L32-L106)
- [host_tools.py:48-70](file://rdc_tool/host_tools.py#L48-L70)
- [scripts/package_runtime.py:200-338](file://scripts/package_runtime.py#L200-L338)

## 关键组件详解

### 原生库加载：Windows 与 Linux/macOS 的差异

#### Windows：`add_dll_directory` + PATH 兜底

Windows 实现 `prepare_loader` 的核心逻辑是：

1. 遍历 `native_library.parent` 与 `binding_dir`，对每个未登记目录调用 `os.add_dll_directory`。
2. 目录不存在时记录 `report.errors`。
3. 如果 native 目录不在现有 `PATH` 中，将其插入到 PATH 前面。
4. `loaded_library_path` 使用 `GetModuleHandleW` + `GetModuleFileNameW` 查询已加载映射。

这意味着在 Windows 上，RenderDoc DLL 与绑定模块所在目录会被显式加入 DLL search path，且会更新进程级 PATH 环境变量作为补充。

```mermaid
flowchart TD
    Start(["prepare_loader(native_library, binding_dir)"]) --> AddNative["登记 native_library.parent 的 DLL 搜索目录"]
    AddNative --> AddBinding["登记 binding_dir 的 DLL 搜索目录"]
    AddBinding --> CheckPath{"native 目录已在 PATH 前部?"}
    CheckPath -->|"否"| UpdatePath["将 native 目录追加到 PATH"]
    CheckPath -->|"是"| DoneWindows["完成 LoaderReport"]
    UpdatePath --> DoneWindows
```

**图示来源**
- [platform/_windows.py:66-106](file://rdc_tool/platform/_windows.py#L66-L106)

#### Linux/macOS：禁止预加载，让绑定自己的 RUNPATH 决定

POSIX 实现明确说明：不能在 Python binding 导入之前预先加载 `librenderdoc.so`，否则 RenderDoc 的构造函数会在 replay marker 建立之前运行，可能安装 capture hook，导致 replay 崩溃。因此：

- Linux/macOS 不注册动态库搜索路径。
- 只要 native_library 文件存在且 binding_dir 存在，就记录一条 prepared 日志。
- `loaded_library_path` 扫描 `/proc/self/maps`，如果同名库映射到多个路径，抛出歧义错误。

```mermaid
flowchart TD
    Start(["prepare_loader(...) on POSIX"]) --> CheckLib{"native_library 是文件?"}
    CheckLib -->|"否"| ErrLib["记录 missing native library"]
    CheckLib -->|"是"| CheckDir{"binding_dir 是目录?"}
    CheckDir -->|"否"| ErrDir["记录 missing directory"]
    CheckDir -->|"是"| Record["记录 resolved native_library"]
    ErrLib --> DonePosix["返回 LoaderReport"]
    ErrDir --> DonePosix
    Record --> DonePosix
```

**图示来源**
- [platform/_posix.py:22-35](file://rdc_tool/platform/_posix.py#L22-L35)
- [platform/native.py:12-32](file://rdc_tool/platform/native.py#L12-L32)

**章节来源**
- [platform/_windows.py:66-106](file://rdc_tool/platform/_windows.py#L66-L106)
- [platform/_posix.py:22-35](file://rdc_tool/platform/_posix.py#L22-L35)
- [platform/native.py:12-32](file://rdc_tool/platform/native.py#L12-L32)

### RenderDoc DLL 与运行时边界

#### CLI/daemon/worker 的不同生命周期

- `core/render_service` 对 `renderdoc` 使用延迟导入 `_get_rd()`。只有在真实进入 RenderDoc readback/display 路径时才会触发导入，这样可以避免短命 CLI 进程在无 replay 上下文时被阻塞或失败。
- `runtime/renderdoc_api._get_rd()` 会先调用 `bootstrap_renderdoc_runtime(probe_import=False)`，再动态 import `renderdoc`。它不是启动时无条件导入。
- `runtime_bootstrap` 在首次 bootstrap 时增加 `pymodules_dir`，然后调用 `platform.native.prepare_loader`。
- `platform._windows.popen_options` 区分 daemon、worker 和 ADB 等进程的启动标志，确保 worker 输出不污染前台桌面，daemon 和 worker 处于合适的 process group/session。

```mermaid
sequenceDiagram
    participant CLI as "CLI 或 Daemon"
    participant WSB as "Worker / 子进程"
    participant BOOT as "bootstrap_renderdoc_runtime"
    participant NAT as "platform.native.prepare_loader"
    participant WIN as "_windows.py"
    participant RD as "renderdoc 模块"

    CLI->>WSB: "启动工作进程"
    WSB->>BOOT: "初始化 RenderDoc 运行时"
    BOOT->>NAT: "prepare_loader(renderdoc.dll/pymodules)"
    NAT->>WIN: "add_dll_directory / PATH 处理"
    WSB->>RD: "首次需要 RenderDoc API 时 import"
    RD-->>WSB: "绑定就绪后继续执行"
```

**图示来源**
- [core/render_service.py:39-62](file://rdc_tool/core/render_service.py#L39-L62)
- [runtime/renderdoc_api.py:23-40](file://rdc_tool/runtime/renderdoc_api.py#L23-L40)
- [runtime_bootstrap.py:44-65](file://rdc_tool/runtime_bootstrap.py#L44-L65)
- [platform/_windows.py:158-194](file://rdc_tool/platform/_windows.py#L158-L194)

#### 为什么不在短命 CLI 中随意加载原生模块

- 非 replay 场景通常不需要完整 RenderDoc API。
- 过早加载可能导致 RenderDoc capture hook 在不期望的阶段启用。
- Replay worker 和预览路径才保证绑定的生命周期合理。
- `runtime.identity` 检查可在 bootstrap 时报告“已加载 runtime 与配置不一致”。

**章节来源**
- [core/render_service.py:1-62](file://rdc_tool/core/render_service.py#L1-L62)
- [runtime/renderdoc_api.py:12-40](file://rdc_tool/runtime/renderdoc_api.py#L12-L40)
- [runtime_bootstrap.py:17-65](file://rdc_tool/runtime_bootstrap.py#L17-L65)
- [platform/_windows.py:158-194](file://rdc_tool/platform/_windows.py#L158-L194)

### Preview Geometry 与窗口预览

`platform/preview.py` 的公共 API 非常克制：

| 函数/类型 | Windows | 非 Windows |
|---|---|---|
| `preview_window_supported()` | 返回 True | 返回 False |
| `find_window_rect(title_prefix, title_fragment)` | 返回顶层可见窗口矩形或 None | 返回 None |
| `create_preview_window(...)` | 返回 `PreviewWindowHost` | 抛出 `PreviewWindowUnsupported` |

真正的 Win32 窗口逻辑由 `_windows_preview.PreviewWindowHost` 实现，包括窗口类注册、消息循环、尺寸变化回调和几何快照。它的失败路径会设置 `startup_error`，由 `start(timeout_s=...)` 以 `TimeoutError` 或 `RuntimeError` 传播。

```mermaid
sequenceDiagram
    participant Caller as "上层 UI 或测试"
    participant PREV as "platform.preview.create_preview_window"
    participant WIN as "_windows_preview.PreviewWindowHost"
    participant OS as "Win32 user32/kernel32"

    Caller->>PREV: "create_preview_window(title, on_closed)"
    alt "Windows"
        PREV->>WIN: "构造 PreviewWindowHost"
        WIN->>OS: "RegisterClassW / CreateWindowW"
        WIN->>OS: "消息循环与线程"
        OS-->>WIN: "WM_SIZE / WM_DESTROY"
        WIN-->>Caller: "HWND / start() 返回"
    else "非 Windows"
        PREV-->>Caller: "PreviewWindowUnsupported(host_target)"
    end
```

**图示来源**
- [platform/preview.py:31-57](file://rdc_tool/platform/preview.py#L31-L57)
- [platform/_windows_preview.py:110-170](file://rdc_tool/platform/_windows_preview.py#L110-L170)
- [platform/_windows_preview.py:200-260](file://rdc_tool/platform/_windows_preview.py#L200-L260)

对于 headless 主机或 CI 主机，正确的替代路径是：

- 不要创建预览窗口。
- 使用 `session.observe` 获取帧数据。
- 将 frame buffer 导出为 PNG 或其他图像格式。
- 只对图像结果做 diff、存储或上报。

**章节来源**
- [platform/preview.py:10-57](file://rdc_tool/platform/preview.py#L10-L57)
- [platform/_windows_preview.py:200-435](file://rdc_tool/platform/_windows_preview.py#L200-L435)

### DXC/SPIR-V 工具发现

Layout 中将 Windows 宿主工具的 dxl 相关二进制列为：

| 工具名 | Windows layout 路径 |
|---|---|
| `dxc` | `dxc/dxc.exe` |
| `dxcompiler` | `dxc/dxcompiler.dll` |
| `spirv_as` | `spirv-tools/spirv-as.exe` |
| `spirv_dis` | `spirv-tools/spirv-dis.exe` |

打包时，`_install_host_tools` 会：

1. 要求 provenance JSON 与 layout 的工具集合一致。
2. 复制 bundled_host_files。
3. 若 layout 包含 `dxc` 或 `dxcompiler`，则下载或解压固定的 DXC archive。
4. 校验 DXC SHA-256 为常量。
5. 把 DXC version、source_url、source_sha256、license_path 写入 bundled_tools manifest。

SPIR-V 工具随 layout 与 bundled_host_files 一起发布；POSIX 下没有 `platform.dxc.DXC` 的具体汇编实现。

```mermaid
flowchart TD
    A["安装或重建 Runtime"] --> B["读取 HOST_LAYOUTS.host_tools"]
    B --> C{"是否包含 dxc / dxcompiler?"}
    C -->|"否"| D["拷贝 adb / spirv-as / spirv-dis 及其 LICENSE"]
    C -->|"是"| E["校验或下载固定 DXC archive"]
    E --> F["提取 dxc.exe、dxcompiler.dll、LICENSE-LLVM.txt"]
    F --> G["写入 bundled_tools.manifest 元信息"]
    D --> H["写入 manifest.runtime.json 与校验清单"]
    G --> H
```

**图示来源**
- [runtime_paths.py:58-77](file://rdc_tool/runtime_paths.py#L58-L77)
- [scripts/package_runtime.py:262-338](file://scripts/package_runtime.py#L262-L338)
- [scripts/package_runtime.py:338-432](file://scripts/package_runtime.py#L338-L432)

**章节来源**
- [runtime_paths.py:45-77](file://rdc_tool/runtime_paths.py#L45-L77)
- [host_tools.py:10-30](file://rdc_tool/host_tools.py#L10-L30)
- [scripts/package_runtime.py:262-338](file://scripts/package_runtime.py#L262-L338)
- [platform/dxc.py:1-18](file://rdc_tool/platform/dxc.py#L1-L18)
- [platform/_posix.py:9-16](file://rdc_tool/platform/_posix.py#L9-L16)

### Host Layout 与包分发

`runtime_paths.HOST_LAYOUTS` 是安装位置的权威布局表。Windows x64 示例说明：

| 概念 | Windows x64 值 |
|---|---|
| `runtime_dir` | `binaries/windows/x64` |
| `native_library` | `renderdoc.dll` |
| `binding_module` | `pymodules/renderdoc.pyd` |
| Bundled Python executable | `python/python.exe` |
| Bundled stdlib | `python/Lib` |
| Site packages | `python/Lib/site-packages` |
| Extension modules | `python/DLLs` |
| Launcher | `bin/rdc-tool.cmd` |
| Host tools | adb、spirv-as、spirv-dis、dxc、dxcompiler |

`binaries/native_build.json` 与打包脚本的关系：

- native_build.json 中的 `inputs_sha256`、`outputs.sha256`、`outputs.size`、`runtime_files` 是构建收据。
- `package_runtime._host_runtime_inputs` 要求 staging 源文件中 `runtime_files` 与实际文件名集合完全一致。
- 每个 native file 都必须匹配 sha256。
- `assets owned` 清单只允许 native set、bundled tools、Python install files 和白名单，不允许编译临时文件。
- 最终 `manifest.runtime.json` 列出 runtime 目录内所有文件的 size 与 sha256。

```mermaid
flowchart TD
    SRC["原生源码树"] --> BR["native_build.json<br/>构建收据"]
    BR --> PKG["package_runtime.py<br/>_install_native_set"]
    SRC --> STAGE["staged binaries/<host>/"]
    PKG --> VERIFY["校验 outputs / runtime_files/sha256"]
    VERIFY --> ASSET["收集 owned files"]
    ASSET --> MAN["manifest.runtime.json"]
    MAN --> RUNTIME["安装后的 binaries/<host>"]
```

**图示来源**
- [runtime_paths.py:32-77](file://rdc_tool/runtime_paths.py#L32-L77)
- [binaries/native_build.json:1-60](file://binaries/native_build.json#L1-L60)
- [scripts/package_runtime.py:84-146](file://scripts/package_runtime.py#L84-L146)
- [scripts/package_runtime.py:146-200](file://scripts/package_runtime.py#L146-L200)
- [scripts/package_runtime.py:360-432](file://scripts/package_runtime.py#L360-L432)

另外，Windows 还附带 `renderdoc.json`，声明 Vulkan global layer 及捕获开关。这与 RDC-Tool 的工作方式不同——RDC-Tool 通过本地 RenderDoc runtime、replay 和 Python binding 进行调试，而不是依赖系统级 Vulkan 捕获层的环境变量。

**章节来源**
- [runtime_paths.py:32-106](file://rdc_tool/runtime_paths.py#L32-L106)
- [binaries/native_build.json:1-60](file://binaries/native_build.json#L1-L60)
- [scripts/package_runtime.py:84-146](file://scripts/package_runtime.py#L84-L146)
- [scripts/package_runtime.py:360-432](file://scripts/package_runtime.py#L360-L432)
- [binaries/windows/x64/renderdoc.json:1-48](file://binaries/windows/x64/renderdoc.json#L1-L48)

## 依赖关系分析

### 组件耦合图

```mermaid
classDiagram
    class HostLayout {
        +runtime_dir
        +native_library
        +binding_module
        +python
        +launcher
        +host_tools
        +host_tool_files
    }

    class PlatformNative {
        +prepare_loader(native_library, binding_dir)
        +loaded_library_path(file_name)
    }

    class WindowsImpl {
        +add_dll_directory
        +loaded_library_path_via_GetModuleHandleW
    }

    class PosixImpl {
        +no_preload_with_RUNPATH
        +loaded_library_path_via_maps
    }

    class Preview {
        +preview_window_supported()
        +create_preview_window()
    }

    class WindowsPreview {
        +PreviewWindowHost
        +window_class_registration
        +message_loop
    }

    class DxWrapper {
        +assemble_and_validate_dxil()
    }

    class RenderService {
        +lazy_renderdoc_import
        +texture_export_and_readback
    }

    class RuntimeBootstrap {
        +bootstrap_renderdoc_runtime()
    }

    class HostTools {
        +resolve_host_tool(name)
        +validate_bundled_host_tools()
    }

    HostLayout --> RuntimeBootstrap : "binary/runtime paths"
    PlatformNative --> WindowsImpl : "Windows"
    PlatformNative --> PosixImpl : "Linux/macOS"
    Preview --> WindowsPreview : "Windows only"
    DxWrapper --> PlatformNative : "delegates to backend"
    RenderService --> RuntimeBootstrap : "bootstrap before use"
    HostTools --> HostLayout : "host_tools mapping"
```

**图示来源**
- [runtime_paths.py:14-106](file://rdc_tool/runtime_paths.py#L14-L106)
- [platform/native.py:12-32](file://rdc_tool/platform/native.py#L12-L32)
- [platform/_windows.py:66-106](file://rdc_tool/platform/_windows.py#L66-L106)
- [platform/_posix.py:22-35](file://rdc_tool/platform/_posix.py#L22-L35)
- [platform/preview.py:10-57](file://rdc_tool/platform/preview.py#L10-L57)
- [platform/_windows_preview.py:200-435](file://rdc_tool/platform/_windows_preview.py#L200-L435)
- [platform/dxc.py:1-18](file://rdc_tool/platform/dxc.py#L1-L18)
- [core/render_service.py:39-62](file://rdc_tool/core/render_service.py#L39-L62)
- [runtime_bootstrap.py:44-65](file://rdc_tool/runtime_bootstrap.py#L44-L65)
- [host_tools.py:48-70](file://rdc_tool/host_tools.py#L48-L70)

### 潜在循环与间接依赖

- `platform/*` 尽量保持对上层无依赖，上层依赖 platform 抽象。
- `core/render_service` 依赖 `native_calls`、`renderdoc_status` 和延迟 renderdoc；它与 platform 间接耦合，通过 bootstrap/native。
- `runtime/renderdoc_api` 比 `core/render_service` 更靠近 bootstrap，但仍延迟导入 bind。
- `runtime_paths` 只依赖 host backend；它不构成循环。
- `host_tools` 依赖 `runtime_paths` 和 manifest，但不反向依赖 `platform.native`，避免了 tool 路径与 native library loader 强耦合。

目前没有明显循环依赖；主要耦合点是：

- 所有原生访问都经过 `platform/native.py`。
- 所有 runtime 路径都经过 `runtime_paths.py`。
- Docker/host 环境差异通过 `platform.host.backend()` 解耦。

**章节来源**
- [core/render_service.py:1-62](file://rdc_tool/core/render_service.py#L1-L62)
- [runtime/renderdoc_api.py:12-40](file://rdc_tool/runtime/renderdoc_api.py#L12-L40)
- [platform/native.py:12-32](file://rdc_tool/platform/native.py#L12-L32)
- [runtime_paths.py:14-30](file://rdc_tool/runtime_paths.py#L14-L30)
- [host_tools.py:1-30](file://rdc_tool/host_tools.py#L1-L30)

## 性能与安全注意事项

### 避免反复加载原生模块

- `core/render_service` 对 `_rd_module` 使用模块缓存，每次调用 `_get_rd()` 不会重复导入。
- `runtime/bootstrap` 只在 `bootstrap_renderdoc_runtime` 中添加 `pymodules_dir` 并调用 loader prepare，不应该在每个极短任务里重复初始化。
- POSIX 特别禁止预加载 native library，以避免 RenderDoc constructor 过早执行。

建议：

- 在 worker/preview/replay 生命周期开始时调用 bootstrap 一次。
- 不要在批量单帧短命令中重复 bootstrap。
- 测试中使用 mock 或 fake RenderDoc session，避免真实 native 加载开销。

### Windows DllSearchPath 与 PATH 的安全假设

Windows 实现有两个关键动作：

1. `os.add_dll_directory(directory)`：仅影响当前进程的新搜索顺序。
2. 如果 native 目录不在 PATH 中，会把 native_library.parent 追加到进程 PATH 环境变量。

这带来两点安全注意：

- Windows Vista+ 默认禁用 unsafe DLL search directory 机制，但 add_dll_directory 仍是进程级操作，并非全局用户账户级改动。不过 PATH 修改会影响同进程派生出的 child，例如 subprocess/Adb/ADB helper。
- 若安装包被篡改、恶意文件位于 native 目录或 PATH 前缀中，可能被优先加载。
- 因此应依赖 manifest.runtime.json 与 native_build.json 的哈希校验，避免运行未被认证的 binaries。

**章节来源**
- [platform/_windows.py:66-106](file://rdc_tool/platform/_windows.py#L66-L106)
- [platform/_posix.py:22-35](file://rdc_tool/platform/_posix.py#L22-L35)
- [core/render_service.py:39-62](file://rdc_tool/core/render_service.py#L39-L62)
- [scripts/package_runtime.py:338-432](file://scripts/package_runtime.py#L338-L432)

### 打包产物哈希一致性

`package_runtime.py` 对三部分做强约束：

| 部分 | 一致性检查 |
|---|---|
| Native set | 比较 staging files 与 native_build.json outputs 和 runtime_files |
| Bundled Python | 校验 interpreter archive pin、版本号、依赖锁 |
| Host tools | 校验 provenance、bundle 文件完整性与 manifest 中 sha256 |

此外：

- `validate_bundled_host_tools()` 校验 installed tools 是否在 manifest.runtime.json 中出现、大小和 hash 是否一致。
- `_owned_files` 拒绝白名单之外的文件；打包过程不能“跳过未知文件”。
- Android APK 与 native library 在 receipt 中也参与身份校验。

这意味着生产环境部署应使用通过 package_release/release_gate 流程产出的 runtime，而不是手动替换 `binaries/windows/x64` 下的文件。

**章节来源**
- [scripts/package_runtime.py:84-146](file://scripts/package_runtime.py#L84-L146)
- [scripts/package_runtime.py:200-252](file://scripts/package_runtime.py#L200-L252)
- [scripts/package_runtime.py:338-432](file://scripts/package_runtime.py#L338-L432)
- [host_tools.py:71-84](file://rdc_tool/host_tools.py#L71-L84)

## 故障排查指南

### “renderdoc Python 模块不可用”

常见原因：

1. `pymodules_dir` 没有进入 `sys.path`。
2. native library 或 binding_module 不在 runtime layout 指定位置。
3. `bootstrap_renderdoc_runtime` 未被正确调用。
4. `probe_import` 模式下已加载 runtime 与配置不一致。

排查步骤：

- 检查 `binaries_root()` 是否指向预期的 `binaries/windows/x64` 或 `binaries/linux/x64`。
- 确认 `pymodules/renderdoc.pyd` 或 `renderdoc.so` 存在。
- 确认 `native_library` 文件与 manifest.runtime.json 中的 entries 匹配。
- 查看 `RuntimeBootstrapResult.loader_errors` 与 `import_error`。

**章节来源**
- [runtime_bootstrap.py:23-65](file://rdc_tool/runtime_bootstrap.py#L23-L65)
- [core/render_service.py:39-62](file://rdc_tool/core/render_service.py#L39-L62)
- [runtime_paths.py:90-106](file://rdc_tool/runtime_paths.py#L90-L106)

### “PreviewWindowUnsupported”

含义：

- 当前宿主不是 Windows，或者 `host.IS_WINDOWS` 为假。
- 预览窗口是 host capability，不适用于 headless 服务器。

处理方式：

- 改用 headless observe + image export。
- 不要在 CI 中强制显示窗口。
- 如需测试预览逻辑，仅在有 GUI 的 Windows 环境运行该分支。

**章节来源**
- [platform/preview.py:18-57](file://rdc_tool/platform/preview.py#L18-L57)

### “无法找到 DXC 或 SPIR-V Tools”

可能原因：

- `host_layout().host_tools` 不包含该工具。
- 环境变量 `RDC_TOOL_DXC_TOOLS_PATH`、`RDC_TOOL_SPIRV_TOOLS_PATH` 指向无效目录或相对路径。
- 运行时缺少对应文件或 manifest 不完整。
- 非 Windows 上使用 DXC assembly；POSIX 后端直接报错。

处理方式：

- 对 Windows：确认 `binaries/windows/x64/dxc/dxc.exe` 与 `dxcompiler.dll` 存在。
- 对任何宿主：检查 `host_tools_status()` 与 `validate_bundled_host_tools()` 的输出。
- 对非 Windows：避免依赖 DXC，改用目标平台可用的 shader pipeline wrapper 或跳过该能力。
- 使用环境变量时，必须传入绝对路径。

**章节来源**
- [host_tools.py:10-70](file://rdc_tool/host_tools.py#L10-L70)
- [platform/dxc.py:1-18](file://rdc_tool/platform/dxc.py#L1-L18)
- [platform/_posix.py:9-16](file://rdc_tool/platform/_posix.py#L9-L16)
- [runtime_paths.py:58-77](file://rdc_tool/runtime_paths.py#L58-L77)

### “POSIX 下多个 RenderDoc 库被加载”

当多个 `librenderdoc.so` 或等价名称出现在 `/proc/self/maps` 时，`loaded_library_path` 会抛异常。这说明同一进程中存在重复或意外版本的 native library。

修复方向：

- 确保只安装一组 RDC-Tool runtime。
- 不要从另一个系统路径加载 RenderDoc。
- 清除 LD_LIBRARY_PATH 或 system-wide Vulkan layer 中与预期 runtime 冲突的旧版 RenderDoc。

**章节来源**
- [platform/_posix.py:36-47](file://rdc_tool/platform/_posix.py#L36-L47)

### “Runtime 目录包含不受拥有者管理的文件”

打包脚本在 `_owned_files` 中严格拒绝非 native、非 host tool、非 Python installed wheel 的文件。这会阻止未认证构建混入 runtime。

修复方向：

- 删除人工放入 `binaries/<host>` 的非受管文件。
- 不要通过符号链接污染运行时目录。
- 通过 `package_runtime.main()` 重新生成 manifest，或使用受信任 CI 流水线发布。

**章节来源**
- [scripts/package_runtime.py:338-432](file://scripts/package_runtime.py#L338-L432)

## 结论

RDC-Tool 对 RenderDoc 及其他 native 资源的访问采取了分阶段、分层的设计：

1. `runtime_paths.HOST_LAYOUTS` 规定安装后原生文件的位置。
2. `runtime_bootstrap` 谨慎地将 pymodules 添加到 sys.path，并通过 `platform.native.prepare_loader` 准备 loading。
3. Windows 显式添加 DLL search directory 与 PATH；Linux/macOS 依靠绑定自身的 RUNPATH，并在 POSIX 前端明确拒绝提前加载。
4. RenderDoc Python 绑定在真正需要 replay/visualize 的路径中才导入，减少 CLI 短命进程和无关路径上的副作用。
5. Preview window 是当前实现的 host capability，主要由 Windows 支持；headless 路径必须使用 observation 加图像导出。
6. DXC 与 SPIR-V Tools 来自 layout 与 manifest；打包脚本校验其来源、hash 和 license。
7. `native_build.json` 与 `manifest.runtime.json` 共同保障 native bundle 的完整性。

部署和生产建议：

- 始终通过受信任 packaging/release 流程生成的 binaries。
- 避免在非 worker/review 进程中重复 bootstrap。
- 在非 Windows 环境关闭交互式 preview。
- 使用 `host_tools_status`、`validate_bundled_host_tools` 和 bootstrap report 做运行时健康检查。
- 不把不受信路径注入 Windows PATH 或 DLL search path。

## 附录：渲染服务调用时序

下面以纹理导出为例，展示 core/render_service 与 runtime/renderdoc_api 之间的典型调用序列。

```mermaid
sequenceDiagram
    participant Client as "调用方"
    participant RS as "render_service"
    participant RA as "renderdoc_api"
    participant BOOT as "bootstrap_renderdoc_runtime"
    participant PL as "platform.native.prepare_loader"
    participant RD as "renderdoc Python 模块"

    Client->>RS: "保存纹理/导出 format"
    RS->>RA: "_get_rd()"
    RA->>BOOT: "bootstrap(probe_import=False)"
    BOOT->>PL: "prepare_loader(renderdoc.dll/pymodules)"
    PL-->>BOOT: "LoaderReport"
    RA->>RD: "import renderdoc"
    RD-->>RA: "绑定对象"
    RA-->>RS: "RenderDoc API"
    RS-->>Client: "ArtifactRef / 导出状态"
```

**图示来源**
- [core/render_service.py:39-62](file://rdc_tool/core/render_service.py#L39-L62)
- [runtime/renderdoc_api.py:23-40](file://rdc_tool/runtime/renderdoc_api.py#L23-L40)
- [runtime_bootstrap.py:44-65](file://rdc_tool/runtime_bootstrap.py#L44-L65)
- [platform/native.py:12-32](file://rdc_tool/platform/native.py#L12-L32)