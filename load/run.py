"""Ступенчатый замер и сбор ресурсов из /proc и pg_stat_activity."""
import csv
import json
import os
from pathlib import Path
import subprocess as sp
import sys
import time

import psutil
import requests

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import manage

out = Path(sys.argv[1]).resolve()
out.mkdir(parents=True, exist_ok=True)
base = 'http://127.0.0.1:18080'
os.environ['BASE_URL'] = base
os.environ['PGAPPNAME'] = 'mikhail_voronchikhin_app'
k6 = os.getenv('K6', 'k6')
pg = psutil.Process(int(sp.check_output([
    'docker', 'inspect', '-f', '{{.State.Pid}}', 'oksp-kurs-pg'], text=True)))
workers = os.getenv('WORKERS', '1')
server_log = (out / 'gunicorn.log').open('w')
server = sp.Popen([sys.executable, '-m', 'gunicorn', '-w', workers, '-b',
                   '127.0.0.1:18080', '--access-logfile', '-', 'app:create_app()'],
                  stdout=server_log, stderr=server_log)

def usage(processes):
    total_cpu = total_rss = 0
    for process in processes:
        try:
            cpu = process.cpu_times()
            total_cpu += cpu.user + cpu.system
            total_rss += process.memory_info().rss
        except (psutil.NoSuchProcess, psutil.AccessDenied):
            continue
    return total_cpu, total_rss / 1024**2

def stage(mode, rate, profile=False):
    key = f'{mode}-{rate}' + ('-profile' if profile else '')
    path = out / f'{key}.json'
    manage.seed('work')
    with manage.connect() as conn:
        conn.autocommit = True
        conn.execute('VACUUM ANALYZE')
    time.sleep(3)
    with (out / f'{key}.log').open('w') as log:
        proc = sp.Popen([k6, 'run', '--quiet', 'load/library.js'], stdout=log, stderr=log,
                        env=dict(os.environ, SCENARIO=mode, RATE=str(rate), RESULT=str(path)))
        worker = psutil.Process(server.pid)
        if profile:
            target = worker.children()[0].pid
            # py-spy запускает сервер-обёртку при ограничениях ptrace_scope
            log.write(f'Gunicorn worker: {target}\n')
            log.flush()
        started = previous = time.monotonic()
        old_app, _ = usage(worker.children())
        old_db, _ = usage([pg, *pg.children()])
        with (out / f'{key}.csv').open('w') as series, manage.connect() as conn:
            conn.autocommit = True
            rows = csv.writer(series)
            rows.writerow(['seconds', 'app_cpu', 'pg_cpu', 'app_mib', 'pg_rss_sum_mib',
                           'connections', 'active'])
            while proc.poll() is None:
                time.sleep(1)
                now = time.monotonic()
                app, app_mem = usage(worker.children())
                db, db_mem = usage([pg, *pg.children()])
                counts = conn.execute("""SELECT count(*), count(*) FILTER (WHERE state='active')
                    FROM pg_stat_activity WHERE datname=current_database()
                    AND backend_type='client backend' AND pid<>pg_backend_pid()""").fetchone()
                rows.writerow([round(now - started, 2), round((app-old_app)/(now-previous)*100, 1),
                               round((db-old_db)/(now-previous)*100, 1),
                               round(app_mem, 1), round(db_mem, 1), *counts])
                previous, old_app, old_db = now, app, db
        if proc.returncode not in (0, 99):
            raise RuntimeError(f'{key}: k6 завершился с кодом {proc.returncode}')
    metrics = json.loads(path.read_text())['metrics']
    print(key, metrics['http_req_duration{phase:load}']['values'], flush=True)
    return proc.returncode == 0, metrics.get('iterations', {}).get('values', {}).get('count', 0)

def main():
    for _ in range(50):
        try:
            requests.get(base + '/login', timeout=.3).raise_for_status()
            break
        except requests.RequestException:
            if server.poll() is not None:
                raise RuntimeError('Gunicorn не запустился')
            time.sleep(.2)
    if len(sys.argv) > 2:
        for mode, rates in zip(('mixed', 'heavy'), sys.argv[2:], strict=True):
            for rate in map(int, rates.split(',')):
                stage(mode, rate)
        return
    for rate in (1, 2, 4, 8, 16, 32, 64):
        if not stage('mixed', rate)[0]:
            break
    last_count = 0
    for rate in (1, 2, 4, 8, 16, 32, 64):
        ok, count = stage('heavy', rate)
        if not ok and count <= last_count * 1.15:
            break
        last_count = count

try:
    main()
finally:
    server.terminate()
    server.wait()
    server_log.close()
