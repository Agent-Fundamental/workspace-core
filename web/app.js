'use strict';
const onlineDesk = document.documentElement.hasAttribute('data-web');
if (!onlineDesk && /^#[A-Za-z0-9_-]{43}$/.test(location.hash)) {
  sessionStorage.setItem('desk-session', location.hash.slice(1));
  history.replaceState(null, '', '/');
}
const $ = id => document.getElementById(id);
const state = {
  library: null,
  view: 'desk',
  draft: null,
  dirty: false,
  busy: false,
  context: 'guide',
  preview: false
};
const fields = {
  title: 'article-title',
  kind: 'article-kind',
  summary: 'article-summary',
  body: 'article-body',
  slug: 'article-slug'
};
const t = (vi, en) => (document.documentElement.lang === 'en' ? en : vi);
const locale = () => t('vi-VN', 'en-GB');
const frame = document.querySelector('.frame');

function notify(message, error = false) {
  $('notice').textContent = message;
  $('notice').classList.toggle('error', error);
  $('notice').hidden = !message;
}

function element(tag, text, className) {
  const node = document.createElement(tag);
  if (text !== undefined) node.textContent = text;
  if (className) node.className = className;
  return node;
}

function markdown(text, target) {
  target.replaceChildren();
  let paragraph = [],
    list = null,
    fence = '',
    code = null;
  const flush = () => {
    if (paragraph.length) target.append(element('p', paragraph.join('\n')));
    paragraph = [];
    list = null;
  };
  for (const line of String(text || '').split(/\r?\n/)) {
    if (code !== null) {
      if (line.startsWith(fence) && /^`+\s*$/.test(line)) {
        const pre = element('pre');
        pre.append(element('code', code.join('\n')));
        target.append(pre);
        code = null;
      } else code.push(line);
      continue;
    }
    const opening = /^(`{3,})[^`]*$/.exec(line);
    if (opening) {
      flush();
      fence = opening[1];
      code = [];
      continue;
    }
    const heading = line.match(/^(#{1,6})\s+(.+)$/);
    const item = line.match(/^\s*(?:[-*+]\s+|\d+[.)]\s+)(.+)$/);
    if (heading) {
      flush();
      target.append(element('h' + heading[1].length, heading[2]));
    } else if (item) {
      if (paragraph.length) flush();
      const tag = /^\s*\d/.test(line) ? 'ol' : 'ul';
      if (!list || list.tagName.toLowerCase() !== tag) {
        list = element(tag);
        if (tag === 'ol') list.start = Number(line.match(/\d+/)[0]);
        target.append(list);
      }
      list.append(element('li', item[1]));
    } else if (!line.trim()) flush();
    else if (/^>\s?/.test(line)) {
      flush();
      target.append(element('blockquote', line.replace(/^>\s?/, '')));
    } else {
      list = null;
      paragraph.push(line);
    }
  }
  flush();
  if (code !== null) {
    const pre = element('pre');
    pre.append(element('code', code.join('\n')));
    target.append(pre);
  }
}

function slugify(text) {
  return text
    .normalize('NFD')
    .replace(/[\u0300-\u036f]/g, '')
    .replace(/[đĐ]/g, 'd')
    .toLowerCase()
    .replace(/[^a-z0-9]+/g, '-')
    .replace(/^-|-$/g, '')
    .slice(0, 80)
    .replace(/-$/, '');
}

function values() {
  return Object.fromEntries(Object.entries(fields).map(([key, id]) => [key, $(id).value]));
}

function draftPayload() {
  return {
    id: state.draft.id,
    rev: state.draft.rev,
    ...values()
  };
}

function setBusy(busy) {
  state.busy = busy;
  for (const id of ['save-draft', 'prepare-publish', 'new-draft']) $(id).disabled = busy;
  $('confirm-publish').disabled = busy || !$('publish-confirm').checked;
}

function updateWords() {
  const text = $('article-body').value.trim();
  $('word-count').textContent = (text ? text.split(/\s+/).length : 0).toLocaleString(locale()) + t(' từ', ' words');
}

function edited() {
  state.dirty = true;
  $('save-state').textContent = t('Chưa lưu thay đổi', 'Unsaved changes');
  updateWords();
}

function canLeave() {
  if (state.busy || window.fleetUI?.isBusy()) return false;
  if (pendingSave) {
    notify('Chưa xác nhận được lần lưu vừa rồi. Giữ trang này mở và bấm Lưu bản nháp để kiểm tra rồi thử lại.', true);
    return false;
  }
  if (state.view === 'blog' && !window.leaveBlog()) return false;
  return (
    !state.dirty ||
    window.confirm(
      t('Bản nháp có thay đổi chưa lưu. Rời trang này và bỏ các thay đổi vừa viết?', 'Discard unsaved changes to this draft?')
    )
  );
}

function changeView(view) {
  if (state.view === 'remote') window.remote?.close();
  state.view = view;
  $('remote-view').hidden = $('account').hidden = view !== 'remote';
  if (view === 'remote') window.remote.open();
  window.scrollTo(0, 0);
  const work = view === 'desk',
    writing = ['drafts', 'blog', 'editor'].includes(view);
  const library = !work && !writing && view !== 'remote';
  $('writing-menu').hidden = $('blog-links').hidden = !writing;
  $('library-menu').hidden = !library || !!state.library.org;
  $('reading-view').hidden = view === 'inventory' || (!library && view !== 'drafts');
  $('inventory-view').hidden = view !== 'inventory';
  $('editor-view').hidden = view !== 'editor';
  $('desk-view').hidden = document.querySelector('.foot').hidden = !work;
  $('blog-view').hidden = view !== 'blog';
  document.querySelector('.context-panel').hidden = view !== 'editor' && view !== 'profile';
  frame.classList.toggle('work', work);
  frame.classList.toggle('blog', view === 'blog');
  for (const node of document.querySelectorAll('.tabs button')) {
    node.setAttribute('aria-pressed', node.dataset.view === (work || view === 'remote' ? 'desk' : writing ? 'drafts' : 'profile'));
  }
  window.fleetUI?.visibility(view === 'desk');
  if (view === 'blog') window.openBlog?.();
  for (const node of document.querySelectorAll('[data-view]')) {
    const active = node.dataset.view === view;
    node.classList.toggle('active', active);
    if (active) node.setAttribute('aria-current', 'page');
    else node.removeAttribute('aria-current');
  }
  context();
}

function context() {
  if (document.querySelector('.context-panel').hidden) return;
  const guide = t(
    '## Đổi model\n\nSao chép hồ sơ hoặc tải profile.md để dùng trong cuộc trò chuyện mới.',
    '## Switching models\n\nCopy the profile or download profile.md for a new conversation.'
  );
  const text =
    state.context === 'sources'
      ? state.library?.sources ||
        t('Chưa có nguồn. Hồ sơ sẽ hiển thị nguồn tham chiếu khi dữ liệu được bổ sung.', 'No sources yet.')
      : state.context === 'pending'
      ? state.library?.pending || t('Chưa có thông tin chờ duyệt.', 'Nothing to review.')
      : guide;
  markdown(text, $('context-body'));

  if (state.view === 'editor' && state.context === 'guide') {
    const panel = $('context-body');
    panel.replaceChildren(
      element('h2', t('Ghi chú khi viết', 'Writing notes')),
      element(
        'p',
        t('Mở một ghi chú để đối chiếu. Nội dung ở đây được giữ riêng.', 'Open a note for reference. It stays private.')
      )
    );
    for (const note of state.library.knowledge) {
      const item = element('details');
      const body = element('div');
      markdown(note.body, body);
      item.append(element('summary', note.title), body);
      panel.append(item);
    }
  }
  for (const node of document.querySelectorAll('[data-context]')) {
    const active = node.dataset.context === state.context;
    node.classList.toggle('active', active);
    node.setAttribute('aria-selected', active);
  }
}

async function reopenDraft(id) {
  if (state.busy) return;
  setBusy(true);
  try {
    const {draft: latest} = await api('/api/draft', {id});
    if (!latest) throw Error('Không còn tìm thấy bản nháp này.');
    setBusy(false);
    if (!canLeave()) return;
    const index = state.library.drafts.findIndex(item => item.id === id);
    if (index >= 0) state.library.drafts[index] = latest;
    openDraft(latest);
  } catch (error) {
    notify(error.message, true);
  } finally {
    setBusy(false);
  }
}

async function refreshDrafts() {
  if (state.busy || !state.library) return false;
  setBusy(true);
  try {
    state.library.drafts = (await api('/api/library')).drafts || [];

    return true;
  } catch (error) {
    notify(error.message, true);
    return false;
  } finally {
    setBusy(false);
  }
}

async function readView(view) {
  if (!state.library || state.busy) return;
  if (onlineDesk && view === 'desk') view = 'remote';
  if (state.library.org) {
    if (view === 'profile') view = 'inventory';
    if (!['desk', 'inventory'].includes(view)) return;
  }
  if (view === 'drafts' && !(await refreshDrafts())) return;
  if (!canLeave()) return;
  state.dirty = false;
  changeView(view);
  notify('');
  drawReading();
}

function drawReading() {
  const view = state.view;
  if ($('reading-view').hidden || !state.library) return;
  $('profile-actions').hidden = view !== 'profile';
  $('knowledge-search-wrap').hidden = view !== 'knowledge';
  $('page-title').textContent = {
    profile: t('Chân dung', 'Profile'),
    knowledge: t('Kho tri thức', 'Notes'),
    drafts: t('Bản nháp', 'Drafts'),
    pending: t('Cần duyệt', 'For review'),
    sources: t('Nguồn', 'Sources')
  }[view];
  if (view === 'pending' || view === 'sources') markdown(state.library[view], $('reading-body'));
  if (view === 'profile')
    markdown(
      state.library.profile.replace(/^# .+\n+/, '') || 'Hồ sơ đang được chuẩn bị. Nguồn đã kiểm chứng sẽ được bổ sung tại đây.',
      $('reading-body')
    );
  if (view === 'knowledge') drawKnowledge();
  if (view === 'drafts') {
    const target = $('reading-body');
    target.replaceChildren();
    for (const draft of state.library.drafts) {
      const button = element('button', undefined, 'draft-row');
      const text = element('span');
      text.append(
        element('strong', draft.title || t('Bản nháp chưa đặt tên', 'Untitled')),
        element('small', formatDate(draft.updated))
      );
      button.append(text, element('span', draft.pr ? t('Đã tạo PR', 'PR created') : t('Bản nháp', 'Draft'), 'row-status'));
      button.addEventListener('click', () => reopenDraft(draft.id));
      target.append(button);
    }
    if (!state.library.drafts.length)
      target.append(element('p', t('Chưa có bản nháp. Bấm Viết bài để bắt đầu.', 'No drafts yet. Choose New draft to start.')));
  }
}

function drawKnowledge() {
  const query = $('knowledge-search').value.toLocaleLowerCase('vi').trim();
  const target = $('reading-body');
  target.replaceChildren();
  for (const note of state.library.knowledge || []) {
    if (query && !(note.title + '\n' + note.body).toLocaleLowerCase('vi').includes(query)) continue;
    const article = element('article', undefined, 'knowledge-entry');
    article.append(element('h2', note.title));
    const body = element('div');
    markdown(note.body, body);
    article.append(body);
    target.append(article);
  }
  if (!target.childElementCount)
    target.append(
      element(
        'p',
        query
          ? t('Không tìm thấy nội dung phù hợp. Thử một từ khóa khác.', 'No matches. Try another keyword.')
          : t('Kho tri thức đang được chuẩn bị.', 'No notes yet.')
      )
    );
}

function formatDate(date) {
  const d = new Date(date);
  return Number.isFinite(d.getTime())
    ? t('Đã lưu ', 'Saved ') +
        d.toLocaleString(locale(), {
          day: '2-digit',
          month: '2-digit',
          hour: '2-digit',
          minute: '2-digit'
        })
    : t('Chưa lưu', 'Not saved');
}

function mode(preview) {
  state.preview = preview;
  $('article-body').hidden = preview;
  $('article-preview').hidden = !preview;
  $('edit-tab').classList.toggle('active', !preview);
  $('preview-tab').classList.toggle('active', preview);
  $('edit-tab').setAttribute('aria-selected', !preview);
  $('preview-tab').setAttribute('aria-selected', preview);
  if (preview)
    markdown(
      $('article-body').value || t('Nội dung xem trước sẽ xuất hiện ở đây.', 'Your preview will appear here.'),
      $('article-preview')
    );
}

function openDraft(draft) {
  state.draft = {
    ...draft
  };
  state.dirty = false;
  for (const [key, id] of Object.entries(fields)) $(id).value = draft[key] || (key === 'kind' ? 'Note' : '');
  changeView('editor');
  mode(false);
  updateWords();
  $('save-state').textContent = formatDate(draft.updated);
  showPr();
  notify('');
}

function showPr() {
  const node = $('pr-link');
  node.replaceChildren();
  node.hidden = !state.draft?.pr;
  if (!node.hidden) {
    node.append(document.createTextNode(t('Bài đã được gửi để duyệt. ', 'Submitted for review. ')));
    const link = element('a', t('Mở PR bài viết', 'Open PR'));
    try {
      const url = new URL(state.draft.pr);
      if (url.protocol !== 'https:' || url.hostname !== 'github.com') throw Error();
      link.href = url.href;
      link.target = '_blank';
      link.rel = 'noreferrer';
      node.append(link);
    } catch {
      node.textContent = 'Bài đã được gửi để duyệt trên blog.';
    }
  }
}
async function api(path, body) {
  if (onlineDesk) {
    const response = await fetch(path, {
      method: 'POST', cache: 'no-store', redirect: 'error',
      headers: {'Content-Type': 'application/json', 'X-Desk': '1'},
      body: JSON.stringify(body ?? {})
    });
    const result = await response.json();
    if (!response.ok) {
      const error = new Error(response.status === 401
        ? t('Phiên đã hết hạn. Giữ bản đang viết và đăng nhập lại ở tab mới.', 'Session expired. Keep this draft and sign in in a new tab.')
        : result.error || 'Request failed');
      error.status = response.status;
      error.busy = result.busy;
      throw error;
    }
    return result;
  }
  const session = sessionStorage.getItem('desk-session');
  const expired = 'Phiên đã hết hạn. Tải bản nháp về nếu cần rồi mở lại Bàn làm việc.command.';
  if (!session) throw Error(expired);
  const keyBytes = Uint8Array.from(atob(session.replace(/-/g, '+').replace(/_/g, '/') + '='), c => c.charCodeAt(0));
  const key = await crypto.subtle.importKey('raw', keyBytes, 'AES-GCM', false, ['encrypt', 'decrypt']);
  const encode = text => new TextEncoder().encode(text);
  const iv = crypto.getRandomValues(new Uint8Array(12));
  const message = await crypto.subtle.encrypt(
    {name: 'AES-GCM', iv, additionalData: encode(path)},
    key,
    encode(JSON.stringify(body ?? {}))
  );
  let result, response;
  try {
    response = await fetch(path, {
      method: 'POST',
      cache: 'no-store',
      redirect: 'error',
      credentials: 'omit',
      headers: {'Content-Type': 'application/octet-stream', 'X-Desk': '1'},
      body: new Blob([iv, message])
    });
  } catch {
    throw Error(
      'Mất kết nối với Bàn làm việc. Giữ trang này mở và thử lại. Nếu đang lưu, bấm Lưu bản nháp để kiểm tra kết quả lần trước.'
    );
  }
  try {
    const bytes = new Uint8Array(await response.arrayBuffer());
    const context = new Uint8Array([...encode('reply'), ...iv, ...encode(String(response.status))]);
    const plain = await crypto.subtle.decrypt(
      {name: 'AES-GCM', iv: bytes.slice(0, 12), additionalData: context},
      key,
      bytes.slice(12)
    );
    result = JSON.parse(new TextDecoder().decode(plain));
  } catch {
    throw Error(
      'Chưa xác nhận được phản hồi từ Bàn làm việc. Giữ trang này mở và thử lại. Nếu đang lưu, bấm Lưu bản nháp để kiểm tra kết quả lần trước.'
    );
  }
  if (!response.ok) {
    const error = Error(result.error || 'Chưa lưu được. Vui lòng thử lại.');
    error.status = response.status;
    error.busy = result.busy;
    throw error;
  }
  return result;
}

function remember(draft) {
  const index = state.library.drafts.findIndex(item => item.id === draft.id);
  if (index >= 0) state.library.drafts.splice(index, 1);
  state.library.drafts.unshift(draft);
  state.draft = {
    ...draft
  };
  state.dirty = false;
  $('save-state').textContent = formatDate(draft.updated);

  showPr();
}
let pendingSave;
async function save() {
  if (!state.draft || state.busy || $('publish-dialog').open) return false;
  if (!$('article-slug').value.trim())
    $('article-slug').value = slugify($('article-title').value) || 'bai-' + state.draft.id.slice(0, 12);
  if (!$('editor-form').reportValidity()) return false;
  const payload = draftPayload();
  const previousSave = pendingSave;
  setBusy(true);
  $('save-state').textContent = t('Đang lưu...', 'Saving…');
  try {
    let draft;
    if (pendingSave?.id === payload.id && pendingSave.rev === payload.rev) {
      const {draft: latest} = await api('/api/draft', {id: payload.id});
      if (latest && latest.rev === payload.rev + 1 && Object.keys(fields).every(k => latest[k] === pendingSave[k])) {
        if (Object.keys(fields).every(k => latest[k] === payload[k])) draft = latest;
        else {
          state.draft = latest;
          payload.rev = latest.rev;
        }
      }
    }
    pendingSave = payload;
    draft ??= await api('/api/save', payload);
    pendingSave = null;
    const newerEdits =
      JSON.stringify(values()) !== JSON.stringify(Object.fromEntries(Object.keys(fields).map(key => [key, payload[key]])));
    remember(draft);
    if (newerEdits) {
      state.dirty = true;
      $('save-state').textContent = t('Còn thay đổi chưa lưu', 'Unsaved changes');
    } else notify(t('Đã lưu bản nháp.', 'Draft saved.'));
    return !newerEdits;
  } catch (error) {
    if (pendingSave !== payload || error.busy) pendingSave = previousSave;
    else if (error.status) pendingSave = null;
    state.dirty = true;
    $('save-state').textContent = t('Chưa lưu được', 'Save failed');
    notify(error.message, true);
    return false;
  } finally {
    setBusy(false);
  }
}

function download(text, name) {
  const url = URL.createObjectURL(
    new Blob([text], {
      type: 'text/markdown;charset=utf-8'
    })
  );
  const link = element('a');
  link.href = url;
  link.download = name;
  link.click();
  setTimeout(() => URL.revokeObjectURL(url), 1000);
}
async function preparePublish() {
  if (state.busy || !state.draft) return;
  if (state.dirty || state.draft.rev === 0) {
    if (!(await save())) return;
  }
  $('publish-preview').replaceChildren(
    element('h1', state.draft.title),
    element('small', state.draft.kind + ' /writing/' + state.draft.slug + '/'),
    element('p', state.draft.summary)
  );
  $('publish-preview').append(element('pre', state.draft.body));
  $('publish-preview').scrollTop = 0;
  $('publish-confirm').checked = false;
  $('confirm-publish').disabled = true;
  $('publish-error').hidden = true;
  $('publish-dialog').showModal();
}
async function publish() {
  if (state.busy || !$('publish-confirm').checked || state.dirty) return;
  setBusy(true);
  $('publish-error').hidden = true;
  try {
    const draft = await api('/api/publish', {
      id: state.draft.id,
      rev: state.draft.rev,
      confirm: true
    });
    remember(draft);
    $('publish-dialog').close();
    notify(
      t('Đã tạo PR bài viết. Mở PR để kiểm tra và duyệt trước khi xuất bản.', 'PR created. Open it to review before publishing.')
    );
  } catch (error) {
    $('publish-error').textContent = error.message;
    $('publish-error').hidden = false;
  } finally {
    setBusy(false);
  }
}
for (const node of document.querySelectorAll('[data-view]'))
  node.addEventListener('click', () => {
    if (state.view !== node.dataset.view) readView(node.dataset.view);
  });
for (const node of document.querySelectorAll('[data-context]'))
  node.addEventListener('click', () => {
    state.context = node.dataset.context;
    context();
  });
for (const panel of document.querySelectorAll('[role=tablist]')) {
  panel.addEventListener('keydown', event => {
    if (!['ArrowLeft', 'ArrowRight', 'Home', 'End'].includes(event.key) || event.target.role !== 'tab') return;
    event.preventDefault();
    const tabs = Array.from(panel.querySelectorAll('[role=tab]'));
    const index = tabs.indexOf(event.target) + (event.key === 'ArrowLeft' ? -1 : 1);
    const next =
      event.key === 'Home' ? tabs[0] : event.key === 'End' ? tabs[tabs.length - 1] : tabs[(index + tabs.length) % tabs.length];
    next.focus();
    next.click();
  });
}
for (const id of Object.values(fields)) $(id).addEventListener('input', edited);
$('knowledge-search').addEventListener('input', drawKnowledge);
$('new-draft').addEventListener('click', () => {
  if (!state.library || !canLeave()) return;
  openDraft({
    id: crypto.randomUUID().replace(/-/g, ''),
    rev: 0,
    title: '',
    kind: 'Note',
    summary: '',
    body: '',
    slug: '',
    updated: '',
    pr: ''
  });
  $('article-title').focus();
});
$('editor-form').addEventListener('submit', event => {
  event.preventDefault();
  save();
});
$('save-draft').addEventListener('click', save);
$('edit-tab').addEventListener('click', () => mode(false));
$('preview-tab').addEventListener('click', () => mode(true));
$('prepare-publish').addEventListener('click', preparePublish);
$('confirm-publish').addEventListener('click', publish);
$('publish-confirm').addEventListener('change', () => {
  $('confirm-publish').disabled = state.busy || !$('publish-confirm').checked;
});
$('publish-dialog').addEventListener('cancel', event => {
  if (state.busy) event.preventDefault();
});
$('publish-dialog').addEventListener('submit', event => {
  if (state.busy) event.preventDefault();
});
$('copy-profile').addEventListener('click', async () => {
  try {
    await navigator.clipboard.writeText(state.library.profile);
    notify(t('Đã sao chép hồ sơ. Bạn có thể dán vào AI đang dùng.', 'Profile copied. Paste it into your AI chat.'));
  } catch {
    notify(
      t('Trình duyệt chưa cho phép sao chép. Hãy chọn Tải profile.md.', 'Clipboard unavailable. Download profile.md instead.'),
      true
    );
  }
});
$('download-profile').addEventListener('click', () => {
  if (state.library) download(state.library.profile, 'profile.md');
});
$('download-draft').addEventListener('click', () => {
  const draft = values();
  const header = [
    '---',
    'title: ' + JSON.stringify(draft.title),
    'kind: ' + JSON.stringify(draft.kind),
    'summary: ' + JSON.stringify(draft.summary),
    'date: ' + JSON.stringify(new Date().toISOString()),
    'draft: true',
    'pinned: false',
    '---'
  ];
  download(header.join('\n') + '\n\n' + draft.body + '\n', (slugify(draft.slug || draft.title) || 'ban-nhap') + '.md');
});
window.addEventListener('beforeunload', event => {
  if (state.dirty || state.busy || pendingSave || window.fleetUI?.isBusy() || window.blogDirty?.()) {
    event.preventDefault();
    event.returnValue = '';
  }
});
window.addEventListener('focus', () => {
  if (!state.library || state.busy) return;
  if (state.view === 'drafts') readView('drafts');
});
document.addEventListener('keydown', event => {
  if ((event.metaKey || event.ctrlKey) && event.key.toLowerCase() === 's' && state.view === 'editor') {
    event.preventDefault();
    save();
  }
});
const appearance = $('appearance'),
  feedback = $('feedback'),
  file = $('file'),
  strength = $('strength');
const assets = document.querySelectorAll('.asset');

function refreshAppearance() {
  const title = t('Giao diện', 'Appearance');
  $('appearanceTitle').textContent = title;
  $('profile').title = title;
  $('profile').setAttribute('aria-label', t('Đổi ảnh đại diện và hình nền', 'Change profile photo and wallpaper'));
  $('dismiss').setAttribute('aria-label', t('Đóng', 'Close'));
  document.querySelector('#appearance small').textContent = onlineDesk ? t('Ảnh được lưu trên Workspace Web.', 'Photos are stored on Workspace Web.') : t('Ảnh chỉ lưu trên máy này.', 'Photos stay on this Mac.');
  document.querySelector('#intensity label').textContent = t('Độ đậm', 'Opacity');
  $('intensity').hidden = !document.body.classList.contains('has-wallpaper');
  for (const row of assets) {
    const isAvatar = row.dataset.image === 'avatar';
    const name = isAvatar ? t('Ảnh đại diện', 'Profile photo') : t('Hình nền', 'Wallpaper');
    const active = document.body.classList.contains('has-' + row.dataset.image);
    const choose = row.querySelector('.choose'),
      remove = row.querySelector('.remove');
    row.querySelector('strong').textContent = name;
    choose.textContent = active ? t('Đổi ảnh', 'Change') : t('Chọn ảnh', 'Choose');
    choose.setAttribute('aria-label', t(active ? 'Đổi ' : 'Chọn ', active ? 'Change ' : 'Choose ') + name.toLowerCase());
    remove.hidden = !active;
    remove.title = t('Gỡ ', 'Remove ') + name.toLowerCase();
    remove.setAttribute('aria-label', remove.title);
  }
}
function showImage(kind, data) {
  // Large data URLs exceed Chromium's CSS custom property limit.
  const targets = kind === 'avatar' ? '.portrait' : '#wallpaper, .swatch';
  const image = data ? 'url("' + data + '")' : '';
  for (const target of document.querySelectorAll(targets)) target.style.backgroundImage = image;
  document.body.classList.toggle('has-' + kind, !!data);
}
let savingPreference = Promise.resolve();
async function saveSetting(name, value) {
  try {
    savingPreference = savingPreference.catch(() => {}).then(() => api('/api/appearance', {name, value}));
    await savingPreference;
    feedback.textContent = '';
    return true;
  } catch (err) {
    const message = t('Chưa lưu được. Thử lại hoặc chọn ảnh nhỏ hơn.', 'Could not save. Try again or choose a smaller image.');
    if (appearance.open) feedback.textContent = message;
    else notify(message, true);
    return false;
  }
}
function setStrength() {
  document.body.style.setProperty('--strength', strength.value / 100);
  document.querySelector('#intensity output').value = strength.value + '%';
}
$('profile').onclick = () => appearance.showModal();
$('dismiss').onclick = () => appearance.close();
document.querySelector('#appearance .portrait').append(document.querySelector('#profile svg').cloneNode(true));
strength.oninput = setStrength;
strength.onchange = () => saveSetting('strength', strength.value);
for (const row of assets) {
  const kind = row.dataset.image;
  const choose = row.querySelector('.choose'),
    remove = row.querySelector('.remove');
  choose.onclick = () => {
    file.dataset.image = kind;
    file.click();
  };
  remove.innerHTML =
    '<svg aria-hidden="true" viewBox="0 0 24 24"><path d="M3 6h18M9 6V3h6v3M5 6l1 15h12l1-15M10 10v7m4-7v7"/></svg>';
  remove.onclick = async () => {
    remove.disabled = choose.disabled = true;
    const saved = await saveSetting(kind, '');
    remove.disabled = choose.disabled = false;
    if (!saved) return;
    showImage(kind, '');
    refreshAppearance();
    choose.focus();
  };
}
file.onchange = async () => {
  const photo = file.files[0],
    kind = file.dataset.image;
  if (!photo) return;
  file.value = '';
  if (!file.accept.split(',').includes(photo.type)) {
    feedback.textContent = t('Hãy chọn ảnh JPG, PNG, WebP, AVIF hoặc HEIC.', 'Choose a JPG, PNG, WebP, AVIF or HEIC image.');
    return;
  }
  const buttons = appearance.querySelectorAll('.asset button');
  buttons.forEach(b => (b.disabled = true));
  feedback.textContent = '';
  let image;
  try {
    image = await createImageBitmap(photo);
    const canvas = document.createElement('canvas');
    const factor = Math.min(1, (kind === 'avatar' ? 384 : 2560) / Math.max(image.width, image.height));
    canvas.width = Math.max(1, Math.round(image.width * factor));
    canvas.height = Math.max(1, Math.round(image.height * factor));
    canvas.getContext('2d').drawImage(image, 0, 0, canvas.width, canvas.height);
    const data = canvas.toDataURL('image/webp', 0.88);
    if (!data.startsWith('data:image/')) throw Error();
    if (await saveSetting(kind, data)) {
      showImage(kind, data);
      refreshAppearance();
    }
  } catch {
    feedback.textContent = t('Không mở được ảnh này. Thử bản JPG hoặc PNG nhé.', 'Unable to open this photo. Try JPG or PNG.');
  } finally {
    image?.close();
    buttons.forEach(b => (b.disabled = false));
  }
};

const copy = [];
for (const node of document.querySelectorAll('[data-en], [data-label], [data-placeholder]')) {
  if (node.dataset.en) copy.push([node.firstChild, 'data', node.firstChild.data, node.dataset.en]);
  if (node.dataset.label) copy.push([node, 'ariaLabel', node.getAttribute('aria-label'), node.dataset.label]);
  if (node.dataset.placeholder) copy.push([node, 'placeholder', node.placeholder, node.dataset.placeholder]);
}
function setLanguage(lang) {
  document.documentElement.lang = lang;
  document.title = t('Bàn làm việc', 'Workspace');
  for (const [node, key, vi, en] of copy) node[key] = t(vi, en);
  for (const node of document.querySelectorAll('#lang button')) node.setAttribute('aria-pressed', node.lang === lang);
  for (const node of document.querySelectorAll('[data-label]')) node.title = node.ariaLabel;
  refreshAppearance();
  if (state.library) {
    drawReading();
    context();
    if (state.view === 'editor') {
      updateWords();
      $('save-state').textContent = state.dirty ? t('Chưa lưu thay đổi', 'Unsaved changes') : formatDate(state.draft.updated);
      showPr();
    }
  }
  if (state.view === 'remote') window.remote?.translate?.();
  window.inventoryUI?.translate();
  window.fleetUI?.translate();
  window.translateBlog?.();
}
function setLayout(layout) {
  frame.classList.toggle('board', layout === 'board');
  for (const node of document.querySelectorAll('#mode button')) node.setAttribute('aria-pressed', node.dataset.layout === layout);
}
function applyAppearance(prefs) {
  for (const kind of ['avatar', 'wallpaper']) showImage(kind, prefs[kind]);
  strength.value = prefs.strength || 85;
  setStrength();
  setLanguage(prefs.lang || 'vi');
  setLayout(prefs.layout || 'list');
}
for (const node of document.querySelectorAll('#lang button'))
  node.onclick = () => {
    setLanguage(node.lang);
    saveSetting('lang', node.lang);
  };
for (const node of document.querySelectorAll('#mode button'))
  node.onclick = () => {
    setLayout(node.dataset.layout);
    saveSetting('layout', node.dataset.layout);
  };
async function initialize() {
  setBusy(true);
  try {
    const [library, preferences] = await Promise.allSettled([api('/api/library'), api('/api/appearance')]);
    state.library = library.value;
    applyAppearance(preferences.value || {});
    if (library.status === 'rejected') throw library.reason;
    if (state.library.org) {
      document.querySelector('.tabs [data-view="drafts"]').hidden = true;
    }
    document.querySelector('[data-view="blog"]').hidden = !state.library.blog;
    $('prepare-publish').parentElement.hidden = !state.library.blog;
    if (state.library.blogUrl) {
      document.querySelectorAll('#blog-links a').forEach((a, index) => {
        a.href = state.library.blogUrl + (index ? '/' : '/admin/');
        a.hidden = false;
      });
    }
    $('logout').onclick = async () => {
      await api('/api/logout');
      location.replace('/');
    };
    state.library.drafts = state.library.drafts || [];
    setBusy(false);
    readView('desk');
    if (preferences.status === 'rejected') notify(t('Chưa tải được giao diện đã lưu.', 'Could not load saved appearance.'), true);
  } catch (error) {
    $('reading-body').replaceChildren(element('p', 'Chưa tải được workspace. Kiểm tra máy chủ rồi tải lại trang.'));
    notify(error.message, true);
  } finally {
    document.querySelector('.masthead').inert = false;
    setBusy(false);
  }
}
window.blogUI = {api, notify};
function chatContent(job) {
  if (job?.status !== 'done' || typeof job.output !== 'string' || !job.output.trim()) return null;
  let output = job.output.trim();
  if (job.target === 'hub') output = output.replace(/^https:\/\/cc\.khoindq\.com\/#\/s\/[\w]{1,128}(?:\r?\n|$)/, '').trim();
  if (job.target === 'pc' && job.project !== 'scratch') output = output.replace(/\n\n> Snapshot [0-9a-f]{12}$/, '').trim();
  if (!output) return null;
  const heading = output.match(/^#{1,6}\s+(.+?)(?:\s+#+)?(?:\r?\n|$)/);
  const body = output.slice(heading?.[0].length || 0).trim();
  return {title: heading?.[1].trim() || t('Bản nháp từ trò chuyện', 'Draft from chat'), body: body || output};
}
window.startChatDraft = job => {
  const content = chatContent(job);
  return !!content && window.deskUI.createDraft(content.body, content.title);
};
window.deskUI = {
  api,
  notify,
  chatContent,
  createDraft(body, title) {
    if (!state.library || state.library.org || !canLeave()) return false;
    openDraft({
      id: crypto.randomUUID().replace(/-/g, ''),
      rev: 0,
      title: title || '',
      kind: 'Note',
      summary: '',
      body,
      slug: '',
      updated: '',
      pr: ''
    });
    edited();
    $('article-title').focus();
    return true;
  }
};
document.addEventListener('DOMContentLoaded', initialize, {once: true});

$('office-preview').onclick = () => window.open('/office#' + document.documentElement.lang, '_blank', 'noopener,noreferrer');
