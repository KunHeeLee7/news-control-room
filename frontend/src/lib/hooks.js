import { useEffect, useMemo, useRef, useState } from 'react'
import { askQuestion, getBriefings, getCompanies } from '../api'
import { infoOf } from './companies'
import { MINUTE, poll } from './poll'
import { askFailure, checkAnswer, finishTalk, historyOf, isTalksKey, loadTalks, saveTalks } from './talk'
import { confirmed, loadPicked, savePicked } from './watchlist'

const EMPTY = []

// 기업과 소식의 관련. 소식 카드에는 고르지 않은 기업도 표시하므로 모든 기업의 관련을 받는다.
// 고를 수 있는 기업은 서버가 정하고, 고른 티커는 브라우저에만 저장한다.
// 기업 판정만 늦게 끝난 소식은 새 소식 확인(/events/new)에 나오지 않아 1분마다 따로 조회한다.
export function useWatch() {
  const [list, setList] = useState(null) // 아직 받지 못했으면 null
  const [failed, setFailed] = useState(false)
  const [tries, setTries] = useState(0)
  const [saved, setSaved] = useState(loadPicked)
  const [result, setResult] = useState(null) // { tickers, checked_at, analysis_status, items, requestError }

  // 공시 준비가 끝나거나 기업이 늘면 열어 둔 화면에도 나타나도록 1분마다 다시 받는다.
  useEffect(() => {
    let active = true
    const load = () =>
      getCompanies()
        .then((next) => {
          if (!active) return
          setFailed(false)
          setList(next)
        })
        .catch(() => active && setFailed(true))
    const stop = poll(load, MINUTE, 0)
    return () => {
      active = false
      stop()
    }
  }, [tries])

  const companies = useMemo(() => (list ?? EMPTY).map((c) => ({ ...c, ...infoOf(c.ticker) })), [list])
  const tickers = companies.map((c) => c.ticker).join()
  useEffect(() => {
    if (!tickers) return
    let active = true
    const load = async () => {
      const next = await getBriefings(tickers.split(','))
        .then(confirmed)
        .catch((error) => ({ requestError: error.status ? 'server' : 'network' }))
      if (!active) return
      // 실패하면 받아 둔 소식은 그대로 두고 이유만 덧붙인다.
      setResult((old) => (next.requestError ? { ...old, ...next } : { ...next, tickers }))
    }
    const stop = poll(load, MINUTE, 0)
    return () => {
      active = false
      stop()
    }
  }, [tickers, tries])

  const pick = (ticker, on) => {
    const next = on ? [...new Set([...saved, ticker])] : saved.filter((t) => t !== ticker)
    setSaved(next)
    savePicked(next)
  }

  // 기업 목록이 달라지면 이전 목록의 공시 근거로 질문을 보내지 않는다.
  const current = tickers && result?.tickers === tickers ? result : null
  // 재시도 중에도 실패 안내와 질문 제한은 성공 응답을 받을 때까지 유지한다.
  const retry = () => {
    setTries((n) => n + 1)
  }

  return {
    companies,
    ready: list !== null,
    failed,
    picked: companies.map((c) => c.ticker).filter((t) => saved.includes(t)),
    pick,
    items: current?.items ?? EMPTY,
    loaded: Boolean(current?.items),
    status: result?.requestError ?? current?.analysis_status,
    checkedAt: current?.checked_at,
    retry,
  }
}

// 채팅방마다 쌓는 질문과 답. 새로고침해도 이어진다.
// about은 { target: 서버에 보낼 대상, scope, key와 expected: 기업 공시까지 물었을 때 답을 확인할 기준, title: 소식 제목 }이다.
export function useTalks() {
  const [talks, setTalks] = useState(loadTalks)
  const busy = useRef(new Set())
  // 처음 읽은 값과, 다른 탭에서 받아 온 값은 다시 저장하지 않는다.
  const stored = useRef(talks)
  useEffect(() => {
    if (stored.current !== talks) saveTalks(talks)
  }, [talks])
  // 다른 탭에서 나눈 대화를 받아 온다. 이 탭에서 답을 기다리는 방은 그대로 둔다.
  useEffect(() => {
    const onStorage = (e) => {
      if (!isTalksKey(e.key)) return
      const others = loadTalks()
      setTalks((mine) => {
        const kept = [...busy.current].filter((room) => mine[room]).map((room) => [room, mine[room]])
        const next = { ...others, ...Object.fromEntries(kept) }
        if (!kept.length) stored.current = next
        return next
      })
    }
    window.addEventListener('storage', onStorage)
    return () => window.removeEventListener('storage', onStorage)
  }, [])

  // 다시 물을 때는 실패한 문답(old)을 빼고 맨 아래에 새로 묻는다. 답은 번호로 찾아 물어본 자리에 넣는다.
  const ask = async (room, about, question, old, shown) => {
    if (busy.current.has(room)) return
    busy.current.add(room)
    const { target, scope, key, expected, title, seen } = about
    const talk = talks[room] ?? []
    const id = Math.max(0, ...talk.map((m) => m.id)) + 1
    // 서버는 같은 것에 대해 나눈 대화만 이어 준다. 다른 대상이 섞이면 이전 대화를 모두 버린다.
    const history = historyOf((shown ?? talk).filter((m) => m.scope === scope))
    const item = { id, question, waiting: true, scope, title, ticker: target.ticker }
    setTalks((t) => ({ ...t, [room]: [...(t[room] ?? []).filter((m) => m.id !== old?.id), item] }))
    // 쓰는 중인 답(draft)은 보여주기만 한다. 확인을 마친 답이 오면 바뀐다.
    const onText = (draft) =>
      setTalks((t) => ({ ...t, [room]: t[room]?.map((m) => (m.id === id && m.waiting ? { ...m, draft } : m)) }))
    const reply = await askQuestion({ event_id: null, ...target, question, history }, onText)
      .then((r) => (key ? checkAnswer(r, key, expected) : r))
      .catch((e) => askFailure(e))
    busy.current.delete(room)
    // 기업 답에는 물어본 기업이 다시 실려 온다. 질문할 때 적어 둔 값을 지키도록 뒤에 둔다.
    setTalks((t) => ({ ...t, [room]: finishTalk(t[room], id, { ...reply, id, scope, ticker: target.ticker, seenAt: seen?.() }) }))
  }

  return { talks, ask }
}
