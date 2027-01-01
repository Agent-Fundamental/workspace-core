'use strict';
const picker = document.querySelector('input');
const statusLine = document.querySelector('[role=status]');
let documentView;
let english = location.hash === '#en';
const labels = [...document.querySelectorAll('[data-en]')].map(node => [node, node.innerHTML]);
const t = (vi, en) => english ? en : vi;
function language() {
  document.documentElement.lang = english ? 'en' : 'vi';
  for (const [node, vi] of labels) {
    if (node === statusLine && statusLine.dataset.active) continue;
    node.innerHTML = english ? node.dataset.en : vi;
  }
  document.querySelector('#language').textContent = english ? 'VI' : 'EN';
}
document.querySelector('#language').onclick = () => { english = !english; language(); };
language();
document.querySelector('button').onclick = () => picker.click();
picker.onchange = () => {
  const file = picker.files[0];
  if (!file) return;
  picker.value = '';
  statusLine.dataset.active = 'true';
  if (!/\.(docx|pptx|xlsx)$/i.test(file.name) || !file.size || file.size > 25 * 1024 * 1024) {
    statusLine.textContent = t('Chọn DOCX, PPTX hoặc XLSX tối đa 25 MB.', 'Choose DOCX, PPTX or XLSX, up to 25 MB.');
    return;
  }
  if (!window.OfficeEngine) {
    statusLine.textContent = t('Chưa cài bộ xem. Chạy python install_office.py rồi thử lại.', 'Preview unavailable. Run python install_office.py and retry.');
    return;
  }
  documentView?.destroy();
  const viewer = document.createElement('div');
  viewer.id = 'viewer';
  statusLine.textContent = t('Đang mở...', 'Opening...');
  document.querySelector('main').replaceChildren(viewer);
  documentView = OfficeEngine.mount(viewer, {
    src: file, name: file.name, style: {height:'100%'}, editable:false, allowSave:false, allowDownload:false, comments:false, fileMenu:false,
    worker: false,
    onError() { statusLine.textContent = t('Không đọc được tệp này.', 'This file could not be opened.'); },
    onLoad() { statusLine.textContent = file.name; }
  });
};
