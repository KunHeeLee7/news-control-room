import { useEffect, useRef, useState } from 'react'
import { getEvent, getEvents, getNewEvents, isDemo } from './api'
import BriefingDetail from './components/BriefingDetail'
import DemoTimes from './components/DemoTimes'
import DetailPane from './components/DetailPane'
import { MenuIcon } from './components/Icons'
import ListPane from './components/ListPane'
import NewsDetail from './components/NewsDetail'
import Notice from './components/Notice'
import Sidebar from './components/Sidebar'
import Toast from './components/Toast'
import { DEMO_AFTER_NEWS, DEMO_TIMES } from './lib/demo'
import { go, useRoute, useTalks, useWatch, VIEW_NAMES } from './lib/hooks'
import { MINUTE, poll } from './lib/poll'

const EMPTY = []
const NO_FEED = { fresh: EMPTY, past: EMPTY, major: EMPTY, sources: EMPTY }

// 상세를 열지 않고 목록 맨 위에 있을 때. 채팅은 찾아 둔 소식이 잠깐 사라지므로 뺀다.
const atRest = () => !/\/|^#chat/.test(window.location.hash) && !document.querySelector('.list .in')?.scrollTop

export default function App() {
  const { view, id } = useRoute()
  const [clock, setClock] = useState(isDemo ? DEMO_TIMES[0] : {}) // 시안용 시계. 서버 모드에서는 비어 있다
  const [feed, setFeed] = useState(null) // { checked_at, now, fresh, past, major, sources }
  const [extra, setExtra] = useState(new Map()) // 목록에 없어 따로 가져온 소식. 없는 소식은 null, 불러오지 못했으면 false
  const [failed, setFailed] = useState(false)
  const [waiting, setWaiting] = useState(EMPTY) // 아직 화면에 넣지 않은 새 소식
  const [toastOpen, setToastOpen] = useState(false)
  const [read, setRead] = useState(() => new Set())
  const [menuOpen, setMenuOpen] = useState(false)
  const [shownAt, setShownAt] = useState({}) // 닫히는 동안에도 보여줄 소식 { view, id }
  const menuButton = useRef(null)
  const { talks, ask } = useTalks()
  const watch = useWatch(view === 'watch')

  // 소식 불러오기. clock을 새 객체로 바꾸면 다시 불러온다.
  useEffect(() => {
    let active = true
    getEvents(clock.now)
      .then((lists) => {
        if (!active) return
        setFeed({ ...lists, now: Date.parse(lists.checked_at), checkAfter: isDemo ? clock.newsAfter : MINUTE })
        setExtra(new Map())
        setWaiting(EMPTY)
        setToastOpen(false)
        setFailed(false)
      })
      .catch(() => active && setFailed(true))
    return () => {
      active = false
    }
  }, [clock])

  // 목록을 한 번도 받지 못했으면 1분마다 다시 시도한다.
  useEffect(() => {
    if (failed && !feed) return poll(() => setClock((c) => ({ ...c })), MINUTE)
  }, [failed, feed])

  // 접힌 메뉴에서 데스크톱으로 전환하면 다음 축소 때 메뉴가 다시 튀어나오지 않게 한다.
  useEffect(() => {
    const wide = window.matchMedia?.('(min-width: 1000px)')
    if (!wide) return
    const close = () => { if (wide.matches) setMenuOpen(false) }
    wide.addEventListener('change', close)
    return () => wide.removeEventListener('change', close)
  }, [])

  // 새 소식 확인. 서버에는 1분마다 묻고, 시안에서는 밤 시간대를 고르면 한 번만 묻는다.
  // 발표된 지 하루가 넘어 늦게 모은 소식은 알림이 없다. 읽는 중이 아니면 목록을 새로 받아 보여준다.
  useEffect(() => {
    if (!feed?.checkAfter) return
    let active = true
    let since = feed.checked_at
    let alerted = false
    const check = async () => {
      const reply = await getNewEvents(since).catch(() => null)
      if (!active) return
      setFailed(!reply)
      if (reply) since = reply.checked_at // 실패하면 그대로 두고 다음번에 이어서 묻는다
      if (reply?.events.length) {
        const ids = reply.events.map((e) => e.id)
        setWaiting((old) => [...old.filter((e) => !ids.includes(e.id)), ...reply.events])
        setToastOpen(true)
        alerted = true
      }
      if (isDemo) stop()
      else if (reply && !alerted && atRest()) setClock((c) => ({ ...c }))
    }
    const stop = poll(check, feed.checkAfter)
    return () => {
      active = false
      stop()
    }
  }, [feed])

  useEffect(() => {
    document.title = (waiting.length ? `(${waiting.length}) ` : '') + '경제 뉴스 관제실'
  }, [waiting])

  const { fresh, past, major } = feed ?? NO_FEED
  const events = [...fresh, ...past, ...major, ...[...extra.values()].filter(Boolean)]

  // 목록에 없는 소식을 열거나 채팅이 찾아내면 그 소식만 따로 가져온다. 관심 기업 소식은 BriefingDetail이 가져온다.
  const needed = [view !== 'watch' && id, ...(talks.chat ?? EMPTY).flatMap((m) => m.event_ids ?? EMPTY)]
  const missing = [...new Set(needed)].filter((x) => x && !extra.has(x) && !events.some((e) => e.id === x)).join(' ')
  useEffect(() => {
    if (!feed || !missing) return
    let active = true
    const ids = missing.split(' ')
    Promise.all(ids.map((x) => getEvent(x).catch(() => false))).then((found) => {
      if (active) setExtra((old) => new Map([...old, ...ids.map((x, i) => [x, found[i]])]))
    })
    return () => {
      active = false
    }
  }, [feed, missing])

  useEffect(() => {
    const onKey = (e) => {
      if (e.key !== 'Escape' || e.isComposing) return
      if (menuOpen) {
        setMenuOpen(false)
        menuButton.current.focus()
      } else if (id) go(view)
    }
    window.addEventListener('keydown', onKey)
    return () => window.removeEventListener('keydown', onKey)
  }, [menuOpen, id, view])

  // 소식을 열면 읽은 것으로 표시한다.
  if (id && (id !== shownAt.id || view !== shownAt.view)) setShownAt({ view, id })
  if (id && !read.has(id) && events.some((e) => e.id === id)) setRead(new Set(read).add(id))

  // 관심 기업 소식은 일반 뉴스를 받지 못했어도 열린다. 공시를 확인할 수 없을 때는 목록의 안내가 보이게 열지 않는다.
  const canOpen = view === 'watch' ? watch.result?.items && watch.result.analysis_status !== 'unavailable' : feed
  const isOpen = Boolean(canOpen && id)

  // 상세를 열면 상세로, 닫으면 열었던 카드로 포커스를 옮긴다. 메뉴를 눌러 닫았으면 메뉴에 그대로 둔다.
  useEffect(() => {
    if (!isOpen) return
    const card = document.querySelector('.list .cur button')
    document.querySelector('.detail')?.focus({ preventScroll: true })
    return () => {
      if (!document.activeElement.closest('.side')) card?.focus({ preventScroll: true })
    }
  }, [isOpen, view, id])

  const isUnread = (e) => e.place === 'new' && !read.has(e.id)

  const reload = () => {
    setFailed(false)
    setClock({ ...clock })
  }
  // 알림은 새 목록을 받은 뒤에 닫는다. 받지 못하면 알림을 남겨 다시 누를 수 있게 한다.
  const showNew = () => {
    if (isDemo) setClock({ key: clock.key, now: DEMO_AFTER_NEWS })
    else reload()
  }

  const openView = (next) => {
    if (next === 'home' && waiting.length) showNew()
    setMenuOpen(false)
    go(next)
  }
  // 기업을 고르면 관심 기업으로, 마지막 기업을 해제하면 전체 뉴스로 간다. 열려 있던 상세는 닫힌다.
  const pickCompany = (ticker) => {
    const picked = watch.toggle(ticker)
    if (!picked.includes(ticker) && view !== 'watch') return
    go(watch.companies.some((c) => picked.includes(c.ticker)) ? 'watch' : 'home')
  }
  const openEvent = (eventId) => {
    setMenuOpen(false)
    go(`${view}/${eventId}`)
  }

  // 오른쪽 칸에 보여줄 것
  const detail = () => {
    const frame = { backLabel: VIEW_NAMES[view], onClose: () => go(view) }
    const notice = (text, actions) => (
      <DetailPane {...frame}>
        <div className="in">
          <Notice actions={actions}>{text}</Notice>
        </div>
      </DetailPane>
    )
    const { id: shownId } = shownAt

    if (shownAt.view === 'watch') {
      if (!watch.result?.items) return null
      const inNews = { '전체 뉴스에서 열기': () => go(`home/${shownId}`) }
      const checked = watch.result.analysis_status === 'ready'
      const later = checked ? '' : ' 관련이 확인되면 나중에 나올 수도 있어요.'
      return (
        <BriefingDetail
          key={JSON.stringify([shownId, isOpen])}
          {...frame}
          card={watch.result.items.find((c) => c.event_id === shownId)}
          checked={checked}
          companies={watch.companies}
          inNews={inNews}
          missing={notice('고른 기업의 소식 목록에는 없는 소식이에요.' + later, inNews)}
          onReload={watch.retry}
        />
      )
    }

    if (!feed || !shownId) return null
    const event = events.find((e) => e.id === shownId) ?? extra.get(shownId)
    if (event) {
      return (
        <NewsDetail
          key={shownId}
          {...frame}
          event={event}
          now={feed.now}
          talk={talks[shownId] ?? EMPTY}
          onAsk={(q, old) => ask(shownId, { event_id: shownId }, q, old)}
        />
      )
    }
    if (event === undefined) return notice('소식을 불러오고 있어요…')
    return notice(event === null ? '없는 소식이에요. 주소를 확인해 주세요.' : '소식을 불러오지 못했어요.', {
      '다시 시도': () => setExtra(new Map([...extra].filter(([x]) => x !== shownId))),
    })
  }

  return (
    <div className={menuOpen ? 'app open' : 'app'}>
      <div className="mob">
        <button
          type="button"
          aria-label="메뉴 열기"
          aria-expanded={menuOpen}
          ref={menuButton}
          onClick={() => setMenuOpen(!menuOpen)}
        >
          <MenuIcon />
        </button>
        경제 뉴스 관제실
        {isDemo && <small>예시</small>}
      </div>
      <Sidebar
        view={view}
        hasNew={waiting.length > 0}
        watch={watch}
        onView={openView}
        onPick={pickCompany}
      >
        {isDemo && (
          <DemoTimes
            current={clock.key}
            onPick={(t) => {
              setClock({ ...t })
              setMenuOpen(false)
              go('home')
            }}
          />
        )}
      </Sidebar>
      <div className="shade" onClick={() => setMenuOpen(false)} />

      <main className={isOpen ? 'on' : undefined} inert={menuOpen}>
        {feed || view === 'watch' ? (
          <ListPane
            view={view}
            feed={feed ?? NO_FEED}
            failed={failed}
            events={events}
            watch={watch}
            selectedId={id}
            isUnread={isUnread}
            talk={talks.chat ?? EMPTY}
            onReload={reload}
            onView={openView}
            onPick={pickCompany}
            onOpen={openEvent}
            onAsk={(q, old) => ask('chat', {}, q, old)}
          />
        ) : (
          <div className="in">
            {failed ? (
              <Notice actions={{ '다시 시도': reload }}>소식을 불러오지 못했어요.</Notice>
            ) : (
              <Notice>소식을 불러오고 있어요…</Notice>
            )}
          </div>
        )}
        {detail()}
      </main>

      {toastOpen && (
        <Toast
          events={waiting}
          onShow={() => openView('home')}
          onLater={() => setToastOpen(false)}
        />
      )}
    </div>
  )
}
