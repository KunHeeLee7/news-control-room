import { useCallback, useEffect, useMemo, useRef, useState } from 'react'
import { getEvent, getEvents, getNewEvents, isDemo } from './api'
import BriefingDetail from './components/BriefingDetail'
import ChatRoom from './components/ChatRoom'
import DemoTimes from './components/DemoTimes'
import { BackIcon, MenuIcon } from './components/Icons'
import Mascot from './components/Mascot'
import NewsDetail from './components/NewsDetail'
import NewsList from './components/NewsList'
import Notice from './components/Notice'
import Picker from './components/Picker'
import Sidebar from './components/Sidebar'
import Stage from './components/Stage'
import ThemeButton from './components/ThemeButton'
import Toast from './components/Toast'
import { CompanyPage, WatchHome } from './components/WatchPages'
import { Data, Mood } from './lib/data'
import { DEMO_AFTER_NEWS, DEMO_TIMES } from './lib/demo'
import { useTalks, useWatch } from './lib/hooks'
import { atRest, go, useNav } from './lib/nav'
import { isRecent, linkCompanies, loadRead, newsOf, readKey, saveRead, sorter } from './lib/news'
import { MINUTE, poll } from './lib/poll'
import { GROUP_NAMES, pageAt, parse, pastPath, pathOf, VIEW_NAMES } from './lib/route'
import { chatPath, companyKey, hideOld, questionTarget, scopeOf } from './lib/talk'
import { evidenceKey, FAILED, nameOf, relationOf } from './lib/watchlist'

const EMPTY = []
const NO_FEED = { fresh: EMPTY, past: EMPTY, major: EMPTY, sources: EMPTY }

