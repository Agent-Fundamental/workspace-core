'use strict';
(() => {
  const node = id => document.getElementById(id);
  const detail = node('fleet-detail');
  const icons = {
    stopped: '<circle cx="12" cy="12" r="9"/><rect x="9" y="9" width="6" height="6"/>',
    failed: '<circle cx="12" cy="12" r="9"/><path d="M12 7v6M12 16v.3"/>',
    review: '<path d="m12 2 10 10-10 10L2 12Z"/><path d="m8 12 3 3 5-6"/>',
    run: '<circle cx="12" cy="12" r="9" opacity=".25"/><path stroke-width="2.6" d="M12 3a9 9 0 0 1 8 13"/>',
    done: '<circle cx="12" cy="12" r="9" opacity=".6"/><path d="m8 12 3 3 5-6"/>',
    Codex: '<path d="M7 4h10l5 8-5 8H7l-5-8Z"/><path d="m8 9 3 3-3 3m5 0h3"/>',
    Claude: '<path d="M12 2v20M2 12h20M5 5l14 14M5 19 19 5M8 3l8 18M3 16l18-8M16 3 8 21M3 8l18 8" stroke-width="1.9"/>',
    Gemini: '<path d="M12 2Q11 11 2 12q9 1 10 10 1-9 10-10-9-1-10-10Z"/>',
    arrow: '<path d="m9 5 7 7-7 7"/>'
  };

  function icon(name) {
    const svg = document.createElementNS('http://www.w3.org/2000/svg', 'svg');
    svg.setAttribute('viewBox', '0 0 24 24');
    svg.setAttribute('aria-hidden', 'true');
    svg.innerHTML = icons[name] || '';
    return svg;
  }
  const terminal = status => ['done', 'failed', 'stopped'].includes(status);
  const statusName = status =>
    ({
      starting: t('Đang khởi động', 'Starting'),
      running: t('Đang làm', 'Running'),
      paused: t('Tạm dừng', 'Paused'),
      stopping: t('Đang dừng', 'Stopping'),
      done: t('Hoàn thành', 'Done'),
      failed: t('Có lỗi', 'Failed'),
      stopped: t('Đã dừng', 'Stopped')
    }[status] || status);
  let route = {};
  node('hub-home').onclick = () => window.hubUI.open('');
  node('fleet-hub').onclick = () => {
    if (detail.open && selected?.id) window.hubUI.open(selected.id, selected.run_id);
  };
  const ticket = node('use-ticket');
  function brief(open) {
    node('brief').hidden = !open;
    node('brief-toggle').setAttribute('aria-expanded', String(open));
    if (open) node('fleet-scope').focus();
  }
  function modeHint() {
    const agent = node('fleet-agent');
    const model = agents.find(item => item.id === agent.value)?.model;
    const work = route.org;
    node('local-profile').hidden = false;
    node('local-profile').textContent = (work ? work.toUpperCase() : t('Cá nhân', 'Personal') + ' · ' + route.plan)
      + (route.enabled ? ' · ' + (model || '') : t(' · Tắt', ' · Off')) + t(' · Cấu hình ↗', ' · Settings ↗');
    const single = work && node('fleet-project').value !== 'scratch';
    if (single) ticket.checked = true;
    ticket.disabled = Boolean(single || (!route.verified && !ticket.checked));
    ticket.title = route.verified ? '' : t('Cần Fleet và các CLI mặc định.', 'Requires Fleet and the default CLIs.');
    node('ticket-fields').hidden = !ticket.checked;
    const reviewer = agent.value === 'codex' ? 'Gemini' : 'Codex';
    const limits = route.plan === 'plus' ? '2 / 48k' : '4 / 96k';
    node('ticket-info').textContent = work
      ? t('Cùng CLI công ty cho cả ba vai trò. Gửi tệp và ghi chú đã chọn.', 'One company CLI for all three roles. Sends this file and selected notes.')
      : reviewer + t(' duyệt · lượt / token ', ' review · calls / tokens ') + limits;
    node('agent-mode').textContent = ticket.checked
      ? 'LoopKit · ' + node('ticket-info').textContent
      : work ? t('Gửi nội dung nhập và ghi chú đã chọn.', 'Prompt and selected notes.') : agent.value === 'codex'
        ? t('Codex sửa trên bản sao.', 'Codex edits a copy.')
        : t('Chỉ phân tích bản sao.', 'Analysis on a copy only.');
    if (route.agents) window.inventoryUI.picker(node('fleet-project').value, projects);
  }
  node('fleet-agent').addEventListener('change', modeHint);
  ticket.onchange = modeHint;
  node('fleet-project').onchange = () => {
    modeHint();
    if (ticket.checked) brief(true);
  };
  node('local-profile').onclick = async () => {
    try { await window.deskUI.api('/api/fleet', {action:'settings'}); }
    catch (err) { error(err.message); }
  };
  let sessions = [],
    agents = [],
    projects = [],
    selected = null,
    visible = false,
    timer,
    version = 0,
    busy = false;
  const name = (items, id) => items.find(item => item.id === id)?.name || id;
  const time = value => {
    const date = new Date(value);
    if (!Number.isFinite(date.getTime())) return '';
    if (date.toDateString() === new Date().toDateString())
      return date.toLocaleTimeString(locale(), {hour: '2-digit', minute: '2-digit'});
    return date.toLocaleDateString(locale(), {
      day: '2-digit',
      month: '2-digit',
      year: date.getFullYear() === new Date().getFullYear() ? undefined : 'numeric'
    });
  };
  function error(message = '', source = '') {
    const target = detail.open ? 'session-error' : 'fleet-error';
    node('fleet-error').dataset.source = source;
    for (const id of ['session-error', 'fleet-error']) {
      node(id).textContent = target === id ? message : '';
      node(id).hidden = !node(id).textContent;
    }
  }
  function lock(value) {
    busy = value;
    for (const id of [
      'fleet-start',
      'fleet-refresh',
      'fleet-pause',
      'fleet-resume',
      'fleet-stop',
      'fleet-follow-send',
      'fleet-folder'
    ])
      node(id).disabled = value;
  }
  function schedule() {
    clearTimeout(timer);
    if (
      visible &&
      !document.hidden &&
      (selected ? !terminal(selected.status) : sessions.some(session => !terminal(session.status)))
    )
      timer = setTimeout(() => load(true), 1800);
  }
  function latestOutput(session) {
    for (const event of [...(session?.events || [])].reverse()) {
      if (event.kind === 'user') break;
      if (event.kind === 'agent' && event.text) return event.text;
    }
    return '';
  }
  function list() {
    const holder = node('fleet-sessions');
    const focused = holder.querySelector(':focus')?.dataset.id;
    holder.replaceChildren();
    const older = sessions.some(item => new Date(item.updated).toDateString() !== new Date().toDateString());
    node('work-title').textContent = older ? t('Công việc', 'Work') : t('Hôm nay', 'Today');
    const stopped = sessions.some(session => session.status === 'stopped' && !session.changed);
    const groups = [
      ['review', t('Cần duyệt', 'For review'), []],
      ['run', t('Đang làm', 'In progress'), []],
      ['done', stopped ? t('Đã kết thúc', 'Finished') : t('Đã xong', 'Done'), []]
    ];
    for (const item of sessions) {
      const group = !terminal(item.status) ? 1 : (item.changed && !['approved', 'rejected'].includes(item.approval)) || item.status === 'failed' ? 0 : 2;
      groups[group][2].push(item);
    }
    for (const [type, title, items] of groups) {
      const section = element('section', '', type);
      const heading = element('h2', title);
      heading.append(element('span', items.length));
      section.append(heading);
      if (!items.length) section.classList.add('empty-group');
      for (const session of items) {
        const button = element('button', '', 'row');
        button.dataset.id = session.id;
        const agent = name(agents, session.agent);
        const project = projectName(session.project);
        const left = element('span', '', 'left'),
          right = element('span', '', 'right');
        left.append(
          icon(['failed', 'stopped'].includes(session.status) ? session.status : type),
          element('span', session.prompt || t('Công việc', 'Task'))
        );
        const agentLabel = element('span', '', 'meta');
        agentLabel.append(icon(agent), document.createTextNode(agent));
        if (session.added || session.removed) {
          const diff = element('span', '+' + session.added, 'diff');
          diff.append(element('em', '−' + session.removed));
          right.append(diff);
        }
        if (!['done', 'running'].includes(session.status))
          right.append(element('span', statusName(session.status), 'alert-status'));
        const date = element('time', time(session.updated));
        date.dateTime = session.updated;
        date.title = new Date(session.updated).toLocaleString(locale());
        right.append(agentLabel, date, icon('arrow'));
        button.append(left, right);
        button.title = [session.prompt, project, statusName(session.status)].join(' · ');
        button.setAttribute(
          'aria-label',
          [session.prompt, agent, project, statusName(session.status), date.textContent].join(', ')
        );
        button.addEventListener('click', () => {
          if (!busy) view(session.id);
        });
        section.append(button);
      }
      holder.append(section);
    }
    if (!sessions.length) holder.append(element('p', t('Chưa có phiên nào.', 'No sessions yet.'), 'muted empty-sessions'));
    if (focused)
      Array.from(holder.querySelectorAll('.row'))
        .find(b => b.dataset.id === focused)
        ?.focus({preventScroll: true});
  }
  function render(session) {
    const opening = !detail.open;
    const justReady = session.approval === 'pending' && (opening || selected?.approval !== 'pending');
    selected = session;
    const index = sessions.findIndex(item => item.id === session.id);
    if (index >= 0) sessions[index] = session;
    else sessions.unshift(session);
    if (opening) {
      node('fleet-follow').value = '';
      node('fleet-changes').open = false;
      detail.showModal();
      detail.scrollTop = 0;
    }
    node('fleet-meta').textContent = name(agents, session.agent) + ' / ' + projectName(session.project);
    node('fleet-title').textContent = session.prompt;
    node('fleet-status').textContent = ({
      pending: t('Chờ duyệt', 'For review'), approved: t('Đã duyệt', 'Approved'), rejected: t('Từ chối', 'Rejected')
    })[session.approval] || statusName(session.status);
    node('fleet-status').className = 'status-tag status-' + session.status;
    node('fleet-pause').hidden = !['starting', 'running'].includes(session.status);
    node('fleet-resume').hidden = session.status !== 'paused';
    node('fleet-stop').hidden = terminal(session.status) || session.status === 'stopping';
    node('fleet-follow-form').hidden = Boolean(session.target || !terminal(session.status));
    const transcript = node('fleet-transcript');
    const atBottom = opening || transcript.scrollHeight - transcript.scrollTop - transcript.clientHeight < 70;
    transcript.replaceChildren();
    for (const event of session.events || []) {
      const entry = element('article', '', 'transcript-event event-' + event.kind);
      const labels = {
        user: t('Bạn', 'You'),
        agent: name(agents, session.agent),
        tool: t('Công cụ', 'Tool'),
        status: t('Trạng thái', 'Status'),
        error: t('Lỗi', 'Error')
      };
      entry.append(
        element('small', (labels[event.kind] || event.kind) + (event.at ? ' · ' + time(event.at) : '')),
        element('pre', event.text || '')
      );
      transcript.append(entry);
    }
    if (!transcript.childElementCount)
      transcript.append(element('p', t('Diễn biến sẽ xuất hiện khi agent bắt đầu.', 'Waiting for the agent.'), 'muted'));
    if (atBottom) transcript.scrollTop = transcript.scrollHeight;
    node('fleet-changes').hidden = !session.changed;
    node('fleet-diff').textContent = session.changed ? session.diff : '';
    const ready = session.approval === 'pending';
    node('ticket-decision').hidden = !ready;
    if (justReady) node('fleet-changes').open = true;
    const approved = !session.target || session.approval === 'approved';
    const personal = !route.org && session.status === 'done' && approved;
    node('fleet-to-draft').hidden = !personal || !latestOutput(session);
    node('fleet-note').hidden = !personal || !(session.handoff || latestOutput(session));
    node('fleet-handoff').hidden = !personal;
    node('fleet-pr').hidden = !personal || !session.destination || Boolean(session.pr);
    node('ticket-link').hidden = !session.pr;
    if (/^https:\/\/github\.com\/Agent-Fundamental\/[a-z-]+\/pull\/\d+$/.test(session.pr || ''))
      node('ticket-link').href = session.pr;
    schedule();
  }
  async function view(id, polling = false) {
    if (busy && polling) {
      schedule();
      return;
    }
    const request = ++version;
    clearTimeout(timer);
    if (!polling) lock(true);
    try {
      const result = await window.deskUI.api('/api/fleet', {action: 'view', id});
      if (request !== version || !visible) return;
      error();
      render(result.session || result);
    } catch (err) {
      if (request === version) {
        error(err.message);
        schedule();
      }
    } finally {
      if (request === version && !polling) lock(false);
    }
  }
  function projectName(id) {
    return id === 'scratch' ? t('Thư mục trống', 'Empty folder') : name(projects, id);
  }
  function pickers() {
    for (const [id, items] of [
      ['fleet-agent', agents],
      ['fleet-project', projects]
    ]) {
      const select = node(id),
        previous = select.value;
      select.replaceChildren();
      for (const item of items) {
        const label = id === 'fleet-project' ? projectName(item.id) : item.name;
        const option = element('option', label + (item.available === false ? t(' (chưa sẵn sàng)', ' (unavailable)') : ''));
        option.value = item.id;
        option.disabled = item.available === false;
        select.append(option);
      }
      if (items.some(item => item.id === previous && item.available !== false)) select.value = previous;
    }
    modeHint();
  }
  async function load(polling = false) {
    if (busy) {
      schedule();
      return;
    }
    if (selected) return view(selected.id, polling);
    const request = ++version;
    clearTimeout(timer);
    if (!polling) lock(true);
    try {
      const result = await window.deskUI.api('/api/fleet', {action: 'list'});
      if (request !== version || !visible) return;
      window.hubUI.setPersonal(!result.org);
      if (
        route.org !== result.org ||
        route.verified !== result.verified || route.enabled !== result.enabled ||
        JSON.stringify(agents) !== JSON.stringify(result.agents) ||
        JSON.stringify(projects) !== JSON.stringify(result.projects)
      ) {
        route = result;
        agents = result.agents;
        projects = result.projects;
        pickers();
      }
      sessions = result.sessions;
      list();
      if (!polling || node('fleet-error').dataset.source === 'list') error();
    } catch (err) {
      if (request === version && visible) error(err.message, 'list');
    } finally {
      if (request === version) {
        lock(false);
        schedule();
      }
    }
  }
  async function act(action, extra = {}) {
    if (action === 'resume' && route.org) extra.network = route.org;
    if (busy) return;
    if (['start', 'follow', 'pr'].includes(action)) {
      const provider = name(agents, extra.agent || selected?.agent);
      const network = route.org || 'personal';
      const target = route.org ? network.toUpperCase() : t('cá nhân / public', 'personal / public');
      const confirmText = action === 'pr' ? t('Đưa bản diff đã duyệt lên GitHub công khai?', 'Send the approved diff to public GitHub?') + ' ' + selected.destination
        : t('Xác nhận đúng mạng và quyền gửi dữ liệu', 'Confirm network and data access') +
          ' · ' + target + ' · ' + provider + (extra.target && !route.org ? ' + ' + (extra.agent === 'gemini' ? 'Codex' : 'Gemini') : '')
          + ' · ' + (extra.target || projectName(extra.project || selected.project))
          + ' · ' + (extra.notes || selected?.notes || []).length + t(' ghi chú', ' notes');
      if (!window.confirm(confirmText)) return;
      extra.network = network;
    }
    if (action === 'approve' && !node('fleet-changes').open) {
      node('fleet-changes').open = true;
      return;
    }
    const request = ++version;
    clearTimeout(timer);
    lock(true);
    error();
    const form = action === 'start' ? node('fleet-form') : node('fleet-follow-form');
    form.inert = true;
    try {
      const result = await window.deskUI.api('/api/fleet', {
        action,
        ...(selected && action !== 'start' ? {id: selected.id} : {}),
        ...extra
      });
      if (request !== version || !visible) return;
      render(result.session || result);
      if (action === 'start') {
        brief(false);
        node('ticket-path').value = '';
        ticket.checked = false;
        window.inventoryUI.reset();
        modeHint();
        for (const id of ['fleet-task', 'fleet-scope', 'fleet-criteria']) node(id).value = '';
      }
      if (action === 'handoff') window.deskUI.notify(t('Đã lưu bản bàn giao.', 'Handoff saved.'));
      if (action === 'follow') node('fleet-follow').value = '';
    } catch (err) {
      if (request === version) error(err.message);
    } finally {
      form.inert = false;
      if (request === version) {
        lock(false);
        schedule();
      }
    }
  }
  node('fleet-form').addEventListener('submit', event => {
    event.preventDefault();
    const goal = node('fleet-task').value.trim(),
      scope = node('fleet-scope').value.trim(),
      criteria = node('fleet-criteria').value.trim();
    const target = ticket.checked ? node('ticket-path').value.trim() : '';
    if (ticket.checked && (!target || !criteria || !route.verified)) {
      brief(true);
      error(t('Kiểm tra Fleet, đường dẫn và tiêu chí.', 'Check Fleet, file path and acceptance criteria.'));
      return;
    }
    const prompt =
      goal +
      (scope ? t('\n\nPhạm vi / điều cần giữ nguyên:\n', '\n\nScope and constraints:\n') + scope : '') +
      (!target && criteria ? t('\n\nTiêu chí hoàn thành:\n', '\n\nAcceptance criteria:\n') + criteria : '');
    if (goal && node('fleet-agent').value && node('fleet-project').value)
      act('start', {agent: node('fleet-agent').value, project: node('fleet-project').value, prompt, target, criteria,
        notes: window.inventoryUI.ids()});
  });
  node('fleet-follow-form').addEventListener('submit', event => {
    event.preventDefault();
    const prompt = node('fleet-follow').value.trim();
    if (prompt && selected && terminal(selected.status)) act('follow', {prompt});
  });
  for (const action of ['pause', 'resume', 'stop', 'folder'])
    node('fleet-' + action).addEventListener('click', () => act(action));
  node('fleet-refresh').addEventListener('click', () => load());
  node('brief-toggle').onclick = () => brief(node('brief').hidden);
  for (const action of ['approve', 'reject', 'pr'])
    node('fleet-' + action).onclick = () => act(action, {digest: selected.digest});
  node('fleet-handoff').onclick = () => {
    const done = window.prompt(t('Việc đã xong', 'What was completed?'), selected.handoff?.done || '');
    if (!done) return;
    const next = window.prompt(t('Bước tiếp theo', 'Next step'), selected.handoff?.next || '');
    if (next) act('handoff', {done, next});
  };
  node('fleet-note').onclick = () => {
    const handoff = selected.handoff;
    const text = handoff ? [handoff.goal, handoff.done, handoff.next].join('\n') : latestOutput(selected);
    window.inventoryUI.suggest(text, (handoff ? 'chist' : selected.agent) + ' · ' + selected.id, selected.project);
  };
  const canClose = () =>
    !busy && (!node('fleet-follow').value.trim() || window.confirm(t('Bỏ yêu cầu chưa gửi?', 'Discard the unsent follow-up?')));
  node('close-session').onclick = () => {
    if (canClose()) detail.close();
  };
  detail.oncancel = event => {
    if (!canClose()) event.preventDefault();
  };
  detail.onclose = () => {
    selected = null;
    ++version;
    if (visible) {
      list();
      load(true);
    }
  };
  node('fleet-to-draft').addEventListener('click', () => {
    const output = latestOutput(selected);
    if (output && canClose()) {
      detail.close();
      window.deskUI.createDraft(output, '');
    }
  });
  document.addEventListener('visibilitychange', () => {
    if (document.hidden) clearTimeout(timer);
    else if (visible) load();
  });
  window.addEventListener('focus', () => {
    if (visible && !document.hidden) load();
  });
  window.fleetUI = {
    isBusy: () => busy,
    translate() {
      if (visible) {
        pickers();
        list();
      }
    },
    visibility(value) {
      visible = value;
      clearTimeout(timer);
      if (value) {
        if (route.agents) window.inventoryUI.picker(node('fleet-project').value, projects);
        load();
        schedule();
      } else {
        window.hubUI.setPersonal(false);
        ++version;
        selected = null;
        lock(false);
      }
    }
  };
  if (!node('desk-view').hidden) window.fleetUI.visibility(true);
})();
