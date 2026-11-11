/* Python owns the world; the browser renders snapshots and serializes inputs. */
(function () {
  'use strict';
  const CELL = 40;
  const MODES = { idle: '待机', running: '巡检中', paused: '已暂停', complete: '已完成' };
  const CASE_STATUS = { alerted: '火情标记／待巡检', photo_pending: '待完成拍照',
    photographed: '已拍照／待人工确认', acknowledged: '已人工确认', cleared: '已清除' };
  const integer = value => Number.isSafeInteger(value) && value >= 0;
  const object = value => value !== null && typeof value === 'object' && !Array.isArray(value);
  const point = value => Array.isArray(value) && value.length === 2 &&
    integer(value[0]) && value[0] < 18 && integer(value[1]) && value[1] < 12;

  const sameScene = (a, b) => a?.scene_id === b?.scene_id && a?.control.instance_id === b?.control.instance_id;
  const newClientId = () => globalThis.crypto?.randomUUID?.() ||
    `page-${Date.now().toString(36)}-${Math.random().toString(36).slice(2)}`;

  function photoEvent(event) {
    return object(event) && integer(event.id) && event.id > 0 && event.type === 'photo_required' &&
      typeof event.name === 'string' && point([event.x, event.y]) &&
      ((event.category === 'fire' && typeof event.fire_id === 'string' && event.device_id === null) ||
       (event.category === 'device' && typeof event.device_id === 'string' && event.fire_id === null));
  }

  // The caller supplies the Canvas content rectangle, excluding its border.
  function mapCell(clientX, clientY, rect) {
    if (![clientX, clientY, rect.left, rect.top, rect.width, rect.height].every(Number.isFinite) ||
        rect.width <= 0 || rect.height <= 0) return null;
    const x = (clientX - rect.left) / rect.width, y = (clientY - rect.top) / rect.height;
    return x >= 0 && x < 1 && y >= 0 && y < 1 ? { x: Math.floor(x * 18), y: Math.floor(y * 12) } : null;
  }

  function validateState(state) {
    const valid = object(state) && state.width === 18 && state.height === 12 &&
      integer(state.scene_id) && integer(state.steps) && point(state.robot) &&
      Object.hasOwn(MODES, state.mode) &&
      Array.isArray(state.trail) && state.trail.length > 0 && state.trail.length <= 1000 &&
      state.trail.every(point) && typeof state.trail_truncated === 'boolean' &&
      ['walls', 'obstacles', 'path'].every(key => Array.isArray(state[key]) && state[key].every(point)) &&
      Array.isArray(state.devices) && state.devices.every(item => object(item) &&
        typeof item.id === 'string' && typeof item.name === 'string' && point([item.x, item.y]) &&
        typeof item.fault === 'boolean' && typeof item.checked === 'boolean') &&
      Array.isArray(state.fires) && state.fires.every(item => object(item) &&
        typeof item.id === 'string' && point([item.x, item.y]) && typeof item.observed === 'boolean') &&
      ((state.target === null && state.target_kind === null) ||
        (typeof state.target === 'string' && ['device', 'fire', 'home'].includes(state.target_kind))) &&
      Array.isArray(state.logs) && state.logs.every(line => typeof line === 'string') && Array.isArray(state.events) && state.events.every((event, index) =>
        photoEvent(event) && (index === 0 || state.events[index - 1].id < event.id));
    if (!valid) throw new Error('后端状态格式不正确');
    if (!Array.isArray(state.incidents) || new Set(state.incidents.map(item => item?.id)).size !== state.incidents.length ||
        !state.incidents.every(item => object(item) && typeof item.id === 'string' && /^F[1-9]\d*$/.test(item.id) &&
          item.fire_id === item.id && point([item.x, item.y]) && Object.hasOwn(CASE_STATUS, item.status) &&
          (item.photo_event_id === null ? ['alerted', 'cleared'].includes(item.status) :
            item.status !== 'alerted' && integer(item.photo_event_id) && item.photo_event_id > 0 &&
            state.events.some(event => event.id === item.photo_event_id && event.category === 'fire' &&
              event.fire_id === item.fire_id && event.x === item.x && event.y === item.y)))) {
      throw new Error('后端案件缺失或格式不正确');
    }
    const control = state.control;
    if (!object(control) || typeof control.instance_id !== 'string' || !control.instance_id ||
        !integer(control.revision) || !(control.owner_id === null ||
          (typeof control.owner_id === 'string' && /^[A-Za-z0-9_-]{1,80}$/.test(control.owner_id)))) {
      throw new Error('后端控制保护信息缺失或格式不正确，请确认前后端已同步升级');
    }
    const m = state.metrics;
    if (!object(m) || !['steps', 'devices_checked', 'devices_total', 'completion_pct',
      'fires_active', 'fire_photos_requested', 'replans'].every(key => integer(m[key])) ||
      m.steps !== state.steps || m.devices_checked > m.devices_total ||
      m.completion_pct > 100 || m.fire_photos_requested > m.fires_active) {
      throw new Error('后端指标缺失或格式不正确');
    }
    const n = state.navigation;
    if (!object(n) || typeof n.waiting !== 'boolean' || typeof n.trapped !== 'boolean' ||
        (n.waiting && state.mode !== 'paused') || !Array.isArray(n.blocked) ||
        !n.blocked.every(t => object(t) && typeof t.id === 'string' && ['fire','device','home'].includes(t.kind))) {
      throw new Error('后端通行状态缺失或格式不正确');
    }
    const p = state.patrol, c = p?.config;
    if (!object(p) || !object(c) || !['single','cycle'].includes(c.mode) ||
        !integer(c.rounds) || c.rounds < 1 || c.rounds > 20 || (c.mode === 'single' && c.rounds !== 1) ||
        !['off','first_start','per_round'].includes(c.fire_rule) || !integer(c.fire_probability) || c.fire_probability > 100 ||
        !integer(c.rest_seconds) || c.rest_seconds > 60 || !integer(p.round_id) || p.round_id > c.rounds ||
        !['ready','active','resting','finished'].includes(p.phase) || typeof p.auto_requested !== 'boolean' ||
        (p.phase === 'resting' ? !integer(p.depart_at) : p.depart_at !== null) ||
        !Array.isArray(p.deferred_fire_ids) || !p.deferred_fire_ids.every(id => typeof id === 'string') ||
        !Array.isArray(p.history) || p.history.length > c.rounds || !p.history.every(r => object(r) &&
          integer(r.round_id) && r.round_id > 0 && integer(r.steps) && point(r.end_robot) &&
          Array.isArray(r.devices) && r.devices.every(d => object(d) && typeof d.id === 'string' && typeof d.checked === 'boolean') &&
          Array.isArray(r.fires) && r.fires.every(f => object(f) && typeof f.id === 'string' && typeof f.observed === 'boolean') &&
          Array.isArray(r.event_ids) && r.event_ids.every(integer))) {
      throw new Error('后端轮次状态缺失或格式不正确');
    }
    return state;
  }

  function drawMap(ctx, state) {
    validateState(state);
    ctx.save();
    try {
      ctx.clearRect(0, 0, 720, 480);
      ctx.fillStyle = '#0e1c30';
      ctx.fillRect(0, 0, 720, 480);
      ctx.strokeStyle = '#30445c';
      ctx.lineWidth = 1;
      ctx.beginPath();
      for (let x = 0; x <= 18; x++) { ctx.moveTo(x * CELL, 0); ctx.lineTo(x * CELL, 480); }
      for (let y = 0; y <= 12; y++) { ctx.moveTo(0, y * CELL); ctx.lineTo(720, y * CELL); }
      ctx.stroke();
      for (const [x, y] of state.walls) {
        ctx.fillStyle = '#8292a8';
        ctx.fillRect(x * CELL + 2, y * CELL + 2, 36, 36);
      }
      for (const [x, y] of state.obstacles) {
        ctx.fillStyle = '#8b6639';
        ctx.fillRect(x * CELL + 3, y * CELL + 3, 34, 34);
        ctx.strokeStyle = '#ffe0a6'; ctx.lineWidth = 3;
        ctx.beginPath(); ctx.moveTo(x * CELL + 11, y * CELL + 11); ctx.lineTo(x * CELL + 29, y * CELL + 29);
        ctx.moveTo(x * CELL + 29, y * CELL + 11); ctx.lineTo(x * CELL + 11, y * CELL + 29); ctx.stroke();
      }
      // Draw exactly the server's path, never compute a client-side route.
      if (state.path.length > 1) {
        ctx.strokeStyle = '#69d8d1'; ctx.lineWidth = 3; ctx.setLineDash([6, 5]);
        ctx.beginPath();
        state.path.forEach(([x, y], index) => ctx[index ? 'lineTo' : 'moveTo'](x * CELL + 20, y * CELL + 20));
        ctx.stroke(); ctx.setLineDash([]);
      }
      ctx.textAlign = 'center'; ctx.textBaseline = 'middle';
      ctx.fillStyle = '#d0e9f5'; ctx.font = 'bold 10px sans-serif';
      ctx.fillText('起点', CELL + 20, CELL + 9, 32);
      for (const item of state.devices) {
        const x = item.x * CELL, y = item.y * CELL;
        ctx.fillStyle = item.fault ? '#663447' : item.checked ? '#1f615b' : '#294f79';
        ctx.fillRect(x + 3, y + 2, 34, 36);
        ctx.fillStyle = '#ffffff'; ctx.font = 'bold 11px sans-serif';
        ctx.fillText(item.id, x + 20, y + 9, 32);
        ctx.font = 'bold 14px sans-serif';
        ctx.fillText(item.fault ? '!' : item.checked ? '✓' : '·', x + 20, y + 27, 30);
      }
      for (const fire of state.fires) {
        const x = fire.x * CELL + 20, y = fire.y * CELL + 26;
        ctx.beginPath(); ctx.moveTo(x, y - 11); ctx.lineTo(x + 11, y);
        ctx.lineTo(x, y + 11); ctx.lineTo(x - 11, y); ctx.closePath();
        ctx.fillStyle = fire.observed ? '#0e1c30' : '#8d302e'; ctx.fill();
        ctx.strokeStyle = '#ffb07c'; ctx.lineWidth = 2; ctx.stroke();
        ctx.fillStyle = '#fff1cf'; ctx.font = 'bold 14px sans-serif'; ctx.fillText('!', x, y);
      }
      const [rx, ry] = state.robot;
      // Keep the device ID at the top of the cell readable when co-located.
      ctx.beginPath(); ctx.arc(rx * CELL + 20, ry * CELL + 26, 11, 0, Math.PI * 2);
      ctx.fillStyle = '#69d8d1'; ctx.fill(); ctx.strokeStyle = '#061c28'; ctx.lineWidth = 2; ctx.stroke();
      ctx.fillStyle = '#061c28'; ctx.font = 'bold 13px sans-serif';
      ctx.fillText('R', rx * CELL + 20, ry * CELL + 26);
    } finally { ctx.restore(); }
  }

  function createViewer(doc, fetchState, { timeoutMs = 8000, bindRefresh = true, onFault = null } = {}) {
    const byId = id => doc.getElementById(id);
    const button = byId('refreshState');
    const canvas = byId('map');
    const ctx = canvas.getContext('2d');
    let inFlight = null;
    let hasSnapshot = false;

    function showError(message) {
      byId('notice').textContent = message + '，请重试。' + (hasSnapshot ? ' 当前显示上次成功快照，可能已过期。' : ' 尚无可用地图。');
      byId('previewNotice').textContent = hasSnapshot ? '连接异常：地图与状态保留上次快照，可能已过期。' : '未能读取后端状态，尚未显示场景。';
      byId('patrolRound').textContent = hasSnapshot ? '轮次待刷新' : '轮次未知';
      byId('metricsStatus').textContent = hasSnapshot ? '上次成功快照的指标，可能已过期。请刷新状态。' : '尚无有效指标，请检查后端连接后刷新。';
      byId('mapHint').textContent = hasSnapshot ? '上次成功快照（可能已过期）；请刷新状态。' : '等待有效的后端状态。';
    }

    function render(state) {
      // Prepare everything before replacing the previous successful display.
      const buffer = doc.createElement('canvas'); buffer.width = 720; buffer.height = 480;
      const bufferCtx = buffer.getContext('2d');
      if (!bufferCtx) throw new Error('浏览器无法绘制地图');
      drawMap(bufferCtx, state);
      const cards = state.devices.map(device => {
        const card = doc.createElement('div'); card.className = 'device-state';
        const title = doc.createElement('strong'); title.textContent = device.id + ' · ' + device.name;
        const detail = doc.createElement('p');
        detail.textContent = `坐标 (${device.x}, ${device.y}) · ${device.checked ? '已巡检' : '未巡检'} · ${device.fault ? '故障' : '正常'}`;
        card.append(title, detail);
        if (onFault) {
          const button = doc.createElement('button'); button.type = 'button';
          button.textContent = device.checked ? '已巡检，故障状态已锁定' : device.fault ? '恢复正常' : '标记故障';
          button.disabled = device.checked; button.dataset.deviceId = device.id;
          button.addEventListener('click', () => onFault(device.id, state.scene_id, state.control.instance_id));
          card.append(button);
        }
        return card;
      });
      ctx.clearRect(0, 0, 720, 480); ctx.drawImage(buffer, 0, 0);
      byId('devices').replaceChildren(...cards);
      const logs = state.logs.slice().reverse().map(line => {
        const item = doc.createElement('li'); item.textContent = line; return item;
      });
      if (!logs.length) {
        const empty = doc.createElement('li'); empty.className = 'empty';
        empty.textContent = '暂无巡检日志。'; logs.push(empty);
      }
      byId('logs').replaceChildren(...logs);
      byId('mode').textContent = MODES[state.mode];
      const m = state.metrics;
      byId('steps').textContent = byId('metricSteps').textContent = String(m.steps);
      byId('checked').textContent = byId('metricDevices').textContent = `${m.devices_checked} / ${m.devices_total}`;
      byId('fireCount').textContent = byId('metricFires').textContent = String(m.fires_active);
      byId('metricCompletion').textContent = `${m.completion_pct}%`;
      byId('metricPhotoRequests').textContent = String(m.fire_photos_requested);
      byId('metricReplans').textContent = String(m.replans);
      byId('metricsStatus').textContent = `场景 ${state.scene_id} · 后端当前快照。回放只展示历史位置，指标保持真实状态。`;
      byId('target').textContent = state.target === null ? '无' : state.target_kind === 'home' ? '返回初始位置' : `${state.target_kind === 'fire' ? '火点' : '设备'} ${state.target}`;
      byId('mapDescription').textContent = `机器人坐标 (${state.robot.join(', ')})；固定墙 ${state.walls.length} 格、障碍 ${state.obstacles.length} 格、火点 ${state.fires.length} 个。坐标从左上角 (0, 0) 起。火点始终禁行。`;
      byId('mapHint').textContent = `18 列 × 12 行 · 场景 ${state.scene_id} · 已读取后端快照`;
      byId('previewNotice').textContent = '地图已接入 Python 真实状态；按“刷新状态”读取最新快照。巡检控制等后续功能尚未接入。';
      byId('notice').textContent = '状态读取成功。当前仅展示快照，控制按钮尚未接入。';
      hasSnapshot = true;
    }

    function refresh() {
      if (inFlight) return inFlight;
      if (!ctx) { showError('浏览器不支持 Canvas'); button.disabled = true; return Promise.resolve(false); }
      button.disabled = true; button.textContent = '读取中…';
      byId('notice').textContent = '正在读取后端状态…' + (hasSnapshot ? ' 当前仍为上次快照。' : '');
      const controller = new AbortController();
      let timer;
      const timeout = new Promise((_, reject) => {
        timer = setTimeout(() => { controller.abort(); reject(new Error('读取状态超时')); }, timeoutMs);
      });
      const request = (async () => {
        const response = await fetchState('/api/state', { cache: 'no-store', signal: controller.signal });
        if (!response.ok) throw new Error(`读取状态失败（HTTP ${response.status}）`);
        let state;
        try { state = await response.json(); } catch { throw new Error('后端未返回有效 JSON'); }
        return validateState(state);
      })();
      inFlight = Promise.race([request, timeout]).then(state => { render(state); return true; })
        .catch(error => {
          const message = error instanceof TypeError ? '无法连接后端' : error.message || '读取状态失败';
          showError(message); return false;
        }).finally(() => { clearTimeout(timer); button.disabled = false; button.textContent = '刷新状态'; inFlight = null; });
      return inFlight;
    }
    if (bindRefresh) button.addEventListener('click', refresh);
    function replayOverlay(state, position) {
      drawMap(ctx, state);
      if (!position) return;
      ctx.save();
      try {
        ctx.globalAlpha = 0.6; ctx.strokeStyle = '#ffd879'; ctx.lineWidth = 4;
        ctx.setLineDash([4, 3]); ctx.strokeRect(position[0] * CELL + 5, position[1] * CELL + 5, 30, 30);
      } finally { ctx.restore(); }
    }
    return { refresh, render, showError, replayOverlay };
  }

  function createPhotoGallery(doc, onRetry) {
    const container = doc.getElementById('photos');
    const records = new Map();
    let scene = null, instance = null, lastId = 0;

    function render() {
      const figures = [...records.values()].reverse().map(record => {
        const figure = doc.createElement('figure');
        figure.dataset.eventId = String(record.event.id);
        const caption = doc.createElement('figcaption');
        const event = record.event;
        caption.textContent = `${event.name} · 第 ${event.round_id ?? record.snapshot.patrol.round_id} 轮 · 场景 ${scene} / 事件 ${event.id} · 目标 (${event.x}, ${event.y}) · ` +
          `机器人 (${record.snapshot.robot.join(', ')})。${record.historical ? '用户主动使用当前场景补拍，并非事件发生时的原始画面。' : '发现事件时的二维仿真快照。'}`;
        if (record.png) {
          const image = doc.createElement('img'); image.src = record.png;
          image.alt = `${event.name}的二维仿真场景，场景 ${scene}，事件 ${event.id}`;
          image.width = 720; image.height = 480;
          const link = doc.createElement('a'); link.href = record.png;
          link.download = `aurora-scene-${scene}-${event.category}-event-${event.id}.png`;
          link.textContent = '下载 PNG 照片';
          figure.append(image, caption, link);
        } else {
          caption.textContent += ' 照片生成失败：' + record.error + '。重试使用保留的同一快照。';
          const retry = doc.createElement('button'); retry.type = 'button'; retry.textContent = '重试生成 PNG';
          const retryScene = scene, retryInstance = instance;
          retry.addEventListener('click', () => onRetry(retryScene, event.id, retryInstance));
          figure.append(caption, retry);
        }
        return figure;
      });
      if (!figures.length) {
        const empty = doc.createElement('p'); empty.className = 'empty';
        empty.textContent = '暂无本页生成的照片。历史事件不会自动补拍；新观察事件到达后生成 PNG。';
        figures.push(empty);
      }
      container.replaceChildren(...figures);
    }
    function capture(record) {
      try {
        // Use an isolated real-state surface, so display overlays cannot enter evidence.
        const buffer = doc.createElement('canvas'); buffer.width = 720; buffer.height = 480;
        const ctx = buffer.getContext('2d');
        if (!ctx) throw new Error('浏览器无法绘制照片');
        drawMap(ctx, record.snapshot);
        const png = buffer.toDataURL('image/png');
        if (typeof png !== 'string' || !/^data:image\/png;base64,[A-Za-z0-9+/]+=*$/.test(png)) {
          throw new Error('浏览器未生成有效 PNG');
        }
        record.png = png; record.error = '';
        return true;
      } catch (error) {
        record.error = error.message || '无法导出图片';
        return false;
      }
    }
    function accept(state) {
      if (state.scene_id !== scene || state.control.instance_id !== instance) {
        scene = state.scene_id; instance = state.control.instance_id; records.clear();
        lastId = state.events.at(-1)?.id || 0;
        render(); return true;
      }
      let success = true, changed = false;
      for (const event of state.events) {
        if (event.id <= lastId) continue;
        lastId = event.id;
        // Freeze the actual discovery snapshot for explicit retries, even after movement.
        const record = { event: { ...event }, snapshot: JSON.parse(JSON.stringify(state)), png: '', error: '' };
        records.set(event.id, record); changed = true;
        if (!capture(record)) success = false;
      }
      if (changed) render();
      return success;
    }
    function retry(expectedScene, id) {
      const record = records.get(id);
      if (expectedScene !== scene || !record || record.png) return false;
      const success = capture(record); render(); return success;
    }
    function prepare(state, id) {
      if (state.scene_id !== scene || state.control.instance_id !== instance) return false;
      const existing = records.get(id);
      if (existing) return !!existing.png || retry(scene, id);
      const event = state.events.find(item => item.id === id);
      if (!event) return false;
      const record = { event: { ...event }, snapshot: JSON.parse(JSON.stringify(state)),
        png: '', error: '', historical: true };
      records.set(id, record);
      const success = capture(record); render(); return success;
    }
    function lock(disabled) {
      for (const figure of container.children) {
        for (const child of figure.children) if (child.tagName === 'BUTTON' || child.tag === 'button') child.disabled = disabled;
      }
    }
    return { accept, retry, prepare, lock, get: id => records.get(id), records: () => [...records.values()] };
  }

  function createController(doc, fetchApi, { timeoutMs = 8000,
    setTimer = setTimeout, clearTimer = clearTimeout, clientId = newClientId() } = {}) {
    const byId = id => doc.getElementById(id);
    const viewer = createViewer(doc, fetchApi, { bindRefresh: false, onFault: fault });
    const gallery = createPhotoGallery(doc, retryPhoto);
    const directions = [...doc.querySelectorAll('[data-dir]')];
    let lastResponse = null;
    const otherController = () => !!state?.control.owner_id && state.control.owner_id !== clientId;
    let state = null, ready = false, epoch = 0, timer = null, automatic = false, scheduleVersion = 0;
    let fireTool = false, wallTool = false;
    let replay = null, replayTimer = null, replayPoll = null, replayEpoch = 0;
    let queue = Promise.resolve(), pending = 0, starting = null, refreshing = null;
    const speedDelays = new Map([['0.5', 800], ['1', 400], ['2', 200], ['4', 100]]);
    let speed = '1', delayMs = 400;

    const replaySignature = value => JSON.stringify([value.control.instance_id, ...['scene_id', 'robot', 'mode', 'steps',
      'walls', 'obstacles', 'fires', 'devices', 'target', 'target_kind', 'path', 'logs', 'events',
      'trail', 'trail_truncated', 'metrics', 'incidents', 'navigation', 'patrol'].map(key => value[key])]);
    function replayUI() {
      const eligible = ready && !pending && !automatic && state && ['paused', 'complete'].includes(state.mode);
      byId('replayPlay').disabled = !eligible || !!replay?.playing;
      byId('replayPause').disabled = !replay?.playing;
      byId('replayExit').disabled = !replay;
      byId('replaySeek').disabled = !replay;
      byId('replaySeek').max = String((replay?.trail.length || 1) - 1);
      byId('replaySeek').value = String(replay?.index || 0);
      byId('replayStatus').textContent = replay
        ? `${replay.playing ? '播放中' : '回放已暂停'} · ${replay.index + 1} / ${replay.trail.length} · 历史坐标 (${replay.trail[replay.index].join(', ')}) · ${state.trail_truncated ? '最近 1000 个位置' : '本场景完整轨迹'}。退出回放后可继续操作。`
        : '暂停或完成巡检后可回放。黄色虚线框为历史虚影，R 为真实机器人；回放不改变场景。';
    }
    function exitReplay(redraw = true) {
      replayEpoch++; clearTimer(replayTimer); clearTimer(replayPoll);
      replayTimer = replayPoll = null;
      const hadReplay = !!replay; replay = null;
      if (hadReplay && redraw && state) viewer.replayOverlay(state, null);
      renderPatrolProgress(); controls();
    }
    function pauseReplay() {
      if (!replay) return;
      replay.playing = false; clearTimer(replayTimer); replayTimer = null; replayUI();
    }
    function replayFrame(token) {
      if (!replay || token !== replayEpoch || !replay.playing) return;
      const scheduled = setTimer(() => {
        if (replayTimer !== scheduled) return;
        replayTimer = null;
        if (!replay || token !== replayEpoch || !replay.playing) return;
        replay.index = Math.min(replay.index + 1, replay.trail.length - 1);
        viewer.replayOverlay(state, replay.trail[replay.index]);
        if (replay.index === replay.trail.length - 1) pauseReplay();
        else replayFrame(token);
        replayUI();
      }, 300);
      replayTimer = scheduled;
    }
    function pollReplay(token) {
      replayPoll = setTimer(async () => {
        replayPoll = null;
        if (!replay || token !== replayEpoch) return;
        await refresh();
        if (replay && token === replayEpoch) pollReplay(token);
      }, 1000);
    }
    function playReplay() {
      if (!ready || pending || automatic || !['paused', 'complete'].includes(state?.mode)) return false;
      if (!replay) {
        replay = { trail: state.trail.map(p => [...p]), signature: replaySignature(state), index: 0, playing: false };
        replayEpoch++; pollReplay(replayEpoch);
      }
      if (replay.playing) return true;
      if (replay.index === replay.trail.length - 1) replay.index = 0;
      replay.playing = replay.trail.length > 1;
      viewer.replayOverlay(state, replay.trail[replay.index]);
      renderPatrolProgress(); controls(); replayFrame(replayEpoch); return true;
    }
    function seekReplay(value) {
      if (!replay) return false;
      const index = Number(value);
      if (!Number.isInteger(index) || index < 0 || index >= replay.trail.length) return false;
      pauseReplay(); replay.index = index;
      viewer.replayOverlay(state, replay.trail[index]); replayUI(); return true;
    }

    function setSpeed(value) {
      const valid = speedDelays.has(value);
      if (valid) { speed = value; delayMs = speedDelays.get(value); }
      byId('speed').value = speed;
      byId('speedHint').textContent = `当前 ${speed}×；每步完成后等待 ${delayMs} 毫秒。切换从下一次等待生效，当前等待保持原定时长。`;
      return valid;
    }

    function controls() {
      byId('autoControls').disabled = !state || !!replay;
      byId('manualControls').disabled = !ready || otherController() || !!replay || pending > 0 || automatic || state?.mode === 'running';
      byId('patrolConfig').disabled = !ready || otherController() || !!replay || pending > 0 || state?.patrol.round_id > 0;
      byId('start').disabled = !ready || otherController() || !!replay || pending > 0 || automatic;
      // Interruption remains available while a step or start is in flight.
      byId('pause').disabled = !state || !!replay;
      byId('reset').disabled = !state || !!replay;
      byId('refreshState').disabled = pending > 0;
      byId('fireControls').disabled = !ready || otherController() || !!replay || pending > 0;
      byId('toolWall').disabled = !ready || otherController() || !!replay || pending > 0;
      byId('randomFire').disabled = !ready || otherController() || !!replay || pending > 0 || !state?.devices.some(device =>
        (device.x !== state.robot[0] || device.y !== state.robot[1]) &&
        !state.fires.some(fire => fire.x === device.x && fire.y === device.y) &&
        ![...state.walls, ...state.obstacles].some(([x, y]) => x === device.x && y === device.y));
      byId('randomFire').title = '从尚未起火且未被机器人占用的检查点中随机新增一处火情。';
      for (const card of byId('devices').children) {
        const button = card.children[2];
        if (button) button.disabled = !ready || otherController() || !!replay || pending > 0 || state.devices.find(d => d.id === button.dataset.deviceId)?.checked;
      }
      gallery.lock(!ready || otherController() || !!replay || pending > 0);
      renderCases();
      replayUI();
    }
    const configIds = ['patrolMode','patrolRounds','fireRule','fireProbability','restSeconds'];
    let displayedConfig = null;
    function syncPatrolRounds() {
      const single = byId('patrolMode').value === 'single';
      byId('patrolRounds').disabled = single;
      if (single) byId('patrolRounds').value = '1';
    }
    function readPatrolConfig() {
      // Form restoration or programmatic selection can skip the change event.
      // Enforce the mode invariant again at the submission boundary.
      syncPatrolRounds();
      const numbers = ['patrolRounds','fireProbability','restSeconds'].map(id => byId(id).value);
      if (numbers.some(v => !/^\d+$/.test(v))) {
        byId('notice').textContent = '轮数、概率和停靠秒数须填写整数。'; return null;
      }
      return {mode:byId('patrolMode').value, rounds:Number(numbers[0]), fire_rule:byId('fireRule').value,
        fire_probability:Number(numbers[1]), rest_seconds:Number(numbers[2])};
    }
    function renderPatrolProgress() {
      // Before the first start this is explicitly a draft, never a server-state mutation.
      // Running, completed and read-only scenes continue to use authoritative snapshots.
      if (!state || !ready) return;
      const p = state.patrol, c = p.config;
      if (p.round_id === 0 && !otherController() && !replay) {
        const raw = byId('patrolMode').value === 'single' ? '1' : String(byId('patrolRounds').value);
        const rounds = Number(raw);
        const valid = /^\d+$/.test(raw) && Number.isInteger(rounds) && rounds >= 1 && rounds <= 20;
        byId('patrolRound').textContent = valid ? `尚未开始 · 共 ${rounds} 轮` : '尚未开始 · 轮数待修正';
        byId('patrolStatus').textContent = valid ? '待启动设置，点击开始后生效。' : '待启动设置：请输入 1–20 的整数。';
        return;
      }
      const phase = p.phase === 'resting' ? `初始位置停靠 ${c.rest_seconds} 秒，本轮火情已准备` :
        state.target_kind === 'home' ? '正在返回初始位置，本轮尚未结束' : p.phase === 'finished' ?
          p.round_id < c.rounds ? '已返回初始位置，准备下一轮' : '全部设定轮次已返程结束' :
            p.round_id ? '按 1→2→3→4 巡检，再返回初始位置' : '尚未开始';
      byId('patrolRound').textContent = p.round_id === 0 ? `尚未开始 · 共 ${c.rounds} 轮` :
        p.phase === 'finished' && p.round_id === c.rounds ? `已完成 ${p.round_id} / ${c.rounds} 轮` :
          `第 ${p.round_id} / ${c.rounds} 轮`;
      byId('patrolStatus').textContent = `${phase}。` +
        (p.phase === 'resting' && !automatic ? '本页自动调度已停止，点击开始接续。' : '') +
        (p.deferred_fire_ids.length ? ` ${p.deferred_fire_ids.join('、')} 是已过点的新火情，尚未观察；` +
          (p.round_id < c.rounds ? '留待下一轮，本轮不折返。' : '已无下一轮，请人工处理；不能视为已拍照。') : '');
      if (p.round_id === 0 && otherController()) byId('patrolStatus').textContent = '后端设置，当前为只读查看。';
    }
    function renderPatrol() {
      const p = state.patrol, c = p.config;
      const values = [c.mode,c.rounds,c.fire_rule,c.fire_probability,c.rest_seconds];
      const configKey = JSON.stringify([state.scene_id, ...values]);
      if (p.round_id > 0 || otherController() || displayedConfig !== configKey) {
        configIds.forEach((id, i) => { byId(id).value = String(values[i]); });
        displayedConfig = configKey;
      }
      syncPatrolRounds();
      renderPatrolProgress();
      const cards = p.history.map(r => {
        const card = doc.createElement('div'); card.className = 'round-result';
        const title = doc.createElement('strong'); title.textContent = `第 ${r.round_id} 轮 · 已返回初始位置`;
        const detail = doc.createElement('p');
        detail.textContent = `${r.steps} 步 · ${r.devices.filter(d => d.checked).length}/${r.devices.length} 检查点 · ` +
          `${state.events.filter(e => e.category === 'fire' && r.event_ids.includes(e.id)).length} 处火情已观察 · ${r.event_ids.length} 个拍照事件`;
        const photos = doc.createElement('p'); photos.className = 'hint';
        photos.textContent = r.event_ids.length ? `照片事件：${r.event_ids.join('、')}，生成情况见照片区。归档不代表人工确认或灭火。` : '本轮无异常拍照事件。';
        card.append(title, detail, photos); return card;
      });
      if (!cards.length) { const empty = doc.createElement('p'); empty.textContent = '完成巡检并返回初始位置后，显示本轮独立结果。'; cards.push(empty); }
      byId('roundHistory').replaceChildren(...cards);
    }
    function renderCases() {
      const cards = (state?.incidents || []).map(item => {
        const card = doc.createElement('div'); card.className = 'incident-state';
        const device = state.devices.find(d => d.x === item.x && d.y === item.y);
        const title = doc.createElement('strong'); title.textContent = `${device ? '检查点 ' + device.id + ' · ' : ''}${item.id} · (${item.x}, ${item.y}) · ${CASE_STATUS[item.status]}`;
        const archived = state.patrol.history.find(r => r.event_ids.includes(item.photo_event_id)) ||
          (item.photo_event_id === null && state.patrol.history.find(r => r.fires.some(f => f.id === item.fire_id)));
        if (archived) title.textContent += ` · 第 ${archived.round_id} 轮归档`;
        const record = gallery.get(item.photo_event_id);
        const info = doc.createElement('p'); info.className = 'hint';
        info.textContent = item.status === 'cleared' ? '火点已主动清除，案件结束；本页已有照片仍可下载。' :
          item.status === 'acknowledged' ? (archived ? '已确认查看该轮照片。' : '已确认查看照片；火点仍在，该格仍禁止通行。') :
          item.status === 'alerted' ? '等待机器人到达安全四邻格观察。' :
          item.status === 'photographed' ? (record?.png ? '请查看上方照片后确认；巡检无需等待确认。确认不会清除火点。' :
            '本页未保留原照片。请先查看此前下载的原图，再确认；刷新不会自动补拍。') :
          record?.png ? (record.reportError || 'PNG 已显示，等待上报拍照完成。') :
          record ? 'PNG 尚未生成成功，可使用保留的同一快照重试。' :
          '这是历史待拍事件；可主动使用当前真实场景补拍，不代表原始事件画面。';
        card.append(title, info);
        if (['photo_pending', 'photographed'].includes(item.status)) {
          const button = doc.createElement('button'); button.type = 'button';
          button.textContent = item.status === 'photographed' ? '确认已查看照片' :
            record?.png ? '重试上报拍照完成' : record ? '重试生成 PNG 并上报' : '使用当前场景补拍并上报';
          button.disabled = !ready || otherController() || !!replay || pending > 0;
          const scene = state.scene_id, instance = state.control.instance_id, id = item.fire_id, status = item.status;
          button.addEventListener('click', () => caseAction(scene, id, status, instance));
          card.append(button);
        }
        return card;
      });
      if (!cards.length) {
        const empty = doc.createElement('p'); empty.className = 'empty'; empty.textContent = '当前场景暂无火情案件。'; cards.push(empty);
      }
      byId('incidentList').replaceChildren(...cards);
    }
    function toolHint() {
      byId('toolFire').setAttribute('aria-pressed', String(fireTool));
      byId('toolWall').setAttribute('aria-pressed', String(wallTool));
      if (state) byId('mapHint').textContent = `18 列 × 12 行 · 场景 ${state.scene_id} · ` +
        (fireTool ? '点击检查点放置或清除火情；空地不可起火，火格始终禁行。' : wallTool ? '点击地图添加或移除障碍；固定墙不可编辑。' : '火情仅发生在检查点；选择火情或障碍工具后点击地图编辑。');
    }
    function stop() {
      epoch++; automatic = false;
      clearTimer(timer); timer = null;
      controls();
      return epoch;
    }
    function navigationNotice(message) {
      const n = state.navigation;
      const labels = n.blocked.map(t => {
        const fire = t.kind === 'fire' && state.fires.find(f => f.id === t.id);
        const device = fire && state.devices.find(d => d.x === fire.x && d.y === fire.y);
        return t.kind === 'home' ? '返回初始位置' : t.kind === 'fire' ? `${device ? device.id + ' ' : ''}火情 ${t.id}` : t.id;
      }).join('、');
      const warning = labels ? `${labels} 受阻，尚未完成。` : '';
      if (n.waiting) return (message ? message + ' ' : '') + (n.trapped ? '机器人无可用出口。' : '当前顺序目标不可达，不跳过该点。') + warning +
        (automatic ? '受阻等待中，打通道路后自动继续；点击暂停可取消自动恢复。' : '本页自动调度已停止；点击开始接续受阻等待。');
      return (message || '') + (warning ? ' ' + warning : '');
    }
    function apply(value, message) {
      validateState(value);
      if (replay && replaySignature(value) !== replay.signature) exitReplay(false);
      viewer.render(value);
      state = value; ready = true;
      if (replay) viewer.replayOverlay(value, replay.trail[replay.index]);
      toolHint();
      renderPatrol();
      if (value.navigation.waiting) byId('mode').textContent = '受阻等待';
      byId('previewNotice').textContent = '已连接 Python 实时状态；自动巡检按所选倍速，在每步响应与绘图完成后安排下一次等待。';
      byId('notice').textContent = message || (value.mode === 'running'
        ? automatic ? '正在自动巡检；可以随时暂停或重置。' : '后端处于巡检中；点击开始自动巡检，接续本页调度。'
        : value.mode === 'complete' ? '巡检已完成，自动循环已停止。' : '状态读取成功，可以操作。');
      byId('notice').textContent = navigationNotice(value.navigation.waiting ? message : byId('notice').textContent);
      if (otherController()) byId('notice').textContent = '其他页面正在控制巡检，本页只读；如需接管，请先点击暂停，再点击开始。';
      const captured = gallery.accept(value);
      renderCases();
      gallery.lock(!ready || otherController() || !!replay || pending > 0);
      if (!captured) {
        stop();
        byId('notice').textContent = '照片生成失败，自动循环已停止。请在照片区域重试生成 PNG。';
        return false;
      }
      return true;
    }
    async function request(path, body, token) {
      const readOnly = body === undefined;
      if (!readOnly && (!state || !lastResponse || !sameScene(state, lastResponse))) {
        throw new Error('场景已变化，本次操作未执行，请刷新状态');
      }
      if (!readOnly && !['/api/pause', '/api/reset'].includes(path) && otherController()) {
        throw new Error('其他页面正在控制巡检，请先暂停后接管');
      }
      const controller = readOnly ? new AbortController() : null;
      let rejectTimeout;
      const timeout = readOnly ? new Promise((_, reject) => { rejectTimeout = reject; }) : null;
      // A slow mutation is not abandoned: pause/reset must wait for its reply.
      // Aborting fetch cannot roll back a step already executing on the server.
      const warning = setTimer(() => {
        if (readOnly) {
          const error = new Error('读取状态超时'); error.name = 'TimeoutError';
          rejectTimeout(error); controller.abort();
          return;
        }
        if (token !== epoch) return;
        stop(); exitReplay(); ready = false;
        viewer.showError('请求响应超时，自动循环已停止；正在等待在途请求结束');
        controls();
      }, timeoutMs);
      try {
        const options = readOnly ? { cache: 'no-store', signal: controller.signal } : {
          method: 'POST', cache: 'no-store', headers: { 'Content-Type': 'application/json',
            'X-Aurora-Instance': lastResponse.control.instance_id,
            'X-Aurora-Scene': String(lastResponse.scene_id),
            'X-Aurora-Revision': String(lastResponse.control.revision), 'X-Aurora-Client': clientId }, body: JSON.stringify(body)
        };
        const operation = (async () => {
          const response = await fetchApi(path, options);
          let value;
          try { value = await response.json(); } catch { throw new Error('后端未返回有效 JSON'); }
          if (!response.ok || (!readOnly && value?.ok !== true)) {
            throw new Error(typeof value?.message === 'string' ? value.message : `请求失败（HTTP ${response.status}）`);
          }
          return validateState(readOnly ? value : value.state);
        })();
        const result = await (readOnly ? Promise.race([operation, timeout]) : operation);
        lastResponse = result;
        return result;
      } finally { clearTimer(warning); }
    }
    function enqueue(work) {
      pending++; controls();
      const result = queue.then(work);
      queue = result.catch(() => {}).finally(() => { pending--; controls(); });
      return result;
    }
    async function perform(path, body, token, report = true) {
      if (token !== epoch) return false;
      try {
        const value = await request(path, body, token);
        if (token !== epoch) return false;
        if (state && !sameScene(value, state) && path !== '/api/reset') {
          stop();
          apply(value, '场景已变化，已刷新实际状态；自动循环保持停止。');
          return false;
        }
        if (automatic && value.control.owner_id !== clientId &&
            (value.control.owner_id !== null || state?.control.owner_id === clientId)) {
          stop(); apply(value, '控制权已变化，本页调度已停止；请确认状态后再开始。'); return false;
        }
        if (state && path !== '/api/reset' && value.patrol.round_id !== state.patrol.round_id &&
            !(path === '/api/start' && state.patrol.round_id === 0 && value.patrol.round_id === 1) &&
            !(path === '/api/patrol/next' && value.patrol.round_id === state.patrol.round_id + 1)) {
          stop(); apply(value, '轮次已在其他页面变化，已停止本页调度；点击开始接续。'); return false;
        }
        const applied = apply(value);
        if (!applied || !report || replay) return applied;
        return reportPhotos(token);
      } catch (error) {
        if (token !== epoch) return false;
        const failedEpoch = stop(); exitReplay(); ready = false;
        const message = error instanceof TypeError ? '无法连接后端' : error.message || '操作失败';
        if (error.name === 'TimeoutError') {
          viewer.showError(message + '；自动循环已停止'); controls(); return false;
        }
        // An error response contains no snapshot. Read authoritative state before
        // allowing further controls; this recovery GET belongs to the same queue.
        try {
          const actual = await request('/api/state', undefined, failedEpoch);
          if (failedEpoch !== epoch) return false;
          apply(actual, `${message}；已刷新实际状态，自动循环保持停止。`);
        } catch {
          if (failedEpoch === epoch) viewer.showError(message + '；无法刷新实际状态，自动循环已停止');
        }
        controls();
        return false;
      }
    }
    async function reportPhoto(record, token) {
      const scene = state.scene_id;
      const item = state.incidents.find(c => c.photo_event_id === record.event.id && c.fire_id === record.event.fire_id);
      if (replay || token !== epoch || !record.png || record.event.category !== 'fire' || item?.status !== 'photo_pending') return false;
      record.reportAttempted = true;
      record.reportError = '上报尚未确认完成；图片已保留，可重试同一份 PNG。';
      const ok = await perform('/api/photo/complete', { scene_id: scene, event_id: record.event.id }, token, false);
      if (state?.scene_id === scene && gallery.get(record.event.id) === record) {
        if (ok) record.reportError = '';
        renderCases();
      }
      return ok;
    }
    async function reportPhotos(token) {
      if (otherController()) return true;
      for (const record of gallery.records()) {
        if (token !== epoch || replay) return false;
        if (record.png && !record.reportAttempted && record.event.category === 'fire' &&
            state.incidents.some(c => c.photo_event_id === record.event.id && c.status === 'photo_pending')) {
          if (!await reportPhoto(record, token)) return false;
        }
      }
      return true;
    }
    function caseAction(scene, id, expectedStatus, instance) {
      if (replay || !ready || otherController() || pending || instance !== state?.control.instance_id || scene !== state?.scene_id) return Promise.resolve(false);
      const item = state.incidents.find(c => c.fire_id === id);
      if (!item || item.status !== expectedStatus) return Promise.resolve(false);
      const token = epoch;
      if (item.status === 'photographed') {
        return enqueue(() => perform('/api/fire/ack', { scene_id: scene, fire_id: id }, token));
      }
      if (item.status !== 'photo_pending') return Promise.resolve(false);
      return enqueue(async () => {
        if (token !== epoch || scene !== state.scene_id) return false;
        if (!gallery.prepare(state, item.photo_event_id)) {
          stop(); byId('notice').textContent = 'PNG 生成失败，尚未上报；请重试。'; return false;
        }
        return reportPhoto(gallery.get(item.photo_event_id), token);
      });
    }
    function hasNextRound() {
      const p = state?.patrol;
      return state?.mode === 'complete' && p.phase === 'finished' && p.config.mode === 'cycle' && p.round_id < p.config.rounds;
    }
    function schedule(token) {
      const version = ++scheduleVersion;
      clearTimer(timer); timer = null;
      const rest = state?.patrol.phase === 'resting';
      if (token !== epoch || !automatic || !(state?.mode === 'running' || state?.navigation.waiting || rest || hasNextRound())) {
        if (token === epoch) { automatic = false; controls(); }
        return;
      }
      const delay = rest ? Math.max(0, state.patrol.depart_at - Date.now()) : hasNextRound() ? 0 : state.navigation.waiting ? 1000 : delayMs;
      const scheduled = setTimer(() => {
        if (timer !== scheduled || version !== scheduleVersion) return;
        timer = null;
        enqueue(async () => {
          if (token !== epoch || version !== scheduleVersion || !automatic) return false;
          let path, body;
          if (state.patrol.phase === 'resting') { path = '/api/patrol/depart'; body = {scene_id:state.scene_id, round_id:state.patrol.round_id}; }
          else if (hasNextRound()) { path = '/api/patrol/next'; body = {scene_id:state.scene_id, round_id:state.patrol.round_id}; }
          else if (state.navigation.waiting) { path = '/api/state'; body = undefined; }
          else if (state.mode === 'running') { path = '/api/step'; body = {}; }
          else return false;
          const ok = await perform(path, body, token);
          if (ok) schedule(token);
          return ok;
        });
      }, delay);
      timer = scheduled;
    }
    function start() {
      if (starting) return starting;
      if (replay || !ready || otherController() || pending || automatic) return Promise.resolve(false);
      const config = state.patrol.round_id === 0 ? readPatrolConfig() : null;
      if (state.patrol.round_id === 0 && !config) return Promise.resolve(false);
      const token = stop(); automatic = true;
      starting = enqueue(async () => {
        if (config && JSON.stringify(config) !== JSON.stringify(state.patrol.config) &&
            !await perform('/api/patrol/config', config, token)) return false;
        const ok = await perform('/api/start', {}, token);
        if (ok) schedule(token);
        return ok;
      }).finally(() => { starting = null; });
      return starting;
    }
    function interrupt(path) {
      if (replay) return Promise.resolve(false);
      const token = stop();
      byId('notice').textContent = '本地调度已停止；等待在途请求后处理' + (path === '/api/reset' ? '重置。' : '暂停。');
      return enqueue(() => perform(path, {}, token));
    }
    function move(direction) {
      if (replay || !ready || otherController() || pending || automatic || state.mode === 'running' ||
          !['up', 'down', 'left', 'right'].includes(direction)) return Promise.resolve(false);
      const token = epoch;
      return enqueue(() => perform('/api/move', { direction }, token));
    }
    function editFire(path, body) {
      if (replay || !ready || otherController() || pending) return Promise.resolve(false);
      const token = epoch;
      return enqueue(async () => {
        const ok = await perform(path, body, token);
        if (ok && automatic) schedule(token);
        if (ok) byId('notice').textContent = path === '/api/fault' ? '设备故障状态已更新；自动检查到达时才生成取证事件。' : path === '/api/obstacle' ? '障碍已更新，路径已由后端重新规划。' : '检查点火情已更新；安全观察拍照后继续巡检，无需等待人工确认。' + (state.mode === 'paused' ? ' 当前已暂停，请点击开始自动巡检；无路时请先移除阻挡。' : '');
        if (ok) byId('notice').textContent = navigationNotice(byId('notice').textContent);
        return ok;
      });
    }
    function fault(id, scene = state?.scene_id, instance = state?.control.instance_id) {
      if (!state || instance !== state.control.instance_id || scene !== state.scene_id || !state.devices.some(d => d.id === id && !d.checked)) return Promise.resolve(false);
      return editFire('/api/fault', { device_id: id });
    }
    function retryPhoto(scene, id, instance) {
      if (replay || !ready || otherController() || pending || instance !== state?.control.instance_id || scene !== state?.scene_id) return Promise.resolve(false);
      const record = gallery.get(id);
      const item = state.incidents.find(c => c.photo_event_id === id);
      if (record?.event.category === 'fire' && item?.status === 'cleared') return Promise.resolve(false);
      const token = epoch;
      return enqueue(async () => {
        if (token !== epoch || scene !== state.scene_id) return false;
        const ok = gallery.retry(scene, id);
        byId('notice').textContent = ok ? 'PNG 已生成，可以下载；自动巡检不会因重试而启动。'
          : '照片生成失败或已失效，请查看照片区域。';
        if (ok && item?.status === 'photo_pending') return reportPhoto(record, token);
        return ok;
      });
    }
    function refresh() {
      if (refreshing) return refreshing;
      const token = stop();
      refreshing = enqueue(() => perform('/api/state', undefined, token))
        .finally(() => { refreshing = null; });
      return refreshing;
    }
    byId('replayPlay').addEventListener('click', playReplay);
    byId('replayPause').addEventListener('click', pauseReplay);
    byId('replayExit').addEventListener('click', () => exitReplay());
    byId('replaySeek').addEventListener('input', () => seekReplay(byId('replaySeek').value));
    byId('start').addEventListener('click', start);
    byId('pause').addEventListener('click', () => interrupt('/api/pause'));
    byId('reset').addEventListener('click', () => interrupt('/api/reset'));
    byId('refreshState').addEventListener('click', refresh);
    function changePatrolMode() {
      const cycle = byId('patrolMode').value === 'cycle';
      byId('patrolRounds').value = cycle ? '5' : '1';
      byId('fireRule').value = cycle ? 'per_round' : 'first_start';
      syncPatrolRounds();
      renderPatrolProgress();
    }
    byId('patrolMode').addEventListener('input', changePatrolMode);
    byId('patrolMode').addEventListener('change', changePatrolMode);
    byId('patrolRounds').addEventListener('input', renderPatrolProgress);
    byId('patrolRounds').addEventListener('change', renderPatrolProgress);
    byId('speed').addEventListener('change', () => setSpeed(byId('speed').value));
    byId('toolFire').addEventListener('click', () => {
      if (replay || !ready || pending) return;
      fireTool = !fireTool; wallTool = false; toolHint();
    });
    byId('toolWall').addEventListener('click', () => {
      if (replay || !ready || pending) return;
      wallTool = !wallTool; fireTool = false; toolHint();
    });
    byId('randomFire').addEventListener('click', () => byId('randomFire').disabled ? Promise.resolve(false) : editFire('/api/random-fire', {}));
    byId('map').addEventListener('click', event => {
      if (replay || (!fireTool && !wallTool) || !ready || pending) return Promise.resolve(false);
      const canvas = byId('map'), rect = canvas.getBoundingClientRect();
      const sx = rect.width / canvas.offsetWidth, sy = rect.height / canvas.offsetHeight;
      const cell = mapCell(event.clientX, event.clientY, {
        left: rect.left + canvas.clientLeft * sx, top: rect.top + canvas.clientTop * sy,
        width: canvas.clientWidth * sx, height: canvas.clientHeight * sy
      });
      if (!cell) return Promise.resolve(false);
      if (fireTool && !state.devices.some(device => device.x === cell.x && device.y === cell.y)) {
        byId('notice').textContent = '火情只发生在检查点，请点击 D1–D4；当前巡检继续。';
        return Promise.resolve(false);
      }
      if (fireTool && cell.x === state.robot[0] && cell.y === state.robot[1]) {
        byId('notice').textContent = '机器人正占用该检查点，请待它离开后再添加火情。';
        return Promise.resolve(false);
      }
      return editFire(wallTool ? '/api/obstacle' : '/api/fire', cell);
    });
    directions.forEach(button => button.addEventListener('click', () => move(button.dataset.dir)));
    doc.addEventListener('keydown', event => {
      if (event.defaultPrevented || event.repeat || event.isComposing || event.ctrlKey || event.metaKey || event.altKey || event.shiftKey ||
          event.target?.closest?.('input, textarea, select, button, a, [contenteditable]:not([contenteditable="false"])')) return;
      const direction = { ArrowUp: 'up', ArrowDown: 'down', ArrowLeft: 'left', ArrowRight: 'right',
        w: 'up', s: 'down', a: 'left', d: 'right' }[event.key.length === 1 ? event.key.toLowerCase() : event.key];
      if (replay || !direction || !ready || pending || automatic || state.mode === 'running') return;
      event.preventDefault(); move(direction);
    });
    setSpeed('1');
    toolHint();
    controls();
    return { refresh, start, playReplay, pauseReplay, seekReplay, exitReplay, pause: () => interrupt('/api/pause'), reset: () => interrupt('/api/reset'), move, setSpeed,
      fire: (x, y) => editFire('/api/fire', { x, y }), fault,
      obstacle: (x, y) => editFire('/api/obstacle', { x, y }) };
  }

  if (typeof module !== 'undefined' && module.exports) module.exports = { validateState, drawMap, createViewer, createController, mapCell };
  if (typeof document !== 'undefined') createController(document, window.fetch.bind(window)).refresh();
}());
