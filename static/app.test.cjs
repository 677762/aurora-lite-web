'use strict';
// Frontend-owned controller regressions. Run: node --test static/app.test.cjs
const { test } = require('node:test');
const assert = require('node:assert/strict');
const { createController, mapCell } = require('./app.js');
const snapshot = (patch = {}) => {
  const value = ({ control: {instance_id:'server-one', revision:0, owner_id:null}, patrol: {config:{mode:'single',rounds:1,fire_rule:'first_start',fire_probability:25,rest_seconds:10}, round_id:0,phase:'ready',depart_at:null,auto_requested:false,history:[],deferred_fire_ids:[]}, navigation: {waiting:false,trapped:false,blocked:[]}, scene_id: 1, width: 18, height: 12, robot: [1, 1], mode: 'idle', steps: 0,
  walls: [], obstacles: [], fires: [], path: [], target: null, target_kind: null, devices: [], logs: [], events: [], incidents: [], trail: [[1,1]], trail_truncated: false, ...patch });
  // Simulated server fixtures; production renders the supplied metrics verbatim.
  if (!Object.hasOwn(patch, 'metrics')) value.metrics = {
    steps: value.steps, devices_checked: value.devices.filter(d => d.checked).length,
    devices_total: value.devices.length,
    completion_pct: value.devices.length ? Math.round(100 * value.devices.filter(d => d.checked).length / value.devices.length) : 100,
    fires_active: value.fires.length, fire_photos_requested: value.fires.filter(f => f.observed).length, replans: 0
  };
  return value;
};
const reply = (state, post = true) => ({ ok: true, json: async () => post ? { ok: true, state } : state });
const deferred = () => { let resolve, reject; const promise = new Promise((a, b) => { resolve = a; reject = b; }); return { promise, resolve, reject }; };
const flush = async () => { for (let n = 0; n < 20; n++) await Promise.resolve(); };
const patrol = (patch = {}) => ({config: {mode:'cycle', rounds:3, fire_rule:'per_round', fire_probability:25, rest_seconds:10},
  round_id:1, phase:'active', depart_at:null, auto_requested:true, history:[], deferred_fire_ids:[], ...patch});
function setup(fetchApi, options = {}) {
  const ids = new Map(), keys = {}, timers = new Map(); let seq = 0;
  const ctxCalls = [];
  const ctx = new Proxy({}, { get: (_, key) => key === 'fail' ? undefined : (...args) => ctxCalls.push([key, ...args]), set: (_, key, value) => {ctxCalls.push(['set',key,value]);return true;} });
  const element = (tag = 'div') => ({ tag, textContent: '', disabled: false, dataset: {}, hidden: false,
    children: [], attrs: {}, clientLeft: 1, clientTop: 1, clientWidth: 360, clientHeight: 240, offsetWidth: 362, offsetHeight: 242,
    setAttribute(key, value) { this.attrs[key] = value; },
    getBoundingClientRect: () => ({ left: 100, top: 200, width: 362, height: 242 }),
    toDataURL: () => 'data:image/png;base64,TEST',
    addEventListener(type, fn) { this[type] = fn; }, getContext: () => ctx,
    append(...items) { this.children.push(...items); }, replaceChildren(...items) { this.children = items; } });
  const dirs = ['up', 'left', 'down', 'right'].map(dir => ({ ...element(), dataset: { dir } }));
  const doc = { defaultView: options.defaultView, hidden: false, getElementById(id) { if (!ids.has(id)) ids.set(id, element()); return ids.get(id); },
    createElement: element, querySelectorAll: () => dirs, addEventListener(type, fn) { keys[type] = fn; } };
  const calls = [];
  const app = createController(doc, (path, options) => { calls.push([path, options]); return fetchApi(path, options); }, {
    clientId: 'tab-a', ...options,
    setTimer(fn, ms) { const id = ++seq; timers.set(id, { fn, ms }); return id; }, clearTimer(id) { timers.delete(id); }
  });
  const tick = async (ms = 400) => {
    const found = [...timers].find(([, value]) => value.ms === ms);
    assert.ok(found, `expected ${ms}ms timer`); timers.delete(found[0]); found[1].fn(); await flush();
  };
  return { app, doc, dirs, keys, calls, timers, tick, ctxCalls };
}

test('cycle returns home, prepares next round then waits ten seconds before departure', async () => {
  const h = setup(async path => reply(snapshot({mode: path === '/api/state' ? 'idle' : path === '/api/start' ? 'running' :
    path === '/api/patrol/next' ? 'paused' : 'complete', patrol: patrol(path === '/api/patrol/next'
      ? {round_id:2, phase:'resting', depart_at:Date.now()+10000}
      : path === '/api/step' ? {phase:'finished'} : {})}), path !== '/api/state'));
  await h.app.refresh(); await h.app.start(); await flush(); await h.tick();
  await h.tick(0);
  assert.deepEqual(JSON.parse(h.calls.at(-1)[1].body), {scene_id:1, round_id:1});
  assert.equal(h.calls.at(-1)[0], '/api/patrol/next');
  const rest = [...h.timers.values()].find(t => t.ms > 9900 && t.ms <= 10000);
  assert.ok(rest, 'a ten second rest is scheduled');
  assert.match(h.doc.getElementById('patrolStatus').textContent, /停靠/);
  const count = h.calls.length;
  await h.app.pause(); await flush(); rest.fn(); await flush();
  assert.equal(h.calls.length, count+1, 'stale rest callback cannot depart after pause');
});

test('configuration is saved before first start and fire information is not an alarm', async () => {
  let config = {mode:'single', rounds:1, fire_rule:'first_start', fire_probability:25, rest_seconds:10};
  const h = setup(async (path, options) => {
    if (path === '/api/patrol/config') config = JSON.parse(options.body);
    return reply(snapshot({mode:path === '/api/start' ? 'running':'idle',
      patrol:patrol({config, round_id:path === '/api/start' ? 1:0, phase:path === '/api/start' ? 'active':'ready'})}), path !== '/api/state');
  });
  await h.app.refresh(); await flush();
  h.doc.getElementById('patrolMode').value = 'cycle';
  h.doc.getElementById('patrolRounds').value = '3';
  h.doc.getElementById('fireRule').value = 'per_round';
  await h.app.start(); await flush();
  assert.deepEqual(h.calls.map(([p]) => p), ['/api/state','/api/patrol/config','/api/start']);
  assert.equal(config.rest_seconds, 10);
  assert.doesNotMatch(h.doc.getElementById('mapDescription').textContent, /已发观察事件/);
  assert.equal(h.doc.getElementById('patrolConfig').disabled, true);
  await h.app.pause();
});

test('rest expires into one start, then resumes the ordinary serial step loop', async () => {
  let departed = false;
  const h = setup(async path => {
    if (path === '/api/patrol/depart') departed = true;
    return reply(snapshot({mode:departed ? 'running':'paused', patrol:patrol({round_id:2,
      phase:departed ? 'active':'resting', depart_at:departed ? null:Date.now()+10000})}), path !== '/api/state');
  });
  await h.app.refresh(); await h.app.start(); await flush();
  const rest = [...h.timers].find(([, t]) => t.ms > 9900);
  assert.ok(rest); h.timers.delete(rest[0]); rest[1].fn(); await flush();
  assert.equal(h.calls.filter(([p]) => p === '/api/patrol/depart').length, 1);
  assert.deepEqual(JSON.parse(h.calls.at(-1)[1].body), {scene_id:1,round_id:2});
  assert.deepEqual([...h.timers.values()].map(t => t.ms), [400]);
  rest[1].fn(); await flush();
  assert.equal(h.calls.filter(([p]) => p === '/api/patrol/depart').length, 1);
  await h.app.pause();
});

test('cycle waits for photo completion before next round and preserves the round-labelled PNG', async () => {
  const reported = deferred(); let after = false;
  const event = {id:1,type:'photo_required',round_id:1,category:'fire',fire_id:'F1',device_id:null,name:'火情 F1',x:3,y:2};
  const h = setup(async path => {
    if (path === '/api/photo/complete') return reported.promise;
    if (path === '/api/step') after = true;
    return reply(snapshot({mode:after ? 'complete':path === '/api/start' ? 'running':'idle',
      events:after ? [event]:[], incidents:after ? [{id:'F1',fire_id:'F1',x:3,y:2,status:'photo_pending',photo_event_id:1}]:[],
      patrol:patrol({phase:after ? 'finished':'active'})}), path !== '/api/state');
  });
  await h.app.refresh(); await h.app.start(); await h.tick();
  assert.equal(h.calls.at(-1)[0], '/api/photo/complete');
  assert.equal(h.calls.some(([p]) => p === '/api/patrol/next'), false);
  const done = snapshot({mode:'complete',events:[event],incidents:[{id:'F1',fire_id:'F1',x:3,y:2,status:'photographed',photo_event_id:1}],patrol:patrol({phase:'finished'})});
  reported.resolve(reply(done)); await flush();
  assert.ok([...h.timers.values()].some(t => t.ms === 0));
  const figure = h.doc.getElementById('photos').children[0];
  assert.match(figure.children.find(c => c.tag === 'figcaption').textContent, /第 1 轮/);
  await h.app.pause();
});

test('external round changes stop the current page instead of stepping the next round', async () => {
  const h = setup(async path => reply(snapshot({mode:'running',patrol:patrol({round_id:path === '/api/step' ? 2:1})}), path !== '/api/state'));
  await h.app.refresh(); await h.app.start(); await h.tick();
  assert.equal(h.timers.size, 0);
  assert.match(h.doc.getElementById('notice').textContent, /轮次已在其他页面变化/);
});

test('editing the map preserves unsaved patrol settings until start saves them', async () => {
  const h = setup(async path => reply(snapshot(), path !== '/api/state'));
  await h.app.refresh();
  const mode = h.doc.getElementById('patrolMode'); mode.value = 'cycle'; mode.change();
  h.doc.getElementById('patrolRounds').value = '5';
  h.doc.getElementById('fireProbability').value = '60';
  await h.app.obstacle(2, 2); await flush();
  assert.equal(mode.value, 'cycle');
  assert.equal(h.doc.getElementById('patrolRounds').value, '5');
  assert.equal(h.doc.getElementById('fireProbability').value, '60');
});

test('final round stops, shows independent summaries and labels the return destination', async () => {
  const history = [{round_id:1, steps:72, end_robot:[1,1], devices:[], fires:[], event_ids:[]}];
  const h = setup(async path => reply(snapshot({mode:path === '/api/step' ? 'complete':'running',
    target:path === '/api/step' ? null:'START', target_kind:path === '/api/step' ? null:'home',
    patrol:patrol({round_id:3, phase:path === '/api/step' ? 'finished':'active', history})}), path !== '/api/state'));
  await h.app.refresh(); await flush();
  assert.match(h.doc.getElementById('target').textContent, /初始位置/);
  await h.app.start(); await h.tick();
  assert.equal(h.timers.size, 0);
  assert.equal(h.doc.getElementById('roundHistory').children.length, 1);
});

test('round history keeps observed fire counts and case attribution after manual clearing', async () => {
  const events = [fireEvent(1, {round_id:1}), fireEvent(2, {round_id:1, category:'device', fire_id:null, device_id:'D1'}),
    fireEvent(3, {round_id:2, fire_id:'F2'})];
  const history = [{round_id:1, steps:72, end_robot:[1,1], devices:[], fires:[], event_ids:[1,2]}];
  const h = setup(async path => reply(snapshot({events, incidents:[incident('cleared')],
    patrol:patrol({round_id:2, history})}), path !== '/api/state'));
  await h.app.refresh(); await flush();
  assert.match(h.doc.getElementById('roundHistory').children[0].children[1].textContent, /1 处火情已观察 · 2 个拍照事件/);
  assert.match(caseText(h), /第 1 轮归档/);
});

test('a deferred fire case belongs to the round that observed it, not its earlier unobserved archive', async () => {
  const fire = {id:'F1',x:3,y:1,observed:false};
  const history = [
    {round_id:1,steps:72,end_robot:[1,1],devices:[],fires:[fire],event_ids:[]},
    {round_id:2,steps:66,end_robot:[1,1],devices:[],fires:[],event_ids:[1]}
  ];
  const h = setup(async path => reply(snapshot({events:[fireEvent(1,{round_id:2})], incidents:[incident('cleared')],
    patrol:patrol({round_id:2,phase:'finished',history})}), path !== '/api/state'));
  await h.app.refresh(); await flush();
  assert.match(caseText(h), /第 2 轮归档/);
  assert.doesNotMatch(caseText(h), /第 1 轮归档/);
});

