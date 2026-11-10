# AURORA Lite API 与阶段合同

版本：C0 / 2026-10-21。适用仓库：`677762/aurora-lite-web`。

本文是待分阶段实现的设计合同。C0 仅交付合同和协作规则；此时没有服务器、前端、功能测试或 CI 运行结果。后续实现按本文验收，不能把示例当成实际运行输出。

## 1. 目标、架构与固定场景

面向 Windows 桌面浏览器的巡检教学演示：18×12 栅格、4 台设备、手动移动、Python BFS 自动巡检、动态障碍、火情安全观察、仿真 PNG、日志、倍速、轨迹回放、真实指标及火情案件闭环。验收窗口宽度为 1440px 和 1024px，保留基础响应式布局，不增加手机专项或真实硬件集成。

Python `server.py` 中的 `World` 保存唯一权威状态；HTTP 层校验请求、调用 World、返回同一时刻的一致快照。JavaScript 只处理输入、显示、串行调度、图片和回放。后端不另启自动移动计时器，每次 `/api/step` 最多移动一格。若服务并发处理请求，所有读取快照和状态变更须通过同一同步边界，避免半次更新。

为使两端和测试有相同起点，C0 补定以下可重复的初始场景。将来改布局需更新合同及对应夹具。

| 项目 | 约定 |
| --- | --- |
| 坐标 | 左上角 `(0,0)`，x 向右、y 向下；坐标是整数，0≤x<18、0≤y<12 |
| Canvas | 内部分辨率 720×480，每格 40×40；CSS 缩放不改变坐标 |
| START | `[1,1]` |
| 固定墙 | `[6,2] [6,3] [6,4] [6,5] [11,1] [11,2] [11,3] [8,7] [9,7] [10,7] [11,7] [4,8] [4,9] [4,10] [15,5] [15,6] [15,7] [15,8]`（18 格，五段错位短墙），其余格初始无墙 |
| 设备 | D1/设备1 `[3,2]`；D2/设备2 `[3,9]`；D3/设备3 `[14,9]`；D4/设备4 `[14,2]` |
| 初始状态 | 无动态障碍、无火点；全部设备 fault=false、checked=false；mode=idle、steps=0、target=null、target_kind=null、path=[]、logs=[]、events=[] |

无火的设备格可通行；设备格不能放障碍，火情仅允许发生在设备检查点。固定墙、设备和 START 不重叠。reset 恢复上述场景。状态仅保存在当前服务进程内，不要求数据库；服务重启创建新 World，浏览器应重新初始化，不沿用旧页面的待发动作。

## 2. HTTP 与统一错误语义

所有 API 使用同源 `/api/...`，JSON 编码为 UTF-8，响应 `Content-Type: application/json; charset=utf-8`，状态响应禁用缓存。GET 不修改状态、计数或日志。

**GET `/api/state` 直接返回第 3 节的状态对象。** 这是读取接口的明确例外，仍可使用 `state = await api('/api/state')` 读取（写请求须遵守第 2.1 节）。所有 POST 成功均返回 HTTP 200 的封装，新增 POST 也遵循此格式：

```json
{"ok":true,"message":"操作成功","state":{"scene_id":1,"width":18,"height":12,"walls":[],"obstacles":[],"fires":[],"robot":[1,1],"mode":"idle","steps":0,"devices":[],"target":null,"target_kind":null,"path":[],"logs":[],"events":[]}}
```

上例是封装形状示例，嵌套 state 经过缩减；实际响应必须包含完整当前状态及当前阶段已接入的字段。第 3 节提供完整初始状态示例。

失败响应统一为以下形状，不包含伪造的成功 state；前端显示 message，并按需要重新 GET：

```json
{"ok":false,"message":"该位置不可通行"}
```

| HTTP | 条件 |
| --- | --- |
| 400 | JSON 语法错误、不是对象、缺字段、多余字段、类型错误、越界或业务非法操作 |
| 404 | 未知 API 路径；开发阶段尚未实现的接口也不得伪造成功 |
| 405 | 已实现的路径使用不支持的方法 |
| 409 | 服务实例、场景、版本或控制权冲突；本次写操作未执行 |
| 428 | 写请求缺少状态保护请求头；旧客户端须刷新或升级 |
| 413 | 请求体超过 65536 字节，在解析和变更状态前拒绝 |
| 500 | 未预期服务器错误；返回通用 message，详情仅记服务器诊断，不向浏览器暴露秘密 |

