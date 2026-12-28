import { useEffect, useRef } from 'react'
import { isDemo } from '../api'
import { useData } from '../lib/data'
import { go } from '../lib/nav'
import { FAILED, nameOf, relationOf, withAnd } from '../lib/watchlist'
import { chatPath, nextQuestions } from '../lib/talk'
import { timeAgo } from '../lib/time'
import { AskBox, Talk } from './Chat'
import Mascot from './Mascot'
import Notice from './Notice'
import { Face, RowButton } from './Small'
import { Status } from './WatchPages'

const ANY = isDemo
  ? ['무연탄 관세 소식을 찾아줘', '연준이 금리 올린 소식을 찾아줘', '은행 관련 소식 있었어?']
  : ['엔비디아 소식을 찾아줘', '일자리와 관련된 소식을 찾아줘', '최근 농업 정책을 알려줘']
const FIRM = isDemo ? ['요즘 어떤 일이 있었어?'] : ['요즘 어떤 일이 있었어?', '무슨 사업으로 돈을 벌어?', '공시에 적힌 가장 큰 위험은 뭐야?']
const ITEM = ['무슨 소식인지 짧게 알려줘']

// 기업 채팅의 첫 화면. 바로 묻거나, 소식 하나를 골라 그 소식만 물을 수 있다.
function CompanyHello({ ticker, name, examples }) {
  const { firmNews, talks } = useData()
  const choices = firmNews(ticker).filter(({ firm }) => firm.match)
  return (
    <>
      <p className="sub">모아둔 {name} 소식과 공시에서 답을 찾아요.</p>
      <div className="acts">{examples}</div>
      <Status />
      {choices.length > 0 && (
        <>
        <h2>소식 하나만 자세히 묻기</h2>
        <div className="box">
          {choices.map(({ id, title, firm }) => {
            const path = chatPath(id, ticker)
            const n = talks[path]?.length
            return <RowButton key={id} data-f={`chat-${id}`} kind={relationOf(firm)} title={title} from={n ? `이어서 보기 · 질문 ${n}개` : '질문하기'} onClick={() => go(path, { from: name })} />
          })}
        </div>
        </>
      )}
    </>
  )
}

// 기업 전체 대화를 시작한 뒤에도, 소식 하나로 나눴던 대화로 돌아갈 수 있게 한다.
function SavedRooms({ ticker, name }) {
  const { talks, eventOf } = useData()
  const rooms = Object.entries(talks).filter(([path, list]) => path.startsWith(`chat/${ticker}/`) && list.length)
  if (!rooms.length) return null
  return (
    <div className="box" style={{ marginTop: 16 }}>
      {rooms.map(([path, list]) => (
        <RowButton
          key={path}
          data-f={`saved-${path}`}
          kind="소식 하나로 나눈 대화"
          title={eventOf(path.split('/')[2])?.title_ko ?? list.at(-1).title ?? '제목을 확인할 수 없는 소식'}
          from={`이어서 보기 · 질문 ${list.length}개`}
          onClick={() => go(path, { from: name })}
        />
      ))}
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
  const blocked = ticker && id && (FAILED[watchStatus] || !firm)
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

  // 답을 쓰는 동안에는 늘어나는 줄을 따라 내려간다. 질문이 맨 위에 닿거나, 위로 올려 읽고 있으면 멈춘다.
  useEffect(() => {
    const el = body.current
    const question = el?.querySelector('.talk')?.lastElementChild
    if (!newest?.draft || !question || el.scrollHeight - el.scrollTop - el.clientHeight > 120) return
    const left = question.getBoundingClientRect().top - el.getBoundingClientRect().top - 16
    if (left > 0) el.scrollTop += left
  }, [newest?.draft])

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

  const whole = Boolean(ticker) && !id // 기업 전체에 대한 대화
  const examples = (id ? (firm ? [`이 발표가 ${withAnd(name)} 어떤 관련이 있어?`] : ITEM) : whole ? FIRM : ANY).map((q) => (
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
        {whole && (
          <>
            <div className="title"><Face name={name} /><h1 tabIndex={-1}>{name} 채팅</h1></div>
            {count > 0
              ? (
                <>
                  <button type="button" className="line" data-f="tofirm" onClick={() => go(`watch/${ticker}`, { from: '채팅' })}>기업 정보와 소식 보기</button>
                  <SavedRooms ticker={ticker} name={name} />
                </>
              )
              : <CompanyHello ticker={ticker} name={name} examples={examples} />}
          </>
        )}
        {!id && !whole && count > 0 && <h1 tabIndex={-1}>모든 소식에서 찾기</h1>}
        {!id && !whole && !count && (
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
        examples={firm || whole ? nextQuestions(talk, name, isDemo, whole) : []}
        busy={busy}
        onAsk={(q) => ask(about, q)}
      />
    </>
  )
}
