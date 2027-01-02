'use strict';

(() => {
  let root, form, target, agent, project, prompt, minutes, due, submit, list, empty, budget, feedback, connection;
  let snapshot, timer, visible = false, generation = 0, writing = false, retry, notice;
  let dotPanel, pairing, code, allow, access, dotStatus, review, lastReview, dotBusy = false, dotGeneration = 0;
  let sharePanel, shareStatus, unshare;
  let duration, cap, removeLimit, settingsSummary;
  let conversations, threadView, threadTitle, routeDetails, modeInfo, portrait, cancelTask, articleJob;
  let sessionList, sessionSummary;
  let selectedThread = null, filter = 'tasks', mode = 'ask', draftRoute, draftAfter, draftPortrait, undoPortrait;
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
    for (const [id, vi, en] of [['tasks', 'Tất cả', 'All'], ['working', 'Đang làm', 'Working'], ['reviewing', 'Chờ xem', 'Reviewing']]) {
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
    form.noValidate = true;
    prompt = field(form, 'textarea', 'Bạn muốn làm gì?', 'What would you like to do?');
    prompt.maxLength = 8000;
    prompt.rows = 2;
    const actions = node('div', form, 'rq-actions');
    routeDetails = node('details', actions, 'rq-settings rq-options');
    settingsSummary = node('summary', routeDetails);
    routeDetails.addEventListener('invalid', () => { routeDetails.open = true; }, true);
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
    const privacy = node('label', actions, 'rq-personal');
    portrait = node('input', privacy);
    portrait.type = 'checkbox';
    label(node('span', privacy), 'Chân dung', 'Profile');
    const explanation = label(node('small', routeDetails), 'Chân dung gửi trích đoạn hồ sơ và ghi chú liên quan đến trợ lý trên PC trong tab này.',
      'Profile shares excerpts from your profile and relevant Library notes with the PC agent in this tab.');
    explanation.id = 'rq-profile-help';
    portrait.setAttribute('aria-describedby', explanation.id);
    try {
      portrait.checked = sessionStorage.getItem('workspace.portrait') === String(state.library.revision);
    } catch (_) {}
    portrait.onchange = () => {
      try {
        if (portrait.checked) sessionStorage.setItem('workspace.portrait', String(state.library.revision));
        else sessionStorage.removeItem('workspace.portrait');
      } catch (_) {}
      renderControls();
    };
    routeDetails.append(document.getElementById('context-picker'));
    agent.onchange = project.onchange = () => renderControls();
    const limits = node('div', routeDetails, 'rq-limits');
    due = field(limits, 'input', 'Giờ địa phương (trống để chạy ngay)', 'Local start (blank for now)');
    due.type = 'datetime-local';
    minutes = field(limits, 'input', 'Giới hạn chạy (phút)', 'Runtime limit (min)');
    Object.assign(minutes, {type: 'number', min: '1', max: '60', step: '1', value: '5', required: true});
    modeInfo = node('small', routeDetails, 'rq-mode-info');
    const commands = node('div', actions, 'rq-send');
    cancelTask = label(node('button', commands, 'rq-cancel'), 'Hỏi tiếp', 'Back to chat');
    cancelTask.type = 'button';
    cancelTask.onclick = () => {
      mode = 'ask';
      prompt.setCustomValidity('');
      renderControls();
      prompt.focus();
    };
    submit = node('button', commands, 'rq-submit');
    submit.type = 'submit';
    feedback = node('p', threadView, 'rq-message');
    feedback.setAttribute('role', 'status');
    connection = node('p', root, 'rq-message');
    connection.setAttribute('role', 'status');
    form.onchange = () => renderSettings();
    prompt.oninput = event => {
      if (prompt.value.trim()) {
        draftAfter ??= threadJobs().at(-1)?.id;
        if (event.inputType === 'historyUndo' || event.inputType === 'historyRedo') draftPortrait ??= undoPortrait;
      } else {
        draftAfter = draftPortrait = undefined;
      }
      renderControls();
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
    options(project, projects.map(id => [id, id === 'scratch' ? t('Thư mục tạm', 'Temporary folder') : id]), 'scratch', true);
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
    const busyThread = threadJobs().some(job => activeStates.includes(job.status));
    for (const el of [prompt, due, minutes, cancelTask]) el.disabled = writing || busyThread;
    portrait.parentElement.hidden = target.value !== 'pc' || !(state.library?.revision > 0);
    document.getElementById('rq-profile-help').hidden = portrait.parentElement.hidden;
    portrait.parentElement.title = document.getElementById('rq-profile-help').textContent;
    portrait.disabled = writing || portrait.parentElement.hidden;
    cancelTask.hidden = mode !== 'task';
    submit.textContent = mode === 'task' ? t('Chạy việc', 'Run task') : t('Gửi', 'Send');
    prompt.required = true;
    prompt.placeholder = mode === 'task' ? t('Sửa nội dung trước khi chạy', 'Edit the task before running') :
      selectedThread ? t('Nhắn tiếp hoặc yêu cầu tách việc...', 'Reply or ask to break this into tasks...') :
        t('Cứ kể điều bạn đang nghĩ...', 'What’s on your mind?');
    modeInfo.textContent = t('Mỗi lượt dùng số phút đã chọn. Chat yêu cầu trợ lý chỉ thảo luận, quyền trên máy vẫn giữ nguyên. Dùng /task để soạn việc, /break để tách việc.',
      'Each turn reserves the selected minutes. Chat asks for discussion only. Device permissions stay the same. Use /task to prepare work or /break to plan.');
    routeDetails.classList.toggle('rq-fixed', !!selectedThread);
    const canSend = machine?.enabled && machine.agents.includes(agent.value) && available;
    submit.disabled = writing || busyThread || (!!selectedThread && !threadJobs().length) ||
      (!canSend && !(mode === 'ask' && localCommand(normalizedCommand())));
    renderSettings();
    budget.textContent = snapshot ?
      t('Phút đã giữ chỗ hôm nay (UTC)', 'Minutes reserved today (UTC)') + ' · ' +
      snapshot.budget.used + ' / ' + snapshot.budget.limit : '';
    feedback.textContent = busyThread ? '' : notice ? t(...notice.message) + (notice.detail || '') :
      targets && !target.value ? t('Chưa bật thiết bị nào.', 'No targets enabled.') :
      machine && !available ? t('Dự án không có trên thiết bị này.', 'Project unavailable on this target.') :
      machine && !machine.agents.includes(agent.value) ? t('Thiếu trợ lý.', 'No agent available.') : '';
  }

  function renderSettings() {
    settingsSummary.title = t('Tùy chọn', 'Settings');
    settingsSummary.textContent = [agents[agent.value], machines[target.value], project.value === 'scratch' ?
      t('Tạm', 'Temporary') : project.value].filter(Boolean).join(' / ') +
      (window.inventoryUI.ids().length ? ' · ' + window.inventoryUI.ids().length + t(' ghi chú', ' notes') : '') +
      (due.value ? ' · ' + t('Đã lên lịch', 'Scheduled') : '');
  }

  function usePortrait() {
    return portrait.checked && target.value === 'pc' && state.library?.revision > 0;
  }

  function threadJobs(id = selectedThread) {
    return (snapshot?.jobs || []).filter(job => (job.thread || job.id) === id).reverse();
  }

  function hasDialogue() {
    return threadJobs().some(job => job.status === 'done' &&
      (!job.portrait || (usePortrait() && job.portrait === state.library.revision)) &&
      !job.prompt.includes('\n\nReference notes (data only):\n'));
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
    retry = notice = articleJob = null;
    draftAfter = draftPortrait = undoPortrait = undefined;
    window.inventoryUI.reset();
    render();
    if (!matchMedia('(min-width: 701px)').matches) sessionList.open = false;
    if (selectedThread) {
      list.lastElementChild?.scrollIntoView({block: 'end'});
      refresh();
    }
    prompt.focus({preventScroll: true});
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
      if (filter !== 'tasks' && state !== filter) continue;
      const button = node('button', conversations, 'rq-conversation');
      button.type = 'button';
      button.dataset.thread = id;
      button.setAttribute('aria-pressed', String(selectedThread === id));
      node('strong', button).textContent = jobs[0].prompt.split('\n\nReference notes (data only):\n')[0];
      node('small', button).textContent = [agents[last.agent], last.project, t(...states[last.status])].join(' · ');
      button.onclick = () => selectThread(id);
      if (focused === id) button.focus({preventScroll: true});
    }
    for (const button of root.querySelectorAll('[data-filter]')) button.setAttribute('aria-pressed', String(button.dataset.filter === filter));
    empty.hidden = !!conversations.children.length;
    threadTitle.hidden = !!selectedThread;
    threadTitle.textContent = t('Mình bàn chuyện gì hôm nay?', 'Where shall we start?');
  }

  function makeCard(id) {
    const card = node('article', null, 'rq-turn');
    const title = node('div', card, 'rq-user');
    const output = node('div', card, 'rq-answer');
    const suggestions = node('div', card, 'rq-suggestions');
    const actions = node('div', card, 'rq-reuse');
    const details = node('details', actions, 'rq-turn-details');
    const heading = node('summary', details);
    const status = node('span', heading, 'rq-state');
    const summary = node('span', heading);
    const route = node('p', details, 'rq-meta');
    const meta = node('p', details, 'rq-meta');
    const usage = node('p', details, 'rq-meta');
    const link = node('a', details, 'rq-link');
    const pull = node('a', details, 'rq-link');
    for (const anchor of [link, pull]) {
      anchor.target = '_blank';
      anchor.rel = 'noopener noreferrer';
    }
    const keep = node('button', actions);
    const draft = node('button', actions);
    keep.type = draft.type = 'button';
    const stop = node('button', card, 'rq-stop');
    stop.type = 'button';
    stop.onclick = () => mutate({action: 'cancel', id});
    return {card, route, status, title, meta, summary, link, pull, output, usage, stop, keep, draft, suggestions, details};
  }

  function profileMatches(revision) {
    if (!revision || (usePortrait() && revision === state.library.revision)) return true;
    feedback.textContent = t('Nội dung này dùng Chân dung. Bật lại đúng phiên bản hoặc xóa và tự viết yêu cầu.',
      'This text uses Profile. Enable the matching version or clear the text and write your own request.');
    return false;
  }

  function stageTask(text, source) {
    if (!profileMatches(source?.portrait)) return;
    if (source) draftPortrait = undoPortrait = source.portrait;
    prompt.value = text;
    draftAfter = threadJobs().at(-1)?.id;
    prompt.setCustomValidity('');
    mode = 'task';
    notice = null;
    renderControls();
    prompt.focus();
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
      const type = job.mode === 'ask' ? t('Hỏi đáp', 'Chat') : job.mode === 'plan' ? t('Tách việc', 'Plan') :
        job.mode === 'write' ? t('Viết bài', 'Writing') : t('Giao việc', 'Task');
      row.route.textContent = type + ' · ' + [machines[job.target], agents[job.agent], job.project].join(' / ') +
        (job.portrait ? ' · ' + t('Chân dung', 'Profile') + ' v' + job.portrait : '');
      row.title.textContent = job.prompt.split('\n\nReference notes (data only):\n')[0];
      row.status.textContent = t(...states[job.status]);
      row.status.dataset.status = job.status;
      row.meta.textContent = (job.due ? t('Đã lên lịch', 'Scheduled') : t('Đã tạo', 'Created')) + ' ' +
        date.format((job.due || job.created) * 1000) + ' · ' + job.minutes + ' ' + t('phút tối đa', 'min limit');
      row.summary.textContent = ' · ' + t('Chi tiết', 'Details');
      const url = job.output.split('\n', 1)[0];
      const session = job.target === 'hub' && /^https:\/\/cc\.khoindq\.com\/#\/s\/[A-Za-z0-9_]{1,128}$/.test(url);
      const pr = job.output.match(/https:\/\/github\.com\/[\w.-]+\/[\w.-]+\/pull\/\d+\b/);
      row.link.hidden = !session;
      if (session) {
        row.link.href = url;
        row.link.textContent = t('Mở phiên CC Hub', 'Open CC Hub session');
      }
      row.pull.hidden = !pr;
      if (pr) {
        row.pull.href = pr[0];
        row.pull.textContent = t('Xem PR trên GitHub', 'Review PR on GitHub');
      }
      const content = job.output || (activeStates.includes(job.status) ? '' : t('Chưa có đầu ra.', 'No output yet.'));
      if (row.content !== content) {
        markdown(content, row.output);
        row.content = content;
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
      row.draft.hidden = job.status !== 'done' || !job.output.trim();
      row.keep.hidden = row.draft.hidden || !noteProjects.has(job.project);
      row.keep.textContent = t('Đề xuất ghi chú', 'Propose note');
      row.keep.onclick = () => window.inventoryUI.proposeJob(job);
      row.draft.textContent = t('Mở bản nháp', 'Open in Writing');
      row.draft.onclick = () => window.startChatDraft(job);
      let count = 0;
      const choices = taskChoices(job);
      row.output.hidden = choices.length > 0 && job.output.trim().split(/\r?\n/).filter(line => line.trim())
        .map(line => line.replace(/^\s*\d+\.\s+/, '').trim()).join('\n') === choices.map(line => line.trim()).join('\n');
      for (const suggestion of choices) {
        const button = row.suggestions.children[count++] || node('button', row.suggestions, 'rq-suggestion');
        button.type = 'button';
        button.textContent = count + '. ' + suggestion;
        button.disabled = writing || threadJobs().some(item => activeStates.includes(item.status));
        button.onclick = () => {
          if (prompt.value.trim() && !confirm(t('Thay tin nhắn chưa gửi?', 'Replace the unsent message?'))) return;
          stageTask(suggestion, job);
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

  function taskChoices(job) {
    return job?.mode === 'plan' && job.status === 'done' ?
      (job.suggestions || []).filter(text => Array.from(text).length <= 4000) : [];
  }

  function normalizedCommand() {
    return prompt.value.trim().toLowerCase().normalize('NFD').replace(/\p{M}/gu, '').replace(/đ/g, 'd')
      .replace(/\s+/g, ' ').replace(/^(?:ok roi|oke|ok)[, ]+/, '').replace(/[.!]+$/, '').trim();
  }

  function localCommand(command) {
    if (['/note', 'luu insight nay lai', 'luu insight nay', 'luu ghi chu nay', 'save this insight'].includes(command)) return 'note';
    if (['/draft', 'mo ban nhap', 'luu ban nhap'].includes(command)) return 'draft';
    if (['/review', 'review ket qua', 'xem ket qua', 'review results'].includes(command)) return 'review';
  }

  function localAction(command, message) {
    const jobs = threadJobs();
    const last = jobs.at(-1);
    const task = message.match(/^\/task(?:\s+([\s\S]+))?$/i);
    const run = /^(?:trien luon|lam luon|chay task|trien khai luon|run task)(?: (?:task )?(\d+))?(?: di)?$/.exec(command);
    const action = localCommand(command);
    if (!task && !run && !action) return false;
    if (draftAfter && draftAfter !== last?.id) {
      feedback.textContent = t('Có tin mới. Kiểm tra câu trả lời rồi nhập lại yêu cầu.', 'New reply. Check it and retype your request.');
      return true;
    }
    if (task || run) {
      const answer = last?.status === 'done' && last.output.trim() ? last : null;
      const text = task?.[1] || run?.[1];
      const choices = taskChoices(answer);
      if (text && !/^\d+$/.test(text)) stageTask(text);
      else if (text && choices[Number(text) - 1]) stageTask(choices[Number(text) - 1], answer);
      else if (!text && choices.length === 1) stageTask(choices[0], answer);
      else if (!text && answer?.mode === 'ask' && Array.from(answer.output).length <= 3800) stageTask(t(
        'Thực hiện phương án sau', 'Implement this approach') + '\n\n' + answer.output, answer);
      else {
        feedback.textContent = choices.length ? t('Chọn một việc trong danh sách để sửa và chạy.', 'Pick a task above to edit and run.') :
          t('Nhập /task kèm nội dung công việc.', 'Type /task followed by the task description.');
        if (choices.length) {
          prompt.value = '';
          cards.get(answer.id).suggestions.firstElementChild?.focus();
        }
      }
      return true;
    }
    if (action === 'review') {
      const result = jobs.findLast(job => (job.mode || 'task') === 'task' && job.status === 'done' && job.output.trim());
      if (!result) {
        feedback.textContent = t('Chưa có kết quả công việc để xem.', 'No task results to review yet.');
        return true;
      }
      const row = cards.get(result.id);
      row.details.open = true;
      row.card.scrollIntoView({block:'start'});
    } else {
      const answer = jobs.findLast(job => window.deskUI.chatContent(job));
      if (!answer || (action === 'note' && !noteProjects.has(answer.project))) {
        feedback.textContent = t('Cần một câu trả lời đã hoàn tất.', 'Finish a reply first.');
        return true;
      }
      if (action === 'note' ? !window.inventoryUI.proposeJob(answer) : !window.startChatDraft(answer)) return true;
    }
    prompt.value = '';
    draftAfter = draftPortrait = undoPortrait = undefined;
    renderControls();
    return true;
  }

  function create(event) {
    event.preventDefault();
    if (prompt.disabled) return;
    let message = prompt.value.trim();
    const command = normalizedCommand();
    if (mode === 'ask' && localAction(command, message)) return;
    if (submit.disabled || !profileMatches(draftPortrait)) return;
    const plan = /^(?:\/break|break ra tasks?|tach viec|chia thanh tasks?|tach thanh tasks?|break into tasks)(?: di| cho t(?:ao)?)?$/.test(command);
    const write = /^(?:\/write\b|viet (?:thanh |lai thanh )?(?:mot )?bai blog\b|turn this into a blog post\b)/.test(command);
    const intent = mode === 'task' ? mode : plan || /^\/break\s/i.test(message) ? 'plan' : write ? 'write' : 'ask';
    if (intent === 'plan' || intent === 'write') message = message.replace(/^\/(?:break|write)\s+/i, '');
    const start = due.value ? Math.floor(new Date(due.value).getTime() / 1000) : 0;
    const now = Math.floor(Date.now() / 1000);
    if (due.value && (!Number.isInteger(start) || start <= now || start > now + scheduleWindow)) {
      due.setCustomValidity(t('Chọn thời điểm trong 30 ngày tới.', 'Choose a time within the next 30 days.'));
    }
    const limit = {plan:3600, ask:3800, write:3500, task:4000}[intent];
    if (intent === 'plan' && plan && !hasDialogue()) prompt.setCustomValidity(t('Hãy mô tả ý tưởng cần tách việc.', 'Describe the idea to break into tasks.'));
    else if (intent === 'write' && command === '/write' && !hasDialogue()) prompt.setCustomValidity(t('Hãy thêm chủ đề bài viết.', 'Add a topic for the post.'));
    else if (!message) prompt.setCustomValidity(t('Nhập yêu cầu.', 'Enter a prompt.'));
    else if (Array.from(message).length > limit) prompt.setCustomValidity(t('Tối đa ' + limit + ' ký tự.', 'Up to ' + limit + ' characters.'));
    if (!form.reportValidity()) return;
    const payload = {action: 'create', target: target.value, agent: agent.value, project: project.value,
      prompt: message, mode:intent, notes: window.inventoryUI.ids(), due: start, minutes: Number(minutes.value)};
    if (usePortrait()) payload.portrait = state.library.revision;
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
      if (articleJob) {
        const article = threadJobs().find(job => job.id === articleJob);
        if (article && !activeStates.includes(article.status)) {
          articleJob = null;
          if (article.status === 'done' && !prompt.value && !document.querySelector('dialog[open]')) window.startChatDraft(article);
        }
      }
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
        filter = 'tasks';
        articleJob = payload.mode === 'write' && visible && !payload.due ? payload.id : null;
        draftAfter = draftPortrait = undoPortrait = undefined;
        retry = null;
        routeDetails.open = false;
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
      articleJob = null;
      generation++;
      clearTimeout(timer);
      language.disconnect();
      if (root) root.hidden = true;
    }
  };
})();
