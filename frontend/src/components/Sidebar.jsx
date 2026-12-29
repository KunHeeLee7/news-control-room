import { useEffect, useRef } from 'react'
import { useData } from '../lib/data'
import { go } from '../lib/nav'
import { GROUP_NAMES, pageAt, pageOf, VIEW_NAMES } from '../lib/route'
import { nameOf } from '../lib/watchlist'
import { BubbleIcon, BuildingIcon, FindIcon, FlagIcon, PaperIcon } from './Icons'
import Notice from './Notice'
import { Dot, Face } from './Small'

const ICONS = { watch: BuildingIcon, home: PaperIcon, major: FlagIcon, chat: BubbleIcon }

// 소식을 열었을 때만 나오는 제목 목록. 메인에 있던 목록이 여기로 옮겨 와서 다음 소식을 바로 고를 수 있다.
function Titles({ items, current, to }) {
  const { sort } = useData()
  const box = useRef(null)
  useEffect(() => {
    box.current.querySelector('[aria-current]')?.scrollIntoView({ block: 'nearest' })
  }, [current])
  return (
    <div className="titles" ref={box}>
      {items.map(({ id, title, event }) => (
        <button key={id} type="button" className="item" data-f={`item-${id}`} aria-current={id === current ? 'page' : undefined} onClick={() => go(`${to}/${id}`)}>
          {event && sort.unread(event) && <Dot />}
          <span title={title}>{title}</span>
        </button>
      ))}
    </div>
  )
}

const Pick = ({ to, f, on, children, note }) => (
  <button type="button" className="pickrow" data-f={f} aria-current={on || undefined} onClick={() => go(to)}>
    {children}
    <small>{note}</small>
  </button>
)
const Empty = ({ children }) => <p className="sm" style={{ padding: '4px 10px' }}>{children}</p>
// 기업 목록을 받지 못했으면 고른 기업이 없다고 말하지 않는다.
function NoFirms({ children }) {
  const { companiesReady, companiesFailed, retryWatch } = useData()
  if (companiesFailed) return <Notice actions={{ '다시 시도': retryWatch }}>기업 목록을 불러오지 못했어요.</Notice>
  return <Empty>{companiesReady ? children : '기업 목록을 불러오고 있어요…'}</Empty>
}
const asked = (talk) => (talk?.length ? `질문 ${talk.length}` : '')

function Groups({ view, id, group }) {
  const { lists, sort } = useData()
  return Object.entries(GROUP_NAMES).map(([g, name]) => {
    const list = lists[view][g]
    const shown = g === 'past' ? pageOf(list, pageAt(list, id)).items : list // 지난 소식은 열어 둔 소식이 있는 쪽만
    return (
      <div key={g}>
        <Pick to={g === 'past' ? `${view}/past` : view} f={`group-${g}`} on={g === group} note={list.length}>
          {name}
          {list.some(sort.unread) && <Dot />}
        </Pick>
        {id && g === group && <Titles items={shown.map((e) => ({ id: e.id, title: e.title_ko, event: e }))} current={id} to={view} />}
      </div>
    )
  })
}

function Firms({ ticker, id }) {
  const { companies, picked, firmNews, sort } = useData()
  const shown = ticker && !picked.includes(ticker) && companies.some((c) => c.ticker === ticker) ? [...picked, ticker] : picked
  if (!shown.length) return <NoFirms>아직 고른 기업이 없어요.</NoFirms>
  return shown.map((t) => {
    const list = firmNews(t)
    const fresh = list.filter((x) => x.event && sort.isNew(x.event)).length
    const name = nameOf(companies, t)
    return (
      <div key={t}>
        <Pick to={`watch/${t}`} f={`firm-${t}`} on={t === ticker} note={!picked.includes(t) ? '관심 기업 아님' : fresh ? `새 소식 ${fresh}` : ''}>
          <Face name={name} />
          <span className="cut1">{name}</span>
          {list.some((x) => x.event && sort.unread(x.event)) && <Dot />}
        </Pick>
        {id && t === ticker && <Titles items={list} current={id} to={`watch/${t}`} />}
      </div>
    )
  })
}

function Rooms({ ticker, room }) {
  const { companies, picked, talks, eventOf } = useData()
  // 관심 기업에서 뺐더라도 나눈 대화가 있으면 채팅방은 남는다.
  const counts = new Map()
  for (const [path, list] of Object.entries(talks)) {
    const [, t, id] = path.split('/')
    if (id || /^[A-Z]/.test(t ?? '')) counts.set(t, (counts.get(t) ?? 0) + list.length)
  }
  const firms = companies.map((c) => c.ticker).filter((t) => picked.includes(t) || t === ticker || counts.has(t))
  const isFirm = (key) => /^[A-Z]/.test(key)
  const news = Object.keys(talks).filter((key) => key.startsWith('chat/')).map((key) => key.slice(5)).filter((key) => !isFirm(key) && talks[`chat/${key}`].length)
  if (!ticker && room && !news.includes(room) && eventOf(room)) news.push(room)
  return (
    <>
      <h2>전체 채팅</h2>
      <Pick to="chat" f="room-all" on={!ticker && !room} note={asked(talks.chat)}><FindIcon />모든 소식에서 찾기</Pick>
      <h2>기업별 채팅</h2>
      {firms.length ? firms.map((t) => (
        <Pick key={t} to={`chat/${t}`} f={`room-${t}`} on={t === ticker} note={counts.has(t) ? `질문 ${counts.get(t)}` : (picked.includes(t) ? '' : '관심 기업 아님')}>
          <Face name={nameOf(companies, t)} />
          <span className="cut1">{nameOf(companies, t)}</span>
        </Pick>
      )) : <NoFirms>관심 기업을 고르면 채팅방이 생겨요.</NoFirms>}
      <h2>소식별 채팅</h2>
      {news.length ? news.reverse().map((id) => {
        const talk = talks[`chat/${id}`]
        const title = eventOf(id)?.title_ko ?? talk?.at(-1).title ?? '제목을 확인할 수 없는 소식'
        return (
          <Pick key={id} to={`chat/${id}`} f={`room-${id}`} on={!ticker && id === room} note={asked(talk)}>
            <span className="two" title={title}>{title}</span>
          </Pick>
        )
      }) : <Empty>소식을 읽다가 질문하면 여기에 모여요.</Empty>}
    </>
  )
}

export default function Sidebar({ nav, group, hasWaiting, onView, example, children }) {
  const { route } = nav
  const { view, ticker, id, room } = route
  return (
    <aside className="side">
      <div className="brand">
        경제 뉴스 관제실
        {example && <span className="tag">예시</span>}
      </div>
      <nav aria-label="메뉴">
        {Object.entries(VIEW_NAMES).map(([key, name]) => {
          const Icon = ICONS[key]
          return (
            <button key={key} type="button" data-f={`nav-${key}`} aria-current={key === view ? 'page' : undefined} onClick={() => onView(key)}>
              <Icon />
              {name}
              {key === 'home' && hasWaiting && <Dot />}
            </button>
          )
        })}
      </nav>
      <div className="items">
        {(view === 'home' || view === 'major') && (
          <>
            <h2>{VIEW_NAMES[view]}</h2>
            <Groups view={view} id={id} group={group} />
            <h2>관심 기업 바로가기</h2>
            <Firms />
          </>
        )}
        {view === 'watch' && <><h2>내 관심 기업</h2><Firms ticker={ticker} id={id} /></>}
        {view === 'chat' && <Rooms ticker={ticker} room={room} />}
      </div>
      {children}
    </aside>
  )
}
