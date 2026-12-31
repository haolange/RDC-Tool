# 发布基线 `Release Baseline`

本文是原生运行库身份、发布资格与交付规则的唯一权威。每次能力变更都要让仓库默认 `binaries/`、生成的 catalog、用户文档与 GPU Agent 消费契约保持一致；`intermediate/` 下的候选只用于隔离验证，不能代替正式打包使用的仓库运行库。

## 当前原生基线

| 项 | 值 |
|---|---|
| RenderDoc | **1.48**，源码 fork `https://github.com/haolange/renderdoc` 的 `dde88226a1cf8145edfe7094a67cbcdab6363d46`（= base `f6aff93…` 与 upstream `282b28b…` 的合并） |
| 已配对目标 | `windows-x64`（DLL/PYD）、`android-arm32`、`android-arm64`（helper APK） |
| 已支持主机布局 | `windows-x64`（`binaries/windows/x64`）、`linux-x64`（`binaries/linux/x64`，正式产物下一轮随同源构建加入）、`darwin-arm64`（`binaries/darwin/arm64`，没有 RenderDoc 后端，尚未发布也未在 macOS 真机验证） |

GPU Tool 不自动跟随上游每个版本；新运行库只有在完成同源配对打包、catalog 检查、测试与发布门禁后才成为基线。capture 格式兼容性遵循上游 RenderDoc。

## 运行库身份与能力范围

- `gpu_tool/core/definitions/` 是操作契约的唯一真源；`spec/tool_catalog.json` 与 `docs/tool-reference.md` 由它生成。catalog fingerprint 是能力身份，不能用包版本号代替。
- 每个主机运行目录下的 `manifest.runtime.json` 是该目录捆绑文件集与哈希的真源（含 `bundled_python`、`bundled_tools`）。
- Windows 主机工具打包固定 DXC `v1.9.2609` 官方 ZIP（SHA-256 `ad31b1fc8443175d204f77a611fdb3ef2ec42759bdc2f1167368de24a4a7e7f1`），可用 `--dxc-archive` 指定同一校验值的离线输入；只捆绑 `dxc.exe`、`dxcompiler.dll` 与 `LICENSE-LLVM.txt`，来源和许可写入运行清单。Linux 不捆绑 DXC。
- AMD GPUPerfAPI 固定为 `4.4.0.5`，取自 RenderDoc 官方插件归档（Windows `plugins.zip`，SHA-256 `8307588ced6287892b232a0d29422685335e4e1e0bf7bb7811c64c84e346c4ec`；Linux `plugins.tgz`，SHA-256 `9141af2e9c5a6e51068d0685d1c8ba504fc1d389229f7791bb172780b5c25b93`），由 `--counter-libraries` 引入。源码 fork 内置的是 4.0 头文件；GPUPerfAPI 的函数表只在尾部追加，Linux 上用 4.0 头文件对 4.4 库做函数表握手返回成功，AMD 真机上的 counter 读取仍待验证。当前已提交的 `binaries/` 尚未包含它，随下一次原生重建一并打包。
- `binaries/native_build.json` 是全目标共享的原生构建回执：一份冻结源码产出的所有目标都记录在这一份文件里。`gpu_tool.native.renderdoc.runtime_identity.native_manifest_status` 与 `gpu-tool --json doctor` 校验它；实际加载的模块路径与哈希是独立的运行时观察。
- “最新”指最近一次提交且所声明能力与捆绑运行库都通过必需检查的发布，不代表自动跟随上游 RenderDoc，也不代表支持所有 API、capture、驱动或设备。
- 能力或行为变更须同步仓库根 `binaries/` 默认运行集、生成的 catalog 与参考文档、受影响文档及 GPU Agent 消费集成。未受影响且已验证的组件可沿用已记录的身份与证据；本地候选或其他运行目录只是测试证据，不能在发布中代替根运行库。

## 原生构建回执

回执结构：