test('a newly observed deferred fire is not labelled archived before its observation round returns home', async () => {
  const history = [{round_id:1,steps:72,end_robot:[1,1],devices:[],fires:[{id:'F1',x:3,y:1,observed:false}],event_ids:[]}];
  const h = setup(async path => reply(caseState('photographed', {events:[fireEvent(1,{round_id:2})],
    patrol:patrol({round_id:2,history})}), path !== '/api/state'));
  await h.app.refresh(); await flush();
  assert.doesNotMatch(caseText(h), /第 1 轮归档|本案属于归档轮次/);
});
test('loads authoritative state; manual button posts exact direction and renders returned counts', async () => {
  const h = setup(async (path, options) => path === '/api/state' ? reply(snapshot(), false) :
    reply(snapshot({ robot: [2, 1], steps: 8 })));
  assert.equal(h.doc.getElementById('manualControls').disabled, true);
  await h.app.refresh(); await flush();
  assert.equal(h.doc.getElementById('manualControls').disabled, false);
  await h.dirs[3].click(); await flush();
  assert.equal(h.calls[1][0], '/api/move');
  assert.deepEqual(JSON.parse(h.calls[1][1].body), { direction: 'right' });
  assert.equal(h.doc.getElementById('steps').textContent, '8');
});
test('rapid start is deduplicated; each step waits for response and a new delay', async () => {
  const step = deferred();
  const h = setup(async path => path === '/api/state' ? reply(snapshot(), false) : path === '/api/start'
    ? reply(snapshot({ mode: 'running' })) : step.promise);
  await h.app.refresh(); await flush();
  const a = h.app.start(), b = h.app.start(); assert.equal(a, b); await a; await flush();
  assert.equal(h.calls.filter(([p]) => p === '/api/start').length, 1);
  await h.tick();
  assert.equal([...h.timers.values()].filter(t => t.ms === 400).length, 0);
  assert.equal(h.doc.getElementById('pause').disabled, false);
  step.resolve(reply(snapshot({ mode: 'running', steps: 1 }))); await flush();
  assert.equal([...h.timers.values()].filter(t => t.ms === 400).length, 1);
  await h.app.pause();
});
for (const action of ['pause', 'reset']) test(`${action} waits for in-flight step and ignores its stale UI/callback`, async () => {
  const step = deferred();
  const h = setup(async path => path === '/api/state' ? reply(snapshot(), false) : path === '/api/step'
    ? step.promise : reply(snapshot({ mode: path === '/api/start' ? 'running' : action === 'pause' ? 'paused' : 'idle',
      scene_id: path === '/api/reset' ? 2 : 1 })));
  await h.app.refresh(); await flush(); await h.app.start(); await flush(); await h.tick();
  const interrupted = h.app[action](); await flush();
  assert.equal(h.calls.at(-1)[0], '/api/step');
  step.resolve(reply(snapshot({ mode: 'running', steps: 9 }))); await interrupted; await flush();
  assert.equal(h.calls.at(-1)[0], `/api/${action}`);
  assert.equal(h.doc.getElementById('steps').textContent, '0');
  assert.equal(h.timers.size, 0);
  assert.equal(h.doc.getElementById('manualControls').disabled, false);
});
test('pause cancels waiting timer; complete response stops without another step', async () => {
  const h = setup(async path => path === '/api/state' ? reply(snapshot(), false) : reply(snapshot({
    mode: path === '/api/start' ? 'running' : path === '/api/step' ? 'complete' : 'paused' })));
  await h.app.refresh(); await flush(); await h.app.start(); await flush();
  const stale = [...h.timers.values()].find(t => t.ms === 400).fn;
  await h.app.pause(); await flush(); stale(); await flush();
  assert.equal(h.calls.filter(([p]) => p === '/api/step').length, 0);
  await h.app.start(); await flush(); await h.tick();
  assert.equal(h.doc.getElementById('mode').textContent, '已完成'); assert.equal(h.timers.size, 0);
});
test('a pause queued behind reset cannot retarget the new scene before it is displayed', async () => {
  const reset = deferred(); let current = snapshot();
  const h = setup(async path => {
    if (path === '/api/reset') { await reset.promise; current = snapshot({scene_id:2}); }
    return reply(current, path !== '/api/state');
  });
  await h.app.refresh(); await flush();
  const r = h.app.reset(); await flush(); const p = h.app.pause(); await flush();
  assert.equal(h.calls.at(-1)[0], '/api/reset');
  reset.resolve(); await Promise.all([r, p]); await flush();
  assert.deepEqual(h.calls.map(([path]) => path), ['/api/state', '/api/reset', '/api/state']);
  assert.equal(h.doc.getElementById('steps').textContent, '0');
  assert.match(h.doc.getElementById('mapHint').textContent, /场景 2/);
});
test('keyboard filters repeats, modifiers, editable targets and running state', async () => {
  const h = setup(async path => path === '/api/state' ? reply(snapshot(), false) : reply(snapshot()));
  await h.app.refresh(); await flush();
  let prevented = 0;
  const key = patch => h.keys.keydown({ key: 'ArrowRight', target: { closest: () => null }, preventDefault() { prevented++; }, ...patch });
  for (const patch of [{ repeat: true }, { ctrlKey: true }, { metaKey: true }, { altKey: true }, { shiftKey: true },
    { isComposing: true }, { key: 'x' }, { target: { closest: () => ({}) } }]) key(patch);
  assert.equal(prevented, 0); assert.equal(h.calls.length, 1);
  key({ key: 'w' }); key({ key: 's' }); await flush();
  assert.equal(prevented, 1); assert.equal(h.calls.length, 2);
  assert.equal(JSON.parse(h.calls[1][1].body).direction, 'up');
});
test('running snapshot permits start to attach a loop but blocks manual movement', async () => {
  const h = setup(async path => path === '/api/state' ? reply(snapshot({ mode: 'running' }), false) : reply(snapshot({ mode: 'running' })));
  await h.app.refresh(); await flush();
  assert.equal(await h.app.move('right'), false);
  assert.equal(h.doc.getElementById('start').disabled, false);
  await h.app.start(); await flush(); assert.ok([...h.timers.values()].some(t => t.ms === 400));
  await h.app.pause();
});
for (const failure of ['http', 'json', 'schema', 'network', 'drawing']) test(`${failure} failure stops loop and refreshes actual state`, async () => {
  const h = setup(async path => {
    if (path === '/api/state') return reply(snapshot({ mode: 'paused', steps: 4 }), false);
    if (path === '/api/start') return reply(snapshot({ mode: 'running' }));
    if (failure === 'http') return { ok: false, status: 400, json: async () => ({ ok: false, message: '无法移动' }) };
    if (failure === 'json') return { ok: true, json: async () => { throw new SyntaxError(); } };
    if (failure === 'network') throw new TypeError('offline');
    if (failure === 'drawing') {
      const original = h.doc.createElement; let once = true;
      h.doc.createElement = tag => { if (once) { once = false; throw new Error('绘制失败'); } return original(tag); };
      return reply(snapshot({ mode: 'running' }));
    }
    return reply({});
  });
  await h.app.refresh(); await flush(); await h.app.start(); await flush(); await h.tick();
  assert.equal(h.timers.size, 0); assert.equal(h.doc.getElementById('steps').textContent, '4');
  assert.match(h.doc.getElementById('notice').textContent, /自动循环保持停止/);
});
test('slow mutation timeout stops scheduling without releasing the queue to reset early', async () => {
  const step = deferred();
  const h = setup(async path => path === '/api/state' ? reply(snapshot(), false) : path === '/api/step'
    ? step.promise : reply(snapshot({ mode: path === '/api/start' ? 'running' : 'idle', scene_id: path === '/api/reset' ? 2 : 1 })));
  await h.app.refresh(); await flush(); await h.app.start(); await flush(); await h.tick(); await h.tick(8000);
  assert.match(h.doc.getElementById('notice').textContent, /超时/);
  const reset = h.app.reset(); await flush(); assert.equal(h.calls.at(-1)[0], '/api/step');
  step.resolve(reply(snapshot({ mode: 'running', steps: 12 }))); await reset; await flush();
  assert.equal(h.doc.getElementById('steps').textContent, '0'); assert.equal(h.timers.size, 0);
});
test('failed pause reconciles backend running state but never restarts the loop', async () => {
  const h = setup(async path => path === '/api/pause' ? { ok: false, status: 500, json: async () => ({ message: '暂停失败' }) } :
    reply(snapshot({ mode: 'running' }), path !== '/api/state'));
  await h.app.refresh(); await flush(); await h.app.start(); await flush(); await h.app.pause(); await flush();
  assert.equal(h.doc.getElementById('mode').textContent, '巡检中'); assert.equal(h.timers.size, 0);
  assert.match(h.doc.getElementById('notice').textContent, /暂停失败/);
});
test('pause during a slow start prevents that start response from installing a timer', async () => {
  const start = deferred();
  const h = setup(async path => path === '/api/state' ? reply(snapshot(), false) : path === '/api/start'
    ? start.promise : reply(snapshot({ mode: 'paused' })));
  await h.app.refresh(); await flush();
  const s = h.app.start(); await flush(); const p = h.app.pause(); await flush();
  assert.equal(h.calls.at(-1)[0], '/api/start');
  start.resolve(reply(snapshot({ mode: 'running' })));
  await Promise.all([s, p]); await flush();
  assert.equal(h.doc.getElementById('mode').textContent, '已暂停'); assert.equal(h.timers.size, 0);
});
test('refresh during a step waits for it, renders GET state and leaves scheduling stopped', async () => {
  const step = deferred(); let gets = 0;
  const h = setup(async path => path === '/api/state' ? reply(snapshot({ mode: gets++ ? 'running' : 'idle', steps: gets > 1 ? 5 : 0 }), false)
    : path === '/api/step' ? step.promise : reply(snapshot({ mode: 'running' })));
  await h.app.refresh(); await flush(); await h.app.start(); await flush(); await h.tick();
  const refresh = h.app.refresh(); assert.equal(refresh, h.app.refresh()); await flush();
  assert.equal(gets, 1); step.resolve(reply(snapshot({ mode: 'running', steps: 4 })));
  await refresh; await flush();
  assert.equal(h.doc.getElementById('steps').textContent, '5'); assert.equal(h.timers.size, 0);
});
test('unavailable backend keeps controls disabled and does not fabricate a state', async () => {
  const h = setup(async () => { throw new TypeError('offline'); });
  assert.equal(await h.app.refresh(), false); await flush();
  assert.equal(h.doc.getElementById('autoControls').disabled, true);
  assert.equal(h.doc.getElementById('manualControls').disabled, true);
  assert.match(h.doc.getElementById('notice').textContent, /尚无可用地图/);
});
test('running keyboard events do not prevent ordinary scrolling or send moves', async () => {
  const h = setup(async () => reply(snapshot({ mode: 'running' }), false));
  await h.app.refresh(); await flush();
  h.keys.keydown({ key: 'ArrowDown', preventDefault() { assert.fail('must not intercept running keyboard'); } });
  assert.equal(h.calls.length, 1);
});
test('a different server scene stops the old automatic loop', async () => {
  const h = setup(async path => path === '/api/state' ? reply(snapshot(), false) : reply(snapshot({
    mode: 'running', scene_id: path === '/api/step' ? 2 : 1 })));
  await h.app.refresh(); await flush(); await h.app.start(); await flush(); await h.tick();
  assert.equal(h.timers.size, 0); assert.match(h.doc.getElementById('notice').textContent, /场景已变化/);
});
for (const [speed, delay] of [['0.5', 800], ['1', 400], ['2', 200], ['4', 100]]) {
  test(`speed ${speed} schedules ${delay}ms after each response without a speed API`, async () => {
    const h = setup(async path => path === '/api/state' ? reply(snapshot(), false) : reply(snapshot({ mode: 'running' })));
    await h.app.refresh(); await flush();
    assert.equal(h.doc.getElementById('speed').value, '1');
    h.doc.getElementById('speed').value = speed; h.doc.getElementById('speed').change();
    assert.equal(h.calls.length, 1);
    await h.app.start(); await flush(); await h.tick(delay);
    assert.deepEqual([...h.timers.values()].map(t => t.ms), [delay]);
    assert.deepEqual(h.calls.map(([p]) => p), ['/api/state', '/api/start', '/api/step']);
    await h.app.pause();
  });
}
test('rapid speed changes retain the current wait and use the latest speed after slow JSON and drawing', async () => {
  const body = deferred();
  const h = setup(async path => path === '/api/state' ? reply(snapshot(), false) : path === '/api/step'
    ? { ok: true, json: () => body.promise } : reply(snapshot({ mode: 'running' })));
  await h.app.refresh(); await flush(); await h.app.start(); await flush();
  for (const value of ['4','0.5','2','4']) h.app.setSpeed(value);
  assert.deepEqual([...h.timers.values()].map(t => t.ms), [400]);
  await h.tick();
  for (const value of ['1','4','2']) h.app.setSpeed(value);
  assert.deepEqual([...h.timers.values()].map(t => t.ms), [8000]);
  assert.equal(h.calls.filter(([p]) => p === '/api/step').length, 1);
  body.resolve({ ok: true, state: snapshot({ mode: 'running', steps: 7 }) }); await flush();
  assert.equal(h.doc.getElementById('steps').textContent, '7');
  assert.deepEqual([...h.timers.values()].map(t => t.ms), [200]);
  await h.app.pause();
});
for (const action of ['pause', 'reset']) test(`speed changes cannot undo ${action} while step is in flight`, async () => {
  const step = deferred();
  let scene = 1;
  const h = setup(async path => {
    if (path === '/api/state') return reply(snapshot(), false);
    if (path === '/api/step') return step.promise;
    if (path === '/api/reset') scene++;
    return reply(snapshot({ mode: path === '/api/start' ? 'running' : action === 'pause' ? 'paused' : 'idle', scene_id: scene }));
  });
  await h.app.refresh(); await flush(); h.app.setSpeed('4'); await h.app.start(); await flush(); await h.tick(100);
  const interrupt = h.app[action](); h.app.setSpeed('0.5'); await flush();
  assert.equal(h.calls.at(-1)[0], '/api/step');
  step.resolve(reply(snapshot({ mode: 'running', steps: 9 }))); await interrupt; await flush();
  h.app.setSpeed('2'); assert.equal(h.timers.size, 0);
  assert.equal(h.doc.getElementById('steps').textContent, '0');
  await h.app.start(); await flush(); assert.deepEqual([...h.timers.values()].map(t => t.ms), [200]);
  await h.app.pause();
});
test('invalid speed is rejected; changes after an error never restart a loop', async () => {
  const h = setup(async path => path === '/api/state' ? reply(snapshot(), false) : path === '/api/start'
    ? reply(snapshot({ mode: 'running' })) : { ok: false, json: async () => ({ message: '错误' }) });
  for (const value of ['', '3', 'Infinity', '__proto__', null, 4]) assert.equal(h.app.setSpeed(value), false);
  assert.equal(h.doc.getElementById('speed').value, '1');
  await h.app.refresh(); await flush(); await h.app.start(); await flush(); await h.tick();
  const before = h.calls.length; h.app.setSpeed('4'); assert.equal(h.calls.length, before); assert.equal(h.timers.size, 0);
});
const fireEvent = (id = 1, patch = {}) => ({ id, type: 'photo_required', category: 'fire',
  fire_id: 'F' + id, device_id: null, name: '火情 F' + id, x: 3, y: 1, ...patch });
