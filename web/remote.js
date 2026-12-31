'use strict';

(() => {
  let root, form, target, agent, project, prompt, minutes, due, submit, list, empty, budget, feedback, connection;
  let snapshot, timer, visible = false, generation = 0, writing = false, retry, notice;
  const cards = new Map();
  const labels = [];
  const states = {
    queued: ['Đang chờ', 'Queued'], running: ['Đang chạy', 'Running'],
    stopping: ['Đang dừng', 'Stopping'], cancelled: ['Đã hủy', 'Cancelled'],
    done: ['Hoàn tất', 'Done'], failed: ['Thất bại', 'Failed'], lost: ['Mất phiên', 'Lost']
  };
  const machines = {pc: 'PC', hub: 'CC Hub'};
  const agents = {codex: 'Codex', gemini: 'Gemini', claude: 'Claude'};
  const scheduleWindow = 30 * 86400;

  function node(tag, parent, cls) {
    const el = document.createElement(tag);
    if (cls) el.className = cls;
    if (parent) parent.append(el);
    return el;
  }

  function label(el, vi, en) {
    labels.push([el, vi, en]);
    el.textContent = t(vi, en);
    return el;
  }

  function field(parent, tag, vi, en) {
    const wrap = node('label', parent);
    label(node('span', wrap), vi, en);
    return node(tag, wrap);
  }

  function mount() {
    root = document.getElementById('remote-view');
    const header = node('header', root, 'rq-header');
    label(node('h1', header), 'Hàng đợi', 'Job queue');
    budget = node('p', header, 'rq-budget');
    form = node('form', root, 'rq-panel');
    label(node('h2', form), 'Tác vụ mới', 'New job');
    const fields = node('div', form, 'rq-fields');
    target = field(fields, 'select', 'Thiết bị', 'Target');
    agent = field(fields, 'select', 'Trợ lý', 'Agent');
    project = field(fields, 'select', 'Dự án', 'Project');
    prompt = field(form, 'textarea', 'Yêu cầu', 'Prompt');
    prompt.required = true;
    prompt.maxLength = 4000;
    prompt.rows = 3;
    form.append(document.getElementById('context-picker'));
    label(node('small', form), 'Ghi chú đã chọn sẽ gửi cùng yêu cầu. Tổng tối đa 4.000 ký tự.',
      'Selected notes go to the worker with the prompt. 4,000 characters total.');
    project.onchange = () => renderControls();
    const limits = node('div', form, 'rq-limits');
    due = field(limits, 'input', 'Giờ địa phương (để trống để chạy ngay)', 'Local start (leave blank for now)');
    due.type = 'datetime-local';
    minutes = field(limits, 'input', 'Giới hạn chạy (phút)', 'Runtime limit (min)');
    Object.assign(minutes, {type: 'number', min: '1', max: '60', step: '1', value: '5', required: true});
    submit = label(node('button', form, 'rq-submit'), 'Thêm vào hàng đợi', 'Queue job');
    submit.type = 'submit';
    feedback = node('p', root, 'rq-message');
    feedback.setAttribute('role', 'status');
    label(node('h2', root, 'rq-history'), 'Tác vụ', 'Jobs');
    connection = node('p', root, 'rq-message');
    connection.setAttribute('role', 'status');
    empty = label(node('p', root, 'rq-empty'), 'Chưa có tác vụ.', 'No jobs yet.');
    list = node('div', root, 'rq-list');
    form.oninput = () => {
      due.setCustomValidity('');
      prompt.setCustomValidity('');
      notice = null;
      feedback.textContent = '';
    };
    target.onchange = () => renderControls();
    form.onsubmit = create;
  }

  function options(select, items, preferred) {
    const prior = select.value;
    const changed = items.length !== select.options.length || items.some(([value, name, disabled], i) => {
      const opt = select.options[i];
      return opt.value !== value || opt.textContent !== name || opt.disabled !== !!disabled;
    });
    if (!changed) return;
    select.replaceChildren();
    for (const [value, name, disabled] of items) {
      const opt = node('option', select);
      opt.value = value;
      opt.textContent = name;
      opt.disabled = !!disabled;
    }
    const usable = items.filter(item => !item[2]).map(item => item[0]);
    select.value = usable.includes(prior) ? prior : usable.includes(preferred) ? preferred : usable[0] || '';
  }

  function renderControls() {
    const targets = snapshot?.targets;
    options(target, targets ? Object.entries(machines).map(([id, name]) => {
      const machine = targets[id];
      const status = !machine.enabled ? t('Chưa bật', 'Disabled') :
        machine.online ? t('Trực tuyến', 'Online') : t('Ngoại tuyến', 'Offline');
      return [id, name + ' - ' + status, !machine.enabled];
    }) : []);
    const machine = targets?.[target.value];
    options(agent, (machine?.agents || []).map(id => [id, agents[id]]));
    options(project, (machine?.projects || []).map(id => [id, id]), 'scratch');
    const selection = JSON.stringify([target.value, project.value, machine?.projects]);
    if (machine && form.dataset.selection !== selection) {
      form.dataset.selection = selection;
      window.inventoryUI.reset();
      window.inventoryUI.picker(project.value, machine.projects.map(id => ({id, name:id})));
    }
    for (const el of [target, agent, project]) el.disabled = writing || !el.value;
    for (const el of [prompt, due, minutes]) el.disabled = writing;
    submit.disabled = writing || !machine?.enabled || !agent.value || !project.value;
    budget.textContent = snapshot ?
      t('Phút đã giữ chỗ hôm nay (UTC)', 'Minutes reserved today (UTC)') + ' · ' +
      snapshot.budget.used + ' / ' + snapshot.budget.limit : '';
    feedback.textContent = notice ? t(...notice.message) + (notice.detail || '') :
      targets && !target.value ? t('Chưa bật thiết bị nào.', 'No targets enabled.') :
      machine && (!agent.value || !project.value) ? t('Thiếu trợ lý hoặc dự án.', 'No agent or project available.') : '';
  }

  function makeCard(id) {
    const card = node('article', null, 'rq-card');
    const top = node('div', card, 'rq-top');
    const route = node('span', top);
    const status = node('span', top, 'rq-state');
    const title = node('h3', card);
    const meta = node('p', card, 'rq-meta');
    const details = node('details', card);
    const summary = node('summary', details);
    const link = node('a', details, 'rq-link');
    link.target = '_blank';
    link.rel = 'noopener noreferrer';
    const output = node('pre', details);
    const usage = node('p', details, 'rq-meta');
    const keep = node('button', details, 'rq-link');
    keep.type = 'button';
    const stop = node('button', card, 'rq-stop');
    stop.type = 'button';
    stop.onclick = () => mutate({action: 'cancel', id});
    return {card, route, status, title, meta, summary, link, output, usage, stop, keep};
  }

  function renderJobs() {
    empty.hidden = !snapshot || !!snapshot.jobs.length;
    if (!snapshot) return;
    const locale = t('vi-VN', 'en-US');
    const date = new Intl.DateTimeFormat(locale, {dateStyle: 'short', timeStyle: 'short'});
    const cost = new Intl.NumberFormat(locale, {style: 'currency', currency: 'USD', maximumFractionDigits: 8});
    const ids = new Set();
    let position = 0;
    for (const job of snapshot.jobs) {
      ids.add(job.id);
      const row = cards.get(job.id) || makeCard(job.id);
      cards.set(job.id, row);
      if (list.children[position] !== row.card) list.insertBefore(row.card, list.children[position] || null);
      position++;
      row.route.textContent = [machines[job.target], agents[job.agent], job.project].join(' / ');
      row.title.textContent = job.prompt;
      row.status.textContent = t(...states[job.status]);
      row.status.dataset.status = job.status;
      row.meta.textContent = (job.due ? t('Đã lên lịch', 'Scheduled') : t('Đã tạo', 'Created')) + ' ' +
        date.format((job.due || job.created) * 1000) + ' · ' + job.minutes + ' ' + t('phút tối đa', 'min limit');
      row.summary.textContent = t('Đầu ra và chi phí', 'Output and cost');
      const url = job.output.split('\n', 1)[0];
      row.link.hidden = job.target !== 'hub' || !/^https:\/\/cc\.khoindq\.com\/#\/s\/[A-Za-z0-9_]{1,128}$/.test(url);
      if (!row.link.hidden) {
        row.link.href = url;
        row.link.textContent = t('Mở phiên CC Hub', 'Open CC Hub session');
      }
      const content = job.output || t('Chưa có đầu ra.', 'No output yet.');
      if (row.output.textContent !== content) {
        const end = row.output.scrollHeight - row.output.clientHeight - row.output.scrollTop < 4;
        row.output.textContent = content;
        if (end) row.output.scrollTop = row.output.scrollHeight;
      }
      const unknown = t('chưa rõ', 'unknown');
      const parts = ['Tokens: ' + (job.tokens?.toLocaleString(locale) ?? unknown)];
      if (job.usage) {
        const {input, cached, output} = job.usage;
        parts.push(input.toLocaleString(locale) + t(' vào', ' input') +
          (cached == null ? '' : ' (' + cached.toLocaleString(locale) + t(' từ cache)', ' cached)')),
          output.toLocaleString(locale) + t(' ra', ' output'));
      }
      parts.push(t('Chi phí', 'Cost') + ': ' + (job.usd == null ? unknown : cost.format(job.usd)));
      row.usage.textContent = parts.join(' · ');
      row.keep.hidden = job.status !== 'done' || !job.output.trim();
      row.keep.textContent = t('Đề xuất ghi chú', 'Propose note');
      row.keep.onclick = () => window.inventoryUI.suggest(job.output, 'Job ' + job.id, job.project);
      row.stop.hidden = !['queued', 'running'].includes(job.status);
      row.stop.disabled = writing;
      row.stop.textContent = job.status === 'queued' ? t('Hủy tác vụ', 'Cancel job') : t('Dừng tác vụ', 'Stop job');
    }
    for (const [id, row] of cards) {
      if (!ids.has(id)) {
        row.card.remove();
        cards.delete(id);
      }
    }
  }

  function render() {
    renderControls();
    renderJobs();
  }

  function create(event) {
    event.preventDefault();
    if (submit.disabled) return;
    const start = due.value ? Math.floor(new Date(due.value).getTime() / 1000) : 0;
    const now = Math.floor(Date.now() / 1000);
    if (due.value && (!Number.isInteger(start) || start <= now || start > now + scheduleWindow)) {
      due.setCustomValidity(t('Chọn thời điểm trong 30 ngày tới.', 'Choose a time within the next 30 days.'));
    }
    if (!prompt.value.trim()) prompt.setCustomValidity(t('Nhập yêu cầu.', 'Enter a prompt.'));
    if (!form.reportValidity()) return;
    const payload = {action: 'create', target: target.value, agent: agent.value, project: project.value,
      prompt: prompt.value.trim(), notes: window.inventoryUI.ids(), due: start, minutes: Number(minutes.value)};
    const key = JSON.stringify(payload);
    if (retry?.key !== key) {
      const bytes = crypto.getRandomValues(new Uint8Array(16));
      retry = {key, id: Array.from(bytes, byte => byte.toString(16).padStart(2, '0')).join('')};
    }
    mutate({...payload, id: retry.id});
  }

  function schedule(delay) {
    clearTimeout(timer);
    if (visible && !writing) timer = setTimeout(refresh, delay);
  }

  async function refresh() {
    if (!visible || writing) return;
    const request = ++generation;
    try {
      const data = await api('/api/jobs', {action: 'list'});
      if (request !== generation) return;
      snapshot = data;
      connection.textContent = '';
      render();
      schedule(data.jobs.some(job => ['queued', 'running', 'stopping'].includes(job.status)) ? 3000 : 10000);
    } catch (error) {
      if (request !== generation) return;
      connection.textContent = t('Chưa cập nhật được. Đang thử lại.', 'Could not refresh. Retrying.') + ' ' + error.message;
      schedule(8000);
    }
  }

  async function mutate(payload) {
    if (writing) return;
    writing = true;
    generation++;
    clearTimeout(timer);
    notice = null;
    render();
    try {
      snapshot = await api('/api/jobs', payload);
      if (payload.action === 'create') {
        window.inventoryUI.reset();
        prompt.value = due.value = '';
        retry = null;
        notice = {message: ['Đã thêm tác vụ.', 'Job queued.']};
      } else {
        notice = {message: ['Đã gửi yêu cầu dừng.', 'Stop requested.']};
      }
      connection.textContent = '';
    } catch (error) {
      notice = {message: ['Chưa xác nhận được yêu cầu. ', 'Request unconfirmed. '], detail: error.message};
    } finally {
      writing = false;
      if (visible) {
        render();
        schedule(0);
      }
    }
  }

  function translate() {
    for (const [el, vi, en] of labels) el.textContent = t(vi, en);
    connection.textContent = '';
    render();
  }
  const language = new MutationObserver(translate);
  window.remote = {
    open() {
      if (!root) mount();
      if (visible) return;
      visible = true;
      root.hidden = false;
      translate();
      language.observe(document.documentElement, {attributes: true, attributeFilter: ['lang']});
      if (!snapshot) connection.textContent = t('Đang tải...', 'Loading...');
      refresh();
    },
    close() {
      visible = false;
      generation++;
      clearTimeout(timer);
      language.disconnect();
      if (root) root.hidden = true;
    }
  };
})();
