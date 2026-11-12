'use strict';
const test = require('node:test');
const assert = require('node:assert/strict');
const { drawMap, themeMotion, mapCell } = require('./app.js');

function snapshot(patch = {}) {
  return {
    control: { instance_id: 'vehicle-test', revision: 0, owner_id: null },
    patrol: { config: { mode: 'single', rounds: 1, fire_rule: 'off', fire_probability: 25, rest_seconds: 10 },
      round_id: 0, phase: 'ready', depart_at: null, auto_requested: false, history: [], deferred_fire_ids: [] },
    navigation: { waiting: false, trapped: false, blocked: [] },
    scene_id: 1, width: 18, height: 12, robot: [3, 2], mode: 'idle', steps: 0,
    walls: [], obstacles: [], fires: [], path: [], target: null, target_kind: null,
    devices: [], logs: [], events: [], incidents: [], trail: [[3, 2]], trail_truncated: false,
    metrics: { steps: 0, devices_checked: 0, devices_total: 0, completion_pct: 100,
      fires_active: 0, fire_photos_requested: 0, replans: 0 }, ...patch
  };
}

// Canvas is the external drawing boundary. Record the real renderer's paths,
// styles and transforms, without substituting any Aurora rendering function.
function context() {
  const calls = [], paints = [], stack = [];
  let style = {}, transform = [1, 0, 0, 1, 0, 0], path = [];
  function multiply([a,b,c,d,e,f]) {
    const [A,B,C,D,E,F] = transform;
    transform = [A*a+C*b,B*a+D*b,A*c+C*d,B*c+D*d,A*e+C*f+E,B*e+D*f+F];
  }
  const methods = {
    save() { stack.push({ style: { ...style }, transform: [...transform] }); },
    restore() { ({ style, transform } = stack.pop()); },
    translate(x,y) { multiply([1,0,0,1,x,y]); },
    rotate(a) { multiply([Math.cos(a),Math.sin(a),-Math.sin(a),Math.cos(a),0,0]); },
    scale(x,y) { multiply([x,0,0,y,0,0]); },
    beginPath() { path = []; },
    fill() { paints.push({ kind:'fill', path:[...path], style:{...style}, transform:[...transform] }); },
    stroke() { paints.push({ kind:'stroke', path:[...path], style:{...style}, transform:[...transform] }); }
  };
  const ctx = new Proxy({ calls, paints }, {
    get(target,key) {
      if (key in target) return target[key];
      return (...args) => {
        calls.push([key,...args]);
        if (methods[key]) methods[key](...args);
        else if (['roundRect','rect','arc','moveTo','lineTo','quadraticCurveTo','closePath'].includes(key)) path.push([key,...args]);
      };
    },
    set(_,key,value) { style[key]=value; return true; }
  });
  return ctx;
}
function render(value = snapshot(), progress = 0) {
  const previous = global.window;
  global.window = { AuroraThemePalette: themeMotion.paletteAt(progress) };
  try { const ctx=context(); drawMap(ctx,value); return ctx; }
  finally { if (previous === undefined) delete global.window; else global.window=previous; }
}
function roundedFills(ctx) { return ctx.paints.filter(p=>p.kind==='fill' && p.path.some(c=>c[0]==='roundRect')); }
function bodyOf(ctx) { return roundedFills(ctx).find(p=>p.path.some(c=>c[0]==='roundRect' && c[3]>15 && c[4]>30)); }
function worldPoint(paint,x,y) { const [a,b,c,d,e,f]=paint.transform; return [a*x+c*y+e,b*x+d*y+f]; }
function near(actual,expected) { assert.ok(Math.abs(actual-expected)<1e-8,`${actual} != ${expected}`); }

// Removing the migrated geometry must fail: a circle marked R is not a car.
test('map draws the preview car with four wheels, a window and a lidar sensor',()=>{
  const ctx=render(), fills=roundedFills(ctx), body=bodyOf(ctx);
  assert.ok(body,'the vehicle needs an actual car body rather than the old R circle');
  const wheels=fills.filter(p=>p.path.some(c=>c[0]==='roundRect' && c[3] < c[4] && c[3] <= 6));
  assert.equal(wheels.length,4,'all four distinct wheel shapes must be painted');
  assert.equal(new Set(wheels.map(p=>JSON.stringify(p.path))).size,4);
  assert.ok(fills.some(p=>p!==body && p.path.some(c=>c[0]==='roundRect' && c[3]>c[4])),'paint the windshield');
  const sensors=ctx.paints.filter(p=>p.kind==='fill' && p.path.some(c=>c[0]==='arc'));
  assert.ok(sensors.some(p=>p.path.some(c=>c[0]==='arc' && c[3]>=3 && c[3]<=4)),'paint the lidar housing');
  assert.ok(sensors.some(p=>p.path.some(c=>c[0]==='arc' && c[3]>0 && c[3]<2)),'paint the lidar core');
  assert.equal(ctx.calls.at(-1)[0],'restore');
});

