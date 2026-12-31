'use strict';
(() => {
  const node = id => document.getElementById(id);
  let token = location.hash.slice(1), timer, busy = false;
  history.replaceState(null, '', '/');
  window.addEventListener('hashchange', () => {
    if (location.hash) location.reload();
  });
  const labels = {running:'Đang chạy', paused:'Tạm dừng', stopping:'Đang dừng', closed:'Đã ngắt'};
  const actions = ['pause', 'resume', 'stop', 'disconnect'];
  function end(text) {
    token = '';
    clearTimeout(timer);
    actions.forEach(id => { node(id).hidden = true; });
    node('state').textContent = text;
    node('notice').textContent = 'Quét mã mới trên Mac để kết nối lại.';
  }
  async function run(action) {
    if (!token || busy) return;
    if (action === 'stop' && !confirm('Dừng hẳn việc này trên Mac?')) return;
    clearTimeout(timer);
    busy = true;
    actions.forEach(id => { node(id).disabled = true; });
    try {
      const res = await fetch('/control', {method:'POST', credentials:'omit', redirect:'error',
        headers:{'Content-Type':'application/json'}, body:JSON.stringify({token, action}), signal:AbortSignal.timeout(10000)});
      if (res.status === 403) return end('Phiên đã kết thúc hoặc hết quyền');
      if (!res.ok) throw Error();
      const job = await res.json();
      if (action === 'pair') token = job.token;
      if (job.status === 'closed') return end(labels.closed);
      node('name').textContent = job.agent + ' · ' + job.project;
      node('state').textContent = labels[job.status] || job.status;
      node('notice').textContent = 'Chỉ điều khiển phiên này. Yêu cầu đã gửi đến model vẫn có thể chạy.';
      node('pause').hidden = job.status !== 'running';
      node('resume').hidden = job.status !== 'paused';
      node('stop').hidden = !['running', 'paused'].includes(job.status);
      node('disconnect').hidden = false;
    } catch {
      if (action === 'pair') return end('Không ghép đôi được');
      node('notice').textContent = 'Chưa xác nhận được trạng thái. Đang kết nối lại...';
      for (const id of actions) node(id).hidden = true;
    } finally {
      busy = false;
      actions.forEach(id => { node(id).disabled = false; });
      if (token && !document.hidden) timer = setTimeout(() => run('view'), 3000);
    }
  }
  for (const id of actions) node(id).onclick = () => run(id);
  document.onvisibilitychange = () => document.hidden ? clearTimeout(timer) : run('view');
  if (/^[A-Za-z0-9_-]{43}$/.test(token)) run('pair');
  else end('Cần mã ghép đôi');
})();
