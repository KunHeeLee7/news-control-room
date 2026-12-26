import assert from 'node:assert/strict'
import { test } from 'node:test'
import { companyLabel, confirmed, loadPicked, savePicked, withAnd } from './watchlist.js'

test('이름이 겹치는 기업만 티커를 붙여 구분한다', () => {
  const companies = [
    { ticker: 'CARS', name_ko: '반도체' },
    { ticker: 'CHIP', name_ko: '반도체' },
    { ticker: 'NVDA', name_ko: '엔비디아' },
  ]
  assert.equal(companyLabel(companies, 'CARS'), '반도체 (CARS)')
  assert.equal(companyLabel(companies, 'CHIP'), '반도체 (CHIP)')
  assert.equal(companyLabel(companies, 'NVDA'), '엔비디아')
  assert.equal(companyLabel(companies, 'MSFT'), 'MSFT')
})

const setStorage = (storage) =>
  Object.defineProperty(globalThis, 'localStorage', { configurable: true, ...storage })
const memory = (saved = {}) => ({
  value: { getItem: (k) => saved[k] ?? null, setItem: (k, v) => (saved[k] = String(v)) },
})

test('고른 티커를 저장하고 다시 읽는다', () => {
  const saved = {}
  setStorage(memory(saved))
  assert.deepEqual(loadPicked(), [])
  savePicked(['NVDA', 'AAPL'])
  assert.deepEqual(loadPicked(), ['NVDA', 'AAPL'])
  assert.deepEqual(Object.values(saved), ['["NVDA","AAPL"]']) // 이름 같은 다른 값은 저장하지 않는다
})

test('깨진 값과 중복은 걸러낸다', () => {
  for (const [value, expected] of [
    ['{깨짐', []],
    ['null', []],
    ['"NVDA"', []],
    ['{"NVDA":true}', []],
    ['["NVDA","NVDA",3,null]', ['NVDA']],
  ]) {
    setStorage(memory({ 'watch-tickers': value }))
    assert.deepEqual(loadPicked(), expected, value)
  }
})

test('저장이 막힌 브라우저에서도 멈추지 않는다', () => {
  setStorage({
    get() {
      throw new DOMException('막힘', 'SecurityError')
    },
  })
  assert.deepEqual(loadPicked(), [])
  assert.doesNotThrow(() => savePicked(['NVDA']))
})

const event = { kind: 'event', article_id: 1, url: 'https://example.org/event' }
const filing = { kind: 'filing', document_id: 'fy', document_version: 1, part_id: 'p', url: 'https://example.org/filing' }
const card = (...evidences) => ({ matches: evidences.map((evidence, i) => ({ ticker: `T${i}`, evidence })) })
const tickers = (result) => result.items.map((c) => c.matches.map((m) => m.ticker))

test('발표와 공시가 모두 확인된 연결만 보여준다', () => {
  const ready = confirmed({ analysis_status: 'ready', items: [card([event, filing])] })
  assert.deepEqual([ready.analysis_status, tickers(ready)], ['ready', [['T0']]])

  for (const evidence of [
    [event],
    [filing],
    [],
    [event, event],
    [event, { ...filing, url: 'javascript:alert(1)' }],
    [{ ...event, url: 'data:text/html,x' }, filing],
    [event, { kind: 'filing' }],
  ]) {
    const result = confirmed({ analysis_status: 'ready', items: [card(evidence)] })
    assert.deepEqual([result.analysis_status, result.items], ['partial', []], JSON.stringify(evidence))
  }

  // 두 기업 중 하나만 확인됐으면 그 기업만 남긴다.
  const half = confirmed({ analysis_status: 'ready', items: [card([event], [event, filing])] })
  assert.deepEqual([half.analysis_status, tickers(half)], ['partial', [['T1']]])
})

test('서버가 알려준 상태는 바꾸지 않는다', () => {
  for (const analysis_status of ['ready', 'partial', 'unavailable']) {
    assert.equal(confirmed({ analysis_status, items: [] }).analysis_status, analysis_status)
  }
  assert.equal(confirmed({ analysis_status: 'unavailable', items: [card([event])] }).analysis_status, 'unavailable')
})

test('기업 이름에 맞춰 와와 과를 고른다', () => {
  assert.deepEqual(
    ['엔비디아', '애플', '마이크론', 'AMD', 'ASML', 'NVDA'].map(withAnd),
    ['엔비디아와', '애플과', '마이크론과', 'AMD와', 'ASML과', 'NVDA와'],
  )
})
