"""Сравнить планы двух реальных запросов подсчёта с временным индексом pg_trgm.

Используйте отдельную рабочую базу. DDL и все планы с индексами выполняются
в одной транзакции. Транзакция откатывается, в том числе при исключении.
"""
import argparse
from ast import literal_eval
import json
from pathlib import Path
import re
from statistics import median
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from manage import connect

TIMING = re.compile(r'^Execution Time: ([\d.]+) ms$', re.MULTILINE)


def count_query(path):
    lines = path.read_text().split('\n\n', 1)[0].splitlines()
    statement = '\n'.join(lines[2:-1])
    if not statement.startswith('SELECT count(*)'):
        raise ValueError(f'В первом блоке {path} отсутствует SELECT count(*)')
    return statement, literal_eval(lines[-1])


def indexes(connection):
    return connection.execute('''
        SELECT tablename, indexname, indexdef
        FROM pg_indexes WHERE schemaname=current_schema()
        ORDER BY tablename, indexname
    ''').fetchall()


def explain(connection, query, name, output):
    statement, params = query
    runs = []
    for _ in range(8):
        result = connection.execute('EXPLAIN (ANALYZE, BUFFERS) ' + statement,
                                    params, prepare=False)
        plan = '\n'.join(row[0] for row in result) + '\n'
        runs.append((float(TIMING.search(plan)[1]), plan))
    used = sorted(runs[1:], key=lambda row: row[0])
    representative = used[len(used) // 2][1]
    (output / (name + '.txt')).write_text(representative)
    return {
        'execution_ms': [time for time, _ in runs[1:]],
        'median_ms': median(time for time, _ in runs[1:]),
        'gin_plan_nodes': [line.strip() for line in representative.splitlines()
                           if 'audit_' in line],
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('before', type=Path)
    parser.add_argument('after', type=Path)
    parser.add_argument('output', type=Path)
    args = parser.parse_args()
    args.output.mkdir(parents=True, exist_ok=True)
    queries = {'old': count_query(args.before), 'new': count_query(args.after)}
    summary = {}
    with connect() as connection:
        inventory = indexes(connection)
        for tag, query in queries.items():
            summary[f'{tag}-without-gin'] = explain(connection, query, f'{tag}-without-gin', args.output)
        connection.commit()
        try:
            connection.execute('CREATE EXTENSION IF NOT EXISTS pg_trgm')
            connection.execute('''
                CREATE INDEX audit_reader_trgm ON reader USING gin (full_name gin_trgm_ops)
            ''')
            connection.execute('''
                CREATE INDEX audit_book_trgm ON book USING gin (title gin_trgm_ops)
            ''')
            for tag, query in queries.items():
                summary[f'{tag}-with-gin'] = explain(connection, query, f'{tag}-with-gin', args.output)
        finally:
            connection.rollback()
        assert indexes(connection) == inventory
    (args.output / 'results.json').write_text(json.dumps(summary, indent=2))
    (args.output / 'indexes.txt').write_text('\n'.join(row[2] for row in inventory) + '\n')


if __name__ == '__main__':
    main()
