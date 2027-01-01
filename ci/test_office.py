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
const pending = [];
const engine = {mount(node, options) {
  mounted++;
  pending.push(options);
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
const rejection = element('[role=status]').textContent;
pending[0].onLoad();
assert.equal(element('[role=status]').textContent,rejection);
pending[0].onError();
assert.equal(element('[role=status]').textContent,rejection);
const comment = Buffer.alloc(40); comment.writeUInt32LE(0x06054b50,5);
const commentedEnd = Buffer.from(end); commentedEnd.writeUInt16LE(comment.length,20);
const zip64Gap = Buffer.alloc(76);
zip64Gap.writeUInt32LE(0x06064b50,0); zip64Gap.writeUInt32LE(0x07064b50,56);
for (const [data, expected] of [
  [Buffer.concat([bytes.subarray(0,-22),commentedEnd,comment]),2],
  [Buffer.concat([bytes.subarray(0,-22),zip64Gap,end]),2],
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


def test_concurrent_office_install(tmp_path, monkeypatch):
    from concurrent.futures import ThreadPoolExecutor
    import hashlib
    import io
    import tarfile
    import threading
    target = tmp_path / 'web' / 'office'
    target.mkdir(parents=True)
    (target / 'index.html').write_text('<meta charset="utf-8">' + ''.join(
        '<script src="/office/' + name + '"></script>'
        for name in ['office-engine.embed.js', 'app.js', 'shell.js']))
    for name in ['app.js', 'shell.js']:
        (target / name).write_text('void 0;')
    buffer = io.BytesIO()
    with tarfile.open(fileobj=buffer, mode='w:gz') as archive:
        for name in ['dist/office-engine.embed.js', 'LICENSE', 'dist/THIRD_PARTY_LICENSES.txt']:
            info = tarfile.TarInfo('package/' + name)
            info.size = 7
            archive.addfile(info, io.BytesIO(b'void 0;'))
    data = buffer.getvalue()
    monkeypatch.setattr(install_office, 'SHA256', hashlib.sha256(data).hexdigest())
    monkeypatch.setattr(install_office, '__file__', str(tmp_path / 'install_office.py'))
    original = install_office.tempfile.NamedTemporaryFile
    barrier, names, outputs = threading.Barrier(2), [], {}
    def temporary(*args, **kwargs):
        output = original(*args, **kwargs)
        names.append(output.name)
        outputs[output.name] = output
        barrier.wait(timeout=5)
        return output
    monkeypatch.setattr(install_office.tempfile, 'NamedTemporaryFile', temporary)
    replace = Path.replace
    def publish(path, destination):
        import stat
        assert outputs[str(path)].closed
        assert stat.S_IMODE(path.stat().st_mode) == 0o644
        return replace(path, destination)
    monkeypatch.setattr(Path, 'replace', publish)
    with ThreadPoolExecutor(max_workers=2) as pool:
        list(pool.map(install_office.install, [data, data]))
    assert len(set(names)) == 2
    page = (target / 'preview.html').read_text()
    assert 'script-src' in page and '<script src=' not in page
    assert not list(target.glob('preview-*.tmp'))
    assert not (target / 'office-engine.embed.js').exists()