const fireState = (patch = {}) => snapshot({ robot: [2, 1], fires: [{ id: 'F1', x: 3, y: 1, observed: true }],
  events: [fireEvent()], ...patch });
const photos = h => h.doc.getElementById('photos').children.filter(item => item.tag === 'figure');
const photoText = item => item.children.find(child => child.tag === 'figcaption').textContent;
const retryButton = item => item.children.find(child => child.tag === 'button');

test('scaled map coordinates exclude borders and outside points without clamping', () => {
  const rect = { left: 101, top: 201, width: 360, height: 240 };
  assert.deepEqual(mapCell(101, 201, rect), { x: 0, y: 0 });
  assert.deepEqual(mapCell(460.99, 440.99, rect), { x: 17, y: 11 });
  for (const [x, y] of [[100, 201], [461, 201], [101, 441], [NaN, 201], [101, Infinity]]) {
    assert.equal(mapCell(x, y, rect), null);
  }
  assert.equal(mapCell(101, 201, { ...rect, width: 0 }), null);
});

test('fire tool is opt-in; pointer conversion and random fire send exact queued API bodies', async () => {
  const h = setup(async path => reply(snapshot({ devices: [{ id: 'D1', name: '设备1', x: 3, y: 2, checked: false, fault: false }] }), path !== '/api/state'));
  await h.app.refresh(); await flush();
  const canvas = h.doc.getElementById('map');
  await canvas.click({ clientX: 171, clientY: 251 });
  assert.equal(h.calls.length, 1);
  h.doc.getElementById('toolFire').click();
  assert.equal(h.doc.getElementById('toolFire').attrs['aria-pressed'], 'true');
  await canvas.click({ clientX: 171, clientY: 251 }); await flush();
  assert.equal(h.calls.at(-1)[0], '/api/fire');
  assert.deepEqual(JSON.parse(h.calls.at(-1)[1].body), { x: 3, y: 2 });
  await canvas.click({ clientX: 100, clientY: 250 }); await flush();
  assert.equal(h.calls.length, 2);
  await h.doc.getElementById('randomFire').click(); await flush();
  assert.equal(h.calls.at(-1)[0], '/api/random-fire');
  assert.deepEqual(JSON.parse(h.calls.at(-1)[1].body), {});
  assert.equal(h.doc.getElementById('toolWall').disabled, false);
  assert.match(h.doc.getElementById('mapHint').textContent, /放置.*清除/);
});

test('illegal fire edits reconcile the real state, show the backend reason and stop scheduling', async () => {
  const h = setup(async path => path === '/api/fire'
    ? { ok: false, status: 400, json: async () => ({ ok: false, message: '机器人占用该检查点' }) }
    : reply(snapshot({ mode: 'running' }), path !== '/api/state'));
  await h.app.refresh(); await flush(); await h.app.start(); await flush();
  assert.equal(await h.app.fire(3, 2), false); await flush();
  assert.equal(h.calls.at(-1)[0], '/api/state'); assert.equal(h.timers.size, 0);
  assert.match(h.doc.getElementById('notice').textContent, /机器人占用该检查点/);
});

test('slow fire edit and automatic step share a queue; a paused edit invalidates the waiting step', async () => {
  const edit = deferred();
  const h = setup(async path => path === '/api/fire' ? edit.promise
    : reply(snapshot({ mode: path === '/api/start' ? 'running' : 'idle' }), path !== '/api/state'));
  await h.app.refresh(); await flush(); await h.app.start(); await flush();
  const editing = h.app.fire(3, 2); await flush(); await h.tick();
  assert.equal(h.calls.at(-1)[0], '/api/fire');
  edit.resolve(reply(snapshot({ mode: 'paused' }))); await editing; await flush();
  assert.equal(h.calls.filter(([p]) => p === '/api/step').length, 0);
  assert.equal(h.timers.size, 0);
});

test('historical events never auto-capture; new IDs capture once with safe text and PNG download', async () => {
  let value = fireState();
  const h = setup(async () => reply(value, false));
  await h.app.refresh(); await flush(); assert.equal(photos(h).length, 0);
  value = fireState({ events: [fireEvent(), fireEvent(2, { name: '<img onerror=evil>' })] });
  await h.app.refresh(); await flush();
  assert.equal(photos(h).length, 1); const figure = photos(h)[0];
  assert.match(photoText(figure), /<img onerror=evil>/);
  assert.match(photoText(figure), /场景 1.*事件 2/);
  const link = figure.children.find(child => child.tag === 'a');
  assert.equal(link.href, 'data:image/png;base64,TEST');
  assert.equal(link.download, 'aurora-scene-1-fire-event-2.png');
  await h.app.refresh(); await flush(); assert.equal(photos(h).length, 1);
  assert.equal(h.calls.every(([p]) => p === '/api/state'), true);
});

test('a new scene clears photos and establishes a fresh history baseline before reusing event IDs', async () => {
  let value = snapshot(); const h = setup(async () => reply(value, false));
  await h.app.refresh(); await flush(); value = fireState(); await h.app.refresh(); await flush();
  assert.equal(photos(h).length, 1);
  value = fireState({ scene_id: 2 }); await h.app.refresh(); await flush(); assert.equal(photos(h).length, 0);
  value = fireState({ scene_id: 2, events: [fireEvent(), fireEvent(2)] });
  await h.app.refresh(); await flush(); assert.equal(photos(h).length, 1);
  assert.match(photoText(photos(h)[0]), /场景 2.*事件 2/);
});

for (const badPNG of ['throw', 'data:,', 'data:image/jpeg;base64,TEST']) {
  test('PNG failure ' + badPNG + ' stops the loop and retries the saved snapshot only on explicit request', async () => {
    const h = setup(async path => path === '/api/state' ? reply(snapshot(), false)
      : reply(path === '/api/start' ? snapshot({ mode: 'running' })
        : fireState({ mode: path === '/api/step' ? 'running' : 'paused', robot: path === '/api/move' ? [8, 1] : [2, 1] })));
    await h.app.refresh(); await flush();
    const original = h.doc.createElement; let captures = 0, failing = true;
    const robotPositions = [];
    h.doc.createElement = tag => {
      const item = original(tag);
      if (tag === 'canvas') {
        item.getContext = () => new Proxy({}, { get: (_, key) => key === 'translate'
          ? (x, y) => robotPositions.push([x, y]) : () => {} });
        item.toDataURL = () => { captures++; if (failing) {
          if (badPNG === 'throw') throw new Error('PNG encoder failed'); return badPNG;
        } return 'data:image/png;base64,RETRY'; };
      }
      return item;
    };
    await h.app.start(); await flush(); await h.tick();
    assert.equal(h.timers.size, 0); assert.equal(captures, 1);
    assert.match(h.doc.getElementById('notice').textContent, /照片生成失败/);
    assert.match(photoText(photos(h)[0]), /失败/);
    assert.equal(photos(h)[0].children.some(child => child.tag === 'a'), false);
    // Same-scene GET still contains the event, but must never auto-retry it.
    await h.app.pause(); await flush();
    assert.equal(captures, 1); failing = false;
    // A later authoritative response moves the robot; retry must retain the
    // discovery image, rather than photographing the latest display.
    await h.app.move('right'); await flush();
    assert.deepEqual(robotPositions.at(-1), [340, 60]);
    const old = photos(h)[0]; await retryButton(old).click(); await flush();
    assert.equal(captures, 2); assert.equal(photos(h).length, 1);
    assert.equal(photos(h)[0].children.find(child => child.tag === 'a').href, 'data:image/png;base64,RETRY');
    assert.equal(h.calls.some(([p]) => /photo|ack/.test(p)), false);
    assert.deepEqual(robotPositions.at(-1), [100, 60]);
  });
}

test('pause ignores a late step screenshot; the authoritative pause response captures its new event once', async () => {
  const step = deferred();
  const h = setup(async path => path === '/api/state' ? reply(snapshot(), false) : path === '/api/step' ? step.promise
    : reply(path === '/api/start' ? snapshot({ mode: 'running' }) : fireState({ mode: 'paused' })));
  await h.app.refresh(); await flush(); await h.app.start(); await flush(); await h.tick();
  const paused = h.app.pause(); step.resolve(reply(fireState({ mode: 'running' })));
  await paused; await flush(); assert.equal(photos(h).length, 1); assert.equal(h.timers.size, 0);
});

test('reset during a late step cannot retain or capture the old event in the new scene', async () => {
  const step = deferred();
  const h = setup(async path => path === '/api/state' ? reply(snapshot(), false) : path === '/api/step' ? step.promise
    : reply(snapshot({ mode: path === '/api/start' ? 'running' : 'idle', scene_id: path === '/api/reset' ? 2 : 1 })));
  await h.app.refresh(); await flush(); await h.app.start(); await flush(); await h.tick();
  const reset = h.app.reset(); step.resolve(reply(fireState({ mode: 'running' })));
  await reset; await flush(); assert.equal(photos(h).length, 0); assert.equal(h.timers.size, 0);
});

test('a detached retry control cannot photograph an old scene after reset', async () => {
  let value = snapshot(); const h = setup(async path => path === '/api/reset'
    ? reply(snapshot({ scene_id: 2 })) : reply(value, false));
  await h.app.refresh(); await flush();
  const original = h.doc.createElement; let captures = 0;
  h.doc.createElement = tag => {
    const item = original(tag);
    if (tag === 'canvas') item.toDataURL = () => { captures++; throw new Error('encoder'); };
    return item;
  };
  value = fireState(); await h.app.refresh(); await flush();
  const oldRetry = retryButton(photos(h)[0]); assert.equal(captures, 1);
  await h.app.reset(); await flush(); await oldRetry.click(); await flush();
  assert.equal(captures, 1); assert.equal(photos(h).length, 0);
});

test('new fire and device events are processed in ID order without a fire banner', async () => {
  let value = snapshot(); const h = setup(async () => reply(value, false));
  await h.app.refresh(); await flush();
  value = fireState({ events: [fireEvent(), fireEvent(2, { category: 'device', fire_id: null, device_id: 'D1', name: '故障设备' })] });
  await h.app.refresh(); await flush();
  assert.deepEqual(photos(h).map(p => p.dataset.eventId), ['2', '1']);
  assert.equal(h.doc.getElementById('fireCount').textContent, '1');
});

test('malformed event IDs/categories/coordinates cannot generate evidence or replace valid state', async () => {
  let value = snapshot(); const h = setup(async () => reply(value, false));
  await h.app.refresh(); await flush();
  for (const patch of [{ id: 0 }, { category: 'bogus' }, { x: 18 }, { fire_id: null }, { device_id: 'D1' }]) {
    value = fireState({ events: [fireEvent(1, patch)] });
    assert.equal(await h.app.refresh(), false); await flush(); assert.equal(photos(h).length, 0);
  }
});

test('C7 obstacle tool is exclusive and posts scaled coordinates', async () => {
  const h = setup(async p => reply(snapshot(), p !== '/api/state'));
  await h.app.refresh(); await flush();
  h.doc.getElementById('toolFire').click(); h.doc.getElementById('toolWall').click();
  assert.equal(h.doc.getElementById('toolFire').attrs['aria-pressed'], 'false');
  await h.doc.getElementById('map').click({clientX:171,clientY:251}); await flush();
  assert.equal(h.calls.at(-1)[0], '/api/obstacle');
  assert.deepEqual(JSON.parse(h.calls.at(-1)[1].body), {x:3,y:2});
});
test('C7 fault buttons use real state, serialize edits, and lock checked devices', async () => {
  const device={id:'D1',name:'设备1',x:3,y:2,fault:false,checked:false};
  const pending=deferred();
  const h=setup(async p => p==='/api/state' ? reply(snapshot({devices:[device]}),false) : pending.promise);
  await h.app.refresh(); await flush();
  const button=h.doc.getElementById('devices').children[0].children[2];
  const first=button.click(); await flush();
  assert.equal(button.disabled,true); assert.equal(await h.app.obstacle(2,2),false);
  assert.deepEqual(JSON.parse(h.calls.at(-1)[1].body),{device_id:'D1'});
  pending.resolve(reply(snapshot({devices:[{...device,fault:true,checked:true}]}))); await first; await flush();
  assert.equal(h.doc.getElementById('devices').children[0].children[2].disabled,true);
  assert.equal(await h.app.fault('D1'),false);
});
test('C7 logs display literal backend text newest first and reset clears it', async () => {
  const h=setup(async p => p==='/api/state' ? reply(snapshot({logs:['first','<img src=x>']}),false) : reply(snapshot({scene_id:2})));
  await h.app.refresh(); await flush();
  const list=h.doc.getElementById('logs');
  assert.deepEqual(list.children.map(x=>x.textContent),['<img src=x>','first']);
  assert.equal(list.children[0].innerHTML,undefined);
  await h.app.reset(); await flush(); assert.match(list.children[0].textContent,/暂无/);
});

