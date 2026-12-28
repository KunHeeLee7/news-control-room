import assert from 'node:assert/strict'
import { test } from 'node:test'
import { infoOf } from './companies.js'
import { linkCompanies, newsOf, readKey, sorter } from './news.js'

const now = Date.parse('2026-12-28T00:00:00Z')
const event = (id, published_at, more) => ({ id, published_at, title_ko: id, updates: [], ...more })
const fresh = event('fresh', '2026-12-27T20:00:00Z')
const old = event('old', '2026-12-20T00:00:00Z')

test('읽은 소식은 목록으로 돌아간 뒤 지난 소식으로 옮긴다', () => {
  const ids = ({ new: a, past: b }) => [a.map((e) => e.id), b.map((e) => e.id)]
  const read = new Set([readKey(fresh)])
  const none = new Set()
  assert.deepEqual(ids(sorter({ now, read: none, reading: none }).split([old, fresh])), [['fresh'], ['old']])
  assert.deepEqual(ids(sorter({ now, read, reading: read }).split([old, fresh])), [['fresh'], ['old']])
  assert.deepEqual(ids(sorter({ now, read, reading: none }).split([old, fresh])), [[], ['fresh', 'old']])
})

test('같은 소식에 새 발표가 이어지면 다시 안 읽음이 된다', () => {
  const read = new Set([readKey(fresh)])
  const next = { ...fresh, published_at: '2026-12-27T23:00:00Z' }
  assert.equal(sorter({ now, read, reading: new Set() }).unread(next), true)
})

const sec = (cik) => `https://www.sec.gov/Archives/edgar/data/${cik}/1/a.htm`
const match = (ticker, eventUrl, cik) => ({ ticker, relation: 'direct', evidence: [{ url: eventUrl, published_on: '2026-12-20' }, { url: sec(cik) }] })
const companies = ['NVDA', 'AMD', 'CHIP'].map((ticker) => ({ ticker, cik: infoOf(ticker).cik }))

test('기업이 직접 낸 발표와 다른 관련 소식을 구분한다', () => {
  const links = linkCompanies(
    [
      { event_id: 'own', title_ko: '실적', matches: [match('NVDA', sec(1045810), 1045810)] },
      { event_id: 'far', title_ko: '정책', matches: [match('NVDA', 'https://www.whitehouse.gov/a', 1045810)] },
    ],
    [event('wait', '2026-12-26T00:00:00Z', { updates: [{ url: sec(2488) }] }), event('own', '2026-12-25T00:00:00Z', { updates: [{ url: sec(1045810) }] })],
    companies,
  )
  assert.deepEqual([...links].map(([id, l]) => [id, l.firms.map((f) => [f.ticker, f.own, Boolean(f.match)])]), [
    ['own', [['NVDA', true, true]]],
    ['far', [['NVDA', false, true]]],
    ['wait', [['AMD', true, false]]], // 판정을 기다리는 본인 공시
  ])
  assert.deepEqual(newsOf(links, 'NVDA', (id) => (id === 'own' ? event('own', '2026-12-25T00:00:00Z') : undefined)).map((x) => [x.id, x.title]), [['own', 'own'], ['far', '정책']])
  assert.deepEqual(newsOf(links, 'CHIP', () => undefined), [])
})