for (const [name,previous,front] of [
  ['north',[3,3],[140,82]], ['east',[2,2],[158,100]],
  ['south',[3,1],[140,118]], ['west',[4,2],[122,100]]
]) test(`car faces ${name} after a real ${name} movement`,()=>{
  const body=bodyOf(render(snapshot({trail:[previous,[3,2]],path:[[3,2],[3,3]]})));
  assert.ok(body,'car must be rendered');
  const [x,y]=worldPoint(body,0,-18); near(x,front[0]); near(y,front[1]);
  assert.deepEqual(worldPoint(body,0,0),[140,100],'anchor remains the authoritative server cell');
});

test('planned path is not treated as a movement or authoritative heading',()=>{
  for (const trail of [[[3,2]],[[1,1],[2,1]],[[1,1],[3,2]]]) {
    const body=bodyOf(render(snapshot({trail,path:[[3,2],[4,2]]})));
    assert.ok(body);
    const [x,y]=worldPoint(body,0,-18); near(x,140); near(y,82);
  }
});

test('paused duplicate trail points retain the most recent actual direction',()=>{
  const body=bodyOf(render(snapshot({mode:'paused',trail:[[2,2],[3,2],[3,2]],path:[]})));
  assert.ok(body); const [x,y]=worldPoint(body,0,-18); near(x,158); near(y,100);
});

test('co-located device ID remains unobscured and all four car orientations stay inside its cell',()=>{
  const device={id:'D1',name:'Device 1',x:3,y:2,fault:false,checked:false};
  for (const previous of [[3,3],[2,2],[3,1],[4,2]]) {
    const ctx=render(snapshot({devices:[device],trail:[previous,[3,2]]}));
    assert.ok(bodyOf(ctx));
    assert.ok(ctx.calls.some(c=>c[0]==='fillText' && c[1]==='D1' && c[2]===140 && c[3]===89));
    for (const paint of roundedFills(ctx)) for (const cmd of paint.path.filter(c=>c[0]==='roundRect')) {
      const [,x,y,w,h]=cmd;
      for (const corner of [[x,y],[x+w,y],[x,y+h],[x+w,y+h]]) {
        const [px,py]=worldPoint(paint,...corner);
        assert.ok(px>120 && px<160 && py>=95 && py<120,'car geometry stays below the ID and within the device cell');
      }
    }
  }
});

test('vehicle silhouette and details remain distinguishable throughout the theme transition',()=>{
  for(let step=0;step<=100;step++) {
    const p=step/100, colors=themeMotion.paletteAt(p), ctx=render(snapshot(),p), body=bodyOf(ctx);
    assert.ok(body);
    assert.ok(themeMotion.contrast(body.style.fillStyle,colors.map)>=3,`body/map at ${p}`);
    const windshield=roundedFills(ctx).find(p=>p.path.some(c=>c[0]==='roundRect' && c[3]>c[4]));
    assert.ok(windshield);
    assert.ok(themeMotion.contrast(windshield.style.fillStyle,body.style.fillStyle)>=3,`window/body at ${p}`);
    for(const sensor of ctx.paints.filter(p=>p.kind==='fill' && p.path.some(c=>c[0]==='arc' && c[3]<2))) {
      assert.ok(themeMotion.contrast(sensor.style.fillStyle,body.style.fillStyle)>=3,`sensor/body at ${p}`);
    }
  }
});

test('drawing at every map corner preserves snapshots and existing hit testing',()=>{
  for(const robot of [[0,0],[17,0],[0,11],[17,11]]) {
    const value=snapshot({robot,trail:[robot]}), before=JSON.stringify(value), ctx=render(value);
    assert.ok(bodyOf(ctx)); assert.equal(JSON.stringify(value),before);
    for(const paint of roundedFills(ctx)) for(const cmd of paint.path.filter(c=>c[0]==='roundRect')) {
      const [,x,y,w,h]=cmd;
      for(const corner of [[x,y],[x+w,y],[x,y+h],[x+w,y+h]]) {
        const [px,py]=worldPoint(paint,...corner);
        assert.ok(px>=0 && px<=720 && py>=0 && py<=480,'vehicle stays inside the canvas');
      }
    }
    assert.deepEqual(mapCell(robot[0]*40+20,robot[1]*40+20,{left:0,top:0,width:720,height:480}),{x:robot[0],y:robot[1]});
  }
});

