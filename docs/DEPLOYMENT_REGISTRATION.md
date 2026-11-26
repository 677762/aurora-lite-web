# Aurora Lite 部署报名准备

本文准备结课公网展示需要的镜像发布与报名信息。当前没有填报虚构镜像摘要，也未提交正式报名 PR。

## 已确定的运行信息

| 项目 | 内容 |
| --- | --- |
| 作品形式 | 个人作品，GitHub 用户名 `677762` |
| 项目名称 | Aurora Lite · Web 智能巡检机器人 |
| 源码仓库 | `https://github.com/677762/aurora-lite-web`，当前私有，评审访问需确认 |
| 公网展示范围 | 基础二维巡检服务 |
| 目标镜像名称 | `ghcr.io/677762/aurora-lite-web`，实际发布后才能作为可拉取地址 |
| 平台 | `linux/amd64` |
| 容器端口 | `8000` |
| 环境变量名称 | 无 |
| 验证路径 | `/`；状态接口 `/api/state` 另列为补充验证 |
| 外部依赖服务 | 无；本地 AI 问答扩展单独运行，不包含在基础镜像中 |
| 数据 | 服务进程内存；重启重新初始化；浏览器 PNG 需下载留存 |

## 镜像发布方案

已配置 [手动发布工作流](../.github/workflows/publish-ghcr.yml)。通过项目分支与 PR 集成，并确认所选 `main` 提交的 CI 通过后，在 Actions 中手动触发 `Publish inspection image`。

工作流使用 GitHub 自带 `GITHUB_TOKEN`，仅申请 `contents: read` 与 `packages: write`，不需要在公开材料中填写账号令牌。它先构建 `linux/amd64` 镜像并完成容器 HTTP 冒烟，再推送以完整源码 SHA 命名的标签，将实际的 `镜像@sha256:摘要` 写入运行摘要。

GHCR 首次发布的包通常默认私有，需要在包设置中将镜像改为 **Public**，再验证匿名拉取。源码仓库与镜像包的可见性分别管理。[GitHub Container registry 说明](https://docs.github.com/en/packages/working-with-a-github-packages-registry/working-with-the-container-registry)

## 按公开摘要本地验收

发布后将下面的占位值换为工作流实际输出的完整地址。`sha256` 后必须为 64 位十六进制摘要。

```powershell
$imageRef = 'ghcr.io/677762/aurora-lite-web@sha256:替换为实际完整摘要'
docker pull --platform linux/amd64 $imageRef
docker run --rm --platform linux/amd64 -p 127.0.0.1:8080:8000 $imageRef
```

在浏览器打开 `http://127.0.0.1:8080/`，实际操作手动控制、单轮巡检、地图障碍、火情取证与回放。保留容器启动命令、镜像摘要和浏览器检查结果。使用独立容器和未占用端口，避免操作其他预览。

本地构建镜像的操作验收可证明打包内容能运行；正式报名还需要对已公开发布的实际摘要重复拉取和验证。

2026-11-26 已完成本地构建镜像 `aurora-lite-web:submission-37283a6` 的容器 HTTP 冒烟与真实浏览器操作，包括手动控制、巡检、障碍等待、火情 PNG 和回放。详细环境、文件校验与结果见 [本地容器验收](validation/2026-11-26.md#本地容器验收)。该镜像尚未发布，记录中的本地镜像 ID 不能填作公开报名地址。

## 报名来源与 Git 规则

上游要求从课程模板 Fork 发起报名。现有 Aurora 是独立仓库，按上游流程在模板 Fork 中仅提交一份指向 Aurora 的报名说明，保留原项目仓库。

- 来源分支：`deploy/677762`。
- Commit 示例：`docs: add Aurora Lite deployment registration`。
- 目标：`Yhimhas/patrol-sim:main`。
- PR 标题：`部署报名｜677762｜Aurora Lite Web 智能巡检机器人`。
- 每个人保留一条报名 PR，保持 Open；新版在原 PR 更新实际镜像摘要。

Git 规则与字段均已对照 [项目需求](https://github.com/Yhimhas/patrol-sim/blob/main/docs/01_项目需求.md#培训班部署报名-pr)、[报名模板](https://github.com/Yhimhas/patrol-sim/blob/main/.github/pull_request_template.md) 和 [部署流程](https://github.com/Yhimhas/patrol-sim/blob/main/docs/05_学员部署操作流程.md) 核对。

## PR 正文草案

镜像栏完成实际替换并通过对应容器浏览器验收后，再提交以下正文。报名确认应在实际完成后勾选。

```markdown
## 结业项目部署报名

### 项目介绍

- 小组或个人：677762（个人作品）
- 项目简介：Aurora Lite 是浏览器中的二维智能巡检仿真项目，模拟小车在栅格地图中检查设备、避开障碍与观察模拟火情。
- 完成内容：18×12 地图与手动驾驶、BFS 自动巡检、四设备检查及返程、周期巡检、动态障碍重规划、火情与设备故障模拟、仿真 PNG 下载、运行日志、指标及轨迹回放。

### 部署信息

- 镜像：待发布后填入 ghcr.io/677762/aurora-lite-web@sha256:完整实际摘要
- 容器端口：8000
- 环境变量名称：无
- 验证路径：/

## 补充材料（按需填写）

- 项目仓库：https://github.com/677762/aurora-lite-web
- 补充验证接口：/api/state
- 演示方式：先用方向按钮移动小车，再重置，选择单轮巡检并关闭自动火情，开始后观察四个设备完成检查及返程；可以添加障碍、放置检查点火情，查看 PNG 照片与回放。
- 运行说明、分工、截图、视频或 CI 链接：项目根 README；docs/DELIVERY_GUIDE.md；docs/validation/2026-11-26.md。正式报名时需确保这些补全材料已推送且评审可访问。
- 额外容器、依赖服务或其他启动说明：无。基础巡检镜像不包含本地 AI 模型，状态保存在进程内存中。

## 报名确认

- [ ] 已介绍项目的巡检场景、实际完成的核心功能和访客能体验的操作。
- [ ] 已用填报的镜像摘要和端口启动项目，在浏览器验证了首页和核心功能。
- [ ] PR 目标是 Yhimhas/patrol-sim:main，已核对标题、来源分支和 Commit。
- [ ] 环境变量在公开 PR 中只填写名称，提交中的配置文件使用示例值。
```

## 工作组部署后

收到实际展示地址后，用浏览器操作地图、小车、单轮巡检及异常处理；通过后更新根 README 的「在线演示」。发布新版时只更新原报名 PR 的镜像摘要和相关运行信息，等待工作组部署新版后再验收。