POST 要求 JSON 对象；空参数接口发送 `{}`。整数不接受布尔值、浮点数或数字字符串；方向和 ID 区分大小写。验证失败不能改变 World（包括 logs、events、steps、trail、metrics、incidents）。成功操作生成的日志使用易读中文，日志按旧到新排列；前端可反向显示。HTTP 解析失败也不能先执行半个业务动作。

### 2.1 多页面控制与过期命令保护

本节是稳定性修复新增的 HTTP 协议要求，覆盖第 5 节所有 POST，**不是可选兼容模式**。JSON 业务参数保持不变，但前后端须同步升级；旧页面重新加载后才能操作，缺少保护头的旧脚本会收到 428。只读 GET/HEAD 不需要这些请求头。直接调用 Python World 的业务测试不经过 HTTP 控制层。

GET 状态及 POST 成功 state 都新增必填 `control`：

```json
{"control":{"instance_id":"本次服务实例的唯一标识","revision":0,"owner_id":null}}
```

- instance_id：非空字符串，每次创建 HTTP 服务生成新的随机标识。服务重启后即使 scene_id 从 1 重用，旧请求也不能操作新服务。
- revision：非负安全整数；新服务为 0，每个成功 POST 加 1（包括业务上幂等的成功操作）；reset 不清零。GET、失败请求、409/428 不递增。
- owner_id：控制页面的标识字符串或 null。标识只用于防止多个页面相互干扰，不是身份认证、访问权限或安全令牌。部署仍限定可信教学环境。

所有 POST 必须附带最近已成功读取/执行的状态对应请求头：

| 请求头 | 值 |
| --- | --- |
| X-Aurora-Instance | state.control.instance_id |
| X-Aurora-Scene | state.scene_id 的十进制整数文本 |
| X-Aurora-Revision | state.control.revision 的十进制整数文本 |
| X-Aurora-Client | 本页面生命周期内固定的独立随机 ID，1–80 个 ASCII 字母、数字、下划线或连字符；不同页面不能共享此 ID |

HTTP 请求先验证正文及业务字段集合，再在 World 的同一把锁内核对实例、场景、版本和控制权，并执行业务变更、递增版本及生成快照。不得先执行再判断过期。版本保护使两个相同版本的并发命令最多成功一个。响应网络写入不持有 World 锁。

单一控制策略：

- `/api/start` 成功时占用控制权；另一页面不能 start、step、换轮、出发或编辑。`step/next/depart` 必须由已持有控制权的页面发出。
- 原控制页面可串行编辑、上报照片及确认案件；其他页面显示只读提示，可刷新、看地图及回放。
- 任意页面可以使用**当前**实例/场景/版本明确点击 pause 或 reset；成功后释放控制权，旧版本步进失效。另一页面需再次明确点击 start 才取得控制权，不自动抢占。
- 控制权不按计时自动过期。关闭控制页面、重新加载页面或巡检完成后，如果其他页面要接管，先刷新当前状态并暂停，再开始。若暂停时又有一步完成导致 409，先展示最新状态，由用户重试，不悄悄暂停更新后的意图。
- 自动巡检发现控制归属、服务实例、场景或不符合预期的轮次变化时停止本页调度。服务实例变化还要清除旧照片、历史基线、回放及旧按钮回调，即使 scene_id 相同。

前端对 409/428 和普通写请求错误只读取权威状态，不自动重发原写操作。已发出的写请求超时不能视为失败或取消成功：保留串行队列等待其结果，暂停/重置不得越过该请求。只读 GET 则在 8 秒后通过 AbortController 取消，并用 Promise.race 结束等待（包含 JSON 读取），释放刷新按钮；超时后由用户显式重试，晚到结果不得覆盖新快照。恢复 GET 同样有超时。等待中手动暂停/重置使旧读取回调失效，但不能让旧场景动作被悄悄改为新场景动作。

验收新增：所有写端点无保护头拒绝且状态不变；双页面并发 start 仅一个成功；旧场景/旧实例/重复版本命令拒绝且无移动；显式暂停可交接控制权；初始 GET、JSON 和恢复 GET 挂起均可超时释放；变更结果不明时不重复发送；使用真实 HTTP 服务连接两个前端控制器验证 reset 后旧页 step 不移动新场景。

