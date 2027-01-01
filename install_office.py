"""Install the pinned, checksum-verified preview bundle; no runtime network use."""
import base64
import hashlib
import io
from pathlib import Path
import re
import sys
import tarfile
import tempfile
import urllib.request

URL = 'https://registry.npmjs.org/@p10node/office-engine/-/office-engine-0.24.0.tgz'
SHA256 = '87fa8f029d75831ea230749a2861242f8d1b963d7b2832e9bdde3cc357db5026'


def install(data):
    if hashlib.sha256(data).hexdigest() != SHA256:
        raise ValueError('Office preview checksum mismatch')
    target = Path(__file__).resolve().parent / 'web' / 'office'
    with tarfile.open(fileobj=io.BytesIO(data), mode='r:gz') as archive:
        engine = archive.extractfile('package/dist/office-engine.embed.js').read().decode('utf-8')
        for source, name in [('package/LICENSE', 'LICENSE'),
                             ('package/dist/THIRD_PARTY_LICENSES.txt', 'THIRD_PARTY_LICENSES.txt')]:
            (target / name).write_bytes(archive.extractfile(source).read())

    page = (target / 'index.html').read_text()
    page = re.sub(r'<meta http-equiv="Content-Security-Policy"[^>]*>\n?', '', page)
    hashes = []
    for name in ['office-engine.embed.js', 'app.js', 'shell.js']:
        source = engine if name == 'office-engine.embed.js' else (target / name).read_text()
        source = re.sub(r'</script', r'<\\/script', source, flags=re.I)
        digest = base64.b64encode(hashlib.sha256(source.encode()).digest()).decode()
        hashes.append("'sha256-" + digest + "'")
        page = page.replace('<script src="/office/' + name + '"></script>', '<script>' + source + '</script>')
    policy = '<meta http-equiv="Content-Security-Policy" content="script-src ' + ' '.join(hashes) + '">'
    page = page.replace('<meta charset="utf-8">', '<meta charset="utf-8">' + policy, 1)
    output = tempfile.NamedTemporaryFile(mode='w', encoding='utf-8', dir=target,
                                         prefix='preview-', suffix='.tmp', delete=False)
    temporary = Path(output.name)
    try:
        with output:
            output.write(page)
        temporary.chmod(0o644)
        temporary.replace(target / 'preview.html')
    finally:
        temporary.unlink(missing_ok=True)


if __name__ == '__main__':
    if len(sys.argv) > 1:
        install(Path(sys.argv[1]).read_bytes())
    else:
        with urllib.request.urlopen(URL, timeout=60) as response:
            install(response.read(30 * 1024 * 1024))
