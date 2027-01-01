'use strict';
async function login(event) {
  event.preventDefault();
  const google = event.currentTarget.id === 'google';
  const input = document.querySelector('#key');
  const btn = google ? event.currentTarget : document.querySelector('form button');
  btn.disabled = true;
  try {
    const result = await fetch('/api/login', {
      method: 'POST', redirect: 'error',
      headers: {'Content-Type': 'application/json', 'X-Desk': '1'},
      body: JSON.stringify(google ? {method: 'google'} : {key: input.value.trim()})
    });
    if (!result.ok) throw Error();
    if (google) location.assign((await result.json()).url);
    else location.replace('/');
  } catch {
    document.querySelector('[role=alert]').textContent = google
      ? 'Không mở được Google. Vui lòng thử lại.' : 'Kiểm tra khoá cá nhân và kết nối.';
    if (!google) input.select();
    btn.disabled = false;
  }
}
document.querySelector('form').onsubmit = login;
document.querySelector('#google').onclick = login;
window.addEventListener('pageshow', () => { document.querySelector('#google').disabled = false; });