## 3. 基础状态及类型（D1 起）

以下字段名称和类型保持兼容；D1 中未来功能尚未实现时，也应返回其基础字段的空值或初始值。新字段只能按相应阶段增加，不能删改旧字段。

| 字段 | 类型与含义 |
| --- | --- |
| control | HTTP 控制元数据，必填；instance_id、revision、owner_id 见第 2.1 节 |
| scene_id | 正整数；新 World 从 1 开始，仅成功 reset 加 1，其余请求不变 |
| width / height | 整数，固定 18 / 12 |
| walls / obstacles | 坐标对数组 `[[x,y],...]`，分别为固定墙和动态障碍；各自无重复 |
| fires | 火点对象数组，结构见下文；仅含当前未清除火点 |
| robot | 坐标对 `[x,y]`，始终处于可通行格 |
| mode | `idle`、`running`、`paused`、`complete` 之一 |
| steps | 非负整数；本场景手动与自动成功移动的总格数 |
| devices | 4 个设备对象，按 D1～D4 排列 |
| target | 当前目标 ID 字符串，或 null；不是坐标 |
| target_kind | `fire`、`device`、`home` 或 null（返程时 target="START"）；与 target 同时为空或同时非空 |
| path | 当前计划坐标对数组；有路时包括当前 robot 和目标到达格；无目标或无路为 `[]`；已经在到达格为 `[robot]` |
| logs | 字符串数组，旧到新；reset 后为 `[]` |
| events | 事件对象数组，按 ID 递增；本场景保留，不随 GET 消耗；reset 清空 |

设备结构：`{"id":"D1","name":"设备1","x":3,"y":2,"fault":false,"checked":false}`。火点结构：`{"id":"F1","x":3,"y":2,"observed":false}`。火情 ID 在场景内递增、不复用；同一格移除后再添加是新火情 ID。reset 重启火情编号和事件编号；必须用 `(scene_id,id)` 联合识别。

拍照事件结构如下。id 是场景内递增的正整数；category 仅 `fire` 或 `device`，另一类 ID 明确为 null；name 是展示名称。x/y 是被观察的火点或设备坐标，不是机器人位置。

```json
{"id":7,"type":"photo_required","round_id":1,"category":"fire","fire_id":"F1","device_id":null,"name":"火情 F1","x":3,"y":2}
```

设备事件为 `category="device"`、`fire_id=null`、`device_id="D1"`，其余字段和类型相同。round_id 为事件所属巡检轮号。只有异常设备在每轮首次完成检查时生成一次设备拍照事件；正常设备不生成。火点在首次安全观察时生成一次火情事件。重复 step、暂停重启、GET 都不重复发出同一目标事件。

完整 D1 初始状态（D8/D9/D10 字段尚未接入）：

```json
{
  "control":{"instance_id":"example-service","revision":0,"owner_id":null},
  "scene_id":1,"width":18,"height":12,
  "walls":[[6,2],[6,3],[6,4],[6,5],[11,1],[11,2],[11,3],[8,7],[9,7],[10,7],[11,7],[4,8],[4,9],[4,10],[15,5],[15,6],[15,7],[15,8]],
  "obstacles":[],"fires":[],"robot":[1,1],"mode":"idle","steps":0,
  "devices":[
    {"id":"D1","name":"设备1","x":3,"y":2,"fault":false,"checked":false},
    {"id":"D2","name":"设备2","x":3,"y":9,"fault":false,"checked":false},
    {"id":"D3","name":"设备3","x":14,"y":9,"fault":false,"checked":false},
    {"id":"D4","name":"设备4","x":14,"y":2,"fault":false,"checked":false}
  ],
  "target":null,"target_kind":null,"path":[],"logs":[],"events":[]
}
```

## 4. 移动、规划与模式

BFS 只在 Python 中用 `collections.deque` 实现，四邻接、每步等权。墙、动态障碍、全部 fires 坐标禁止进入，包括 observed=true、photographed 或 acknowledged 的火点。越界不可通行。相同最短路使用固定邻居顺序：上、右、下、左。

