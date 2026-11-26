# Aurora Lite · Web 智能巡检机器人

Aurora Lite 是一个在浏览器中运行的二维智能巡检仿真项目，也是本次培训班的结课作品。

你可以手动控制小车探索地图，也可以启动自动巡检，让它依次检查设备、避开障碍并返回起点。巡检过程中可以模拟火情和设备故障，查看现场仿真图片、运行日志，并回放小车的行驶轨迹。

## 在线演示

**演示地址待补充。** 收到工作组提供的展示地址并完成浏览器验收后，将实际链接更新到这里。

首次体验可以按以下顺序操作。

1. 用方向按钮控制小车，观察位置、朝向和步数变化。
2. 重置场景，选择「单轮巡检」，关闭自动火情。
3. 点击「开始自动巡检」，观察小车依次完成四个设备检查点并返回起点。
4. 添加动态障碍或模拟火情，观察路线规划和异常处理。
5. 巡检结束后查看记录并播放行驶轨迹。

## 核心功能

- **地图与手动控制**　在 18×12 的二维地图中查看小车、设备和障碍，通过方向按钮或键盘控制移动，实时观察位置、朝向和状态。
- **自动巡检**　使用 BFS 规划路径，依次完成四个设备检查点并返回起点。支持单轮、周期巡检，以及暂停、继续和速度调整。
- **动态障碍**　在地图中添加或移除障碍，观察小车重新规划路线，以及无路可走时的等待与恢复。
- **异常模拟与取证**　模拟设备故障和检查点火情，观察小车在安全位置检查异常，生成并下载现场仿真 PNG，查看与确认火情记录。
- **记录与回放**　查看巡检进度、每轮结果、运行指标和中文日志，并通过轨迹回放重看小车的行驶过程。
- **本地 AI 问答（扩展）**　接入本地 Qwen3-1.7B 模型，通过自然语言查询小车状态、设备检查进度和模拟火情，获取巡检摘要及等待原因说明。助手以只读方式访问仿真状态。

## 技术选型

| 模块 | 技术 | 用途 |
| --- | --- | --- |
| 前端界面 | HTML、CSS、原生 JavaScript | 页面布局、操作交互、主题切换和状态展示 |
| 地图绘制 | Canvas 2D | 绘制地图、小车和巡检路线，生成仿真 PNG |
| 后端服务 | Python 3.13 标准库 | 提供 HTTP / JSON API，管理场景与巡检状态 |
| 路径规划 | BFS 广度优先搜索 | 在四邻接栅格地图中寻找最短路径 |
| 本地 AI 扩展 | Qwen3-1.7B、llama.cpp | 识别问题类型，由后端依据当前状态生成回答 |
| 自动化测试 | Python unittest、Node.js 测试工具 | 检查巡检规则、接口和前端交互逻辑 |
| 持续集成 | GitHub Actions | 执行测试、Docker 构建和容器冒烟检查 |
| 容器部署 | Docker、Docker Compose | 打包应用并配置容器启动与端口映射 |

## 快速运行

### 基础巡检

安装 Python 3.13，在包含 `server.py` 的项目根目录打开终端，运行以下命令。

```bash
python -B server.py --host 127.0.0.1 --port 8000
```

