# 当前 Task 清单

本页只记录当前一轮工作的任务、依赖、状态与阻塞；已发布版本的事实见 [CHANGELOG](../CHANGELOG.md) 与 [发布说明](release-notes.md)，稳定规则见 [AGENTS.md](../AGENTS.md) 与 [ARCHITECTURE.md](../ARCHITECTURE.md)。更早几轮的记录在 Git 历史中。

## 本轮目标：GPU Tool 2.0

从 RenderDoc 单一来源的 CLI 扩展为多 backend 的 GPU 调试与性能工具：统一按 GPU 领域命名，RenderDoc、NVIDIA、Apple、Android、ARM 作为 backend 接入，新增确定性计算、带测量条件的 Metric、统一 Trace 与 Python SDK。

| Batch | 依赖 | 状态 | 交付与验收 |
|---|---|---|---|
| B0 真实回放环境与基线 | 无 | 通过 | Linux 候选从 `dde8822` 构建（源码摘要与发布回执一致），软件 Vulkan fixture 回放通过；多 pass 样例与 6 个错误变体已录制 |
| B1 改名与重新分层 | B0 | 通过 | 改名完成；分层由层级测试守护；`renderdoc` 与 `tools` 两个 worker 在候选上真实验证：分别终止一个，另一个的进程与会话不变，丢失的回放可关闭后重开 |
| B2 确定性计算 | B1 | 待验证 | Pass、Render Graph、资源版本、来源追溯、Capture Diff、Shader 指纹。Vulkan 在候选上真实验证：样例全部资源的版本与源码逐项一致，6 个错误变体各自只报出注入的差异，前后当前事件不变。顶点 buffer 与属性布局的对比没有带顶点 buffer 的样例，只有单元测试。D3D 的 load/store 名称、UAV 方向与指纹只用文本样本测试，需在 Windows 用真实 D3D11/D3D12 捕获核对，顺带用两个带顶点 buffer 的捕获核对布局差异 |
| B3 度量、设备与实验 | B1 | 待验证 | 测量条件、`metric.compare`、`device.*`、指定 GPU 回放、GPUPerfAPI/NvPerf 探测。lavapipe 上真实验证：能力矩阵逐项读取，timing 与管线统计可用，硬件 counter 明确为 unsupported；shader 替换实验的 invocation 数按预期变化，还原后与基线一致。NVIDIA、AMD、Intel 的 counter 枚举与多 GPU 选择需在真机核对 |
| B4 Python SDK 与 Native Access | B1 | 待验证 | `gpu_tool/sdk` 与 `gpu-tool run`：真实回放中异常与 Ctrl-C 后都已还原。`native.*` 与 `gpu-tool native`：发现、超时、取消都已测试，没有残留进程。回放 workload 在 lavapipe 上连续运行 60 秒：2214 帧，内存 232→237 MB，句柄 10 个不变，窗口画面正确，退出无残留。Windows 上的窗口与真实厂商程序需在真机核对 |
| B5 厂商 backend 与统一 Trace | B4 | 待验证 | `trace.*` 在候选上真实验证：RenderDoc 逐 pass 的 invocation 数与样例源码一致，RenderDoc 与 Perfetto 的查询结果同构，前后当前事件不变。Perfetto 解析用官方 protobuf 类写出的 trace 核对。Nsight 用替身 `ngfx` 走通“启动回放进程 → 导出 → 按 EID 归因”。`darwin-arm64` 布局与平台层只有单元测试。所有厂商程序、真机驱动与 macOS 均未运行过，见下文未验证假设 |
| B6 RenderDoc fork EID label | B0 | 待验证 | Vulkan/D3D12 回放按 EID 发 label，默认关闭。Vulkan 在 lavapipe 上用 API dump 确认 label 与 EID 一一对应；D3D12 只完成源码，需在 Windows 编译与核对 |
| B9 收口与交接 | 以上全部 | 待验证 | Linux 上全量单测、真实回放集成与文档门禁通过；全部观察类操作的返回字段按真实回放核对。Windows、macOS 与 Android 真机按下文逐项核对，原生库重建后替换 `binaries/` |

## 未验证假设

以下结论来自厂商文档或头文件，本轮没有对应的硬件或系统。先在目标机器运行 `bin/gpu-tool run scripts/probe_native_tools.py --output probe --capture <可回放的捕获>`，它会录下大部分所需输出。不符时改右列的文件，再把脱敏后的样本加入 `tests/fixtures/`。