固定流程为 **START→D1→D2→D3→D4→START**。仅选择当前轮编号最小的未检查设备，火情不插队。轮到起火检查点时，在安全可达四邻格观察并完成该点检查；同距离安全邻格按到达格 `(y,x)` 升序选择。已 observed 火格始终禁行。全部设备检查后，用相同 BFS 实际逐格返回 START，返程计入 steps 和 trail，不传送。

当前顺序检查点或返程无路时 mode=paused、path=[]，保留当前目标等待道路恢复，不跳过该点。没有可通行四邻格时明确提示无出口。清障后保留自动意图则继续；明确暂停后须点击开始。

必填 navigation：`{"waiting":false,"trapped":false,"blocked":[]}`。waiting 表示保留自动意图的受阻等待，不包括起点停靠。blocked 列出不可达的尚未检查目标（起火点只列 fire，其他点列 device）；返程受阻包含 `{"kind":"home","id":"START"}`。GET 只读计算，不推进任务。

complete 表示本轮全部检查点已按顺序巡检且实际回到 START；不表示 PNG 成功、人工确认或灭火。已经过的检查点随后新起火不折返，列入 patrol.deferred_fire_ids，下一轮处理；最后一轮须明确显示仍未观察，不能声称全部火情已处理。

| 接口 | 请求 | 行为与限制 | 引入阶段 |
| --- | --- | --- | --- |
| GET `/api/state` | 无请求体 | 原始状态快照，只读 | D1 |
| POST `/api/move` | `{"direction":"up"}` | up/down/left/right；running 时拒绝；合法时移动一格、steps+1 | D3 |
| POST `/api/reset` | `{}` | 任意模式恢复初始场景，scene_id+1，清空事件、日志、历史和计数 | D3 |
| POST `/api/start` | `{}` | 按第 4.1 节配置开始或继续本轮，不移动或拍照；当前顺序目标可达则 running，否则 paused；返程结束才 complete；停靠期限未到则继续停靠；重复 start 不重抽火情 | D4 |
| POST `/api/pause` | `{}` | 取消自动巡检意图，包括受阻等待；running 改 paused，其他模式保持原值；重复调用不重复添加日志 | D4 |
| POST `/api/step` | `{}` | 仅 running；执行一次下述自动转换；非 running 返回 400 | D4 |

手动移动不自动把设备标为 checked，也不发拍照事件；自动 step 才处理到达任务。手动移动后重新计算已有待办计划；mode 保持 idle 或 paused；若此前 complete，移动成功后进入 paused。成功手动移动取消受阻等待的自动恢复意图；失败移动不改变坐标、步数、轨迹或其他状态。

一次自动 step 先验证/重算计划；有路则最多前进一格，成功位移才 steps+1。若本次到达目标（或调用开始时已在目标格），立即完成该目标的一次检查/观察，并计算下一计划，但不再移动第二格或处理另一坐标的目标；起火检查点在同一安全观察步骤完成该点检查，规则见下文。无位移的检查、观察、完成或安全暂停均不增加 steps。D5 起，火情观察把 observed 置 true 并发事件；设备检查把 checked 置 true，fault=true 时发设备事件。

自动火情规则见第 4.1 节。每次抽取对可用检查点按 `(y,x)` 排序独立判断 `random.random() < fire_probability / 100`，可能 0 至 4 处起火。候选排除墙、障碍、机器人和已有火点，不覆盖已有火情。抽取在锁内执行，不移动、检查、观察或发拍照事件，不增加 replans；重复 start、暂停继续和刷新不重抽。

火情只发生在检查点。自动 step 在安全四邻格观察火情时，同时完成该坐标尚未 checked 的检查点（checked=true），避免之后尝试进入火格；若该点 fault=true，保留一次设备异常事件，与火情事件共享递增编号，火情事件在前。已经 checked 的检查点再次起火只显示火情标记，留待下一轮按顺序观察，本轮不倒退，也不重复设备事件。此步不处理另一检查点、不额外移动。前端生成 PNG 并成功上报后继续巡检，不等待人工确认；无路、请求失败或 PNG 失败仍按既有规则停止并反馈。人工确认始终不会清火或移动机器人。

## 4.1. 周期巡检、停靠与归档（2026-11-09 补充）

新增必填 `patrol`，包含 config、round_id、phase、depart_at、auto_requested、history、deferred_fire_ids。初始 round_id=0、phase=ready、depart_at=null、auto_requested=false、两个列表为空。

