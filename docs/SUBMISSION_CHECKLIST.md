# Aurora Lite 结课提交清单

本项目以个人作品提交。核对日期为 2026-11-26，依据负责人提供的课程要求截图、最新部署通知及上游仓库的报名规则。

## 项目材料

| 要求 | 当前状态 | 材料或证据 |
| --- | --- | --- |
| Web 界面、后端 API、二维地图、手动控制与状态反馈 | 已实现并完成本次测试和浏览器操作验证 | [README](../README.md)、[验收记录](validation/2026-11-26.md) |
| Git 版本管理与基础 CI | README、验收材料及发布工作流均已通过 CI 并合并 | [发布源码的 main CI](https://github.com/677762/aurora-lite-web/actions/runs/45832009272) |
| Docker 部署 | `linux/amd64` 镜像已公开发布，匿名按摘要拉取、容器冒烟及浏览器操作通过 | [公开镜像验收](validation/2026-11-26.md#公开镜像验收)、[部署报名记录](DEPLOYMENT_REGISTRATION.md) |
| 代码仓库链接 | 已提供，仓库当前私有；本次部署通知未要求公开源码或邀请指定评审账号 | [项目仓库](https://github.com/677762/aurora-lite-web) |
| README 与运行说明 | 已有 | [README](../README.md)、[本地启动](../LOCAL_LAUNCH.md) |
| 架构图 | 已有 Mermaid 图与文本备选 | [架构说明](ARCHITECTURE.md) |
| 成果展示材料 | 本次已生成真实截图及下载 PNG | [README 成果展示](../README.md#成果展示) |
| 个人贡献与 AI 辅助说明 | 负责人已确认，已同步材料 | [个人贡献](DELIVERY_GUIDE.md#个人贡献与-ai-辅助说明) |
| 能介绍功能、架构、运行方式和本人完成内容 | 已有介绍提纲；最终讲解由负责人进行 | [展示顺序](DELIVERY_GUIDE.md#可直接使用的展示顺序) |
| 测试与验证 AI 辅助代码 | 已有自动化测试及本次浏览器操作证据；负责人另确认此前已测试主要功能 | [验收记录](validation/2026-11-26.md) |

项目另有 BFS 自动巡检、火情与设备故障模拟、异常照片、周期巡检、回放和本地 AI 问答扩展。温度、烟雾等数值传感器未列入已实现内容。

## 公网展示

下列步骤按顺序完成，不能用源码运行或 CI 镜像冒烟代替按公开摘要进行的本地浏览器验收。

- [x] 发布可匿名拉取的 `linux/amd64` 公开镜像。
- [x] 记录实际完整镜像地址及 `sha256` 摘要。
- [x] 在本地按该摘要拉取并启动容器，实际操作首页、地图、小车和核心功能。
- [x] 使用课程模板 Fork 的报名分支，向 `Yhimhas/patrol-sim:main` 提交一条 [部署报名 PR #4](https://github.com/Yhimhas/patrol-sim/pull/4)。
- [x] [机器人检查通过](https://github.com/Yhimhas/patrol-sim/pull/4#issuecomment-7194040790)，报名 PR 保持 Open。
- [ ] 收到工作组提供的展示地址并完成公网浏览器验收。
- [ ] 将验收通过的实际地址写入根 README 的「在线演示」。

报名字段、实际摘要和报名链接已整理在 [部署报名记录](DEPLOYMENT_REGISTRATION.md)。本次部署通知要求公开镜像，未要求同时公开源码仓库或邀请指定评审账号；后续若提出源码访问要求，再按实际要求安排。

## 已核对的课程材料

- 负责人提供的课程要求截图：`Screenshot_20261121_145046_com_tencent_mm_MiniQB.jpg` 与 `Screenshot_20261121_145119_com_tencent_mm_MiniQB.jpg`，本次已重新阅读原图。
- 本次聊天中的《结课项目模板更新及公网部署通知》。
- [上游报名规则](https://github.com/Yhimhas/patrol-sim/blob/main/docs/01_项目需求.md#培训班部署报名-pr)、[PR 模板](https://github.com/Yhimhas/patrol-sim/blob/main/.github/pull_request_template.md)、[部署及公网验收流程](https://github.com/Yhimhas/patrol-sim/blob/main/docs/05_学员部署操作流程.md)，2026-11-26 已读取核对。
