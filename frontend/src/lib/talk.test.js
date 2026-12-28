import assert from 'node:assert/strict'
import { test } from 'node:test'
import { evidenceKey } from './watchlist.js'
import { askQuestion } from '../api/http.js'
import {
  askFailure, chatPath, checkAnswer, companyKey, finishTalk, hideOld, historyOf,
  loadTalks, questionTarget, saveTalks, scopeOf,
} from './talk.js'

const evidence = [
  { kind: 'event', article_id: 1, url: 'https://example.org/event' },
  { kind: 'filing', document_id: 'fy', document_version: 1, part_id: 'p', url: 'https://example.org/filing' },
]
const reply = { event_id: 'rule', revision: 2, ticker: 'NVDA', answer_status: 'answered', answer: '답', evidence }

test('기업 단독 질문과 근거 없는 질문을 보내거나 일반 질문으로 바꾸지 않는다', () => {
  assert.equal(questionTarget(null, 'NVDA', reply), null)
  assert.equal(questionTarget('rule', 'NVDA'), null)
  assert.equal(questionTarget('rule', 'AMD', reply), null)
  assert.equal(questionTarget('rule', 'NVDA', { ...reply, evidence: [] }), null)
  assert.deepEqual(questionTarget('rule', 'NVDA', reply), { event_id: 'rule', ticker: 'NVDA' })
  assert.deepEqual(questionTarget('rule'), { event_id: 'rule' })
  assert.deepEqual(questionTarget(), {})
})

test('같은 기사에 대한 기업 두 곳과 일반 질문의 저장·복원·이어서 묻기를 분리한다', (t) => {
  const saved = new Map()
  globalThis.localStorage = { getItem: (k) => saved.get(k), setItem: (k, v) => saved.set(k, v) }
  t.after(() => { delete globalThis.localStorage })
  const keys = ['NVDA', 'AMD', undefined].map((ticker) => chatPath('rule', ticker))
  saveTalks(Object.fromEntries(keys.map((key) => [key, [{ id: 1, question: key, answer: key, evidence }]])))
  const restored = loadTalks()
  for (const key of keys) assert.deepEqual(historyOf(restored[key]), [{ question: key, answer: key }])
})

test('같은 기업이라도 판 또는 공시 근거가 바뀌면 기존 답을 숨기고 이력에서 뺀다', () => {
  const scope = scopeOf({ card: reply, match: reply })
  const talk = [{ ...reply, scope, question: '왜?', id: 1 }]
  for (const next of [
    scopeOf({ card: { ...reply, revision: 3 }, match: reply }),
    scopeOf({ card: reply, match: { ...reply, evidence: [evidence[0], { ...evidence[1], part_id: 'next' }] } }),
    null,
  ]) {
    const visible = hideOld(talk, (m) => m.scope !== next)
    assert.equal(visible[0].answer, undefined)
    assert.deepEqual(historyOf(visible), [])
  }
})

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

test('소식이 바뀌면 이전 답은 숨기고 질문만 남기며 저절로 다시 묻지 않는다', () => {
  const left = hideOld(
    [
      { id: 1, question: '바뀌기 전', answer: 'a', evidence, scope: 'old' },
      { id: 2, question: '지금 것', answer: 'b', evidence, scope: 'now' },
      { id: 3, question: '기다리는 중', waiting: true, scope: 'old' },
    ],
    (m) => m.scope !== 'now',
  )
  assert.deepEqual(left.map((m) => [m.id, m.answer, Boolean(m.old), Boolean(m.waiting)]), [
    [1, undefined, true, false], [2, 'b', false, false], [3, undefined, false, true],
  ])
  assert.deepEqual(historyOf(left), [{ question: '지금 것', answer: 'b' }])
})

test('새 대화로 바뀌면 같은 것에 대해 물은 문답만 끊는다', () => {
  const talk = [
    { id: 1, question: '소식만', answer: 'a', scope: 'event' },
    { id: 2, question: '기업 공시', answer: 'b', scope: 'k' },
    { id: 3, question: '기업 공시 2', waiting: true, scope: 'k' },
  ]
  const next = finishTalk(talk, 3, { answer: 'c', historyReset: true })
  assert.deepEqual(next.map((m) => Boolean(m.archived)), [false, true, false])
})

