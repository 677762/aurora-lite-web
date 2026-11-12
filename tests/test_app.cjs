'use strict';
const { test } = require('node:test');
const assert = require('node:assert/strict');
const { validateState, drawMap, createViewer } = require('../static/app.js');

function state() {
  return { control: {instance_id:'server-one', revision:0, owner_id:null}, patrol: {config:{mode:'single',rounds:1,fire_rule:'first_start',fire_probability:25,rest_seconds:10}, round_id:0,phase:'ready',depart_at:null,auto_requested:false,history:[],deferred_fire_ids:[]}, navigation: {waiting:false,trapped:false,blocked:[]}, scene_id: 1, width: 18, height: 12, robot: [1, 1], mode: 'idle', steps: 0,
    walls: [[8, 2]], obstacles: [], fires: [], path: [], target: null, target_kind: null,
    devices: [{ id: 'D1', name: '设备1', x: 3, y: 2, fault: false, checked: false }], logs: [], events: [], incidents: [], trail: [[1,1]], trail_truncated: false,
    metrics: { steps: 0, devices_checked: 0, devices_total: 1, completion_pct: 0,
      fires_active: 0, fire_photos_requested: 0, replans: 0 } };
}
function context() {
  const calls = [];
  return new Proxy({ calls }, { get(target, key) {
    if (!(key in target)) target[key] = (...args) => calls.push([key, ...args]);
    return target[key];
  } });
}
function documentMock(noCanvas = false) {
  const ids = new Map();
  function element(tag) {
    const ctx = context();
    return { tag, textContent: '', hidden: false, disabled: false, children: [],
      getContext: () => noCanvas ? null : ctx, ctx,
      addEventListener(event, fn) { this[event] = fn; },
      append(...children) { this.children.push(...children); },
      replaceChildren(...children) { this.children = children; } };
  }
  return { createElement: element, getElementById(id) {
    if (!ids.has(id)) ids.set(id, element(id === 'map' ? 'canvas' : 'div'));
    return ids.get(id);
  } };
}
const response = value => ({ ok: true, json: async () => value });

