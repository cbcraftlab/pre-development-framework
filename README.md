# 开发前置框架 2.0

**0.11.0-candidate.1** · 供个人、团队和 AI 助手在开发前核对需求、变化影响、协作边界与验收。

默认不介入日常开发。需要意见时可只做对话简评，需要跨人、跨版本交接时可显式生成正式准备包。即使问题需要深入分析，也可以只给结论。框架不安装全局规则、Skill 或 Hook，不生成正式业务代码，不规定后续开发必须使用什么模型、Skill、Agent、工具、编码方法或内部实现。

[看一个交接样例](examples/synthetic-project/docs/pre-development/REQ-005-offline-export/development-ready.md) · [上手指南](docs/quickstart.md) · [给助手的提示](integrations/generic/ENTRY.md) · [本版验证](validation/candidate-0.11-review.md)

## 现在需要什么

| 你的目标 | 做法 |
| --- | --- |
| 修一个已定位的问题或做普通迭代 | 沿用项目自己的开发方式，无需启用框架 |
| 先判断方案、找遗漏或分析风险 | 说“只做简评”，给出变化、风险、待核实项和验收建议。无需生成文件 |
| 让其他人可以接手、并行或复核 | 明确要求正式包，指定目标项目和需求依据。交付到 Development Ready，分别记录材料就绪、批准和可开发范围 |

## 先试一条只读命令

在框架目录运行。脚本只用 Python 3.9+ 标准库，Windows 可用 `py -3` 替代 `python3`。不用配置模型、API 密钥或网络。

```sh
echo "导出列表时增加提示，断网仍要能导出，原有文件不能被覆盖。" | python3 -B scripts/new_package.py --review-only --brief -
```

命令按输入给出简评提纲和风险提示，语义、事实和取舍由评审者核对。已有材料可直接传入 UTF-8 文本、Markdown 或简短 JSON。普通讨论不产生项目状态。

## 从变更到交接

1. **复用已有依据。** [新需求](templates/quick-input.json)、存量新增和[增量变更](templates/delta-input.json)使用同一入口。引用项目里已有的 PRD、代码和契约，分别标清要求与现状，先用 `--dry-run` 预演。[输入格式](docs/intake.md)
2. **只准备必要内容。** [模式与风险](routing/route-selection.md)分别判断。按影响范围整理异常、契约、[人员与写入范围](routing/context-profile.md)和可观察的验收。正式准备包放在目标项目内，既有 README 与工作方式保持有效。
3. **确定哪些工作需要重审。** [变更复核](docs/review.md)按切片比较内容、来源和上下游依赖。可选用本机 Git 差异定位涉及的文件。变更没有映射到任务时，保留为待判断项。
4. **核对批准与交接。** 责任人确认的范围绑定具体版本和内容。脚本不生成批准。阅读版显示状态、阻塞、负责人和验收方法，适合在电脑或手机上阅读。

直接检查仓库里的合成样例，无需写入文件。以下路径适用于 macOS 和 Linux 的 shell。

```sh
python3 -B scripts/review_package.py --project-root "$PWD/examples/synthetic-project" --package-dir docs/pre-development/REQ-005-offline-export --changed-path cli/export
python3 -B scripts/check_all.py
```

首条命令会标出离线导出及下游影响。样例有待定的上传规则，没有开发授权。第二条命令运行离线回归和示例校验，测试需要 Git。结构通过不证明业务语义正确、批准真实或项目返工减少。

## 维护与兼容

- [设计与使用边界](FRAMEWORK.md) · [来源规则](protocol/source-governance.md) · [机器检查范围](protocol/machine-contract.md) · [正式就绪标准](protocol/development-ready.md)
- [示例索引](examples/README.md) · [软件领域风险](profiles/software-risks.md) · [可选 CI/CD 配套](integrations/ci-cd/README.md) · [评测方式](evals/README.md)
- [兼容与迁移](docs/compatibility.md) · [变更记录](CHANGELOG.md) · [贡献](CONTRIBUTING.md) · [安全报告](SECURITY.md) · [发布指南](docs/public-release.md) · [MIT 许可证](LICENSE)

2.0 指本轮设计，机器识别使用候选版号。0.10 两个候选格式继续按原规则读取，0.9 保留冻结的 POSIX 入口。旧包不会自动迁移。仓库演示使用合成资料，项目数据、授权和真实凭据留在各自环境。
