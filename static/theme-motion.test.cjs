'use strict';
const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const vm = require('node:vm');
const { performance } = require('node:perf_hooks');
const motion = require('./app.js').themeMotion || {};
let passed = 0, failed = 0;
function test(name, run) {
  try { run(); passed++; console.log('PASS ' + name); }
  catch (error) { failed++; console.error('FAIL ' + name + '\n  ' + error.message); }
}
function use(name) { assert.equal(typeof motion[name], 'function', name + ' must be implemented'); return motion[name]; }
// Independent WCAG calculation: a broken production contrast helper must not hide unreadable ink.
function luminance(hex) {
  const c = hex.slice(1).match(/../g).map(x => parseInt(x, 16) / 255)
    .map(x => x <= .04045 ? x / 12.92 : ((x + .055) / 1.055) ** 2.4);
  return c[0] * .2126 + c[1] * .7152 + c[2] * .0722;
}
function ratio(a, b) { const x = luminance(a), y = luminance(b); return (Math.max(x, y) + .05) / (Math.min(x, y) + .05); }
function simulate(hz, initial = { position: 0, velocity: 0 }, duration = 1.2) {
  const step = use('springStep');
  let state = initial, peak = -Infinity, firstPeakTime = 0, crossedBack = false;
  for (let i = 1; i <= Math.round(hz * duration); i++) {
    state = step(state, 78, 1 / hz);
    if (state.position > peak) { peak = state.position; firstPeakTime = i / hz; }
    if (peak > 78 && state.position < 78) crossedBack = true;
  }
  return { ...state, peak, firstPeakTime, crossedBack };
}

