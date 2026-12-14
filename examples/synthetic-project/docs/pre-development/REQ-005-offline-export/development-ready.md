# 离线导出与可选上传

<!-- predev-meta: framework_version=0.11.0-candidate.1; package_id=REQ-005; package_version=0.1.0; baseline_status=candidate; readiness=not_ready; development_scope=none -->

本包用于交接演练。尚未授权开发，也没有真实运行结果。先看[输入](request.md)、[项目索引](../index.md)及[交付计划](delivery-plan.json)。

![写入与上传分别处理](flow.svg)

## @slice SLICE-LOCAL 离线导出

COMM-1 只涉及本地文件。CLI 负责写入，QA 按 AC-LOCAL 核对断网和写入失败。不能把网络请求、登录或获取资源号放在导出之前。本次演示的空列表输入为 `[]`。成功时目标文件的十六进制字节应为 `6e 61 6d 65 0a`（UTF-8 的 name 加 LF，无 BOM）。写入失败退出码为 1，保留原文件且不显示成功提示。还应在联网时只选导出，观察到零次上传和资源号请求，避免断网掩盖后台自动请求。旧版输出依据见[已选基线](../REQ-003-sample/synthetic-baseline.md)。

## @slice SLICE-SEND 可选上传

COMM-2 只能由用户在本地导出后另行发起。API 与业务负责人先确认鉴权、请求去重和取消后的最终状态。若要求先取远程号，须同时复核本地流程的离线承诺及两处验收，不得沿用旧决定。

## 接手与复核

在框架仓库根目录执行以下只读检查。命令核对准备包，演示项目尚无业务可执行文件。

```sh
python3 -B scripts/review_package.py --project-root "$PWD/examples/synthetic-project" --package-dir docs/pre-development/REQ-005-offline-export
```

复核人应能分别回答哪些材料可评审、谁负责上下游、断网和失败如何判断、现在哪些工作确实获准。
