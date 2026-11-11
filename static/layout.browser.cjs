'use strict';
// Optional real-browser regression: node --test static/layout.browser.cjs
// Supply PLAYWRIGHT_MODULE and BROWSER_EXECUTABLE for an existing local install.
const {test, before, after} = require('node:test');
const assert = require('node:assert/strict');
const {spawn} = require('node:child_process');
const path = require('node:path');
const fs = require('node:fs');
const {chromium} = require(process.env.PLAYWRIGHT_MODULE || 'playwright');
let server, browser, base;
before(async () => {
  server = spawn('python',['-B','-u','-c','import server; s=server.create_server("127.0.0.1",0); print(s.server_address[1],flush=True); s.serve_forever()'], {cwd:path.join(__dirname,'..'),windowsHide:true,stdio:['ignore','pipe','pipe']});
  server.stderr.resume(); // Drain HTTP logs so the isolated server cannot block on its pipe.
  base = await new Promise((resolve,reject) => {
    const timer = setTimeout(()=>reject(new Error('isolated test server did not start')),10000);
    server.once('error',reject); server.stdout.once('data',d=>{clearTimeout(timer);resolve('http://127.0.0.1:'+String(d).trim());});
  });
  browser = await chromium.launch({headless:true,executablePath:process.env.BROWSER_EXECUTABLE});
});
after(async () => {await browser?.close();server?.kill();});
for(const width of [1440,1024,390]) test(`dashboard has no stranded sidebar or horizontal overflow at ${width}px`, async()=>{
  const page = await browser.newPage({viewport:{width,height:900}});
  const errors=[]; page.on('pageerror',e=>errors.push(e.message));
  await page.goto(base); await page.waitForFunction(()=>document.querySelectorAll('.device-state').length===4);
  const layout = await page.evaluate(()=>{
    const rect=el=>{const b=el.getBoundingClientRect();return {x:b.x,y:b.y,width:b.width,height:b.height,bottom:b.bottom};};
    return {main:rect(document.querySelector('main')),stage:rect(document.querySelector('.stage')),control:rect(document.querySelector('#controlsTitle').closest('section')),
      start:rect(document.querySelector('#start')),round:rect(document.querySelector('#patrolRound')||document.querySelector('#patrolStatus')),
      records:['devicesTitle','roundHistoryTitle','photosTitle','logsTitle','metricsTitle','incidentsTitle'].map(id=>rect(document.getElementById(id).closest('section'))),
      settings:[...document.querySelectorAll('#patrolConfig input, #patrolConfig select')].map(rect),
      devices:[...document.querySelectorAll('.device-state')].map(rect),overflow:document.documentElement.scrollWidth>innerWidth,
      mapHintVisible:!!document.querySelector('#mapHint')?.getClientRects().length,metricsHintVisible:!!document.querySelector('#metricsHint')?.getClientRects().length};
  });
  if(process.env.LAYOUT_ARTIFACTS){fs.mkdirSync(process.env.LAYOUT_ARTIFACTS,{recursive:true});await page.screenshot({path:path.join(process.env.LAYOUT_ARTIFACTS,`layout-${width}.png`),fullPage:true});fs.writeFileSync(path.join(process.env.LAYOUT_ARTIFACTS,`layout-${width}.json`),JSON.stringify(layout,null,2));}
  if(width===1440) assert.ok(Math.max(...layout.settings.map(s=>s.y))-Math.min(...layout.settings.map(s=>s.y))<40,'settings must form a compact row');
  assert.ok(layout.records[0].y-Math.max(layout.stage.bottom,layout.control.bottom)>10,'separate sections need visible spacing');
  assert.equal(layout.overflow,false,'page must fit viewport');
  for(const r of layout.records){assert.ok(Math.abs(r.x-layout.main.x)<2 && Math.abs(r.width-layout.main.width)<2,'records must use full content width, not remain in sidebar');}
  assert.equal(layout.mapHintVisible,false,'requested map explanation must be removed from visible layout');
  assert.equal(layout.metricsHintVisible,false,'requested metrics explanation must be removed from visible layout');
  assert.ok(layout.round.y < layout.start.y,'current round must precede primary controls');
  if(width>=1024){assert.ok(Math.abs(layout.stage.y-layout.control.y)<2);assert.ok(layout.start.y-layout.control.y<240,'frequent controls must not be buried under settings');assert.equal(new Set(layout.devices.map(d=>Math.round(d.y))).size,width===1440?1:2);}
  assert.deepEqual(errors,[]); await page.close();
});

