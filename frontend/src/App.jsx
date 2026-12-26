import { useEffect, useRef, useState } from 'react'
import { askQuestion, getEvent, getEvents, getNewEvents } from './api'
import DemoTimes from './components/DemoTimes'
import { MenuIcon } from './components/Icons'
import ListPane from './components/ListPane'
import NewsDetail from './components/NewsDetail'
import Sidebar from './components/Sidebar'
import Toast from './components/Toast'
import { DEMO_AFTER_NEWS, DEMO_TIMES } from './lib/demo'
import { go, useRoute, useWatch, VIEW_NAMES } from './lib/hooks'

const EMPTY = []
const NO_DATA = { fresh: EMPTY, past: EMPTY, major: EMPTY, extra: {} }

export default function App() {
  const { view, id } = useRoute()
  const [clock, setClock] = useState(DEMO_TIMES[0]) // 시안용 시계
  const [data, setData] = useState(null) // { now, fresh, past, major, extra }
  const [failed, setFailed] = useState(false)
  const [waiting, setWaiting] = useState(EMPTY) // 아직 화면에 넣지 않은 새 소식
  const [toastOpen, setToastOpen] = useState(false)
  const [read, setRead] = useState(() => new Set())
  const [talks, setTalks] = useState({}) // { chat: [...], pce: [...] }
  const [menuOpen, setMenuOpen] = useState(false)
  const [shownId, setShownId] = useState(null) // 닫히는 동안에도 보여줄 소식
  const nextId = useRef(0)
  const watch = useWatch(view === 'watch')

  // 소식 불러오기
  useEffect(() => {
    let active = true
    getEvents(clock.now)
      .then((lists) => {
        if (!active) return
        setData({ now: clock.now, ...lists, extra: {} })
        setFailed(false)
      })
      .catch(() => active && setFailed(true))
    return () => {
      active = false
    }
  }, [clock])

  // 새 소식 확인. 시안에서는 밤 시간대를 고르면 한 번만 확인한다. 실제로는 1분마다 확인한다.
  useEffect(() => {
    if (!clock.newsAfter) return
    let active = true
    const timer = setTimeout(async () => {
      const { events: found } = await getNewEvents(clock.now).catch(() => ({ events: [] }))
      if (!active || !found.length) return
      setWaiting(found)
      setToastOpen(true)
    }, clock.newsAfter)
    return () => {
      active = false
      clearTimeout(timer)
    }
  }, [clock])

  useEffect(() => {
    document.title = (waiting.length ? `(${waiting.length}) ` : '') + '경제 뉴스 관제실'
  }, [waiting])

  const { fresh, past, major, extra } = data ?? NO_DATA
  const events = [...fresh, ...past, ...major, ...Object.values(extra).filter(Boolean)]

  // 목록에 없는 소식을 열거나 채팅이 찾아내면 그 소식만 따로 가져온다. 없는 소식은 null로 적어둔다.
  const needed = [id, ...(talks.chat ?? EMPTY).flatMap((m) => m.event_ids ?? EMPTY)]
  const missing = [...new Set(needed)].filter((x) => x && !(x in extra) && !events.some((e) => e.id === x)).join()
  useEffect(() => {
    if (!data || !missing) return
    let active = true
    const ids = missing.split(',')
    Promise.all(ids.map((x) => getEvent(x).catch(() => null))).then((found) => {
      if (!active) return
      const added = Object.fromEntries(ids.map((x, i) => [x, found[i]]))
      setData((d) => ({ ...d, extra: { ...d.extra, ...added } }))
    })
    return () => {
      active = false
    }
  }, [data, missing])

  const selected = events.find((e) => e.id === id)
  const selectedId = selected?.id

  useEffect(() => {
    const onKey = (e) => {
      if (e.key !== 'Escape') return
      if (menuOpen) setMenuOpen(false)
      else if (selectedId) go(view)
    }
    window.addEventListener('keydown', onKey)
    return () => window.removeEventListener('keydown', onKey)
  }, [menuOpen, selectedId, view])

  // 소식을 열면 읽은 것으로 표시한다.
  if (selectedId && selectedId !== shownId) setShownId(selectedId)
  if (selectedId && !read.has(selectedId)) setRead(new Set(read).add(selectedId))

  const shown = events.find((e) => e.id === shownId)
  const isUnread = (e) => e.place === 'new' && !read.has(e.id)

  const changeClock = (next) => {
    setClock({ ...next })
    setWaiting(EMPTY)
    setToastOpen(false)
  }
  const showNew = () => changeClock({ key: clock.key, now: DEMO_AFTER_NEWS })

  const openView = (next) => {
    if (next === 'home' && waiting.length) showNew()
    setMenuOpen(false)
    go(next)
  }
  // 기업을 고르면 관심 기업으로, 마지막 기업을 해제하면 전체 뉴스로 간다.
  const pickCompany = (ticker) => {
    const picked = watch.toggle(ticker)
    if (picked.includes(ticker)) go('watch')
    else if (view === 'watch' && !watch.companies.some((c) => picked.includes(c.ticker))) go('home')
  }
  const openEvent = (eventId) => {
    setMenuOpen(false)
    go(`${view}/${eventId}`)
  }

  // eventId가 없으면 전체 채팅으로 묻는다.
  const ask = async (question, eventId) => {
    const key = eventId ?? 'chat'
    const messageId = ++nextId.current
    setTalks((t) => ({ ...t, [key]: [...(t[key] ?? []), { id: messageId, question }] }))
    const reply = await askQuestion({ question, event_id: eventId ?? null }).catch(() => ({
      answer: '답변을 가져오지 못했어요. 잠시 뒤 다시 물어봐 주세요.',
    }))
    setTalks((t) => ({ ...t, [key]: t[key].map((m) => (m.id === messageId ? { ...m, ...reply } : m)) }))
  }

  return (
    <div className={menuOpen ? 'app open' : 'app'}>
      <div className="mob">
        <button type="button" aria-label="메뉴 열기" aria-expanded={menuOpen} onClick={() => setMenuOpen(!menuOpen)}>
          <MenuIcon />
        </button>
        경제 뉴스 관제실
        <small>예시</small>
      </div>
      <Sidebar
        view={view}
        hasNew={waiting.length > 0}
        watch={watch}
        onView={openView}
        onPick={pickCompany}
      >
        <DemoTimes
          current={clock.key}
          onPick={(t) => {
            changeClock(t)
            setMenuOpen(false)
            go('home')
          }}
        />
      </Sidebar>
      <div className="shade" onClick={() => setMenuOpen(false)} />

      <main className={selected ? 'on' : undefined}>
        {data ? (
          <ListPane
            view={view}
            now={data.now}
            events={events}
            fresh={fresh}
            past={past}
            major={major}
            watch={watch}
            selectedId={selectedId}
            isUnread={isUnread}
            talk={talks.chat ?? EMPTY}
            onView={openView}
            onPick={pickCompany}
            onOpen={openEvent}
            onAsk={(q) => ask(q)}
          />
        ) : (
          <div className="in">
            <p role="status">
              {failed ? '소식을 불러오지 못했어요. 잠시 뒤 새로고침해 주세요.' : '소식을 불러오고 있어요…'}
            </p>
          </div>
        )}
        {shown && (
          <NewsDetail
            key={shown.id}
            event={shown}
            now={data.now}
            backLabel={VIEW_NAMES[view]}
            talk={talks[shown.id] ?? EMPTY}
            onClose={() => go(view)}
            onAsk={(q) => ask(q, shown.id)}
          />
        )}
      </main>

      {toastOpen && (
        <Toast
          events={waiting}
          onShow={() => {
            showNew()
            openView('home')
          }}
          onLater={() => setToastOpen(false)}
        />
      )}
    </div>
  )
}
