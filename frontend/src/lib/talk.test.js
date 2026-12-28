import assert from 'node:assert/strict'
import { test } from 'node:test'
import { evidenceKey } from './watchlist.js'
import { askQuestion } from '../api/http.js'
import {
  askFailure, chatPath, checkAnswer, companyKey, finishTalk, hideOld, historyOf,
  loadTalks, nextQuestions, questionTarget, saveTalks, scopeOf, sourcesOf,
} from './talk.js'

const evidence = [
  { kind: 'event', article_id: 1, url: 'https://example.org/event' },
  { kind: 'filing', document_id: 'fy', document_version: 1, part_id: 'p', url: 'https://example.org/filing' },
]
const reply = { event_id: 'rule', revision: 2, ticker: 'NVDA', answer_status: 'answered', answer: '답', evidence }

test('기업만 고르면 기업 전체를 묻고, 근거 없는 소식 질문을 일반 질문으로 바꾸지 않는다', () => {
  assert.deepEqual(questionTarget(undefined, 'NVDA'), { ticker: 'NVDA' })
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
    { question: '1', answer: 'a' },
    { question: '2', answer: 'b' },
    { question: '3', answer: 'c' },
    { question: '4', answer: 'd' },
  ])
  assert.deepEqual(historyOf([]), [])
  const many = Array.from({ length: 9 }, (_, i) => ({ id: i, question: `${i}`, answer: 'a', evidence }))
  assert.deepEqual(historyOf(many).map((m) => m.question), ['3', '4', '5', '6', '7', '8'])
})