test('HTTP smoke runs only against the disposable browser-test service', async()=>{
  const {promisify}=require('node:util');
  const {execFile}=require('node:child_process');
  const result=await promisify(execFile)('python',['-B','tests/smoke_http.py',base],{cwd:path.join(__dirname,'..'),windowsHide:true,timeout:60000});
  assert.ok(result.stdout.includes('PASS'), result.stdout);
});

test('unstarted round edits preview immediately then actual startup uses saved rounds',async()=>{
  const page=await browser.newPage({viewport:{width:1440,height:950}});await page.goto(base);await page.waitForFunction(()=>!document.querySelector('#start').disabled);
  await page.locator('#patrolRounds').fill('10');
  assert.equal(await page.locator('#patrolRound').textContent(),'尚未开始 · 共 10 轮');
  assert.match(await page.locator('#patrolStatus').textContent(),/待启动设置/);
  const before=await page.request.get(base+'/api/state');assert.equal((await before.json()).patrol.config.rounds,5,'editing alone must not save backend state');
  for(const value of ['','0','21','1.5']){await page.locator('#patrolRounds').fill(value);assert.equal(await page.locator('#patrolRound').textContent(),'尚未开始 · 轮数待修正');}
  await page.locator('#patrolMode').selectOption('single');assert.equal(await page.locator('#patrolRound').textContent(),'尚未开始 · 共 1 轮');
  await page.locator('#patrolMode').selectOption('cycle');await page.locator('#patrolRounds').fill('10');
  if(process.env.LAYOUT_ARTIFACTS) await page.locator('.patrol-progress').screenshot({path:path.join(process.env.LAYOUT_ARTIFACTS,'round-draft-10.png')});
  await page.locator('#fireRule').selectOption('off');await page.locator('#start').click();
  await page.waitForFunction(()=>document.querySelector('#patrolRound').textContent==='第 1 / 10 轮');
  await page.locator('#pause').click();await page.waitForFunction(()=>document.querySelector('#mode').textContent==='已暂停');
  assert.equal(await page.locator('#patrolRound').textContent(),'第 1 / 10 轮');
  await page.locator('#reset').click();await page.waitForFunction(()=>document.querySelector('#patrolRound').textContent==='尚未开始 · 共 5 轮');await page.close();
});

test('paused unstarted snapshot fixture preserves the ten-round draft across replay polling',async()=>{
  const page=await browser.newPage({viewport:{width:1440,height:950}});
  // Defensive round-zero/paused contract fixture; idle Pause does not create this state.
  await page.route(base+'/api/state',async route=>{
    const response=await route.fetch();const state=await response.json();
    assert.equal(state.patrol.round_id,0);await route.fulfill({response,json:{...state,mode:'paused'}});
  });
  await page.goto(base);await page.waitForFunction(()=>!document.querySelector('#start').disabled);
  await page.locator('#patrolRounds').fill('10');assert.equal(await page.locator('#patrolRound').textContent(),'尚未开始 · 共 10 轮');
  const poll=page.waitForResponse(response=>response.url()===base+'/api/state' && response.request().method()==='GET');
  await page.locator('#replayPlay').click();assert.equal(await page.locator('#patrolRound').textContent(),'尚未开始 · 共 5 轮');
  await poll;assert.equal(await page.locator('#patrolRound').textContent(),'尚未开始 · 共 5 轮');
  await page.locator('#replayExit').click();assert.equal(await page.locator('#patrolRound').textContent(),'尚未开始 · 共 10 轮');
  assert.equal(await page.locator('#patrolRounds').inputValue(),'10');
  const state=await (await page.request.get(base+'/api/state')).json();assert.equal(state.patrol.config.rounds,5);assert.equal(state.patrol.round_id,0);
  if(process.env.LAYOUT_ARTIFACTS) await page.locator('.patrol-progress').screenshot({path:path.join(process.env.LAYOUT_ARTIFACTS,'round-draft-10-after-replay.png')});
  await page.close();
});

