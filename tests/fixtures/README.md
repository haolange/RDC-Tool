# `tests/fixtures/`

本目录存放仅供仓库测试使用的小型公开 `.rdc` capture。

当前 fixture：

| 文件 | 大小（字节） | SHA256 | 来源 |
| --- | ---: | --- | --- |
| `vkcube.rdc` | 75478 | `00797a27e6316a0cf4369327f9db30a21635fa757673b3f9712af07989145ba8` | 上游 rdc-cli 项目 `tests/fixtures/vkcube.rdc` |
| `vkcube_validation.rdc` | 65913 | `c50cd1e7c29241c64fd33faf07cb35e802f9dc85692a8512aa36db01c956b385` | 上游 rdc-cli 项目 `tests/fixtures/vkcube_validation.rdc` |
| `vkcube_lavapipe.rdc` | 154267 | `c62edae0ac451484ca651c88741e37dc011abaddbcb18f7aded0fd284a909cb6` | Khronos Vulkan-Tools 的 `vkcube` 在 Mesa lavapipe 上运行，用本仓库钉住的 RenderDoc fork（`dde8822`）录制 |
| `multipass_good.rdc` | 397957 | `9c05e520ffba9ed897524f64d03d7ebfff59ed1270ed004607b2ded076f98d76` | 本仓库样例 [`multipass/`](multipass/)：基准帧，无缺陷 |
| `multipass_wrong_texture.rdc` | 393309 | `850c89bb752f4660e003bdd15a564818a94528184f290ac2fdd2fa4edd287d03` | 本仓库样例 [`multipass/`](multipass/)：cube_a 绑定了 `tex_ground` |
| `multipass_nan.rdc` | 295445 | `15888fc683dd2c67219e398873b339f201d746a1100b82c0da408af579b3755e` | 本仓库样例 [`multipass/`](multipass/)：Lighting 在 cube_b 上部写出 NaN |
| `multipass_wrong_blend.rdc` | 402596 | `37a0a6dd3c448fc2e6fdb12329bcb31d6e541a81db259591eba694cd827398c0` | 本仓库样例 [`multipass/`](multipass/)：Transparent 使用 ONE / ONE 混合 |
| `multipass_redundant_pass.rdc` | 531272 | `2f562c124302190c78aca48bb26de5254910a81fa0461cd91092c069e0c9c761` | 本仓库样例 [`multipass/`](multipass/)：多出结果无人读取的 DebugBlur pass |
| `multipass_overdraw.rdc` | 404914 | `f10bdaa62cefa6b1d5b3840921ecfdf68c29adcbe7755781c41f501b1bfa2907` | 本仓库样例 [`multipass/`](multipass/)：Transparent 画 32 个重叠实例 |
| `multipass_no_labels.rdc` | 396269 | `6bcca2d6cb7aa673130a6346a47bc4ac4319375f4fcf42edf6103572502575c6` | 本仓库样例 [`multipass/`](multipass/)：与 good 相同但没有 debug label 和对象名 |

每个 capture 只能在与录制驱动兼容的设备上回放：前两个由 NVIDIA Vulkan 驱动录制，标为 `nvidia-vulkan`；`vkcube_lavapipe.rdc` 录自 Mesa lavapipe，标为 `software-vulkan`，已在 lavapipe 与 Windows SwiftShader 上回放，其他 Vulkan 实现可能因内存要求不同而拒绝。`multipass_*.rdc` 同样录自 lavapipe、标为 `software-vulkan`，目前只在 lavapipe 上回放过。`fixtures.json` 是机器可读清单，测试按 `device`、大小与哈希选择输入。新增 capture 时同时更新本表与 `fixtures.json`；复制第三方资产时还要更新 `THIRD_PARTY_NOTICES.md`。

`perfetto/` 是 Android GPU trace 的样本：`labelled.pftrace`（驱动给出 `EID:<n>` 标签与多级 render stage）、`indexed.pftrace`（通过 interned 描述引用 stage 与 counter）和 `service_state.pb`（设备报告的数据源）。它们不来自真机，由 [`perfetto/generate.py`](perfetto/generate.py) 用 PyPI 包 `perfetto` 中的官方 protobuf 类写出，用来核对本库自己的最小解析器；数值是任意选定的。修改时在装有 `perfetto` 与 `protobuf` 的 Python 中运行该脚本。

