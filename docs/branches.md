# 分支、门控与交付

```text
feature/capture ─┐
feature/queue   ─┼─ PR → dev ── 晋级 PR → main ── 校验和与演示包
fix/viewer     ─┘
```

日常工作从 `dev` 切短分支，一项可验收改动一个 PR。移动端、后台、服务和实验可以独立迭代。先用一份跨端规格明确数据形状、错误和兼容窗口，再并行实现生产者与消费者。删除公共字段前先合入消费者迁移。维护者从本仓库 `dev` 发起到 `main` 的晋级 PR，采用 merge commit 保留分支共同历史。

## 门控分层

检查按耗时分成快慢两条流水线，各自汇总为一个固定检查名，分支规则同时要求两者通过。路由规则集中在 [ci-scope.py](../scripts/ci-scope.py)，由 [test_ci.py](../tests/test_ci.py) 覆盖；取舍见[决策 0006](decisions/0006-fast-and-slow-ci.md)。

**快速检查** [ci.yml](../.github/workflows/ci.yml) → `integration-gate`。每个 PR 和 `dev`、`main` 推送都会运行，只做验证，不产出构建物。

| 变更 | 自动验证 |
| --- | --- |
| 文档、治理 | RepoSeed 链接、规范、ADR、清单，加 CI 路由测试 |
| 后台 | npm 锁文件安装、TypeScript 检查、Vite 构建 |
| 移动端 | 锁文件解析、Flutter 静态分析、组件测试和查看器帧率脚本测试 |
| 服务 / 实验 | 持久队列与素材边界测试、查看器脚本语法 |
| API 公共入口、共享协议、CI 配置 | 三条产品流水线并行 |

**交付构建** [delivery.yml](../.github/workflows/delivery.yml) → `delivery-gate`。每个 PR 都会报告这个检查。只有命中下表条件时才真正构建，其余情况几秒内放行。

| 触发 | 构建内容 |
| --- | --- |
| Android 原生壳层、`pubspec` 依赖、Worker 转换器依赖、交付流水线、路由脚本、Makefile | Android 调试 APK、转换器安装与版本、后台静态站点、服务端源码包，核对三件产物并生成 SHA-256 清单 |
| 到 `main` 的晋级 PR、`main` 推送、手动运行 | 同上，全部构建 |

新提交会取消同一 PR 的过时运行。两条流水线都会校验晋级来源，`main` 只接受本仓库 `dev` 发起的晋级。产物按提交 SHA 命名为 `mobilegs-demo-<sha>`，PR 运行保留 7 天，`main` 保留 90 天，通过 Actions 下载。真 GPU 和设备测评按[测试政策](testing.md)单独提供证据。

真机安装、预发布和正式晋级按[发布与 Android 签名](release-policy.md)操作。

## 分支规则

[integration.json](../.github/rulesets/integration.json) 覆盖 `dev` 和 `main`：必须走 PR，解决全部审查会话，通过 `integration-gate` 与 `delivery-gate`，禁止强推和删除。[promotion.json](../.github/rulesets/promotion.json) 只作用于 `main`，限定 merge commit，保持两个分支的共同历史。GitHub 默认对无法归属到已关联账号的提交额外要求一次审批，规则文件按远端实际值记录了这一项。请用已绑定 GitHub 账号的邮箱提交，否则单人仓库无人能批准。单人课程仓默认不要求第二位审批者；团队有了独立审查者后，可以提高审批人数。规则 JSON 存放在仓库中并不会自动生效，修改后要同步到远端，见下一节第 3 步。

## 空仓库首次启用

1. 首次提交授权后，在 `main` 创建初始提交，同时从该提交创建 `dev`。空 Git 仓库中的分支引用需要一个提交对象才能同时存在。
2. 在远端建好两个分支，将 `dev` 设为新 PR 的默认目标。让两个分支各完成一次 CI，使检查名可见。
3. 仓库管理员在 **Settings → Rules → Rulesets** 导入两份规则，或执行 `gh api -X POST repos/<owner>/<repo>/rulesets --input .github/rulesets/<name>.json`；更新已有规则时改用 `PUT …/rulesets/<id>`。
4. 分别提交文档 PR、共享协议 PR、Android 原生 PR 和错误来源的晋级 PR，依次验证窄门控、全量快速门控、交付构建和拒绝路径。