- config：mode=single/cycle；rounds 为 1–20 整数（single 必须 1）；fire_rule=off/first_start/per_round；fire_probability 为 0–100 整数；rest_seconds 为 0–60 整数。默认 cycle、5、per_round、25、6；前端切换周期时预设 5 轮和每轮独立抽取；概率与停靠输入保留，首次载入或重置默认 25%、6 秒。
- POST `/api/patrol/config` 必须提交完整五字段，只允许首次 start 前配置。类型/范围/多余字段错误均 400，状态不变。
- phase=ready/active/resting/finished。首次 start 建立第 1 轮；first_start 只首轮抽取，per_round 每轮抽取，off 不自动抽取。手动随机火情按钮仍仅新增一个可用检查点火情。
- 每轮实际返程结束时保存独立 history：round_id、该轮 steps 增量、end_robot、devices、fires、event_ids 深复制。后续移动/编辑不回写历史。已观察火情数按该轮 event_ids 对应的火情事件统计，不因返程前手动清火而漏计；有拍照事件的案件按该事件所属的已归档轮次标注，尚未返程不提前标为归档。归档不等于人工确认或灭火。
- POST `/api/patrol/next` 请求严格为 `{ "scene_id": 1, "round_id": 1 }`，表示接续该已完成轮次。必须当前场景/轮号匹配、机器人在 START、检查完成、保留自动意图、有下一轮且无 photo_pending 案件。无效请求 400 不变更；已经切换的上一轮请求幂等回读，不重复切换。
- 换轮保留真实位置、累计 steps/trail/replans、墙/障碍/故障、事件、案件和本页 PNG；重置 checked，清除已观察的模拟火点，保留迟到且未观察的火点；独立抽取下一轮火情。在 START 进入 resting，depart_at 为 UTC 毫秒截止时刻；默认停靠 **6 秒**，火点在停靠期间即可见。
- 前端串行队列在照片成功并上报后调用 next，停靠到期调用 POST `/api/patrol/depart`，严格请求 `{ "scene_id": 1, "round_id": 2 }`。后端在同一锁内确认场景、轮号、resting 和自动意图；其他页面已经暂停、重置或出发时返回 400，不能被旧计时器重新启动。期限未到仍保持停靠，期限到后才开始本轮；无后端计时器。手动继续仍调用 start，沿用火情与原停靠期限。倍速不缩短停靠时间。最后一轮返程后停止，不抽取不存在的下一轮。
- 已观察火点归档清除不会将案件伪改为 cleared/acknowledged；旧轮照片仍可确认，按唯一场景/事件/火情 ID 关联，不影响新轮。界面标明归档轮次。
- reset 清除全部轮次、历史、事件、案件和计数，恢复默认配置。历史只在当前服务进程内；PNG 只保留当前页面，重载不声称恢复原图。

## 5. 地图编辑、故障和安全重规划

| 接口 | 请求 | 成功行为 | 引入阶段 |
| --- | --- | --- | --- |
| POST `/api/fire` | `{"x":3,"y":2}` | 同格有火则移除；否则仅允许在可用检查点添加 observed=false 新火点并记火情日志；空地返回 400 | D5 |
| POST `/api/random-fire` | `{}` | 从当前可用检查点中等概率选一个并新增火情；一次只新增一处，不移除已有火点；无候选返回 400 | D5 |
| POST `/api/obstacle` | `{"x":5,"y":4}` | 切换该格动态障碍；固定墙不能编辑 | D6 |
| POST `/api/fault` | `{"device_id":"D1"}` | 切换尚未 checked 设备的 fault；不存在或已 checked 的设备返回 400 | D6 |

新增火点只能占用设备检查点，且不得占用墙、障碍、机器人或现有火点；新增动态障碍仍不得占用墙、火点、机器人或任何设备。移除只针对原有同类对象。新增火点不要求所有剩余任务仍可达；统一采用“允许合法编辑，无法安全继续时暂停”的策略，不偷偷穿火格。场景内的 START 在机器人离开后可添加障碍，但它不是检查点，不可添加火情，reset 仍恢复干净初始场景。

