'use strict';
(() => {
  const view = document.getElementById('inventory-view');
  const holder = document.getElementById('context-picker');
  const api = payload => window.deskUI.api('/api/inventory', payload);
  const kinds = {
    profile: ['Hồ sơ', 'Profile'], decision: ['Quyết định', 'Decision'],
    'tool-guide': ['Hướng dẫn công cụ', 'Tool guide'], skill: ['Kỹ năng', 'Skill'], memory: ['Ghi nhớ', 'Memory'],
    note: ['Ghi chú', 'Note'], handoff: ['Bàn giao', 'Handoff']
  };
  const statuses = {
    pending: ['Chờ duyệt', 'Pending'], approved: ['Đã duyệt', 'Approved'],
    rejected: ['Đã từ chối', 'Rejected'], retired: ['Ngừng dùng', 'Retired']
  };
  const actions = {
    approve: ['Duyệt', 'Approve'], reject: ['Từ chối', 'Reject'], retire: ['Ngừng dùng', 'Retire']
  };
  const personal = ['Mọi dự án trong hồ sơ', 'All projects in this profile'];
  const selected = new Set();
  const credential = /(?:password|passwd|api[_-]?key|access[_-]?token|client[_-]?secret|authorization|cookie)["']?\s*[:=]\s*["']?[^\s"'$<>{}]{6,}|https?:\/\/[^\s/]+:[^\s/@]+@/i;
  let items = [], projects = [], project = '', ready = false, failure = '', request, version = 0;
  let list, search, message, dialog, saving = false;

  function label(tag, pair) {
    const node = element(tag, t(...pair));
    [node.dataset.inventoryVi, node.dataset.inventoryEn] = pair;
    return node;
  }
  function button(pair, click) {
    const node = label('button', pair);
    node.type = 'button';
    node.onclick = click;
    return node;
  }
  function scope(id) {
    return id ? projects.find(p => p.id === id)?.name || id : t(...personal);
  }
  function eligible(item) {
    return item.status === 'approved' && item.review > localDate() && (item.project === '' || item.project === project);
  }
  function reconcile() {
    let count = 0, size = 0;
    for (const id of selected) {
      const item = items.find(entry => entry.id === id);
      if (!item || !eligible(item) || count >= 3 || size + item.body.length > 4000) selected.delete(id);
      else {
        count++;
        size += item.body.length;
      }
    }
    return size;
  }
  function ids() {
    reconcile();
    return failure ? [] : [...selected];
  }
  function localDate() {
    const d = new Date();
    return [d.getFullYear(), String(d.getMonth()+1).padStart(2,'0'), String(d.getDate()).padStart(2,'0')].join('-');
  }
  function renderPicker() {
    if (!ready || !holder) return;
    const open = holder.firstChild?.open;
    const focused = holder.contains(document.activeElement) ? document.activeElement : null;
    const details = element('details');
    details.open = Boolean(open);
    const size = reconcile();
    const summary = element('summary', t('Ngữ cảnh cho việc này', 'Context for this task') + ' (' + ids().length + '/3)');
    details.append(summary);
    const choices = items.filter(eligible);
    const info = element('p', failure || (choices.length
      ? t('Ký tự đã chọn', 'Selected characters') + ': ' + size + '/4000'
      : t('Chưa có mục đã duyệt cho dự án này.', 'No approved items for this project.')));
    info.setAttribute('role', 'status');
    details.append(info);
    let restore;
    if (!failure) for (const item of choices) {
      const row = element('label');
      const box = element('input');
      box.type = 'checkbox';
      box.dataset.id = item.id;
      box.checked = selected.has(item.id);
      box.disabled = !box.checked && (selected.size >= 3 || size + item.body.length > 4000);
      box.onchange = () => {
        if (box.checked) selected.add(item.id);
        else selected.delete(item.id);
        renderPicker();
      };
      if (focused?.dataset.id === item.id) restore = box;
      row.append(box, element('span', item.title + ' (' + item.body.length + ')'));
      details.append(row);
    }
    holder.replaceChildren(details);
    if (focused) (restore || summary).focus({preventScroll: true});
  }
  let matches, queryTimer;
  function drawList() {
    if (!list) return;
    message.textContent = failure;
    list.replaceChildren();
    const q = search.value.toLocaleLowerCase().trim();
    for (const item of items) {
      if (q && !matches?.has(item.id) && ![item.title, item.body, item.source, scope(item.project)].some(value => value.toLocaleLowerCase().includes(q))) continue;
      const card = element('article');
      card.append(element('h2', item.title), element('small',
        [t(...kinds[item.kind]), t(...statuses[item.status]), scope(item.project), item.updated.slice(0,10), t('Rà lại ', 'Review ') + item.review].join(' · ')),
        element('p', item.body));
      if (item.source) card.append(element('small', t('Nguồn', 'Source') + ': ' + item.source));
      const bar = element('div', '', 'inventory-actions');
      const allowed = item.status === 'pending' ? ['approve', 'reject'] : item.status === 'approved' ? ['retire'] : [];
      for (const action of allowed) {
        const control = button(actions[action], async () => {
          if (saving) return;
          saving = true;
          drawList();
          try {
            const result = await api({action, id: item.id, rev: item.rev});
            accept(result.item);
          } catch (err) {
            await refresh();
            message.textContent = err.message;
          } finally {
            saving = false;
            const error = message.textContent;
            drawList();
            message.textContent = error;
          }
        });
        control.disabled = saving;
        bar.append(control);
      }
      if (item.status === 'approved' && item.review > localDate()) {
        if (!state.library?.org) bar.append(button(['Viết bản nháp', 'Start draft'], () =>
          window.deskUI.createDraft(item.body, item.title)));
        bar.append(button(['Tải Markdown', 'Download Markdown'], () => {
          download('# ' + item.title + '\n\n' + item.body + '\n', item.kind + '-' + item.id + '.md');
        }));
        bar.append(button(['Sao chép', 'Copy'], async () => {
          try {
            await navigator.clipboard.writeText(item.title + '\n' + item.body);
            message.textContent = t('Đã sao chép.', 'Copied.');
          } catch { message.textContent = t('Không sao chép được.', 'Copy failed.'); }
        }));
      }
      if (bar.childElementCount) card.append(bar);
      list.append(card);
    }
    if (!list.childElementCount && !failure) list.append(label('p', ['Không có mục nào.', 'No items.']));
  }
  function accept(item) {
    version++;
    request = null;
    items = [item, ...items.filter(entry => entry.id !== item.id)];
    failure = '';
    reconcile();
    drawList();
    renderPicker();
  }
  function refresh() {
    if (request) return request;
    const current = ++version;
    request = (async () => {
      try {
        const result = await api({action: 'list'});
        if (current !== version) return;
        const changed = failure || JSON.stringify(items) !== JSON.stringify(result.items);
        items = result.items;
        if (result.projects) projects = result.projects.map(id => ({id, name: id}));
        failure = '';
        reconcile();
        if (changed) {
          drawList();
          renderPicker();
        }
      } catch (err) {
        if (current !== version) return;
        failure = err.message || t('Không tải được kho.', 'Could not load inventory.');
        drawList();
        renderPicker();
      } finally {
        if (current === version) request = null;
      }
    })();
    return request;
  }
  function load() {
    if (!view) return;
    if (!list) {
      const header = element('header');
      const actions = element('div', '', 'inventory-actions');
      actions.append(button(['Nhập Markdown', 'Import Markdown'], importNote),
        button(['Đề xuất mục', 'Propose item'], () => suggest('', '', '')));
      header.append(label('h1', ['Kho cá nhân', 'Personal inventory']), actions);
      const wrap = element('label');
      search = element('input');
      search.type = 'search';
      search.maxLength = 160;
      search.oninput = () => {
        const q = search.value;
        clearTimeout(queryTimer);
        matches = null;
        drawList();
        if (q.trim()) queryTimer = setTimeout(async () => {
          try {
            const result = await api({action:'list', q});
            if (search.value === q) {
              matches = new Set(result.items.map(item => item.id));
              drawList();
            }
          } catch (err) { message.textContent = err.message; }
        }, 200);
      };
      wrap.append(label('span', ['Tìm trong kho', 'Search inventory']), search);
      message = element('p');
      message.setAttribute('role', 'status');
      list = element('div');
      view.append(header, wrap, message, list);
    }
    drawList();
    return refresh();
  }
  function picker(projectId, options) {
    const next = projectId || '';
    const changed = !ready || next !== project || JSON.stringify(options || []) !== JSON.stringify(projects);
    if (next !== project) selected.clear();
    ready = true;
    project = next;
    projects = options || [];
    if (changed) renderPicker();
    return refresh();
  }
  function reset() {
    selected.clear();
    renderPicker();
  }
  function importNote() {
    const file = element('input');
    file.type = 'file';
    file.accept = '.md';
    file.onchange = async () => {
      const note = file.files[0];
      if (!note) return;
      try {
        if (!/\.md$/i.test(note.name) || note.size > 65536) throw Error();
        const raw = new TextDecoder('utf-8', {fatal:true}).decode(await note.arrayBuffer()).trim();
        if (!raw || raw.includes('\0')) throw Error();
        const heading = raw.match(/^# +(.+)(?:\r?\n|$)/);
        const title = heading?.[1] || note.name.slice(0, -3);
        const body = raw.slice(heading?.[0].length || 0).trim();
        const types = {'profile.md': 'profile', 'fleet.md': 'tool-guide', 'skill.md': 'skill'};
        suggest(body, 'Markdown', '', title, types[note.name.toLowerCase()] || 'note');
      } catch {
        message.textContent = t('Chọn tệp .md UTF-8 tối đa 64 KB.', 'Choose a UTF-8 .md file up to 64 KB.');
      }
    };
    file.click();
  }
  async function suggest(body = '', source = '', projectId = '', name = '', category = '') {
    if (onlineDesk && !ready) await refresh();
    if (dialog?.open) return false;
    dialog = element('dialog');
    dialog.className = 'inventory-dialog';
    dialog.setAttribute('aria-labelledby', 'inventory-proposal-title');
    const form = element('form');
    const heading = label('h2', ['Đề xuất mục', 'Propose item']);
    heading.id = 'inventory-proposal-title';
    form.append(heading);
    function field(tag, pair, value, limit) {
      const wrap = element('label');
      const control = element(tag);
      if (limit) control.maxLength = limit;
      control.value = value;
      wrap.append(label('span', pair), control);
      form.append(wrap);
      return control;
    }
    function option(select, value, caption) {
      const node = Array.isArray(caption) ? label('option', caption) : element('option', caption);
      node.value = value;
      select.append(node);
    }
    if (category) form.append(label('p', [
      'Chỉ giữ nội dung muốn chia sẻ. Khi gửi, tối đa 2.000 ký tự sẽ vào kho chờ duyệt.',
      'Keep only what you want to share. Submit up to 2,000 characters for approval.'
    ]));
    const title = field('input', ['Tiêu đề', 'Title'], name, 100);
    title.required = title.autofocus = true;
    const content = field('textarea', ['Nội dung', 'Body'], body, 2000);
    content.required = true;
    const origin = field('input', ['Nguồn', 'Source'], source, 200);
    origin.required = true;
    const review = field('input', ['Rà lại sau 90 ngày hoặc chọn ngày', 'Review in 90 days or choose a date'], '');
    review.type = 'date';
    const kind = field('select', ['Loại', 'Kind'], '');
    for (const [value, pair] of Object.entries(kinds)) option(kind, value, pair);
    kind.value = category || (source.startsWith('chist') ? 'handoff' : 'note');
    const target = field('select', ['Dự án', 'Project'], '');
    option(target, '', personal);
    const projectIds = new Set(projects.map(p => p.id));
    if (!onlineDesk) {
      for (const item of items) projectIds.add(item.project);
      projectIds.add(projectId);
    }
    for (const id of projectIds) if (id) option(target, id, scope(id));
    target.value = projectId;
    const error = element('p');
    error.setAttribute('role', 'alert');
    const bar = element('div', '', 'inventory-actions');
    const submit = label('button', ['Gửi đề xuất', 'Submit proposal']);
    submit.type = 'submit';
    bar.append(button(['Hủy', 'Cancel'], () => dialog.close()), submit);
    form.append(error, bar);
    dialog.append(form);
    document.body.append(dialog);
    dialog.onclose = event => event.target.remove();
    dialog.oncancel = event => { if (form.inert) event.preventDefault(); };
    form.onsubmit = async event => {
      event.preventDefault();
      if (form.inert) return;
      if (target.selectedIndex < 0) {
        error.textContent = t('Chọn phạm vi ghi chú.', 'Select a note scope.');
        return;
      }
      for (const input of [title, content, origin]) {
        if (credential.test(input.value) ||
            /(?:^|[^\w-])[\w-]{43}(?![\w-])|-----BEGIN[\w ]*PRIVATE KEY|(?:gh[pousr]_|github_pat_|sk-(?:proj-)?|xox[baprs]-)[\w-]{16,}|\bBearer\s+[\w.+/-]{12,}/i.test(input.value)) {
          error.textContent = t('Gỡ khóa hoặc thông tin đăng nhập trước khi gửi.', 'Remove possible credentials before submitting.');
          input.focus();
          return;
        }
        if ((input.required && !input.value.trim()) || input.value.length > input.maxLength) {
          error.textContent = t('Kiểm tra trường', 'Check field') + ' ' + input.labels[0].firstChild.textContent +
            ' (' + t('tối đa', 'maximum') + ' ' + input.maxLength + ').';
          input.focus();
          return;
        }
      }
      form.inert = true;
      try {
        const result = await api({action: 'propose', title: title.value.trim(), body: content.value.trim(),
          kind: kind.value, review: review.value, source: origin.value.trim(), project: target.value});
        accept(result.item);
        dialog.close();
        window.deskUI.notify?.(t('Đã gửi đề xuất.', 'Proposal submitted.'));
      } catch (err) {
        error.textContent = err.message;
      } finally {
        form.inert = false;
      }
    };
    dialog.showModal();
    return true;
  }
  function proposeJob(job) {
    const content = window.deskUI.chatContent(job);
    if (!content) return false;
    return suggest(content.body, 'Chat ' + job.id, typeof job.project === 'string' ? job.project : '', content.title, 'note');
  }
  function translate() {
    drawList();
    renderPicker();
    for (const node of document.querySelectorAll('[data-inventory-vi]'))
      node.textContent = t(node.dataset.inventoryVi, node.dataset.inventoryEn);
  }
  function selectedTitles() {
    return ids().map(id => items.find(item => item.id === id).title);
  }
  window.inventoryUI = {load, translate, picker, ids, selectedTitles, reset, suggest, proposeJob};
  if (view) {
    new MutationObserver(() => { if (!view.hidden) load(); }).observe(view, {attributes: true, attributeFilter: ['hidden']});
    if (!view.hidden) load();
  }
})();
