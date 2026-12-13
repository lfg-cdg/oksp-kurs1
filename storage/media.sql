CREATE TABLE IF NOT EXISTS book_media (
    book_id integer NOT NULL REFERENCES book(id) ON DELETE CASCADE,
    kind text NOT NULL CHECK (kind IN ('cover', 'scan')),
    filename text NOT NULL,
    content_type text NOT NULL,
    size_bytes integer NOT NULL CHECK (size_bytes > 0),
    sha256 text NOT NULL,
    payload bytea,
    object_key text,
    PRIMARY KEY (book_id, kind),
    CHECK ((payload IS NULL) <> (object_key IS NULL))
);
