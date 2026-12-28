import { useData } from '../lib/data'
import { isBig } from '../lib/figure'
import { go } from '../lib/nav'
import { timeAgo } from '../lib/time'
import { dotDate, nameOf, relationOf } from '../lib/watchlist'
import { Dot, Tag } from './Small'

// 박스 어디를 눌러도 열린다. 돌아왔을 때 제목으로 포커스가 가도록 제목을 먼저 짚는다.
const open = (path) => (e) => {
  if (e.target.closest('button:not(h3 button)')) return
  e.currentTarget.querySelector('h3 button').focus({ preventScroll: true })
  go(path)
}

// 카드 아래의 기업 줄. 관심 기업만 바로 보이고 나머지는 눌러야 나온다.
function Firms({ id }) {
  const { links, picked, companies, opened, toggleOpened, here } = useData()
  const firms = links.get(id)?.firms ?? []
  if (!firms.length) return null
  const mine = firms.filter((f) => picked.includes(f.ticker))
  const rest = firms.filter((f) => !picked.includes(f.ticker))
  const isOpen = opened.has(id)
  return (
    <div className="co">
      <span>관련 기업</span>
      {[...mine, ...(isOpen ? rest : [])].map((f) => (
        <button key={f.ticker} type="button" data-f={`chip-${id}-${f.ticker}`} onClick={() => go(`watch/${f.ticker}/${id}`, { from: here })}>
          {nameOf(companies, f.ticker)}
          <small>{relationOf(f)}</small>
        </button>
      ))}
      {rest.length > 0 && (
        <button type="button" className="more" data-f={`more-${id}`} aria-expanded={isOpen} onClick={() => toggleOpened(id)}>
          {isOpen ? '접기' : `다른 기업 ${rest.length}곳`}
        </button>
      )}
    </div>
  )
}

// 전체 소식과 주요 소식의 카드
export function NewsCard({ event, view, first }) {
  const { now, sort } = useData()
  const big = isBig(event.key_value)
  const source = event.updates[0]?.source ?? event.related[0]?.publisher
  return (
    <article className={first ? 'news first' : 'news'} onClick={open(`${view}/${event.id}`)}>
      <div className={big ? 'hd num' : 'hd'}>
        {big && <div className="n">{event.key_value}<small>{event.key_label}</small></div>}
        <div>
          <Tag event={event} />
          <h3><button type="button" data-f={`open-${event.id}`}>{event.title_ko}</button></h3>
          <p className="two">{event.summary_ko}</p>
          <div className="ft">
            {sort.unread(event) && <Dot />}
            {[timeAgo(event.published_at, now), source, event.status === '후속' && '이어진 소식'].filter(Boolean).join(' · ')}
          </div>
        </div>
      </div>
      <Firms id={event.id} />
    </article>
  )
}

// 기업 화면의 카드. 소식 요약 대신 그 기업과의 관련을 보여준다. 다른 회사의 숫자로 읽힐 수 있어 큰 숫자는 넣지 않는다.
export function FirmCard({ item }) {
  const { now, sort } = useData()
  const { id, event, firm, title } = item
  return (
    <article className="news" onClick={open(`watch/${firm.ticker}/${id}`)}>
      <Tag label={relationOf(firm)} />
      <h3><button type="button" data-f={`open-${id}`}>{title}</button></h3>
      <p className="two">{firm.match?.reason_ko ?? event?.summary_ko}</p>
      <div className="ft">
        {event && sort.unread(event) && <Dot />}
        {event ? timeAgo(event.published_at, now) : dotDate(firm.match.evidence[0].published_on)}
      </div>
    </article>
  )
}
