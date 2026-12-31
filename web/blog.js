'use strict';
(() => {
  const state = {loaded: false, dirty: false, busy: false, entries: [], media: [], entry: null};
  const root = document.getElementById('blog-view');
  const el = (tag, text) => {
    const node = document.createElement(tag);
    if (Array.isArray(text)) {
      node.dataset.vi = text[0];
      node.dataset.en = text[1];
      node.textContent = t(...text);
    } else if (text !== undefined) node.textContent = text;
    return node;
  };
  window.translateBlog = () => {
    for (const node of root.querySelectorAll('[data-vi]')) {
      const label = Array.from(node.childNodes).find(child => child.nodeType === Node.TEXT_NODE);
      if (label) label.data = t(node.dataset.vi, node.dataset.en);
    }
    root.querySelector('nav')?.setAttribute('aria-label', t('Nội dung blog', 'Blog content'));
  };
  const call = body => window.blogUI.api('/api/blog', body);
  const notify = (message, error = false) => window.blogUI.notify(message, error);
  const edited = () => {
    state.dirty = true;
    const submit = document.getElementById('blog-prepare');
    if (submit) submit.disabled = false;
  };
  const guard = () =>
    !state.busy && (!state.dirty || window.confirm(t('Bỏ các thay đổi blog chưa gửi?', 'Discard unsubmitted blog edits?')));
  const run = async task => {
    if (state.busy) return;
    state.busy = true;
    root.setAttribute('aria-busy', 'true');
    const form = document.getElementById('blog-form');
    if (form) form.inert = true;
    try {
      await task();
    } catch (error) {
      notify(error.message, true);
    } finally {
      state.busy = false;
      if (form) form.inert = false;
      root.setAttribute('aria-busy', 'false');
    }
  };
  const button = (text, action) => {
    const node = el('button', text);
    node.type = 'button';
    node.addEventListener('click', action);
    return node;
  };
  const originals = new WeakMap();
  function fieldValue(input) {
    if (input.type === 'checkbox') return input.checked;
    const original = originals.get(input);
    return original !== undefined && input.value === original.replace(/\r\n?/g, '\n') ? original : input.value;
  }
  function field(parent, key, label, value, type = 'text') {
    const wrap = el('label', label);
    const input = el(type === 'textarea' ? 'textarea' : 'input');
    input.id = 'blog-' + key;
    input.name = key;
    if (type !== 'textarea') input.type = type;
    if (type === 'checkbox') input.checked = value === true;
    else input.value = value ?? '';
    if (type === 'textarea' && typeof value === 'string') originals.set(input, value);
    input.addEventListener('input', edited);
    wrap.append(input);
    parent.append(wrap);
    return input;
  }
  function mediaField(parent, key, label, value) {
    const wrap = el('label', label);
    const select = el('select');
    select.id = 'blog-' + key;
    for (const path of ['', ...state.media]) {
      const option = el('option', path || ['Chọn ảnh', 'Choose a photo']);
      option.value = path;
      select.append(option);
    }
    select.value = value || '';
    if (value && !state.media.includes(value)) {
      const option = el('option', value + t(' (không có trong thư viện)', ' (not in the library)'));
      option.value = value;
      select.append(option);
      select.value = value;
    }
    select.addEventListener('change', edited);
    wrap.append(select);
    parent.append(wrap);
    return select;
  }
  function listEditor(parent, key, items, update = false) {
    const group = el('fieldset');
    group.id = 'blog-' + key;
    group.append(el('legend', update ? ['Các cập nhật tiếp nối', 'Updates'] : ['Danh sách ảnh', 'Photos']));
    const rows = el('div');
    group.append(rows);
    const add = item => {
      const row = el('div');
      row.className = 'blog-list-row';
      if (update) {
        field(
          row,
          key + '-date-' + crypto.randomUUID(),
          ['Ngày (ISO 8601)', 'Date (ISO 8601)'],
          item.date || new Date().toISOString()
        );
        field(row, key + '-body-' + crypto.randomUUID(), ['Nội dung Markdown', 'Markdown body'], item.body || '', 'textarea');
      } else {
        mediaField(row, key + '-image-' + crypto.randomUUID(), ['Ảnh', 'Photo'], item.image);
        field(row, key + '-caption-' + crypto.randomUUID(), ['Chú thích', 'Caption'], item.caption);
      }
      row.append(
        button(['Xóa mục', 'Remove'], () => {
          if (state.busy) return;
          row.remove();
          edited();
        })
      );
      rows.append(row);
    };
    for (const item of items || []) add(item);
    group.append(
      button(update ? ['Thêm cập nhật', 'Add update'] : ['Thêm ảnh', 'Add photo'], () => {
        if (state.busy) return;
        add({});
        edited();
      })
    );
    parent.append(group);
    return () =>
      [...rows.children].map(row => {
        const inputs = row.querySelectorAll('input,textarea,select');
        return update ? {date: inputs[0].value, body: fieldValue(inputs[1])} : {image: inputs[0].value, caption: inputs[1].value};
      });
  }
  function drawEditor() {
    const host = document.getElementById('blog-editor');
    host.replaceChildren();
    const entry = state.entry;
    if (!entry) {
      host.append(
        el(
          'p',
          state.entries.length
            ? ['Chọn bài viết hoặc album để sửa.', 'Select a post or album to edit.']
            : ['Chưa có bài viết hay album trên nhánh chính.', 'No posts or albums on the main branch yet.']
        )
      );
      return;
    }
    host.append(
      el('h2', entry.path === 'content/profile.json' ? ['Hồ sơ công khai trên blog', 'Public blog profile'] : entry.path)
    );
    const form = el('form');
    form.id = 'blog-form';
    const data = entry.data;
    const profile = entry.path.endsWith('.json');
    const post = entry.path.includes('/posts/');
    const inputs = {};
    if (profile) {
      inputs.name = field(form, 'name', ['Tên công khai', 'Public name'], data.name);
      inputs.description = field(form, 'description', ['Mô tả công khai', 'Public bio'], data.description, 'textarea');
    } else {
      inputs.title = field(form, 'title', ['Tiêu đề', 'Title'], data.title);
      inputs.date = field(form, 'date', ['Ngày (ISO 8601, có múi giờ)', 'Date (ISO 8601 with time zone)'], data.date);
      inputs.draft = field(
        form,
        'draft',
        ['Ẩn khỏi website (draft)', 'Hide on website (draft)'],
        data.draft !== false,
        'checkbox'
      );
      if (post) {
        const wrap = el('label', ['Loại bài', 'Post type']);
        inputs.kind = el('select');
        inputs.kind.id = 'blog-kind';
        for (const value of ['Note', 'Essay']) {
          const option = el('option', value);
          option.value = value;
          inputs.kind.append(option);
        }
        inputs.kind.value = data.kind || 'Note';
        inputs.kind.addEventListener('change', edited);
        wrap.append(inputs.kind);
        form.append(wrap);
        inputs.summary = field(form, 'summary', ['Tóm tắt', 'Summary'], data.summary, 'textarea');
        inputs.pinned = field(form, 'pinned', ['Ghim bài', 'Pin post'], data.pinned, 'checkbox');
      } else {
        inputs.location = field(form, 'location', ['Địa điểm', 'Place'], data.location);
        inputs.cover = mediaField(form, 'cover', ['Ảnh bìa', 'Cover photo'], data.cover);
      }
      inputs.body = field(form, 'body', ['Nội dung Markdown', 'Markdown body'], data.body, 'textarea');
    }
    const list = listEditor(form, post ? 'updates' : 'photos', data[post ? 'updates' : 'photos'], post);
    form.append(
      el('p', [
        'Chưa ghi lên GitHub. Bước tiếp theo hiển thị nội dung và chênh lệch để xác nhận.',
        'Review the changes before submitting to GitHub.'
      ])
    );
    const submit = el('button', ['Xem trước và chênh lệch', 'Preview changes']);
    submit.type = 'submit';
    submit.id = 'blog-prepare';
    form.append(submit);
    form.addEventListener('submit', event => {
      event.preventDefault();
      run(async () => {
        if (submit.disabled) return;
        const next = Object.fromEntries(
          Object.entries(inputs).map(([key, input]) => [key, fieldValue(input)])
        );
        next[post ? 'updates' : 'photos'] = list();
        const result = await call({action: 'prepare', path: entry.path, base: entry.base, sha: entry.sha, data: next});
        showReview(result, next);
      });
    });
    host.append(form);
  }
  function showReview(result, data) {
    document.getElementById('blog-review')?.remove();
    const dialog = el('dialog');
    dialog.id = 'blog-review';
    dialog.setAttribute('aria-label', t('Duyệt thay đổi blog', 'Review blog changes'));
    dialog.append(el('h2', ['Duyệt một tệp trước khi tạo PR', 'Review this file before creating a PR']), el('p', result.warning));
    const tabs = el('div');
    const preview = el('pre', result.preview);
    preview.id = 'blog-preview';
    const diff = el('pre', result.diff);
    diff.id = 'blog-diff';
    dialog.append(
      el('h3', ['Nội dung xem trước (Markdown và metadata)', 'Preview (Markdown and metadata)']),
      preview,
      el('h3', ['Chênh lệch đầy đủ', 'Full diff']),
      diff
    );
    const label = el('label', [
      'Tôi đã xem toàn bộ thay đổi và đồng ý khả năng có bản xem trước công khai trên Cloudflare.',
      'I reviewed the changes and agree to a possible public preview on Cloudflare.'
    ]);
    const check = el('input');
    check.type = 'checkbox';
    check.id = 'blog-confirm-check';
    label.prepend(check);
    dialog.append(label);
    const send = button(['Tạo PR bản nháp', 'Create draft PR'], () =>
      run(async () => {
        if (!check.checked) return;
        check.disabled = true;
        send.disabled = true;
        cancel.disabled = true;
        try {
          const response = await call({action: 'confirm', token: result.token, confirm: true});
          if (!/^https:\/\/github\.com\/[\w.-]+\/[\w.-]+\/pull\/[1-9][0-9]*$/.test(response.pr))
            throw Error(t('Địa chỉ PR không hợp lệ.', 'Invalid PR address.'));
          state.entry.data = data;
          state.dirty = false;
          dialog.close();
          document.getElementById('blog-prepare').disabled = true;
          const link = el('a', ['Mở PR để duyệt', 'Review PR']);
          link.href = response.pr;
          link.target = '_blank';
          link.rel = 'noreferrer';
          document.getElementById('blog-editor').append(link);
          notify(t('Đã tạo PR bản nháp. Chưa xuất bản hoặc gộp vào main.', 'Draft PR created. Nothing was merged or published.'));
        } finally {
          check.disabled = false;
          send.disabled = !check.checked;
          cancel.disabled = false;
        }
      })
    );
    send.id = 'blog-confirm';
    send.disabled = true;
    check.addEventListener('change', () => {
      send.disabled = !check.checked;
    });
    const cancel = button(['Quay lại sửa', 'Back to editor'], () => {
      if (!state.busy) dialog.close();
    });
    dialog.addEventListener('cancel', event => {
      if (state.busy) event.preventDefault();
    });
    tabs.append(cancel, send);
    dialog.append(tabs);
    root.append(dialog);
    dialog.showModal();
  }
  async function open(path) {
    if (!guard()) return;
    await run(async () => {
      state.entry = await call({action: 'read', path});
      state.dirty = false;
      drawEditor();
    });
  }
  async function create(collection) {
    if (!guard()) return;
    const slug = window.prompt(
      t('Tên đường dẫn: chữ thường, số và dấu gạch nối (-)', 'Enter a slug using lowercase letters, numbers and hyphens (-)')
    );
    if (!slug) return;
    if (!/^[a-z0-9]+(?:-[a-z0-9]+)*$/.test(slug) || slug.length > 80) {
      notify(t('Tên đường dẫn không hợp lệ.', 'Invalid slug.'), true);
      return;
    }
    const path = 'content/' + collection + '/' + slug + '.md';
    if (state.entries.some(entry => entry.path === path)) {
      notify(t('Đường dẫn đã có. Chọn mục hiện có để sửa.', 'Slug already in use. Select the existing entry.'), true);
      return;
    }
    await run(async () => {
      const fresh = await call({action: 'read', path});
      if (fresh.sha !== null) throw Error(t('Đường dẫn đã có. Tải lại danh sách.', 'Slug already in use. Reload the list.'));
      state.entry = fresh;
      state.dirty = false;
      drawEditor();
    });
  }
  function draw() {
    const header = el('header');
    header.className = 'studio-heading';
    header.append(el('h1', 'Blog'));
    root.replaceChildren(header);
    const toolbar = el('div');
    toolbar.className = 'blog-toolbar';
    toolbar.append(
      button(['Bài mới', 'New post'], () => create('posts')),
      button(['Album mới', 'New album'], () => create('albums')),
      button(['Hồ sơ blog', 'Blog profile'], () => open('content/profile.json')),
      button(['Tải lại danh sách', 'Refresh list'], () => {
        if (guard()) load();
      })
    );
    header.append(toolbar);
    const layout = el('div');
    layout.className = 'blog-layout';
    const nav = el('nav');
    nav.setAttribute('aria-label', t('Nội dung blog', 'Blog content'));
    nav.id = 'blog-list';
    for (const [folder, label] of [
      ['posts', ['Bài viết', 'Posts']],
      ['albums', 'Album']
    ]) {
      const items = state.entries.filter(entry => entry.path.startsWith('content/' + folder + '/'));
      if (!items.length) continue;
      nav.append(el('h2', label));
      for (const item of items) nav.append(button(item.path.split('/').pop().replace(/\.md$/, ''), () => open(item.path)));
    }
    nav.hidden = !state.entries.length;
    const editor = el('div');
    editor.id = 'blog-editor';
    layout.append(nav, editor);
    root.append(layout);
    drawEditor();
  }
  async function load() {
    await run(async () => {
      const result = await call({action: 'list'});
      state.entries = result.entries.filter(item => item.path !== 'content/profile.json');
      state.media = result.media;
      state.loaded = true;
      state.entry = null;
      state.dirty = false;
      draw();
    });
  }
  window.openBlog = () => {
    if (!state.loaded) {
      root.replaceChildren(
        el('h1', 'Blog'),
        el('p', ['Đang lấy nội dung từ GitHub...', 'Loading from GitHub…']),
        button(['Thử lại', 'Retry'], load)
      );
      load();
    }
  };
  window.blogDirty = () => state.dirty || state.busy;
  window.leaveBlog = () => {
    if (!guard()) return false;
    if (state.dirty) {
      state.entry = null;
      state.dirty = false;
      drawEditor();
    }
    return true;
  };
})();
