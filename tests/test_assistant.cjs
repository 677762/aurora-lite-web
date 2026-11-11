const test=require('node:test');
const assert=require('node:assert/strict');
const fs=require('node:fs');
const vm=require('node:vm');
const path=require('node:path');
const source=path.join(__dirname,'../static/assistant.js');
function boot(fetch) {
  const nodes={};
  for(const id of ['assistantForm','assistantQuestion','assistantSend','assistantCancel','assistantAnswer','assistantSource']) {
    nodes[id]={value:'当前状态',disabled:false,textContent:'',events:{},addEventListener(e,f){this.events[e]=f;}};
    Object.defineProperty(nodes[id],'innerHTML',{set(){throw Error('HTML injection sink used');}});
  }
  vm.runInNewContext(fs.readFileSync(source,'utf8'),{document:{getElementById:id=>nodes[id]},fetch,AbortController,setTimeout,clearTimeout});
  return nodes;
}
test('assistant implementation exists',()=>assert.ok(fs.existsSync(source)));
test('output is inert text and repeated submit is blocked',async()=>{
 if(!fs.existsSync(source))return;
 let resolve;let calls=0;
 const n=boot(()=>{calls++;return new Promise(r=>resolve=r);});
 const a=n.assistantForm.events.submit({preventDefault(){}});
 await n.assistantForm.events.submit({preventDefault(){}});
 assert.equal(calls,1);
 resolve({ok:true,json:async()=>({ok:true,model_used:true,answer:'<img src=x onerror=alert(1)>',snapshot:{}})});
 await a;
 assert.equal(n.assistantAnswer.textContent,'<img src=x onerror=alert(1)>');
 assert.equal(n.assistantSend.disabled,false);
 assert.match(n.assistantSource.textContent,/Qwen3-1\.7B/);
});
test('error and cancel unlock only assistant controls',async()=>{
 if(!fs.existsSync(source))return;
 const n=boot(async()=>{throw Error('offline')});
 await n.assistantForm.events.submit({preventDefault(){}});
 assert.equal(n.assistantSend.disabled,false);
 assert.match(n.assistantAnswer.textContent,/失败|不可用/);
 const m=boot((u,opts)=>new Promise((res,rej)=>opts.signal.addEventListener('abort',()=>rej(Object.assign(Error(),{name:'AbortError'})))));
 const promise=m.assistantForm.events.submit({preventDefault(){}});
 m.assistantCancel.events.click();await promise;
 assert.equal(m.assistantSend.disabled,false);
 assert.match(m.assistantAnswer.textContent,/取消/);
});

test('omits only repeated explanatory paragraph and preserves answer and snapshot',async()=>{
 const note='这是教学仿真，只依据当前服务内存快照。观察请求、PNG 完成上报、人工确认、清除是不同状态；巡检完成或确认照片不代表实际灭火。无真实温度、电量或摄像头数据。';
 const facts='案件 F1：待 PNG 完成上报。\n此助手不能执行移动或清火。';
 const stamp='快照：场景 1 / 第 2 轮 / 修订 3';
 for(const model_used of [true,false]) {
  const n=boot(async()=>({ok:true,json:async()=>({ok:true,model_used,answer:`${facts}\n\n${note}\n${stamp}`})}));
  await n.assistantForm.events.submit({preventDefault(){}});
  assert.equal(n.assistantAnswer.textContent,`${facts}\n${stamp}`);
  assert.equal(n.assistantSend.disabled,false);
 }
});

test('keeps answers that do not contain the repeated explanatory paragraph',async()=>{
 const value='未知：没有真实温度数据，不能提供此数值。\n快照：场景 1';
 const n=boot(async()=>({ok:true,json:async()=>({ok:true,model_used:false,answer:value})}));
 await n.assistantForm.events.submit({preventDefault(){}});
 assert.equal(n.assistantAnswer.textContent,value);
});