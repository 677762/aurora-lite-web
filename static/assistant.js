(() => {
  'use strict';
  const form=document.getElementById('assistantForm');
  if(!form) return;
  const question=document.getElementById('assistantQuestion');
  const send=document.getElementById('assistantSend');
  const cancel=document.getElementById('assistantCancel');
  const answer=document.getElementById('assistantAnswer');
  const source=document.getElementById('assistantSource');
  const repeatedNotice='这是教学仿真，只依据当前服务内存快照。观察请求、PNG 完成上报、人工确认、清除是不同状态；巡检完成或确认照片不代表实际灭火。无真实温度、电量或摄像头数据。';
  let pending=false, controller=null;
  cancel.addEventListener('click',()=>{if(controller) controller.abort();});
  form.addEventListener('submit',async event=>{
    event.preventDefault();
    if(pending) return;
    const value=question.value.trim();
    if(!value || value.length>500) {answer.textContent='请输入 1–500 字的问题。';return;}
    pending=true;send.disabled=true;cancel.disabled=false;
    controller=new AbortController();
    const timeout=setTimeout(()=>controller?.abort(),35000);
    answer.textContent='正在本机识别问题… 原有巡检控件仍可使用。';
    source.textContent='等待结果；尚未生成事实答案。';
    try {
      const response=await fetch('/api/assistant',{method:'POST',headers:{'Content-Type':'application/json','X-Aurora-AI':'readonly-v1'},body:JSON.stringify({question:value}),signal:controller.signal});
      const result=await response.json();
      if(!response.ok || !result.ok) throw new Error(result.message || '问答服务不可用');
      answer.textContent=result.answer.replace('\n\n'+repeatedNotice,'');
      source.textContent=result.model_used ? '本地 Qwen3-1.7B 识别意图 · Python 从权威快照整理事实' : '安全规则直接拒绝或标记未知 · 本次未调用模型';
    } catch(error) {
      answer.textContent=error.name==='AbortError' ? '已取消等待或请求超时。服务端可能仍在完成本次只读推理；稍后可重试。' : `问答失败：${error.message || '服务不可用'}`;
      source.textContent='未生成可核实的 AI 答案。巡检界面不受影响。';
    } finally {
      clearTimeout(timeout);pending=false;controller=null;send.disabled=false;cancel.disabled=true;
    }
  });
})();