保持终端运行，在浏览器打开 [巡检工作台](http://127.0.0.1:8000/)。

应用使用 Python 标准库。Windows 上也可以使用以下命令启动。

```powershell
py -3.13 -B server.py --host 127.0.0.1 --port 8000
```

如果端口已被占用，可通过 `--port` 指定其他空闲端口，并在浏览器中访问对应地址。在服务终端按 `Ctrl+C` 停止运行。

### 本地 AI 问答（可选）

先准备 Qwen3-1.7B 模型与 llama.cpp，并在本机 `18081` 端口启动推理服务。模型下载、校验及启动参数见配置说明。[本地 AI 配置说明](https://github.com/677762/aurora-lite-web/blob/main/AI_EXPERIMENT.md)

随后在项目根目录另开一个终端，启动带 AI 问答的应用。

```bash
python -B ai_server.py --port 8004
```

在浏览器打开 [AI 巡检工作台](http://127.0.0.1:8004/)，可以尝试询问以下问题。

- 小车现在在哪里？
- 哪些设备已经检查过？
- 当前有哪些模拟火情？
- 小车为什么在等待？
- 总结一下巡检情况。

模型负责识别问题类型，Python 根据当前仿真状态组织回答。小车操作通过巡检面板完成。

基础入口和 AI 入口分别维护各自的仿真场景。

## Docker 运行

安装并启动 Docker，在项目根目录构建基础巡检镜像。

```bash
docker build --platform linux/amd64 -t aurora-lite-web:local .
```

启动容器，将容器内的 `8000` 端口映射到本机 `8080`。

```bash
docker run --rm --platform linux/amd64 -p 127.0.0.1:8080:8000 aurora-lite-web:local
```

在浏览器打开 [容器巡检工作台](http://127.0.0.1:8080/)。按 `Ctrl+C` 停止容器。

也可以使用仓库中的 Compose 配置。

```bash
docker compose up --build
```

Compose 默认通过 [本机 8000 端口](http://127.0.0.1:8000/) 提供页面。结束使用后运行以下命令清理服务。

```bash
docker compose down
```

当前 Docker 入口提供基础巡检功能。AI 问答扩展通过本地模型服务与 `ai_server.py` 启动。

## 公网部署

结课公网展示由工作组统一部署。基础巡检服务的运行信息如下。

| 项目 | 配置 |
| --- | --- |
| 镜像平台 | `linux/amd64` |
| 公开镜像地址与摘要 | `ghcr.io/677762/aurora-lite-web@sha256:c2caf040d2bcc862c046ef67b3b8b0da3ef09be4021ac21c83ae5c3d0457afeb` |
| 容器内端口 | `8000` |
| 需要额外配置的环境变量 | 无 |
| 首页验证路径 | `/` |
| 状态接口 | `/api/state` |
| 数据保存方式 | 服务进程内存 |

镜像已公开发布，可直接按摘要运行基础巡检服务。

```bash
docker run --rm --platform linux/amd64 -p 127.0.0.1:8080:8000 ghcr.io/677762/aurora-lite-web@sha256:c2caf040d2bcc862c046ef67b3b8b0da3ef09be4021ac21c83ae5c3d0457afeb
```

在浏览器打开 [容器巡检工作台](http://127.0.0.1:8080/)。[公开镜像](https://github.com/677762/aurora-lite-web/pkgs/container/aurora-lite-web) · [镜像发布记录](https://github.com/677762/aurora-lite-web/actions/runs/45832337708)

已完成匿名拉取、按该摘要启动容器及真实浏览器核心功能验收，并提交 [部署报名 PR #4](https://github.com/Yhimhas/patrol-sim/pull/4)。[公开镜像验收记录](docs/validation/2026-11-26.md#公开镜像验收)

报名 PR 保持 Open，后续版本在原 PR 更新镜像摘要。收到工作组提供的展示地址并验收通过后，更新本 README 开头的「在线演示」。[部署与公网验收流程](https://github.com/Yhimhas/patrol-sim/blob/main/docs/05_学员部署操作流程.md)

## 测试与检查

开发检查使用 Python 3.13 和 Node.js 24。在项目根目录执行以下命令，与当前 CI 配置保持一致。

```bash
python -B -m unittest discover -s tests -v

node --test tests/test_app.cjs static/app.test.cjs tests/test_assistant.cjs static/monochrome.test.cjs static/vehicle.test.cjs
node static/theme-ui.test.cjs
node static/theme-motion.test.cjs

git diff --check
```

GitHub Actions 配置了自动测试、Docker 构建、容器 HTTP 冒烟和 Compose 配置检查。具体执行结果可查看对应提交的运行记录。[GitHub Actions](https://github.com/677762/aurora-lite-web/actions)

浏览器验收时，还需实际检查地图操作、自动巡检、异常处理、轨迹回放及 PNG 下载。AI 扩展需结合实际运行的模型服务检查问答结果。

## 使用说明

- 项目用于二维教学仿真，火情、设备故障和现场图像均由仿真场景生成。
- 自动巡检由控制页面逐步驱动，演示时请保持该页面打开。
- 场景状态保存在服务进程内存中，重启服务会重新初始化场景。
- 仿真 PNG 保存在当前页面内存中，需要留档时请及时下载。
- 多个页面共享同一服务的场景。需要交接控制时，先明确暂停，再由接管页面开始巡检。
- 火情记录中的照片确认用于记录查看状态，清除火点通过地图中的火情工具操作。

## 个人贡献与 AI 辅助说明

本项目以个人作品提交。本人负责功能规划和整体框架设计，独立编写并提交初版 BFS 寻路代码，完成本地模型部署和项目启动，并通过实际操作小车对主要功能进行人工测试。

开发过程中使用 AI 辅助后续功能实现与代码修改，由本人提出具体需求、指导修改方向，并检查项目运行效果和页面反馈。

## 成果展示

以下图片来自当前项目的实际浏览器运行与下载结果。

![深色巡检工作台，1440px 桌面](docs/assets/workbench-dark-1440.png)

![单轮巡检完成，四个设备已检查并返回起点](docs/assets/patrol-completed-1440.png)

![模拟火情与设备故障生成的现场照片](docs/assets/fire-and-fault-photos.png)

浅色界面见 [1024px 桌面截图](docs/assets/workbench-light-1024.png)，下载的原始仿真图见 [火情 PNG](docs/assets/fire-evidence.png)。本次实际操作与测试结果见 [验收记录](docs/validation/2026-11-26.md)。

## 项目文档

| 文档 | 内容 |
| --- | --- |
| [架构说明](https://github.com/677762/aurora-lite-web/blob/main/docs/ARCHITECTURE.md) | 模块职责、数据流向与架构图 |
| [交付与演示指南](https://github.com/677762/aurora-lite-web/blob/main/docs/DELIVERY_GUIDE.md) | 演示步骤、验收记录及贡献材料 |
| [API 与业务规则](https://github.com/677762/aurora-lite-web/blob/main/docs/API_CONTRACT.md) | 接口字段、状态约定与巡检规则 |
| [本地启动说明](https://github.com/677762/aurora-lite-web/blob/main/LOCAL_LAUNCH.md) | 基础巡检与 AI 扩展的启动方式 |
| [本地 AI 配置说明](https://github.com/677762/aurora-lite-web/blob/main/AI_EXPERIMENT.md) | 模型准备、推理服务启动与 AI 扩展用法 |
| [结课提交清单](docs/SUBMISSION_CHECKLIST.md) | 提交材料、完成证据与待办事项 |
| [部署报名记录](docs/DEPLOYMENT_REGISTRATION.md) | 公开镜像、实际报名链接与公网验收步骤 |
