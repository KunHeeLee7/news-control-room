import { useSyncExternalStore } from 'react'
import { parse, start, step } from './route'

// 화면 이동. 주소가 바뀌면 상태를 한 번에 바꾸고, 떠난 화면의 스크롤 위치와 눌렀던 버튼을 기억한다.
let state = start(window.location.hash)
let intent = null // go로 옮길 때의 방식. 브라우저의 뒤로·앞으로 가기면 비어 있다
const listeners = new Set()
const places = new Map() // 화면마다 { top, opener, turned }. turned는 화살표로 쪽을 넘겨 떠났다는 표시

const scroller = () => document.querySelector('.pane:not([inert]) .in')

window.addEventListener('hashchange', () => {
  const how = intent ?? { back: true }
  intent = null
  const next = step(state, parse(window.location.hash), how)
  if (next === state) return
  const opener = how.back ? places.get(state.path)?.opener : document.activeElement?.dataset?.f
  places.set(state.path, { top: scroller()?.scrollTop ?? 0, opener, turned: next.turned })
  state = next
  listeners.forEach((run) => run())
})

const subscribe = (run) => {
  listeners.add(run)
  return () => listeners.delete(run)
}

export const getNav = () => state
export const useNav = () => useSyncExternalStore(subscribe, getNav)
export const placeOf = (path) => places.get(path)

// how: { back } 뒤로 가기, { from } 다른 메뉴로 건너갈 때 돌아올 곳의 이름
export function go(path, how = {}) {
  if (window.location.hash === `#${path}`) return
  intent = how
  window.location.hash = path
}

// 상세를 열지 않고 목록 맨 위에 있을 때. 이때만 새 목록으로 조용히 바꾼다.
export const atRest = () => !state.route.id && state.route.view !== 'chat' && !scroller()?.scrollTop
