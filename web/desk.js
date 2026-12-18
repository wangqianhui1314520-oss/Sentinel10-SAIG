'use strict';
const $ = (k) => document.getElementById(k),
  txt = (k, v) => ($(k).textContent = v),
  click = (k, fn) => ($(k).onclick = fn);
const names = { A: '东门', B: '西门', C: '广场', D: '路口' },
  locations = { A: [75, 15], B: [17, 48], C: [42, 23], D: [57, 47] };
const esc = (v) =>
  String(v ?? '').replace(
    /[<>&"']/g,
    (k) => ({ '<': '&lt;', '>': '&gt;', '&': '&amp;', '"': '&quot;', "'": '&#39;' })[k],
  );
const tones = {
  全部状态: 'var(--muted)',
  待复核: 'var(--amber)',
  已确认: 'var(--a)',
  误报: 'var(--violet)',
  已处置: 'var(--ok)',
};
let info,
  rows = [],
  report,
  selected,
  filterCam = '',
  demo = false,
  isDaily = false,
  toastTimer;
const photo = (r) => '/api/photo/' + r.id;
const statusTag = (s) => `<span class="status" style="--tone:${tones[s]}">${s}</span>`;
function toast(msg) {
  txt('toast', msg);
  $('toast').hidden = false;
  clearTimeout(toastTimer);
  toastTimer = setTimeout(() => ($('toast').hidden = true), 4800);
}
async function api(key, body) {
  let req = await fetch(
    '/api/' + key,
    body ? { method: 'POST', headers: { 'X-Sentinel': '1' }, body: JSON.stringify(body) } : {},
  );
  let r = await req.json();
  if (!req.ok) throw Error(r.error || '服务未响应');
  return r;
}
window.onunhandledrejection = (e) => toast(e.reason.message);
function modal(title, html, large = false) {
  txt('dialogTitle', title);
  $('body').innerHTML = html;
  $('modal').classList.toggle('large', large);
  $('modal').showModal();
}
function download(name, data, type) {
  let a = document.createElement('a');
  a.href = URL.createObjectURL(new Blob([data], { type }));
  a.download = name;
  a.click();
  setTimeout(() => URL.revokeObjectURL(a.href), 5000);
}
function reset() {
  filterCam = '';
  $('kind').value = '';
  $('filter').selectedIndex = 0;
  selected = null;
}
let loads = 0;
function deskLoading(busy) {
  $('desk').setAttribute('aria-busy', String(busy));
  for (const id of ['cards', 'workspace', 'report']) $(id).inert = busy;
  for (const el of document.querySelectorAll('#report .buttons button,#refresh,#day,#sim,#real'))
    el.disabled = busy;
  $('refresh').innerHTML = icon('refresh');
  $('refresh').classList.toggle('loading', busy);
  $('coach').inert = busy;
}
async function refresh(id, { source = demo, day = $('day').value || info?.day, focusNew = false } = {}) {
  if (!info) {
    toast('工作台尚未就绪，请稍后重试');
    return false;
  }
  const n = ++loads;
  deskLoading(true);
  $('deskFeedback')?.remove();
  try {
    const d = await api('data', { demo: +source, day });
    if (n !== loads) return false;
    // Commit one server snapshot; never relabel previous rows while switching queues.
    if (
      d.report?.day !== day ||
      d.report.demo !== +source ||
      !Array.isArray(d.rows) ||
      d.rows.some((r) => r.demo !== +source || r.day !== day)
    )
      throw Error('返回数据与日期或来源不一致');
    const changed = report?.day !== day || demo !== !!source;
    if (focusNew) reset();
    if (changed || focusNew) {
      selected = null;
      $('list').scrollTop = 0;
    }
    rows = d.rows;
    report = d.report;
    demo = !!source;
    $('day').value = day;
    preference.write('source', demo ? 'sample' : 'local');
    selected = id ?? selected;
    $('cards').hidden = false;
    render();
    return true;
  } catch (e) {
    if (n !== loads) return false;
    $('day').value = report?.day || info.day;
    stopGuide();
    for (const name of ['workspace', 'report', 'cards']) $(name).hidden = true;
    const feedback = document.createElement('div');
    feedback.id = 'deskFeedback';
    feedback.className = 'empty';
    feedback.setAttribute('role', 'alert');
    feedback.textContent =
      day +
      ' · ' +
      (source ? '样例演练' : '本机接收') +
      ' 加载失败：' +
      (e instanceof TypeError ? '请检查本机服务' : e.message) +
      ' ';
    const retry = document.createElement('button');
    retry.textContent = '重新载入';
    retry.onclick = () => refresh(id, { source, day, focusNew });
    feedback.append(retry);
    $('cards').before(feedback);
    return false;
  } finally {
    if (n === loads) deskLoading(false);
  }
}
function filteredRows() {
  const status = $('filter').selectedIndex ? $('filter').value : '',
    kind = $('kind').value;
  return rows.filter(
    (r) =>
      (!filterCam || r.camera === filterCam) &&
      (!status || r.status === status) &&
      (!kind || r.kind === kind),
  );
}
function resetSelection() {
  selected = null;
  $('list').scrollTop = 0;
  render();
}
function selectRow(r) {
  selected = r?.id;
  for (const el of $('list').querySelectorAll('[data-event]')) {
    const active = Number(el.dataset.event) === selected;
    el.classList.toggle('active', active);
    el.setAttribute('aria-pressed', String(active));
  }
  for (const el of $('markers').children) {
    el.classList.toggle('on', el.dataset.cam === (r?.camera || filterCam));
    el.setAttribute('aria-pressed', String(el.dataset.cam === filterCam));
  }
  detail(r);
  updateGuide();
}
function drawQueue(list) {
  const size = 20;
  const page = Math.floor(
    Math.max(
      0,
      list.findIndex((r) => r.id === selected),
    ) / size,
  );
  const start = page * size,
    shown = list.slice(start, start + size);
  const chosen = shown.find((r) => r.id === selected) || shown[0];
  txt('count', `${filterCam ? names[filterCam] + ' · ' : ''}${list.length} 条`);
  $('list').innerHTML =
    shown
      .map(
        (r) =>
          `<button data-event="${r.id}"><img src="/api/thumb/${r.id}" loading="lazy" decoding="async" alt="截图"><div><strong>${esc(r.title)}</strong><small><span>${originOf(r)} · ${r.ts.slice(11)}</span><span>${names[r.camera]} · #${r.kind} ${info.modules[r.kind]}</span></small></div>${statusTag(r.status)}</button>`,
      )
      .join('') || '<div class="empty">当前条件下没有记录<br>可切换筛选条件、日期或数据来源。</div>';
  $('list').onclick = (e) => {
    const button = e.target.closest('button[data-event]');
    if (!button) return;
    const next = shown.find((r) => r.id === Number(button.dataset.event));
    if (next && next.id !== selected) selectRow(next);
    if (innerWidth < 800) $('detail').scrollIntoView({ behavior: 'smooth' });
  };
  $('pager')?.remove();
  if (list.length > size) {
    const pager = document.createElement('div');
    pager.id = 'pager';
    pager.innerHTML = `<button ${page === 0 ? 'disabled' : ''}>上一页</button><span aria-live="polite">${page + 1} / ${Math.ceil(list.length / size)}</span><button ${start + size >= list.length ? 'disabled' : ''}>下一页</button>`;
    $('list').after(pager);
    const go = (offset) => {
      selected = list[start + offset].id;
      drawQueue(list);
      $('list').scrollTop = 0;
    };
    pager.firstElementChild.onclick = () => go(-size);
    pager.lastElementChild.onclick = () => go(size);
  }
  selectRow(chosen);
}
function render() {
  if (!report) return;
  $('sim').classList.toggle('marked', demo);
  $('real').classList.toggle('marked', !demo);
  $('sim').setAttribute('aria-pressed', String(demo));
  $('real').setAttribute('aria-pressed', String(!demo));
  $('workspace').hidden = isDaily;
  $('report').hidden = !isDaily;
  document.querySelector('#desk h1').textContent = isDaily ? '值班日报' : '复核工作台';
  $('cards').innerHTML = Object.entries({ 全部状态: report.total, ...report.states })
    .map(
      ([s, n]) =>
        `<button data-filter="${s}" style="--tone:${tones[s]}" class="${!isDaily && $('filter').value === s ? 'sel' : ''}"><span>${s === '全部状态' ? '当日接收' : s}</span><b>${String(n).padStart(2, '0')}</b></button>`,
    )
    .join('');
  for (let el of $('cards').children)
    el.onclick = () => {
      $('filter').value = el.dataset.filter;
      if (isDaily) {
        filterCam = '';
        $('kind').value = '';
        selected = null;
        $('list').scrollTop = 0;
        showDesk(false);
      } else resetSelection();
    };
  if (isDaily) {
    drawReport();
    updateGuide();
    return;
  }
  $('markers').innerHTML = Object.entries(names)
    .map(
      ([k, v]) =>
        `<button data-cam="${k}" style="left:${locations[k][0]}%;top:${locations[k][1]}%">${k} ${v} <b>${report.by_camera[k] || 0}</b></button>`,
    )
    .join('');
  for (let el of $('markers').children)
    el.onclick = () => {
      if (tour && !tour.located && el.dataset.cam === 'A') return locateExample();
      filterCam = filterCam === el.dataset.cam ? '' : el.dataset.cam;
      resetSelection();
    };
  drawQueue(filteredRows());
}
function originOf(r) {
  return ['模拟提示', '本机推理', '样例推理', '人工登记'].includes(r.origin)
    ? r.origin
    : r.inference
      ? r.demo
        ? '样例推理'
        : '本机推理'
      : '人工登记';
}
function detail(r) {
  if (!r) {
    const filtered = rows.length > 0;
    $('detail').innerHTML = `<div class="blank">
     <span>${icon(filtered ? 'target' : 'checklist')}</span>
     <h2>${filtered ? '没有符合条件的提示' : demo ? '这一天还没有演练记录' : '这一天还没有本机提示'}</h2>
     <p>${filtered ? '可清除点位、状态和来源筛选，查看当前队列。' : '可从图像分析送审，或点右上角“人工登记”。<br>第一次使用？用九个来源的模拟提示练习复核。'}</p>
     <div class="actions"><button class="primary" id="emptyAction">${filtered ? '清除筛选' : '新手引导'}</button>
      ${filtered ? '' : '<button id="tryLab">图像分析</button>'}</div></div>`;
    click('emptyAction', () => {
      if (filtered) {
        reset();
        render();
      } else showGuide();
    });
    if (!filtered) click('tryLab', () => $('labTab').click());
    return;
  }
  $('detail').innerHTML =
    `<div class="bar"><b>${icon('camera')}证据与复核</b><span>${originOf(r)} / #${String(r.id).padStart(4, '0')}</span><div class="space"></div>${statusTag(r.status)}</div>
 <button id="photo">${evidence(photo(r), r.inference)}<span>放大查看 ↗</span></button>
 <div id="record"><h2>${esc(r.title)}</h2><small>${r.ts.replace('T', ' ')} 接收　·　${r.camera} ${names[r.camera]}　·　#${r.kind} ${info.modules[r.kind]}</small>
 <p>${esc(r.note)}</p>${r.inference ? '<small>' + esc(meta(r.inference)) + '</small>' : ''}
 <div class="actions"><button id="confirm" class="primary" ${r.status === '待复核' ? '' : 'disabled'}>确认</button><button id="false" ${['待复核', '已确认'].includes(r.status) ? '' : 'disabled'}>误报</button><button id="done" ${r.status === '已确认' ? '' : 'disabled'}>已处置</button>${r.status !== '待复核' ? '<button id="reopen">重新复核</button>' : ''}</div></div>
 <div id="trail"><b>操作记录 · ${r.history.length}</b>${[...r.history]
   .reverse()
   .map(
     (h) =>
       `<div class="trail"><strong>${esc(h.operator)}　${h.status}</strong><time>${h.ts.replace('T', ' ')}</time><div>${esc(h.memo)}</div></div>`,
   )
   .join('')}</div>`;
  click('photo', () => {
    zoom(photo(r), r.inference, names[r.camera]);
    previewed(r);
  });
  for (let [el, s] of Object.entries({ confirm: '已确认', false: '误报', done: '已处置', reopen: '待复核' }))
    if ($(el)) click(el, () => act(r, s));
}
function act(r, s) {
  const example = tour?.id === r.id;
  const hint = example
    ? s === '已确认'
      ? '示例：逐一核对东门截图，可见 6 人。'
      : s === '已处置'
        ? '示例：模拟疏导后复查，通道已恢复。'
        : '请写下你的判断依据。'
    : '填写看过的细节与实际操作，不记录个人身份信息';
  modal(
    '记录操作 · ' + (s === '待复核' ? '重新复核' : s),
    `<p>${esc(r.title)} · #${r.id}</p><label>值班代号<input id="who" maxlength="30" value="${esc(preference.read('who', '值班席 01'))}"></label><label>复核依据 / 处置记录<textarea maxlength="320" rows="4" id="memo" placeholder="${hint}"></textarea></label><p id="error" role="alert"></p><button class="primary" id="submit">保存记录</button>`,
  );
  click('submit', async () => {
    const submit = $('submit'),
      who = $('who').value,
      memo = $('memo').value;
    if (!who.trim() || !memo.trim()) {
      txt('error', '请填写值班代号和复核依据');
      $(who.trim() ? 'memo' : 'who').focus();
      return;
    }
    const queue = filteredRows(),
      index = queue.findIndex((item) => item.id === r.id);
    const next =
      $('filter').selectedIndex && s !== $('filter').value ? queue[index + 1] || queue[index - 1] : r;
    try {
      submit.disabled = true;
      await api('review', {
        id: r.id,
        expected: r.status,
        revision: r.history.length,
        status: s,
        operator: who,
        memo,
      });
    } catch (e) {
      if ($('modal').open && submit === $('submit')) {
        txt('error', e.message);
        submit.disabled = false;
      } else toast(e.message);
      return;
    }
    preference.write('who', who);
    if (submit === $('submit')) $('modal').close();
    if (report?.day === r.day && +demo === r.demo) {
      const ok = await refresh(selected === r.id ? next?.id : selected);
      if (!ok) {
        toast('操作已记录，请重新载入核对');
        return;
      }
    }
    if (tour) nudgeGuide();
    else toast('操作已记录，日报已更新');
  });
}
function drawReport() {
  const r = report,
    snapshot = rows,
    source = r.demo ? '样例演练' : '本机接收',
    suffix = source + '-' + r.day;
  function bars(counts, titles) {
    return Object.entries(titles)
      .map(([k, n]) => {
        const count = counts[k] || 0,
          percent = (count * 100) / Math.max(1, r.total);
        return `<div class="stat"><b>${k} · ${n}</b><span class="stat-track" title="${percent.toFixed(1)}%"><i style="width:${percent}%"></i></span><strong class="stat-value">${count}</strong></div>`;
      })
      .join('');
  }
  $('report').innerHTML =
    `<div class="row"><h2>${r.day}　${demo ? '样例演练' : '本机接收'} · 交班摘要</h2><div class="space"></div><div class="buttons"><button id="download">明细 CSV</button> <button id="json">审计 JSON</button> <button id="print" class="primary">打印 / PDF</button></div></div>
 <p>按接收日期归档 · 自动更新于 ${r.updated.replace('T', ' ')}。共 ${r.total} 条，待复核 ${r.states['待复核']} 条，已确认待处置 ${r.states['已确认']} 条，误报 ${r.states['误报']} 条，已处置 ${r.states['已处置']} 条。${demo ? '仅限流程演练，未计入本机接收。' : ''}</p>
 <div class="pair"><div><b>来源统计</b>${bars(r.by_kind, info.modules)}</div><div><b>点位统计</b>${bars(r.by_camera, names)}</div></div>
 <table><thead><tr><th>接收时间</th><th>点位</th><th>提示</th><th>状态</th><th>最近操作</th></tr></thead><tbody>${rows.map((x) => `<tr><td>${x.ts.slice(11)}</td><td>${names[x.camera]}</td><td>${originOf(x)} · ${esc(x.title)}</td><td>${x.status}</td><td>${esc(x.history.at(-1).operator)}：${esc(x.history.at(-1).memo)}</td></tr>`).join('')}</tbody></table>`;
  click('print', () => print());
  click('json', () =>
    download(
      '复核审计-' + suffix + '.json',
      JSON.stringify({ report: r, rows: snapshot }, null, 2),
      'application/json',
    ),
  );
  click('download', () => {
    let cells = [
      [
        '演练',
        '编号',
        '来源',
        '生成方式',
        '模型',
        '规则触发',
        '接收时间',
        '点位',
        '提示',
        '操作时间',
        '代号',
        '状态',
        '说明',
      ],
      ...snapshot.flatMap((x) =>
        x.history.map((h) => [
          x.demo ? '是' : '否',
          x.id,
          x.kind,
          originOf(x),
          x.inference?.model || '',
          x.inference ? (x.inference.alarm ? '是' : '否') : '',
          x.ts,
          names[x.camera],
          x.title,
          h.ts,
          h.operator,
          h.status,
          h.memo,
        ]),
      ),
    ];
    download(
      '复核明细-' + suffix + '.csv',
      '\ufeff' +
        cells
          .map((line) =>
            line
              .map(
                (s) =>
                  '"' +
                  String(s)
                    .replace(/^\s*[=+@\-\t]/, "'$&")
                    .replaceAll('"', '""') +
                  '"',
              )
              .join(','),
          )
          .join('\r\n'),
      'text/csv',
    );
  });
}
async function openReview(r) {
  const ok = await showDesk(false, r.id, { source: !!r.demo, day: r.day, focusNew: true });
  toast(
    (r.duplicate ? '已合并重复记录' : '已送至' + (r.demo ? '样例演练' : '本机接收')) +
      ' · #' +
      r.id +
      (ok ? '' : '，请重新载入核对'),
  );
}
function create() {
  modal(
    '人工登记 · 不执行模型分析',
    `<label>来源<select id="source">${$('kind').innerHTML}</select></label><label>点位<select id="site">${Object.entries(
      names,
    )
      .map(([k, v]) => '<option value="' + k + '">' + k + ' · ' + v + '</option>')
      .join(
        '',
      )}</select></label><label>提示标题<input id="title" maxlength="70"></label><label>说明<textarea id="note" rows="3" maxlength="500"></textarea></label><label>合规静态截图（JPG / PNG / WebP）<input type="file" id="file" accept=".png,.jpg,.jpeg,.webp"></label><p id="error" role="alert"></p><button id="submit" class="primary">进入待复核队列</button>`,
  );
  $('source').value = '01';
  click('submit', async () => {
    try {
      let image;
      $('submit').disabled = true;
      if (!image) {
        let f = $('file').files[0];
        if (!f || f.size > 14 * 1024 * 1024) throw Error('请选择不超过14MB的静态截图');
        image = await new Promise((ok, no) => {
          let reader = new FileReader();
          reader.onload = () => ok(reader.result);
          reader.onerror = no;
          reader.readAsDataURL(f);
        });
      }
      let saved = await api('new', {
        module: $('source').value,
        camera: $('site').value,
        title: $('title').value,
        note: $('note').value,
        image,
      });
      $('modal').close();
      await openReview(saved);
    } catch (e) {
      if ($('error')) {
        txt('error', e.message);
        $('submit').disabled = false;
      } else toast(e.message);
    }
  });
}
async function showDesk(daily, id, options) {
  if (!info) {
    toast('工作台尚未就绪，请稍后重试');
    return false;
  }
  window.scrollTo(0, 0);
  isDaily = daily;
  $('lab').hidden = true;
  $('desk').hidden = false;
  $('labTab').classList.remove('active');
  $('home').classList.toggle('active', !daily);
  $('daily').classList.toggle('active', daily);
  document.querySelector('#desk h1').textContent = daily ? '值班日报' : '复核工作台';
  // A previously hidden panel can belong to a different snapshot.
  if (daily) $('workspace').hidden = true;
  else $('report').hidden = true;
  if (!report) $('workspace').hidden = $('report').hidden = true;
  return refresh(id, options);
}
click('sim', () => refresh(null, { source: true, focusNew: !demo }));
click('real', () => refresh(null, { source: false, focusNew: demo }));
click('home', () => showDesk(false));
click('daily', () => showDesk(true));
click('refresh', () => refresh());
click('all', () => {
  filterCam = '';
  resetSelection();
});
$('filter').onchange = $('kind').onchange = resetSelection;
$('day').onchange = () => refresh();
click('create', () => create());
click('close', () => $('modal').close());
function clock() {
  txt('clock', new Date().toLocaleTimeString('zh-CN', { hour12: false }));
}
async function initialize() {
  info = await api('info');
  $('day').value = info.day;
  document.title = info.title;
  for (let [k, v] of Object.entries(info.modules)) $('kind').add(new Option('#' + k + ' ' + v, k));
  clock();
  setInterval(clock, 1000);
  initLab();
  await showDesk(false, null, { source: preference.read('source') === 'sample' });
  initGuide();
}
