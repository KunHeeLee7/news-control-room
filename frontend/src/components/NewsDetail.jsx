import { useData } from '../lib/data'
import { isBig } from '../lib/figure'
import { go } from '../lib/nav'
import { timeAgo } from '../lib/time'
import { FAILED, nameOf, relationOf } from '../lib/watchlist'
import { AskHere } from './Chat'
import { LinkRow } from './ExternalLink'
import Notice from './Notice'
import { RowButton, Tag } from './Small'

export const Row = ({ label, value }) => (
  <div className="kv">
    <span>{label}</span>
    <span>{value}</span>
  </div>
)
const buzzText = (v) => (v >= 0.7 ? '높음' : v >= 0.4 ? '보통' : '낮음')
const reliabilityText = (v) => (v >= 1 ? '높음 (공식 발표)' : v >= 0.8 ? '높음' : v >= 0.5 ? '보통' : '낮음')

// 비교, 왜 중요해요, 좋은 점, 걱정되는 점. 큰 제목 아래에 넣을 때는 H로 작은 제목을 준다.
export const EventText = ({ event, H = 'h2' }) => (
  <>
    {event.compare.length > 0 && (
      <>
        <H>{event.compare_title}</H>
        <div>{event.compare.map((c) => <Row key={c.label} {...c} />)}</div>
      </>
    )}
    <H>왜 중요해요?</H>
    <p>{event.why_ko}</p>
    <H>좋은 점</H>
    <p>{event.good_ko}</p>
    <H>걱정되는 점</H>
    <p>{event.worry_ko}</p>
  </>
)

// 관련 기업. 관심 기업을 먼저 보여주고, 누르면 그 기업 기준 설명으로 간다. except는 지금 보고 있는 기업이다.
export function RelatedFirms({ id, except, title }) {
  const { links, picked, companies, companiesReady, opened, toggleOpened, here, watchLoaded, watchStatus, retryWatch } = useData()
  const firms = (links.get(id)?.firms ?? []).filter((f) => f.ticker !== except)
  if (!firms.length) {
    if (except) return null
    const failure = FAILED[watchStatus]
    return (
      <>
        <h2>{title}</h2>
        {failure ? <Notice actions={{ '다시 시도': retryWatch }}>{failure}</Notice>
          : <p>{watchLoaded || (companiesReady && !companies.length) ? '아직 확인된 관련 기업이 없어요.' : '관련 기업을 확인하고 있어요…'}</p>}
      </>
    )
  }
  const mine = firms.filter((f) => picked.includes(f.ticker))
  const rest = firms.filter((f) => !picked.includes(f.ticker))
  const isOpen = opened.has(id)
  return (
    <>
      <h2>{title}</h2>
      <div className="box">
        {[...mine, ...(isOpen ? rest : [])].map((f) => (
          <RowButton
            key={f.ticker}
            data-f={`row-${f.ticker}`}
            kind={relationOf(f)}
            title={nameOf(companies, f.ticker)}
            from={f.match?.reason_ko ?? '이 회사가 직접 낸 발표예요.'}
            onClick={() => go(`watch/${f.ticker}/${id}`, except ? {} : { from: here })}
          />
        ))}
        {rest.length > 0 && (
          <button type="button" className="more" data-f="more-d" aria-expanded={isOpen} onClick={() => toggleOpened(id)}>
            {isOpen ? '접기' : `다른 기업 ${rest.length}곳 더 보기`}
          </button>
        )}
      </div>
    </>
  )
}

// 관련 뉴스와 공식 발표 원문
export const Sources = ({ event }) => (
  <>
    {event.related.length > 0 && (
      <>
        <h2>관련 뉴스</h2>
        <div className="box">
          {event.related.map((r) => <LinkRow key={r.url} href={r.url} title={r.title_ko} from={r.publisher} />)}
        </div>
      </>
    )}
    {event.updates.length > 0 && (
      <>
        <h2>공식 발표 원문</h2>
        <div className="box">
          {event.updates.map((u) => <LinkRow key={u.url} href={u.url} title={u.source} from={u.label} />)}
        </div>
      </>
    )}
  </>
)

// 소식 자세히 보기. ticker와 label은 기업 화면에서 열었을 때만 준다.
export default function NewsDetail({ event, ticker, label }) {
  const { now } = useData()
  const ago = timeAgo(event.published_at, now)
  const big = isBig(event.key_value)
  return (
    <>
      <div className="in">
        <Tag event={event} label={label} />
        <p className="sm">{big && `${event.key_label} · `}{ago}</p>
        {big && <div className="big">{event.key_value}</div>}
        <h1 tabIndex={-1}>{event.title_ko}</h1>
        <p>{event.summary_ko}</p>
        {!big && <Row label={event.key_label} value={event.key_value} />}
        <RelatedFirms id={event.id} except={ticker} title={ticker ? '이 소식과 관련된 다른 기업' : '관련 기업'} />
        <EventText event={event} />
        <Sources event={event} />
        <details>
          <summary>이 소식을 고른 이유</summary>
          <p className="sub">
            {event.major ? '시장 전체에 영향을 줄 수 있고 믿을 만해서 주요 소식이에요.' : '참고할 만하지만, 주요 소식 기준에는 들지 않아요.'}
          </p>
          <Row label="중요도" value={`${event.importance}점 / 5점`} />
          <Row label="신뢰도" value={reliabilityText(event.reliability)} />
          <Row label="화제성" value={buzzText(event.buzz)} />
          <Row label="신규성" value={`${ago} ${event.status === '후속' ? '새 내용 추가' : '처음 나옴'}`} />
        </details>
      </div>
      <AskHere
        room={`chat/${event.id}`}
        about={{ event_id: event.id }}
        what="이 소식의 채팅"
        placeholder="이 소식에 대해 물어보세요"
        examples={event.example_question ? [event.example_question] : []}
      />
    </>
  )
}
