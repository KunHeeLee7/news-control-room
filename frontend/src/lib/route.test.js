import assert from 'node:assert/strict'
import { test } from 'node:test'
import { pageAt, pageOf, parse, pastPath, pathOf, start, step } from './route.js'
import { chatPath } from './talk.js'

const to = (old, hash, how) => step(old, parse(hash), how)

test('전체, 기업 선택, 기사, 기업별 공시 대화는 주소가 겹치지 않는다', () => {
  const paths = [
    chatPath(), chatPath(null, 'NVDA'), chatPath('rule'),
    chatPath('rule', 'NVDA'), chatPath('rule', 'AMD'), chatPath('trade', 'NVDA'),
  ]
  assert.equal(new Set(paths).size, paths.length)
  for (const path of paths) assert.equal(pathOf(parse('#' + path)), path)
  assert.deepEqual(parse('#chat/NVDA/rule'), { view: 'chat', ticker: 'NVDA', room: 'rule' })
})

test('기업 질문 뒤로 가기는 같은 기업의 소식 선택 화면으로 돌아간다', () => {
  const company = start('#chat/AMD')
  const question = to(company, '#chat/AMD/rule', { from: 'AMD' })
  assert.equal(question.jump.from, company.path)
  const returned = to(question, '#' + question.jump.from, { back: true })
  assert.deepEqual(returned.route, company.route)
})

test('주소와 화면이 서로 맞는다', () => {
  for (const path of ['home', 'home/past', 'home/past/3', 'home/3b42', 'major', 'major/past', 'major/3b42', 'watch', 'watch/NVDA', 'watch/NVDA/3b42', 'chat', 'chat/NVDA', 'chat/3b42']) {
    assert.equal(pathOf(parse('#' + path)), path)
  }
  assert.equal(pathOf(parse('')), 'home')
  assert.equal(pathOf(parse('#nope')), 'home')
  assert.equal(pathOf(parse('#watch/3b42')), 'home/3b42') // 예전 주소
})

test('새 소식과 지난 소식 선택은 전체 소식과 주요 소식이 함께 쓴다', () => {
  let s = to(start('#home'), '#home/past')
  assert.equal(s.lastGroup, 'past')
  s = to(to(s, '#home/3b42'), '#watch')
  assert.equal(s.lastGroup, 'past')
  assert.equal(to(s, '#major').lastGroup, 'new')
})

test('다른 메뉴로 건너가면 온 길을 따라 하나씩 돌아온다', () => {
  let s = to(start('#home'), '#home/3b42')
  s = to(s, '#watch/NVDA/3b42', { from: '보던 소식' })
  s = to(s, '#chat/3b42', { from: '보던 소식' })
  assert.equal(s.motion, 'rise')
  assert.equal(s.jump.from, 'watch/NVDA/3b42')
  s = to(s, '#watch/NVDA/3b42', { back: true })
  assert.equal(s.motion, 'sink')
  assert.equal(s.jump.from, 'home/3b42')
  s = to(s, '#home/3b42', { back: true })
  assert.equal(s.jump, null)
  assert.equal(to(s, '#home', { back: true }).motion, 'inL')
})

test('더 자세한 화면으로 갈 때만 밀려 들어온다', () => {
  const s = start('#home')
  assert.equal(to(s, '#home/3b42').motion, 'inR')
  assert.equal(to(to(s, '#home/3b42'), '#home/9f').motion, 'fade')
  assert.equal(to(s, '#watch').motion, 'fade')
  assert.equal(to(to(s, '#watch'), '#watch/NVDA').motion, 'inR')
  assert.equal(to(s, '#home'), s)
})

test('지난 소식은 10개씩 빠짐없이 나뉜다', () => {
  const list = Array.from({ length: 23 }, (_, i) => ({ id: `e${i}` }))
  const pages = [1, 2, 3].map((n) => pageOf(list, n))
  assert.deepEqual(pages.map((p) => p.items.length), [10, 10, 3])
  assert.deepEqual(pages.flatMap((p) => p.items), list)
  assert.equal(pageOf(list, 99).page, 3) // 없는 쪽
  assert.deepEqual(pageOf([], 2), { page: 1, pages: 1, items: [] })
  assert.equal(pageOf(list.slice(0, 10)).pages, 1)
  assert.deepEqual(['e0', 'e9', 'e10', 'e22', '없음'].map((id) => pageAt(list, id)), [1, 1, 2, 3, 1])
})

test('쪽 주소는 첫 쪽이면 숫자가 없고, 이상한 숫자는 첫 쪽이다', () => {
  assert.equal(pastPath('major'), 'major/past')
  assert.equal(pastPath('major', 2), 'major/past/2')
  for (const odd of ['0', '1', '-2', 'x', '']) assert.equal(pathOf(parse(`#home/past/${odd}`)), 'home/past')
})

test('쪽을 넘기면 맨 위부터 보고, 소식에서 돌아오면 보던 쪽으로 간다', () => {
  let s = to(start('#home/past'), '#home/past/2')
  assert.deepEqual([s.motion, s.turned], ['inR', true])
  assert.deepEqual([to(s, '#home/past').motion, to(s, '#home/past').turned], ['inL', true])
  assert.equal(to(s, '#home/past', { back: true }).turned, false)
  s = to(s, '#home/3b42')
  assert.equal(s.lastList.home, 'home/past/2')
  assert.equal(to(s, '#' + s.lastList.home, { back: true }).turned, false)
  assert.equal(to(start('#home/past/2'), '#major/past').turned, false)
})
