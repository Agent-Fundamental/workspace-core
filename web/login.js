'use strict';
document.querySelector('form').onsubmit = async event => {
  event.preventDefault();
  const input = document.querySelector('#key');
  const btn = document.querySelector('button');
  btn.disabled = true;
  try {
    const result = await fetch('/api/login', {
      method: 'POST', redirect: 'error',
      headers: {'Content-Type': 'application/json', 'X-Desk': '1'},
      body: JSON.stringify({key: input.value.trim()})
    });
    if (!result.ok) throw Error();
    location.replace('/');
  } catch {
    document.querySelector('[role=alert]').textContent = 'Kiểm tra khoá cá nhân và kết nối.';
    input.select();
    btn.disabled = false;
  }
};
