# Muse 全栈元数据契约与 UI 体验套件 v3.2

框架无关的全栈工程安装包（共 10 个核心文件）：同时覆盖**后端业务抽象契约**、**前端交互与无框架 UI 设计规范**，以及 **Git `pre-commit` 提交自动门禁**。

## 1. 文件清单

```text
muse-contract-kit-v3.2/
├── README.md                          # 本安装与使用指南
├── install.py                         # 安装 / 核验 / 安全卸载（Python 3.9+ 标准库）
├── test_install.py                    # 安装器与真实 Git pre-commit 回归测试
└── payload/
    ├── SKILL.md                       # 全栈主规范（业务抽象 + 前后端 SOP）
    ├── UI-DESIGN.md                   # 框架无关前端视觉与交互规范（2-3 原型 + 6 态 + 浏览器检查）
    ├── meta-model.schema.json         # 统一全栈元模型 Schema（含 design.tokens 与 views.*.states）
    ├── tools/
    │   ├── check.py                   # 静态校验 + HEAD 标准兼容 + 前后端引擎纯净度 + pre-commit
    │   └── ui_check.py                # 可选 Playwright 真实浏览器检查与双视口截图
    ├── examples/
    │   └── contract-hub.meta.json     # 全栈多实体黄金样板
    └── tests/
        └── test_check.py              # 校验器单元测试
```

## 2. 一键安装与配置前后端引擎扫描

环境要求：**Python >= 3.9**；运行 `check.py` 需要 `jsonschema>=4.19,<5`；可选浏览器检查 `ui_check.py` 需要 `playwright`。

```bash
python3 -m pip install 'jsonschema>=4.19,<5'

# 同时登记后端与前端通用引擎目录，并安装 Git pre-commit 钩子
# 若本机存在全局 core.hooksPath，请加 --local-hook 为当前仓库单独启用本地 .git/hooks
python3 install.py install \
  --target "/path/to/your-project" \
  --engine-dir "src/backend/engine" \
  --engine-dir "src/frontend/engine" \
  --local-hook

# 核验安装与钩子就绪
python3 install.py verify --target "/path/to/your-project"
```

## 3. 提交自动门禁与日常验收

- **提交时自动检查**：每次 `git commit` 自动触发 `muse-contracts/tools/check.py --pre-commit`（按暂存区检查元模型、相对 `HEAD` 的标准兼容性、`required`/`permission` 保护，以及前后端 `engine_dirs` 硬编码实体名）。
- **人工例外放行**：仅当人类明确批准破坏性标准变更时，人工执行 `MUSE_ALLOW_BREAKING_STD=1 git commit ...`。
- **前端真实浏览器验收**（按需安装 `playwright` 后运行）：
  ```bash
  python3 -B muse-contracts/tools/ui_check.py --url http://localhost:3000 --output reports/ui-check
  ```
- 随时可按需手动编辑 `<你的工程>/muse-contracts/hook-config.json` 增删 `engine_dirs`、`ignore_dirs` 或 `purity_ignore_entities`（用于跳过与业务无关的常见词如 `user`；亦可在源码单行注释加 `muse-purity-ok` 豁免），不破坏 `verify` 和 `uninstall`。
- **安全卸载**：
  ```bash
  python3 install.py uninstall --target "/path/to/your-project"
  ```
