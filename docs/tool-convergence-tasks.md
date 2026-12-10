# 当前 Task 清单

本页只记录当前一轮工作的任务、依赖、状态与阻塞；已发布版本的事实见 [CHANGELOG](../CHANGELOG.md) 与 [发布说明](release-notes.md)，稳定规则见 [AGENTS.md](../AGENTS.md) 与 [ARCHITECTURE.md](../ARCHITECTURE.md)。状态取值：`待执行 / 执行中 / 待验证 / 通过 / 阻塞`。

## 本轮目标：修复 artifacts 浏览

| 任务 | 依赖 | 状态 | 交付与验收 |
|---|---|---|---|
| 真实复现与目录基线 | 无 | 通过 | 本地小型 Vulkan capture 的 live session 执行 `rdc-tool call rd.vfs.ls --args-file <args>`，参数为 `{"path":"/artifacts"}`；返回 `validation_error: rd.util.list_artifacts.session_id must have type string` |
| 转调与产物归属 | 真实复现 | 通过 | 四处缺省参数转调、全局及 session 列表、宿主 PNG 和内容寻址产物发现；目录冻结 |
| 定向测试与真实回放 | 转调与产物归属 | 通过 | 实际转调回归、两个 CLI 图片入口、真实 session 逐项验收通过；事件保持 11 |
| 全量门禁与清理 | 定向测试与真实回放 | 阻塞 | 全量测试 1431 passed、19 skipped、2 subtests passed；目录内容和指纹不变。Ruff 全仓仍有 2172 条既有诊断，修改未新增；Markdown 全量检查因 `.qoder` 既有 179 处缺 BOM 和 12 处断链失败，正式文档单独检查通过。自有 session、daemon 与临时目录已清理 |

## 上轮：拒绝请求的无副作用证明

