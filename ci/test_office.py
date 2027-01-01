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
    assert csp.endswith(", script-src 'unsafe-inline'")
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
  {document, location:{hash:'#en'}, window:{OfficeEngine:engine}, OfficeEngine:engine});
for (const file of [{name:'bad.html',size:1},{name:'big.docx',size:26214401},{name:'empty.xlsx',size:0}]) {
  element('input').files = [file]; element('input').onchange();
}
assert.equal(mounted,0);
element('#language').onclick();
assert.match(element('[role=status]').textContent, /Chọn/);
element('#language').onclick();
assert.match(element('[role=status]').textContent, /Choose/);
element('input').files = [{name:'safe.DOCX',size:26214400}];
element('input').onchange();
assert.equal(mounted,1);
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
