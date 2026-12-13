"""Проверка переноса, загрузки и скачивания через HTTP на запущенном стенде."""
from hashlib import sha256
import json
import os
from pathlib import Path
import re
import statistics
import sys
import time

import requests
from playwright.sync_api import sync_playwright

from transfer import prepare, transfer, connect, bucket

root = Path(sys.argv[1]).resolve()
root.mkdir(parents=True, exist_ok=True)
base = os.environ.get('BASE_URL', 'http://127.0.0.1:18081')
files = root / 'файлы'
cover = '/books/1/files/cover'
scan = '/books/1/files/scan'


def binary_bytes():
    with connect() as db:
        return db.execute('SELECT coalesce(sum(octet_length(payload)), 0) FROM book_media').fetchone()[0]


def check_file(http, path, source):
    durations = []
    data = source.read_bytes()
    for _ in range(13):
        started = time.perf_counter()
        response = http.get(base + path, timeout=10)
        response.raise_for_status()
        assert response.content == data
        durations.append((time.perf_counter() - started) * 1000)
    return dict(bytes=len(data), sha256=sha256(data).hexdigest(),
                ms=statistics.median(durations[2:]))


prepare(files)
before_bytes = binary_bytes()
http = requests.Session()
http.post(base + '/api/login', json={'login': 'demo', 'password': 'demo'}, timeout=5).raise_for_status()
before = {cover: check_file(http, cover, files / 'cover.png'),
          scan: check_file(http, scan, files / 'scan.pdf')}
transfer()
after = {cover: check_file(http, cover, files / 'cover.png'),
         scan: check_file(http, scan, files / 'scan.pdf')}
client, name = bucket()
objects = client.list_objects_v2(Bucket=name, Prefix='books/1/')['Contents']
unauth = requests.get(base + cover, allow_redirects=False, timeout=5)
assert unauth.status_code == 302 and '/login' in unauth.headers['Location']
page = http.get(base + '/books/2', timeout=5)
page.raise_for_status()
token = re.search(r'name="token" value="([^"]+)"', page.text)[1]
new_source = files / 'new-scan.pdf'
new_source.write_bytes((files / 'scan.pdf').read_bytes() + b'\n% New test upload\n')
with new_source.open('rb') as upload:
    response = http.post(base + '/books/2/files', data={'kind': 'scan', 'token': token},
                         files={'file': ('new-scan.pdf', upload, 'application/pdf')},
                         allow_redirects=False, timeout=10)
assert response.status_code == 302, response.text
new = check_file(http, '/books/2/files/scan', new_source)
assert binary_bytes() == 0
assert all(before[path]['sha256'] == after[path]['sha256'] for path in before)
summary = dict(before=before, after=after, new=new, db_before=before_bytes,
               db_after=binary_bytes(), migrated_bytes=sum(o['Size'] for o in objects),
               objects=[dict(key=o['Key'], bytes=o['Size']) for o in objects],
               unauthorized=unauth.status_code)
(root / 'storage.json').write_text(json.dumps(summary, indent=2))
with sync_playwright() as pw:
    browser = pw.chromium.launch(executable_path='/usr/bin/chromium', args=['--no-sandbox'])
    page = browser.new_page(viewport={'width': 1100, 'height': 820})
    page.goto(base + '/login')
    page.locator('[name=login]').fill('demo')
    page.locator('[name=password]').fill('demo')
    page.locator('form button').click()
    page.goto(base + '/books/1')
    page.locator('img[alt^="Обложка"]').evaluate('(img) => img.decode()')
    page.screenshot(path=root / 'library.png')
    page.goto('http://127.0.0.1:19001')
    page.locator('[name=accessKey]').fill(os.environ['S3_ACCESS_KEY'])
    page.locator('[name=secretKey]').fill(os.environ['S3_SECRET_KEY'])
    page.get_by_role('button', name='Login', exact=True).click()
    page.wait_for_url('**/overview')
    page.goto(f'http://127.0.0.1:19001/browser/{name}/books%2F1%2Fcover%2F')
    page.get_by_text(after[cover]['sha256'], exact=True).first.wait_for(timeout=15000)
    page.screenshot(path=root / 's3.png')
    (root / 's3-console.txt').write_text(page.locator('body').inner_text())
    browser.close()
