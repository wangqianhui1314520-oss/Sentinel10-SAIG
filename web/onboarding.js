'use strict';
// The guide has its own session. Only the explicit exercise button writes sample
// events; review actions always use the same manual form as the real queue.
const preference = {
  read(key, fallback = '') {
    try {
      return localStorage.getItem('sentinel10.' + key) ?? fallback;
    } catch {
      return fallback;
    }
  },
  write(key, value) {
    try {
      localStorage.setItem('sentinel10.' + key, value);
    } catch {}
  },
};
let tour = null;

function showGuide() {
  $('guideError').hidden = true;
  $('welcome').showModal();
}
function stopGuide() {
  tour = null;
  $('coach').hidden = true;
  document.querySelectorAll('.cue').forEach((el) => el.classList.remove('cue'));
}
function initGuide() {
  click('guide', showGuide);
  click('stepStop', stopGuide);
  click('skipGuide', () => {
    $('welcome').close();
    stopGuide();
  });
  $('welcome').addEventListener('cancel', (event) => {
    if ($('startGuide').disabled) event.preventDefault();
  });
  $('welcome').addEventListener('close', () => preference.write('guide.v1', 'seen'));
  click('startGuide', startExercise);
  if (!preference.read('guide.v1')) showGuide();
}
async function startExercise() {
  if ($('startGuide').disabled) return;
  $('startGuide').disabled = $('skipGuide').disabled = true;
  $('guideError').hidden = true;
  try {
    stopGuide();
    const first = await api('exercise', {});
    const ok = await showDesk(false, first.id, { source: true, day: first.day, focusNew: true });
    if (!ok || !rows.some((r) => r.id === first.id && r.origin === '模拟提示'))
      throw Error('请刷新后重新打开演练。');
    tour = { id: first.id, day: first.day, located: false, previewed: false };
    $('welcome').close();
    updateGuide();
    window.scrollTo(0, 0);
  } catch (e) {
    txt('guideError', e instanceof TypeError ? '无法连接本机服务，请检查启动窗口。' : e.message);
    $('guideError').hidden = false;
  } finally {
    $('startGuide').disabled = $('skipGuide').disabled = false;
  }
}
function nudgeGuide() {
  if (tour && !$('coach').hidden) $('coach').scrollIntoView({ block: 'nearest' });
}
function cue(step, title, tip, button, act, target) {
  document.querySelectorAll('.cue').forEach((el) => el.classList.remove('cue'));
  $('coach').hidden = false;
  txt('stepIndex', step + ' / 4');
  txt('stepTitle', title);
  txt('stepTip', tip);
  txt('stepNext', button);
  click('stepNext', act);
  $('stepStop').hidden = step === 4 && isDaily;
  if (target) document.querySelector(target)?.classList.add('cue');
}
function locateExample() {
  if (!tour || !demo || report.day !== tour.day) return stopGuide();
  reset();
  filterCam = 'A';
  selected = tour.id;
  tour.located = true;
  render();
  nudgeGuide();
}
function previewed(r) {
  if (tour?.id !== r.id) return;
  tour.located = tour.previewed = true;
  updateGuide();
  $('modal').addEventListener('close', nudgeGuide, { once: true });
}
function updateGuide() {
  if (!tour) return;
  const row = rows.find((r) => r.id === tour.id && r.origin === '模拟提示');
  if (!demo || tour.day !== report?.day || !row || $('desk').hidden) return stopGuide();
  const closed = ['已处置', '误报'].includes(row.status);
  if (isDaily) {
    if (!closed)
      return cue(
        4,
        '日报会随复核进度更新',
        '这条提示还未办结。回到工作台可以继续核对，或退出引导。',
        '继续复核',
        () => showDesk(false, tour.id, { focusNew: true }),
        '#home',
      );
    return cue(
      4,
      '演练完成 · 日报已更新',
      '东门提示已计入“' + row.status + '”。明细 CSV 和审计 JSON 都含操作记录，本机接收不受影响。',
      '完成引导',
      stopGuide,
      '#report .buttons',
    );
  }
  if (!tour.located || selected !== row.id) {
    return cue(
      1,
      '找到东门的提示',
      '点地图上的 A 东门，看看提示列表和证据截图如何同步切换。',
      '定位东门',
      locateExample,
      '[data-cam="A"]',
    );
  }
  if (!tour.previewed) {
    return cue(
      2,
      '核对提示与截图',
      '打开东门截图，核对画面人数与提示内容。演练数据是模拟提示，不是模型判定。',
      '查看截图',
      () => $('photo').click(),
      '#photo',
    );
  }
  if (row.status === '待复核') {
    return cue(
      3,
      '写下你的判断',
      '核对无误可点“确认”，不符可选“误报”。填写值班代号和依据，保存后才会改变状态。',
      '确认并填写依据',
      () => $('confirm').click(),
      '#record .actions',
    );
  }
  if (row.status === '已确认') {
    return cue(
      3,
      '补充处置记录',
      '已确认不代表已处置。按演练情境说明后续措施，例如“模拟疏导后复查，通道已恢复”。',
      '登记已处置',
      () => $('done').click(),
      '#done',
    );
  }
  return cue(
    4,
    '查看自动生成的日报',
    '这条提示已标为“' + row.status + '”。下方操作记录可追溯每一步，日报按接收日期统计。',
    '查看日报',
    () => $('daily').click(),
    '#daily',
  );
}
