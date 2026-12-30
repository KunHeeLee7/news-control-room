import test from 'node:test'
import assert from 'node:assert/strict'
import { setImmediate as next } from 'node:timers/promises'
import { getWireNews } from '../api/http.js'
import { filterGroups, publishers, validLink, validateWire, watchWire, wireEndpoint, wireNotice } from './marketWire.js'

const sources = [...publishers].map(([key, publisher]) => ({ key, publisher, status: 'ok' }))
const [cdw, ij, cj] = sources
const first = {
  ...cdw, title: 'Example', published: '2026-12-28T12:00:00Z', received: '2026-12-29T00:00:00Z',
  revision: 1, author: 'ai', url: 'https://capitaldatawire.com/stories/article1',
}
const second = { ...first, ...ij, author: 'unknown', url: 'https://www.insurancejournal.com/news/east/2026/12/28/1.htm' }
const third = { ...second, ...cj, url: 'https://www.claimsjournal.com/uncategorized/2026/12/28/2.htm' }
const data = {
  total: 2, checked: '2026-12-29T00:01:00Z', articles: 3, overlap: 1,
  sources, groups: [[first], [second, third]],
}

test('세 매체의 원문 링크, 날짜 및 출처 조합을 검사한다', () => {
  assert.ok(validateWire(data))
  for (const item of [first, second, third]) {
    assert.ok(validLink(item.key, item.url))
    for (const bad of [item.url + '?test', ' ' + item.url, item.url.replace('.com/', '.com.test/'),
      item.url.replace('https', 'http'), 'javascript:alert(1)']) assert.ok(!validLink(item.key, bad))
  }
  assert.ok(!validLink(ij.key, third.url.replace('claimsjournal', 'insurancejournal')))
  assert.ok(!validLink(cj.key, third.url.replace('12/28', '02/29')))
  assert.ok(!validLink(ij.key, third.url))
  assert.ok(!validLink(undefined, third.url))
})

test('24시간 경계, 작성 방식, 잘못된 사건 수와 중복된 원문을 거부한다', () => {
  for (const bad of [
    { published: '2026-12-28T00:01:00Z' }, { published: '2026-12-29T00:02:00Z' },
    { received: '2026-12-29T00:02:00Z' }, { publisher: 'mirror' }, { author: 'unknown' },
    { revision: 0 }, { title: '  ' },
  ]) assert.ok(!validateWire({ ...data, groups: [[{ ...first, ...bad }], [second, third]] }))
  for (const bad of [{ total: 1 }, { overlap: 0 }, { articles: 4 }, { sources: [cdw, ij] },
    { groups: [[first], [first, third]] }, { groups: [[first], [second, { ...second, url: second.url.replace('1.htm', '2.htm') }]] },
  ]) assert.ok(!validateWire({ ...data, ...bad }))
})

test('함께 보도와 매체별 보기에서 같은 사건과 모든 원문을 유지한다', () => {
  assert.deepEqual(filterGroups(data.groups, 'all'), data.groups)
  assert.deepEqual(filterGroups(data.groups, cdw.key), [[first]])
  for (const key of ['shared', ij.key, cj.key]) assert.deepEqual(filterGroups(data.groups, key), [[second, third]])
})

test('첫 확인·대기·빈 목록·일부 누락·통신 장애를 구분한다', () => {
  assert.equal(wireNotice(data, false), '')
  assert.match(wireNotice(null, false), /확인/)
  assert.match(wireNotice({ ...data, total: 0 }, false), /없어요/)
  assert.match(wireNotice({ sources: [{ ...ij, status: 'waiting' }] }, false), /기다리고/)
  assert.match(wireNotice({ sources: [cdw, { ...cj, status: 'failed' }] }, false), /Claims Journal/)
  assert.match(wireNotice(null, true), /연결/)
})

test('탭 숨김 중 중지, 복귀 시 재조회, 오래된 응답과 종료 후 응답 무시', async () => {
  const page = new EventTarget()
  const requests = [], results = []
  const stop = watchWire(signal => new Promise(resolve => requests.push({ signal, resolve })),
    value => results.push(value), page)
  try {
    page.hidden = true
    page.dispatchEvent(new Event('visibilitychange'))
    assert.equal(requests.length, 1)
    assert.ok(requests[0].signal.aborted)
    page.hidden = false
    page.dispatchEvent(new Event('visibilitychange'))
    requests[1].resolve(data)
    requests[0].resolve(null)
    await next()
    assert.deepEqual(results, [data])
    page.dispatchEvent(new Event('visibilitychange'))
    stop()
    requests[2].resolve(data)
    await next()
    assert.deepEqual(results, [data])
  } finally { stop() }
})

test('공식 사건 변화 없이 신규·정정·만료를 순차 반영한다', async () => {
  const updated = { ...data, groups: [[{ ...first, revision: 2, title: 'Corrected' }], [second, third]] }
  const states = [data, updated, { ...data, total: 0, articles: 0, overlap: 0, groups: [] }]
  const results = []
  await new Promise(resolve => {
    const stop = watchWire(async () => states.shift(), value => {
      results.push(value)
      if (!states.length) { stop(); resolve() }
    }, new EventTarget(), 1)
  })
  assert.deepEqual(results.map(d => d.groups[0]?.[0].title), ['Example', 'Corrected', undefined])
})

const site = 'https://news-control-room.vercel.app'
const backend = 'https://studio.example.ts.net'

test('배포 화면과 로컬 미리보기의 요청 주소가 섞이지 않는다', () => {
  assert.equal(wireEndpoint(site, backend), backend + '/rss/home')
  assert.equal(wireEndpoint(site, backend + '/api/'), backend + '/api/rss/home')
  assert.equal(wireEndpoint('http://localhost:8339', '/', '1'), '/rss/home')
  assert.equal(wireEndpoint('http://127.0.0.1:8339', '/', '1'), '/rss/home')
  for (const other of [site + '.example', site + ':123', 'https://other.vercel.app', 'http://localhost:8339']) {
    assert.equal(wireEndpoint(other, backend, '1'), null)
  }
  for (const api of [undefined, '', '/', 'http://studio.example.ts.net', '//other', 'https://name@host', backend + '?x=1', backend + '#abc']) {
    assert.equal(wireEndpoint(site, api, '1'), null)
  }
  assert.equal(wireEndpoint(site, backend, '0'), null)
  assert.equal(wireEndpoint('http://localhost:8339', '/'), null)
})

test('별도 서버에서 HTML만 받으며 인증정보, 리디렉션, 캐시 사용을 막는다', async t => {
  const signal = new AbortController().signal
  const fetch = t.mock.method(globalThis, 'fetch', async () =>
    new Response('<section></section>', { headers: { 'content-type': 'text/html; charset=utf-8' } }))
  for (const [endpoint, mode] of [[backend + '/rss/home', 'cors'], ['/rss/home', 'same-origin']]) {
    assert.equal(await getWireNews(endpoint, signal), '<section></section>')
    assert.deepEqual(fetch.mock.calls.at(-1).arguments, [endpoint, {
      signal, mode, credentials: 'omit', cache: 'no-store', redirect: 'error', headers: { Accept: 'text/html' },
    }])
  }
  for (const res of [Response.json({}), new Response('error', { status: 503 })]) {
    fetch.mock.mockImplementationOnce(async () => res)
    await assert.rejects(getWireNews(backend + '/rss/home', signal), /RSS unavailable/)
  }
})
