import assert from 'node:assert/strict'
import { test } from 'node:test'
import { evidenceKey } from './watchlist.js'
import { checkAnswer, companyKey, historyOf, unanswered } from './talk.js'

const evidence = [
  { kind: 'event', article_id: 1, url: 'https://example.org/event' },
  { kind: 'filing', document_id: 'fy', document_version: 1, part_id: 'p', url: 'https://example.org/filing' },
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

test('소식이 바뀌면 답을 받지 못한 질문만 남기고 저절로 다시 묻지 않는다', () => {
  const left = unanswered([
    { id: 1, question: '답을 받음', answer: 'a', evidence },
    { id: 2, question: '보류', answer: '근거가 없어요', answer_status: 'insufficient_evidence', evidence: [] },
    { id: 3, question: '버려진 답', stale: true, error: '그사이 소식이 바뀌었어요' },
    { id: 4, question: '기다리는 중', waiting: true },
  ])
  assert.deepEqual(left.map((m) => [m.id, m.question]), [[3, '버려진 답'], [4, '기다리는 중']])
  assert.ok(left.every((m) => m.error && !m.waiting && !m.stale)) // '다시 시도'를 눌러야 묻는다
  assert.deepEqual(historyOf(left), [])
})

test('물어본 소식, 버전, 기업의 답만 받는다', () => {
  const key = companyKey({ event_id: 'rule', revision: 2 }, 'NVDA')
  assert.equal(checkAnswer(reply, key, evidenceKey(evidence)), reply)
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

test('같은 사건에서 기사·공시·문단·주소 중 하나만 바뀌어도 답을 보류한다', () => {
  const key = companyKey(reply, reply.ticker)
  const expected = evidenceKey(evidence)
  for (const [which, change] of [
    [0, { article_id: 2 }], [1, { document_id: 'other' }], [1, { document_version: 2 }],
    [1, { part_id: 'other' }], [0, { url: 'https://example.org/new' }], [1, { url: 'https://example.org/new' }],
  ]) {
    const changed = structuredClone(reply)
    Object.assign(changed.evidence[which], change)
    const blocked = checkAnswer(changed, key, expected)
    assert.ok(blocked.stale && !blocked.answer)
    assert.deepEqual(historyOf([blocked]), [])
  }
})

test('누락된 식별자, 위험한 링크, 근거가 셋인 응답은 이력에 남기지 않는다', () => {
  const key = companyKey(reply, reply.ticker)
  for (const bad of [null, undefined, [...evidence, evidence[0]], [null, null],
    ...[null, 0, '1'].map(article_id => [{ ...evidence[0], article_id }, evidence[1]]),
    ...[{ document_id: '' }, { part_id: null }, { document_version: -1 }, { url: 'http://' },
      { url: 'javascript:alert(1)' }].map(change => [evidence[0], { ...evidence[1], ...change }]),
  ]) {
    const result = checkAnswer({ ...reply, evidence: bad }, key, evidenceKey(evidence))
    assert.ok(result.error && !result.answer)
    assert.deepEqual(historyOf([result]), [])
  }
})
