---
name: muse-metadata-contract
description: Muse 全栈元数据驱动与 UI 体验开发技能（v3.2）。覆盖后端业务抽象（标准对象 is_std、语义字段、关系、规则、可选状态机、钩子）与前端交互/视觉规范（多视图投影、loading/empty/error 必备态、语义 Token、抛弃式 HTML 原型探索与浏览器检查），并通过 Git pre-commit 钩子同时守住前后端引擎纯净度与标准兼容性；不锁定前后端具体框架或组件库。
metadata:
  version: "3.2.0"
---

# Muse 全栈元数据驱动与 UI 设计规范（v3.2）

**单一真相源原则**：项目中的 `*.meta.json` 必须直接由前后端应用运行时加载并解释执行，**不要维护两套平行脱离代码的文档**。

---

## 一、前后端一体的 5 根业务抽象支柱

1. **标准对象与语义字段（后端核心）**：默认用标准对象（`is_std: true`）和语义字段（`money` / `date` / `enum` / `user` / `attachment` / `reference` / `detail_list` / `formula`）建模，显式声明对象关系（`lookup` / `master_detail`）。
2. **视图投影与交互体验（前端核心）**：列表、详情、表单、工作台是标准对象的多视图投影；每个视图必须声明 `loading / empty / error` 反馈态、高风险动作声明 `confirm`、配合无框架语义色板 `design.tokens` 与 [UI-DESIGN.md](UI-DESIGN.md) 完成体验打磨。
3. **标准动作与可选生命周期**：`workflow` 挂在具体实体下且**可选**；无状态主数据与明细子表不强加状态机；不触发状态变更的常规命令（`changes_state: false`）无需伪造状态迁移。
4. **规则优先于隔离钩子/定制区块**：校验、显隐、汇总公式优先在 `rules` / `formula` 声明；声明式无法覆盖的特化逻辑，后端落入隔离 `hooks`，前端落入独立定制视图区块（`custom`）。
5. **前后端通用引擎双盲（正交运行时）**：后端通用数据/流程引擎与前端通用视图/控件渲染引擎，均**禁止硬编码具体业务对象名分支**。

---

## 二、全栈标准执行流程（SOP）

### 路径 A：新建标准对象 / 模块
1. **建全栈元模型**：编写 `<module>.meta.json`（参考 `muse-contracts/examples/contract-hub.meta.json`），定义标准实体、语义字段、规则、可选状态机、操作权限、多视图 `states` 与顶层 `design.tokens`。
2. **原型探索（新主界面）**：按 [UI-DESIGN.md](UI-DESIGN.md) 先产出 2–3 个轻量可交互 HTML 竞品原型，选定方向后登记到 `design.prototype_ref`。
3. **跑静态门禁**：执行 `python3 -B muse-contracts/tools/check.py <module>.meta.json --engine-dir <后端引擎> --engine-dir <前端引擎>`，确保 `M01–M05` 全 `PASS`。
4. **分界落地**：通用引擎按元模型解释执行；特化逻辑收敛在后端 `hooks` 与前端隔离定制区块，禁止硬编码。
5. **双端实测验收**：运行后端行为测试，并对前端运行预览执行 `python3 -B muse-contracts/tools/ui_check.py --url <preview_url>`，附带桌面/移动端真实截图交付。

### 路径 B：演进已有模块（加标准字段 / 改交互）
1. **增量演化**：新增字段默认 `is_std: true`；未获人类明确授权时，严禁删除、降级或修改既有标准字段类型、弱化 `required: true` 或放宽既有操作 `permission`。
2. **提交自动门禁**：安装本包后，每次 `git commit` 会通过 `pre-commit` 自动运行 `muse-contracts/tools/check.py --pre-commit`，同时核查 `HEAD` 标准兼容性（`M04`）与前后端 `engine_dirs` 源码纯净度（`M05`）。
3. **授权例外通道**：仅在人类明确批准破坏性标准变更后，由人工在提交时传入 `MUSE_ALLOW_BREAKING_STD=1` 放行，Agent 不得擅自设置该环境变量绕过拦截。

---

## 三、全栈验收标准与汇报纪律

1. **基础语义单点声明、增量改动收敛**：新增纯录入/展示字段只改元模型单点即可生效，特化增量改动收敛在隔离钩子与定制视图区块内。
2. **前后端通用引擎纯净度**：`check.py --engine-dir` 扫描前后端通用引擎目录均为 `PASS`（通用词误报可在 `hook-config.json` 的 `purity_ignore_entities` 或源码行加 `muse-purity-ok` 显式豁免）。
3. **标准与权限兼容不回退**：既有标准对象/字段、`required: true` 与 `permission` 未被静默削弱。
4. **前端体验真实可验证**：完整实现 `loading / empty / error` 交互态，并通过 `ui_check.py` 真实浏览器检查及人类视觉确认（未运行必须标 `NOT_VERIFIED`，禁止篡改工具或编造截图）。

允许状态仅限：`PASS` / `FAIL` / `NOT_VERIFIED` / `BLOCKED`。