规则：

- 只允许来源与许可证明确的小型公开 capture。
- 不要把开发者本地、私有、客户或大体积的 `.rdc` 文件复制进本仓库。
- 不要在源码、文档、测试或发行元数据中写入开发者机器上的 capture 绝对路径。
- 这些 fixture 只用于测试，不得进入发行包。
- 复制的 MIT 资产的署名记录在 [THIRD_PARTY_NOTICES.md](../../THIRD_PARTY_NOTICES.md)。

用途：

- 确定性的仓库测试。
- 需显式开启的真实回放测试：经被测安装自己的 launcher 打开这两个 capture，读取 action tree 与管线，执行无窗口观察后关闭回放，并清理 context 与 daemon。`--fixture-root` 默认是当前仓库；未开启时测试跳过，开启后安装无法本地回放即判为失败。

```bash
python -m pytest tests/test_fixture_integration.py --fixture-integration --fixture-root <installation>
```

默认选择 `nvidia-vulkan`；使用已确认兼容的软件 Vulkan 驱动时传入 `--fixture-devices software-vulkan`，只回放该类 capture。

### 重录 `vkcube_lavapipe.rdc`

在 Linux 上按 [release-baseline.md](../../docs/release-baseline.md#linux-原生构建) 构建原生库与绑定后：

1. 安装 `vulkan-tools`（提供 `vkcube`）与 Mesa lavapipe，确认 `VK_ICD_FILENAMES` 指向 lavapipe 的 ICD JSON，并 `unset VK_DRIVER_FILES`，避免系统驱动抢先。
2. 在 Xvfb 中运行（`xvfb-run -a`），用构建出的 Python 绑定执行：`renderdoc.ExecuteAndInject("/usr/bin/vkcube", <工作目录>, "--c 3000", [VK_ICD_FILENAMES=<lavapipe ICD>], <输出前缀>, CaptureOptions(), False)`，再以 `CreateTargetControl` 连接，等待约 3 秒后 `TriggerCapture(1)`，从 `NewCapture` 消息取得路径。
3. 用同一绑定回放核对：6 个 action、draw 位于 EID 11、渲染目标 500×500 `B8G8R8A8_UNORM`、中心像素可读；再按上表更新大小与 SHA256。

### `multipass` 样例

`multipass/` 是本仓库自己编写的无窗口 Vulkan 多 pass 帧（LightCull、Shadow、GBuffer、Lighting、Transparent、Bloom、Composite、HistoryCopy、Readback），结构固定，供 render graph、资源版本、来源追踪、capture 差异与基准类功能做对照。预热 3 帧后经应用内 API 录制第 4 帧，所以 `history` 带有上一帧内容。[`multipass/expected.json`](multipass/expected.json) 按源码手写：pass 顺序、各资源版本的写入者与读取者、每个缺陷变体注入的差异；其中只有 `event_ids` 和 `measured_*` 字段来自回放。改动样例时必须同步改它。

capture 只保留被引用的资源，因此 `wrong_texture` 中没有 `tex_cube_a`。嵌入的 shader 源码是预处理后的文本，不含注释和其他变体的分支，避免从源码直接读出缺陷。

重录需要 g++、`libvulkan-dev`、`glslangValidator`、`spirv-val`、Vulkan validation layers、Mesa lavapipe 和本仓库钉住的 RenderDoc 构建。设置下列变量后运行脚本，它会编译样例、对全部变体做含同步检查的 validation、录制、用 Zstandard 重新保存、回放打印核对数值，最后打印大小与 SHA256（据此更新上表和 `fixtures.json`）：

```bash
export RENDERDOC_LIB_DIR=<librenderdoc.so 与 renderdoc.so 所在目录>
export RENDERDOCCMD=<同一构建的 renderdoccmd>
export RENDERDOC_APP_INCLUDE=<renderdoc_app.h 所在目录>
export PYTHON=<与绑定匹配的解释器>
export VK_ICD_FILENAMES=<lavapipe ICD JSON>
bash tests/fixtures/multipass/run.sh
```

有真实 RenderDoc 运行库或设备时，完整的本地或 Android 远端 smoke 仍可以向 CLI smoke 命令传入显式的外部 capture 路径：

```bash
bash scripts/smoke_cli.sh --rdc "C:/path/sample.rdc" --context cli-smoke
```