const replayState = (patch={}) => snapshot({mode:'paused',robot:[3,1],steps:2,trail:[[1,1],[2,1],[3,1]],...patch});
test('C8 playback and seeking preserve real state and send no mutation requests', async()=>{
 const value=replayState(), before=JSON.stringify(value), h=setup(async()=>reply(value,false));
 await h.app.refresh(); await flush(); assert.equal(h.app.playReplay(),true);
 await h.tick(300); h.app.pauseReplay(); assert.equal(h.app.seekReplay(2),true);
 assert.equal(h.doc.getElementById('steps').textContent,'2'); assert.equal(JSON.stringify(value),before);
 assert.equal(h.doc.getElementById('replaySeek').value,'2');
 assert.equal(h.app.seekReplay(-1),false); assert.equal(h.app.seekReplay(3),false);
 assert.equal(h.calls.length,1); h.app.exitReplay(); assert.equal(h.timers.size,0);
});
test('C8 blocks every mutation and keyboard during active or paused replay',async()=>{
 const h=setup(async()=>reply(replayState({devices:[{id:'D1',name:'a',x:3,y:2,fault:false,checked:false}]}),false));
 await h.app.refresh(); await flush(); h.app.playReplay(); h.app.pauseReplay();
 for(const action of [()=>h.app.move('right'),()=>h.app.start(),()=>h.app.pause(),()=>h.app.reset(),()=>h.app.fire(2,2),()=>h.app.obstacle(2,2),()=>h.app.fault('D1')]) assert.equal(await action(),false);
 h.keys.keydown({key:'ArrowRight',target:{closest:()=>null},preventDefault(){throw Error('keyboard captured');}});
 assert.equal(h.calls.length,1); assert.equal(h.doc.getElementById('reset').disabled,true);
 assert.equal(h.doc.getElementById('devices').children[0].children[2].disabled,true);
 h.app.exitReplay(); assert.equal(h.doc.getElementById('reset').disabled,false);
});
for(const mode of ['idle','running']) test(`C8 refuses replay in ${mode}`,async()=>{
 const h=setup(async()=>reply(replayState({mode}),false)); await h.app.refresh(); await flush();
 assert.equal(h.app.playReplay(),false); assert.equal(h.timers.size,0);
});
test('C8 same-state poll keeps position; changed scene clears replay and stale callbacks',async()=>{
 let value=replayState(); const h=setup(async()=>reply(value,false)); await h.app.refresh(); await flush();
 h.app.playReplay(); const stale=[...h.timers.values()].find(t=>t.ms===300).fn;
 h.app.seekReplay(1); await h.tick(1000); assert.equal(h.doc.getElementById('replaySeek').value,'1');
 assert.equal(h.doc.getElementById('replayExit').disabled,false);
 value=snapshot({scene_id:2}); await h.tick(1000); stale(); await flush();
 assert.equal(h.doc.getElementById('replayExit').disabled,true); assert.equal(h.timers.size,0);
 assert.equal(h.doc.getElementById('steps').textContent,'0');
});
for(const patch of [{mode:'running'},{obstacles:[[5,5]]},{logs:['changed']},{trail:[[1,1],[1,2],[2,2]],robot:[2,2]}]) test('C8 business state change exits replay '+JSON.stringify(patch),async()=>{
 let value=replayState();const h=setup(async()=>reply(value,false));await h.app.refresh();await flush();h.app.playReplay();
 value=replayState(patch);await h.app.refresh();await flush();assert.equal(h.doc.getElementById('replayExit').disabled,true);assert.equal(h.timers.size,0);
});
test('C8 single point and truncated history report truthful scope',async()=>{
 let value=replayState({trail:[[1,1]],robot:[1,1],steps:0});const h=setup(async()=>reply(value,false));
 await h.app.refresh();await flush();h.app.playReplay();assert.equal(h.doc.getElementById('replayPause').disabled,true);
 assert.match(h.doc.getElementById('replayStatus').textContent,/1 \/ 1/);h.app.exitReplay();
 value=replayState({trail:Array.from({length:1000},(_,i)=>[1+i%2,1]),trail_truncated:true,steps:1200});
 await h.app.refresh();await flush();h.app.playReplay();assert.match(h.doc.getElementById('replayStatus').textContent,/最近 1000/);
 assert.doesNotMatch(h.doc.getElementById('replayStatus').textContent,/完整/);
});
test('C8 invalid or missing trail fails closed and exits replay',async()=>{
 let value=replayState();const h=setup(async()=>reply(value,false));await h.app.refresh();await flush();h.app.playReplay();
 for(const trail of [undefined,[],[[18,0]],Array(1001).fill([1,1])]){
 value=replayState({trail});assert.equal(await h.app.refresh(),false);await flush();assert.equal(h.doc.getElementById('replayExit').disabled,true);
 }
});
test('C8 replay overlays never enter PNG surfaces',async()=>{
 let value=replayState(); const h=setup(async()=>reply(value,false)); let pngOverlays=0;
 const original=h.doc.createElement;h.doc.createElement=tag=>{const e=original(tag);let overlays=0;
 if(tag==='canvas'){e.getContext=()=>new Proxy({},{get:(_,key)=>key==='strokeRect'?()=>overlays++:()=>{}});e.toDataURL=()=>{pngOverlays+=overlays;return 'data:image/png;base64,TEST';};}return e;};
 await h.app.refresh();await flush();h.app.playReplay();await h.tick(300);
 assert.ok(h.ctxCalls.some(([method]) => method === 'strokeRect'));
 value=replayState({events:[fireEvent(1,{category:'device',fire_id:null,device_id:'D1',name:'设备1'})]});
 await h.app.refresh();await flush();assert.equal(photos(h).length,1);assert.equal(pngOverlays,0);
});


test('C8 canceled playback callback cannot advance after immediate resume', async () => {
  const h = setup(async () => reply(replayState(), false));
  await h.app.refresh(); await flush(); h.app.playReplay();
  const oldFrame = [...h.timers.values()].find(t => t.ms === 300).fn;
  h.app.pauseReplay(); h.app.playReplay();
  oldFrame(); await flush();
  assert.equal(h.doc.getElementById('replaySeek').value, '0');
  assert.equal([...h.timers.values()].filter(t => t.ms === 300).length, 1);
  await h.tick(300);
  assert.equal(h.doc.getElementById('replaySeek').value, '1');
});

const metricText = h => ['metricSteps', 'metricDevices', 'metricCompletion', 'metricFires',
  'metricPhotoRequests', 'metricReplans'].map(id => h.doc.getElementById(id).textContent);

test('C9 displays every backend metric verbatim, including Python rounding and large counters', async () => {
  const value = snapshot({ steps: 23, metrics: { steps: 23, devices_checked: 1, devices_total: 8,
    completion_pct: 12, fires_active: 3, fire_photos_requested: 2, replans: 9007199254740991 } });
  const h = setup(async () => reply(value, false));
  await h.app.refresh(); await flush();
  assert.deepEqual(metricText(h), ['23', '1 / 8', '12%', '3', '2', '9007199254740991']);
  assert.equal(h.doc.getElementById('checked').textContent, '1 / 8');
  assert.equal(h.doc.getElementById('fireCount').textContent, '3');
});

test('C9 all malformed metrics fail closed, preserve last display and recover without fake zeros', async () => {
  const good = replayState(); let value = good;
  const h = setup(async () => reply(value, false));
  await h.app.refresh(); await flush(); const expected = metricText(h);
  const invalid = [undefined, null, [], {}, { ...good.metrics, completion_pct: 101 },
    { ...good.metrics, devices_checked: 1 }, { ...good.metrics, fire_photos_requested: 1 },
    { ...good.metrics, steps: 3 }];
  for (const key of Object.keys(good.metrics)) for (const bad of [undefined, -1, 1.5, '0', false, NaN, Infinity, Number.MAX_SAFE_INTEGER + 1]) {
    invalid.push({ ...good.metrics, [key]: bad });
  }
  for (const metrics of invalid) {
    value = { ...good, metrics }; assert.equal(await h.app.refresh(), false); await flush();
    assert.deepEqual(metricText(h), expected);
    assert.match(h.doc.getElementById('metricsStatus').textContent, /可能已过期/);
    assert.equal(h.doc.getElementById('manualControls').disabled, true);
  }
  value = good; assert.equal(await h.app.refresh(), true); await flush();
  assert.doesNotMatch(h.doc.getElementById('metricsStatus').textContent, /过期/);
  assert.equal(h.doc.getElementById('manualControls').disabled, false);
});

test('C9 missing initial metrics renders no counters and disables mutation controls', async () => {
  const h = setup(async () => reply(snapshot({ metrics: undefined }), false));
  assert.equal(await h.app.refresh(), false); await flush();
  assert.deepEqual(metricText(h), ['', '', '', '', '', '']);
  assert.match(h.doc.getElementById('metricsStatus').textContent, /尚无有效指标/);
  assert.equal(h.doc.getElementById('start').disabled, true);
});

test('C9 refresh, replay, seeking and polls do not accumulate or rewind metrics', async () => {
  const value = replayState(), before = JSON.stringify(value);
  const h = setup(async () => reply(value, false));
  await h.app.refresh(); await flush(); const expected = metricText(h);
  h.app.playReplay(); await h.tick(300); h.app.seekReplay(0); await h.tick(1000);
  await h.app.refresh(); await flush();
  assert.deepEqual(metricText(h), expected); assert.equal(JSON.stringify(value), before);
  assert.ok(h.calls.every(([path, options]) => path === '/api/state' && !options.method));
  h.app.exitReplay();
});

test('C9 metric-only business change exits replay and renders the new snapshot', async () => {
  let value = replayState(); const h = setup(async () => reply(value, false));
  await h.app.refresh(); await flush(); h.app.playReplay();
  value = { ...value, metrics: { ...value.metrics, replans: 4 } };
  await h.tick(1000);
  assert.equal(h.doc.getElementById('replayExit').disabled, true);
  assert.equal(h.doc.getElementById('metricReplans').textContent, '4');
});

test('C9 POST edit/step/reset snapshots update metrics; PNG failure cannot alter photo request count', async () => {
  let value = snapshot(); const h = setup(async path => reply(value, path !== '/api/state'));
  await h.app.refresh(); await flush();
  value = fireState({ metrics: { steps: 0, devices_checked: 0, devices_total: 4,
    completion_pct: 0, fires_active: 1, fire_photos_requested: 1, replans: 2 } });
  const original = h.doc.createElement;
  h.doc.createElement = tag => { const e = original(tag); if (tag === 'canvas') e.toDataURL = () => { throw Error('PNG failed'); }; return e; };
  await h.app.fire(3, 1); await flush();
  assert.deepEqual(metricText(h), ['0', '0 / 4', '0%', '1', '1', '2']);
  assert.match(photos(h)[0].children[0].textContent, /照片生成失败/);
  value = snapshot({ metrics: { ...value.metrics, fires_active: 0, fire_photos_requested: 0, replans: 3 } });
  await h.app.fire(3, 1); await flush();
  assert.deepEqual(metricText(h), ['0', '0 / 4', '0%', '0', '0', '3']);
  value = snapshot({ mode: 'running' }); await h.app.start(); await flush();
  value = snapshot({ mode: 'complete', steps: 32, metrics: { steps: 32, devices_checked: 4, devices_total: 4,
    completion_pct: 100, fires_active: 0, fire_photos_requested: 0, replans: 3 } });
  await h.tick(); assert.deepEqual(metricText(h), ['32', '4 / 4', '100%', '0', '0', '3']);
  value = snapshot({ scene_id: 2, metrics: { steps: 0, devices_checked: 0, devices_total: 4,
    completion_pct: 0, fires_active: 0, fire_photos_requested: 0, replans: 0 } });
  await h.app.reset(); await flush();
  assert.deepEqual(metricText(h), ['0', '0 / 4', '0%', '0', '0', '0']);
  assert.match(h.doc.getElementById('metricsStatus').textContent, /场景 2/);
});


// C10: real-state cases, PNG completion and human acknowledgement.
const incident = (status = 'photo_pending', patch = {}) => ({ id: 'F1', fire_id: 'F1', x: 3, y: 1,
  status, photo_event_id: 1, ...patch });
const caseState = (status = 'photo_pending', patch = {}) => fireState({ incidents: [incident(status)], ...patch });
const caseButton = h => h.doc.getElementById('incidentList').children[0]?.children.find(c => c.tag === 'button');
const caseText = h => h.doc.getElementById('incidentList').children.map(c => c.children.map(x => x.textContent).join(' ')).join(' ');

test('C10 displays PNG and download BEFORE completion; confirms separately without clearing or recapturing', async () => {
  let current = snapshot(), captures = 0;
  const h = setup(async (path, options) => {
    if (path === '/api/photo/complete') {
      assert.equal(photos(h).length, 1);
      assert.ok(photos(h)[0].children.some(c => c.tag === 'a' && c.download));
      assert.deepEqual(JSON.parse(options.body), { scene_id: 1, event_id: 1 });
      current = caseState('photographed');
    }
    if (path === '/api/fire/ack') {
      assert.deepEqual(JSON.parse(options.body), { scene_id: 1, fire_id: 'F1' });
      current = caseState('acknowledged');
    }
    return reply(current, path !== '/api/state');
  });
  const create = h.doc.createElement;
  h.doc.createElement = tag => { const e = create(tag); if (tag === 'canvas') e.toDataURL = () => { captures++; return 'data:image/png;base64,TEST'; }; return e; };
  await h.app.refresh(); await flush(); current = caseState(); await h.app.refresh(); await flush();
  assert.equal(h.calls.filter(([p]) => p === '/api/photo/complete').length, 1);
  assert.match(caseText(h), /已拍照/);
  const confirm = caseButton(h); assert.match(confirm.textContent, /确认已查看/);
  await confirm.click(); await flush(); await confirm.click(); await flush();
  assert.equal(h.calls.filter(([p]) => p === '/api/fire/ack').length, 1);
  assert.match(caseText(h), /已人工确认/); assert.equal(current.fires.length, 1);
  await h.app.refresh(); assert.equal(captures, 1);
  assert.equal(h.calls.some(([p]) => p === '/api/fire'), false);
});

