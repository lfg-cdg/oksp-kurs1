"""Подготовить два тестовых вложения в PostgreSQL или перенести их в S3."""
import argparse
from hashlib import sha256
from pathlib import Path
import sys

from PIL import Image, ImageDraw, ImageFont

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from manage import connect
from app.media import KINDS, bucket, put_object

SQL = Path(__file__).with_name('media.sql').read_text()


def demo(path, title):
    path.mkdir(parents=True, exist_ok=True)
    cover = Image.new('RGB', (480, 650), '#233e53')
    draw = ImageDraw.Draw(cover)
    font = '/usr/share/fonts/TTF/DejaVuSans.ttf'
    if not Path(font).exists():
        font = '/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf'
    draw.rectangle((30, 30, 450, 620), outline='#c9ac78', width=3)
    draw.multiline_text((58, 210), title.replace(' ', '\n', 1),
                        font=ImageFont.truetype(font, 28), fill='white', spacing=14)
    draw.text((58, 540), 'ТЕСТОВОЕ ИЗДАНИЕ', font=ImageFont.truetype(font, 20), fill='#c9ac78')
    cover.save(path / 'cover.png')
    scan = Image.new('RGB', (700, 950), '#f5f0e5')
    ImageDraw.Draw(scan).multiline_text((60, 110), 'Библиотечная карточка\n' + title,
                                     font=ImageFont.truetype(font, 24), fill='#26333b', spacing=18)
    scan.save(path / 'scan.pdf')


def prepare(directory):
    with connect() as conn:
        conn.execute(SQL)
        title = conn.execute('SELECT title FROM book WHERE id=1').fetchone()[0]
        if not all((directory / filename).is_file() for filename in ('cover.png', 'scan.pdf')):
            demo(directory, title)
        for kind, filename in [('cover', 'cover.png'), ('scan', 'scan.pdf')]:
            payload = (directory / filename).read_bytes()
            conn.execute('''INSERT INTO book_media
                (book_id, kind, filename, content_type, size_bytes, sha256, payload)
                VALUES (1, %s, %s, %s, %s, %s, %s)
                ON CONFLICT (book_id, kind) DO NOTHING''',
                (kind, filename, KINDS[kind], len(payload), sha256(payload).hexdigest(), payload))


def transfer():
    client, name = bucket()
    if name not in {entry['Name'] for entry in client.list_buckets()['Buckets']}:
        client.create_bucket(Bucket=name)
    with connect() as conn:
        conn.execute(SQL)
        pending = conn.execute('''SELECT book_id, kind, sha256, payload FROM book_media
                                   WHERE payload IS NOT NULL FOR UPDATE''')
        for book_id, kind, digest, payload in pending:
            if sha256(payload).hexdigest() != digest:
                raise ValueError(f'Нарушена контрольная сумма: {book_id}/{kind}')
            key = put_object(book_id, kind, payload, digest)
            with client.get_object(Bucket=name, Key=key)['Body'] as obj:
                if sha256(obj.read()).hexdigest() != digest:
                    raise ValueError(f'Объект не прошёл проверку: {key}')
            conn.execute('''UPDATE book_media SET object_key=%s, payload=NULL
                            WHERE book_id=%s AND kind=%s''', (key, book_id, kind))
            print(name, key, len(payload), digest)


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('action', choices=['prepare', 'transfer'])
    parser.add_argument('--files', type=Path, default=Path('/tmp/oksp-media'))
    args = parser.parse_args()
    if args.action == 'prepare':
        prepare(args.files)
    else:
        transfer()
