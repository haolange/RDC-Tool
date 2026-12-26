## 1. 使用的系统与工具链

项目采用「Python 包 + Python 脚本驱动」的混合构建模式，没有 Makefile/Gradle/CMake 作为主入口：

- **打包后端**：`setuptools.build_meta`（见 `pyproject.toml`），通过 `[project.scripts]` 暴露 `rdc-tool = rdc_tool.cli:main`。
- **测试**：`pytest`，配置文件在 `pyproject.toml` 中声明，默认运行 `tests/`。
- **CI**：GitHub Actions `.github/workflows/ci.yml`，同时跑 in `windows-latest` 与 `ubuntu-latest`（Python 3.14）。
- **原生依赖**：RenderDoc C++ 二进制、Android APK、DXC/dxc 等预编译产物直接归档于 `binaries/`，由 `binaries/native_build.json` 声明来源与 SHA256。
- **运行时 Python 分发**：内置完整 Python 3.14 解释器（`binaries/windows/x64/python/`）、pymodules 以及 `manifest.runtime.json`。
- **安装引导**：Windows 下使用 `install.cmd` → `scripts/rdc_tool_install.ps1`，Linux/Mac 无对应安装器；CLI 可直接通过 `python -m rdc_tool` 或包内 `cli/run_cli.py`。

## 2. 核心文件

| 角色 | 路径 | 说明 |
|---|---|---|
| 包清单 | `pyproject.toml` | setuptools 配置、版本 `1.2.0`、Py3.14+、pytest markers |
| CI | `.github/workflows/ci.yml` | contract / linux / doctor-no-capture / release-package 四个 job |
| 发布脚本 | `scripts/package_release.py` | 生成 `dist/rdc-tool-*-windows-x64.zip` 及 `RELEASE_MANIFEST.json`/SBOM |
| 原生构建元数据 | `binaries/native_build.json` | RenderDoc 源码 revision、MSVC/NDK/toolchain 与每个 binary/output 的 sha256 |
| 运行时发行元数据 | `scripts/distribution_metadata.py` | 为 `scripts/package_runtime.py` 生成的站点包写入 `.dist-info` |
| 操作参数整理 | `rdc_tool/operation_arguments.py` | `omit_none()` 剔除内部 rd.* 调用中的 `None` 可选参数，避免校验失败 |
| 安装入口 | `bin/rdc-tool.cmd`, `install.cmd`, `scripts/rdc_tool_install.ps1` |
| 候选包验证 | `scripts/release_gate.py`, `scripts/verify_release_package.py` |
| 工具编目 | `spec/build_catalog.py`, `spec/validate_catalog.py`, `spec/tool_catalog.json` |

## 3. 架构与工作流

### 3.1 开发 & CI 构建链路

`ci.yml` 对所有 PR 和 push 到 main/tags 的执行步骤基本一致：

```
checkout (lfs=true) → setup-python 3.14 → pip install -e ".[dev]"
→ spec/validate_catalog.py → spec/build_catalog.py --check
→ scripts/generate_tool_reference.py --check → pytest tests -q
→ scripts/check_markdown_health.py → scripts/check_identity.py
```

三个 job 共用同一套校验：`contract`(win)、`linux`(非图形), `doctor-no-capture`(用已分发包执行 `--version` 与 `--json doctor`)。release-package job 只在 tag 触发，需要前三个 job 成功。

### 3.2 版本管理

单一处版本源位于 `pyproject.toml` 的 `version = "1.2.0"`。CI 在 release tag 时强制断言：

```python
assert os.environ['GITHUB_REF_NAME'] == 'v' + __version__
```

即 Git tag 必须等于 `v<pyproject 中的版本>`，版本号不得独立改动 native 构件的版本信息——原生构件版本名同步自 RenderDoc 提交 hash（见 `native_build.json` 中 Android APK `version_name`）。

### 3.3 发布流程 (`scripts/package_release.py`)

1. 要求干净工作树（`git status --porcelain` 为空，否则抛出 `RuntimeError`）。
2. 从根目录与可选 `runtime_root/binaries/` 递归收集源文件，按白名单 `RELEASE_ROOT_FILES | RELEASE_DIRS` 过滤，排除 `tests/`、`__pycache__` 等缓存后缀（`.pyc`, `.pdb`, `.ilk`, `.exp`, `.lib`, `.rdc`）。链接/junction 被拒绝。
3. 仅当存在 `binaries/<RECEIPT_PATH>` 时才把该平台对应的 Android helper apk 加入分包（通过 `paired_targets()` + `ANDROID_TARGETS` 映射）。
4. 计算每个文件的 sha256，生成 `RELEASE_MANIFEST.json`、`SBOM.json`、`LICENSE_INVENTORY.json`、`CANDIDATE_MANIFEST.json`、`SHA256SUMS` 与 zip 包。
5. 发布 artifact 只保留 `dist/rdc-tool-*-windows-x64.zip`、`SHA256SUMS`、`release_report.md` 与 `intermediate/logs/release_package_source_gate.md`。