- `source`：字段必须恰好是 `repository`（https URL）、`revision`（被构建的 40 位提交）、`base_revision`、`upstream_revision`（40 位）与 `tree_sha256`（源码树摘要，64 位）。多余或缺失字段直接判为无效，打包工具同样拒绝而不是静默丢弃。
- `tree_sha256` 由 `python scripts/native_source_digest.py <源码检出>` 计算：对该提交 `git ls-tree -r` 的每个条目按路径排序，逐条哈希 `<路径>\0<blob 的 SHA256>\n`；不带 `--revision` 时要求工作区干净。2026-11-21 从干净的 `dde88226a1cf8145edfe7094a67cbcdab6363d46` 检出重建 Windows Release x64 DLL/PYD 与两个 Android helper，6035 个条目的摘要为 `20b5f0c88580b52166c94ddb59b7125e600297bb6e256a67f37368642797252b`。Android 版本号保持 149，两个 helper 的签名证书与原运行集一致；回执的各目标输入摘要与输出文件身份均按本次构建更新。
- `builds`：每个目标一项，目标名唯一且属于 `NATIVE_TARGETS`（带 RenderDoc 的主机布局 + `android-arm32`/`android-arm64`）。每项记录 `configuration`、`toolchain`、`inputs_sha256`（必须等于 `source.tree_sha256`）与 `outputs`。输出角色：主机目标为 `native_library` 与 `binding_module`（路径由主机布局决定，如 `binaries/linux/x64/lib/librenderdoc.so`），Android 为 `helper_apk`（另记录 APK 版本、signer 证书指纹、包内原生库 SHA256 与 ELF BuildID；读取证书指纹不代表已执行密码学验签）。主机目标还必须有完整 `runtime_files`，覆盖原生库、Vulkan layer JSON 与 `pymodules/` 全部文件（Windows 在运行目录根部，Linux 在 `lib/`）。

校验规则（存在即严格，缺席仅报告）：

- 列出的目标若其输出全部存在，则逐字节核对输出与 `runtime_files`，并要求 layer JSON 为合法对象；结果记为 `verified`。
- 列出的目标若输出全部缺席，记为 `absent`（例如 Windows 发行包里不含 Linux 运行库）；部分存在直接判为 `invalid`。
- 两个 Android helper 同时存在时，signer 证书与版本元数据必须一致。
- 场景按需要的目标集合判定资格：正式发布要求本主机目标加两个 Android helper；本地候选要求本主机目标加其回执配对的 helper，且只随包携带被配对的 helper，绝不混入其他源码树的产物。需要的目标未列出或缺席时状态为 `unavailable`（并给出 `missing_targets`）；任何已存在的字节与回执矛盾时为 `invalid`。worker 拒绝在 `invalid` 下启动，正式打包与发布验证只接受 `verified`。

## 没有 RenderDoc 的主机

RenderDoc 没有 macOS 版本。`darwin-arm64` 的运行目录只有捆绑 Python 与 adb，没有原生库、绑定和厂商计数库，不列入原生回执；`package_runtime.py` 在这台主机上拒绝 `--source` 与 `--counter-libraries`。它的发行包不携带回执与 Android helper（helper 只服务 RenderDoc 回放），打包、包校验与发布门禁不要求原生身份，其余检查照常执行，需要回放的入口以 `backend_unavailable` 为预期结果。doctor 的 `renderdoc.native_build` 与 `renderdoc.loaded_runtime` 报告 `not_applicable`。

## Linux 原生构建

Linux 主机布局的原生库与绑定从与其他目标相同的冻结源码构建，源码树不做任何修改：

| 项 | 值 |
|---|---|
| 源码 | 回执 `source.revision` 的干净检出（当前 dde8822），构建前后 `git status` 均为空 |
| 配置 | `cmake -G Ninja -DCMAKE_BUILD_TYPE=Release -DENABLE_QRENDERDOC=OFF -DENABLE_PYRENDERDOC=ON -DCMAKE_CXX_FLAGS="-include vector" -DPython3_EXECUTABLE=<捆绑解释器>/bin/python3.14 -DPython3_FIND_STRATEGY=LOCATION`。绑定必须对 `scripts/python-runtimes.json` 钉住的同一个解释器编译：RenderDoc 通过 `find_package(Python3)` 选择 Python，只认 `Python3_*` 变量，否则会拿到构建机上的其他 Python，产出的 `renderdoc.so` 在捆绑的 3.14 下导入即崩溃。构建后核对 `CMakeCache.txt` 中 `FIND_PACKAGE_MESSAGE_DETAILS_Python3` 指向该解释器 |
| `-include vector` | dde8822 的 `renderdoc/driver/vulkan/vk_pixelhistory.cpp` 用到 `std::vector` 却没有包含 `<vector>`。MSVC 与 Android NDK 的标准库会间接带入，现有 Windows 与 Android 产物就是这样构建出来的；GCC 的 libstdc++ 不会。用编译选项补齐而不改源码，Linux 产物与它们同属一个 revision，能写进同一份回执。下一次基线升级改动 fork 时，把这行 include 合入源码并删除该选项 |
| 自定义 SWIG | 构建会下载 `baldurk/swig` 标签 `renderdoc-modified-7` 的源码包；下载受限时用 `-DRENDERDOC_SWIG_PACKAGE=<本地 zip>` 指向同一标签的源码包 |
| 输出 | `lib/librenderdoc.so` 与 Vulkan layer `lib/renderdoc_capture.json`，以及 `pymodules/renderdoc.so`。绑定的 RUNPATH 是 `$ORIGIN/:$ORIGIN/../lib/`，原生库必须在 `lib/` 下由绑定作为依赖加载：先单独加载它会让 RenderDoc 按捕获目标初始化并在回放时崩溃；回执 `linux-x64` 项的 `toolchain` 记录 GCC、CMake、glibc、Python 与 `cxx_flags` |

