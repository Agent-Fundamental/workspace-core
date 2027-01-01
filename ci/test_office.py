from pathlib import Path
import pytest
import desk
import gateway
import install_office


def test_office_isolation():
    assert "/office" not in gateway.PUBLIC
    assert set(desk.office.ASSETS) - {"/office"} <= gateway.PUBLIC
    assert all(desk.ASSETS[path] == value for path, value in desk.office.ASSETS.items())
    from starlette.responses import FileResponse
    assert isinstance(gateway.office_response('office/app.js', 'text/javascript'), FileResponse)
    csp = desk.office.CSP
    assert 'sandbox allow-scripts;' in csp
    assert 'allow-same-origin' not in csp
    assert "script-src 'self'" not in csp
    assert "script-src 'unsafe-inline'" in csp
    assert "connect-src 'none'" in csp
    assert "frame-src 'none'" in csp
    assert '<iframe title="Office preview" sandbox="allow-scripts">' in Path('web/office/index.html').read_text()
    assert "frame-ancestors 'none'" in csp
    assert '!office.py' in Path('.dockerignore').read_text()
    assert '!install_office.py' in Path('.dockerignore').read_text()
    assert 'sandbox' not in gateway.HEADERS['Content-Security-Policy']
    app = Path('web/office/app.js').read_text()
    assert 'worker: false' in app
    assert '25 * 1024 * 1024' in app
    assert 'editable:false' in app
    assert 'allowEdit:false' in app
    with pytest.raises(ValueError, match='checksum'):
        install_office.install(b'untrusted bundle')


def test_picker_validation():
    import shutil
    import subprocess
    if not shutil.which('node'):
        pytest.skip('Requires Node.js')
    subprocess.run(['node', '-e', r"""
const assert = require('node:assert/strict');
(async () => {
const elements = {};
const element = selector => elements[selector] ||= {dataset:{}, files:[], textContent:'', click(){}};
let mounted = 0;
const engine = {mount(node, options) {
  mounted++;
  assert.equal(options.editable, false);
  assert.equal(options.allowEdit, false);
  assert.equal(options.comments, false);
  assert.equal(options.fileMenu, false);
  assert.equal(options.allowOpen, false);
  assert.equal(options.worker, false);
  return {destroy(){}};
}};
const document = {querySelector:element, querySelectorAll:()=>[], documentElement:{lang:'en'},
  createElement:()=>({})};
element('main').replaceChildren = () => {};
require('node:vm').runInNewContext(require('node:fs').readFileSync('web/office/app.js','utf8'),
  {document, TextDecoder, location:{hash:'#en'}, window:{OfficeEngine:engine}, OfficeEngine:engine});
for (const file of [{name:'bad.html',size:1},{name:'big.docx',size:26214401},{name:'empty.xlsx',size:0}]) {
  element('input').files = [file]; await element('input').onchange();
}
assert.equal(mounted,0);
element('#language').onclick();
assert.match(element('[role=status]').textContent, /Chọn/);
element('#language').onclick();
assert.match(element('[role=status]').textContent, /Choose/);
const central = name => {
  const bytes = Buffer.alloc(46 + name.length);
  bytes.writeUInt32LE(0x02014b50,0); bytes.writeUInt16LE(name.length,28); bytes.write(name,46);
  return bytes;
};
const directory = Buffer.concat(['[Content_Types].xml','word/document.xml'].map(central));
const end = Buffer.alloc(22); end.writeUInt32LE(0x06054b50,0);
end.writeUInt16LE(2,8); end.writeUInt16LE(2,10);
end.writeUInt32LE(directory.length,12); end.writeUInt32LE(4,16);
const bytes = Buffer.concat([Buffer.from([0x50,0x4b,0x03,0x04]),directory,end]);
element('input').files = [{name:'safe.DOCX',size:26214400,
  arrayBuffer:async()=>bytes.buffer.slice(bytes.byteOffset,bytes.byteOffset+bytes.length)}];
await element('input').onchange();
assert.equal(mounted,1);
element('input').files = [{name:'renamed.xlsx',size:bytes.length,
  arrayBuffer:async()=>bytes.buffer.slice(bytes.byteOffset,bytes.byteOffset+bytes.length)}];
await element('input').onchange();
assert.equal(mounted,1);
const comment = Buffer.alloc(40); comment.writeUInt32LE(0x06054b50,5);
const commentedEnd = Buffer.from(end); commentedEnd.writeUInt16LE(comment.length,20);
for (const [data, expected] of [
  [Buffer.concat([bytes.subarray(0,-22),commentedEnd,comment]),2],
  [(() => {const copy=Buffer.from(bytes);copy.writeUInt16LE(1,12);return copy})(),2],
  [(() => {const copy=Buffer.from(bytes);copy.writeUInt16LE(45,10);return copy})(),2]
]) {
  element('input').files = [{name:'trial.docx',size:data.length,
    arrayBuffer:async()=>data.buffer.slice(data.byteOffset,data.byteOffset+data.length)}];
  await element('input').onchange();
  assert.equal(mounted,expected);
}
})().catch(error => {console.error(error);process.exit(1)});
"""], check=True)


def test_office_file_and_company_boundaries(tmp_path, monkeypatch):
    from types import SimpleNamespace
    target = tmp_path / 'private.txt'
    target.write_text('synthetic private bytes')
    (tmp_path / 'notice.txt').symlink_to(target)
    with pytest.raises(ValueError):
        desk.checked_file('notice.txt', tmp_path)
    monkeypatch.setattr(desk.runner, 'ORG', True)
    handler = desk.Handler.__new__(desk.Handler)
    handler.server = SimpleNamespace(server_address=('127.0.0.1', 12345))
    handler.headers = {'Host': '127.0.0.1:12345'}
    handler.path, handler.command = '/office', 'GET'
    handler.reply = lambda status, body: status
    assert handler.request_data() == 404
