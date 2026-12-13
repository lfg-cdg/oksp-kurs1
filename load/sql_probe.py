"""Журнал SQL, ответы и EXPLAIN для контрольных запросов на рабочей базе."""
import json
from pathlib import Path
import statistics
import sys
import time

from sqlalchemy import event

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from app import create_app

out = Path(sys.argv[1])
out.mkdir(parents=True, exist_ok=True)
app = create_app()
engine = app.extensions['engine']
client = app.test_client()
assert client.post('/api/login', json={'login': 'demo', 'password': 'demo'}).status_code == 200
calls = []


@event.listens_for(engine, 'before_cursor_execute')
def before(conn, cursor, statement, params, context, many):
    context.started_at = time.perf_counter()


@event.listens_for(engine, 'after_cursor_execute')
def after(conn, cursor, statement, params, context, many):
    calls.append((statement, params, (time.perf_counter() - context.started_at) * 1000))


paths = {
    'heavy': '/api/loans?q=Иванов',
    'books': '/api/books',
    'summary': '/api/summary',
    'loans': '/api/loans',
    'overdue': '/api/loans?status=overdue',
    'reader': '/api/readers/1',
}
data = {}
for key, path in paths.items():
    measurements = []
    client.get(path)
    for _ in range(7):
        calls.clear()
        resp = client.get(path)
        assert resp.status_code == 200, resp.status_code
        measurements.append(float(resp.headers['X-App-Time-ms']))
    content = resp.json
    data[key] = dict(queries=len(calls), ms=statistics.median(measurements),
                     single_ms=measurements[-1], sql_ms=float(resp.headers['X-DB-Time-ms']),
                     result=content)
    if key == 'heavy':
        log = '\n\n'.join(f'{i}. {ms:.3f} ms\n{stmt}\n{params}'
                          for i, (stmt, params, ms) in enumerate(calls, 1))
        (out / 'sql.log').write_text('mikhail_voronchikhin\n' + log + '\n')
        selected = [next(call for call in calls if 'count(' in call[0].lower())]
        if len(calls) > 2:
            selected += [next(call for call in calls if 'WHERE reader.id =' in call[0])]
        with engine.connect() as conn:
            for i, (stmt, params, _) in enumerate(selected):
                plan = conn.exec_driver_sql('EXPLAIN (ANALYZE, BUFFERS) ' + stmt, params)
                (out / f'plan-{i}.txt').write_text('\n'.join(row[0] for row in plan) + '\n')
(out / 'probe.json').write_text(json.dumps(data, ensure_ascii=False, indent=2))