test('C10 failed report keeps exact PNG; explicit retry only, duplicate clicks serialize', async () => {
  let current = snapshot(), reports = 0, captures = 0; const gate = deferred();
  const h = setup(async path => {
    if (path === '/api/photo/complete') {
      reports++;
      if (reports === 1) throw new TypeError('offline');
      await gate.promise; current = caseState('photographed');
    }
    return reply(current, path !== '/api/state');
  });
  const create = h.doc.createElement;
  h.doc.createElement = tag => { const e = create(tag); if (tag === 'canvas') e.toDataURL = () => { captures++; return 'data:image/png;base64,TEST'; }; return e; };
  await h.app.refresh(); await flush(); current = caseState(); await h.app.refresh(); await flush();
  assert.equal(reports, 1); assert.equal(captures, 1); assert.match(caseButton(h).textContent, /重试上报/);
  const png = photos(h)[0].children[0].src;
  await h.app.refresh(); await flush(); assert.equal(reports, 1);
  const button = caseButton(h); const a = button.click(); const b = button.click(); await flush();
  assert.equal(reports, 2); gate.resolve(); await Promise.all([a,b]); await flush();
  assert.equal(captures, 1); assert.equal(photos(h)[0].children[0].src, png);
});

test('C10 failed PNG never reports; explicit original-snapshot retry reports once', async () => {
  let current = snapshot(), fail = true;
  const h = setup(async path => { if (path === '/api/photo/complete') current = caseState('photographed'); return reply(current, path !== '/api/state'); });
  const create = h.doc.createElement;
  h.doc.createElement = tag => { const e = create(tag); if (tag === 'canvas') e.toDataURL = () => { if (fail) throw Error('PNG blocked'); return 'data:image/png;base64,TEST'; }; return e; };
  await h.app.refresh(); await flush(); current = caseState(); await h.app.refresh(); await flush();
  assert.equal(h.calls.some(([p]) => p === '/api/photo/complete'), false);
  fail = false; current = caseState('photo_pending', { robot: [4,4] }); await h.app.refresh(); await flush();
  await retryButton(photos(h)[0]).click(); await flush();
  assert.match(photoText(photos(h)[0]), /机器人 \(2, 1\)/);
  assert.equal(h.calls.filter(([p]) => p === '/api/photo/complete').length, 1);
});

test('C10 historical pending needs explicit capture and labels current snapshot honestly', async () => {
  let current = caseState('photo_pending', { robot: [7,7] });
  const h = setup(async path => { if (path === '/api/photo/complete') current = caseState('photographed'); return reply(current, path !== '/api/state'); });
  await h.app.refresh(); await flush(); assert.equal(photos(h).length, 0); assert.equal(h.calls.length, 1);
  assert.match(caseButton(h).textContent, /当前场景补拍/);
  await caseButton(h).click(); await flush();
  assert.equal(photos(h).length, 1); assert.match(photoText(photos(h)[0]), /当前场景补拍/);
  assert.match(photoText(photos(h)[0]), /机器人 \(7, 7\)/);
  assert.equal(h.calls.at(-1)[0], '/api/photo/complete');
});

test('C10 cleared case is terminal; detached retry cannot report or capture', async () => {
  let current = caseState(); const h = setup(async path => reply(current, path !== '/api/state'));
  await h.app.refresh(); await flush(); const old = caseButton(h); assert.ok(old);
  current = caseState('cleared', { fires: [] }); await h.app.refresh(); await flush();
  await old.click(); await flush(); assert.equal(photos(h).length, 0);
  assert.equal(h.calls.some(([p]) => p === '/api/photo/complete'), false);
  assert.match(caseText(h), /已清除/); assert.equal(caseButton(h), undefined);
});

test('C10 replay locks pending capture and confirmation; changed case exits replay', async () => {
  let current = caseState('photo_pending', { mode: 'paused' });
  const h = setup(async path => reply(current, path !== '/api/state'));
  await h.app.refresh(); await flush(); const old = caseButton(h); assert.ok(old);
  h.app.playReplay(); assert.equal(caseButton(h).disabled, true); await old.click();
  assert.equal(h.calls.length, 1); assert.equal(photos(h).length, 0);
  current = caseState('photographed', { mode: 'paused' }); await h.app.refresh(); await flush();
  assert.equal(h.doc.getElementById('replayExit').disabled, true);
  h.app.playReplay(); assert.equal(caseButton(h).disabled, true); await caseButton(h).click();
  assert.equal(h.calls.some(([p]) => p === '/api/fire/ack'), false);
});

test('C10 reset waits for in-flight report, ignores late result and invalidates detached case actions', async () => {
  let current = snapshot(); const gate = deferred();
  const h = setup(async path => { if (path === '/api/photo/complete') return gate.promise;
    if (path === '/api/reset') current = snapshot({ scene_id: 2 }); return reply(current, path !== '/api/state'); });
  await h.app.refresh(); await flush(); current = caseState(); const refreshing = h.app.refresh(); await flush();
  assert.equal(h.calls.at(-1)[0], '/api/photo/complete'); const old = caseButton(h);
  const resetting = h.app.reset(); await flush(); assert.equal(h.calls.at(-1)[0], '/api/photo/complete');
  gate.resolve(reply(caseState('photographed'))); await Promise.all([refreshing,resetting]); await flush();
  if (old) await old.click();
  assert.equal(photos(h).length, 0); assert.equal(h.calls.at(-1)[0], '/api/reset');
  assert.equal(h.doc.getElementById('incidentList').children.length, 1);
});

test('C10 malformed/missing cases rejected instead of displaying fictitious completion', () => {
  const { validateState } = require('./app.js');
  for (const incidents of [undefined, {}, [incident('finished')], [incident('alerted')],
    [incident('photo_pending', { photo_event_id: null })], [incident('photographed', { x: 18 })],
    [incident('photographed', { fire_id: 'F2' })], [incident(), incident()]]) {
    assert.throws(() => validateState(snapshot({ incidents })));
  }
});


test('C10 automatic loop waits for reporting, then schedules exactly one next step', async () => {
  const report = deferred(); let current = snapshot();
  const h = setup(async path => {
    if (path === '/api/start') current = snapshot({ mode: 'running' });
    if (path === '/api/step') current = caseState('photo_pending', { mode: 'running' });
    if (path === '/api/photo/complete') return report.promise;
    return reply(current, path !== '/api/state');
  });
  await h.app.refresh(); await flush(); await h.app.start(); await flush(); await h.tick();
  assert.equal(h.calls.at(-1)[0], '/api/photo/complete');
  assert.equal([...h.timers.values()].filter(t => t.ms === 400).length, 0);
  assert.equal(h.calls.filter(([p]) => p === '/api/step').length, 1);
  report.resolve(reply(caseState('photographed', { mode: 'running' }))); await flush();
  assert.equal([...h.timers.values()].filter(t => t.ms === 400).length, 1);
});

test('C10 report failure stops automatic loop; recovery showing cleared never retries', async () => {
  let current = snapshot();
  const h = setup(async path => {
    if (path === '/api/start') current = snapshot({ mode: 'running' });
    if (path === '/api/step') current = caseState('photo_pending', { mode: 'running' });
    if (path === '/api/photo/complete') { current = caseState('cleared', { fires: [], mode: 'running' }); throw Error('已清除'); }
    return reply(current, path !== '/api/state');
  });
  await h.app.refresh(); await flush(); await h.app.start(); await flush(); await h.tick(); await flush();
  assert.equal([...h.timers.values()].filter(t => t.ms === 400).length, 0);
  assert.match(caseText(h), /已清除/); assert.equal(photos(h).length, 1);
  await h.app.refresh(); await flush(); assert.equal(h.calls.filter(([p]) => p === '/api/photo/complete').length, 1);
});

test('C10 successful report with lost response recovers authoritative status without recapture', async () => {
  let current = snapshot();
  const h = setup(async path => {
    if (path === '/api/photo/complete') { current = caseState('acknowledged'); throw Error('response lost'); }
    return reply(current, path !== '/api/state');
  });
  await h.app.refresh(); await flush(); current = caseState(); await h.app.refresh(); await flush();
  assert.match(caseText(h), /已人工确认/); assert.equal(caseButton(h), undefined);
  await h.app.refresh(); await flush(); assert.equal(photos(h).length, 1);
  assert.equal(h.calls.filter(([p]) => p === '/api/photo/complete').length, 1);
});

test('C10 failed acknowledgement can retry; reset invalidates detached acknowledgement', async () => {
  let current = caseState('photographed'), attempts = 0;
  const h = setup(async path => {
    if (path === '/api/fire/ack') { attempts++; if (attempts === 1) throw Error('暂时失败'); current = caseState('acknowledged'); }
    if (path === '/api/reset') current = snapshot({ scene_id: 2 });
    return reply(current, path !== '/api/state');
  });
  await h.app.refresh(); await flush(); const old = caseButton(h);
  await old.click(); await flush(); assert.match(caseText(h), /待人工确认/);
  await caseButton(h).click(); await flush(); assert.match(caseText(h), /已人工确认/);
  await h.app.reset(); await flush(); await old.click(); assert.equal(attempts, 2);
});

test('C10 device PNG never calls fire completion or acknowledgement', async () => {
  let current = snapshot(); const h = setup(async path => reply(current, path !== '/api/state'));
  await h.app.refresh(); await flush();
  current = snapshot({ events: [fireEvent(1, { category: 'device', fire_id: null, device_id: 'D1' })] });
  await h.app.refresh(); await flush(); assert.equal(photos(h).length, 1);
  assert.equal(h.calls.some(([p]) => /photo\/complete|fire\/ack/.test(p)), false);
});

test('checkpoint fire tool rejects empty ground without stopping the active patrol', async () => {
  const devices = [{ id: 'D1', name: '设备1', x: 3, y: 2, checked: false, fault: false }];
  const h = setup(async path => reply(snapshot({ devices, mode: path === '/api/start' ? 'running' : 'idle' }), path !== '/api/state'));
  await h.app.refresh(); await h.app.start(); await flush();
  h.doc.getElementById('toolFire').click();
  await h.doc.getElementById('map').click({ clientX: 211, clientY: 291 }); await flush();
  assert.equal(h.calls.some(([path]) => path === '/api/fire'), false);
  assert.match(h.doc.getElementById('notice').textContent, /检查点/);
  assert.equal([...h.timers.values()].filter(t => t.ms === 400).length, 1);
});

test('photographed checkpoint does not wait for acknowledgement before following patrol steps', async () => {
  let current = snapshot(), steps = 0;
  const h = setup(async path => {
    if (path === '/api/start') current = snapshot({ mode: 'running' });
    if (path === '/api/step') current = caseState(++steps === 1 ? 'photo_pending' : 'photographed', { mode: steps < 3 ? 'running' : 'complete', steps });
    if (path === '/api/photo/complete') current = caseState('photographed', { mode: 'running', steps });
    return reply(current, path !== '/api/state');
  });
  await h.app.refresh(); await h.app.start(); await flush();
  await h.tick(); await flush(); await h.tick(); await flush(); await h.tick(); await flush();
  assert.equal(steps, 3);
  assert.equal(h.doc.getElementById('mode').textContent, '已完成');
  assert.equal(h.calls.filter(([path]) => path === '/api/photo/complete').length, 1);
  assert.equal(h.calls.some(([path]) => path === '/api/fire/ack'), false);
  assert.equal(h.timers.size, 0);
});

test('random checkpoint button disables when all points are burning or occupied, and recovers after clearing', async () => {
  const devices = [{ id: 'D1', name: '设备1', x: 3, y: 2, checked: false, fault: false },
    { id: 'D2', name: '设备2', x: 14, y: 2, checked: false, fault: false }];
  let current = snapshot({ devices, robot: [14, 2], fires: [{ id: 'F1', x: 3, y: 2, observed: false }] });
  const h = setup(async path => reply(current, path !== '/api/state'));
  await h.app.refresh(); await flush();
  assert.equal(h.doc.getElementById('randomFire').disabled, true);
  await h.doc.getElementById('randomFire').click(); await flush();
  assert.equal(h.calls.some(([path]) => path === '/api/random-fire'), false);
  current = snapshot({ devices, robot: [14, 2] });
  await h.app.refresh(); await flush();
  assert.equal(h.doc.getElementById('randomFire').disabled, false);
  await h.doc.getElementById('randomFire').click(); await flush();
  assert.equal(h.calls.at(-1)[0], '/api/random-fire');
});

const blockedNavigation = {waiting:true,trapped:false,blocked:[{kind:'device',id:'D3'}]};
test('blocked waiting displays reason and polls GET without stepping until edit restores route', async () => {
  let current=snapshot();
  const h=setup(async path=>{
    if(path==='/api/start') current=snapshot({mode:'paused',navigation:blockedNavigation});
    if(path==='/api/obstacle') current=snapshot({mode:'running'});
    return reply(current,path!=='/api/state');
  });
  await h.app.refresh(); await h.app.start(); await flush();
  assert.equal(h.doc.getElementById('mode').textContent,'受阻等待');
  assert.match(h.doc.getElementById('notice').textContent,/D3/);
  await h.tick(1000); await flush();
  assert.equal(h.calls.at(-1)[0],'/api/state');
  assert.equal(h.calls.some(([p])=>p==='/api/step'),false);
  await h.app.obstacle(3,8); await flush();
  assert.equal([...h.timers.values()].filter(t=>t.ms===400).length,1);
  assert.equal([...h.timers.values()].filter(t=>t.ms===1000).length,0);
  await h.tick(); await flush(); assert.equal(h.calls.at(-1)[0],'/api/step');
});
test('pause while blocked cancels polling and clearing does not restart local patrol', async () => {
  let current=snapshot();
  const h=setup(async path=>{
    if(path==='/api/start') current=snapshot({mode:'paused',navigation:blockedNavigation});
    if(path==='/api/pause') current=snapshot({mode:'paused',navigation:{...blockedNavigation,waiting:false}});
    if(path==='/api/obstacle') current=snapshot({mode:'paused'});
    return reply(current,path!=='/api/state');
  });
  await h.app.refresh(); await h.app.start(); await flush();
  const stale=[...h.timers.values()].find(t=>t.ms===1000); assert.ok(stale);
  await h.app.pause(); await flush(); stale.fn(); await flush();
  await h.app.obstacle(3,8); await flush(); assert.equal(h.timers.size,0);
  assert.equal(h.calls.some(([p])=>p==='/api/step'),false);
});
test('blocked targets stay visible while reachable work continues and after refresh', async () => {
  const h=setup(async path=>reply(snapshot({mode:'running',navigation:{...blockedNavigation,waiting:false}}),path!=='/api/state'));
  await h.app.refresh(); await flush(); assert.match(h.doc.getElementById('notice').textContent,/D3.*受阻/);
  await h.app.start(); await h.app.obstacle(2,2); await flush();
  assert.match(h.doc.getElementById('notice').textContent,/D3.*受阻/);
});

