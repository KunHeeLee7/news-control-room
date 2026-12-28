import { useEffect, useRef } from 'react'
import { isDemo } from '../api'
import { useData } from '../lib/data'
import { go } from '../lib/nav'
import { nameOf } from '../lib/watchlist'
import { hasSource } from '../lib/talk'
import { timeAgo } from '../lib/time'
import { AskBox, Talk } from './Chat'
import Mascot from './Mascot'
import Notice from './Notice'
import { Face, RowButton } from './Small'

const ANY = isDemo
  ? ['무연탄 관세 소식을 찾아줘', '연준이 금리 올린 소식을 찾아줘', '은행 관련 소식 있었어?']
  : ['엔비디아 소식을 찾아줘', '일자리와 관련된 소식을 찾아줘', '최근 농업 정책을 알려줘']
const FIRM = ['요즘 어떤 일이 있었어?', '최근에 발표한 내용을 알려줘']
const ITEM = ['무슨 소식인지 짧게 알려줘']

// 채팅방. 전체 하나, 기업마다 하나, 물어본 소식마다 하나다. 소식이나 기업 화면에서 물어본 것도 여기에 쌓인다.
export default function ChatRoom({ route }) {
  const { companies, companiesReady, eventOf, links, now, ask, talkOf, watchLoaded, reload, openMenu } = useData()
  const { ticker, room: id } = route
  const room = id ? `chat/${id}` : ticker ? `chat/${ticker}` : 'chat'
  const talk = talkOf(room)
  const event = id ? eventOf(id) : undefined
  const name = ticker && nameOf(companies, ticker)

  // 소식의 채팅방에서는 마지막에 물은 기업의 공시를 이어서 함께 본다. 관련이 더는 확인되지 않으면 소식에만 묻는다.
  const last = id && talk.at(-1)?.ticker
  const firm = last && links.get(id)?.firms.some((f) => f.ticker === last && f.match) ? last : undefined
  const checking = Boolean(last) && !firm && !watchLoaded
  const about = { ticker: id ? firm : ticker, event_id: id }
  const busy = talk.some((m) => m.waiting) || checking || (Boolean(id) && !event)
  // 기업 공시까지 물었던 질문은 그 기업과의 관련이 확인될 때만 다시 묻는다.
  const canRetry = (m) => !busy && (!id || !m.ticker || links.get(id)?.firms.some((f) => f.ticker === m.ticker && f.match))

  // 질문이 붙거나 답이 오면 마지막 질문을 위쪽에 둔다. 답이 길어도 첫 줄부터 읽을 수 있다.
  const body = useRef(null)
  const count = talk.length
  const newest = talk.at(-1)
  useEffect(() => {
    const question = body.current.querySelector('.talk')?.lastElementChild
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

  const examples = (id ? (firm ? ['이 회사와 어떤 관련이 있어?'] : ITEM) : ticker ? FIRM : ANY).map((q) => (
    <button key={q} type="button" disabled={busy} data-f={`ex-${q}`} onClick={() => ask(about, q)}>{q}</button>
  ))
  const title = event?.title_ko ?? talk.at(-1)?.title
  const newsBox = title && (
    <div className="box" style={{ marginTop: 16 }}>
      <RowButton
        data-f="tonews"
        kind="소식 다시 보기"
        title={title}
        from={event && timeAgo(event.published_at, now)}
        onClick={() => go(firm ? `watch/${firm}/${id}` : `home/${id}`, { from: '채팅' })}
      />
    </div>
  )

  return (
    <>
      <div className="in" ref={body}>
        {menu}
        {id && (
          <>
            <h1 tabIndex={-1}>이 소식에 대한 채팅</h1>
            {newsBox}
            {event === false && <Notice actions={{ '다시 시도': reload }}>소식을 불러오지 못했어요.</Notice>}
            {event === undefined && !newsBox && <Notice>소식을 불러오고 있어요…</Notice>}
          </>
        )}
        {!id && count > 0 && (
          <div className="title">
            {ticker && <Face name={name} />}
            <h1 tabIndex={-1}>{ticker ? `${name} 채팅` : '모든 소식에서 찾기'}</h1>
            {ticker && (
              <button type="button" className="line" style={{ margin: 0 }} data-f="tofirm" onClick={() => go(`watch/${ticker}`, { from: '채팅' })}>
                기업 정보 보기
              </button>
            )}
          </div>
        )}
        {!id && !count && (
          <div className="hello">
            <Mascot />
            {ticker ? (
              <div className="who"><Face name={name} /><h1 tabIndex={-1}>{name}에 대해 물어보세요</h1></div>
            ) : (
              <h1 tabIndex={-1}>무엇을 찾아드릴까요?</h1>
            )}
            <p className="sub">
              {ticker ? `${name}의 발표와 관련 소식 안에서 찾아 답해요.` : '모아둔 모든 소식에서 찾아드려요. 한 기업만 묻고 싶으면 기업을 골라 주세요.'}
            </p>
            <div className="acts">{examples}</div>
          </div>
        )}
        {id && !count && <div className="acts">{examples}</div>}
        <Talk talk={talk} canRetry={canRetry} onRetry={(m) => ask({ ...about, ticker: id ? m.ticker : ticker }, m.question, m)} onReload={reload} />
      </div>
      <AskBox
        room={room}
        placeholder={ticker ? `${name}에 대해 물어보세요` : id ? '이 소식에 대해 물어보세요' : '이런 소식이 있었던 것 같은데 찾아줘'}
        note={id && title && <span className="cut1" style={{ display: 'block' }}>{firm && <b>{nameOf(companies, firm)} 공시도 함께 확인 · </b>}{title}</span>}
        examples={firm && talk.some(hasSource) && !talk.some((m) => m.question === MORE) ? [MORE] : []}
        busy={busy}
        onAsk={(q) => ask(about, q)}
      />
    </>
  )
}

const MORE = '그럼 더 확인할 점은?'
