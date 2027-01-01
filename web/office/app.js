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
  statusLine.title = statusLine.textContent;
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
async function officeFile(file) {
  const extension = /\.(docx|xlsx|pptx)$/i.exec(file.name)?.[1].toLowerCase();
  if (!extension || !file.size || file.size > 25 * 1024 * 1024) return false;
  try {
    const data = await file.arrayBuffer(), view = new DataView(data);
    if (view.byteLength < 22 || view.getUint32(0, true) !== 0x04034b50) return false;
    let end = view.byteLength - 22;
    const first = Math.max(0, end - 65535);
    while (end >= first && (view.getUint32(end, true) !== 0x06054b50
      || end + 22 + view.getUint16(end + 20, true) !== view.byteLength)) end--;
    if (end < first || view.getUint16(end + 4, true) || view.getUint16(end + 6, true)) return false;
    const count = view.getUint16(end + 10, true);
    if (count === 65535 || count !== view.getUint16(end + 8, true)) return false;
    let at = view.getUint32(end + 16, true);
    const limit = at + view.getUint32(end + 12, true), names = new Set();
    if (limit !== end) return false;
    for (let i = 0; i < count; i++) {
      if (at + 46 > limit || view.getUint32(at, true) !== 0x02014b50) return false;
      if (view.getUint16(at + 6, true) >= 45 || (view.getUint16(at + 8, true) & 0x41)
        || [20, 24, 42].some(offset => view.getUint32(at + offset, true) === 0xffffffff)) return false;
      const length = view.getUint16(at + 28, true);
      const next = at + 46 + length + view.getUint16(at + 30, true) + view.getUint16(at + 32, true);
      if (next > limit) return false;
      names.add(new TextDecoder().decode(new Uint8Array(data, at + 46, length)));
      at = next;
    }
    // ponytail: conventional parts only; add relationship parsing after a real compatibility need.
    const parts = {docx:'word/document.xml', xlsx:'xl/workbook.xml', pptx:'ppt/presentation.xml'};
    return at === limit && names.has('[Content_Types].xml') && names.has(parts[extension])
      && Object.values(parts).filter(name => names.has(name)).length === 1;
  } catch { return false; }
}
let opening = 0;
picker.onchange = async () => {
  const file = picker.files[0];
  if (!file) return;
  picker.value = '';
  const attempt = ++opening;
  const valid = await officeFile(file);
  if (attempt !== opening) return;
  if (!valid) {
    setStatus('Chọn DOCX/XLSX/PPTX thông dụng tối đa 25 MB: không mã hóa, không ZIP64, đường dẫn thành phần chuẩn.',
      'Choose a common DOCX/XLSX/PPTX up to 25 MB: unencrypted, non-ZIP64, standard part paths.');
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
    onError() { if (attempt === opening) setStatus('Không đọc được tệp này.', 'This file could not be opened.'); },
    onLoad() { if (attempt === opening) setStatus(file.name); }
  });
};
