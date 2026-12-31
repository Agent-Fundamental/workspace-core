'use strict';
(() => {
  const node = id => document.getElementById(id);
  const dialog = node('hub-dialog');
  const input = node('hub-url');
  const openLink = node('hub-open');
  const toggle = node('hub-qr-toggle');
  const image = node('hub-qr');
  const status = node('hub-status');
  const home = 'https://cc.khoindq.com/#/';
  const sessionURL = url => typeof url === 'string' && /^https:\/\/cc\.khoindq\.com\/#\/s\/[A-Za-z0-9_]{1,128}$/.test(url);
  let personal = false;
  let task = '', runId = '';
  let generation = 0;
  let pendingWrite = Promise.resolve();
  let qr = '';

  function clearTarget() {
    openLink.hidden = toggle.hidden = image.hidden = true;
    openLink.removeAttribute('href');
    image.removeAttribute('src');
    toggle.setAttribute('aria-expanded', 'false');
    qr = '';
    node('phone').hidden = true;
    node('phone').open = false;
    clearPhone();
  }

  let expiry;
  function clearPhone() {
    clearTimeout(expiry);
    node('phone-qr').hidden = true;
    node('phone-qr').removeAttribute('src');
  }
  async function phone(action) {
    const request = generation;
    const current = () => request === generation && dialog.open && personal;
    const pair = node('phone-pair'), revoke = node('phone-revoke');
    clearPhone();
    pair.disabled = revoke.disabled = true;
    try {
      const result = await window.deskUI.api('/api/hub', {id:task, run:runId, action});
      if (!current()) return;
      node('phone').hidden = !result.running && !result.active;
      pair.hidden = !result.running;
      revoke.hidden = !result.active;
      if (result.qr) {
        image.hidden = true;
        image.removeAttribute('src');
        toggle.setAttribute('aria-expanded', 'false');
        node('phone-qr').src = result.qr;
        node('phone-qr').hidden = false;
        expiry = setTimeout(clearPhone, 120000);
      }
      status.textContent = action === 'revoke' ? t('Đã hủy quyền.', 'Access revoked.') : '';
    } catch (err) {
      if (current()) status.textContent = err.message;
    } finally {
      if (current()) pair.disabled = revoke.disabled = false;
    }
  }
  node('phone-pair').onclick = () => {
    if (window.confirm(t('Bật Tailscale Serve trên Mac cá nhân để điều khiển phiên này? Mã mới ngắt điện thoại cũ.',
                         'Start Tailscale Serve on your personal Mac for this run? This replaces previous access.'))) phone('pair');
  };
  node('phone-revoke').onclick = () => phone('revoke');

  async function update(action, url) {
    const request = ++generation;
    const id = task;
    const current = () => request === generation && dialog.open && personal;
    const api = body => window.deskUI.api('/api/hub', body);
    clearTarget();
    node('hub-unlink').hidden = true;
    node('hub-link').disabled = input.disabled = true;
    status.textContent = t('Đang tải...', 'Loading...');
    try {
      await pendingWrite;
      if (!current()) return;
      let result;
      if (action === 'link') {
        const write = api({action, id, url});
        pendingWrite = write.catch(() => {});
        result = await write;
      } else {
        result = await api({action, id});
      }
      if (!current()) return;
      const usePhone = id && result.phone;
      const linked = id && sessionURL(result.url);
      if (id && !linked && result.url !== '') throw Error();
      input.value = linked ? result.url : '';
      node('hub-unlink').hidden = !linked;
      if (id && !linked) result = await api({action: 'get', id: ''});
      if (!current()) return;
      if (!linked && result.url !== home) throw Error();
      openLink.href = result.url;
      openLink.textContent = linked ? t('Mở phiên', 'Open session') : t('Trang chủ', 'Home');
      openLink.hidden = false;
      if (typeof result.qr === 'string' && /^data:image\/png;base64,[A-Za-z0-9+/]+={0,2}$/.test(result.qr)) qr = result.qr;
      toggle.hidden = !qr;
      status.textContent = '';
      if (usePhone) await phone('phone');
    } catch {
      if (current()) status.textContent = t('Không thể cập nhật CC Hub. Hãy thử lại.', 'Could not update CC Hub. Try again.');
    } finally {
      if (current()) node('hub-link').disabled = input.disabled = false;
    }
  }

  node('hub-form').onsubmit = event => {
    event.preventDefault();
    if (!dialog.open || !personal || !task || input.disabled) return;
    if (!sessionURL(input.value)) {
      input.setCustomValidity(t('Nhập URL phiên CC Hub hợp lệ.', 'Enter a valid CC Hub session URL.'));
      input.reportValidity();
      return;
    }
    update('link', input.value);
  };
  input.oninput = () => input.setCustomValidity('');
  node('hub-unlink').onclick = () => {
    if (dialog.open && personal && task && !input.disabled) update('link', '');
  };
  toggle.onclick = () => {
    if (!qr) return;
    image.hidden = !image.hidden;
    if (image.hidden) image.removeAttribute('src');
    else {
      clearPhone();
      image.src = qr;
    }
    toggle.setAttribute('aria-expanded', String(!image.hidden));
  };
  node('hub-close').onclick = () => dialog.close();
  dialog.onclose = () => {
    if (dialog.open) return;
    ++generation;
    task = runId = input.value = status.textContent = '';
    clearTarget();
  };
  window.hubUI = {
    setPersonal(value) {
      personal = value;
      node('hub-home').hidden = node('fleet-hub').hidden = !value;
      if (!value && dialog.open) dialog.close();
    },
    open(id, run = '') {
      if (!personal || dialog.open) return;
      task = id;
      runId = run;
      input.value = '';
      input.setCustomValidity('');
      node('hub-form').hidden = !id;
      image.alt = t('Mã QR CC Hub', 'CC Hub QR code');
      dialog.showModal();
      update('get');
    }
  };
})();
