'use strict';

(() => {
  let root, form, target, agent, project, prompt, minutes, due, submit, list, empty, budget, feedback, connection;
  let snapshot, timer, visible = false, generation = 0, writing = false, retry, notice;
  let dotPanel, pairing, code, allow, access, dotStatus, review, lastReview, dotBusy = false, dotGeneration = 0;
  let sharePanel, shareStatus, unshare;
  let duration, cap, removeLimit, settingsSummary;
  let conversations, threadView, threadTitle, routeSummary, routeDetails, modeInfo, askButton, taskButton, planButton;
  let sessionList, sessionSummary;
  let selectedThread = null, filter = 'tasks', mode = 'ask', draftRoute, draftAfter;
  const activeStates = ['queued', 'running', 'stopping'];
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
    label(node('small', pairing), 'Kết nối 30 ngày bắt đầu với thư viện riêng tư. Các việc dùng chung số phút mỗi ngày.',
      '30-day access starts with a private Library. Jobs share the daily minutes budget.');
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
    sharePanel = node('details', access);
    label(node('summary', sharePanel), 'Thư viện cho Dot', 'Library for Dot');
    const shared = node('div', sharePanel, 'rq-panel');
    shareStatus = node('small', shared);
    label(node('small', shared), 'Dot đọc từng tệp khi cần và có thể dùng nội dung cho việc trên PC hoặc Hub. Bản cập nhật cần chia sẻ lại.',
      'Dot can read files on demand and include their contents in PC or Hub jobs. Share again to update the copy.');
    const actions = node('div', shared);
    const share = label(node('button', actions, 'rq-submit'), 'Chia sẻ bản hiện tại', 'Share current snapshot');
    unshare = label(node('button', actions, 'rq-stop'), 'Ngừng chia sẻ', 'Stop sharing');
    const scope = () => ({action:'share_library', id:access.dataset.id, revision:Number(sharePanel.dataset.revision)});
    share.onclick = async () => {
      const request = scope();
      const description = dotStatus.textContent;
      share.disabled = true;
      try {
        const {revision, files} = await api('/api/library', {action:'snapshot'});
        if (!revision) throw Error(t('Đồng bộ thư viện trước.', 'Sync your Library first.'));
        if (dotBusy || access.dataset.id !== request.id || Number(sharePanel.dataset.revision) !== request.revision) {
          throw Error(t('Kết nối đang thay đổi. Hãy kiểm tra rồi thử lại.', 'Pairing changed or busy. Check and retry.'));
        }
        const warning = t('Chia sẻ các tệp sau với Dot? Dot có thể dùng nội dung trong việc trên PC hoặc đề xuất gửi tới Hub.',
          'Share these files with Dot? Dot may use their contents in PC jobs or Hub proposals.');
        if (confirm([description, warning, ...Object.keys(files).sort()].join('\n'))) {
          await dotRequest({...request, snapshot:revision});
        }
      } catch (error) {
        if (access.dataset.id === request.id) shareStatus.textContent = error.message;
      } finally {
        share.disabled = false;
      }
    };
    unshare.onclick = () => {
      if (confirm(t('Ngừng chia sẻ? Dot có thể đã lưu bản cũ.', 'Stop sharing? Dot may retain earlier copies.'))) {
        dotRequest({...scope(), snapshot:0});
      }
    };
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
    sharePanel.inert = dotBusy;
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
      sharePanel.hidden = !state.persistent;
      sharePanel.dataset.revision = String(state.shareRev);
      shareStatus.textContent = state.sharedVersion ? 'v' + state.sharedVersion + ' · ' + state.sharedFiles.join(', ')
        : t('Chưa chia sẻ tệp nào.', 'No files shared.');
      unshare.hidden = !state.sharedVersion;
      access.dataset.id = state.id || '';
      removeLimit.hidden = !(state.persistent && state.proposals && state.remaining != null);
      const policy = state.auto ? t('Tự duyệt', 'Auto-approve') + ' · PC / ' + agents[state.auto.agent] +
        ' · ' + state.auto.minutes + t(' phút mỗi việc', ' min per job') : state.proposals ? t('Duyệt từng việc', 'Review proposals') : t('Chỉ đọc', 'Read only');
      dotStatus.textContent = state.id ? state.project + ' · ' + policy +
        (state.sharedVersion ? t(' · Đã chia sẻ thư viện', ' · Library shared') : '') +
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
      if (check === dotGeneration) sharePanel.inert = dotBusy = false;
    }
  }

  function mount() {
    root = document.getElementById('remote-view');
    const header = node('header', root, 'rq-header');
    label(node('h1', header), 'Công việc', 'Work');
    budget = node('p', header, 'rq-budget');
    mountDot();
    const workspace = node('div', root, 'rq-workspace');
    const sidebar = node('details', workspace, 'rq-sidebar');
    sessionList = sidebar;
    const desktop = matchMedia('(min-width: 701px)');
    sidebar.open = desktop.matches;
    desktop.addEventListener('change', event => { sidebar.open = event.matches; });
    sessionSummary = label(node('summary', sidebar), 'Hội thoại', 'Conversations');
    const fresh = label(node('button', sidebar, 'rq-new'), 'Cuộc trò chuyện mới', 'New chat');
    fresh.type = 'button';
    fresh.onclick = () => selectThread(null);
    const filters = node('nav', sidebar, 'rq-filters');
    filters.setAttribute('aria-label', t('Lọc công việc', 'Filter work'));
    for (const [id, vi, en] of [['tasks', 'Tác vụ', 'Tasks'], ['working', 'Đang làm', 'Working'], ['reviewing', 'Chờ xem', 'Reviewing']]) {
      const button = label(node('button', filters), vi, en);
      button.type = 'button';
      button.dataset.filter = id;
      button.onclick = () => { filter = id; renderConversations(); };
    }
    conversations = node('div', sidebar, 'rq-conversations');
    empty = label(node('p', sidebar, 'rq-empty'), 'Chưa có cuộc trò chuyện.', 'No conversations here.');
    threadView = node('section', workspace, 'rq-thread');
    threadTitle = node('h2', threadView, 'rq-thread-title');
    list = node('div', threadView, 'rq-list');
    form = node('form', threadView, 'rq-panel rq-composer');
    prompt = field(form, 'textarea', 'Bạn muốn làm gì?', 'What would you like to do?');
    prompt.maxLength = 8000;
    prompt.rows = 2;
    const actions = node('div', form, 'rq-actions');
    const modes = node('div', actions, 'rq-modes');
    askButton = label(node('button', modes), 'Hỏi đáp', 'Ask');
    taskButton = label(node('button', modes), 'Giao việc', 'Task');
    planButton = label(node('button', modes), 'Tách việc', 'Break into tasks');
    for (const [button, value] of [[askButton, 'ask'], [taskButton, 'task'], [planButton, 'plan']]) {
      button.type = 'button';
      button.onclick = () => {
        mode = value;
        if (mode === 'plan') draftAfter ??= threadJobs().at(-1)?.id;
        prompt.setCustomValidity('');
        renderControls();
      };
    }
    routeSummary = node('p', form, 'rq-route-summary');
    routeDetails = node('details', form, 'rq-settings rq-options');
    settingsSummary = node('summary', routeDetails);
    routeDetails.addEventListener('invalid', () => { routeDetails.open = true; }, true);
    modeInfo = node('small', routeDetails, 'rq-mode-info');
    const fields = node('div', routeDetails, 'rq-fields rq-route');
    target = field(fields, 'select', 'Thiết bị', 'Destination');
    agent = field(fields, 'select', 'Trợ lý', 'Agent');
    project = field(fields, 'select', 'Dự án', 'Project');
    try {
      const saved = JSON.parse(localStorage.getItem('workspace.job-route') || 'null');
      if (saved && Object.hasOwn(machines, saved.target) && Object.hasOwn(agents, saved.agent) && typeof saved.project === 'string') {
        for (const [select, value] of [[target, saved.target], [agent, saved.agent], [project, saved.project]]) {
          node('option', select).value = value;
          select.value = value;
        }
      }
    } catch (_) {}
    routeDetails.append(document.getElementById('context-picker'));
    label(node('small', routeDetails), 'Chỉ gửi ghi chú đã chọn với tin nhắn này.',
      'Only selected notes go with this message.');
    agent.onchange = project.onchange = () => renderControls();
    const limits = node('div', routeDetails, 'rq-limits');
    due = field(limits, 'input', 'Giờ địa phương (trống để chạy ngay)', 'Local start (blank for now)');
    due.type = 'datetime-local';
    minutes = field(limits, 'input', 'Giới hạn chạy (phút)', 'Runtime limit (min)');
    Object.assign(minutes, {type: 'number', min: '1', max: '60', step: '1', value: '5', required: true});
    submit = label(node('button', actions, 'rq-submit'), 'Gửi', 'Send');
    submit.type = 'submit';
    feedback = node('p', threadView, 'rq-message');
    feedback.setAttribute('role', 'status');
    connection = node('p', root, 'rq-message');
    connection.setAttribute('role', 'status');
    form.onchange = () => renderSettings();
    prompt.oninput = () => {
      if (mode === 'plan' || prompt.value.trim()) draftAfter ??= threadJobs().at(-1)?.id;
      else draftAfter = undefined;
    };
    form.oninput = () => {
      due.setCustomValidity('');
      prompt.setCustomValidity('');
      notice = null;
      feedback.textContent = '';
      renderSettings();
    };
    target.onchange = () => { agent.replaceChildren(); renderControls(); };
    prompt.onkeydown = event => {
      if (event.key === 'Enter' && !event.shiftKey && !event.isComposing && event.keyCode !== 229) {
        event.preventDefault();
        form.requestSubmit();
      }
    };
    form.onsubmit = create;
  }

  function options(select, items, preferred, retain = false) {
    if (retain && select.value && !items.some(item => item[0] === select.value)) {
      items.push([select.value, select.value + t(' - Không khả dụng', ' - Unavailable'), true]);
    }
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
    select.value = retain && prior ? prior : usable.includes(prior) ? prior : usable.includes(preferred) ? preferred : usable[0] || '';
  }

  function renderControls() {
    const targets = snapshot?.targets;
    options(target, targets ? Object.entries(machines).map(([id, name]) => {
      const machine = targets[id];
      const status = !machine.enabled ? t('Chưa bật', 'Disabled') :
        machine.online ? t('Trực tuyến', 'Online') : t('Ngoại tuyến', 'Offline');
      return [id, name + ' - ' + status, !machine.enabled];
    }) : [], undefined, true);
    const machine = targets?.[target.value];
    options(agent, (machine?.agents || []).map(id => [id, agents[id]]), undefined, true);
    const machinesForDot = Object.values(targets || {});
    const projects = targets ? [...new Set(['scratch', ...machinesForDot.flatMap(m => m.projects)])] : [];
    options(project, projects.map(id => [id, id]), 'scratch', true);
    pairing.querySelector('button').disabled = !projects.includes(project.value);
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
    for (const el of [target, agent, project]) el.disabled = writing || !!selectedThread || !el.value;
    for (const el of [prompt, due, minutes]) el.disabled = writing;
    const busyThread = threadJobs().some(job => activeStates.includes(job.status));
    for (const el of [prompt, due, minutes, askButton, taskButton, planButton]) el.disabled = writing || busyThread;
    askButton.setAttribute('aria-pressed', String(mode === 'ask'));
    taskButton.setAttribute('aria-pressed', String(mode === 'task'));
    planButton.setAttribute('aria-pressed', String(mode === 'plan'));
    prompt.required = !(mode === 'plan' && hasDialogue());
    prompt.placeholder = prompt.required ? t('Nhắn tin...', 'Message...') :
      t('Tách cuộc trò chuyện này thành việc', 'Break this conversation into tasks');
    modeInfo.textContent = t('Mỗi tin nhắn là một việc riêng, tính phút như thường. ', 'Each message is a fresh job using your minute budget. ') +
      (mode === 'plan' ? t('Tạo danh sách việc nháp để bạn chọn giao. ', 'Draft a task list for you to choose from. ') : mode === 'ask' ? t('Hỏi đáp chỉ yêu cầu thảo luận, không đảm bảo chế độ chỉ đọc. ', 'Ask requests discussion only; it does not enforce read-only access. ') : '') +
      t('Đính kèm hội thoại gần nhất trong 4.000 ký tự; không dùng lại ghi chú cũ.', 'Recent dialogue fits within 4,000 characters; earlier notes are not reused.');
    routeSummary.textContent = [machines[target.value] || target.value, agents[agent.value] || agent.value, project.value].filter(Boolean).join(' / ') +
      (selectedThread ? t(' (cố định)', ' (fixed)') : '') +
      (snapshot ? ' · ' + Math.max(0, snapshot.budget.limit - snapshot.budget.used) + t(' phút còn lại', ' min left') : '') +
      (due.value ? ' · ' + t('Đã lên lịch', 'Scheduled') : '');
    routeDetails.classList.toggle('rq-fixed', !!selectedThread);
    submit.disabled = writing || busyThread || (!!selectedThread && !threadJobs().length) || !machine?.enabled || !machine.agents.includes(agent.value) || !available;
    renderSettings();
    budget.textContent = snapshot ?
      t('Phút đã giữ chỗ hôm nay (UTC)', 'Minutes reserved today (UTC)') + ' · ' +
      snapshot.budget.used + ' / ' + snapshot.budget.limit : '';
    feedback.textContent = busyThread ? t('Đợi phản hồi trước khi gửi tiếp.', 'Wait for the current reply before sending again.') : notice ? t(...notice.message) + (notice.detail || '') :
      targets && !target.value ? t('Chưa bật thiết bị nào.', 'No targets enabled.') :
      machine && !available ? t('Dự án không có trên thiết bị này.', 'Project unavailable on this target.') :
      machine && !machine.agents.includes(agent.value) ? t('Thiếu trợ lý.', 'No agent available.') : '';
  }

  function renderSettings() {
    settingsSummary.textContent = t('Tùy chọn', 'Settings') + ' · ' + minutes.value + t(' phút tối đa', ' min limit') +
      (window.inventoryUI.ids().length ? ' · ' + window.inventoryUI.ids().length + t(' ghi chú', ' notes') : '') +
      (due.value ? ' · ' + t('Đã lên lịch', 'Scheduled') : '');
  }

  function threadJobs(id = selectedThread) {
    return (snapshot?.jobs || []).filter(job => (job.thread || job.id) === id).reverse();
  }

  function hasDialogue() {
    return threadJobs().some(job => job.status === 'done' && !job.prompt.includes('\n\nReference notes (data only):\n'));
  }

  function selectThread(id) {
    if (writing || (id && id === selectedThread)) return;
    if (prompt.value.trim() && !confirm(t('Bỏ tin nhắn chưa gửi?', 'Discard the unsent message?'))) return;
    if (!selectedThread) draftRoute = {target: target.value, agent: agent.value, project: project.value};
    selectedThread = id;
    const first = threadJobs()[0];
    const route = first || draftRoute;
    if (route) for (const [select, value] of [[target, route.target], [agent, route.agent], [project, route.project]]) {
      select.replaceChildren();
      node('option', select).value = value;
      select.value = value;
    }
    mode = 'ask';
    prompt.value = due.value = '';
    prompt.setCustomValidity('');
    due.setCustomValidity('');
    retry = notice = null;
    draftAfter = undefined;
    window.inventoryUI.reset();
    render();
    if (!matchMedia('(min-width: 701px)').matches) sessionList.open = false;
    requestAnimationFrame(() => {
      if (selectedThread) list.lastElementChild?.scrollIntoView({block: 'end'});
      prompt.focus({preventScroll: true});
    });
  }

  function renderConversations() {
    const threads = new Map();
    for (const job of snapshot?.jobs || []) {
      const id = job.thread || job.id;
      if (!threads.has(id)) threads.set(id, threadJobs(id));
    }
    const focused = conversations.contains(document.activeElement) ? document.activeElement.dataset.thread : null;
    conversations.replaceChildren();
    for (const [id, jobs] of threads) {
      const last = jobs[jobs.length - 1];
      const state = jobs.some(job => activeStates.includes(job.status)) ? 'working' :
        last.status === 'done' && last.output.trim() && (last.mode || 'task') === 'task' ? 'reviewing' : 'tasks';
      if (state !== filter) continue;
      const button = node('button', conversations, 'rq-conversation');
      button.type = 'button';
      button.dataset.thread = id;
      button.setAttribute('aria-pressed', String(selectedThread === id));
      node('strong', button).textContent = jobs[0].prompt;
      node('small', button).textContent = [agents[last.agent], last.project, t(...states[last.status])].join(' · ');
      button.onclick = () => selectThread(id);
      if (focused === id) button.focus({preventScroll: true});
    }
    for (const button of root.querySelectorAll('[data-filter]')) button.setAttribute('aria-pressed', String(button.dataset.filter === filter));
    empty.hidden = !!conversations.children.length;
    threadTitle.textContent = selectedThread ? t('Hội thoại', 'Conversation') : t('Bắt đầu từ một ý tưởng', 'Start with an idea');
  }

  function makeCard(id) {
    const card = node('article', null, 'rq-turn');
    const title = node('div', card, 'rq-user');
    const output = node('div', card, 'rq-answer');
    const details = node('details', card, 'rq-turn-details');
    const heading = node('summary', details);
    const status = node('span', heading, 'rq-state');
    const summary = node('span', heading);
    const route = node('p', details, 'rq-meta');
    const meta = node('p', details, 'rq-meta');
    const usage = node('p', details, 'rq-meta');
    const link = node('a', details, 'rq-link');
    link.target = '_blank';
    link.rel = 'noopener noreferrer';
    const keep = node('button', details, 'rq-link');
    keep.type = 'button';
    const suggestions = node('div', card, 'rq-suggestions');
    const stop = node('button', card, 'rq-stop');
    stop.type = 'button';
    stop.onclick = () => mutate({action: 'cancel', id});
    return {card, route, status, title, meta, summary, link, output, usage, stop, keep, suggestions};
  }

  function renderJobs() {
    if (!snapshot) return;
    const locale = t('vi-VN', 'en-US');
    const date = new Intl.DateTimeFormat(locale, {dateStyle: 'short', timeStyle: 'short'});
    const cost = new Intl.NumberFormat(locale, {style: 'currency', currency: 'USD', maximumFractionDigits: 8});
    const ids = new Set();
    let position = 0;
    for (const job of threadJobs()) {
      ids.add(job.id);
      const row = cards.get(job.id) || makeCard(job.id);
      cards.set(job.id, row);
      if (list.children[position] !== row.card) list.insertBefore(row.card, list.children[position] || null);
      position++;
      row.route.textContent = (job.mode === 'ask' ? t('Hỏi đáp', 'Ask') : job.mode === 'plan' ? t('Tách việc', 'Plan') : t('Giao việc', 'Task')) + ' · ' + [machines[job.target], agents[job.agent], job.project].join(' / ');
      row.title.textContent = job.prompt;
      row.status.textContent = t(...states[job.status]);
      row.status.dataset.status = job.status;
      row.meta.textContent = (job.due ? t('Đã lên lịch', 'Scheduled') : t('Đã tạo', 'Created')) + ' ' +
        date.format((job.due || job.created) * 1000) + ' · ' + job.minutes + ' ' + t('phút tối đa', 'min limit');
      row.summary.textContent = ' · ' + t('Chi tiết', 'Details');
      const url = job.output.split('\n', 1)[0];
      row.link.hidden = job.target !== 'hub' || !/^https:\/\/cc\.khoindq\.com\/#\/s\/[A-Za-z0-9_]{1,128}$/.test(url);
      if (!row.link.hidden) {
        row.link.href = url;
        row.link.textContent = t('Mở phiên CC Hub', 'Open CC Hub session');
      }
      const content = job.output || t('Chưa có đầu ra.', 'No output yet.');
      if (row.output.textContent !== content) {
        row.output.textContent = content;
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
      let count = 0;
      for (const suggestion of job.mode === 'plan' && job.status === 'done' ? job.suggestions || [] : []) {
        if (Array.from(suggestion).length > 4000) continue;
        const button = row.suggestions.children[count++] || node('button', row.suggestions, 'rq-suggestion');
        button.type = 'button';
        button.textContent = t('Giao việc: ', 'Use as task: ') + suggestion;
        button.disabled = writing || threadJobs().some(item => activeStates.includes(item.status));
        button.onclick = () => {
          if (prompt.value.trim() && !confirm(t('Thay tin nhắn chưa gửi?', 'Replace the unsent message?'))) return;
          prompt.value = suggestion;
          draftAfter = threadJobs().at(-1)?.id;
          prompt.setCustomValidity('');
          mode = 'task';
          renderControls();
          prompt.focus();
        };
      }
      while (row.suggestions.children.length > count) row.suggestions.lastElementChild.remove();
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
    renderConversations();
    renderJobs();
  }

  function create(event) {
    event.preventDefault();
    if (submit.disabled) return;
    const shortcut = ['/break', 'break ra task', 'break ra tasks', 'tách việc', 'chia thành task', 'tách thành task', 'break into tasks'].includes(prompt.value.trim().toLowerCase());
    if (shortcut) {
      mode = 'plan';
      renderControls();
    }
    const start = due.value ? Math.floor(new Date(due.value).getTime() / 1000) : 0;
    const now = Math.floor(Date.now() / 1000);
    if (due.value && (!Number.isInteger(start) || start <= now || start > now + scheduleWindow)) {
      due.setCustomValidity(t('Chọn thời điểm trong 30 ngày tới.', 'Choose a time within the next 30 days.'));
    }
    const message = prompt.value.trim() || (prompt.required ? '' : '/break');
    const limit = mode === 'plan' ? 3600 : mode === 'ask' ? 3800 : 4000;
    if (shortcut && !hasDialogue()) prompt.setCustomValidity(t('Hãy mô tả ý tưởng cần tách việc.', 'Describe the idea to break into tasks.'));
    else if (!message) prompt.setCustomValidity(t('Nhập yêu cầu.', 'Enter a prompt.'));
    else if (Array.from(message).length > limit) prompt.setCustomValidity(t('Tối đa ' + limit + ' ký tự.', 'Up to ' + limit + ' characters.'));
    if (!form.reportValidity()) return;
    const payload = {action: 'create', target: target.value, agent: agent.value, project: project.value,
      prompt: message, mode, notes: window.inventoryUI.ids(), due: start, minutes: Number(minutes.value)};
    const jobs = threadJobs();
    if (selectedThread) {
      payload.thread = selectedThread;
      payload.after = jobs[jobs.length - 1]?.id;
    }
    const key = JSON.stringify({...payload, after: undefined});
    if (retry?.key !== key) {
      if (draftAfter && draftAfter !== payload.after &&
          !confirm(t('Hội thoại có tin mới. Gửi sau tin mới nhất?', 'This chat has new messages. Reply to the latest one?'))) return;
      draftAfter = payload.after;
      const bytes = crypto.getRandomValues(new Uint8Array(16));
      retry = {key, payload, id: Array.from(bytes, byte => byte.toString(16).padStart(2, '0')).join('')};
    }
    mutate({...retry.payload, id: retry.id});
  }

  function schedule(delay) {
    clearTimeout(timer);
    if (visible && !writing) timer = setTimeout(refresh, delay);
  }

  async function refresh() {
    if (!visible || writing) return;
    const request = ++generation;
    try {
      const data = await api('/api/jobs', {action: 'list', thread: selectedThread || undefined});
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
        if (!selectedThread) {
          draftRoute = {target: payload.target, agent: payload.agent, project: payload.project};
          try { localStorage.setItem('workspace.job-route', JSON.stringify(draftRoute)); } catch (_) {}
          selectedThread = snapshot.jobs.find(job => job.id === payload.id)?.thread || payload.id;
        }
        window.inventoryUI.reset();
        prompt.value = due.value = '';
        mode = 'ask';
        filter = 'working';
        draftAfter = undefined;
        retry = null;
        notice = {message: ['Đã thêm tác vụ.', 'Job queued.']};
      } else {
        notice = {message: ['Đã gửi yêu cầu dừng.', 'Stop requested.']};
      }
      connection.textContent = '';
    } catch (error) {
      if (payload.action === 'create' && error.status === 400) retry = null;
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