| 任务 | 依赖 | 状态 | 交付与验收 |
|---|---|---|---|
| 事件路径与既有证明盘点 | 无 | 通过 | 核对 55 个事件寻址操作及共享调用路径；逐项结果和原始信封放入 PR |
| 产品修复前复现 | 无 | 通过 | 隔离的 Agent 生产执行路径中，无效 set_active 与 pipeline 均为 not_found、无证明、lease 隔离；原始 envelope 保留在 PR |
| Tool 证明与契约收敛 | 盘点、修复前复现 | 通过 | 操作入口共同核验回放和记录；事件、多事件及可提前检查的参数先校验；catalog、文档及 Windows 全量测试 1339 passed、12 skipped、2 subtests passed |
| Agent 消费与指南同步 | Tool 契约 | 通过 | 无效果判断与 category/错误码解耦；恢复另核验进程出生身份和 replacement；129 操作、catalog 与三份指南一致；门禁、RDC 测试和类型检查通过 |
| 实机复验、门禁与交付 | Tool、Agent 修改 | 通过 | PC 真实回放及独立 preview 验证通过；[Tool PR CI](https://github.com/haolange/RDC-Tool/actions/runs/44022509927) 的 Windows、Linux、doctor 和发行包验证通过 |

## 上轮：RDC-Agent 对接问题修复

| 任务 | 依赖 | 状态 | 交付与验收 |
|---|---|---|---|
| 旧 daemon 状态 | 无 | 通过 | 隔离样本覆盖进程、锁、资源、悬空登记和损坏状态；Agent 实际打开 PC capture 时安全退役无资源旧状态。原现场仍登记远程资源，保留原件 |
| 异常 worker 后清理 | 无 | 通过 | Android 实机受控终止自有 worker 后，产品隔离 lease，再清理 context、forward、helper、daemon 与 worker；独立的 helper 断连也触发产品隔离并完成清理。真实 native crash 尚未实测 |
| shader 产物字节 | 无 | 通过 | Android 实际 shader 产物与 artifact store 字节一致，Agent `read_file` 按内容 SHA-256 审计通过；隔离测试另覆盖 LF、CRLF 与非 ASCII |
| 错误分类 | 无 | 通过 | 对提交中的 36 处逐项核对；产品实测不存在的事件返回保全证明并保留 lease，未知结果继续隔离 |
| 集成验收与本地交付 | 上述任务 | 通过 | 最终 Windows 全量测试 1319 passed、12 skipped、2 subtests passed，pytest 缓存有 1 条写入警告；Agent 相关测试 131 passed、guide fingerprint 一致。干净源码提交 `61b4c51` 的正式 Windows 包通过源码门禁与完整包校验，SHA-256 为 `9dbf91d6752ce1a99b84cd7d9bad563a826ff4ece24c1ea29fc078db35fab314` |

错误分类核对：20 处是 catalog 路由不支持操作的兜底，另 3 处已被参数校验或更早的调试参数检查拦截。其余分支中，capture 缺失、事件索引未命中、表达式未找到和可提前确认的格式错误按实际阶段提供保全信息；图像依赖缺失是 capability 错误，当前 Agent 尚不将该类别的一般保全证明用于保留 lease。healthcheck 会触及文件、debug 超时可能已推进调试状态、Pixel History 可能已进入原生调用，均保留不确定分类；自动选择格式后才能判断的失败也不虚报前置保全。

实机边界：两次 Android 故障分别是受控终止自有 worker 与停止自有 helper 造成的远端断连，并非真实 native crash。设备配置哈希和属性未变；原始 capture 与既有 helper/forward 未修改。PC 节点测试在完成清理后因没有 Electron 窗口日志对象报错，已独立核实空登记和所属进程退出；shader 调用的节点测试误要求结果带 context 字段，但产物已生成，随后用产品 `read_file` 单独完成字节审计。

产品实测使用此前经正式校验的源码提交 `62fd738` 的隔离包；随后补充的损坏旧登记与不可读进程身份保护单独通过测试并重新正式打包。两包的实际运行文件只有 `daemon/client.py` 与 `platform/process.py` 不同，故不重复同条件实机操作。shader 源码产物与 store 的字节 SHA-256 均为 `9df46a8ce5b9d74384789c4bcb7ab629272c41eceae35568a32a56fcfbabae47`。

## 上轮：跨平台收敛与架构升级

把外部 Linux 适配 PR 引出的问题收敛为单一实现：`rdc_tool/platform/` 平台层、Linux x64 作为与 Windows 同策略的主机布局（本轮代码与工具链，正式产物下一轮）、运行时与 catalog 单一真源、`server_runtime.py` 按领域拆分、遗留与文档债务清零，并用测试门禁锁住。PR #3 已合并，Windows 与 Android 验收结果见下文；本轮不打 tag、不发布。

| 任务 | 依赖 | 状态 | 交付与验收 |
|---|---|---|---|
| C 预备 | — | 通过 | LFS filter 只对捆绑 Python 的 `.pyd`/`.exe` 关闭，blob 不变；`requires-python >=3.14`；删除未使用的 `gpu_live` marker |
| P 平台层 | C | 通过 | host/locks/process/ipc/native/preview 契约与 Windows/POSIX 原语；daemon HMAC 先于解码、IPC key 经 stdin、`endpoint` 取代 `pipe_name`；平台边界门禁与真实后端契约测试；CI 新增 ubuntu job |
| L 遗留清洗 | P | 通过 | 删除死模块与无读取配置；CLI 单入口；重复实现收一；删除 S3 模式与 encoding 静默回退 |
| R 拆分运行时 | L | 通过 | R1 catalog 单源、R3–R9 拆入 `rdc_tool/runtime/` 与分层门禁；R2 操作结果改为类型化 `Success`/`Failure`，`dispatch` 只接受类型化结果，JSON 字符串往返与形状嗅探已删除；本地全量测试与两 OS CI 通过 |
| I 运行库身份 | R | 通过 | `HOST_LAYOUTS`（windows-x64、linux-x64）；共享回执 `binaries/native_build.json`（`source.repository/revision`）；`local_replay_unsupported` |
| K 打包工具链 | I | 通过 | `package_runtime` 跨平台、钉住解释器与哈希锁依赖；按主机选择解释器的 launcher；按主机打包与校验 |
| T 测试分层 | K | 通过 | 单元测试用 fake renderdoc 在任意主机运行；`fixture_integration` 显式开启才运行，开启后不可回放即失败 |
| X Linux 候选 | T | 通过 | 从未修改的 fork `haolange/renderdoc@dde8822` 构建 `librenderdoc.so` 与 binding（`-include vector`，见 [release-baseline](release-baseline.md#linux-原生构建)），带 adb r36.0.2 与源码构建的 SPIRV-Tools v2026.4 组装候选。候选回执与仓库回执共用同一 `source`，doctor 报告 `linux-x64`、`android-arm32`、`android-arm64` 均为 `verified`（回执 sha256 `137638888bcd…`）；实际加载 `librenderdoc.so` `5b13dd58…`、`renderdoc.so` `4a860c0d…`，内嵌提交 dde8822、版本 1.48。原记的"lavapipe 上回放崩溃"已查明是 POSIX 预加载使 RenderDoc 按捕获目标初始化，Linux 布局改为 `lib/librenderdoc.so` 后修复（见 CHANGELOG）。2026-11-19 云端无 GPU 容器复验：同源重建的候选经 CLI 在 lavapipe 上打开 lavapipe 自录的 vkcube capture，事件树、像素值、Pixel History、SPIR-V 反汇编、最终输出图像与 SPIR-V 替换的 A-B-A（替换后像素归零，撤销后逐位复原）均通过，daemon 与 worker 退出。仓库 `vkcube.rdc` 录自 NVIDIA，lavapipe 以内存类型不匹配明确拒绝，跨厂商 capture 不可移植属预期 |
| G RDC-Agent 对齐 | R | 通过 | 分支 `claude/happy-einstein-n9rvui`：daemon 注册名 `rdc_tool_cli`，不再传 `RDC_TOOL_ROOT`；合并后主进程真实发现、只读调用与 guide catalog 指纹一致，详见下文 |
| D1 仓库卫生 | — | 通过 | 删除 `.qoder/`、`policy/` 与 `intermediate/` 占位；脚本与环境变量文档由测试守护 |
| D2 文档中文化 | D1 | 通过 | 全部文档中文叙述、保留 BOM；基线、配置、脚本、配对各只一处声明；`tool-reference.md` 中文生成；用户文档禁止写死工具总数 |
| D3 Task 与发布事实 | D2 | 通过 | 本页重写为当前清单；本轮变更写入 CHANGELOG 与发布说明 |
| D4 架构定稿与收口 | R2, D3 | 通过 | `ARCHITECTURE.md` 操作结果章节；CI action 升到 Node 24 版本；两 OS CI 通过；候选构建树、临时下载与测试输出已清理，无自有进程残留 |

## 阻塞与已知差距

| 项 | 影响 | 解除条件 |
|---|---|---|
| Linux 回放 fixture | 仓库两份 vkcube capture 录自 NVIDIA，不能在 lavapipe 或其他厂商驱动上回放，`fixture_integration` 在 Linux CI 上无可回放样本 | 需要时在目标驱动上录制同源 fixture（lavapipe 录制方法：Xvfb + 用户级隐式层注册 + `ExecuteAndInject` 后经 target control 触发），按 fixture 策略登记来源与哈希 |
| Linux 正式产物 | 尚无 Linux 发行包 | 下一轮：在 glibc 较老的构建环境中按 [release-baseline](release-baseline.md#linux-原生构建) 的配置构建，把 `linux-x64` 写入仓库共享回执，`package_runtime --host linux-x64` 与包校验 |
| Windows 捆绑依赖早于哈希锁 | 已提交的 Windows `python/` 中仍有 MCP 时代的多余包，`bundle == lock` 校验未启用 | 下一轮用 `package_runtime --host windows-x64` 按锁重建并启用该校验 |

## 2026-11-16 合并后验收

| 项 | 状态 | 结果 |
|---|---|---|
| PR 与 main CI | 通过 | PR #3 以 merge commit `a971e4b6fb30c76701ba56eedbe92159fa2f2aa0` 合入；PR [CI](https://github.com/haolange/RDC-Tool/actions/runs/43899238747) 与该 merge commit 的 [main CI](https://github.com/haolange/RDC-Tool/actions/runs/43900135329) 均通过 contract、linux、doctor-no-capture、release-package |
| Windows 测试与身份 | 通过 | Python 3.14 全量测试 1268 passed、12 skipped、2 subtests passed；catalog、tool-reference、Markdown health、identity 检查通过。doctor 的 native_build、windows-x64、android-arm32、android-arm64 均为 verified；catalog fingerprint 为 `05322468c3e39db23a671fdd20747d52b8db11e455979fbf2c6ba2e523254042` |
| Windows 真实回放与 preview | 通过 | 仓库 `vkcube.rdc`（Vulkan）和用户提供的 D3D12 capture 分别通过 CLI smoke；preview 修复后实际显示 Vulkan 画面，窗口关闭且所属 daemon/worker 退出。修复与回归测试在 PR 提交 `0391d50`，预览定向测试 32 项通过 |
| Android 远端 | 通过 | ADB 设备上复用已安装的匹配 arm64 helper，以 `WhiteHair.rdc` 完成 connect、ping 和显式 remote_id 的 open_replay；释放本轮回放、连接、helper 进程及 forward。设备实际画面呈现未验证，不以回放成功推断呈现 |
| RDC-Agent 真实发现 | 通过 | 隔离设置验证并应用合并后的安装，显示 1.1.2、129 操作；独立主进程真实回放验收中 list/describe 的指纹与快照一致，资源只读调用成功，原输入哈希不变，daemon/worker 退出。Agent 门禁及相关测试见其验收账本 |

Linux 候选的真实回放和 Linux 正式发行包仍按上表阻塞；Windows 捆绑依赖按锁重建仍属下一轮范围。