test('waiting locks manual controls; an edit invalidates a timer already queued behind it', async () => {
  let current=snapshot(); const edit=deferred();
  const h=setup(async path=>{
    if(path==='/api/start') current=snapshot({mode:'paused',navigation:blockedNavigation});
    if(path==='/api/obstacle') { await edit.promise; current=snapshot({mode:'running'}); }
    return reply(current,path!=='/api/state');
  });
  await h.app.refresh(); await h.app.start(); await flush();
  assert.equal(h.doc.getElementById('manualControls').disabled,true);
  const old=[...h.timers.values()].find(t=>t.ms===1000);
  const editing=h.app.obstacle(3,8); await flush(); old.fn(); await flush();
  edit.resolve(); await editing; await flush();
  assert.equal(h.calls.filter(([p])=>p==='/api/step').length,0);
  old.fn(); await flush(); // A cancelled browser callback must not touch the new timer.
  assert.equal(h.calls.filter(([p])=>p==='/api/step').length,0);
  await h.tick(); await flush();
  assert.equal(h.calls.filter(([p])=>p==='/api/step').length,1);
});

test('waiting poll observes external clear and resumes exactly one loop', async () => {
  let current=snapshot();
  const h=setup(async path=>{
    if(path==='/api/start') current=snapshot({mode:'paused',navigation:blockedNavigation});
    return reply(current,path!=='/api/state');
  });
  await h.app.refresh(); await h.app.start(); await flush();
  current=snapshot({mode:'running'});
  await h.tick(1000); await flush();
  assert.equal(h.calls.at(-1)[0],'/api/state');
  assert.equal([...h.timers.values()].filter(t=>t.ms===400).length,1);
  await h.tick(); await flush(); assert.equal(h.calls.at(-1)[0],'/api/step');
});

test('waiting poll failure retains its error and stops; reset cannot revive a stale poll', async () => {
  let current=snapshot(), fail=false;
  const h=setup(async path=>{
    if(path==='/api/start') current=snapshot({mode:'paused',navigation:blockedNavigation});
    if(path==='/api/reset') current=snapshot({scene_id:2});
    if(fail) { fail=false; throw Error('连接断开'); }
    return reply(current,path!=='/api/state');
  });
  await h.app.refresh(); await h.app.start(); await flush();
  fail=true; await h.tick(1000); await flush();
  assert.match(h.doc.getElementById('notice').textContent,/连接断开/);
  assert.equal(h.timers.size,0);
  await h.app.start(); await flush();
  const stale=[...h.timers.values()].find(t=>t.ms===1000);
  await h.app.reset(); await flush(); stale.fn(); await flush();
  assert.equal(h.timers.size,0); assert.equal(h.calls.at(-1)[0],'/api/reset');
});


test('five-round defaults load and reset; single mode remains selectable', async () => {
  const config = {mode:'cycle', rounds:5, fire_rule:'per_round', fire_probability:25, rest_seconds:6};
  const h = setup(async path => reply(snapshot({scene_id:path === '/api/reset' ? 2:1,
    patrol:patrol({config, round_id:0, phase:'ready', auto_requested:false})}), path !== '/api/state'));
  await h.app.refresh(); await flush();
  const value = id => String(h.doc.getElementById(id).value);
  assert.equal(value('patrolMode'), 'cycle'); assert.equal(value('patrolRounds'), '5');
  assert.equal(value('fireRule'), 'per_round'); assert.equal(value('restSeconds'), '6');
  h.doc.getElementById('patrolMode').value = 'single'; h.doc.getElementById('patrolMode').change();
  assert.equal(value('patrolRounds'), '1'); assert.equal(value('fireRule'), 'first_start');
  assert.equal(h.doc.getElementById('patrolRounds').disabled, true);
  h.doc.getElementById('patrolMode').value = 'cycle'; h.doc.getElementById('patrolMode').change();
  assert.equal(value('patrolRounds'), '5'); assert.equal(value('fireRule'), 'per_round');
  assert.equal(h.doc.getElementById('patrolRounds').disabled, false);
  await h.app.reset(); await flush();
  assert.equal(value('patrolRounds'), '5'); assert.equal(value('restSeconds'), '6');
});


for (const phase of ['fetch', 'json']) test(`state ${phase} timeout aborts the read, releases refresh and ignores a late response`, async () => {
  const hung = deferred(); let first = true, signal;
  const h = setup(async (path, options) => {
    assert.equal(path, '/api/state');
    if (!first) return reply(snapshot({ steps: 7 }), false);
    signal = options.signal;
    return phase === 'fetch' ? hung.promise : { ok: true, json: () => hung.promise };
  });
  let settled = false;
  const refresh = h.app.refresh().then(result => { settled = true; return result; });
  await flush(); await h.tick(8000); await flush();
  assert.equal(signal?.aborted, true, 'a timed out read is actively aborted');
  assert.equal(settled, true, 'timeout releases the controller queue even if fetch ignores abort');
  assert.equal(await refresh, false);
  assert.equal(h.calls.length, 1, 'a timed out read waits for explicit retry');
  assert.equal(h.doc.getElementById('refreshState').disabled, false);
  assert.match(h.doc.getElementById('notice').textContent, /超时/);
  first = false; assert.equal(await h.app.refresh(), true); await flush();
  hung.resolve(phase === 'fetch' ? reply(snapshot({ steps: 2 }), false) : snapshot({ steps: 2 }));
  await flush();
  assert.equal(h.doc.getElementById('steps').textContent, '7', 'late read cannot overwrite the retry');
  assert.equal(h.timers.size, 0);
});

test('a hung recovery GET releases the queue without retrying an uncertain mutation', async () => {
  let reads = 0, recoverSignal, hang = true;
  const h = setup(async (path, options) => {
    if (path === '/api/move') throw new TypeError('connection lost after send');
    assert.equal(path, '/api/state'); reads++;
    if (reads > 1 && hang) { recoverSignal = options.signal; return new Promise(() => {}); }
    return reply(snapshot({steps: reads > 1 ? 1 : 0}), false);
  });
  await h.app.refresh(); await flush();
  let settled = false;
  const moving = h.app.move('right').then(result => { settled = true; return result; });
  await flush(); await h.tick(8000); await flush();
  assert.equal(recoverSignal?.aborted, true);
  assert.equal(settled, true);
  assert.equal(await moving, false);
  assert.equal(h.doc.getElementById('refreshState').disabled, false);
  assert.equal(h.calls.filter(([path]) => path === '/api/move').length, 1);
  hang = false; assert.equal(await h.app.refresh(), true); await flush();
  assert.equal(h.doc.getElementById('steps').textContent, '1');
  assert.equal(h.calls.filter(([path]) => path === '/api/move').length, 1);
});

test('every mutation carries the observed instance scene revision and per-page client', async () => {
  let current = snapshot({control:{instance_id:'server-one',revision:4,owner_id:null}});
  const h = setup(async (path, options) => {
    if (path !== '/api/state') {
      assert.equal(options.headers['X-Aurora-Instance'], 'server-one');
      assert.equal(options.headers['X-Aurora-Scene'], '1');
      assert.equal(options.headers['X-Aurora-Revision'], String(current.control.revision));
      assert.equal(options.headers['X-Aurora-Client'], 'tab-a');
      current = snapshot({control:{...current.control,revision:current.control.revision+1}});
    }
    return reply(current, path !== '/api/state');
  });
  await h.app.refresh();
  assert.equal(await h.app.move('right'), true); await flush();
  assert.equal(await h.app.obstacle(2,2), true); await flush();
  assert.equal(h.calls.length, 3);
});

test('another controller makes this page read-only until an explicit pause releases it', async () => {
  let current = snapshot({mode:'running',control:{instance_id:'server-one',revision:3,owner_id:'tab-b'}});
  const h = setup(async path => {
    if (path === '/api/pause') current = snapshot({mode:'paused',control:{instance_id:'server-one',revision:4,owner_id:null}});
    return reply(current, path !== '/api/state');
  });
  await h.app.refresh(); await flush();
  assert.equal(h.doc.getElementById('start').disabled, true);
  assert.equal(h.doc.getElementById('fireControls').disabled, true);
  assert.equal(await h.app.start(), false);
  assert.equal(await h.app.obstacle(2,2), false);
  assert.equal(h.calls.length, 1);
  assert.match(h.doc.getElementById('notice').textContent, /其他页面/);
  assert.equal(await h.app.pause(), true); await flush();
  assert.equal(h.doc.getElementById('start').disabled, false);
});

test('a rejected stale mutation only refreshes and never retries or restarts automatically', async () => {
  let reads=0;
  const h = setup(async path => path === '/api/state'
    ? reply(snapshot({scene_id:++reads, control:{instance_id:'server-one',revision:reads,owner_id:null}}),false)
    : {ok:false,status:409,json:async()=>({ok:false,message:'场景或状态已变化'})});
  await h.app.refresh(); assert.equal(await h.app.start(),false); await flush();
  assert.deepEqual(h.calls.map(([path])=>path), ['/api/state','/api/start','/api/state']);
  assert.match(h.doc.getElementById('mapHint').textContent, /场景 2/);
  assert.equal(h.timers.size,0);
});

test('service restart with reused scene IDs clears prior photos and detached fault actions', async () => {
  let value = snapshot({devices:[{id:'D1',name:'设备1',x:3,y:2,fault:false,checked:false}]});
  const h = setup(async path => reply(value, path !== '/api/state'));
  await h.app.refresh(); await flush();
  const oldFault = h.doc.getElementById('devices').children[0].children[2];
  value=fireState({devices:value.devices}); await h.app.refresh(); await flush();
  assert.equal(photos(h).length, 1);
  value=snapshot({devices:value.devices,control:{instance_id:'server-two',revision:0,owner_id:null}});
  await h.app.refresh(); await flush();
  assert.equal(photos(h).length, 0);
  const count=h.calls.length; await oldFault.click(); await flush();
  assert.equal(h.calls.length,count);
});

test('two controllers against real HTTP cannot drive a reset scene from an old tab', {timeout:15000}, async t => {
  const {spawn} = require('node:child_process');
  const path = require('node:path');
  const child = spawn('python', ['-B','-u','-c',
    'from server import World,create_server; w=World(); w.configure_patrol("single",1,"off",0,0); s=create_server(port=0,world=w); print(s.server_address[1],flush=True); s.serve_forever()'],
    {cwd:path.resolve(__dirname,'..'),stdio:['ignore','pipe','pipe']});
  t.after(() => { child.kill(); });
  let errors=''; child.stderr.on('data', chunk=>{errors+=chunk;});
  const port = await new Promise((resolve,reject)=>{
    const timer=setTimeout(()=>reject(Error('server startup timed out '+errors)),5000);
    child.once('error', error=>{clearTimeout(timer);reject(error);});
    child.once('exit', code=>{clearTimeout(timer);reject(Error(`server exited ${code}: ${errors}`));});
    child.stdout.once('data', data=>{clearTimeout(timer);resolve(Number(String(data).trim()));});
  });
  assert.ok(Number.isInteger(port) && port>0);
  const base=`http://127.0.0.1:${port}`;
  const a=setup((url,options)=>fetch(base+url,options),{clientId:'real-tab-a'});
  const b=setup((url,options)=>fetch(base+url,options),{clientId:'real-tab-b'});
  await Promise.all([a.app.refresh(),b.app.refresh()]); await flush();
  assert.equal(await a.app.start(),true); await flush();
  assert.equal(await b.app.start(),false); await flush();
  assert.match(b.doc.getElementById('notice').textContent,/其他页面/);
  assert.equal(await b.app.reset(),true); await flush();
  assert.equal(await b.app.start(),true); await flush();
  await a.tick();
  const deadline=Date.now()+5000;
  while (!/场景 2/.test(a.doc.getElementById('mapHint').textContent) && Date.now()<deadline) {
    await new Promise(resolve=>setTimeout(resolve,10));
  }
  assert.match(a.doc.getElementById('mapHint').textContent,/场景 2/);
  const actual=await (await fetch(base+'/api/state')).json();
  assert.equal(actual.scene_id,2);
  assert.equal(actual.steps,0);
  assert.deepEqual(actual.robot,[1,1]);
  assert.equal(actual.control.owner_id,'real-tab-b');
  assert.equal(a.timers.size,0);
  assert.equal(a.doc.getElementById('start').disabled,true);
  assert.equal(await b.app.pause(),true);
});

for (const nextOwner of ['tab-b', null]) test(`waiting poll stops immediately when controller changes to ${nextOwner}`, async () => {
  let reads=0;
  const h=setup(async path=>{
    if(path==='/api/state') reads++;
    return reply(snapshot({mode:'paused',navigation:blockedNavigation,
      control:{instance_id:'server-one',revision:reads,owner_id:reads>1?nextOwner:path==='/api/start'?'tab-a':null}}),path!=='/api/state');
  });
  await h.app.refresh(); await h.app.start(); await flush();
  await h.tick(1000); await flush();
  assert.equal(h.timers.size,0);
  assert.match(h.doc.getElementById('notice').textContent,/控制|调度已停止/);
  assert.equal(h.calls.filter(([path])=>path==='/api/step').length,0);
});

