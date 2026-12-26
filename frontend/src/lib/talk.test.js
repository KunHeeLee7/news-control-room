import assert from 'node:assert/strict'
import { test } from 'node:test'
import { checkAnswer, companyKey, historyOf } from './talk.js'

const evidence = [
  { kind: 'event', url: 'https://example.org/event' },
  { kind: 'filing', url: 'https://example.org/filing' },
]
const reply = { event_id: 'rule', revision: 2, ticker: 'NVDA', answer_status: 'answered', answer: '답', evidence }

test('출처가 있는 최근 문답 3개만 오래된 순으로 보낸다', () => {
  const talk = [
    { id: 1, question: '1', answer: 'a', evidence },
    { id: 2, question: '2', answer: 'b', source: { url: 'https://example.org' } },
    { id: 3, question: '보류', answer: '근거가 없어요', answer_status: 'insufficient_evidence', evidence: [] },
    { id: 4, question: '3', answer: 'c', source: null, event_ids: ['pce', 'gdp'] },
    { id: 5, question: '실패', error: '지금은 답변할 수 없어요' },
    { id: 6, question: '못 찾음', answer: '찾지 못했어요', source: null, event_ids: [] },
    { id: 7, question: '4', answer: 'd', evidence },
    { id: 8, question: '기다리는 중', waiting: true },
  ]
  assert.deepEqual(historyOf(talk), [
    { question: '2', answer: 'b' },
    { question: '3', answer: 'c' },
    { question: '4', answer: 'd' },
  ])
  assert.deepEqual(historyOf([]), [])
})

test('물어본 소식, 버전, 기업의 답만 받는다', () => {
  const key = companyKey({ event_id: 'rule', revision: 2 }, 'NVDA')
  assert.equal(checkAnswer(reply, key), reply)
  for (const other of [{ revision: 1 }, { revision: 3 }, { ticker: 'AAPL' }, { event_id: 'pce' }]) {
    const result = checkAnswer({ ...reply, ...other }, key)
    assert.deepEqual([result.stale, result.answer], [true, undefined], JSON.stringify(other))
  }
})

test('근거 두 개가 없는 답은 보여주지 않고, 보류 안내는 그대로 전한다', () => {
  const key = companyKey(reply, 'NVDA')
  for (const bad of [[], [evidence[0]], [evidence[0], { kind: 'filing', url: 'javascript:alert(1)' }]]) {
    const result = checkAnswer({ ...reply, evidence: bad }, key)
    assert.ok(result.error && !result.answer && !result.stale, JSON.stringify(bad))
  }
  const held = { ...reply, answer_status: 'insufficient_evidence', evidence: [] }
  assert.equal(checkAnswer(held, key), held)
})
