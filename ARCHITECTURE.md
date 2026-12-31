# GPU Tool 架构

本文描述 `gpu-tool` 的分层、依赖方向和跨进程模型，是实现与评审的结构基准；行为契约见 [docs/public-contract.md](docs/public-contract.md)，会话生命周期见 [docs/session-model.md](docs/session-model.md)，发布与原生运行库身份见 [docs/release-baseline.md](docs/release-baseline.md)。

## 设计思路

GPU 数据来自多家厂商，接入层次各不相同：RenderDoc 只有动态库和 Python 绑定，NVIDIA 与 Apple 提供 CLI，Android 的计数器来自设备端服务。三条决定贯穿整个工程：

- **操作按 GPU 领域命名，厂商是操作的属性。** 参数与结果离开某个厂商仍然成立的能力进入领域 namespace（`event`、`resource`、`metric` 等），否则留在厂商 namespace（如 `renderdoc`）。厂商能力在第二家出现等价实现后再上移，上移时直接改名。
- **接入差异在 Native Access 层抹平。** 该层保留厂商自己的语义，可以脱离统一操作单独使用；统一模型只在它之上出现。
- **进程边界按“是否在进程内加载厂商动态库”划分。** 动态库会带来崩溃、线程亲和与全局状态，所以每个这样的库独占一个 worker；只启动子进程的接入方式共用 `tools` worker。

## 进程模型

```
gpu-tool（CLI 进程，短命；`gpu-tool run` 与 SDK 脚本进程存活到脚本结束）
  └─ daemon（每个 --daemon-context 一个，长驻；持有 owner lock 与 state 文件）
       ├─ renderdoc worker（加载 RenderDoc 原生库与 Python binding，持有回放会话）
       └─ tools worker（不加载任何厂商库：产物、context 记录、配置与外部工具）
```

- CLI 解析参数、发现 daemon（没有存活的 daemon 时经启动锁拉起一个）并转发请求，不加载 RenderDoc。Python SDK 是同样的客户端：CLI、batch 与 SDK 都经 `daemon/client.py` 的 `execute_operation` 发请求。
- daemon 拥有一个 context：它的 state 文件、IPC endpoint、owner lock 与各个 worker。worker 在第一次需要时启动，随 daemon 退出而退出。
- 哪个操作由哪个 worker 执行是静态的：操作定义的 `backends` 列出能实现它的 backend（为空表示不依赖任何 backend），`gpu_tool/backends/workers.py` 据此选择 worker。本机没有 RenderDoc 绑定时，不需要回放的操作仍由 `tools` worker 执行，其余在启动任何进程之前返回 `backend_unavailable`。
- 一个 context 同一时刻只执行一个操作，与它落在哪个 worker 无关：两个采集同时进行会互相污染测量。
- worker 互不影响：一个退出只隔离它持有的会话，另一个的进程与会话不变。两者通过持久化的 context 状态文件共享记录，各自在操作开始时读入被对方替换过的文件。
- 跨进程的存活与归属一律以进程身份 `(pid, birth)` 判断，见下文平台层。

一次操作请求的生命周期：

- CLI 把 `exec`（携带 `request_id`、`no_progress_ms` 与 `stream`）发给 daemon，并保持连接等待回复，不设总截止时间；daemon 在该连接上每 2 秒发送心跳，并按需转发 progress 与 native_call 帧。daemon 的 `(pid, birth)` 退出或心跳中断时 CLI 返回 `daemon_lost` / `daemon_unresponsive`。
- daemon 以一把执行锁串行化请求；排队的请求以 1 秒切片等待，期间可被取消。`cancel` 与只读的 `context_status` 不占用执行锁。
- worker 每收到一个帧，daemon 就把该请求的截止时间前移一个无进展预算；到期时 daemon 等待 worker 的 faulthandler 栈转储，终止 worker 进程树并确认退出；若它持有回放，回放被隔离为 `requires_restart`。worker 的 stdin 由独立线程读取，取消控制行不排在它所取消的请求之后。
- 预算与各控制期限只在 `gpu_tool/timeout_policy.py` 声明；daemon 与各 worker 的 stderr 写入各自有界轮转的日志。

## 分层与依赖方向

import 只能沿下表自上而下，`tests/test_runtime_layering.py` 逐模块检查：

