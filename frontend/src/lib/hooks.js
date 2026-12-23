import { useEffect, useRef, useSyncExternalStore } from 'react'

const VIEWS = ['home', 'major', 'chat']

const subscribe = (onChange) => {
  window.addEventListener('hashchange', onChange)
  return () => window.removeEventListener('hashchange', onChange)
}

// 주소의 # 뒤로 화면을 정한다: #home, #major, #chat, #home/pce
export function useRoute() {
  const hash = useSyncExternalStore(subscribe, () => window.location.hash)
  const [view, id] = hash.slice(1).split('/')
  return { view: VIEWS.includes(view) ? view : 'home', id }
}

export const go = (path) => {
  window.location.hash = path
}

// 대화가 바뀌면 맨 아래로 내린다. 처음 열 때는 움직이지 않는다.
export function useScrollToNewTalk(ref, talk) {
  const seen = useRef(talk)
  useEffect(() => {
    if (seen.current === talk) return
    seen.current = talk
    ref.current.scrollTop = ref.current.scrollHeight
  }, [ref, talk])
}
