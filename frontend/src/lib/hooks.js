import { useEffect, useRef, useState, useSyncExternalStore } from 'react'
import { getBriefings, getCompanies } from '../api'
import { loadPicked, savePicked } from './watchlist'

// 메뉴에 보이는 순서와 이름
export const VIEW_NAMES = { watch: '관심 기업', home: '전체 뉴스', major: '주요 소식', chat: '전체 채팅' }

const subscribe = (onChange) => {
  window.addEventListener('hashchange', onChange)
  return () => window.removeEventListener('hashchange', onChange)
}

// 주소의 # 뒤로 화면을 정한다: #watch, #home, #major, #chat, #home/pce
export function useRoute() {
  const hash = useSyncExternalStore(subscribe, () => window.location.hash)
  const [view, id] = hash.slice(1).split('/')
  return { view: Object.hasOwn(VIEW_NAMES, view) ? view : 'home', id }
}

export const go = (path) => {
  window.location.hash = path
}

// 관심 기업. 고를 수 있는 기업은 서버가 정하고, 고른 티커는 브라우저에만 저장한다.
// 화면을 열거나(open) 선택을 바꿀 때마다 관련 소식을 다시 받는다.
export function useWatch(open) {
  const [companies, setCompanies] = useState([])
  const [picked, setPicked] = useState(loadPicked)
  const [result, setResult] = useState(null) // { tickers, analysis_status, items }

  useEffect(() => {
    getCompanies().then(setCompanies)
  }, [])

  // 서버에 없는 티커가 하나라도 섞이면 요청 전체가 거절되므로 목록에 있는 것만 보낸다.
  const tickers = companies.map((c) => c.ticker).filter((t) => picked.includes(t)).join()
  useEffect(() => {
    if (!open || !tickers) return
    let active = true
    getBriefings(tickers.split(',')).then((r) => active && setResult({ ...r, tickers }))
    return () => {
      active = false // 늦게 도착한 이전 선택의 응답은 버린다
    }
  }, [open, tickers])

  const toggle = (ticker) => {
    const next = picked.includes(ticker) ? picked.filter((t) => t !== ticker) : [...picked, ticker]
    setPicked(next)
    savePicked(next)
    return next
  }

  return { companies, picked, toggle, tickers, result: result?.tickers === tickers ? result : null }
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
