import assert from 'node:assert/strict'
import { test } from 'node:test'
import { setImmediate as settle } from 'node:timers/promises' // 끝난 응답이 처리될 틈을 준다
import { MINUTE, poll } from './poll.js'

globalThis.document = Object.assign(new EventTarget(), { hidden: false })
const turnTo = (hidden) => {
  document.hidden = hidden
  document.dispatchEvent(new Event('visibilitychange'))
}
const fakeClock = (t) => {
  t.mock.timers.enable({ apis: ['setTimeout', 'Date'] })
  return t.mock.timers
}

test('앞의 조회가 끝난 뒤부터 1분을 세어 요청이 겹치지 않는다', async (t) => {
  const clock = fakeClock(t)
  let finish
  const run = t.mock.fn(() => new Promise((done) => (finish = done)))
  const stop = poll(run, MINUTE)

  clock.tick(MINUTE - 1)
  assert.equal(run.mock.callCount(), 0)
  clock.tick(1)
  assert.equal(run.mock.callCount(), 1)
  clock.tick(10 * MINUTE)
  turnTo(false)
  assert.equal(run.mock.callCount(), 1) // 아직 응답을 기다리는 중

  finish()
  await settle()
  clock.tick(MINUTE - 1)
  assert.equal(run.mock.callCount(), 1)
  clock.tick(1)
  assert.equal(run.mock.callCount(), 2)
  stop()
})

test('멈춘 뒤에는 기다리던 응답이 와도 다시 하지 않는다', async (t) => {
  const clock = fakeClock(t)
  let finish
  const run = t.mock.fn(() => new Promise((done) => (finish = done)))
  const stop = poll(run, MINUTE, 0)
  assert.equal(run.mock.callCount(), 1) // first가 0이면 바로 한다

  stop()
  finish()
  await settle()
  clock.tick(10 * MINUTE)
  turnTo(false)
  assert.equal(run.mock.callCount(), 1)
})

test('가려진 동안 때가 지났으면 돌아왔을 때 한 번만 바로 한다', async (t) => {
  const clock = fakeClock(t)
  const run = t.mock.fn(async () => {})
  const stop = poll(run, MINUTE, 0)
  await settle()

  turnTo(true)
  turnTo(false)
  assert.equal(run.mock.callCount(), 1) // 아직 1분이 지나지 않았다

  clock.setTime(5 * MINUTE) // 브라우저가 타이머를 멈춘 채 시간만 흘렀다
  turnTo(true)
  assert.equal(run.mock.callCount(), 1)
  turnTo(false)
  turnTo(false)
  assert.equal(run.mock.callCount(), 2)

  await settle()
  clock.tick(MINUTE)
  assert.equal(run.mock.callCount(), 3) // 밀린 타이머가 따로 남아 있지 않다
  stop()
})