| 假设 | 怎样验证 | 预期 | 不符时修改 |
|---|---|---|---|
| Nsight 能 trace 回放进程 | Windows + RTX：`gpu-tool call nvidia.collect_gpu_trace --args-json '{"session_id":"…"}'` | 返回 `replay.event_labels=true` 与非空 `tables`。若 GPU Trace 拒绝该进程，NVIDIA 改以 NvPerf 逐事件 counter 为主，Nsight 只用于 `application` | `native/nsight/gpu_trace.py`、`backends/nvidia/traces.py` |
| auto-export 的表格含 `EID:<n>` 标签与写明单位的耗时列 | 同上，再 `trace.collect source=nsight` 与 `trace.query group_by=event` | `labelled_events` 等于捕获的 draw/dispatch/copy 数；没有 `no_durations` | `backends/nvidia/traces.py` 的列识别 |
| Linux 上 `ngfx --platform` 的值为 `Linux (x86_64)` | `gpu-tool native ngfx -- --help-all` | 帮助列出该值 | `native/nsight/gpu_trace.py` |
| D3D12 的 `EID:<n>` 标签与事件编号一致 | 用含 `fb7885f` 的原生库回放 D3D12 捕获，PIX 导出事件列表后与 `event.get_action_tree` 对照 | 逐一对应，含 ExecuteIndirect 的每个子 draw | fork 的 `d3d12_replay` 侧 |
| 厂商计数库放在 [install.md](install.md#厂商计数库) 所述位置即可启用硬件 counter | NVIDIA、AMD、Intel 各开一个本机录制的捕获，`device.get_capabilities` 与 `metric.list` | `hardware_counters` 为 `available`，`source` 为 `nvperf`、`gpuperfapi`、`vk_khr_performance_query` | `backends/renderdoc/devices.py`、`runtime_paths.py` 的 `counter_libraries` |
| AMD 与 Intel counter 的分组名能归入统一分类 | `metric.list` 中 `category` 为空的条目 | 少数专有项之外都有分类 | `backends/renderdoc/metrics.py` 的 `_GPUPERFAPI_GROUPS` 与 `_vendor_category` |
| 同一主机多 GPU 时 `options.device_id` 选中指定的 GPU | 双卡机器上分别以两个 id 打开同一捕获 | `device.get_capabilities` 的 `device.name` 与所选一致 | `native/renderdoc/gpus.py` |
| Adreno 650/740 与 Mali-G710 的驱动向 Perfetto 注册 GPU 数据源（未 root） | `android.list_gpu_data_sources` | 有 `gpu.counters*`；render stage 视驱动而定。没有注册时返回 `gpu_tracing_unavailable`，不算缺陷 | `native/perfetto/service.py` 的名称匹配 |
| 回放应用的 `EID` 标签进入驱动的 render stage | Android 回放上 `trace.collect`，再查 `labelled_events` | 大于 0；否则只能按驱动的 render pass 与时间段归因，`gaps` 会说明 | `native/renderdoc/remote_bootstrap.py`、`backends/android/traces.py` |
| `streamline_me.py` 位于 `<安装>/streamline/bin/android/`，且 headless 输出为 zip | Mali 设备上 `arm.collect_streamline`，再 `arm.report_streamline` | 返回 CSV 表格 | `native/streamline/__init__.py` |
| `gpudebug`、`metalperftrace` 的参数与 Apple 文档一致 | M3 Max：探针加 `--gputrace <本机录制的 .gputrace>` | `apple.*` 都有输出 | `native/metal/__init__.py` |
| macOS 的 `proc_bsdinfo`、`proc_taskinfo` 布局与错误码 | M3 Max：`python -m pytest tests/test_platform_process.py tests/test_platform_darwin.py tests/test_platform_native.py` | 全部通过 | `platform/_darwin.py` |
| macOS 的 IPC socket 路径短于 104 字节，bash 3.2 能运行 launcher | `bin/gpu-tool --json doctor`，再 `daemon start`、`daemon status`、`daemon stop` | doctor 的 `renderdoc.available=false`，其余通过；daemon 正常启停 | `platform/ipc.py`、`bin/gpu-tool` |

## 阻塞与已知差距

| 项 | 影响 | 解除条件 |
|---|---|---|
| 仓库内原生库早于 fork 的 `fb7885f` | 同时打开两个 Vulkan 捕获时，先打开的捕获读不到绑定，`graph.diff_captures` 会误报 | 从该提交或更新的同一冻结源码重建全部目标，见 [release-baseline](release-baseline.md) |
| Linux 正式产物 | 尚无 Linux 发行包 | 在 glibc 较老的构建环境中按 [release-baseline](release-baseline.md#linux-原生构建) 的配置构建，把 `linux-x64` 写入仓库共享回执，`package_runtime --host linux-x64` 与包校验 |
| Windows 捆绑依赖早于哈希锁 | 已提交的 Windows `python/` 中仍有 MCP 时代的多余包，`bundle == lock` 校验未启用 | 用 `package_runtime --host windows-x64` 按锁重建并启用该校验 |
| 仓库内 AMD 计数库 | 发行目录尚不含 GPUPerfAPI，AMD GPU 只有 timing 与管线统计 | 下一次本地重建时运行 `package_runtime.py --counter-libraries`，与原生库一起提交 |
| `.qoder/` wiki | 内容仍是改名前的，并使 Markdown health 失败 | 仓库所有者重新生成 |
