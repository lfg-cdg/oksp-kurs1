"""Метаданные вложений в PostgreSQL, файлы в приватном S3-бакете."""
from functools import lru_cache
from hashlib import sha256
import os

import boto3
from botocore.config import Config
from sqlalchemy import text

KINDS = {'cover': 'image/png', 'scan': 'application/pdf'}
MAX_BYTES = 10 * 1024 * 1024


@lru_cache(maxsize=1)
def bucket():
    client = boto3.client(
        's3', endpoint_url=os.environ['S3_ENDPOINT'],
        aws_access_key_id=os.environ['S3_ACCESS_KEY'],
        aws_secret_access_key=os.environ['S3_SECRET_KEY'],
        region_name='us-east-1',
        config=Config(signature_version='s3v4', s3={'addressing_style': 'path'}),
    )
    return client, os.environ['S3_BUCKET']


def media_info(session, book_id):
    return session.execute(text('''
        SELECT kind, filename, content_type, size_bytes FROM book_media
        WHERE book_id=:id ORDER BY kind
    '''), {'id': book_id}).mappings().all()


def read_media(session, book_id, kind):
    return session.execute(text('''
        SELECT filename, content_type, size_bytes, payload, object_key FROM book_media
        WHERE book_id=:id AND kind=:kind
    '''), {'id': book_id, 'kind': kind}).mappings().one_or_none()


def put_object(book_id, kind, payload, digest):
    key = f'books/{book_id}/{kind}/{digest}'
    client, name = bucket()
    client.put_object(Bucket=name, Key=key, Body=payload, ContentType=KINDS[kind])
    return key


def save_upload(session, book_id, kind, filename, payload):
    digest = sha256(payload).hexdigest()
    key = put_object(book_id, kind, payload, digest)
    session.execute(text('''
        INSERT INTO book_media (book_id, kind, filename, content_type, size_bytes, sha256, object_key)
        VALUES (:id, :kind, :filename, :mime, :size, :digest, :key)
        ON CONFLICT (book_id, kind) DO UPDATE SET
          filename=excluded.filename, content_type=excluded.content_type,
          size_bytes=excluded.size_bytes, sha256=excluded.sha256,
          object_key=excluded.object_key, payload=NULL
    '''), dict(id=book_id, kind=kind, filename=filename, mime=KINDS[kind],
               size=len(payload), digest=digest, key=key))
    session.commit()
