'use strict';
const picker = document.querySelector('input');
const statusLine = document.querySelector('[role=status]');
let documentView;
let english = document.documentElement.lang === 'en';
const labels = [...document.querySelectorAll('[data-en]')].filter(node => node !== statusLine).map(node => [node, node.innerHTML]);
const t = (vi, en) => english ? en : vi;
let currentStatus = ['Xem riêng trên máy này', 'Private preview on this device'];
function setStatus(vi, en = vi) {
  currentStatus = [vi, en];
  statusLine.textContent = t(vi, en);
}
function language() {
  document.documentElement.lang = english ? 'en' : 'vi';
  for (const [node, vi] of labels) node.innerHTML = english ? node.dataset.en : vi;
  setStatus(...currentStatus);
  document.querySelector('#language').textContent = english ? 'VI' : 'EN';
}
document.querySelector('#language').onclick = () => { english = !english; language(); };
language();
document.querySelector('button').onclick = () => picker.click();
picker.onchange = () => {
  const file = picker.files[0];
  if (!file) return;
  picker.value = '';
  if (!/\.(docx|pptx|xlsx)$/i.test(file.name) || !file.size || file.size > 25 * 1024 * 1024) {
    setStatus('Chọn DOCX, PPTX hoặc XLSX tối đa 25 MB.', 'Choose DOCX, PPTX or XLSX, up to 25 MB.');
    return;
  }
  if (!window.OfficeEngine) {
    setStatus('Chưa cài bộ xem. Chạy python install_office.py rồi thử lại.', 'Preview unavailable. Run python install_office.py and retry.');
    return;
  }
  documentView?.destroy();
  const viewer = document.createElement('div');
  viewer.id = 'viewer';
  setStatus('Đang mở...', 'Opening...');
  document.querySelector('main').replaceChildren(viewer);
  documentView = OfficeEngine.mount(viewer, {
    src: file, name: file.name, style: {height:'100%'}, editable:false, allowEdit:false, allowSave:false, allowDownload:false, comments:false, fileMenu:false, allowOpen:false,
    worker: false,
    onError() { setStatus('Không đọc được tệp này.', 'This file could not be opened.'); },
    onLoad() { setStatus(file.name); }
  });
};