test('real browser preserves map editing, photos, confirmation, changing rounds, replay and reset', async()=>{
  const page=await browser.newPage({viewport:{width:1440,height:950},acceptDownloads:true});
  const errors=[];page.on('pageerror',e=>errors.push(e.message));
  await page.goto(base);await page.waitForFunction(()=>!document.querySelector('#start').disabled);
  await page.locator('#fireRule').selectOption('off');await page.locator('#restSeconds').fill('0');
  await page.locator('#speed').selectOption('4');
  await page.locator('#toolFire').click();
  const box=await page.locator('#map').boundingBox();
  await page.locator('#map').click({position:{x:box.width*3.5/18,y:box.height*2.5/12}});
  await page.waitForFunction(()=>document.querySelector('#fireCount').textContent==='1');
  await page.locator('#toolFire').click();
  await page.locator('#start').click();
  await page.waitForFunction(()=>document.querySelector('#patrolRound').textContent==='第 1 / 5 轮');
  await page.waitForFunction(()=>document.querySelector('#incidentList button')?.textContent==='确认已查看照片',{},{timeout:30000});
  assert.ok(await page.locator('#photos img').count()>0,'observed fire produces PNG');
  const downloaded=page.waitForEvent('download');await page.locator('#photos a[download]').first().click();const download=await downloaded;
  assert.match(download.suggestedFilename(),/\.png$/);
  if(process.env.LAYOUT_ARTIFACTS) await download.saveAs(path.join(process.env.LAYOUT_ARTIFACTS,'evidence.png'));
  await page.locator('#incidentList button').first().click();
  await page.waitForFunction(()=>document.querySelector('#incidentList').textContent.includes('已人工确认'));
  await page.waitForFunction(()=>document.querySelector('#patrolRound').textContent==='第 2 / 5 轮',{},{timeout:30000});
  await page.locator('#pause').click();await page.waitForFunction(()=>document.querySelector('#mode').textContent==='已暂停');
  assert.equal(await page.locator('#patrolRound').textContent(),'第 2 / 5 轮');
  const steps=await page.locator('#steps').textContent();
  if(process.env.LAYOUT_ARTIFACTS) await page.screenshot({path:path.join(process.env.LAYOUT_ARTIFACTS,'round-2-of-5.png'),fullPage:true});
  await page.locator('#replayPlay').click();await page.locator('#replayPause').click();await page.locator('#replayExit').click();
  assert.equal(await page.locator('#steps').textContent(),steps,'replay must not change actual steps');
  assert.equal((await page.locator('#mapHint').isVisible()),false);
  assert.equal((await page.locator('#metricsHint').isVisible()),false);
  assert.doesNotMatch(await page.locator('#incidentList').textContent(),/当前地图是否有火以地图标记为准|归档不代表人工确认或灭火/);
  await page.locator('#reset').click();await page.waitForFunction(()=>document.querySelector('#patrolRound').textContent==='尚未开始 · 共 5 轮');
  await page.locator('#patrolMode').selectOption('single');await page.locator('#fireRule').selectOption('off');
  await page.locator('#start').click();await page.waitForFunction(()=>document.querySelector('#patrolRound').textContent==='已完成 1 / 1 轮',{},{timeout:30000});
  assert.deepEqual(errors,[]);await page.close();
});
