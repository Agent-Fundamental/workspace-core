import sqlite3

import dispatch


def test_retry_creates_one_claimable_job():
    db = sqlite3.connect(':memory:')
    request = dict(action='create', id='c' * 32, target='pc', agent='codex',
                   project='scratch', prompt='hello', minutes=5, due=0)
    dispatch.request(db, request, {'pc'})
    result = dispatch.request(db, request, {'pc'})
    assert len(result['jobs']) == 1

    claim = dict(action='claim', projects=['scratch'], agents=['codex'])
    first = dispatch.worker(db, 'pc', claim)['job']
    second = dispatch.worker(db, 'pc', claim)['job']
    assert first['id'] == 'c' * 32
    assert second is None
    db.close()