正式产物还须在 glibc 较老的构建环境中按此配置构建，否则用户系统必须具备构建机的 glibc 版本。

## 原生运行库变更

修改 RenderDoc 或 helper 运行内容时，必须从同一份冻结源码构建，并通过同一份回执配对各主机的原生库与绑定（Windows DLL/PYD、Linux `.so`）以及两个 Android helper APK。主机运行文件清单必须覆盖完整原生集合（如 Windows 的 `renderdoc.dll`、`renderdoc.pyd`、`renderdoc.json` 与支持库）。禁止把单个库拷进旧集合、混用不同源码树的产物，或向 PATH、其他安装、SDK、上游二进制添加未经验证的 fallback。

声称运行时验收时，除仓库文件身份外还要记录实际加载或使用的 Python、绑定、原生库与 helper APK。构建元数据或磁盘哈希不能证明运行库已被加载、设备已呈现画面或某个 capture 受支持。签名密钥、构建输入、设备等外部条件缺失时，把对应验收记为阻塞或未验证，不得用候选、清单或本地构建冒充缺失的证据。

## 发布资格与交付

发行包按主机构建：`gpu-tool-<version>-<host_target>.zip` 的源码部分对所有主机相同，`binaries/` 只带本主机运行目录、两个 Android helper 与共享回执（没有 RenderDoc 的主机只带运行目录）；ZIP 记录每个文件的权限位，校验时按记录还原，launcher 与解释器保持可执行。正式发布打包使用干净的已提交检出与仓库根 `binaries/`。`python scripts/package_release.py` 要求原生回执 `verified`（没有 RenderDoc 的主机除外），运行源码/仓库运行库门禁，构建完整 ZIP，再校验暂存归档及其身份后才接受输出。脏源码、过期或不完整的运行库身份、包内容不匹配或任何检查失败都会拒绝；不得向包内单独拷贝二进制或混入早期构建产物。

必需的发布 CI 须通过全量测试、catalog/文档与源码门禁、正式打包和完整包校验，然后把校验过的 ZIP 与其 SHA256 作为 GitHub Actions artifact 上传。该 artifact 只是交接物：CI 不创建也不发布 GitHub Release。之后经授权的 Release 必须使用同一个已校验 ZIP 与校验和，CI 校验后不得重建、重打包或重组二进制。发布仍需明确授权。

本地 `--candidate-dir` 输出与 `--runtime-root` 只用于隔离验证：不得覆盖已有目标目录，且必须带有已验证的配对原生身份。通过候选检查不等于获得正式发布资格，也不能作为升级安装来源。

发布 smoke 证据直接经 bash 运行，命令与结果可见：

```bash
bash scripts/smoke_cli.sh --context release-smoke
bash scripts/smoke_cli.sh --rdc "C:/path/sample.rdc" --context release-smoke
```

smoke 入口写入 `intermediate/logs/smoke_cli.log`，`release_gate.py --require-smoke-reports` 要求其中含 `[smoke] PASS`。preview 几何证据单独记录。完整回放 smoke 使用显式 `.rdc` 样本；仓库内 fixture 仅供测试，不随发行包分发。smoke 证据不能代替包校验或设备呈现证据。
