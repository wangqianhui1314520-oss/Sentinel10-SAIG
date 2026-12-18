'use strict';
let activeRun = null,
  focused = -1;
const taskIcon = ['users', 'car', 'heartbeat', 'hand-move', 'users-group', 'box'];
function updateOverlay() {
  $('layer').classList.toggle('plain', !$('overlay').checked);
}
function focusTarget(n) {
  focused = focused === n ? -1 : n;
  if (focused !== -1) {
    $('overlay').checked = true;
    updateOverlay();
  }
  for (const [i, b] of [...$('strip').children].entries())
    b.setAttribute('aria-pressed', String(i === focused));
  $('layer').classList.toggle('focused', focused !== -1);
  for (const [i, b] of [...$('layer').querySelectorAll('.mark')].entries())
    b.classList.toggle('chosen', i === focused);
  const box = frames[current]?.boxes[focused];
  txt(
    'targetInfo',
    box ? box.label + ' · ' + (box.score * 100).toFixed(1) + '%　再次点击取消' : '选择目标查看位置',
  );
}
function showTargets(r) {
  focused = -1;
  $('layer').classList.remove('focused');
  $('targets').hidden = !r?.boxes?.length;
  txt('targetInfo', '选择目标查看位置');
  if (!r?.boxes?.length) {
    $('strip').replaceChildren();
    return;
  }
  txt('targetCount', r.boxes.length + ' 个');
  const root = document.createDocumentFragment();
  r.boxes.forEach(({ box, label, score, hot }, n) => {
    const [x, y, x2, y2] = box,
      w = r.width,
      h = r.height;
    const btn = document.createElement('button');
    btn.setAttribute('aria-pressed', 'false');
    btn.title = label + ' · ' + (score * 100).toFixed(1) + '%';
    btn.innerHTML = `<svg viewBox="${x * w} ${y * h} ${(x2 - x) * w} ${(y2 - y) * h}" preserveAspectRatio="xMidYMid meet" aria-hidden="true"><image href="${esc(items[current].url)}" width="${w}" height="${h}"/></svg><span><small>${esc(label.split(' · ')[0])} ${countText(n + 1)}</small><b>${Math.round(score * 100)}%</b><i style="--score:${100 * score}%"></i></span>`;
    btn.classList.toggle('hit', hot);
    btn.onclick = () => focusTarget(n);
    root.append(btn);
  });
  $('strip').replaceChildren(root);
  $('strip').scrollLeft = 0;
}
async function lazyPreviews(group) {
  if (group.length < 2) return;
  for (const [i, f] of group.entries()) {
    if (group !== items) return;
    const el = $('film').children[i].querySelector('img');
    if (!f.file) {
      el.src = f.url;
      continue;
    }
    try {
      const bmp = await createImageBitmap(f.file, { resizeWidth: 176, resizeQuality: 'low' });
      if (group !== items) {
        bmp.close();
        return;
      }
      const canvas = document.createElement('canvas');
      canvas.width = 176;
      canvas.height = Math.min(320, bmp.height);
      canvas.getContext('2d').drawImage(bmp, 0, (canvas.height - bmp.height) / 2);
      bmp.close();
      el.src = canvas.toDataURL('image/jpeg', 0.78);
    } catch {
      el.alt = '待检查';
    }
  }
}
function updateFrame(r, complete) {
  updateOverlay();
  showTargets(r);
  const gauge = $('gauge');
  gauge.hidden = !r || task !== '01';
  if (!gauge.hidden) {
    const fraction = r.boxes.length / r.config.limit;
    gauge.firstElementChild.style.width = Math.min(100, fraction * 100) + '%';
    gauge.classList.toggle('hit', r.alarm);
    gauge.title = '人数 / 提示阈值：' + Math.round(fraction * 100) + '%';
  }
  $('dims').innerHTML = r
    ? icon('scan') + r.width + ' × ' + r.height + icon('clock') + '<span>' + r.ms + ' ms</span>'
    : '';
  $('run').innerHTML =
    icon(complete ? 'refresh' : 'player-play') +
    (working ? '正在分析…' : complete ? '重新分析' : failure ? '重新运行' : '开始分析');
  $('commit').insertAdjacentHTML('beforeend', icon('arrow-right'));
  $('cancel').hidden = !working;
}
function initView() {
  $('settings').oninput = () => {
    if (working || committing) return;
    const dirty = !!(sid || frames.length || failure);
    clearResult();
    if (dirty) renderFrame(current);
  };
  click('cancel', () => activeRun?.abort());
  $('overlay').onchange = updateOverlay;
  document.addEventListener('keydown', (e) => {
    if (
      $('lab').hidden ||
      $('modal').open ||
      working ||
      committing ||
      e.altKey ||
      e.ctrlKey ||
      e.metaKey ||
      e.shiftKey ||
      e.target.closest('input,select,textarea')
    )
      return;
    if (e.key === 'ArrowRight' && current + 1 < items.length) renderFrame(current + 1);
    if (e.key === 'ArrowLeft' && current > 0) renderFrame(current - 1);
  });
  $('stage').ondragover = (e) => {
    e.preventDefault();
    $('dragTip').hidden = false;
  };
  $('stage').ondragleave = () => ($('dragTip').hidden = true);
  $('stage').ondrop = (e) => {
    e.preventDefault();
    $('dragTip').hidden = true;
    importFiles(e.dataTransfer.files);
  };
}