test('자료에서 답을 못 찾은 질문도 다음 질문의 문맥으로 보내고 거절한 질문은 뺀다', () => {
  const held = { id: 1, question: '환율 얼마야?', answer: '확인하지 못했어요', answer_status: 'insufficient_evidence', evidence: [], basis: 'none' }
  assert.equal(historyOf([held]).length, 1)
  assert.equal(historyOf([{ ...held, basis: 'sources' }]).length, 0)
  assert.equal(historyOf([{ ...held, archived: true }]).length, 0)
  assert.equal(historyOf([{ id: 2, question: '안녕', answer: '안녕하세요', basis: 'chat' }]).length, 1)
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
  saveTalks({ chat: [{ id: 1, question: 'q', answer: 'a' }, { id: 2, question: 'w', waiting: true, draft: '쓰다 만' }], 'chat/NVDA': [] })
  const { chat, ...rest } = loadTalks()
  assert.deepEqual(rest, {})
  assert.equal(chat[0].answer, 'a')
  assert.ok(!chat[1].waiting && chat[1].error && !('draft' in chat[1]))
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

const lines = (...rows) => new Response(rows.map((r) => JSON.stringify(r) + '\n').join(''))

test('답을 쓰는 대로 받고, 마지막 줄의 확인된 결과를 돌려주며, 실패한 질문을 자동으로 재전송하지 않는다', async (t) => {
  const body = { question: '지금', history: [{ question: '전', answer: '답' }] }
  const done = { status: 200, result: reply, history_reset: false }
  const bytes = new TextEncoder().encode(JSON.stringify({ text: '미국이' }) + '\n' + JSON.stringify(done))
  const queue = [
    lines({ text: '미국' }, { text: '미국이 발표' }, done),
    lines({ ...done, history_reset: true }),
    lines({ status: 503, detail: 'private-token', history_reset: true }),
    lines({ ...done, history_reset: true }),
    Response.json({ detail: '형식' }, { status: 422 }),
    lines({ text: '쓰다 끊긴 답' }),
    // 한글 한 글자가 두 조각으로 나뉘어 와도 읽는다.
    new Response(new ReadableStream({ start(c) { for (const b of bytes) c.enqueue(Uint8Array.of(b)); c.close() } })),
  ]
  const fetch = t.mock.method(globalThis, 'fetch', async (url, init) => {
    assert.equal(url, '/ask/stream')
    assert.equal(init.method, 'POST')
    return queue.shift()
  })
  const seen = []
  assert.deepEqual(await askQuestion(body, (text) => seen.push(text)), reply)
  assert.deepEqual(seen, ['미국', '미국이 발표'])
  assert.equal((await askQuestion(body)).historyReset, true)
  const failed = await askQuestion(body).catch(askFailure)
  assert.equal(failed.historyReset, true)
  assert.doesNotMatch(failed.error, /private-token|한도/)
  assert.equal(fetch.mock.callCount(), 3)
  assert.deepEqual(await askQuestion({ ...body, history: [] }), reply)
  assert.equal((await askQuestion(body).catch(askFailure)).needsChange, true)
  assert.ok((await askQuestion(body).catch(askFailure)).error)
  const small = []
  assert.deepEqual(await askQuestion(body, (text) => small.push(text)), reply)
  assert.deepEqual(small, ['미국이'])
})

test('쓰다 만 답은 답이 오면 사라진다', () => {
  const talk = [{ id: 1, question: '왜?', waiting: true, draft: '미국이' }]
  assert.equal(finishTalk(talk, 1, { error: '실패' })[0].draft, undefined)
  // 쓰는 사이 소식이 바뀌면 다시 기다리는 모습만 보인다.
  const [m] = hideOld(talk, () => true)
  assert.ok(m.waiting && !m.draft)
})

test('버린 답은 소식이 새로 오면 다시 물을 수 있다', () => {
  const [m] = hideOld([{ id: 1, question: '왜?', scope: 'a', ticker: 'NVDA', stale: true, error: '바뀌었어요' }], () => true)
  assert.equal(m.stale, undefined)
  assert.equal(m.old, true)
  assert.match(m.error, /답을 받지 못했어요/)
})

test('답이 실제로 쓴 근거만 보여주고, 표시가 없는 예전 대화는 둘 다 보여준다', () => {
  assert.deepEqual(sourcesOf({ evidence, used_sources: ['filing'] }), [evidence[1]])
  assert.deepEqual(sourcesOf({ evidence, used_sources: [] }), [])
  assert.deepEqual(sourcesOf({ evidence }), evidence)
})

test('추천 질문은 답을 받은 뒤에만, 아직 묻지 않은 것만 나온다', () => {
  assert.deepEqual(nextQuestions([], 'AMD'), [])
  const first = { id: 1, question: '왜?', answer: '답', evidence }
  assert.equal(nextQuestions([first], 'AMD').length, 3)
  assert.ok(!nextQuestions([first, { id: 2, question: '다른 회사도 나와?' }], 'AMD').includes('다른 회사도 나와?'))
  assert.deepEqual(nextQuestions([{ ...first, answer: '[예시] 답' }], 'AMD'), ['그럼 더 확인할 점은?'])
  assert.deepEqual(nextQuestions([first], 'AMD', true), ['그럼 더 확인할 점은?'])
})

test('기업 전체에 대한 답은 소식이나 공시 하나만 있어도 이어서 물을 수 있다', () => {
  const filing = { id: 1, question: '무슨 사업을 해?', answer: '칩을 만들어요.', event_ids: [], extra_evidence: [evidence[1]] }
  assert.equal(historyOf([filing]).length, 1)
  assert.deepEqual(sourcesOf(filing), [])
  assert.equal(historyOf([{ ...filing, extra_evidence: [] }]).length, 0)
  assert.ok(nextQuestions([filing], '엔비디아', false, true).length)
  assert.deepEqual(nextQuestions([filing], '엔비디아', true, true), [])
})

test('일반 지식으로 답하면 근거가 없어도 보여주고 이어서 물을 수 있다', () => {
  const general = { ...reply, evidence: [], used_sources: [], basis: 'general' }
  const key = companyKey(reply, reply.ticker)
  assert.equal(checkAnswer(general, key, 'any'), general)
  assert.ok(checkAnswer({ ...general, basis: 'sources' }, key, 'any').error)
  assert.equal(historyOf([{ id: 1, question: '관세가 뭐야?', ...general }]).length, 1)
})

test('숨긴 답이 있으면 그 뒤의 문답만 이어서 보낸다', () => {
  const turn = (id, more) => ({ id, question: `q${id}`, answer: `a${id}`, event_ids: ['x'], ...more })
  const talk = [turn(1), { id: 2, question: 'q2', old: true, error: '숨김' }, turn(3)]
  assert.deepEqual(historyOf(talk).map((m) => m.question), ['q3'])
  assert.equal(historyOf([turn(1), turn(3)]).length, 2)
})

test('실시간 주소가 없는 예전 서버에는 한 번에 받는 주소로 다시 묻는다', async (t) => {
  const real = globalThis.fetch
  t.after(() => { globalThis.fetch = real })
  const calls = []
  globalThis.fetch = async (url, init) => {
    calls.push([url, JSON.parse(init.body).history.length])
    return url.endsWith('/ask/stream')
      ? new Response('{"detail":"Not Found"}', { status: 404 })
      : new Response('{"answer":"답"}', { status: 200, headers: { 'X-Chat-History': 'reset' } })
  }
  const history = Array.from({ length: 6 }, () => ({ question: 'q', answer: 'a' }))
  assert.deepEqual(await askQuestion({ question: 'q', history }), { answer: '답', historyReset: true })
  assert.deepEqual(calls, [['/ask/stream', 6], ['/ask', 3]])
})
