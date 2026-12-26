## 1. 使用的系统与工具
- 包定义与构建：**PEP 621 风格的 `pyproject.toml`**，构建后端使用 `setuptools.build_meta`（要求 `setuptools>=68, wheel`），`requires-python = ">=3.14"`。
- 运行时依赖来源：PyPI（仓库中未发现私有 registry、pip.conf、`.netrc`、`--index-url` 等配置）。没有 `requirements.txt`、`Pipfile.lock`、`poetry.lock`、`uv.lock` 等标准锁定文件。
- 二进制打包产物中包含内置的 CPython 解释器与第三方 Python 模块树（`binaries/windows/x64/python/...`），以及 `scripts/python-runtimes.json` 描述可分发 Python 发行版；这些由发布脚本生成而非依赖管理器生成。

## 2. 关键文件
- `pyproject.toml`：项目元信息、运行时 `dependencies`、可选开发依赖 `dev`，以及 `pytest`/`setuptools` 相关工具配置。这是仓库唯一的 **Python 上游依赖声明位置**。
- `scripts/runtime-dependencies.lock`：手工维护的类似 pip-compile 格式的哈希锁定清单，条目格式为 `<package>==<version> \n    --hash=sha256:...\n    --hash=...\n    # via rdc-tool (pyproject.toml)`，其中 `# via rdc-tool (pyproject.toml)` 注释把顶层依赖与其子依赖（如 `annotated-types` → `pydantic` → `pydantic-core`、`numpy`、`pillow`、`aiofiles`）区分开来。
- `scripts/python-runtimes.json`：列举要随发布分发到的 CPython 版本清单。
- `binaries/native_build.json` / `binaries/windows/x64/renderdoc.json` / `manifest.runtime.json` / `manifest.pyruntime.json`：原生工具链与运行时包的元数据，用于在 CI 发布链路里校验已下载工件的完整性。
- `.github/workflows/ci.yml`：CI 工作流入口，用于触发依赖与发布相关检查。

## 3. 架构与设计约定
- 分层双轨依赖模型：
  - **源码层面**仅以 `pyproject.toml[project.dependencies]` 为权威源，只写出最小直接依赖集合（`aiofiles>=23.0`、`numpy>=1.24`、`Pillow>=10.0`、`pydantic>=2.0`）。
  - **产物层面**以 `scripts/runtime-dependencies.lock` 固定每个包及其全部子依赖的精确版本号与 `sha256` 哈希，确保打包出的内置运行时（`binaries/.../python/`）与安装时拉取的依赖一致且可验证。
- 非 vendored 策略：核心代码 (`rdc_tool/*`) 内没有手动复制的第三方 Python 源码（`third-party`、`vendored` 等目录不存在）。第三方代码通过运行时拉取或预先打包进分发目录，再由脚本用 `--hash` 校验。
- 平台差异处理集中在 `rdc_tool/platform/_windows.py`、`_posix.py` 等模块；Python 包本身未对 `sys.platform` 做条件导入依赖分支。
- `pyproject.toml` 将测试依赖单独放入 `[project.optional-dependencies] dev`，保持运行产物不含 `pytest`。

## 4. 约定与约束（依据仓库证据）
- **Python 运行环境要求**：`pyproject.toml` 明确 `requires-python = ">=3.14"`，这是由 setuptools 在构建阶段强制的类型约束。
- **Python 第三方库仅在 pyproject.toml 声明**：仓库内不存在其他 `requirements*.txt`/`Pipfile*`；任何新增 PyPI 依赖应编辑 `pyproject.toml[project.dependencies]`。
- **锁定文件的权威性**：`scripts/runtime-dependencies.lock` 中的每个条目包含多个 `sha256` 哈希及 `# via rdc-tool (pyproject.toml)` 归属注释——该文件是打包流水线用来验证从网络下载的包与预期一致的基准。
- **无本地私有索引注册表配置**：仓库中未发现自定义 index URL、`.pypirc`、`PIP_INDEX_URL` 等配置，默认走 PyPI。
- **原生工具链（RenderDoc、dxvk、SPIRV、ADB、Dxvk、C++ SDK）不属于 Python 依赖范畴**，而是作为已构建的二进制工件置于 `binaries/windows/x64/{adb,dxc,spirv-tools,python,pymodules}/`，并由对应的 JSON manifest 跟踪。

当前这套体系属于 **“最低限度的 Python 依赖管理”**：用 `pyproject.toml` 表达需求、用一份手写锁文件代替自动化 lock generator，并通过发布脚本把依赖与 Python 解释器一并封入分发包。