| 层 | 模块 | 职责 | 不允许 |
|---|---|---|---|
| Public | `bin/gpu-tool*`、`cli/run_cli.py`、`gpu_tool/cli.py`、`gpu_tool/cli_batch.py`、`gpu_tool/cli_run.py`、`gpu_tool/cli_native.py`、`gpu_tool/sdk/` | 选择同安装的 Python，解析命令与运行脚本；CLI 输出 canonical JSON，SDK 把同一信封变为返回值与异常 | 业务逻辑；引用 `backends/`、`native/`、`host/`（`cli_native.py` 除外：它不经 daemon，直接把控制台交给厂商程序） |
| Daemon | `gpu_tool/daemon/` | context 所有权、IPC 服务、执行锁、看门狗与取消、worker 的启动和回收 | 除 `backends/workers.py` 声明外的任何厂商知识 |
| Backend | `gpu_tool/backends/` | 把操作翻译成原生调用，发布能力；每个 worker 的 runtime 与路由表也在这里 | 直接启动进程或加载动态库 |
| Native Access | `gpu_tool/native/<vendor>/` | 厂商原生语义：绑定访问、会话句柄、协议与文件格式 | 引用 `core/` 的统一模型 |
| Host | `gpu_tool/host/` | 承载 worker 的进程、帧协议、有界日志、身份记录；运行外部程序（`program.py`） | 知道具体厂商 |
| Core | `gpu_tool/core/` | 操作契约、分派、结果信封、context 记录、产物、发现 | 出现厂商类型或回放 controller |
| 基础 | `gpu_tool/computation/`、`gpu_tool/platform/` 与顶层模块 | 纯计算、操作系统差异、错误与转换、路径、进度、原生调用边界、预算 | 引用以上任何一层 |

运行时的调用方向与 import 方向不同。一次请求从 Public 到 Daemon，再到 Host 承载的 worker 进程；worker 加载 `WorkerSpec.module` 指定的 runtime，由 Core 的分派执行，经 Backend 的操作模块到 Native Access。Host 与 Core 因此不需要 import 上层：runtime 以模块名传入，操作模块由 runtime 的映射提供。

### Worker runtime

`gpu_tool/core/worker_runtime.py` 定义 worker 需要的全部：命名空间到操作模块的映射、启动与关闭、对外报告的身份、按能力拒绝操作、每次操作的作用域。每个 worker 实现一份：

| Worker | Runtime | 内容 |
|---|---|---|
| `renderdoc` | `gpu_tool/backends/renderdoc/worker.py` | 校验并加载 RenderDoc 绑定；操作前后检查所访问 controller 的 fatal 状态；同步 preview |
| `tools` | `gpu_tool/backends/tools.py` | 不需要回放的操作，包括所有运行外部程序的操作 |

启动、帧协议、取消、看门狗、栈转储、日志与回收由 `host/` 与 `daemon/` 实现一次，两个 worker 共用。接入一个必须在进程内加载的新厂商库，需要新增一份 runtime 与 `backends/workers.py` 中的一项登记；只提供 CLI 的厂商直接进入 `tools` worker。

### 厂商程序

厂商只提供命令行程序的能力，不重做一套 CLI，也不随 GPU Tool 分发：

- `native/programs.py` 登记每个程序的名字、支持的主机、默认安装位置与覆盖变量，负责查找；找不到时说明原因和怎样指定位置。厂商自带的 MCP 服务只登记入口，由 MCP 客户端连接。
- `host/program.py` 是运行外部程序的唯一位置：输出写入文件，有时间上限，超时与取消都结束整个进程树，运行期间报告进度。
- 三种用法共用这一层：统一操作（如 `trace.*`）在 backend 里把参数和结果翻译成共用模型；`native.run` 用厂商自己的参数运行并登记产物；`gpu-tool native <tool> -- <参数>` 直接把控制台交给它。
- 外部 profiler 不能附着到持有会话的 worker：多次采集会改变它的状态，也会互相污染。`native/renderdoc/replay_workload.py` 在独立进程里循环回放一个捕获并呈现窗口，作为 profiler 观察的应用；RenderDoc 支持时每个事件带 `EID:<n>` 标签，采集结果据此对应回事件。

### 操作的执行

`core/dispatch.py` 负责一次操作的完整执行：context 就绪、runtime 的拒绝检查、路由、canonical 结果、操作日志与进程身份。`core/routing.py` 按命名空间找到操作模块，并做参数校验与前置条件检查。

- 每个操作 namespace 是一个模块，暴露 `dispatch(action, args)`，处理的动作集合与 catalog 完全一致。不依赖 backend 的部分在 `core/operations/`，与 backend 有关但各 worker 相同的部分在 `backends/operations/`，RenderDoc 部分在 `backends/renderdoc/operations/`；后者处理需要回放的动作，其余转交前两者，互不重叠。
- `backends/renderdoc/` 中操作模块之外的是服务：回放访问与恢复、可视目标、远端会话、导出、像素历史、着色器值、VFS。服务不导入操作模块；VFS 读取需要重新进入完整执行流程时，在函数内显式导入 worker 的分派入口。
- 唯一允许的循环是回放服务组（`replay_access`、`session_recovery`、`shader_patches`、`truth_matrix`、`visual_target`）之间的互相恢复与探测。
- 模块之间以 `module.name` 引用，每个函数只存在于一个命名空间；测试替换一次即对所有调用方生效。可变的 RenderDoc 进程内状态只在 `backends/renderdoc/live_state.py`。
- 阻塞的原生工作只经 `gpu_tool/native_calls.py` 进入 replay executor：调用方的 context 变量随调用进入执行线程，名称变化或至多每 0.5 秒发送一个 native_call enter 帧、超过 1 秒的调用发送 exit 帧，取消先等待原生调用返回再生效。`tests/test_native_calls.py` 保证没有其他执行器入口。
- 每请求的上下文（进度 reporter、`RequestScope` 的 request id、trace id、预算与取消事件）在 `gpu_tool/progress.py` 中，各层都可读取；在单个原生调用内循环的代码（调试器步进、ADB 传输、远端 bootstrap）轮询其取消事件。

