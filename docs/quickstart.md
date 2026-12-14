# 从需求到交接

普通开发继续沿用项目工作方式。需要讨论时可直接使用[简评提示](../integrations/generic/ENTRY.md)，无需填写表格或创建目录。以下演练只涉及合成资料。

## 1. 用一句话做简评

```sh
echo "已有查询中 0 和空值含义不同，项目页新增一处展示。" | python3 -B scripts/new_package.py --review-only --brief -
```

也可以传 Markdown 路径。命令整理输入和风险提示，负责评审的人或助手仍要核对接口、0、空值、加载、超时与重试，确认哪些问题影响实施。简评不会签发正式结论。

## 2. 在临时项目试生成一份增量草稿

从框架根目录运行。需要 Python 3.9+，无第三方依赖。Windows 可将 `python3` 换成 `py -3`，通过文件资源管理器复制示例，用副本绝对路径替换下方的 `"$project"`。

```sh
project="$(mktemp -d)" && cp -R examples/synthetic-project/. "$project/"
python3 -B scripts/new_package.py --project-root "$project" --brief templates/delta-input.json --dry-run
python3 -B scripts/new_package.py --project-root "$project" --brief templates/delta-input.json
```

第一次预演检查路径、输入和引用，第二次才创建新包并更新索引。结果固定为 `candidate + not_assessed + none`。脚本不会覆盖同名包。打开 `docs/pre-development/REQ-010-export-message/development-ready.html`，核对待确认内容及验收。项目原有入口保持不变。

使用自己的项目时先确认根目录，按[输入说明](intake.md)选择新需求、存量新增或已有变更。无需补写历史准备包。只用已有文档所需片段，先去掉不适合入包的信息。初始化器根据简短输入建立第一条任务，后续按业务边界拆分。

## 3. 核对业务与责任

- 区分用户要什么和当前版本做得到什么。来源冲突时只向有决定权的人询问影响实施的部分，记录答案及受影响条目。
- 复用现有接口时核对版本、权限、字段含义和异常。改变权限、资金、迁移或事务时深入核实失败与恢复，再由未参与起草者复读完整方案。
- [交付计划](../protocol/machine-contract.md)记录每条需求、任务负责人与验收映射。多人可填写 `write_paths` 约定写入范围，按依赖安排联调。未知人员和职责留空，不能虚构批准。
- 按[就绪标准](../protocol/development-ready.md)更新切片及清单总结，保持正文 `predev-meta` 一致。`candidate + ready + none` 表示材料可评审，尚未授权开发。

## 4. 复核影响、重建阅读版并校验

```sh
package=docs/pre-development/REQ-010-export-message
python3 -B scripts/render_readable_package.py --source "$project/$package/development-ready.md" --output "$project/$package/development-ready.html"
python3 -B scripts/validate_project_package.py --project-root "$project" --package-dir "$package"
python3 -B scripts/review_package.py --project-root "$project" --package-dir "$package" --changed-path docs/pre-development/REQ-003-sample/synthetic-baseline.md
```

`PREFLIGHT PASSED` 仅表示目标路径预检通过。`VALIDATION PASSED` 只表示程序覆盖的检查通过。请实际打开阅读版检查文字、链接和图表。复杂图要提供源文件和本地可见图片，工具不负责从 Mermaid 导出图片。

核对[批准与沿用](review.md)后，重建和复验最终版本，交付包路径、版本、未决项、可开发范围和验证方法。在新工作目录让接手人复读[离线导出示例](../examples/synthetic-project/docs/pre-development/REQ-005-offline-export/development-ready.md)，练习区分已就绪的部分和未获批准的工作。框架至此停止。

## 常见问题

| 现象 | 怎么处理 |
| --- | --- |
| 目录或索引冲突 | 确认项目根、旧包和并发写入者，保留原文件，避免直接覆盖 |
| 来源缺失、摘要变化 | 核实引用是否移动或有效结论已改变，按作用范围重审 |
| 验收、契约、职责或依赖断开 | 先修正受影响的任务关系，再核实上游是否真能复用 |
| 批准过期 | 比对旧依据与实际变更，不能只换版本号或更新指纹 |
| 阅读版过期 | 从事实源重新生成，勿改派生文件绕过检查 |
| 不支持的版本 | 按[迁移说明](compatibility.md)处理 |
