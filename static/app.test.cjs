'use strict';
// Frontend-owned controller regressions. Run: node --test static/app.test.cjs
const { test } = require('node:test');
const assert = require('node:assert/strict');
const { createController } = require('./app.js');
const snapshot = (patch = {}) => ({ scene_id: 1, width: 18, height: 12, robot: [1, 1], mode: 'idle', steps: 0,
  walls: [], obstacles: [], fires: [], path: [], target: null, target_kind: null, devices: [], logs: [], events: [], ...patch });
const reply = (state, post = true) => ({ ok: true, json: async () => post ? { ok: true, state } : state });
const deferred = () => { let resolve, reject; const promise = new Promise((a, b) => { resolve = a; reject = b; }); return { promise, resolve, reject }; };
const flush = async () => { for (let n = 0; n < 20; n++) await Promise.resolve(); };
function setup(fetchApi) {
  const ids = new Map(), keys = {}, timers = new Map(); let seq = 0;
  const ctx = new Proxy({}, { get: (_, key) => key === 'fail' ? undefined : () => {} });
  const element = () => ({ textContent: '', disabled: false, dataset: {}, hidden: false,
    addEventListener(type, fn) { this[type] = fn; }, getContext: () => ctx, append() {}, replaceChildren() {} });
  const dirs = ['up', 'left', 'down', 'right'].map(dir => ({ ...element(), dataset: { dir } }));
  const doc = { getElementById(id) { if (!ids.has(id)) ids.set(id, element()); return ids.get(id); },
    createElement: element, querySelectorAll: () => dirs, addEventListener(type, fn) { keys[type] = fn; } };
  const calls = [];
  const app = createController(doc, (path, options) => { calls.push([path, options]); return fetchApi(path, options); }, {
    setTimer(fn, ms) { const id = ++seq; timers.set(id, { fn, ms }); return id; }, clearTimer(id) { timers.delete(id); }
  });
  const tick = async (ms = 400) => {
    const found = [...timers].find(([, value]) => value.ms === ms);
    assert.ok(found, `expected ${ms}ms timer`); timers.delete(found[0]); found[1].fn(); await flush();
  };
  return { app, doc, dirs, keys, calls, timers, tick };
}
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
test('all mutations share one queue; reset then pause responses cannot overwrite the final state', async () => {
  const reset = deferred();
  const h = setup(async path => path === '/api/state' ? reply(snapshot(), false) : path === '/api/reset' ? reset.promise :
    reply(snapshot({ scene_id: 2, mode: 'paused', steps: 3 })));
  await h.app.refresh(); await flush();
  const r = h.app.reset(); await flush(); const p = h.app.pause(); await flush();
  assert.equal(h.calls.at(-1)[0], '/api/reset');
  reset.resolve(reply(snapshot({ scene_id: 2 }))); await Promise.all([r, p]); await flush();
  assert.deepEqual(h.calls.map(([path]) => path), ['/api/state', '/api/reset', '/api/pause']);
  assert.equal(h.doc.getElementById('steps').textContent, '3');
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