test('a local start cancelled before dispatch never reaches the server', async () => {
  const h=setup(async path=>reply(snapshot(),path!=='/api/state'));
  await h.app.refresh(); await flush();
  const starting=h.app.start(), pausing=h.app.pause();
  assert.equal(await starting,false); assert.equal(await pausing,true); await flush();
  assert.deepEqual(h.calls.map(([path])=>path),['/api/state','/api/pause']);
  assert.equal(h.timers.size,0);
});


for (const staleRounds of ['5', '']) test(`single start normalizes stale round input ${JSON.stringify(staleRounds)} before posting`, async () => {
  let config = {mode:'cycle', rounds:5, fire_rule:'per_round', fire_probability:25, rest_seconds:6};
  const h = setup(async (path, options) => {
    if (path === '/api/patrol/config') config = JSON.parse(options.body);
    return reply(snapshot({mode:path === '/api/start' ? 'running':'idle',
      patrol:patrol({config, round_id:path === '/api/start' ? 1:0, phase:path === '/api/start' ? 'active':'ready'})}), path !== '/api/state');
  });
  await h.app.refresh();
  // Simulate a restored/programmatically selected value without a change event.
  h.doc.getElementById('patrolMode').value = 'single';
  h.doc.getElementById('patrolRounds').value = staleRounds;
  assert.equal(await h.app.start(), true);
  assert.deepEqual(h.calls.map(([url]) => url), ['/api/state','/api/patrol/config','/api/start']);
  assert.equal(config.mode, 'single'); assert.equal(config.rounds, 1);
  assert.equal(h.doc.getElementById('patrolRounds').value, '1');
  assert.equal(h.doc.getElementById('patrolRounds').disabled, true);
  await h.app.pause();
});

test('mode input updates single round controls before the change event', async () => {
  const config = {mode:'cycle', rounds:5, fire_rule:'per_round', fire_probability:25, rest_seconds:6};
  const h = setup(async () => reply(snapshot({patrol:patrol({config, round_id:0, phase:'ready'})}), false));
  await h.app.refresh();
  const mode = h.doc.getElementById('patrolMode'); mode.value = 'single';
  if (mode.input) mode.input();
  assert.equal(h.doc.getElementById('patrolRounds').value, '1');
  assert.equal(h.doc.getElementById('patrolRounds').disabled, true);
  mode.value = 'cycle'; mode.input();
  assert.equal(h.doc.getElementById('patrolRounds').value, '5');
  assert.equal(h.doc.getElementById('patrolRounds').disabled, false);
});


test('single mode with an uncommitted selector change starts against real HTTP', {timeout:15000}, async t => {
  const {spawn} = require('node:child_process');
  const path = require('node:path');
  const child = spawn('python', ['-B','-u','-c',
    'from server import create_server; s=create_server(port=0); print(s.server_address[1],flush=True); s.serve_forever()'],
    {cwd:path.resolve(__dirname,'..'),stdio:['ignore','pipe','pipe']});
  t.after(() => { child.kill(); });
  let errors=''; child.stderr.on('data', chunk=>{errors+=chunk;});
  const port = await new Promise((resolve,reject)=>{
    const timer=setTimeout(()=>reject(Error('server startup timed out '+errors)),5000);
    child.once('error', error=>{clearTimeout(timer);reject(error);});
    child.once('exit', code=>{clearTimeout(timer);reject(Error(`server exited ${code}: ${errors}`));});
    child.stdout.once('data', data=>{clearTimeout(timer);resolve(Number(String(data).trim()));});
  });
  assert.ok(Number.isInteger(port) && port>0);
  const base=`http://127.0.0.1:${port}`;
  const h=setup((url,options)=>fetch(base+url,options),{clientId:'single-mode-tab'});
  await h.app.refresh();
  assert.equal(h.doc.getElementById('patrolRounds').value,'5');
  h.doc.getElementById('patrolMode').value='single';
  assert.equal(await h.app.start(),true);
  const actual=await (await fetch(base+'/api/state')).json();
  assert.equal(actual.patrol.config.mode,'single');
  assert.equal(actual.patrol.config.rounds,1);
  assert.equal(actual.patrol.round_id,1);
  assert.equal(actual.mode,'running');
  assert.equal(actual.control.owner_id,'single-mode-tab');
  assert.equal(h.doc.getElementById('patrolRounds').value,'1');
  assert.equal(await h.app.pause(),true);
});

test('prominent patrol round uses backend phase and clears on reset', async () => {
  let current = snapshot({patrol:patrol({config:{mode:'cycle',rounds:5,fire_rule:'off',fire_probability:25,rest_seconds:6},round_id:0,phase:'ready',auto_requested:false})});
  const h = setup(async path => reply(current, path !== '/api/state'));
  await h.app.refresh();
  assert.equal(h.doc.getElementById('patrolRound').textContent, '尚未开始 · 共 5 轮');
  h.doc.getElementById('patrolRounds').value = '10';
  h.doc.getElementById('patrolRounds').input?.();
  assert.equal(h.doc.getElementById('patrolRound').textContent, '尚未开始 · 共 10 轮', 'unstarted settings preview updates immediately');
  assert.match(h.doc.getElementById('patrolStatus').textContent, /待启动设置/);
  for (const [round, phase, mode, expected] of [
    [2,'active','running','第 2 / 5 轮'], [2,'active','paused','第 2 / 5 轮'],
    [3,'resting','paused','第 3 / 5 轮'], [4,'finished','complete','第 4 / 5 轮'],
    [5,'finished','complete','已完成 5 / 5 轮']
  ]) {
    current = snapshot({mode,patrol:patrol({...current.patrol,round_id:round,phase,depart_at:phase==='resting'?Date.now()+6000:null})});
    await h.app.refresh();
    assert.equal(h.doc.getElementById('patrolRound').textContent, expected);
  }
  current = snapshot({scene_id:2,patrol:patrol({...current.patrol,round_id:0,phase:'ready',auto_requested:false})});
  await h.app.reset();
  assert.equal(h.doc.getElementById('patrolRound').textContent, '尚未开始 · 共 5 轮');
});

test('failed state read marks prominent round as stale instead of current', async () => {
  let fail = false;
  const h = setup(async path => { if(fail) throw new TypeError('offline'); return reply(snapshot({patrol:patrol()}), path !== '/api/state'); });
  await h.app.refresh(); fail = true;
  await h.app.refresh();
  assert.equal(h.doc.getElementById('patrolRound').textContent, '轮次待刷新');
});

test('case cards omit repeated explanatory prose but keep archive identity and confirmation', async () => {
  const history = [{round_id:1,steps:72,end_robot:[1,1],devices:[],fires:[],event_ids:[1]}];
  const h=setup(async path=>reply(caseState('photographed',{events:[fireEvent(1,{round_id:1})],patrol:patrol({round_id:2,history})}),path!=='/api/state'));
  await h.app.refresh(); await flush();
  const card=h.doc.getElementById('incidentList').children[0];
  assert.match(caseText(h),/F1.*待人工确认.*第 1 轮归档/);
  assert.doesNotMatch(caseText(h), /当前地图是否有火以地图标记为准|归档不代表人工确认或灭火/, 'removed archive explanation must not reappear');
  assert.match(caseText(h), /先查看此前下载的原图/);
  assert.match(caseButton(h).textContent,/确认已查看照片/);
  assert.equal(caseButton(h).disabled,false);
});


test('draft round preview validates bounds and tracks single/cycle mode without writing the server', async()=>{
  const current=snapshot({patrol:patrol({config:{mode:'cycle',rounds:5,fire_rule:'off',fire_probability:25,rest_seconds:6},round_id:0,phase:'ready',auto_requested:false})});
  const h=setup(async path=>reply(current,path!=='/api/state')); await h.app.refresh();
  const rounds=h.doc.getElementById('patrolRounds'),label=h.doc.getElementById('patrolRound');
  for(const value of ['','0','21','-1','1.5','abc']){rounds.value=value;rounds.input?.();assert.equal(label.textContent,'尚未开始 · 轮数待修正');}
  for(const value of ['1','10','20']){rounds.value=value;rounds.input?.();assert.equal(label.textContent,`尚未开始 · 共 ${value} 轮`);}
  h.doc.getElementById('patrolMode').value='single';h.doc.getElementById('patrolMode').change();assert.equal(label.textContent,'尚未开始 · 共 1 轮');
  h.doc.getElementById('patrolMode').value='cycle';h.doc.getElementById('patrolMode').change();assert.equal(label.textContent,'尚未开始 · 共 5 轮');
  assert.deepEqual(h.calls.map(c=>c[0]),['/api/state']);assert.equal(current.patrol.config.rounds,5);
});

test('draft round preview survives a pause before start but reset restores server defaults',async()=>{
  const config={mode:'cycle',rounds:5,fire_rule:'off',fire_probability:25,rest_seconds:6};
  const h=setup(async path=>reply(snapshot({scene_id:path==='/api/reset'?2:1,patrol:patrol({config,round_id:0,phase:'ready',auto_requested:false})}),path!=='/api/state'));
  await h.app.refresh();const rounds=h.doc.getElementById('patrolRounds');rounds.value='10';rounds.input?.();
  await h.app.pause();assert.equal(h.doc.getElementById('patrolRound').textContent,'尚未开始 · 共 10 轮');
  await h.app.reset();assert.equal(h.doc.getElementById('patrolRound').textContent,'尚未开始 · 共 5 轮');assert.equal(rounds.value,'5');
});

test('spectator and failed reads cannot display editable draft rounds as current backend state',async()=>{
  const config={mode:'cycle',rounds:5,fire_rule:'off',fire_probability:25,rest_seconds:6};
  let current=snapshot({patrol:patrol({config,round_id:0,phase:'ready',auto_requested:false})}),fail=false;
  const h=setup(async path=>{if(fail)throw new TypeError('offline');return reply(current,path!=='/api/state');});
  await h.app.refresh();const rounds=h.doc.getElementById('patrolRounds');rounds.value='10';rounds.input?.();
  current={...current,control:{...current.control,owner_id:'tab-b',revision:1}};await h.app.refresh();
  assert.equal(h.doc.getElementById('patrolRound').textContent,'尚未开始 · 共 5 轮');assert.equal(rounds.value,'5');
  assert.match(h.doc.getElementById('patrolStatus').textContent,/只读/);rounds.value='12';rounds.input?.();assert.equal(h.doc.getElementById('patrolRound').textContent,'尚未开始 · 共 5 轮');
  fail=true;await h.app.refresh();rounds.value='10';rounds.input?.();assert.equal(h.doc.getElementById('patrolRound').textContent,'轮次待刷新');
});


test('replay entry and exit switch unstarted draft rounds immediately without changing backend state', async()=>{
  const config={mode:'cycle',rounds:5,fire_rule:'off',fire_probability:25,rest_seconds:6};
  const current=snapshot({mode:'paused',patrol:patrol({config,round_id:0,phase:'ready',auto_requested:false})});
  const h=setup(async path=>reply(current,path!=='/api/state'));await h.app.refresh();
  const rounds=h.doc.getElementById('patrolRounds'),label=h.doc.getElementById('patrolRound');
  rounds.value='10';rounds.input();assert.equal(label.textContent,'尚未开始 · 共 10 轮');
  assert.equal(h.app.playReplay(),true);assert.equal(label.textContent,'尚未开始 · 共 5 轮');
  await h.tick(1000);assert.equal(label.textContent,'尚未开始 · 共 5 轮');
  h.app.exitReplay();assert.equal(label.textContent,'尚未开始 · 共 10 轮');
  assert.equal(rounds.value,'10');assert.match(h.doc.getElementById('patrolStatus').textContent,/待启动设置/);
  assert.ok(h.calls.every(([path])=>path==='/api/state'));assert.equal(current.patrol.config.rounds,5);
});


test('monochrome status uses draft rounds, invalid input, and single mode without network writes', async () => {
  const h=setup(async path=>reply(snapshot(),path!=='/api/state')); await h.app.refresh();
  const el=id=>h.doc.getElementById(id);
  el('patrolMode').value='cycle'; el('patrolMode').change();
  for (const n of [1,7,20]) { el('patrolRounds').value=String(n); el('patrolRounds').input();
    assert.equal(el('roundNumber').textContent,'00'); assert.equal(el('roundTotal').textContent,String(n).padStart(2,'0'));
    assert.equal(el('roundSegments').children.length,n); assert.ok(el('roundSegments').children.every(c=>c.dataset.phase==='pending'));
    assert.match(el('taskLabel').textContent,/等待开始/);
  }
  for(const n of ['',0,21,'1.5']) {el('patrolRounds').value=String(n);el('patrolRounds').input();assert.equal(el('roundTotal').textContent,'—');assert.equal(el('roundSegments').children.length,0);}
  el('patrolMode').value='single'; el('patrolMode').change(); assert.equal(el('roundTotal').textContent,'01');assert.equal(el('roundSegments').children.length,1);
  assert.deepEqual(h.calls.map(c=>c[0]),['/api/state']);
});

