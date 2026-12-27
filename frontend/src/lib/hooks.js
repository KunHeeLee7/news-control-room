import { useEffect, useRef, useState, useSyncExternalStore } from 'react'
import { askQuestion, getBriefings, getCompanies } from '../api'
import { MINUTE, poll } from './poll'
import { checkAnswer, historyOf, unanswered } from './talk'
import { confirmed, loadPicked, savePicked } from './watchlist'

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
// 화면을 열거나(open) 선택을 바꾸면 관련 소식을 받고, 열어 둔 동안 1분마다 다시 받는다.
// 기업 판정만 늦게 끝난 소식은 새 소식 확인(/events/new)에 나오지 않아 따로 조회해야 한다.
export function useWatch(open) {
  const [companies, setCompanies] = useState(null) // 아직 받지 못했으면 null
  const [failed, setFailed] = useState(false)
  const [tries, setTries] = useState(0)
  const [picked, setPicked] = useState(loadPicked)
  const [result, setResult] = useState(null) // { tickers, checked_at, analysis_status, items, requestError }

  useEffect(() => {
    let active = true
    getCompanies()
      .then((list) => active && setCompanies(list))
      .catch(() => active && setFailed(true))
    return () => {
      active = false
    }
  }, [tries])

  // 기업 목록을 받지 못했으면 1분마다 다시 시도한다.
  useEffect(() => {
    if (failed && !companies) return poll(() => setTries((n) => n + 1), MINUTE)
  }, [failed, companies])

  // 서버에 없는 티커가 하나라도 섞이면 요청 전체가 거절되므로 목록에 있는 것만 보낸다.
  const tickers = (companies ?? []).map((c) => c.ticker).filter((t) => picked.includes(t)).join()
  useEffect(() => {
    if (!open || !tickers) return
    let active = true
    const load = async () => {
      const next = await getBriefings(tickers.split(','))
        .then(confirmed)
        .catch((error) => ({ requestError: error.status ? 'server' : 'network' }))
      if (!active) return // 늦게 도착한 이전 선택의 응답은 버린다
      // 실패하면 받아 둔 소식은 그대로 두고 이유만 덧붙인다.
      setResult((old) => (next.requestError && old?.tickers === tickers ? { ...old, ...next } : { ...next, tickers }))
    }
    const stop = poll(load, MINUTE, 0)
    return () => {
      active = false
      stop()
    }
  }, [open, tickers, tries])

  const toggle = (ticker) => {
    const next = picked.includes(ticker) ? picked.filter((t) => t !== ticker) : [...picked, ticker]
    setPicked(next)
    savePicked(next)
    return next
  }

  // 다시 받는다. 이미 보이는 카드는 새 결과가 올 때까지 그대로 둔다.
  const retry = () => {
    setFailed(false)
    setResult((old) => (old?.items && old.analysis_status !== 'unavailable' ? { ...old, requestError: undefined } : null))
    setTries((n) => n + 1)
  }

  return {
    companies: companies ?? [],
    ready: companies !== null,
    failed: failed && !companies,
    picked,
    toggle,
    tickers,
    result: result?.tickers === tickers ? result : null,
    retry,
  }
}

// 질문과 답. key와 대화를 나누는 기준은 talk.js에 있다. target은 { event_id, ticker }이고 전체 채팅이면 비어 있다.
// 기업 상세는 보고 있는 기업(ticker)의 대화 하나만 유지한다. 기업을 바꾸면 비우고, 돌아와도 이전 요청을 복원하지 않는다.
// 같은 기업에서 소식이나 근거가 바뀌면(changed) 답은 비운다(cleared).
export function useTalks(activeKey = null, expectedEvidence = null, ticker = null) {
  const scope = JSON.stringify([activeKey, expectedEvidence])
  const [active, setActive] = useState({ scope, ticker, changed: false, cleared: false })
  const [talks, setTalks] = useState({})
  const nextId = useRef(0)
  if (active.scope !== scope) {
    const changed = active.ticker === ticker
    const talk = changed ? Object.values(talks).flat() : []
    setActive({ scope, ticker, changed, cleared: changed && (active.cleared || talk.some((m) => m.answer)) })
    setTalks({ [activeKey]: unanswered(talk) })
  }

  // 다시 물을 때는 실패한 문답(old)을 빼고 맨 아래에 새로 묻는다. 답은 번호로 찾아 물어본 자리에 넣는다.
  const ask = async (key, target, question, old) => {
    const id = ++nextId.current
    const history = historyOf(talks[key] ?? [])
    setTalks((t) => ({ ...t, [key]: [...(t[key] ?? []).filter((m) => m.id !== old?.id), { id, question, waiting: true }] }))
    const reply = await askQuestion({ event_id: null, ...target, question, history })
      .then((r) => (target.ticker ? checkAnswer(r, key, expectedEvidence) : r))
      .catch((e) => ({ error: typeof e.detail === 'string' ? e.detail : '답변을 가져오지 못했어요.' }))
    setTalks((t) => {
      if (!t[key]?.some((m) => m.id === id && m.waiting)) return t // 그사이 바뀐 소식에는 늦은 답을 넣지 않는다
      return { ...t, [key]: t[key].map((m) => (m.id === id ? { ...m, ...reply, waiting: false } : m)) }
    })
  }

  return { talks, ask, changed: active.changed, cleared: active.cleared }
}

// 대화에 새 말이 붙으면 마지막 질문까지 내린다. 답이 길어도 첫 줄부터 읽을 수 있게 질문을 맨 위에 둔다.
// 처음 열거나 다른 대화(key)로 바꿀 때는 움직이지 않는다.
export function useScrollToNewTalk(ref, talk, key) {
  const seen = useRef({ talk, key })
  useEffect(() => {
    const before = seen.current
    seen.current = { talk, key }
    if (!talk?.length || before.talk === talk || before.key !== key) return
    const body = ref.current.querySelector('.in')
    const last = body?.querySelector('.talk')?.lastElementChild
    if (!last) return
    const panel = body.scrollHeight > body.clientHeight ? body : ref.current
    panel.scrollBy?.(0, last.getBoundingClientRect().top - panel.getBoundingClientRect().top - 16)
  }, [ref, talk, key])
}