test('spring visibly overshoots once, returns, and settles without easing away the bounce', () => {
  const result = simulate(120);
  assert.ok(result.peak > 84 && result.peak < 99, 'natural first overshoot is visible but controlled: ' + result.peak);
  assert.ok(result.firstPeakTime > .10 && result.firstPeakTime < .35, 'first impact is prompt');
  assert.ok(result.crossedBack, 'spring must return across the endpoint');
  assert.ok(Math.abs(result.position - 78) < .02, 'position settles');
  assert.ok(Math.abs(result.velocity) < .15, 'velocity settles');
});
test('spring agrees at common 30, 60, and 120 Hz sample times', () => {
  const step = use('springStep');
  const states = [30, 60, 120].map(hz => {
    let state = { position: 12, velocity: -240 };
    for (let i = 0; i < hz / 2; i++) state = step(state, 78, 1 / hz);
    return state;
  });
  for (const state of states.slice(1)) {
    assert.ok(Math.abs(state.position - states[0].position) < 1e-9, 'frame-rate-independent position');
    assert.ok(Math.abs(state.velocity - states[0].velocity) < 1e-8, 'frame-rate-independent velocity');
  }
});
test('spring consumes long frame gaps and remains finite for extreme release input', () => {
  const step = use('springStep');
  for (const initial of [{ position: -500, velocity: 100000 }, { position: 500, velocity: -100000 }, { position: NaN, velocity: Infinity }]) {
    let state = initial;
    for (const dt of [0, -.1, 1 / 120, .7, 9, Infinity]) {
      state = step(state, 78, dt);
      assert.ok(Number.isFinite(state.position) && Number.isFinite(state.velocity), 'finite state after ' + dt);
    }
    assert.ok(Math.abs(state.position - 78) < .001 && Math.abs(state.velocity) < .001, 'long gap settles rather than replaying frames');
  }
  assert.deepEqual(step({ position: 78, velocity: 0 }, 78, 1 / 60), { position: 78, velocity: 0 });
});
test('changing spring targets mid-flight does not reset position or add energy', () => {
  const step = use('springStep');
  const initial = step({ position: 0, velocity: 0 }, 78, .08);
  assert.deepEqual(step(initial, 0, 0), initial, 'zero time keeps the current state');
  let state = initial;
  for (let i = 0; i < 240; i++) state = step(state, 0, 1 / 120);
  assert.ok(Math.abs(state.position) < .001 && Math.abs(state.velocity) < .001, 'retargeting settles');
});
test('release chooses midpoint for slow drag but supports a deliberate bounded flick', () => {
  const select = use('selectTarget');
  for (const travel of [60, 62, 78]) {
    assert.equal(select(travel / 2 - 1, 0, travel), 0);
    assert.equal(select(travel / 2, 0, travel), travel);
    assert.equal(select(travel * .36, 500, travel), travel);
    assert.equal(select(travel * .64, -500, travel), 0);
    assert.equal(select(1, 100000, travel), 0, 'enormous velocity cannot throw from the extreme opposite end');
    assert.equal(select(travel - 1, -100000, travel), travel);
  }
  assert.equal(select(NaN, Infinity, 0), 0);
});
test('rubber offset is direct within the rail, smooth at its ends, and bounded outside', () => {
  const rubber = use('rubberOffset');
  for (const travel of [60, 78]) {
    for (const x of [0, 1, 20, travel / 2, travel]) assert.equal(rubber(x, travel), x);
    let last = -Infinity;
    for (let x = -500; x <= travel + 500; x += .5) {
      const display = rubber(x, travel);
      assert.ok(display >= -5 && display <= travel + 5);
      assert.ok(display >= last, 'resistance must not reverse pointer direction'); last = display;
    }
    assert.ok(Math.abs(rubber(-.001, travel) + .001) < .000001, 'no edge discontinuity');
    assert.ok(rubber(-2, travel) < -.5 && rubber(-100, travel) > -5.001);
  }
  assert.equal(rubber(100, 0), 0);
});
test('inverse rubber rebases display coordinates without a second-resistance jump', () => {
  const inverse = use('inverseRubberOffset'), rubber = use('rubberOffset');
  for (const travel of [60, 78]) {
    for (const display of [-4.99, -4, -2, -.001, 0, 1, travel / 2, travel, travel + .001, travel + 2, travel + 4, travel + 4.99]) {
      const raw = inverse(display, travel);
      assert.ok(Math.abs(rubber(raw, travel) - display) < 1e-9, 'preserve caught display ' + display);
      if (display >= 0 && display <= travel) assert.equal(raw, display, 'rail coordinates remain direct');
    }
    for (const raw of [-20, -8, -2, 0, travel / 2, travel, travel + 2, travel + 8, travel + 20])
      assert.ok(Math.abs(inverse(rubber(raw, travel), travel) - raw) < 1e-9, 'round trip raw position ' + raw);
  }
});
test('inverse rubber bounds exact asymptotes and extreme input to safe finite model positions', () => {
  const inverse = use('inverseRubberOffset'), rubber = use('rubberOffset');
  for (const travel of [60, 78]) {
    for (const display of [-5, travel + 5]) {
      const raw = inverse(display, travel);
      assert.ok(Number.isFinite(raw) && raw >= -25 && raw <= travel + 25, 'finite bounded asymptote');
      assert.ok(Math.abs(rubber(raw, travel) - display) <= .001, 'exact limit is preserved to subpixel tolerance');
    }
    for (const display of [-Number.MAX_VALUE, Number.MAX_VALUE, -Infinity, Infinity, NaN]) {
      const raw = inverse(display, travel);
      assert.ok(Number.isFinite(raw) && raw >= -25 && raw <= travel + 25, 'safe extreme ' + display);
    }
  }
  for (const travel of [0, -1, NaN, Infinity]) assert.equal(inverse(100, travel), 0);
});
test('shape responds to motion and impact but rests exactly and never becomes a giant wobble', () => {
  const shape = use('shapeAt');
  for (const travel of [60, 78]) {
    assert.deepEqual(shape(0, 0, travel, false), { x: 1, y: 1 });
    assert.deepEqual(shape(travel, 0, travel, false), { x: 1, y: 1 });
    const moving = shape(travel / 2, 600, travel, false);
    assert.ok(moving.x > 1 && moving.y < 1, 'movement stretches along the rail');
    const impact = shape(travel + 4, 0, travel, false);
    assert.ok(impact.x < 1 && impact.y > 1, 'impact squeezes against the stop');
    assert.notDeepEqual(shape(travel / 2, 0, travel, true), { x: 1, y: 1 }, 'grab is tactile');
    for (const x of [-100000, -5, 0, travel / 2, travel, travel + 5, 100000])
      for (const velocity of [-100000, -600, 0, 600, 100000, Infinity])
        for (const grabbed of [false, true]) {
          const scale = shape(x, velocity, travel, grabbed);
          for (const value of [scale.x, scale.y]) assert.ok(Number.isFinite(value) && value >= .88 && value <= 1.12);
        }
  }
});
const endpoint = {
  dark: { bg: '#111519', panel: '#1c2228', soft: '#242c33', button: '#252e36', map: '#151b20', grid: '#303b44', wall: '#3e4a55', 'wall-edge': '#566571', marker: '#202a33', window: '#465665', tag: '#28343e', 'switch-track': '#10161c', 'switch-edge': '#394651', 'switch-glow': '#a9c6e5', border: '#38434d', 'alert-fill': '#883c32', 'alert-edge': '#d68d7d' },
  light: { bg: '#d6dcdf', panel: '#e9edef', soft: '#dfe5e8', button: '#e2e7ea', map: '#dce3e7', grid: '#c1cbd2', wall: '#a3b0ba', 'wall-edge': '#8496a4', marker: '#e5ebee', window: '#aebfc9', tag: '#d2dce2', 'switch-track': '#bfc9d0', 'switch-edge': '#9cabb6', 'switch-glow': '#b69b60', border: '#b6c1c8', 'alert-fill': '#a24b3c', 'alert-edge': '#74392f' }
};
test('palette keeps endpoint surface colors and emits only CSS-name/hex pairs', () => {
  const palette = use('paletteAt');
  for (const [progress, name] of [[0, 'dark'], [1, 'light']]) {
    const p = palette(progress);
    for (const [key, color] of Object.entries(endpoint[name])) assert.equal(p[key], color, name + '/' + key);
    for (const [key, color] of Object.entries(p)) {
      assert.match(key, /^[a-z]+(?:-[a-z]+)*$/);
      assert.match(color, /^#[0-9a-f]{6}$/i, key + ' is a plain hex color');
    }
  }
  assert.deepEqual(palette(-1), palette(0)); assert.deepEqual(palette(2), palette(1));
});
test('surfaces change throughout the drag without a polarity or midpoint color jump', () => {
  const palette = use('paletteAt');
  let previous = palette(0);
  const surfaces = [...Object.keys(endpoint.dark), 'glass-top', 'glass-bottom', 'glass-edge'];
  for (let i = 1; i <= 1000; i++) {
    const next = palette(i / 1000);
    for (const key of surfaces) {
      const a = previous[key].slice(1).match(/../g).map(x => parseInt(x, 16));
      const b = next[key].slice(1).match(/../g).map(x => parseInt(x, 16));
      assert.ok(a.every((v, j) => Math.abs(v - b[j]) <= 1), key + ' has a surface jump');
    }
    previous = next;
  }
  for (const key of ['bg', 'panel', 'map', 'glass-top']) assert.notEqual(palette(.25)[key], palette(.75)[key], key + ' is live');
});
test('scoped text stays at least 4.5:1 on every specified surface throughout dragging', () => {
  const palette = use('paletteAt');
  const pairs = [['text','bg'],['muted','bg'],['subtle','bg'],['panel-text','panel'],['panel-muted','panel'],['panel-subtle','panel'],['soft-text','soft'],['soft-muted','soft'],['soft-subtle','soft'],['button-text','button'],['button-muted','button'],['tag-ink','tag'],['map-alert','map'],['label','map'],['alert','panel']];
  for (let i = 0; i <= 1000; i++) {
    const p = palette(i / 1000);
    for (const [ink, bg] of pairs) assert.ok(ratio(p[ink], p[bg]) >= 4.5, `${i / 1000} ${ink}/${bg} ${ratio(p[ink],p[bg])}`);
  }
});
test('important outlines, route, car, focus and glass symbols remain distinguishable', () => {
  const palette = use('paletteAt');
  const pairs = [['marker-line','map'],['marker-line','marker'],['route','map'],['car','map'],['focus','bg'],['focus','panel'],['focus','soft'],['focus','button'],['switch-ink','glass-top'],['switch-ink','glass-bottom']];
  for (let i = 0; i <= 1000; i++) {
    const p = palette(i / 1000);
    for (const [ink, bg] of pairs) assert.ok(ratio(p[ink], p[bg]) >= 3, `${i / 1000} ${ink}/${bg} ${ratio(p[ink],p[bg])}`);
  }
});
test('compliant original endpoint inks are preserved rather than needlessly recolored', () => {
  const palette = use('paletteAt');
  const fixtures = [
    [0, { text:'#edf0f2',muted:'#b2bdc6',subtle:'#9eabb7',label:'#c0cbd3',route:'#b3c1cc',car:'#dce4e9',alert:'#efa594',focus:'#b6c9e7','marker-line':'#8796a3' }],
    [1, { text:'#242e36',muted:'#4a5964',subtle:'#53616c',label:'#425767',route:'#526d80',car:'#364b5b',alert:'#923f32',focus:'#425f7d','marker-line':'#5d7180' }]
  ];
  for (const [progress, inks] of fixtures) { const p = palette(progress); for (const [key, ink] of Object.entries(inks)) assert.equal(p[key], ink, progress + '/' + key); }
});
test('color helpers use WCAG contrast and clamped color interpolation', () => {
  const contrast = use('contrast'), mix = use('mixColor');
  assert.equal(contrast('#000000','#ffffff'), 21);
  assert.equal(contrast('#123456','#123456'), 1);
  assert.equal(mix('#000000','#ffffff',.5), '#808080');
  assert.equal(mix('#112233','#aabbcc',-1), '#112233');
  assert.equal(mix('#112233','#aabbcc',2), '#aabbcc');
});
test('browser script exports the same pure functions without DOM or timer access', () => {
  const moduleSource = fs.readFileSync(path.join(__dirname,'app.js'),'utf8').split('/* AURORA_THEME_MODEL_END */')[0];
  const sandbox = { window: {} };
  vm.runInNewContext(moduleSource, sandbox);
  const browser = sandbox.window.AuroraThemeMotion;
  assert.ok(browser);
  for (const name of ['springStep','selectTarget','rubberOffset','inverseRubberOffset','shapeAt','paletteAt']) assert.equal(typeof browser[name], 'function');
  assert.equal(browser.paletteAt(.5).bg, motion.paletteAt(.5).bg);
  assert.equal(browser.springStep({position:0,velocity:0},78,.2).position, motion.springStep({position:0,velocity:0},78,.2).position);
});
if (process.argv.includes('--benchmark') && failed === 0) {
  let checksum = 0, state = { position: 0, velocity: 0 };
  const count = 10000, start = performance.now();
  for (let i = 0; i < count; i++) checksum += parseInt(motion.paletteAt((i % 1001) / 1000).bg.slice(1), 16);
  const paletteMs = performance.now() - start, motionStart = performance.now();
  for (let i = 0; i < 100000; i++) { state = motion.springStep(state, (i % 240) < 120 ? 78 : 0, 1 / 120); const x = motion.rubberOffset(state.position, 78); checksum += motion.shapeAt(x,state.velocity,78,false).x; }
  console.log(`BENCHMARK Node pure functions: ${count} paletteAt calls ${paletteMs.toFixed(2)} ms; 100000 spring/rubber/shape groups ${(performance.now()-motionStart).toFixed(2)} ms; checksum ${checksum.toFixed(2)}. No browser FPS or rendering measurement.`);
}
console.log(`\n${passed} passed, ${failed} failed. Pure numerical checks only; no browser, pixels or perceived-motion verification.`);
process.exitCode = failed ? 1 : 0;
