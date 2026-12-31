# 当前 Task 清单

本页只记录当前一轮工作的任务、依赖、状态与阻塞；已发布版本的事实见 [CHANGELOG](../CHANGELOG.md) 与 [发布说明](release-notes.md)，稳定规则见 [AGENTS.md](../AGENTS.md) 与 [ARCHITECTURE.md](../ARCHITECTURE.md)。更早几轮的记录在 Git 历史中。

## 本轮目标：GPU Tool 2.0

从 RenderDoc 单一来源的 CLI 扩展为多 backend 的 GPU 调试与性能工具：统一按 GPU 领域命名，RenderDoc、NVIDIA、Apple、Android、ARM 作为 backend 接入，新增确定性计算、带测量条件的 Metric、统一 Trace 与 Python SDK。

| Batch | 依赖 | 状态 | 交付与验收 |
|---|---|---|---|
| B0 真实回放环境与基线 | 无 | 通过 | Linux 候选从 `dde8822` 构建（源码摘要与发布回执一致），软件 Vulkan fixture 回放通过；多 pass 样例与 6 个错误变体已录制 |
| B1 改名与重新分层 | B0 | 通过 | 改名完成；分层由层级测试守护；`renderdoc` 与 `tools` 两个 worker 在候选上真实验证：分别终止一个，另一个的进程与会话不变，丢失的回放可关闭后重开 |
| B2 确定性计算 | B1 | 待验证 | Pass、Render Graph、资源版本、来源追溯、Capture Diff、Shader 指纹。Vulkan 在候选上真实验证：样例全部资源的版本与源码逐项一致，6 个错误变体各自只报出注入的差异，前后当前事件不变。D3D 的 load/store 名称、UAV 方向与指纹只用文本样本测试，需在 Windows 用真实 D3D11/D3D12 捕获核对 |
| B3 度量、设备与实验 | B1 | 待验证 | 测量条件、`metric.compare`、`device.*`、指定 GPU 回放、GPUPerfAPI/NvPerf 探测。lavapipe 上真实验证：能力矩阵逐项读取，timing 与管线统计可用，硬件 counter 明确为 unsupported；shader 替换实验的 invocation 数按预期变化，还原后与基线一致。NVIDIA、AMD、Intel 的 counter 枚举与多 GPU 选择需在真机核对 |
| B4 Python SDK 与 Native Access | B1 | 待验证 | `gpu_tool/sdk` 与 `gpu-tool run`：真实回放中异常与 Ctrl-C 后都已还原。`native.*` 与 `gpu-tool native`：发现、超时、取消都已测试，没有残留进程。回放 workload 在 lavapipe 上连续运行 60 秒：2214 帧，内存 232→237 MB，句柄 10 个不变，窗口画面正确，退出无残留。Windows 上的窗口与真实厂商程序需在真机核对 |
| B5 厂商 backend 与统一 Trace | B4 | 待执行 | Perfetto（Adreno/Mali）、Streamline、Nsight、Apple |
| B6 RenderDoc fork EID label | B0 | 待验证 | Vulkan/D3D12 回放按 EID 发 label，默认关闭。Vulkan 在 lavapipe 上用 API dump 确认 label 与 EID 一一对应；D3D12 只完成源码，需在 Windows 编译与核对 |
| B9 收口与交接 | 以上全部 | 待执行 | 全量门禁、文档同步、清理与本地交接 |

## 阻塞与已知差距

| 项 | 影响 | 解除条件 |
|---|---|---|
| 仓库内原生库早于 fork 的 `fb7885f` | 同时打开两个 Vulkan 捕获时，先打开的捕获读不到绑定，`graph.diff_captures` 会误报 | 从该提交或更新的同一冻结源码重建全部目标，见 [release-baseline](release-baseline.md) |
| Linux 正式产物 | 尚无 Linux 发行包 | 在 glibc 较老的构建环境中按 [release-baseline](release-baseline.md#linux-原生构建) 的配置构建，把 `linux-x64` 写入仓库共享回执，`package_runtime --host linux-x64` 与包校验 |
| Windows 捆绑依赖早于哈希锁 | 已提交的 Windows `python/` 中仍有 MCP 时代的多余包，`bundle == lock` 校验未启用 | 用 `package_runtime --host windows-x64` 按锁重建并启用该校验 |
| `.qoder/` wiki | 内容仍是改名前的，并使 Markdown health 失败 | 仓库所有者重新生成 |