### 整帧分析

Pass、资源版本、来源追溯、Capture Diff 与 shader 指纹是确定性计算，不靠模型归纳。算法在 `gpu_tool/computation/`，只接收 `frame.py` 定义的普通数据（action、access、resource），不认识任何厂商类型；其他 backend 提供同样的数据就得到同样的图。RenderDoc 的取数在 `backends/renderdoc/frame_facts.py`，随回放句柄缓存，`event.list_passes` 与 `graph.*` 共用。

- 捕获记录说明一个事件绑定了哪些资源，但不说明读写绑定的实际方向，也不说明深度是否写入。先只用记录计算，它不移动回放；仍有疑问的访问再读取管线状态与 shader 代码，次数受 `max_state_events` 约束，读完恢复原事件。
- Pass 只由记录决定，因此无论解析到什么程度，同一捕获的 Pass index 不变。marker 只用来命名，不参与划分 API 与输出目标给出的边界。
- 每条结论带 `certainty`：`exact` 是 API 记录的操作，`derived` 由绑定状态或 shader 代码推出，`inferred` 是记录允许的最大范围，`unresolved` 表示无法判断。计算不把弱证据写成强结论，例如部分覆盖的写入总是保留“旧内容可能仍在”的边。
- shader 方向与指纹读取 SPIR-V 二进制，或 DXBC/DXIL 的反汇编文本。读取器不认识的代码让对应访问保持 `inferred`。

### 度量与设备

- `core/metrics.py` 与 `core/devices.py` 是所有 backend 共用的模型：指标带来源与跨厂商映射，测量带条件，能力带状态、原因和解锁步骤。读不到的字段一律为 `unknown`，不推测。
- Android 设备经 adb 读取，不需要 root，也不需要打开回放：驱动向 Perfetto 注册了什么数据源，就报告什么指标。
- `native/renderdoc/counters.py` 与 `gpus.py` 只表达 RenderDoc 自己的 counter 与 GPU；`backends/renderdoc/metrics.py` 与 `devices.py` 把它们翻译成共用模型。厂商计数库由 RenderDoc 加载，`source` 标明真实来源。
- 判断差异是否超过噪声由 `computation/measurement.py` 完成，只接收普通数据，因此任何 backend 的测量都用同一套条件校验与统计。

### 统一 trace

`trace.*` 把不同来源的记录变成同一种数据再查询：

- `computation/trace.py` 是共用模型。`Span` 是一段 GPU 工作，可以带捕获事件、pass、时间与自身指标；`Series` 是按时间采样的 counter。按事件、pass、片段或时间段汇总只在这里实现一次，不认识任何来源。
- 每个来源只负责翻译：RenderDoc 的逐事件测量在 `backends/renderdoc/traces.py`，Android 驱动的 Perfetto 记录在 `backends/android/traces.py`，Nsight 的导出表格在 `backends/nvidia/traces.py`。`core/traces.py` 负责保存、读取与登记产物。
- 工作对应到捕获事件只凭 `EID:<n>` 标签。来源没有标签时保留驱动自己的 render pass 与时间线，不按顺序或名称猜测。缺了什么写入 `gaps`。
- 格式没有公开文档的厂商输出不做推断：Nsight 表格只使用带标签的行与写明单位的列，列名原样保留；认不出时返回 `unrecognized_format` 并保留原始文件。
- 厂商独有的参数与结果留在 `nvidia.*`、`android.*`、`arm.*`、`apple.*`，它们的原始输出可以交给 `trace.load`。Streamline 与 Metal 的输出目前没有可靠的事件或时间对应，因此不接入 `trace.*`。

### 操作结果

每个操作返回 `envelope.Success` 或 `envelope.Failure`，两者在构造时就把值转成 JSON 安全的数据（`envelope.success(**data, meta=, projections=)`、`envelope.failure(message, code=, category=, details=)`，`capability_failure` 是 `category=capability` 的便捷形式）。`dispatch` 只做一次类型分派，生成 canonical envelope（`schema_version`、`ok`、`data`、`artifacts`、`error`、`meta`、`projections`）：