成功火点/障碍编辑立即从当前位置重算当前顺序目标，不移动、不增加步数、不重新抽取自动火情。有自动意图时，当前点或返程可达则 running，否则 paused；停靠期间保持 paused 和原截止时刻。没有自动意图时保持 idle/paused。清障不能跳号，火情不改变检查点顺序。故障切换不影响通行和顺序。人工确认不清火。

明确 pause、成功手动移动和 reset 取消自动意图；最终轮 complete 取消自动意图，中间轮 complete 保留意图以接续换轮。手动移动后的开始沿用本轮及原抽取结果。

## 6. 前端调度、事件与 PNG

C4 起只有一个自动循环：等待本次 `/api/step` 返回，并完成权威状态刷新和绘制，才安排下一次延迟；请求或绘制失败则停止循环并反馈。所有变更请求通过同一串行队列，避免编辑、step、reset 并发乱序。快速连点 start 不产生两个循环。

受阻等待期间保留当前页自动调度，每秒只 GET 查询一次，不反复发送 step；后端编辑恢复 running 后，才按当前倍速继续逐步巡检。编辑后的计划替换旧定时回调，不产生第二条循环。暂停/重置取消等待；页面刷新、场景变化、请求或 PNG 失败停止本页自动调度，须用户点击开始接续。界面持续列出受阻目标与等待原因，手动移动需先暂停。

C5 倍速仅在浏览器本地：0.5×/1×/2×/4× 对应下一次步进延迟 800/400/200/100ms；1× 默认。允许当前等待结束后采用新速度，也可取消等待后重新安排；不能额外发送一次 step。不增加速度 API，不改 BFS 或碰撞逻辑。

暂停/reset 点击时立即取消定时器并推进本地循环代号，使旧回调不能重新调度；已在途请求无法撤销，先等其完成再串行发送 pause/reset，最终以服务器响应为准。忽略过期回调的 UI 更新，不能声称点击瞬间能撤回服务器已经执行的一步。pause/reset 请求失败时显示实际状态，自动循环保持停止。

首次 GET 成功时，把返回的事件 ID 作为历史基线，不自动补拍。scene_id 变化时清空旧事件去重、旧图片引用、待上报请求及回放，重新建立该场景基线。当前页面运行中发现的新 photo_required，按 ID 顺序处理。暂停/重置回调也必须核对 scene_id，旧照片不能提交给新场景。

C6 使用后端真实状态绘制场景 Canvas 后生成 `image/png`。observed 的文字是“已观察／待生成照片”，不能写成“已拍照”。生成失败保留错误和显式重试，不调用完成接口。页面刷新前的历史 photo_pending 可提供用户主动重试入口；禁止初次加载就自动重拍或伪造成功。

C10 按 `(scene_id,event_id)` 管理图片和上报状态。先成功生成 PNG、展示照片和下载入口，再调用 `/api/photo/complete`。接口暂时失败时重试同一事件和同一份 PNG，不重复生成不同证据。火点已清除则显示案件终态，不再自动上报。设备异常图片照常生成和下载，不调用火情完成或确认接口。无需上传图片、访问摄像头或保存图片到服务端。

指针坐标按 Canvas 的 `getBoundingClientRect()` 比例换算至内部分辨率，再换算格子；边界外拒绝，不截断成错误格。键盘方向键/WASD 与按钮使用相同移动接口；输入控件聚焦或回放时不触发移动。火情保留地图标记与普通状态文字，不发机器人报警或声音，不因此改变巡检顺序。

## 7. D8 轨迹与 C8 回放

D8 合并后状态增加 `trail`（坐标对数组）和 `trail_truncated`（布尔）。trail 初始 `[START]`，只在手动或自动成功位移时追加，旧到新；失败、GET、无位移事件不追加。保留最新最多 1000 个位置，首次丢弃旧点后 trail_truncated=true，持续到 reset；初始点可能因截断被丢弃。reset 重建 `[START]` 和 false。

```json
{"trail":[[1,1],[2,1]],"trail_truncated":false}
```

C8 只允许 paused/complete 启动；读取一次 trail 快照，绘制半透明历史位置虚影和进度，本体仍画在真实 robot。播放、暂停、拖动仅影响浏览器，不调用 move/step、不写 state.robot、不改变 steps。回放期间禁用所有会修改后端的控制；如果外部 reset、scene_id 变化或后端业务状态变化，则退出并删除虚影。单纯相同状态的 GET 不退出。所有 PNG 使用不含虚影的真实场景画布。截断时显示“最近 1000 个位置”，不能称完整历史。

