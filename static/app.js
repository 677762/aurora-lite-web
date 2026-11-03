/* Python owns the world. This viewer only renders validated GET snapshots. */
(function () {
  'use strict';
  const CELL = 40;
  const MODES = { idle: '待机', running: '巡检中', paused: '已暂停', complete: '已完成' };
  const integer = value => Number.isSafeInteger(value) && value >= 0;
  const object = value => value !== null && typeof value === 'object' && !Array.isArray(value);
  const point = value => Array.isArray(value) && value.length === 2 &&
    integer(value[0]) && value[0] < 18 && integer(value[1]) && value[1] < 12;

  function validateState(state) {
    const valid = object(state) && state.width === 18 && state.height === 12 &&
      integer(state.scene_id) && integer(state.steps) && point(state.robot) &&
      Object.hasOwn(MODES, state.mode) &&
      ['walls', 'obstacles', 'path'].every(key => Array.isArray(state[key]) && state[key].every(point)) &&
      Array.isArray(state.devices) && state.devices.every(item => object(item) &&
        typeof item.id === 'string' && typeof item.name === 'string' && point([item.x, item.y]) &&
        typeof item.fault === 'boolean' && typeof item.checked === 'boolean') &&
      Array.isArray(state.fires) && state.fires.every(item => object(item) &&
        typeof item.id === 'string' && point([item.x, item.y]) && typeof item.observed === 'boolean') &&
      ((state.target === null && state.target_kind === null) ||
        (typeof state.target === 'string' && ['device', 'fire'].includes(state.target_kind))) &&
      Array.isArray(state.logs) && Array.isArray(state.events);
    if (!valid) throw new Error('后端状态格式不正确');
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
        const x = fire.x * CELL + 20, y = fire.y * CELL + 20;
        ctx.beginPath(); ctx.moveTo(x, y - 17); ctx.lineTo(x + 17, y);
        ctx.lineTo(x, y + 17); ctx.lineTo(x - 17, y); ctx.closePath();
        ctx.fillStyle = fire.observed ? '#0e1c30' : '#8d302e'; ctx.fill();
        ctx.strokeStyle = '#ffb07c'; ctx.lineWidth = 2; ctx.stroke();
        ctx.fillStyle = '#fff1cf'; ctx.font = 'bold 18px sans-serif'; ctx.fillText('!', x, y);
      }
      const [rx, ry] = state.robot;
      // Keep the device ID at the top of the cell readable when co-located.
      ctx.beginPath(); ctx.arc(rx * CELL + 20, ry * CELL + 26, 11, 0, Math.PI * 2);
      ctx.fillStyle = '#69d8d1'; ctx.fill(); ctx.strokeStyle = '#061c28'; ctx.lineWidth = 2; ctx.stroke();
      ctx.fillStyle = '#061c28'; ctx.font = 'bold 13px sans-serif';
      ctx.fillText('R', rx * CELL + 20, ry * CELL + 26);
    } finally { ctx.restore(); }
  }

  function createViewer(doc, fetchState, { timeoutMs = 8000 } = {}) {
    const byId = id => doc.getElementById(id);
    const button = byId('refreshState');
    const canvas = byId('map');
    const ctx = canvas.getContext('2d');
    let inFlight = null;
    let hasSnapshot = false;

    function showError(message) {
      byId('notice').textContent = message + '，请重试。' + (hasSnapshot ? ' 当前显示上次成功快照，可能已过期。' : ' 尚无可用地图。');
      byId('previewNotice').textContent = hasSnapshot ? '连接异常：地图与状态保留上次快照，可能已过期。' : '未能读取后端状态，尚未显示场景。';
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
        card.append(title, detail); return card;
      });
      ctx.clearRect(0, 0, 720, 480); ctx.drawImage(buffer, 0, 0);
      byId('devices').replaceChildren(...cards);
      byId('mode').textContent = MODES[state.mode];
      byId('steps').textContent = String(state.steps);
      byId('checked').textContent = `${state.devices.filter(item => item.checked).length} / ${state.devices.length}`;
      byId('fireCount').textContent = String(state.fires.length);
      byId('target').textContent = state.target === null ? '无' : `${state.target_kind === 'fire' ? '火点' : '设备'} ${state.target}`;
      byId('fireAlert').hidden = state.fires.length === 0;
      byId('mapDescription').textContent = `机器人坐标 (${state.robot.join(', ')})；固定墙 ${state.walls.length} 格、障碍 ${state.obstacles.length} 格、火点 ${state.fires.length} 个。坐标从左上角 (0, 0) 起。火点始终禁行；已发观察事件不代表拍照成功或人工确认。`;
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
    button.addEventListener('click', refresh);
    return { refresh };
  }

  if (typeof module !== 'undefined' && module.exports) module.exports = { validateState, drawMap, createViewer };
  if (typeof document !== 'undefined') createViewer(document, window.fetch.bind(window)).refresh();
}());
