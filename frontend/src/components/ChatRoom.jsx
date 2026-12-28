import { useEffect, useRef } from 'react'
import { isDemo } from '../api'
import { useData } from '../lib/data'
import { go } from '../lib/nav'
import { FAILED, nameOf, relationOf, withAnd } from '../lib/watchlist'
import { chatPath, hasSource } from '../lib/talk'
import { timeAgo } from '../lib/time'
import { AskBox, Talk } from './Chat'
import Mascot from './Mascot'
import Notice from './Notice'
import { Face, RowButton } from './Small'
import { Status } from './WatchPages'

const ANY = isDemo
  ? ['무연탄 관세 소식을 찾아줘', '연준이 금리 올린 소식을 찾아줘', '은행 관련 소식 있었어?']
  : ['엔비디아 소식을 찾아줘', '일자리와 관련된 소식을 찾아줘', '최근 농업 정책을 알려줘']
const ITEM = ['무슨 소식인지 짧게 알려줘']

// 서버는 기업만 지정한 질문을 받지 않는다. 공시가 연결된 사건을 사용자가 직접 고른다.
function CompanyRooms({ ticker, name, menu }) {
  const { firmNews, talks, watchLoaded } = useData()
  const choices = firmNews(ticker).filter(({ firm }) => firm.match)
  return (
    <div className="in">
      {menu}
      <div className="title"><Face name={name} /><h1 tabIndex={-1}>{name} 채팅</h1></div>
      <p className="sub">질문할 소식을 골라 주세요. 소식 원문과 기업 공시를 함께 확인해요.</p>
      <Status />
      {choices.length ? (
        <div className="box" style={{ marginTop: 20 }}>
          {choices.map(({ id, title, firm }) => {
            const path = chatPath(id, ticker)
            const n = talks[path]?.length
            return <RowButton key={id} data-f={`chat-${id}`} kind={relationOf(firm)} title={title} from={n ? `이어서 보기 · 질문 ${n}개` : '질문하기'} onClick={() => go(path, { from: name })} />
          })}
        </div>
      ) : watchLoaded && <p className="sub">공시 근거가 확인된 소식이 아직 없어요.</p>}
      <button type="button" className="line" data-f="tofirm" onClick={() => go(`watch/${ticker}`, { from: '채팅' })}>기업 정보 보기</button>
    </div>
  )
}

export default function ChatRoom({ route }) {
  const { companies, companiesReady, eventOf, links, now, ask, talkOf, watchLoaded, watchStatus, reload, openMenu } = useData()
  const { ticker, room: id } = route
  const room = chatPath(id, ticker)
  const talk = talkOf(id, ticker)
  const event = id ? eventOf(id) : undefined
  const name = ticker && nameOf(companies, ticker)

  // 기업 연결이 사라져도 질문 대상을 일반 뉴스로 바꾸지 않는다.
  const firm = ticker && links.get(id)?.firms.find((f) => f.ticker === ticker && f.match)
  const blocked = ticker && (FAILED[watchStatus] || !firm)
  const about = { ticker, event_id: id }
  const busy = Boolean(blocked) || talk.some((m) => m.waiting) || (Boolean(id) && !event)

  // 질문이 붙거나 답이 오면 마지막 질문을 위쪽에 둔다. 답이 길어도 첫 줄부터 읽을 수 있다.
  const body = useRef(null)
  const count = talk.length
  const newest = talk.at(-1)
  useEffect(() => {
    const question = body.current?.querySelector('.talk')?.lastElementChild
    if (question) body.current.scrollTop += question.getBoundingClientRect().top - body.current.getBoundingClientRect().top - 16
  }, [newest?.id, newest?.waiting])

  const menu = (
    <div className="acts narrow" style={{ margin: '0 0 18px' }}>
      <button type="button" data-f="rooms" onClick={openMenu}>채팅방 고르기</button>
    </div>
  )
  const missing = (id && event === null && !count) || (ticker && companiesReady && !companies.some((c) => c.ticker === ticker))
  if (missing) {
    return (
      <div className="in" ref={body}>
        {menu}
        <h1 tabIndex={-1}>채팅방을 찾을 수 없어요.</h1>
        <Notice actions={{ '모든 소식에서 찾기': () => go('chat') }}>주소를 확인해 주세요.</Notice>
      </div>
    )
  }

  if (ticker && !id) return <CompanyRooms ticker={ticker} name={name} menu={menu} />

  const examples = (id ? (firm ? [`이 발표가 ${withAnd(name)} 어떤 관련이 있어?`] : ITEM) : ANY).map((q) => (
    <button key={q} type="button" disabled={busy} data-f={`ex-${q}`} onClick={() => ask(about, q)}>{q}</button>
  ))
  const title = (firm && links.get(id).card.title_ko) || event?.title_ko || talk.at(-1)?.title
  const newsBox = title && (
    <div className="box" style={{ marginTop: 16 }}>
      <RowButton
        data-f="tonews"
        kind="소식 다시 보기"
        title={title}
        from={event && timeAgo(event.published_at, now)}
        onClick={() => go(ticker ? `watch/${ticker}/${id}` : `home/${id}`, { from: '채팅' })}
      />
    </div>
  )

  return (
    <>
      <div className="in" ref={body}>
        {menu}
        {id && (
          <>
            <h1 tabIndex={-1}>{ticker ? `${name} 공시 채팅` : '이 소식에 대한 채팅'}</h1>
            {newsBox}
            {blocked && (FAILED[watchStatus] || !watchLoaded ? <Status /> : (
              <Notice actions={{ '다른 소식 고르기': () => go(chatPath(null, ticker)) }}>이 소식과 기업의 관련을 확인할 수 없어 질문을 잠시 멈췄어요.</Notice>
            ))}
            {event === false && <Notice actions={{ '다시 시도': reload }}>소식을 불러오지 못했어요.</Notice>}
            {event === undefined && !newsBox && <Notice>소식을 불러오고 있어요…</Notice>}
          </>
        )}
        {!id && count > 0 && <h1 tabIndex={-1}>모든 소식에서 찾기</h1>}
        {!id && !count && (
          <div className="hello">
            <Mascot />
            <h1 tabIndex={-1}>무엇을 찾아드릴까요?</h1>
            <p className="sub">모아둔 모든 소식에서 찾아드려요. 한 기업만 묻고 싶으면 기업을 골라 주세요.</p>
            <div className="acts">{examples}</div>
          </div>
        )}
        {id && !blocked && !count && <div className="acts">{examples}</div>}
        <Talk talk={talk} canRetry={() => !busy} onRetry={(m) => ask(about, m.question, m)} onReload={reload} />
      </div>
      <AskBox
        room={room}
        placeholder={ticker ? `${name}에 대해 물어보세요` : id ? '이 소식에 대해 물어보세요' : '이런 소식이 있었던 것 같은데 찾아줘'}
        note={id && title && <span className="cut1" style={{ display: 'block' }}>{ticker && <b>{name} 공시 · </b>}{title}</span>}
        examples={firm && talk.some(hasSource) && !talk.some((m) => m.question === MORE) ? [MORE] : []}
        busy={busy}
        onAsk={(q) => ask(about, q)}
      />
    </>
  )
}

const MORE = '그럼 더 확인할 점은?'