test('저장한 대화를 다시 읽고, 기다리던 질문은 멈춘 것으로 바꾼다', () => {
  const box = new Map()
  globalThis.localStorage = { getItem: (k) => box.get(k) ?? null, setItem: (k, v) => box.set(k, v) }
  saveTalks({ chat: [{ id: 1, question: 'q', answer: 'a' }, { id: 2, question: 'w', waiting: true }], 'chat/NVDA': [] })
  const { chat, ...rest } = loadTalks()
  assert.deepEqual(rest, {})
  assert.equal(chat[0].answer, 'a')
  assert.ok(!chat[1].waiting && chat[1].error)
  for (const bad of ['{', 'null', '5', '{"chat":5}', '{"chat":[null,{"id":"x"}]}']) {
    box.set('talks', bad)
    assert.deepEqual(loadTalks(), {}, bad)
  }
  delete globalThis.localStorage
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

test('질문 실패는 검증된 안내만 보여 주며 429나 일반 503을 한도 소진으로 표시하지 않는다', () => {
  const cases = [
    [{ status: 503, detail: '이 서버의 AI 질문 한도를 다 썼어요. 한도가 초기화된 뒤 다시 시도해 주세요.' }, /질문 한도/],
    [{ status: 503, detail: 'AI 서버에 요청이 많아요. 잠시 후 다시 시도해 주세요.' }, /요청이 많아/],
    [{ status: 503, detail: '지금은 공시를 조회할 수 없어요. 잠시 후 다시 시도해 주세요.' }, /공시/],
    [{ status: 503, detail: 'private-token quota_exhausted' }, /잠시 후/],
    [{ status: 429 }, /요청이 많아/],
    [{ status: 404 }, /소식/],
    [{ status: 422, detail: ['private-token'] }, /질문/],
    [{ name: 'TimeoutError' }, /오래/],
    [new TypeError('private-token'), /연결/],
    [new SyntaxError('private-token'), /답변/],
  ]
  for (const [failure, expected] of cases) {
    const result = askFailure(failure)
    assert.match(result.error, expected)
    assert.equal(result.needsChange, [404, 422].includes(failure.status))
    assert.doesNotMatch(result.error, /private-token|quota_exhausted/)
    if (expected !== cases[0][1]) assert.doesNotMatch(result.error, /한도/)
    assert.deepEqual(historyOf([result]), [])
  }
})

test('서버가 앞 문답을 확인하지 못하면 이전 답은 읽기만 가능하고 현재 성공 문답부터 이어 간다', () => {
  const prior = { id: 1, question: '이전', answer: '이전 답', evidence }
  const pending = { id: 2, question: '현재', waiting: true }
  const talk = [prior, pending]
  const next = finishTalk(talk, 2, { ...reply, historyReset: true })
  assert.equal(next[0].answer, prior.answer)
  assert.equal(next[1].historyReset, true)
  assert.deepEqual(historyOf(next), [{ question: '현재', answer: '답' }])
  assert.equal(talk[0].archived, undefined)
  for (const result of [
    askFailure({ status: 503, historyReset: true }),
    { historyReset: true, answer_status: 'insufficient_evidence', evidence: [], answer: '보류' },
  ]) {
    const stopped = finishTalk(talk, 2, result)
    assert.deepEqual(historyOf(stopped), [])
    assert.equal(stopped[1].waiting, false)
    assert.equal(stopped[1].question, '현재')
    assert.equal(stopped[1].historyReset, true)
  }
  assert.deepEqual(historyOf(finishTalk(talk, 2, askFailure({ status: 503 }))), [{ question: '이전', answer: '이전 답' }])
})

test('이전 기업이나 바뀐 판에 늦게 도착한 초기화 통지는 현재 대화를 건드리지 않는다', () => {
  const talk = [{ id: 3, question: '새 기업', answer: '새 답', evidence }]
  assert.equal(finishTalk(talk, 2, { historyReset: true }), talk)
  const moved = [{ id: 2, question: '이전', error: '답을 받지 못했어요.' }]
  assert.equal(finishTalk(moved, 2, { historyReset: true }), moved)
})

test('기존 서버와 새 서버의 실제 HTTP 응답 형식을 읽고 실패한 질문을 자동으로 재전송하지 않는다', async (t) => {
  const body = { question: '지금', history: [{ question: '전', answer: '답' }] }
  const queue = [
    Response.json(reply),
    Response.json(reply, { headers: { 'X-Chat-History': 'reset' } }),
    Response.json({ detail: 'private-token' }, { status: 503, headers: { 'X-Chat-History': 'reset' } }),
    Response.json(reply, { headers: { 'X-Chat-History': 'reset' } }),
  ]
  const fetch = t.mock.method(globalThis, 'fetch', async (url, init) => {
    assert.equal(url, '/ask')
    assert.equal(init.method, 'POST')
    return queue.shift()
  })
  assert.deepEqual(await askQuestion(body), reply)
  assert.equal((await askQuestion(body)).historyReset, true)
  const failed = await askQuestion(body).catch(askFailure)
  assert.equal(failed.historyReset, true)
  assert.doesNotMatch(failed.error, /private-token|한도/)
  assert.equal(fetch.mock.callCount(), 3)
  assert.deepEqual(await askQuestion({ ...body, history: [] }), reply)
})

test('버린 답은 소식이 새로 오면 다시 물을 수 있다', () => {
  const [m] = hideOld([{ id: 1, question: '왜?', scope: 'a', ticker: 'NVDA', stale: true, error: '바뀌었어요' }], () => true)
  assert.equal(m.stale, undefined)
  assert.equal(m.old, true)
  assert.match(m.error, /답을 받지 못했어요/)
})
