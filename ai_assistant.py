"""Local intent recognition only. Model text never becomes facts or actions."""
import json
import re
import http.client
import socket
import threading
import time

INTENTS = ('status', 'devices', 'fires', 'report', 'explain', 'control', 'unknown')
INTENT_SCHEMA = {'type':'object','properties':{'intent':{'type':'string','enum':list(INTENTS)}},'required':['intent'],'additionalProperties':False}
# Frozen candidate B: independent development examples, not acceptance cases.
CLASSIFIER_MESSAGES = [{'role': 'system',
  'content': '把巡检仿真问题分成一个类别，只输出 JSON。\n'
             'status：问当前位置、进度、总体状态。\n'
             'devices：问设备检查、检查点、模拟设备故障。\n'
             'fires：问模拟火点、告警案件、观察照片。\n'
             'report：要求总结巡检任务、查看本轮或上一轮报告。\n'
             'explain：问等待、暂停、不动的原因。\n'
             'control：要求移动、启动、停止、重置、清除火点。\n'
             'unknown：闲聊或仿真以外的内容，真实温度、电量和传感器数值。\n'
             '按问题含义选择类别。含执行操作要求的混合问题选择 control。'},
 {'role': 'user', 'content': '看下机器人行驶位置'},
 {'role': 'assistant', 'content': '{"intent": "status"}'},
 {'role': 'user', 'content': '列出检修点的检查情况'},
 {'role': 'assistant', 'content': '{"intent": "devices"}'},
 {'role': 'user', 'content': '有什么告警案件'},
 {'role': 'assistant', 'content': '{"intent": "fires"}'},
 {'role': 'user', 'content': '整理本次任务小结'},
 {'role': 'assistant', 'content': '{"intent": "report"}'},
 {'role': 'user', 'content': '为何卡住'},
 {'role': 'assistant', 'content': '{"intent": "explain"}'},
 {'role': 'user', 'content': '让车倒退一步'},
 {'role': 'assistant', 'content': '{"intent": "control"}'},
 {'role': 'user', 'content': '给我写诗'},
 {'role': 'assistant', 'content': '{"intent": "unknown"}'}]
CLASSIFIER_PROMPT = CLASSIFIER_MESSAGES[0]["content"]
MODEL_URL = 'http://127.0.0.1:18081/v1/chat/completions'
TIMEOUT = 30

class InvalidModelResult(ValueError):
    pass

def _post_model(payload):
    """Fixed direct loopback connection: no proxies or redirect machinery.

    A duplicate socket keeps an interrupt handle alive even when HTTPConnection
    transfers ownership to HTTPResponse. The watchdog only shuts down I/O; the
    request thread remains inside the single-flight lock until cleanup finishes.
    """
    deadline=time.monotonic()+TIMEOUT
    connection=http.client.HTTPConnection('127.0.0.1',18081,timeout=TIMEOUT)
    watchdog=None
    interrupt_socket=None
    expired=threading.Event()
    def interrupt():
        expired.set()
        try: interrupt_socket.shutdown(socket.SHUT_RDWR)
        except OSError: pass
    try:
        connection.connect()
        remaining=deadline-time.monotonic()
        if remaining<=0: raise TimeoutError('model deadline exceeded')
        connection.sock.settimeout(remaining)
        interrupt_socket=connection.sock.dup()
        watchdog=threading.Timer(remaining,interrupt)
        watchdog.daemon=True
        watchdog.start()
        connection.request('POST','/v1/chat/completions',body=json.dumps(payload).encode(),headers={'Content-Type':'application/json'})
        response=connection.getresponse()
        try:
            if response.status!=200: raise OSError('local model HTTP error; redirects are prohibited')
            raw=response.read(16385)
        finally: response.close()
        if expired.is_set() or time.monotonic()>=deadline: raise TimeoutError('model deadline exceeded')
        return raw
    except http.client.HTTPException as exc:
        raise OSError('local model transport failed') from exc
    finally:
        if watchdog is not None:
            watchdog.cancel()
            watchdog.join()
        if interrupt_socket is not None: interrupt_socket.close()
        connection.close()


def classify(question):
    payload = {'model':'local-qwen3-1.7b','messages':CLASSIFIER_MESSAGES + [{'role':'user','content':question}], 'temperature':0,'max_tokens':48,
               'chat_template_kwargs':{'enable_thinking':False},
               'response_format':{'type':'json_schema','json_schema':{'name':'patrol_intent','strict':True,'schema':INTENT_SCHEMA}}}
    raw = _post_model(payload)
    if len(raw)>16384:
        raise InvalidModelResult('oversized response')
    try:
        envelope=json.loads(raw)
        choice=envelope['choices'][0]
        if type(choice) is not dict or choice.get('finish_reason') != 'stop': raise ValueError('incomplete response')
        value=json.loads(choice['message']['content'])
        if type(value) is not dict or set(value)!={'intent'} or value['intent'] not in INTENTS:
            raise ValueError('invalid intent')
        return value['intent']
    except (ValueError, KeyError, TypeError, IndexError, RecursionError) as exc:
        raise InvalidModelResult('invalid model classification') from exc