### 3.4 原生构建制品管理

`binaries/native_build.json` 是权威记录：每个 build entry 包含 `source.repository/revision/tree_sha256`、toolchain（MSVC/Ndk/python 版本、ABI、sdk）、以及 `outputs[].sha256` 与 `runtime_files`。这些哈希值用于 `native_manifest_status` 和 runtime 部署时的一致性校验。

Android helper apk（`org.renderdoc.renderdoccmd.arm32/64.apk`）签名指纹 `signer_certificate_sha256`、`apk_sha256` 和内部 so 的 `build_id` 一并固化，以追踪下游库是否同构建。

### 3.5 运行时打包与 SBOM

`scripts/package_runtime.py` + `distribution_metadata.py` 负责把当前宿主环境的 Python site-packages 打包成可独立安装的“运行时”：

- 写 `*.dist-info/{METADATA, WHEEL, RECORD, INSTALLER=top_level.txt, entry_points.txt}`，INSTALLER 字段固定为 `rdc-tool-runtime`。
- 清理其他 `*.dist-info` 目录时必须保证是 `rdc-tool-runtime` 生成且 symlink-free，否则会抛 `RuntimeError('Unsafe distribution metadata path')`。
- `_license_inventory` 遍历站点的 `*.dist-info/METADATA` 自动汇总第三方依赖许可证，纳入 SBOM。

### 3.6 内部操作调用的参数裁剪约定

`rdc_tool/operation_arguments.py` 提供集中式的 `omit_none(args)` 函数，将 `args` 字典中值为 `None` 的键剔除后返回新字典。`rdc_tool/cli.py` 中 `_cmd_diff_image` 与 `_cmd_assert_image` 均先组装含 `image_a_path`/`image_b_path`/`output_path` 的参数字典再交给该函数，使缺失的 `output_path` 不转为显式 `None` 传给内部 `rd.*` 操作，从而规避下游参数的存在性校验失败。这是一个面向内部操作的通用辅助函数，而非新增构建入口。

## 4. 约定与规则

| 编号 | 约定/规则 | 依据 |
|---|---|---|
| B1 | 包版本只能改 `pyproject.toml` 中的 `version` | `pyproject.toml` 是唯一版本源；CI 断言 tag 名 |
| B2 | Windows x64 发布工件由 `scripts/package_release.py` 产出 | `ci.yml` release-package job 直接调用它 |
| B3 | 发布工件的平台标签由 `platform_host.host_target()` 决定 | `_write_release_metadata(manifest["platform"] = platform_host.host_target())` |
| B4 | 打包时不允许符号链接或硬链接 | `_copy_release_tree` 中对 symlink/junction 抛 `RuntimeError` |
| B5 | 提交到仓库的工作树必须是干净的 | `package_release._source_revision` 检查 `git status --porcelain` |
| B6 | 只有 `binaries/native_build.json` 中标记的目标才会被加入包 | `_ships_runtime` + `paired_targets` + ANDROID_TARGETS 联合过滤 |
| B7 | 原生产物的大小和 SHA256 必须与 `native_build.json` 一致 | `release_gate.py` 读取该 manifest 逐条比对 |
| B8 | Pytest marker 必须来自 pyproject 中注册的 `unit|contract|fixture_integration` | `pytest.ini_options.markers` 中注册 |
| B9 | Runtime dist-info 必须经 `distribution_metadata.write_distribution_metadata` 生成 | `_safe_remove_or_warn` 拒绝非 `rdc-tool-runtime` 生成的目录 |
| B10 | 工具列表变更需通过 `spec/validate_catalog.py` 与 `spec/build_catalog.py --check` | CI contract/linux jobs 均执行这两个脚本 |
| B11 | 调用内部 `rd.*` 操作时应使用 `omit_none()` 剔除未指定的可选参数 | `rdc_tool/cli.py` 中 `_cmd_diff_image` 与 `_cmd_assert_image` 的写法 |