export default function App() {
  const nav = useNav()
  const { route } = nav
  const { view, ticker, id, room } = route
  const [clock, setClock] = useState(isDemo ? DEMO_TIMES[0] : {}) // 시안용 시계. 서버 모드에서는 비어 있다
  const [feed, setFeed] = useState(null) // { checked_at, now, fresh, past, major, sources }
  const [extra, setExtra] = useState(() => new Map()) // 목록에 없어 따로 가져온 소식 { event, tag }. 없는 소식은 null, 불러오지 못했으면 false
  const [failed, setFailed] = useState(false)
  const [waiting, setWaiting] = useState(EMPTY) // 아직 화면에 넣지 않은 새 소식
  const [toastOpen, setToastOpen] = useState(false)
  const [read, setRead] = useState(loadRead)
  const [reading, setReading] = useState(() => new Set())
  const [opened, setOpened] = useState(() => new Set()) // '다른 기업 더 보기'를 펼친 소식
  const [menuOpen, setMenuOpen] = useState(false)
  const [pickerOpen, setPickerOpen] = useState(false)
  const [feeling, setFeeling] = useState(null) // 토리의 잠깐 표정 { mood, say }
  const [typing, setTyping] = useState(false)
  const menuButton = useRef(null)
  const side = useRef(null)
  const { talks, ask: send } = useTalks()
  const watch = useWatch()
  const { companies, picked } = watch

  // 소식 불러오기. clock을 새 객체로 바꾸면 다시 불러온다.
  useEffect(() => {
    let active = true
    getEvents(clock.now)
      .then((lists) => {
        if (!active) return
        setFeed({ ...lists, now: Date.parse(lists.checked_at), checkAfter: isDemo ? clock.newsAfter : MINUTE })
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

  // ───── 소식과 기업 ─────
  const checked = feed?.checked_at ?? watch.checkedAt
  const now = checked ? Date.parse(checked) : 0
  const listed = useMemo(() => {
    const { fresh, past, major } = feed ?? NO_FEED
    return new Map([...major, ...past, ...fresh].map((e) => [e.id, e]))
  }, [feed])
  const eventOf = useCallback((x) => listed.get(x) ?? extra.get(x)?.event, [listed, extra])
  const links = useMemo(
    () => linkCompanies(watch.items, [...listed.values(), ...[...extra].flatMap(([x, { event }]) => (event && !listed.has(x) ? [event] : EMPTY))], companies),
    [watch.items, listed, extra, companies],
  )
  const sort = useMemo(
    () => ({ ...sorter({ now, read, reading }), recent: (e) => isRecent(e, now) }),
    [now, read, reading],
  )
  const lists = useMemo(() => {
    const { fresh, past, major } = feed ?? NO_FEED
    return { home: sort.split([...fresh, ...past]), major: sort.split(major) }
  }, [feed, sort])
  const firmNews = (t) => newsOf(links, t, eventOf)

  // 목록에 없는 소식은 하나씩 가져온다: 열어 둔 소식, 채팅이 찾은 소식, 기업 화면에 새 소식으로 나올 수 있는 최근 소식.
  // 판이 바뀌거나 목록을 새로 받으면 다시 가져오고, 그동안에는 전에 받은 것을 보여준다.
  const path = view === 'chat' ? nav.path : null
  const needed = [id, room, ...(talks[path] ?? EMPTY).flatMap((m) => m.event_ids ?? EMPTY)]
  for (const { event_id, matches } of watch.items) {
    if (now - Date.parse(matches[0].evidence[0].published_on) < 3 * 24 * 60 * MINUTE) needed.push(event_id)
  }
  const missing = [...new Set(needed)]
    .filter((x) => x && !listed.has(x))
    .map((x) => [x, `${links.get(x)?.card?.revision ?? ''}@${links.get(x)?.card ? '' : checked}`])
    .filter(([x, tag]) => extra.get(x)?.tag !== tag)
  const missingKey = JSON.stringify(missing)
  const [retries, setRetries] = useState(0)
  const broken = needed.some((x) => x && !listed.has(x) && extra.get(x)?.event === false)
  useEffect(() => {
    if (broken) return poll(() => setRetries((n) => n + 1), MINUTE)
  }, [broken])
  const ready = Boolean(feed) || failed
  useEffect(() => {
    const wanted = JSON.parse(missingKey)
    if (!ready || !wanted.length) return
    let active = true
    Promise.all(wanted.map(([x]) => getEvent(x).catch(() => false))).then((found) => {
      if (!active) return
      setExtra((old) => new Map([
        ...old,
        // 다시 가져오지 못했으면 전에 받은 것을 그대로 두고, 다음에 목록을 받을 때 또 묻는다.
        ...wanted.map(([x, tag], i) => [x, { event: found[i] === false ? (old.get(x)?.event ?? false) : found[i], tag: found[i] === false ? `실패 ${checked}` : tag }]),
      ]))
    })
    return () => {
      active = false
    }
  }, [ready, missingKey, checked, retries])

  // ───── 읽음 ─────
  const current = id && eventOf(id)
  if (current && !read.has(readKey(current))) {
    setRead(new Set(read).add(readKey(current)))
    setReading(new Set(reading).add(readKey(current)))
  }
  if (!id && !room && reading.size) setReading(new Set())
  // 다른 탭에서 읽은 것도 합쳐 저장하고, 다른 탭이 저장하면 받아 온다.
  useEffect(() => {
    if (now) saveRead(new Set([...loadRead(), ...read]), now)
  }, [read, now])
  useEffect(() => {
    const onStorage = () => {
      const others = loadRead()
      setRead((mine) => ([...others].every((x) => mine.has(x)) ? mine : new Set([...mine, ...others])))
    }
    window.addEventListener('storage', onStorage)
    return () => window.removeEventListener('storage', onStorage)
  }, [])

  // ───── 이동 ─────
  const group = route.group ?? (id && current ? (sort.isNew(current) ? 'new' : 'past') : nav.lastGroup)
  const here = id ? '보던 소식' : view === 'watch' ? (ticker ? nameOf(companies, ticker) : VIEW_NAMES.watch) : route.group === 'past' ? '지난 소식' : VIEW_NAMES[view]
  const back = () => {
    if (nav.jump?.to === nav.path) return { label: nav.jump.label, path: nav.jump.from }
    if (view === 'chat' || (!id && !ticker)) return null
    if (view === 'watch') return id ? { label: nameOf(companies, ticker), path: `watch/${ticker}` } : { label: VIEW_NAMES.watch, path: 'watch' }
    const list = nav.lastList[view] ?? (group === 'past' ? pastPath(view, pageAt(lists[view].past, id)) : view)
    return { label: GROUP_NAMES[parse('#' + list).group], path: list }
  }
  const crumb = back()

  // 화면을 옮기면 열어 둔 메뉴와 고르기 창을 닫는다.
  const [shownPath, setShownPath] = useState(nav.path)
  if (shownPath !== nav.path) {
    setShownPath(nav.path)
    setMenuOpen(false)
    setPickerOpen(false)
  }

  const reloadNews = () => {
    setFailed(false)
    setClock({ ...clock })
  }
  const reload = () => {
    reloadNews()
    watch.retry()
  }
  // 알림은 새 목록을 받은 뒤에 닫는다. 받지 못하면 알림을 남겨 다시 누를 수 있게 한다.
  const showNew = () => {
    if (isDemo) setClock({ key: clock.key, now: DEMO_AFTER_NEWS })
    else reloadNews()
  }
  const openView = (next) => {
    const news = next === 'home' || next === 'major'
    if (news && waiting.length) showNew()
    setMenuOpen(false)
    go(news && group === 'past' ? `${next}/past` : next)
  }

  useEffect(() => {
    const wide = window.matchMedia?.('(min-width: 1000px)')
    if (!wide) return
    const close = () => { if (wide.matches) setMenuOpen(false) }
    wide.addEventListener('change', close)
    return () => wide.removeEventListener('change', close)
  }, [])

  const openMenu = () => {
    setMenuOpen(true)
    requestAnimationFrame(() => side.current?.querySelector('nav button')?.focus())
  }
  const closeMenu = () => {
    setMenuOpen(false)
    requestAnimationFrame(() => menuButton.current?.focus())
  }

  // 이미 열려 있는 것을 메뉴에서 다시 누르면 화면이 그대로라서 메뉴만 닫는다.
  const onItem = (e) => {
    if (menuOpen && e.target.closest('.pickrow, .item') && pathOf(parse(window.location.hash)) === nav.path) closeMenu()
  }

  const crumbPath = crumb?.path
  useEffect(() => {
    const onKey = (e) => {
      if (e.key !== 'Escape' || e.isComposing) return
      if (pickerOpen) {
        setPickerOpen(false)
        document.querySelector('.pbtn')?.focus()
      } else if (menuOpen) closeMenu()
      else if (e.target.closest?.('form')) e.target.blur() // 쓰던 질문을 잃지 않게 한 번은 입력칸에서만 나온다
      else if (crumbPath) go(crumbPath, { back: true })
    }
    window.addEventListener('keydown', onKey)
    return () => window.removeEventListener('keydown', onKey)
  }, [pickerOpen, menuOpen, crumbPath])

  // ───── 토리 ─────
  const feel = (mood, say = '') => setFeeling({ mood, say })
  useEffect(() => {
    if (!feeling) return
    const end = setTimeout(() => setFeeling(null), feeling.say ? 2600 : 2200)
    return () => clearTimeout(end)
  }, [feeling])
  const unread = lists.home.new.filter(sort.unread).length
  const greet = () => feel('hi', unread ? `안 읽은 새 소식이 ${unread}개 있어요` : '새 소식을 지켜보고 있어요')
  const talk = talks[path] ?? EMPTY
  const thinking = talk.some((m) => m.waiting)
  // 보고 있던 질문의 답이 오면 말하는 표정을 짓는다.
  const [was, setWas] = useState({ path, thinking })
  if (was.path !== path || was.thinking !== thinking) {
    setWas({ path, thinking })
    if (was.path === path && was.thinking && talk.at(-1)?.answer) setFeeling({ mood: 'talk', say: '' })
  }
  const resting = Boolean(feed) && !unread && !id && (view === 'home' || view === 'major')
  const mood = thinking ? 'think' : (feeling?.mood ?? (typing ? 'listen' : resting ? 'sleep' : 'idle'))

  const pick = (t, on) => {
    watch.pick(t, on)
    if (on) feel('happy', `${nameOf(companies, t)} 소식도 챙길게요`)
  }

  // ───── 질문 ─────
  const watchStatus = watch.failed ? 'companies' : watch.status
  const matchOf = (eventId, t) => !FAILED[watchStatus] && links.get(eventId)?.firms.find((f) => f.ticker === t)?.match
  // 답이 온 때의 기업 소식 목록. 방금 들어온 소식을 인용한 답을 다음 확인 전에 숨기지 않는다.
  const checkedAt = useRef(null)
  useEffect(() => { checkedAt.current = watch.checkedAt }, [watch.checkedAt])
  // 소식을 기업 기준으로 보면서 물으면 기업 공시까지 함께 묻는다.
  const ask = ({ event_id, ticker: t }, question, old) => {
    const event = event_id && eventOf(event_id)
    const card = links.get(event_id)?.card
    const match = event_id && t ? matchOf(event_id, t) : undefined
    const target = questionTarget(event_id, t, match)
    if (!target || (event_id && !t && !event)) return
    const to = chatPath(event_id, t)
    const about = {
      target,
      scope: scopeOf({ card, match, event }),
      title: event ? event.title_ko : card?.title_ko,
      seen: () => checkedAt.current,
      ...(match && { key: companyKey(card, t), expected: evidenceKey(match.evidence) }),
    }
    send(to, about, question, old, talkOf(event_id, t))
    go(to, { from: here })
  }
  // 저장된 답은 현재 소식과 기업 근거를 다시 확인한 뒤에만 표시한다.
  const talkOf = (eventId, t) => {
    const list = talks[chatPath(eventId, t)] ?? EMPTY
    // 기업 전체 대화에서는 인용한 소식이 그 기업과 더는 연결되지 않는 답만 숨긴다.
    if (!eventId) return t && watch.loaded && !FAILED[watchStatus] ? hideOld(list, (m) => m.seenAt !== watch.checkedAt && m.event_ids?.some((x) => !matchOf(x, t))) : list
    const card = links.get(eventId)?.card
    const event = eventOf(eventId)
    const match = t && matchOf(eventId, t)
    const scope = (t ? match : event) ? scopeOf({ card, match, event }) : null
    return hideOld(list.filter((m) => m.ticker === t), (m) => m.scope !== scope)
  }

  const data = {
    now, feed, failed, lists, sort, eventOf, links, firmNews,
    companies, companiesReady: watch.ready, companiesFailed: watch.failed, picked, pick,
    watchLoaded: watch.loaded, watchStatus, retryWatch: watch.retry,
    talks, talkOf, ask, here, reload,
    opened,
    toggleOpened: (x) => setOpened((old) => { const next = new Set(old); if (!next.delete(x)) next.add(x); return next }),
    openMenu, openPicker: () => {
      setPickerOpen(true)
      requestAnimationFrame(() => document.querySelector('.pop input')?.focus())
    },
  }

  // 주소에 맞는 화면. 떠나는 화면도 그 주소로 다시 그린다.
  const screen = (r) => {
    if (r.view === 'chat') return <ChatRoom route={r} />
    if (!r.id) {
      if (r.view !== 'watch') return <NewsList route={r} />
      return r.ticker ? <CompanyPage ticker={r.ticker} /> : <WatchHome />
    }
    const event = eventOf(r.id)
    const notice = (title, text, actions) => (
      <div className="in">
        <h1 tabIndex={-1}>{title}</h1>
        <Notice actions={actions}>{text}</Notice>
      </div>
    )
    const failure = event === false
      ? notice('소식을 불러오지 못했어요.', '잠시 후 다시 시도해 주세요.', { '다시 시도': reload })
      : event === null ? notice('없는 소식이에요.', '주소를 확인해 주세요.')
      : notice('소식 자세히 보기', '소식을 불러오고 있어요…')
    if (r.view !== 'watch') return event ? <NewsDetail event={event} /> : failure

    const link = links.get(r.id)
    const firm = link?.firms.find((f) => f.ticker === r.ticker)
    const name = nameOf(companies, r.ticker)
    const missing = !event ? failure
      : firm ? <NewsDetail event={event} ticker={r.ticker} label={`${name} · ${relationOf(firm)}`} />
      : FAILED[watchStatus] ? notice(event.title_ko, FAILED[watchStatus], { '다시 시도': watch.retry, '전체 소식에서 열기': () => go(`home/${r.id}`) })
      : watch.loaded ? notice(event.title_ko, `${name}의 소식 목록에는 없는 소식이에요. 관련이 확인되면 나중에 나올 수도 있어요.`, { '전체 소식에서 열기': () => go(`home/${r.id}`) })
      : notice(event.title_ko, '관련 기업을 확인하고 있어요…')
    return <BriefingDetail card={link?.card} firm={firm} missing={missing} />
  }

  const inForm = (e) => Boolean(e?.closest?.('form'))
  return (
    <Data value={data}>
      <Mood value={mood}>
        <div className={menuOpen ? 'app open' : 'app'} onFocus={(e) => setTyping(inForm(e.target))} onBlur={(e) => setTyping(inForm(e.relatedTarget))}>
          <div ref={side} style={{ display: 'contents' }} onClick={onItem}>
            <Sidebar nav={nav} group={group} hasWaiting={waiting.length > 0} onView={openView} example={isDemo}>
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
          </div>
          <div className="shade" onClick={closeMenu} />

          <div className="body" inert={menuOpen}>
            <header className="top">
              <button type="button" className="menu" aria-label="메뉴 열기" aria-expanded={menuOpen} ref={menuButton} onClick={openMenu}>
                <MenuIcon />
              </button>
              {crumb && (
                <button type="button" className="back" data-f="back" onClick={() => go(crumb.path, { back: true })}>
                  <BackIcon />
                  {crumb.label}
                </button>
              )}
              <Picker view={view} open={pickerOpen} onOpen={setPickerOpen} />
              <button type="button" className="me" aria-label="관제실 캐릭터 토리" onClick={greet}>
                <Mascot />
                <span className={feeling?.say ? 'say on' : 'say'} role="status">{feeling?.say}</span>
              </button>
            </header>
            <Stage nav={nav} render={screen} />
            <ThemeButton />
          </div>

          {toastOpen && (
            <Toast
              events={waiting}
              onShow={() => {
                showNew()
                go('home')
              }}
              onLater={() => setToastOpen(false)}
            />
          )}
        </div>
      </Mood>
    </Data>
  )
}
