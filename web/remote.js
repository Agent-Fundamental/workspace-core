'use strict';

(() => {
  let root, form, target, agent, project, prompt, minutes, due, submit, list, empty, budget, feedback, connection;
  let snapshot, timer, visible = false, generation = 0, writing = false, retry, notice;
  let dotPanel, pairing, code, allow, access, dotStatus, review, lastReview, dotBusy = false, dotGeneration = 0;
  let duration, cap, removeLimit;
  let briefPanel, brief, unshare, briefNotice;
  const cards = new Map();
  const noteProjects = new Set();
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

  function mountDot() {
    dotPanel = node('details', root, 'rq-dot');
    label(node('summary', dotPanel), 'Kết nối Dot', 'Connect Dot');
    dotStatus = node('p', dotPanel, 'rq-message');
    dotStatus.setAttribute('role', 'status');
    pairing = node('form', dotPanel, 'rq-panel');
    label(node('small', pairing), 'Bảo Dot mở địa chỉ sau trong trình duyệt cloud.', 'Ask Dot to open this URL in its cloud browser.');
    node('code', pairing).textContent = location.origin + '/dot';
    code = field(pairing, 'input', 'Mã từ Dot', 'Code from Dot');
    Object.assign(code, {required: true, maxLength: 48, pattern: '[a-fA-F0-9]{48}', autocomplete: 'off'});
    label(node('small', pairing), 'Chọn dự án bên dưới. Dot thấy hoạt động, mức dùng và kết quả việc của nó.',
      'Select a project below. Dot sees activity, usage and results of its own jobs.');
    const fields = node('div', pairing, 'rq-fields');
    duration = field(fields, 'select', 'Thời hạn', 'Duration');
    allow = field(fields, 'select', 'Quyền', 'Permission');
    cap = field(fields, 'input', 'Phút mỗi việc', 'Minutes per job');
    Object.assign(cap, {type:'number', min:'1', max:'10', defaultValue:'5', required:true});
    duration.onchange = allow.onchange = renderControls;
    label(node('small', pairing), 'Kết nối 30 ngày không chia sẻ ghi chú. Các việc dùng chung số phút mỗi ngày.',
      '30-day access excludes notes. Jobs share the daily minutes budget.');
    label(node('button', pairing, 'rq-submit'), 'Ghép đôi', 'Pair');
    pairing.onsubmit = event => {
      event.preventDefault();
      const persistent = duration.value === 'long';
      const notes = persistent ? [] : window.inventoryUI.ids();
      const names = notes.length ? window.inventoryUI.selectedTitles().join(', ') : t('Không có ghi chú', 'No notes');
      const auto = cap.disabled ? null : {agent:allow.value, minutes:Number(cap.value)};
      const scope = [project.value, names, duration.selectedOptions[0].textContent, allow.selectedOptions[0].textContent];
      if (auto) scope.push(auto.minutes + t(' phút mỗi việc', ' min per job'));
      const uncapped = persistent && allow.value !== 'read';
      if (uncapped) scope.push(t('Không giới hạn số lượt mỗi ngày', 'No daily request count limit'));
      if (!project.value || !confirm(scope.join('\n'))) return;
      dotRequest({action:'link', code:code.value.toLowerCase(), project:project.value, notes,
        proposals:allow.value !== 'read', persistent, auto, uncapped});
    };
    access = node('div', dotPanel);
    access.hidden = true;
    review = node('div', access);
    briefPanel = node('details', access);
    label(node('summary', briefPanel), 'Hướng dẫn cho Dot', 'Dot brief');
    const editor = node('form', briefPanel, 'rq-panel');
    brief = field(editor, 'textarea', 'Hướng dẫn riêng cho kết nối này', 'Instructions for this pairing');
    Object.assign(brief, {rows: 5, required: true, autocomplete: 'off'});
    briefNotice = node('small', editor);
    briefNotice.setAttribute('role', 'status');
    briefNotice.hidden = true;
    label(node('small', editor), 'Dot đọc khi cần và có thể đưa nội dung vào việc gửi xuống PC. Thư viện vẫn riêng tư.',
      'Dot can request this text and include it in PC jobs. Your Library stays private.');
    const actions = node('div', editor);
    label(node('button', actions, 'rq-submit'), 'Chia sẻ', 'Share brief');
    unshare = label(node('button', actions, 'rq-stop'), 'Ngừng chia sẻ', 'Stop sharing');
    unshare.type = 'button';
    function share(text) {
      const warning = text ? t('Chia sẻ với Dot?', 'Share with Dot?') :
        t('Ngừng chia sẻ? Dot có thể đã lưu bản cũ.', 'Stop sharing? Dot may retain earlier copies.');
      if (!dotBusy && confirm([dotStatus.textContent, briefNotice.textContent, warning, text].filter(Boolean).join('\n\n'))) {
        dotRequest({action:'set_brief', id:access.dataset.id, revision:Number(brief.dataset.revision), brief:text});
      }
    }
    editor.onsubmit = event => {
      event.preventDefault();
      const text = brief.value.trim();
      if ([...text].length > 1200) {
        alert(t('Tối đa 1.200 ký tự.', 'Use at most 1,200 characters.'));
        brief.focus();
      } else if (text) share(text);
    };
    unshare.onclick = () => share('');
    removeLimit = label(node('button', access, 'rq-link'), 'Bỏ giới hạn lượt', 'Remove request limit');
    removeLimit.onclick = () => {
      const id = access.dataset.id;
      if (confirm(dotStatus.textContent + '\n\n' + t(
        'Bỏ giới hạn 8 lượt mỗi ngày cho kết nối này? Vẫn áp dụng giới hạn phút. Tải lại trang Dot sau khi xác nhận.',
        'Remove the daily eight-request limit for this pairing? Minute limits still apply. Reload the Dot page after confirming.'
      ))) dotRequest({action:'remove_limit', id});
    };
    const revoke = label(node('button', access, 'rq-link'), 'Ngắt kết nối', 'Revoke access');
    revoke.onclick = () => dotRequest({action:'revoke', id:access.dataset.id});
    dotPanel.ontoggle = () => { if (dotPanel.open) dotRequest(); };
  }

  async function dotRequest(payload = {action:'read'}) {
    if (dotBusy && payload.action !== 'revoke') return;
    const check = ++dotGeneration;
    dotBusy = payload.action !== 'read';
    briefPanel.inert = dotBusy;
    try {
      const state = await api('/api/dot', payload);
      if (check !== dotGeneration) return;
      if (payload.action === 'approve') schedule(0);
      if (payload.action === 'link') {
        pairing.reset();
        renderControls();
        window.inventoryUI.reset();
      }
      pairing.hidden = !!state.id;
      access.hidden = !state.id;
      briefPanel.hidden = !state.persistent;
      if (access.dataset.id !== state.id || brief.dataset.revision !== String(state.briefRev)) {
        const keep = state.id && access.dataset.id === state.id && (payload.action !== 'set_brief' || !payload.brief)
          && brief.value !== brief.defaultValue && brief.value !== state.brief;
        briefNotice.hidden = !keep;
        briefNotice.textContent = !keep ? '' : state.brief
          ? t('Bản chia sẻ đã đổi. Chia sẻ lại sẽ thay bản mới bằng nội dung đang soạn.',
            'The shared brief changed. Sharing this draft will replace the newer version.')
          : t('Đã ngừng chia sẻ. Bản nháp này chưa được chia sẻ.', 'Sharing stopped. This draft is private.');
        if (!keep) brief.value = state.brief || '';
        brief.defaultValue = state.brief || '';
        brief.dataset.revision = String(state.briefRev);
        unshare.hidden = !state.brief;
      }
      access.dataset.id = state.id || '';
      removeLimit.hidden = !(state.persistent && state.proposals && state.remaining != null);
      const policy = state.auto ? t('Tự duyệt', 'Auto-approve') + ' · PC / ' + agents[state.auto.agent] +
        ' · ' + state.auto.minutes + t(' phút mỗi việc', ' min per job') : state.proposals ? t('Duyệt từng việc', 'Review proposals') : t('Chỉ đọc', 'Read only');
      dotStatus.textContent = state.id ? state.project + ' · ' + policy +
        (state.brief ? t(' · Đã chia sẻ hướng dẫn', ' · Brief shared') : '') +
        (removeLimit.hidden ? '' : ' · ' + state.remaining + t('/8 lượt còn lại hôm nay (UTC)', '/8 left today (UTC)')) +
        ' · ' + t('đến ', 'until ') + new Date(state.until * 1000).toLocaleString() : '';
      const job = state.jobs?.find(j => j.status === 'pending');
      const route = state.routes?.[job?.agent];
      const key = [job?.id, document.documentElement.lang, route?.online].join(':');
      if (key === lastReview) return;
      lastReview = key;
      review.replaceChildren();
      if (!job) return;
      dotPanel.open = true;
      const card = node('article', review, 'rq-card');
      node('span', card, 'rq-top').textContent = [machines[job.target], agents[job.agent], job.project,
        job.minutes + ' min'].join(' / ');
      node('pre', card).textContent = job.prompt;
      node('p', card).textContent = t('Kết quả sẽ được chia sẻ với Dot.', 'Dot will see the result.');
      const run = node('button', card, 'rq-submit');
      run.textContent = t('Duyệt và gửi', 'Approve and send');
      run.disabled = !route || (job.target === 'hub' && !route.online);
      if (run.disabled) node('p', card).textContent = t('Đích chưa sẵn sàng.', 'Destination unavailable.');
      run.onclick = () => dotRequest({action:'approve', id:job.id});
      const reject = node('button', card, 'rq-stop');
      reject.textContent = t('Từ chối', 'Reject');
      reject.onclick = () => dotRequest({action:'reject', id:job.id});
    } catch (error) {
      if (check === dotGeneration) dotStatus.textContent = error.message;
    } finally {
      if (check === dotGeneration) briefPanel.inert = dotBusy = false;
    }
  }

  function mount() {
    root = document.getElementById('remote-view');
    const header = node('header', root, 'rq-header');
    label(node('h1', header), 'Hàng đợi', 'Job queue');
    budget = node('p', header, 'rq-budget');
    mountDot();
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
    const machinesForDot = Object.values(targets || {});
    const projects = targets ? [...new Set(['scratch', ...machinesForDot.flatMap(m => m.projects)])] : [];
    options(project, projects.map(id => [id, id]), 'scratch');
    const available = machine?.projects.includes(project.value);
    const canPropose = machinesForDot.some(m => m.enabled && m.agents.length && m.projects.includes(project.value));
    options(duration, [['short', t('30 phút', '30 minutes')], ['long', t('30 ngày', '30 days')]]);
    const permissions = [['read', t('Chỉ đọc', 'Read only')], ['review', t('Duyệt từng việc', 'Review each job'), !canPropose]];
    if (duration.value === 'long' && targets?.pc.enabled && targets.pc.projects.includes(project.value)) {
      for (const id of targets.pc.agents) permissions.push([id, t('Tự duyệt', 'Auto-approve') + ' · PC / ' + agents[id]]);
    }
    options(allow, permissions);
    cap.parentElement.hidden = cap.disabled = !agents[allow.value];
    noteProjects.clear();
    noteProjects.add('scratch');
    for (const m of machinesForDot) if (m.enabled) for (const id of m.projects) noteProjects.add(id);
    const selection = JSON.stringify([target.value, project.value, [...noteProjects]]);
    if (targets && form.dataset.selection !== selection) {
      form.dataset.selection = selection;
      window.inventoryUI.reset();
      window.inventoryUI.picker(project.value, [...noteProjects].map(id => ({id, name:id})));
    }
    for (const el of [target, agent, project]) el.disabled = writing || !el.value;
    for (const el of [prompt, due, minutes]) el.disabled = writing;
    submit.disabled = writing || !machine?.enabled || !agent.value || !available;
    budget.textContent = snapshot ?
      t('Phút đã giữ chỗ hôm nay (UTC)', 'Minutes reserved today (UTC)') + ' · ' +
      snapshot.budget.used + ' / ' + snapshot.budget.limit : '';
    feedback.textContent = notice ? t(...notice.message) + (notice.detail || '') :
      targets && !target.value ? t('Chưa bật thiết bị nào.', 'No targets enabled.') :
      machine && !available ? t('Dự án không có trên thiết bị này.', 'Project unavailable on this target.') :
      machine && !agent.value ? t('Thiếu trợ lý.', 'No agent available.') : '';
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
      row.keep.hidden = job.status !== 'done' || !job.output.trim() || !noteProjects.has(job.project);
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
      dotRequest();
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