## 8. D9 指标与 C9 看板

D9 合并后增加 metrics，全部由 Python 计算/维护，不能由浏览器猜测；GET、刷新和回放不增加指标。

```json
{"metrics":{"steps":12,"devices_checked":2,"devices_total":4,"completion_pct":50,"fires_active":1,"fire_photos_requested":1,"replans":2}}
```

| 字段 | 规则 |
| --- | --- |
| steps | 与顶层 steps 相等，非负整数 |
| devices_checked / devices_total | checked=true 的数量 / 全部设备数量，当前 total=4 |
| completion_pct | `round(100*devices_checked/devices_total)`；无设备时 100 |
| fires_active | fires 长度，包括已观察/已确认但尚未清除的火点 |
| fire_photos_requested | 当前 fires 中 observed=true 的数量，不是成功 PNG 总数 |
| replans | 成功火点/障碍编辑实际改变计划的次数，reset 后为 0 |

replans 在同一机器人位置比较编辑前后 `(target_kind,target_id,path)`，不同才加 1；target_id 就是状态 target。ordinary step 的路径缩短、普通 BFS 调用、start、fault、失败编辑、GET 都不计数。一次编辑最多 +1，即使内部调用多次 BFS。看板标签为“地图变化触发的重规划次数”。reset 后 steps=0、checked=0、completion_pct=0、fires_active=0、fire_photos_requested=0、replans=0。

## 9. D10 案件与 C10 闭环

D10 合并后增加 incidents 数组，按火情创建顺序排列；一个火情一条案件。字段 id 与 fire_id 相等，坐标固定，photo_event_id 在发事件前为 null，之后为该火情唯一事件 ID。清除火点也保留案件至 reset；不要求跨进程/场景持久化。

```json
{"incidents":[{"id":"F1","fire_id":"F1","x":3,"y":2,"status":"photographed","photo_event_id":7}]}
```

| 状态 | 进入条件 |
| --- | --- |
| alerted | 火点添加成功，显示火情标记与普通提示 |
| photo_pending | 到达安全四邻格，observed=true，生成一次 photo_required |
| photographed | 前端 PNG 生成并展示后，完成接口成功 |
| acknowledged | 用户确认已查看照片，确认接口成功；火点仍在、仍禁行 |
| cleared | 用户通过旧 fire toggle 主动移除火点，解除该火格禁行 |

正常流转 alerted → photo_pending → photographed → acknowledged → cleared；任何未 cleared 状态都允许用户提前清除，直接进入 cleared，不能补写“已拍照”。移除后同格新火点是新案件，旧事件不能操作新案件。

| 接口 | 请求 | 校验与幂等规则 |
| --- | --- | --- |
| POST `/api/photo/complete` | `{"scene_id":3,"event_id":7}` | 仅接受当前场景真实火情 photo_required；对应 photo_pending 变 photographed；photographed/acknowledged 重试成功且不倒退、不重复记日志或计数；旧场景、未知事件、设备事件或 cleared 返回 400 |
| POST `/api/fire/ack` | `{"scene_id":3,"fire_id":"F1"}` | 仅 photographed/acknowledged 可成功进入/保持 acknowledged；重复确认不重复变更；旧场景、未知火情、未拍照或 cleared 返回 400 |

两接口沿用 POST 成功与错误封装；不改变 robot、steps、trail、通行集合或原 photo_required。photo_required 表示拍照请求，不等于 PNG 成功。人工确认与“清除火点”必须是两个明确不同的 UI 动作。设备异常不进入 incidents。

## 10. 阶段依赖与字段迁移

以下为既定阶段编号；保留原路线的 D8 编号，不虚构 D7。修正附件中把倍速写成 C7 的标题：倍速是 C5，C7 是地图编辑和日志。