function viewerHarness({reduced=false,hidden=false,raf=true}={}) {
  let now=0, sequence=0;
  const frames=new Map(), events={}, mediaEvents={}, ids=new Map(), ctx=context();
  const media={matches:reduced,addEventListener(type,fn){mediaEvents[type]=fn;}};
  const view={performance:{now:()=>now},matchMedia:()=>media};
  if(raf) {
    view.requestAnimationFrame=fn=>{const id=++sequence;frames.set(id,fn);return id;};
    view.cancelAnimationFrame=id=>frames.delete(id);
  }
  const element=()=>({children:[],dataset:{},getContext:()=>ctx,append(...items){this.children.push(...items);},
    replaceChildren(...items){this.children=items;},addEventListener(){}});
  const doc={defaultView:view,hidden,createElement:element,
    addEventListener(type,fn){events[type]=fn;},getElementById(id){if(!ids.has(id))ids.set(id,element());return ids.get(id);}};
  let requests=0;
  const viewer=require('./app.js').createViewer(doc,()=>{requests++;throw Error('animation must never fetch');});
  return {viewer,ctx,frames,doc,events,media,mediaEvents,get requests(){return requests;},
    time(t){now=t;},frame(t){now=t;const callbacks=[...frames.values()];frames.clear();callbacks.forEach(fn=>fn(t));},
    angle(){return ctx.calls.filter(c=>c[0]==='rotate').at(-1)?.[1];}};
}
const north=snapshot({trail:[[3,3],[3,2]]});
const east=snapshot({robot:[4,2],trail:[[3,3],[3,2],[4,2]],steps:1,
  metrics:{...north.metrics,steps:1}});
const south=snapshot({robot:[4,3],trail:[[3,3],[3,2],[4,2],[4,3]],steps:2,
  metrics:{...north.metrics,steps:2}});

test('drawMap can render an explicit visual angle while snapshots keep the real orientation',()=>{
  const ctx=context();drawMap(ctx,north,Math.PI/4);
  near(ctx.calls.filter(c=>c[0]==='rotate').at(-1)[1],Math.PI/4);
  const evidence=context();drawMap(evidence,north);
  near(evidence.calls.filter(c=>c[0]==='rotate').at(-1)[1],0);
});

test('viewer eases a real turn through an intermediate angle without moving World or fetching',()=>{
  const h=viewerHarness(), before=JSON.stringify(east);
  h.viewer.render(north);h.viewer.render(east);
  near(h.angle(),0);assert.equal(h.frames.size,1);
  h.frame(110);near(h.angle(),Math.PI/4);
  h.frame(220);near(h.angle(),Math.PI/2);assert.equal(h.frames.size,0);
  assert.equal(JSON.stringify(east),before);assert.equal(h.requests,0);
});

test('turn takes the shortest route across the negative/positive pi boundary',()=>{
  const h=viewerHarness();
  h.viewer.render(snapshot({trail:[[4,2],[3,2]]}));
  h.viewer.render(snapshot({robot:[3,3],trail:[[4,2],[3,2],[3,3]],steps:1,metrics:{...north.metrics,steps:1}}));
  h.frame(110);near(h.angle(),-3*Math.PI/4);
  h.frame(220);near(Math.cos(h.angle()),-1);near(Math.sin(h.angle()),0);
});

test('rapid updates continue from the currently displayed angle instead of queuing stale turns',()=>{
  const h=viewerHarness();h.viewer.render(north);h.viewer.render(east);h.frame(110);
  h.viewer.render(south);near(h.angle(),Math.PI/4);assert.equal(h.frames.size,1);
  h.frame(220);near(h.angle(),5*Math.PI/8);
  h.frame(330);near(h.angle(),Math.PI);assert.equal(h.frames.size,0);
});

test('same-state refresh and theme repaint do not restart or snap an active turn',()=>{
  const h=viewerHarness();h.viewer.render(north);h.viewer.render(east);h.frame(110);
  h.viewer.render(east);near(h.angle(),Math.PI/4);
  assert.equal(typeof h.viewer.repaint,'function');h.viewer.repaint();near(h.angle(),Math.PI/4);
  h.frame(220);near(h.angle(),Math.PI/2);assert.equal(h.frames.size,0);
});

test('reset and server-instance changes cancel animation and reject stale frames',()=>{
  for(const patch of [{scene_id:2},{control:{...north.control,instance_id:'new-server'}}]) {
    const h=viewerHarness();h.viewer.render(north);h.viewer.render(east);
    const stale=[...h.frames.values()][0];assert.equal(typeof stale,'function');
    h.viewer.render(snapshot({...patch,robot:[1,1],trail:[[1,1]]}));
    near(h.angle(),0);assert.equal(h.frames.size,0);
    const count=h.ctx.calls.length;stale(220);assert.equal(h.ctx.calls.length,count);
  }
});