test('monochrome status tracks active, pause, home, finished and reset snapshots', async () => {
  let value=snapshot({mode:'running',target:'D2',target_kind:'device',patrol:patrol({round_id:2})});
  const h=setup(async path=>reply(value,path!=='/api/state')); const el=id=>h.doc.getElementById(id);
  await h.app.refresh(); assert.equal(el('roundNumber').textContent,'02');assert.equal(el('roundTotal').textContent,'03');
  assert.deepEqual(el('roundSegments').children.map(c=>c.dataset.phase),['complete','current','pending']);
  assert.equal(el('taskLabel').textContent,el('target').textContent);assert.match(el('taskLabel').textContent,/D2/);
  value=snapshot({mode:'paused',target:'D3',target_kind:'device',patrol:patrol({round_id:2})}); await h.app.pause();
  assert.equal(el('mode').textContent,'已暂停'); assert.equal(el('roundNumber').textContent,'02'); assert.match(el('taskLabel').textContent,/D3/);
  value=snapshot({mode:'running',target:'START',target_kind:'home',patrol:patrol({round_id:3})});await h.app.refresh();assert.match(el('taskLabel').textContent,/初始位置/);
  value=snapshot({mode:'complete',patrol:patrol({round_id:3,phase:'finished'})});await h.app.refresh();assert.equal(el('roundNumber').textContent,'03');assert.ok(el('roundSegments').children.every(c=>c.dataset.phase==='complete'));assert.match(el('taskLabel').textContent,/全部轮次已完成/);
  value=snapshot({scene_id:2,patrol:patrol({round_id:0,phase:'ready'})});await h.app.reset();assert.equal(el('roundNumber').textContent,'00');assert.equal(el('roundTotal').textContent,'03');assert.ok(el('roundSegments').children.every(c=>c.dataset.phase==='pending'));
});

test('monochrome status clears misleading current progress after a failed read', async () => {
  let bad=false; const h=setup(async path=>{if(bad)throw Error('offline');return reply(snapshot({mode:'running',target:'D2',target_kind:'device',patrol:patrol()}),path!=='/api/state');});
  await h.app.refresh();bad=true;await h.app.refresh();const el=id=>h.doc.getElementById(id);
  assert.equal(el('roundNumber').textContent,'—');assert.equal(el('roundTotal').textContent,'—');assert.equal(el('roundSegments').children.length,0);assert.match(el('taskLabel').textContent,/待刷新|未知/);
});

test('theme repaint uses the same snapshot and does not send control requests', async () => {
  const h=setup(async path=>reply(snapshot({mode:'paused',patrol:patrol()}),path!=='/api/state'));await h.app.refresh();
  const count=h.calls.length;assert.equal(typeof h.keys['aurora-theme-change'],'function');
  for(let n=0;n<25;n++)h.keys['aurora-theme-change']();
  assert.equal(h.calls.length,count);assert.equal(h.timers.size,0);assert.equal(h.doc.getElementById('mode').textContent,'已暂停');
});


test('replay marker remains distinct throughout theme changes without changing replay state', async()=>{
 const motion=require('./app.js').themeMotion; const h=setup(async path=>reply(snapshot({mode:'paused',trail:[[1,1],[2,1]],patrol:patrol()}),path!=='/api/state'));
 await h.app.refresh(); h.app.playReplay();h.app.seekReplay('1');const requests=h.calls.length;const previous=global.window;
 try{for(let i=0;i<=100;i++){const palette=motion.paletteAt(i/100);global.window={AuroraThemePalette:palette};h.keys['aurora-theme-change']();
  const ink=h.ctxCalls.findLast(c=>c[0]==='set'&&c[1]==='strokeStyle')[2],alpha=h.ctxCalls.findLast(c=>c[0]==='set'&&c[1]==='globalAlpha')[2];
  const rgb=h=>h.slice(1).match(/../g).map(v=>parseInt(v,16));const [a,b]=[rgb(ink),rgb(palette.map)];const composite='#'+a.map((v,n)=>Math.round(v*alpha+b[n]*(1-alpha)).toString(16).padStart(2,'0')).join('');
  assert.ok(motion.contrast(composite,palette.map)>=3,'replay marker contrast at '+i/100);assert.equal(h.doc.getElementById('replaySeek').value,'1');
 }assert.equal(h.calls.length,requests);}finally{global.window=previous;h.app.exitReplay();}
});

for (const action of ['pause','reset']) test(`controller ${action} cancels the turn before awaiting its backend response`,async()=>{
  let now=0,id=0;
  const frames=new Map();
  const view={performance:{now:()=>now},matchMedia:()=>({matches:false,addEventListener(){}}),
    requestAnimationFrame(fn){frames.set(++id,fn);return id;},cancelAnimationFrame(id){frames.delete(id);}};
  const finish=deferred();
  const first=snapshot({robot:[1,1],trail:[[1,2],[1,1]]});
  const moved=snapshot({robot:[2,1],trail:[[1,2],[1,1],[2,1]],steps:1});
  const h=setup(async path=>{
    if(path==='/api/'+action)return finish.promise;
    return reply(path==='/api/move'?moved:first,path!=='/api/state');
  },{defaultView:view});
  await h.app.refresh();const moving=h.app.move('right');await flush();
  assert.equal(frames.size,1);const stale=[...frames.values()][0];
  now=55;frames.clear();stale(now);assert.equal(frames.size,1);
  const requests=h.calls.length;
  h.keys['aurora-theme-change']();assert.equal(h.calls.length,requests);
  const promise=h.app[action]();
  assert.equal(frames.size,0,'stop the visual turn immediately, not after the HTTP reply');
  const length=h.ctxCalls.length;stale(220);assert.equal(h.ctxCalls.length,length,'a cancelled frame cannot paint');
  finish.resolve(reply(action==='reset'?snapshot({scene_id:2}):{...moved,mode:'paused'}));
  await promise;await moving;assert.equal(frames.size,0);
  assert.equal(h.calls.filter(([path])=>path==='/api/'+action).length,1);
});

for(const [operation, initialMode] of [['step','idle'],['move','paused'],['move','idle']]) test(`pause response carrying an in-flight ${operation} from ${initialMode} does not restart car rotation`,async()=>{
  let id=0;
  const frames=new Map();
  const view={performance:{now:()=>0},matchMedia:()=>({matches:false,addEventListener(){}}),
    requestAnimationFrame(fn){frames.set(++id,fn);return id;},cancelAnimationFrame(id){frames.delete(id);}};
  const pendingMove=deferred();
  const first=snapshot({mode:initialMode,robot:[1,1],trail:[[1,2],[1,1]]});
  const moved=snapshot({mode:operation==='move'?initialMode:'running',robot:[2,1],trail:[[1,2],[1,1],[2,1]],steps:1});
  const h=setup(async path=>{
    if(path==='/api/'+operation)return pendingMove.promise;
    if(path==='/api/pause')return reply({...moved,mode:operation==='step'?'paused':initialMode});
    return reply({...first,mode:path==='/api/start'?'running':first.mode},path!=='/api/state');
  },{defaultView:view});
  await h.app.refresh();
  let moving;
  if(operation==='step'){await h.app.start();await h.tick();}
  else {moving=h.app.move('right');await flush();}
  assert.equal(h.calls.at(-1)[0],'/api/'+operation);
  const paused=h.app.pause();pendingMove.resolve(reply(moved));
  if(moving)await moving;await paused;await flush();
  assert.equal(frames.size,0,'the authoritative pause reply must not start a fresh animation');
  assert.ok(Math.abs(h.ctxCalls.filter(c=>c[0]==='rotate').at(-1)[1]-Math.PI/2)<1e-8);
  assert.equal(h.timers.size,0);
  assert.equal(h.calls.filter(([path])=>path==='/api/pause').length,1);
});

for(const manualMode of ['idle','paused']) test(`explicit manual driving from ${manualMode} still animates the requested turn`,async()=>{
  let id=0;
  const frames=new Map();
  const view={performance:{now:()=>0},matchMedia:()=>({matches:false,addEventListener(){}}),
    requestAnimationFrame(fn){frames.set(++id,fn);return id;},cancelAnimationFrame(id){frames.delete(id);}};
  const first=snapshot({mode:manualMode,robot:[1,1],trail:[[1,2],[1,1]]});
  const moved=snapshot({mode:manualMode,robot:[2,1],trail:[[1,2],[1,1],[2,1]],steps:1});
  const h=setup(async path=>reply(path==='/api/move'?moved:first,path!=='/api/state'),{defaultView:view});
  await h.app.refresh();const moving=h.app.move('right');await flush();
  assert.equal(frames.size,1);assert.equal(h.ctxCalls.filter(c=>c[0]==='rotate').at(-1)[1],0);
  const finish=[...frames.values()][0];frames.clear();finish(380);await moving;
  assert.equal(frames.size,0);assert.equal(h.ctxCalls.filter(c=>c[0]==='rotate').at(-1)[1],Math.PI/2);
});

test('failed pause recovery also settles an in-flight idle move instead of restarting rotation',async()=>{
  let id=0,reads=0;
  const frames=new Map();
  const view={performance:{now:()=>0},matchMedia:()=>({matches:false,addEventListener(){}}),
    requestAnimationFrame(fn){frames.set(++id,fn);return id;},cancelAnimationFrame(id){frames.delete(id);}};
  const pending=deferred();
  const first=snapshot({robot:[1,1],trail:[[1,2],[1,1]]});
  const moved=snapshot({robot:[2,1],trail:[[1,2],[1,1],[2,1]],steps:1});
  const h=setup(async path=>{
    if(path==='/api/move')return pending.promise;
    if(path==='/api/pause')return {ok:false,status:503,json:async()=>({ok:false,message:'pause failed'})};
    return reply(++reads===1?first:moved,false);
  },{defaultView:view});
  await h.app.refresh();const moving=h.app.move('right');await flush();
  const paused=h.app.pause();pending.resolve(reply(moved));await moving;await paused;await flush();
  assert.equal(frames.size,0,'recovery GET after an explicit pause must also snap the visual state');
  assert.equal(h.ctxCalls.filter(c=>c[0]==='rotate').at(-1)[1],Math.PI/2);
  assert.equal(reads,2);assert.equal(h.timers.size,0);
});


function motionClock() {
  let now=0,id=0;const frames=new Map();
  return {frames,view:{performance:{now:()=>now},matchMedia:()=>({matches:false,addEventListener(){}}),
    requestAnimationFrame(fn){frames.set(++id,fn);return id;},cancelAnimationFrame(id){frames.delete(id);}},
    frame(t){now=t;const callbacks=[...frames.values()];frames.clear();callbacks.forEach(fn=>fn(t));}};
}

test('4x automatic control waits for turn and translation before scheduling another step',async()=>{
  const clock=motionClock();let steps=0;
  const first=snapshot({robot:[1,1],trail:[[1,2],[1,1]],patrol:patrol()});
  const h=setup(async path=>{
    if(path==='/api/step')steps++;
    const value=steps?snapshot({mode:'running',robot:[2,1],trail:[[1,2],[1,1],[2,1]],steps:1,patrol:patrol()}):
      {...first,mode:path==='/api/start'?'running':'idle'};
    return reply(value,path!=='/api/state');
  },{defaultView:clock.view});
  await h.app.refresh();h.app.setSpeed('4');await h.app.start();await h.tick(100);
  assert.equal(steps,1);assert.equal(h.timers.size,0,'do not dispatch a new timer while the previous move is animating');
  clock.frame(220);await flush();assert.equal(h.timers.size,0,'translation still has to finish');
  clock.frame(380);await flush();assert.deepEqual([...h.timers.values()].map(t=>t.ms),[100]);
  await h.app.pause();
});

test('manual input remains serial until the confirmed movement animation finishes',async()=>{
  const clock=motionClock();
  const first=snapshot({robot:[1,1],trail:[[1,2],[1,1]]});
  const moved=snapshot({robot:[2,1],trail:[[1,2],[1,1],[2,1]],steps:1});
  const h=setup(async path=>reply(path==='/api/move'?moved:first,path!=='/api/state'),{defaultView:clock.view});
  await h.app.refresh();let complete=false;
  const move=h.app.move('right').then(()=>{complete=true;});await flush();
  assert.equal(complete,false);assert.equal(await h.app.move('down'),false);
  clock.frame(220);await flush();assert.equal(complete,false);
  clock.frame(380);await move;await flush();assert.equal(complete,true);
});


test('a failed animation frame releases the movement queue and reconciles true state',async()=>{
  const clock=motionClock();let moved=false;
  const first=snapshot({robot:[1,1],trail:[[1,2],[1,1]]});
  const next=snapshot({robot:[2,1],trail:[[1,2],[1,1],[2,1]],steps:1});
  const h=setup(async path=>{if(path==='/api/move')moved=true;return reply(moved?next:first,path!=='/api/state');},{defaultView:clock.view});
  await h.app.refresh();let settled=false;const moving=h.app.move('right').then(value=>{settled=true;return value;});await flush();
  const push=h.ctxCalls.push.bind(h.ctxCalls);let fail=true;
  h.ctxCalls.push=(...calls)=>{if(fail&&calls[0][0]==='clearRect'){fail=false;throw Error('canvas unavailable');}return push(...calls);};
  assert.doesNotThrow(()=>clock.frame(110));await flush();
  assert.equal(settled,true);assert.equal(await moving,false);assert.equal(clock.frames.size,0);
  assert.equal(h.doc.getElementById('manualControls').disabled,false);
  assert.equal(h.calls.filter(([path])=>path==='/api/state').length,2);
  assert.equal(h.calls.filter(([path])=>path==='/api/move').length,1,'never retry the confirmed mutation');
});

test('lost movement response recovery snaps to truth before manual controls are released',async()=>{
  const clock=motionClock();let reads=0;
  const first=snapshot({robot:[1,1],trail:[[1,2],[1,1]]});
  const next=snapshot({robot:[2,1],trail:[[1,2],[1,1],[2,1]],steps:1});
  const h=setup(async path=>{
    if(path==='/api/move')throw Error('response lost');
    return reply(++reads===1?first:next,false);
  },{defaultView:clock.view});
  await h.app.refresh();assert.equal(await h.app.move('right'),false);await flush();
  assert.equal(clock.frames.size,0,'error recovery must not leave an unawaited movement animation');
  assert.deepEqual(h.ctxCalls.filter(c=>c[0]==='translate').at(-1).slice(1),[100,60]);
  assert.equal(h.doc.getElementById('manualControls').disabled,false);
});
