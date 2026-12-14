# 用一句需求简评，或用一份输入建包

把目标、手头材料和约束交给助手即可，示例见[通用入口](../integrations/generic/ENTRY.md)。要建包时，助手可以将已确认的信息整理成一份 JSON。未知职责留空，缺少依据时先澄清。以下命令均从框架目录运行，只需 Python 3.9+ 标准库。

## 只看简评提纲

```text
python3 -B scripts/new_package.py --review-only --brief -
python3 -B scripts/new_package.py --review-only --brief "/absolute/path/to/需求.md"
python3 -B scripts/new_package.py --review-only --brief templates/quick-input.json
```

任选一种。`-` 从标准输入读到文件结束。可以直接输入“管理员批量导出任务，普通用户不能导出”，或给出 UTF-8 文本、Markdown、只含 `goal` 或 `title` 的 JSON。命令打印需求摘录、待核实问题、风险提示和验收核对。示例会提醒核对角色隔离、空输入和写入失败。提纲也会摘录文本中明确标为“验收标准”的条目，或 JSON 中提供的 `scope`、`non_goals` 和 `acceptance`。

命令只读指定输入，不需要项目目录，不追读材料里的引用，不访问网络或写文件。关键词可能误判或漏判，需结合项目证据复核。它不决定正式路线、就绪度或授权。

## 预演和生成

新需求可用[原简短输入](../templates/quick-input.json)。要演练增量，在框架外复制一份 [synthetic-project](../examples/synthetic-project/README.md)，把命令中的绝对路径替换为副本根目录。下列[增量输入](../templates/delta-input.json)引用副本中已有的基线与 PRD。

```text
python3 -B scripts/new_package.py --project-root "/absolute/path/to/synthetic-project" --brief templates/delta-input.json --dry-run
python3 -B scripts/new_package.py --project-root "/absolute/path/to/synthetic-project" --brief templates/delta-input.json
python3 -B scripts/validate_project_package.py --project-root "/absolute/path/to/synthetic-project" --package-dir "docs/pre-development/REQ-010-export-message"
```

第一条检查输入、路径、引用和任务映射，计算来源摘要，不创建文件或目录。第二条创建新包和 HTML 阅读版，向项目的 `docs/pre-development/index.md` 追加导航。第三条校验生成的包。结构校验通过后仍需[核对业务与审批](quickstart.md)。

## 复用项目内材料

沿用原输入的项目 ID、包 ID、目录短名、标题、目标、范围、非目标和验收。`team` 与 `owner` 可省略。对已有材料，只需提供这次选用的文件和适用范围。

| 输入项 | 处理方式 |
| --- | --- |
| `mode` | 省略沿用 `new`。存量新增用 `enhancement`，已有需求变化用 `delta`。后两种必须提供 `baseline_refs`。 |
| `route` | 省略沿用 `light`。任一模式均可选择 `light`、`standard` 或 `complete`。按[风险后果](../routing/route-selection.md)复核选择，初始化不会完成路线要求的调查。 |
| `baseline_refs` | 每项填写 `package_id`、`version`、`locator`、`reused_items`。没有历史包时可引用经核对的既有代码、接口或产品版本，只列明确复用的条目。 |
| `sources` | 每项填写 `locator`、`kind`、`scope`。产品期望用 `normative`，代码、接口或运行记录用 `observed`。同一文件列一次。基线文件未单列时，只按 `observed` 记录该文件的存在和指纹。 |
| `changes` | `delta` 至少一条实际的 `added`、`changed` 或 `removed`，填写 `kind`、`before`、`after`。可以同时列 `unchanged`。仅列保留项或实际变化前后文字相同均不通过。 |

`locator` 采用 `project:docs/prd.md` 形式，以项目根为起点，指向已有文件。拒绝绝对路径、`..`、越界链接和输出索引。初始化只登记本地文件，外部记录可在[完整清单](../protocol/machine-contract.md)中另行登记与核对。

输入原始字节保存在包内 `input-brief.json`，作为唯一初始权威来源 `SRC-001`。请先去除秘密、个人路径和不应入包的数据。其他文件保留原位，逐项生成辅助来源 ID，记录 `sha256:` 摘要、核对时间和失效条件，并映射到 `REQ-F1`。摘要核对文件字节，业务内容、当前实现、版本声明和历史批准仍需核查。

初始化只生成一个需求 `REQ-F1`、一个任务 `DEV-1` 和一个切片 `SLICE-1`，验收从 `AC-1` 开始编号。变化项默认关联 `REQ-F1`，`affected_tasks` 默认填入 `["DEV-1"]`。删除项须显式给出旧 `id`，其余变化可指定本包现有 ID。按实际边界继续拆分，再复核映射。

## 写入保护

已有包不会被覆盖。脚本先用独占的 `.predev-index.tmp` 暂存导航，在新包写完且原索引内容未变化后替换索引。常规写入或渲染错误会回收本次新建的包文件。若进程被强制中断，先核对临时文件、包目录与原索引，再决定恢复方式。预演无法保证后续磁盘空间和写入权限。

生成的包始终为 `candidate + not_assessed + none`。引用旧包、选择完整路线、指定主责或通过校验都不会授予开发权限。
