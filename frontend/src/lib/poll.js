export const MINUTE = 60_000

// 앞의 조회(run)가 끝나고 wait가 지나면 다시 조회한다. 응답이 늦어도 요청이 겹치지 않는다.
// 브라우저는 가려진 화면의 타이머를 늦추므로, 돌아왔을 때 이미 때가 지났으면 바로 조회한다.
// first는 첫 조회 전에 기다릴 시간이다. 돌려준 함수를 부르면 멈춘다.
export function poll(run, wait, first = wait) {
  let timer
  let due = Infinity // 다음 조회 시각. 조회하는 동안에는 없다
  let stopped = false

  const plan = (ms) => {
    due = Date.now() + ms
    timer = setTimeout(go, ms)
  }
  const go = async () => {
    clearTimeout(timer)
    due = Infinity
    await run()
    if (!stopped) plan(wait)
  }
  const onShow = () => {
    if (!document.hidden && Date.now() >= due) go()
  }

  document.addEventListener('visibilitychange', onShow)
  if (first) plan(first)
  else go()
  return () => {
    stopped = true
    clearTimeout(timer)
    document.removeEventListener('visibilitychange', onShow)
  }
}