| 序号 | 阶段 / 责任人 | 最低交付 | 前置合并 |
| --- | --- | --- | --- |
| 00 | C0 / Codex | 仅 AGENTS.md、docs/API_CONTRACT.md | 初始 main |
| 01 | D1 / DSH | server.py 基础服务与完整基础状态 | C0 |
| 02 | C1 / Codex | index.html、#map、可访问控件、照片/日志/升级预留区 | C0 |
| 03 | D2 / DSH | Python BFS、最短路与无路测试 | D1 |
| 04 | C2 / Codex | 桌面布局、响应式、可辨认火情提示 | C1 |
| 05 | D3 / DSH | 手动移动与 reset | D2 |
| 06 | C3 / Codex | Canvas 联调真实基础状态 | C1、C2、D1 |
| 07 | D4 / DSH | start/pause/step 与设备巡检 | D2、D3 |
| 08 | C4 / Codex | 控件、键盘、串行循环、旧回调失效 | C3、D3、D4 |
| 09 | C5 / Codex | 四档本地倍速 | C4 |
| 10 | D5 / DSH | 火情 toggle、随机火点、顺序规划、观察事件 | D4 |
| 11 | C6 / Codex | 火情编辑、提示、仿真 PNG | D5、C3 |
| 12 | D6 / DSH | 障碍、故障与重规划 | D5 |
| 13 | C7 / Codex | 地图编辑、异常按钮、真实日志 | D6、C6 |
| 14 | D8 / DSH | trail 与截断语义 | D3、D4 |
| 15 | C8 / Codex | 虚影回放与状态保护 | D8、C4 |
| 16 | D9 / DSH | metrics 与真实计数 | D8、D6 |
| 17 | C9 / Codex | 指标看板 | D9 |
| 18 | D10 / DSH | incidents、photo/complete、fire/ack | D5 |
| 19 | C10 / Codex | 幂等照片上报与人工确认 UI | D10、C6 |
| 20 | D11 / DSH | 完整测试、CI，获授权的 Docker | D10、C10 |
| 21 | C11 / Codex | README、main 上全流程总验收 | 以上全部 |

D8/D9/D10 合并前，前端容忍 trail/metrics/incidents 缺失并显示“未接入”，不捏造数字或空数组冒充已接入。对应阶段合并并测试通过后，新增字段成为每次 GET 和 POST state 的必填项。新增接口仅在所属阶段实现；不同阶段的缺失能力必须如实报告。C1 可只验 HTML 和 ID，尚无资源造成的 404 不能描述为页面功能全通。

## 11. 分阶段验收证据

C0 检查合同完整性、JSON 示例语法、阶段对应和差异格式，仅提交两份 Markdown；不宣称功能、CI、Docker 已验证。后续阶段按实际改动运行适当测试，至少覆盖：

- D2/D3：BFS 最短性、四邻接、无路与禁行；非法方向、类型、越界、running 手动移动失败均 400 且状态不变；reset 恢复固定场景并增加 scene_id。
- D4/D5/D6：每次最多一格、到达检查、固定顺序、安全邻格、当前点受阻等待、返程受阻不结束、清障恢复且主动暂停不恢复、观察后火格仍禁行、每目标事件一次、移除与重规划、非法编辑不变更状态。
- C4/C5：快速 start/pause/reset、慢响应、切换速度、请求失败，证明无重叠 step 和旧回调重启；延迟在上次请求及绘制完成后计算。
- D8/C8：手动和自动真实位移才写轨迹、1000 点截断、reset；回放前后 robot/steps 相等，回放不调用移动接口，外部变化退出，截图没有虚影。
- D9/C9：GET 和刷新不增加计数；有/无实际计划变化的地图编辑分别计数；火点 observed 指标不冒充 PNG 成功。
- D10/C10：PNG 失败不提交完成；事件重复上报和重复确认幂等、ack 后完成重试不倒退；旧场景/未知/设备事件/已清除返回 400；提前清除保留真实终态历史；确认不移除火格。
- D11/C11：按合同实现并实际运行测试和 CI；Docker 仅在确实构建/运行后报告验证结果。main 上完成火情、照片、案件、手动/自动、编辑、倍速、回放、指标和日志全流程，并记录桌面两档窗口检查结果。

## 12. 本合同明确的设计补充

用户附件给出目标和骨架；C0 为消除实现歧义补定了可重复初始布局、GET 例外、字段类型、确定性选路、模式转换、无路安全暂停、请求校验、事件去重和幂等不倒退。推进节奏采用用户后续确认的按阶段授权，替代附件的每个小步骤停下要求；沿用现有仓库，替代附件中的新建仓库要求。以上是本次合同设计决定，不声称原附件逐字规定了这些细节。
