import assert from 'node:assert/strict'
import { test } from 'node:test'
import { loadPicked, savePicked } from './watchlist.js'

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
