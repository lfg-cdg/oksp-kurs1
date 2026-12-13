import http from 'k6/http';
import exec from 'k6/execution';
import { Rate } from 'k6/metrics';

const base = __ENV.BASE_URL || 'http://127.0.0.1:18080';
const rate = Number(__ENV.RATE || 1);
const scenario = __ENV.SCENARIO || 'mixed';
const failure = new Rate('operation_failed');
export const options = {
  scenarios: {
    [scenario]: {
      executor: 'constant-arrival-rate', rate, timeUnit: '1s',
      duration: __ENV.DURATION || '30s', gracefulStop: '5s',
      preAllocatedVUs: Math.max(12, rate * 2),
      exec: scenario,
    },
  },
  summaryTrendStats: ['med', 'p(95)', 'max'],
  thresholds: {
    'http_req_duration{phase:load}': ['p(95)<500'],
    operation_failed: ['rate<0.01'],
  },
};

export function setup() {
  const response = http.post(base + '/api/login',
    JSON.stringify({login: 'demo', password: 'demo'}),
    {headers: {'Content-Type': 'application/json'}});
  if (response.status !== 200 || !response.cookies.session) {
    throw new Error('Вход demo не выполнен: ' + response.status);
  }
  return response.cookies.session[0].value;
}

function request(session, name, path, body, expected = 200, conflicts = []) {
  const statuses = conflicts.length ? [expected, 409] : [expected];
  const response = http.request(body ? 'POST' : 'GET', base + path,
    body ? JSON.stringify(body) : null, {
      cookies: {session}, headers: {'Content-Type': 'application/json'},
      tags: {phase: 'load', name}, timeout: '5s',
      responseCallback: http.expectedStatuses(...statuses),
    });
  const ok = response.status === expected ||
    (response.status === 409 && conflicts.includes(response.json('error')));
  failure.add(!ok, {name});
  if (!ok) console.error(name + ' ' + path + ' HTTP ' + response.status + ' ' + response.error);
}

export function heavy(session) {
  request(session, 'loan_search', '/api/loans?q=' + encodeURIComponent('Иванов'));
}

export function mixed(session) {
  const n = exec.scenario.iterationInTest;
  const slot = (n * 37 + 13) % 100;
  const id = (n * 7919) % 10000 + 1;
  if (slot < 20) request(session, 'books_search', '/api/books?q=' + encodeURIComponent('сад'));
  else if (slot < 34) request(session, 'books', '/api/books');
  else if (slot < 48) request(session, 'book_detail', '/api/books/' + id);
  else if (slot < 61) request(session, 'loans', '/api/loans');
  else if (slot < 67) request(session, 'loans_overdue', '/api/loans?status=overdue');
  else if (slot < 73) heavy(session);
  else if (slot < 79) request(session, 'loan_detail', '/api/loans/' + (100000 - id));
  else if (slot < 86) request(session, 'readers', '/api/readers?q=' + encodeURIComponent('Б-100'));
  else if (slot < 90) request(session, 'reader_detail', '/api/readers/' + ((id % 3000) + 1));
  else if (slot < 94) request(session, 'issue', '/api/loans',
    {reader_id: (id % 3000) + 1, copy_id: id}, 201,
    ['copy_not_free', 'reader_has_overdue', 'reader_limit']);
  else if (slot < 98) request(session, 'return', '/api/loans/' + (100000 - n % 3000) + '/return',
    {}, 200, ['already_returned']);
  else request(session, 'summary', '/api/summary');
}

export function handleSummary(data) {
  return {[__ENV.RESULT || 'stage.json']: JSON.stringify(data, null, 2)};
}
