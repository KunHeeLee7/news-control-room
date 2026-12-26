import { useEffect, useRef } from 'react'
import { useScrollToNewTalk } from '../lib/hooks'
import { clockText, greeting } from '../lib/time'
import { AskBox, Talk } from './Chat'
import NewsCard from './NewsCard'
import Notice from './Notice'
import Watchlist from './Watchlist'
import WatchPane from './WatchPane'

const EXAMPLES = [
  '무연탄 관세 뉴스가 있었던 것 같은데 찾아줘',
  '연준이 금리 올린 소식 찾아줘',
  '은행 관련 소식 있었어?',
  '다음 달 엔비디아 주가는 얼마가 될까?',
]

// 왼쪽 칸: 관심 기업, 전체 뉴스, 주요 소식, 전체 채팅
export default function ListPane({
  view,
  feed,
  failed,
  events,
  watch,
  selectedId,
  isUnread,
  talk,
  onReload,
  onView,
  onPick,
  onOpen,
  onAsk,
}) {
  const { now, fresh, past, major } = feed
  const pane = useRef(null)
  useEffect(() => {
    pane.current.querySelector('.in')?.scrollTo?.(0, 0)
  }, [view])
  useScrollToNewTalk(pane, view === 'chat' ? talk : undefined, view)

  const card = (event, top) => (
    <NewsCard
      key={event.id}
      event={event}
      now={now}
      top={top}
      selected={event.id === selectedId}
      unread={isUnread(event)}
      onOpen={onOpen}
    />
  )
  const found = (id) => {
    const event = events.find((e) => e.id === id)
    return event && card(event)
  }
  const hello = view === 'home' && greeting(now, fresh, past)
  const late = feed.sources.filter((s) => !s.ok).map((s) => s.name)

  const group = (title, list, highlight) =>
    list.length > 0 && (
      <>
        <h2>{title}</h2>
        {list.map((event, i) => card(event, highlight && i === 0))}
      </>
    )

  // 고른 기업이 없을 때만 보여주는 안내와 선택 버튼
  const picker = !watch.tickers && watch.companies.length > 0 && (
    <div className="picker">
      <p>관심 기업을 고르면 관련 소식만 모아드려요.</p>
      <Watchlist companies={watch.companies} picked={watch.picked} onPick={onPick} />
    </div>
  )

  return (
    <section className="pane list" aria-label="소식과 채팅" ref={pane}>
      {view === 'watch' && (
        <WatchPane
          watch={watch}
          picker={picker}
          selectedId={selectedId}
          onHome={() => onView('home')}
          onOpen={onOpen}
        />
      )}
      {view === 'home' && (
        <div className="in">
          {picker}
          <h1>
            {hello.hello}
            <br />
            {hello.headline}
          </h1>
          <p className="sm" style={{ marginTop: 8 }}>
            {clockText(now)} 기준 · {hello.note}
          </p>
          {late.length > 0 && <p className="sm">일부 출처의 소식이 늦어지고 있어요: {late.join(', ')}</p>}
          {failed && <Notice actions={{ '다시 시도': onReload }}>새 소식을 불러오지 못했어요.</Notice>}
          {group('새 소식', fresh, true)}
          {group('지난 소식', past)}
        </div>
      )}
      {view === 'major' && (
        <div className="in">
          <h1>주요 소식</h1>
          <p style={{ marginTop: 6 }}>
            {major.length
              ? '시장 전체에 영향을 줄 수 있고, 믿을 만한 소식을 최근 10개까지 모았어요.'
              : '아직 주요 소식이 없어요. 들어오면 여기에 모아둘게요.'}
          </p>
          {group('새 소식', major.filter((e) => e.place === 'new'), true)}
          {group('지난 소식', major.filter((e) => e.place === 'past'))}
        </div>
      )}
      {view === 'chat' && (
        <>
          <div className="in">
            <h1>무엇을 찾아드릴까요?</h1>
            <p style={{ marginTop: 6 }}>기억나는 내용만 적어도 모아둔 뉴스에서 찾아드려요.</p>
            <Talk talk={talk} renderEvent={found} onRetry={(m) => onAsk(m.question, m)} />
          </div>
          <AskBox
            placeholder="이런 뉴스가 있었던 것 같은데 찾아줘"
            examples={EXAMPLES.filter((q) => !talk.some((m) => m.question === q))}
            busy={talk.some((m) => m.waiting)}
            onAsk={(q) => onAsk(q)}
          />
        </>
      )}
    </section>
  )
}