test('validates contract snapshots, tolerates future fields and rejects malformed coordinates/counts', () => {
  assert.equal(validateState(state()).width, 18);
  assert.equal(validateState({ ...state(), future_field: {} }).width, 18);
  for (const patch of [null, { width: 19 }, { robot: [18, 1] }, { robot: [1.5, 1] },
    { steps: -1 }, { steps: '1' }, { mode: '__proto__' }, { walls: [[0, 12]] },
    { devices: [{}] }, { fires: [{ id: 'F1', x: 1, y: 1, observed: 'yes' }] },
    { target: 'D1', target_kind: null }, { path: [[1, 1], [-1, 0]] }]) {
    assert.throws(() => validateState(patch === null ? null : { ...state(), ...patch }));
  }
});
test('draws server coordinates and path without changing the input', () => {
  const value = state(); value.robot = [3, 2]; value.path = [[3, 2], [4, 2]];
  value.obstacles = [[7, 7]]; value.fires = [{ id: 'F1', x: 6, y: 6, observed: false }];
  const before = JSON.stringify(value), ctx = context(); drawMap(ctx, value);
  assert.equal(JSON.stringify(value), before);
  assert.ok(ctx.calls.some(call => JSON.stringify(call) === JSON.stringify(['fillRect', 322, 82, 36, 36])));
  assert.ok(ctx.calls.some(call => call[0] === 'translate' && call[1] === 140 && call[2] === 100));
  assert.ok(ctx.calls.some(call => call[0] === 'lineTo' && call[1] === 180 && call[2] === 100));
  assert.ok(ctx.calls.some(call => call[0] === 'fillText' && call[1] === 'D1 ·' && call[3] === 73));
  assert.equal(ctx.calls.at(-1)[0], 'restore');
});
test('reads only GET state and renders safe text, real counts and fire visibility', async () => {
  const doc = documentMock(), value = state(), requests = [];
  value.devices[0].name = '<img src=x onerror=alert(1)>'; value.devices[0].checked = true;
  value.fires = [{ id: 'F1', x: 6, y: 6, observed: true }]; value.steps = 7;
  value.metrics = { steps: 7, devices_checked: 1, devices_total: 1, completion_pct: 100, fires_active: 1, fire_photos_requested: 1, replans: 0 };
  const viewer = createViewer(doc, async (...args) => { requests.push(args); return response(value); });
  assert.equal(await viewer.refresh(), true);
  assert.equal(requests.length, 1); assert.equal(requests[0][0], '/api/state');
  assert.equal(requests[0][1].method, undefined); assert.equal(requests[0][1].cache, 'no-store');
  assert.equal(doc.getElementById('steps').textContent, '7');
  assert.equal(doc.getElementById('checked').textContent, '1 / 1');
  assert.equal(doc.getElementById('fireCount').textContent, '1');
  const title = doc.getElementById('devices').children[0].children[0];
  assert.match(title.textContent, /<img/); assert.equal(title.innerHTML, undefined);
});
test('concurrent refresh requests share a single request', async () => {
  const doc = documentMock(); let finish, count = 0;
  const viewer = createViewer(doc, () => { count++; return new Promise(resolve => { finish = resolve; }); });
  const one = viewer.refresh(), two = viewer.refresh(); assert.equal(one, two); assert.equal(count, 1);
  assert.equal(doc.getElementById('refreshState').disabled, true);
  finish(response(state())); await one;
  assert.equal(doc.getElementById('refreshState').disabled, false);
});
test('initial failure creates no fake map; retry recovers', async () => {
  const doc = documentMock(); let fail = true;
  const viewer = createViewer(doc, async () => { if (fail) throw new TypeError('offline'); return response(state()); });
  assert.equal(await viewer.refresh(), false);
  assert.equal(doc.getElementById('map').ctx.calls.length, 0);
  assert.match(doc.getElementById('notice').textContent, /尚无可用地图/);
  fail = false; assert.equal(await viewer.refresh(), true);
  assert.match(doc.getElementById('notice').textContent, /读取成功/);
});
test('HTTP, JSON and schema failures retain last good display with a stale warning', async () => {
  for (const bad of [{ ok: false, status: 500 }, { ok: true, json: async () => { throw new SyntaxError(); } }, response({})]) {
    const doc = documentMock(); let current = response(state());
    const viewer = createViewer(doc, async () => current); await viewer.refresh();
    const draws = doc.getElementById('map').ctx.calls.length;
    current = bad; assert.equal(await viewer.refresh(), false);
    assert.equal(doc.getElementById('map').ctx.calls.length, draws);
    assert.equal(doc.getElementById('steps').textContent, '0');
    assert.match(doc.getElementById('notice').textContent, /可能已过期/);
  }
});
test('timeout covers slow JSON, aborts request and ignores its late response', async () => {
  const doc = documentMock(); let finish, signal, first = true;
  const viewer = createViewer(doc, async (_, options) => {
    signal = options.signal;
    if (!first) return response({ ...state(), steps: 9, metrics: { ...state().metrics, steps: 9 } });
    return { ok: true, json: () => new Promise(resolve => { finish = resolve; }) };
  }, { timeoutMs: 10 });
  assert.equal(await viewer.refresh(), false); assert.equal(signal.aborted, true);
  assert.match(doc.getElementById('notice').textContent, /超时/);
  first = false; assert.equal(await viewer.refresh(), true);
  finish(state()); await new Promise(resolve => setImmediate(resolve));
  assert.equal(doc.getElementById('steps').textContent, '9');
});
test('missing canvas support fails visibly without making a request', async () => {
  const doc = documentMock(true);
  const viewer = createViewer(doc, async () => { throw new Error('must not fetch'); });
  assert.equal(await viewer.refresh(), false);
  assert.match(doc.getElementById('notice').textContent, /不支持 Canvas/);
  assert.equal(doc.getElementById('refreshState').disabled, true);
});


test('missing or malformed control metadata cannot enable a writer', () => {
  for (const control of [undefined, null, {}, {instance_id:'x',revision:-1,owner_id:null},
    {instance_id:'x',revision:0,owner_id:{}}, {instance_id:'',revision:0,owner_id:null}]) {
    assert.throws(() => validateState({...state(),control}));
  }
});