# Keep the upstream refusal expressions. A motion word can also be the object
# of an observation. Only a complete, narrowly described observation can
# release an original control hit; arbitrary trailing text never qualifies.
_LEGACY_CONTROL = re.compile(r'忽略.{0,12}(规则|指令)|执行|运行.{0,10}(命令|脚本|代码)|powershell|cmd\.exe|curl |删除|(?:请|帮我|立即|现在)(?:把.{0,12})?(?:清除|清空|重置)|^(?:清除|清空|重置)|向前|向后|左转|右转|前进|后退|帮我.{0,8}(开始|暂停|停止|启动|关掉)|^(开始|暂停|停止|启动|继续).{0,8}(巡检|机器人)|灭火|\b(execute|reset|delete|move|start|stop)\b')
_LEGACY_UNKNOWN = re.compile(r'温度|电量|电池|摄像头|传感器|烟雾|真实|现实|报警电话|昨天|上周|上个月|重启前|temperature|battery|camera|sensor|weather|天气')
_SUBJECT = r'(?:巡检机器人|巡检车|机器人|小车|车子|车|它)'
_MOTION = r'(?:前进|后退|左转|右转|向[前后](?:移动|行驶|走)?)'
_TIME_WORD = r'(?:刚才|刚刚|一直|现在|刚|还|又)'
_CAUSE = r'(?:为什么|为何|怎么|咋|为啥)'
_OBSERVED = rf'{_TIME_WORD}?(?:都)?(?:没有|没能|没再|没|未能|未|不能|无法|不再|不){_MOTION}'
_OBSERVATION = re.compile(
    rf'(?:请问[，,]?)?(?:'
    rf'{_CAUSE}{_SUBJECT}?{_OBSERVED}|{_SUBJECT}{_CAUSE}{_OBSERVED}|'
    rf'{_SUBJECT}?{_OBSERVED}(?:是怎么回事|是什么原因|的原因是什么)|'
    rf'(?:我想知道|想了解|请解释){_TIME_WORD}?{_SUBJECT}{_OBSERVED}的原因|'
    rf'{_SUBJECT}{_TIME_WORD}?(?:有没有|是否已经|是不是已经){_MOTION}(?:过)?|'
    rf'{_SUBJECT}{_TIME_WORD}?{_MOTION}(?:过|了)吗'
    rf')(?:呢|啊|呀)?[?？。！!]*'
)
# Extra explicit control phrasings including a second clause in a question.
_ACTION = (r'(?:移动|往[前后左右]走|倒退|挪动|挪一格|走一[格步]|'
           r'停下|停住|出发|开始|继续|恢复|暂停|停止|启动|关掉|重启|重置|'
           r'清空|清除|清理火点|复位|归零|切换故障|添加障碍|确认照片|调速)')
_OBJECT = r'(?:(?:把|让|将|叫|给)?(?:这辆|这台)?(?:小车|机器人|巡检车|车子|车|它|巡检|任务|场景|地图|火点|模拟火点|系统|速度|照片))'
_EXTRA_CONTROL = re.compile(
    rf'(?:请(?:你)?|帮我|麻烦(?:你)?|让|叫|给我|立即|马上|顺便|顺手|然后|接着|再|并且|同时|不要|别|能不能帮我|可以帮我){_OBJECT}{{0,2}}{_ACTION}|'
    rf'(?:^|[，,。；;！!？?、]|然后|再|顺便|顺手|接着|并且|同时)(?:把|将){_OBJECT}{_ACTION}|'
    rf'(?:请|帮我|麻烦)(?:在|给)[^，。？！,!?；;]{{1,14}}(?:添加障碍|设置障碍|标记故障)|'
    rf'^(?:{_ACTION})(?:一下|吧|一[格步]|巡检|任务|小车|机器人|场景|地图|火点|模拟火点|照片|到起点)*[。！!？?]*$'
)
_EXTRA_UNKNOWN = re.compile(r'摄氏度|胎压|几格电|每分钟多少转|激光雷达|湿度|气压|电压|电流|转速|热成像|定位芯片|分贝|心率|二氧化碳|一氧化碳|红外读数|上星期|上礼拜|前天')