test('explicit stop and paused state settle the last real heading with no leftover frame',()=>{
  const h=viewerHarness();h.viewer.render(north);h.viewer.render(east);h.frame(55);
  assert.equal(typeof h.viewer.stopMotion,'function');h.viewer.stopMotion();near(h.angle(),Math.PI/2);assert.equal(h.frames.size,0);
  h.viewer.render({...east,mode:'paused'});assert.equal(h.frames.size,0);
});

test('hidden page settles immediately and never accumulates delayed turns',()=>{
  const h=viewerHarness();h.viewer.render(north);h.viewer.render(east);h.frame(55);
  assert.equal(typeof h.events.visibilitychange,'function');h.doc.hidden=true;h.events.visibilitychange();
  near(h.angle(),Math.PI/2);assert.equal(h.frames.size,0);
  h.viewer.render(south);near(h.angle(),Math.PI);assert.equal(h.frames.size,0);
  h.doc.hidden=false;h.events.visibilitychange();assert.equal(h.frames.size,0);
});

test('reduced motion applies initially and changes cancel a current turn',()=>{
  const reduced=viewerHarness({reduced:true});reduced.viewer.render(north);reduced.viewer.render(east);
  near(reduced.angle(),Math.PI/2);assert.equal(reduced.frames.size,0);
  const h=viewerHarness();h.viewer.render(north);h.viewer.render(east);h.frame(55);
  assert.equal(typeof h.mediaEvents.change,'function');h.media.matches=true;h.mediaEvents.change({matches:true});
  near(h.angle(),Math.PI/2);assert.equal(h.frames.size,0);
});

test('replay overlay cancels turning and remains present after cosmetic repaint',()=>{
  const h=viewerHarness();h.viewer.render(north);h.viewer.render(east);
  const stale=[...h.frames.values()][0];assert.equal(typeof stale,'function');
  h.viewer.replayOverlay(east,[1,1]);near(h.angle(),Math.PI/2);assert.equal(h.frames.size,0);
  const count=h.ctx.calls.length;stale(220);assert.equal(h.ctx.calls.length,count);
  h.viewer.repaint();assert.ok(h.ctx.calls.slice(count).some(c=>c[0]==='strokeRect' && c[1]===45 && c[2]===45));
});

test('viewer without RAF renders the final car directly',()=>{
  const h=viewerHarness({raf:false});h.viewer.render(north);h.viewer.render(east);
  near(h.angle(),Math.PI/2);assert.equal(h.frames.size,0);
});

test('turning geometry remains inside a corner cell and below co-located device labels',()=>{
  for(const onDevice of [false,true]) for(let degrees=0;degrees<360;degrees+=15) {
    const state=snapshot({robot:[0,0],trail:[[0,0]],devices:onDevice?[{id:'D1',name:'Device',x:0,y:0,fault:false,checked:false}]:[]});
    const ctx=context();drawMap(ctx,state,degrees*Math.PI/180);
    for(const paint of roundedFills(ctx)) for(const cmd of paint.path.filter(c=>c[0]==='roundRect')) {
      const [,x,y,w,h]=cmd;
      for(const corner of [[x,y],[x+w,y],[x,y+h],[x+w,y+h]]) {
        const [px,py]=worldPoint(paint,...corner);
        assert.ok(px>=.5 && px<=39.5 && py>=(onDevice?15:.5) && py<=39.5,`bounds at ${degrees} degrees, device=${onDevice}`);
      }
    }
  }
});

test('paused response with an in-flight movement never opens a new viewer turn',()=>{
  for(const mode of ['running','paused']) {
    const h=viewerHarness();h.viewer.render({...north,mode});h.viewer.stopMotion();
    h.viewer.render({...east,mode:'paused'});
    near(h.angle(),Math.PI/2);assert.equal(h.frames.size,0);
  }
});

test('an explicitly requested manual move can animate while the backend remains paused',()=>{
  const h=viewerHarness();h.viewer.render({...north,mode:'paused'});
  h.viewer.render({...east,mode:'paused'},{manualMove:true});
  near(h.angle(),0);assert.equal(h.frames.size,1);
  h.frame(110);near(h.angle(),Math.PI/4);
  h.frame(220);near(h.angle(),Math.PI/2);
});

test('explicit snap overrides a moved idle snapshot without changing the authoritative mode',()=>{
  const h=viewerHarness();h.viewer.render(north);
  h.viewer.render(east,{snapMotion:true});
  near(h.angle(),Math.PI/2);assert.equal(h.frames.size,0);assert.equal(east.mode,'idle');
});
