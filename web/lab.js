'use strict';
const tasks = {
  '01': ['客流计数', 30, 1, '统计整张图片中的行人框。小目标较多时可以开启分块精检，对比两次结果。'],
  '02': ['车辆检测', 32, 1, '虚线框标出观察区。按车辆框底边中点计入区域，单张图不判断行驶速度或方向。'],
  '03': [
    '倒地观察',
    30,
    2,
    '按文件名自然排序。需同机位、同尺寸、等间隔图片，间隔不超过 5 秒。分数表示人体检测置信度，不代表倒地概率。',
  ],
  '04': [
    '近身交互',
    30,
    0.5,
    '按文件名自然排序。请用同机位连续图片，间隔不超过 1.6 秒。单张图不判定交互，分数仅表示人体检测置信度。',
  ],
  '05': [
    '聚集趋势',
    30,
    10,
    '虚线框标出观察区。按文件名自然排序，请使用同机位等间隔图组，间隔不超过 40 秒。',
  ],
  '06': ['物品复核', 40, 1, '通用模型会将餐具等日常物品列为候选。请结合原图核对，小目标可尝试分块精检。'],
};
let task = '01',
  items = [],
  frames = [],
  current = 0,
  sid = '',
  sample = true,
  working = false,
  failure = '',
  committing = false;
const countText = (n) => String(n).padStart(2, '0');
const sequence = () => ['03', '04', '05'].includes(task);
const fileTitle = (i) => (sample ? tasks[task][0] + ' · ' + countText(i + 1) : items[i].name);

