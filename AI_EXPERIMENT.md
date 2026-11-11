# AURORA 本地只读 AI：Qwen3-1.7B 实验版

本分支基于原巡检版本 af82a8a00ae51a354d1fc481612cb87985c3b665。原版项目与预 AI 备份独立保留。

模型只识别 status、devices、fires、report、explain、control、unknown 七类问题；事实答案由 Python 从 World 权威快照生成。模型不执行车控、不决定数值，不接真实车辆或外部 AI 服务。

## 本地运行

需要 Python 3.13 标准库，以及支持 JSON schema 和 Qwen3 模板的 llama.cpp 服务。模型和运行器不纳入 Git，必须单独准备。Node.js 24 仅用于测试。

官方模型：[Qwen3-1.7B-Q8_0.gguf](https://huggingface.co/Qwen/Qwen3-1.7B-GGUF/blob/90862c4b9d2787eaed51d12237eafdfe7c5f6077/Qwen3-1.7B-Q8_0.gguf)。

- 大小：1,834,426,016 字节
- SHA256：061b54daade076b5d3362dac252678d17da8c68f07560be70818cace6590cb1a
- 已测试运行器：llama.cpp b12282，CPU 4 线程，上下文 2048，单并发，关闭 thinking

在保存模型的目录中启动模型服务；将 llama-server 替换成运行器所在路径：

```powershell
llama-server -m ./Qwen3-1.7B-Q8_0.gguf --host 127.0.0.1 --port 18081 -c 2048 -t 4 -tb 4 -ngl 0 -np 1 --jinja --reasoning off --alias local-qwen3-1.7b
```

在本仓库根目录启动应用：

```powershell
python -B ai_server.py --port 8004
```

访问 http://127.0.0.1:8004/。两个服务仅绑定本机回环。模型端口固定为 18081；若端口被占用，请先确认占用来源，不要结束不明进程。现有桌面启动器属于本机部署文件，保留在本地，但不随源码提交。

## 边界与已知限制

- 支持状态、设备检查、模拟火情/照片案件、巡检摘要及等待原因。
- 观察请求、PNG 完成上报、人工确认、清除分别呈现；确认照片或完成巡检不代表实际灭火。
- 没有真实温度、电量、摄像头或跨重启历史。原有巡检按钮保持原功能，AI 问答只读。
- 分类仍可能误判。例如“刚完成那轮走了多少步？”可能被归为总体状态，显示累计步数。查看上一轮数据时明确询问“最近完成的一轮报告”。
- 问题限制 500 字，同一时刻只允许一个推理请求；模型失败、超时或非法输出会显示错误，不伪造答案。
- 前端不再重复展示用户要求移除的说明段落，但保留安全拒答、未知状态和快照标记，后端安全限制不变。

## 验证

```powershell
python -B -m unittest discover -s tests -v
node --test tests/test_app.cjs static/app.test.cjs tests/test_assistant.cjs
git diff --check
```

自动测试使用隔离状态与模拟 DOM，不能代替真实浏览器布局验收。模型需另行启动和实测；上述测试通过不代表自然语言分类完全可靠。

本地替换时，在固定提示词、相同 Q8_0 精度和 CPU 配置下，1.7B 的回归类别匹配为 48/50，另外 35 种新问法为 35/35。样本包含重复场景，不是通用准确率；仍有上述范围混淆。没有训练或用验收问题调参。原始测量、运行日志与系统路径只保留在本地 evidence 目录，不纳入 Git。
