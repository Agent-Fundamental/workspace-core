"""Install the pinned, checksum-verified preview bundle; no runtime network use."""
import hashlib
import io
from pathlib import Path
import sys
import tarfile
import urllib.request

URL = 'https://registry.npmjs.org/@p10node/office-engine/-/office-engine-0.24.0.tgz'
SHA256 = '87fa8f029d75831ea230749a2861242f8d1b963d7b2832e9bdde3cc357db5026'


def install(data):
    if hashlib.sha256(data).hexdigest() != SHA256:
        raise ValueError('Office preview checksum mismatch')
    target = Path(__file__).resolve().parent / 'web' / 'office'
    with tarfile.open(fileobj=io.BytesIO(data), mode='r:gz') as archive:
        for source, name in [('package/dist/office-engine.embed.js', 'office-engine.embed.js'),
                             ('package/LICENSE', 'LICENSE'),
                             ('package/dist/THIRD_PARTY_LICENSES.txt', 'THIRD_PARTY_LICENSES.txt')]:
            (target / name).write_bytes(archive.extractfile(source).read())


if __name__ == '__main__':
    if len(sys.argv) > 1:
        install(Path(sys.argv[1]).read_bytes())
    else:
        with urllib.request.urlopen(URL, timeout=60) as response:
            install(response.read(30 * 1024 * 1024))