function meta(r) {
  const c = r.config;
  return (
    r.model +
    ' · ' +
    (c.precise ? '分块精检' : '整图检测') +
    ' · 阈值 ' +
    c.confidence.toFixed(2) +
    (['03', '04', '05'].includes(c.module) ? ' · 每 ' + c.interval + ' 秒一张' : '') +
    ' · ' +
    r.ms +
    ' ms'
  );
}
// Frame and labels use the very same viewBox, including on portrait images.
function evidence(src, r) {
  if (!r) return '<img src="' + esc(src) + '" alt="待查看图片">';
  const w = 1200,
    h = (1200 * r.height) / r.width,
    u = Math.max(w, h) / 1200;
  const roi = r.roi
    ? '<polygon class="roi" points="' + r.roi.map(([x, y]) => x * w + ',' + y * h).join(' ') + '"/>'
    : '';
  const rects = r.boxes
    .map(({ box, label, score, hot }) => {
      const [x, y, x2, y2] = box,
        color = hot ? '#ff973d' : '#53ffe4';
      const text = label + ' ' + Math.round(score * 100) + '%';
      const font = (r.boxes.length > 18 ? 13 : 17) * u;
      const width = Array.from(text).reduce(
        (n, c) => n + font * (c.charCodeAt(0) > 255 ? 1 : 0.61),
        font * 0.9,
      );
      const top = y * h > font * 1.5 ? y * h - font * 1.5 : y * h;
      return `<g class="mark"><title>${esc(text)}</title>
     <rect x="${x * w}" y="${y * h}" width="${(x2 - x) * w}" height="${(y2 - y) * h}" stroke="${color}" fill="none" stroke-width="${3 * u}"/>
     <g transform="translate(${Math.max(0, Math.min(x * w, w - width))} ${top})"><rect width="${width}" height="${font * 1.5}" fill="${hot ? '#b53807' : '#063e40'}" rx="${4 * u}" />
     <text x="${font * 0.4}" y="${font * 1.1}" font-size="${font}" font-weight="700" fill="#fff">${esc(text)}</text></g></g>`;
    })
    .join('');
  return `<svg class="evidence" role="img" aria-label="${esc(r.title)}" viewBox="0 0 ${w} ${h}"><image href="${esc(src)}" width="100%" height="100%" preserveAspectRatio="none"/><g class="marks">${roi}${rects}</g></svg>`;
}
function zoom(src, r, name) {
  modal(
    '证据预览 · ' + name,
    '<div id="zoomFrame">' +
      evidence(src, r) +
      '</div>' +
      (r
        ? '<div class="bar" id="zoomBar"><button id="toggleMarks">隐藏标注</button><button id="twice">放大 2×</button><span>' +
          esc(meta(r)) +
          '</span></div>'
        : ''),
    true,
  );
  if (!r) return;
  click('toggleMarks', () => {
    const marks = $('body').querySelector('.marks');
    txt('toggleMarks', marks.classList.toggle('hideMarks') ? '显示标注' : '隐藏标注');
  });
  click('twice', () => {
    const el = $('zoomFrame'),
      wide = el.classList.toggle('wide');
    txt('twice', wide ? '适应窗口' : '放大 2×');
    el.scrollTo((el.scrollWidth - el.clientWidth) / 2, (el.scrollHeight - el.clientHeight) / 2);
  });
}
function setTask(k) {
  if (working || committing) return;
  task = k;
  for (const btn of $('tasks').children) btn.setAttribute('aria-pressed', String(btn.dataset.key === task));
  const [name, score, interval, tip] = tasks[k];
  $('limitBox').hidden = k !== '01';
  $('limit').value = 10;
  $('timeBox').hidden = !sequence();
  $('interval').max = { '03': 5, '04': 1.6 }[k] || 40;
  $('dwellBox').hidden = !['03', '05'].includes(k);
  $('dwell').value = k === '05' ? 20 : 10;
  $('score').value = score;
  $('interval').value = interval;
  $('precise').checked = false;
  txt('network', ['03', '04'].includes(k) ? 'YOLOX-S + RTMPose-t' : 'YOLOX-S');
  txt('tip', tip + ' 单张不超过 20 MB，每组最多 24 张。');
  if (sample) return useSample();
  clearResult();
  renderFrame(0);
}
function release() {
  if (sid) api('drop', { id: sid }).catch(() => {});
  sid = '';
}
function clearResult() {
  release();
  frames = [];
  failure = '';
  txt('confidence', (Number($('score').value) / 100).toFixed(2));
  $('score').style.setProperty('--value', (+$('score').value - 5) / 0.9 + '%');
}
function setItems(next, isSample) {
  clearResult();
  if (!sample) items.forEach((f) => URL.revokeObjectURL(f.url));
  sample = isSample;
  items = next;
  current = 0;
  $('film').hidden = items.length < 2;
  $('film').innerHTML = items
    .map(
      (f, i) =>
        `<button aria-label="第 ${i + 1} 张" title="${esc(fileTitle(i))}"><img loading="lazy" decoding="async" alt=""><span>${countText(i + 1)}</span></button>`,
    )
    .join('');
  [...$('film').children].forEach(
    (b, i) =>
      (b.onclick = () => {
        if (!working) renderFrame(i);
      }),
  );
  lazyPreviews(next);
  $('overlay').checked = true;
  renderFrame(0);
}
function useSample() {
  if (working || committing) return;
  setItems(
    info.samples[task].map((name) => ({ url: '/demo/' + name })),
    true,
  );
  if ($('settings').reportValidity()) runAnalysis();
}
function importFiles(input) {
  if (working || committing || !input.length) return;
  const arr = [...input].sort((a, b) => a.name.localeCompare(b.name, 'zh-CN', { numeric: true }));
  if (
    arr.length > 24 ||
    arr.some((f) => !f.size || f.size > 20 * 1024 ** 2 || !/\.(jpe?g|png|webp)$/i.test(f.name)) ||
    arr.reduce((s, f) => s + f.size, 0) > 180 * 1024 ** 2
  )
    return toast('请选择 1–24 张 JPG、PNG、WebP，单张 ≤20 MB，合计 ≤180 MB');
  setItems(
    arr.map((file) => ({ file, name: file.name, url: URL.createObjectURL(file) })),
    false,
  );
  txt('explain', '已按文件名顺序载入 ' + items.length + ' 张图片。请核对任务和设置，点击“开始分析”。');
}
function renderFrame(i) {
  current = i;
  const r = frames[i],
    total = items.length,
    complete = frames.length === total && !working && !failure;
  const isSample = sample || !!r?.demo;
  $('origin').classList.toggle('example', isSample);
  txt('origin', isSample ? '内置样例' : '本机图片');
  txt('fileLabel', fileTitle(i));
  $('fileLabel').title = fileTitle(i);
  $('layer').innerHTML = evidence(items[i].url, r);
  txt('position', countText(i + 1) + ' / ' + countText(total));
  $('previous').disabled = working || i === 0;
  $('next').disabled = working || i + 1 >= total;
  $('previous').hidden = $('next').hidden = total === 1;
  const alerts = frames.filter((x) => x.alarm).length;
  txt(
    'progress',
    working ? '分析中 ' + frames.length + '/' + total : complete && total > 1 ? '触发 ' + alerts + ' 张' : '',
  );
  for (let j = 0; j < total; j++) {
    const b = $('film').children[j];
    b.classList.toggle('active', j === i);
    b.classList.toggle('hit', !!frames[j]?.alarm);
    b.disabled = working;
    if (j === i && total > 1)
      $('film').scrollLeft = Math.max(0, b.offsetLeft - $('film').clientWidth / 2 + b.clientWidth / 2);
  }
  $('state').className = failure || r?.alarm ? 'amber' : '';
  txt(
    'state',
    failure ? '未完成' : working ? '正在推理' : r?.alarm ? '触发规则' : r ? '未触发规则' : '待分析',
  );
  $('measure').innerHTML = r
    ? Object.entries(r.metrics)
        .map(([key, val]) => '<div><small>' + esc(key) + '</small><b>' + esc(val) + '</b></div>')
        .join('')
    : '';
  $('measure').hidden = !r;
  txt('summary', failure && !r ? '本次未完成' : r?.title || (working ? '正在执行本地推理' : '等待分析'));
  txt(
    'explain',
    (failure ? (r ? r.detail + ' ' : '') + failure : '') ||
      r?.detail ||
      (working ? '正在读取图片与模型…' : '设置已更新，请点击“开始分析”重新计算。'),
  );
  $('commit').disabled = $('export').disabled = !complete || committing;
  txt('commit', isSample ? '送至样例演练' : '送至本机复核');
  updateFrame(r, complete);
}
function lockControls(flag) {
  $('options').disabled = $('run').disabled = $('example').disabled = $('pick').disabled = flag;
  for (const b of $('tasks').children) b.disabled = flag;
}
async function runAnalysis() {
  if (working || committing || !items.length) return;
  clearResult();
  activeRun = new AbortController();
  working = true;
  lockControls(true);
  renderFrame(0);
  const cfg = {
    module: task,
    camera: $('camera').value,
    sample,
    total: items.length,
    precise: $('precise').checked,
    interval: +$('interval').value,
    limit: +$('limit').value,
    dwell: +$('dwell').value,
    confidence: +$('score').value / 100,
  };
  let index = 0;
  try {
    sid = (await api('batch', cfg)).id;
    for (; index < items.length; index++) {
      activeRun.signal.throwIfAborted();
      const resp = await fetch('/api/frame/' + sid + '/' + index, {
        signal: activeRun.signal,
        method: 'POST',
        headers: { 'X-Sentinel': '1' },
        body: sample ? '1' : items[index].file,
      });
      const r = await resp.json();
      if (!resp.ok) throw Error(r.error || '服务未响应');
      frames.push(r);
      renderFrame(index);
    }
    const first = frames.findIndex((x) => x.alarm);
    index = first >= 0 ? first : sequence() ? frames.length - 1 : 0;
  } catch (e) {
    failure =
      (e.name === 'AbortError'
        ? '已停止，保留 ' + frames.length + ' 张预览。'
        : '第 ' + (index + 1) + ' 张：' + e.message + '。') + ' 整组完成后才可送审。';
    if (e.name === 'AbortError') index = Math.max(0, frames.length - 1);
    release();
  } finally {
    activeRun = null;
    working = false;
    lockControls(false);
    renderFrame(Math.min(index, items.length - 1));
  }
}
function initLab() {
  new ResizeObserver(() => {
    const bar = $('film'),
      b = bar.children[current];
    if (b && bar.clientWidth)
      bar.scrollLeft = Math.max(0, b.offsetLeft - bar.clientWidth / 2 + b.clientWidth / 2);
  }).observe($('film'));
  $('tasks').innerHTML = Object.entries(tasks)
    .map(([key, t]) => `<button data-key="${key}">${icon(taskIcon[+key - 1])}${t[0]}</button>`)
    .join('');
  for (const b of $('tasks').children)
    b.onclick = () => {
      if (b.dataset.key !== task) setTask(b.dataset.key);
    };
  click('labTab', () => {
    stopGuide();
    $('desk').hidden = true;
    $('lab').hidden = false;
    for (const b of document.querySelectorAll('.nav')) b.classList.toggle('active', b.id === 'labTab');
    if (!items.length) setTask('01');
  });
  $('settings').onsubmit = (e) => {
    e.preventDefault();
    runAnalysis();
  };
  click('pick', () => $('uploads').click());
  $('uploads').onchange = (e) => {
    importFiles(e.target.files);
    e.target.value = '';
  };
  click('example', useSample);
  click('expand', () => zoom(items[current].url, frames[current], fileTitle(current)));
  click('previous', () => renderFrame(current - 1));
  click('next', () => renderFrame(current + 1));
  click('export', () =>
    download('天枢分析-' + task + '.json', JSON.stringify({ frames }, null, 2), 'application/json'),
  );
  click('commit', async () => {
    if (committing || working || !sid) return;
    committing = true;
    lockControls(true);
    $('commit').disabled = true;
    try {
      const saved = await api('commit', { id: sid, index: current });
      await openReview(saved);
    } catch (e) {
      toast(e.message);
    } finally {
      committing = false;
      lockControls(false);
      renderFrame(current);
    }
  });
  window.addEventListener('pagehide', (e) => {
    if (!e.persisted && sid)
      fetch('/api/drop', {
        method: 'POST',
        headers: { 'X-Sentinel': '1' },
        body: JSON.stringify({ id: sid }),
        keepalive: true,
      }).catch(() => {});
  });
  initView();
}
initialize().catch((e) => {
  toast('初始化失败：' + e.message);
  $('detail').innerHTML =
    '<div class="empty">请确认启动窗口仍在运行，然后刷新页面。<br><button id="reload">重新加载</button></div>';
  click('reload', () => location.reload());
});
