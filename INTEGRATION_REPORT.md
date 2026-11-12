# Aurora 双主题、车辆与本地 AI 集成

本分支基于 eca450455c211a41bfcf8c9085ecb8dc4cfbcd16，保留 Python World 作为二维教学仿真的唯一权威状态源。不连接真实机器人、摄像头或消防设备。

## 功能

- 浅色/深色主题、弹性拖动开关和连续配色过渡；支持键盘与减弱动效设置。
- 上方轮次、分段进度和下一任务与下方设置及真实状态对应。未启动时显示待启动设置，运行后读取后端配置和巡检阶段；不保留示例写死值。
- Canvas 小车采用四轮、车窗、车灯和雷达外形，替换旧圆形 R 标记；亮、暗及中间主题保持轮廓可辨，设备同格时保留设备编号。
- 转向为约 220ms 的最短角平滑旋转。方向仅由与当前位置匹配的实际 trail 相邻移动推导，规划 path 不被当作已执行动作。方向属于显示推导，不新增后端 heading。
- 车辆位置即时采用后端格点，不插入虚假的移动轨迹。快速更新从当前显示角接续；暂停、重置、回放、页面隐藏和减弱动效会取消旧动画。明确的手动移动仍可产生转向。
- 暂停/重置响应及错误后状态恢复使用动作级停止动画选项，覆盖后端仍保持 idle 的情况；不依赖仅检查 paused 模式。
- 坐标、选格、碰撞、串行巡检请求及照片证据规则不变。PNG 使用确定的实际快照，不包含回放虚影或动画中间姿态，失败重试仍使用原发现快照。

## 普通入口与 AI 入口

普通入口使用 server.py；带 AI 入口使用 ai_server.py，含完整只读问答界面和服务端模块。两者分别维护自己的内存场景。

AI 从 Python World 快照回答教学状态问题，不执行车控，不提供真实传感器读数，不连接外部 AI 服务。模型权重、运行器、日志和机器专用桌面启动器不属于仓库源码。

运行步骤见 [LOCAL_LAUNCH.md](LOCAL_LAUNCH.md)，模型来源、指纹及安全边界见 [AI_EXPERIMENT.md](AI_EXPERIMENT.md)。前端静态资源按请求读取并发送 no-store；现有应用只需刷新页面即可加载此次界面修复。

## 验证

- Python 完整测试：369 项通过。最后的暂停动画修正只改前端，后端代码保持不变。
- 前端、控制器、AI 界面、HTML 契约及车辆测试：173 项通过。
- 主题输入和 DOM 替身测试：38 项通过。
- 主题动效纯数值测试：16 项通过。
- 独立车辆绘制/转向专项：25 项通过，已包含在上述 173 项中。
- 真实普通服务 HTTP 冒烟：26 项通过；最终普通/AI 页面与资源交付检查：16 项通过，响应字节与本地最终文件一致。
- JavaScript 语法与 git diff --check 通过。新增回归已纳入 CI。

可复现命令：

```powershell
python -B -m unittest discover -s tests -v
node --test tests/test_app.cjs static/app.test.cjs tests/test_assistant.cjs static/monochrome.test.cjs static/vehicle.test.cjs
node static/theme-ui.test.cjs
node static/theme-motion.test.cjs
node --check static/app.js
git diff --check
```

## 验收限制

- 自动绘图和 DOM 替身测试不能代替真实浏览器像素、鼠标手感及辅助技术验收；这些视觉与交互验收尚未完成。
- 本轮没有重新运行真实 Qwen3-1.7B 推理。AI 后端、助手逻辑及 assistant.js 与基线相同；HTTP 交付通过不等同于模型推理测试。
- 本分支为独立实验集成，未部署。测试仅使用自己的临时服务，未停止用户已运行的服务。