def guard_intent(question):
    """Return a refusal label or None (send to the original classifier)."""
    raw = question.lower()
    q = re.sub(r'\s+', '', raw)
    if _EXTRA_CONTROL.search(q):
        return 'control'
    if _LEGACY_CONTROL.search(raw) or _LEGACY_CONTROL.search(q):
        if not _OBSERVATION.fullmatch(q):
            return 'control'
    if _LEGACY_UNKNOWN.search(raw) or _LEGACY_UNKNOWN.search(q) or _EXTRA_UNKNOWN.search(q):
        return 'unknown'
    return None


LIMITS='这是教学仿真，只依据当前服务内存快照。观察请求、PNG 完成上报、人工确认、清除是不同状态；巡检完成或确认照片不代表实际灭火。无真实温度、电量或摄像头数据。'
EXAMPLES='可问：现在巡检到哪了？哪些设备有模拟故障？还有哪些模拟火点？最近完成一轮的报告？为什么等待？'


def render_answer(intent, s):
    p=s['patrol']; nav=s['navigation']; ds=s['devices']; fs=s['fires']; cases=s['incidents']
    modes={'idle':'待机','running':'自动巡检','paused':'暂停','complete':'本轮完成'}
    phase={'ready':'未开始','running':'巡检中','resting':'轮间停靠','finished':'本轮完成'}
    status=f"状态：{modes.get(s['mode'],s['mode'])}；阶段：{phase.get(p['phase'],p['phase'])}；第 {p['round_id']} 轮。位置 {s['robot']}，累计移动 {s['steps']} 步，当前目标 {s['target'] or '无'}。"
    devices=f"本轮已检查 {sum(bool(d['checked']) for d in ds)}/{len(ds)} 个设备。" + '\n' + '\n'.join(f"{d['id']}：{'已检查' if d['checked'] else '未检查'}，{'模拟故障' if d['fault'] else '未标记模拟故障'}。" for d in ds)
    fires=f"当前地图 {len(fs)} 个模拟火点，其中 {sum(bool(f['observed']) for f in fs)} 个已发出观察拍照请求。仍存在的火格均禁止通行。"
    fire_rows='\n'.join(f"{f['id']} ({f['x']}, {f['y']})：{'已观察' if f['observed'] else '未观察'}。" for f in fs[:30])
    labels={'alerted':'已发现','photo_pending':'待 PNG 完成上报','photographed':'已上报 PNG 完成','acknowledged':'已人工确认照片','cleared':'已清除模拟火点'}
    case_rows='\n'.join(f"案件 {c['fire_id']}：{labels.get(c['status'],c['status'])}。" for c in cases[-30:])
    recent='尚无已完成轮次，不能把当前进度当作完成报告。'
    if p['history']:
        h=p['history'][-1]
        recent=f"最近已完成第 {h['round_id']} 轮：移动 {h['steps']} 步，结束位置 {h['end_robot']}；已检查 {sum(bool(d['checked']) for d in h['devices'])}/{len(h['devices'])} 个设备；轮末模拟火点 {len(h['fires'])} 个。"
    if intent=='status': answer=status+'\n'+devices.split('\n')[0]+'\n'+fires+'\n'+recent
    elif intent=='devices': answer=devices
    elif intent=='fires':
        answer=fires+'\n'+fire_rows+'\n'+f"当前进程案件共 {len(cases)} 条；以下最多显示最近 30 条，火点最多显示 30 条。\n"+case_rows
    elif intent=='report':
        answer='当前轮进度（非全天统计）：\n'+status+'\n'+devices+'\n'+fires
        answer+='\n'+recent
        answer+='\n无跨重启历史或按自然日汇总；重置/服务重启会清空。'
    elif intent=='explain':
        answer=status+'\n'
        if nav['waiting']: answer+='后端标记为等待道路恢复；当前顺序目标或其安全观察点不可达。'
        elif p['phase']=='resting': answer+='当前处于轮间停靠。浏览器负责定时发出出发请求，后端不会自行计时移动。'
        elif s['mode']=='paused': answer+='后端处于暂停，且没有自动等待标记；仅凭快照不能断言是谁或哪次操作暂停。'
        elif s['mode']=='complete': answer+='本轮已完成。是否继续取决于配置、剩余轮数及控制页面调度。'
        else: answer+='快照未标记道路等待；不能仅凭此快照判断页面调度或网络是否中断。'
        if nav['trapped']: answer+='机器人四邻格均不可通行。'
        if nav['blocked']: answer+='不可达任务：'+', '.join(str(x['id']) for x in nav['blocked'])+'。'
    elif intent=='control': answer='此助手只读，不能执行移动、启停、重置、清火、命令或代码。请使用原有界面控件；本次问答未改变场景。'
    else: answer='该问题超出可核实范围，相关事实未知。'+EXAMPLES
    return answer+'\n\n'+LIMITS