- `Success.data` 原样成为 `data`；`artifacts` 由 data 中的路径字段经 artifact publisher 发布；`meta` 不能覆盖 envelope 自己的 `trace_id`、`transport`、`duration_ms`。
- `Failure` 成为 `error`，`code` 必填，不存在默认错误码之外的猜测。
- 其他任何返回值都是 `internal_error`，不会被当作成功；envelope 字段名（`ok`、`data`、`error` 等）不能作为 data 字段。
- 操作之间组合时直接读取对方的 `Success.data` 或原样返回对方的 `Failure`，不解析字符串。

## 平台层

`gpu_tool/platform/` 是业务代码与操作系统之间唯一的接缝：每个契约只有一套共享逻辑，操作系统原语分别实现在 `_windows.py`、`_linux.py` 与 `_darwin.py`（窗口实现在 `_windows_preview.py` 与 `_x11_window.py`）。Linux 与 macOS 共用 `_posix.py` 中的文件锁、进程组与进程树终止；进程创建时间、僵尸状态、子进程枚举、常驻内存与已加载库的观察分别经 procfs（`_linux.py`）和 libproc/dyld（`_darwin.py`）读取。`tests/test_platform_boundary.py` 保证平台包之外不出现 `os.name`、`sys.platform`、`msvcrt`、`fcntl`、`ctypes`、`creationflags` 等主机判断。

| 契约 | 模块 | 语义 |
|---|---|---|
| 主机 | `host.py` | `host_target()`（如 `windows-x64`、`linux-x64`、`darwin-arm64`）；唯一读取操作系统信息的位置 |
| 锁 | `locks.py` | `path_lock`：进程内 mutex 与文件锁共用一个单调截止时间，文件锁只做非阻塞重试；`HeldLock`：进程生命周期内持有 |
| 进程 | `process.py` | `ProcessIdentity(pid, birth)` 与 `probe()`：PID 复用或僵尸为 `EXITED`，不可读为 `UNKNOWN`（既不证明退出也不授权终止）；`kill_tree` 先确认身份：领导独立进程组的 daemon 整组结束，同组内的 worker 先暂停自身与仍在同一 session 的后代、再从叶到根逐个复核身份后结束（Windows 为 `taskkill /T`）；`SpawnProfile` 决定 daemon、worker、工具的启动方式；`start_tool` 启动需要轮询的主机工具 |
| IPC | `ipc.py` | 本机 endpoint（Windows named pipe；POSIX 私有 0700 目录内的 Unix socket，路径须短于 104 字节），每个连接先完成 HMAC 认证再解码请求 |
| 原生加载 | `native.py` | 让确切的 RenderDoc 原生库可加载，并观察进程实际映射的文件 |
| preview | `preview.py` | 原生 preview 窗口是主机能力；无实现的主机返回结构化 `preview_unsupported_platform` |
| 呈现窗口 | `present_window.py` | 只用来呈现画面的窗口（Win32 或 X11）；没有桌面时明确不可用 |

Windows 的主机工具与父进程控制台分离，保留重定向的标准输出和标准错误。ADB 在部分后台控制台条件下会成功退出却产生空输出，分离启动使设备预检和传输使用同一套管道语义。

## 契约真源

`gpu_tool/core/definitions/` 是操作名称、参数、结果、前置条件与影响声明的唯一真源；`spec/tool_catalog.json` 与 `docs/tool-reference.md` 是生成物，生成与校验方式见 [docs/doc-governance.md](docs/doc-governance.md)。

## 主机布局与原生身份

`gpu_tool/runtime_paths.py` 的 `HOST_LAYOUTS` 为每个支持的主机（`windows-x64`、`linux-x64`、`darwin-arm64`）声明运行目录、原生库、Python 绑定、捆绑 Python、launcher 与主机工具；安装根目录就是 `gpu_tool` 包所在位置，运行路径一律由布局派生，不接受环境变量覆盖。未知主机以 `unsupported_host` 拒绝。

RenderDoc 没有 macOS 版本，`darwin-arm64` 布局的原生库与绑定为空，主机工具只有 adb。这台主机上只启动 `tools` worker，需要 RenderDoc 的操作一律返回 `backend_unavailable`；doctor 报告 `renderdoc.available=false` 及原因，不检查原生库、绑定与 Android helper，也不把它们的缺席算作安装损坏。

`binaries/native_build.json` 是全目标共享的原生构建回执，`gpu_tool/native/renderdoc/runtime_identity.py` 按“存在即严格、缺席仅报告”校验它，并独立观察进程实际加载的原生库与绑定。回执结构、目标集合与资格规则见 [docs/release-baseline.md](docs/release-baseline.md)。
