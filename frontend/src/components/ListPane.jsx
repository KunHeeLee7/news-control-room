import { useEffect, useRef } from 'react'
import { useScrollToNewTalk } from '../lib/hooks'
import { clockText, greeting } from '../lib/time'
import { AskBox, Talk } from './Chat'
import NewsCard from './NewsCard'

const EXAMPLES = [
  '무연탄 관세 뉴스가 있었던 것 같은데 찾아줘',
  '연준이 금리 올린 소식 찾아줘',
  '은행 관련 소식 있었어?',
  '다음 달 엔비디아 주가는 얼마가 될까?',
]

// 왼쪽 칸: 오늘의 브리핑, 주요 소식, 전체 채팅
export default function ListPane({ view, now, events, fresh, major, selectedId, isUnread, talk, onOpen, onAsk }) {
  const pane = useRef(null)
  useEffect(() => {
    pane.current.scrollTop = 0
  }, [view])
  useScrollToNewTalk(pane, talk)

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
  const hello = greeting(now, fresh)

  const group = (title, list, highlight) =>
    list.length > 0 && (
      <>
        <h2>{title}</h2>
        {list.map((event, i) => card(event, highlight && i === 0))}
      </>
    )

  return (
    <section className="pane list" aria-label="소식과 채팅" ref={pane}>
      {view === 'home' && (
        <div className="in">
          <h1>
            {hello.hello}
            <br />
            {hello.headline}
          </h1>
          <p className="sm" style={{ marginTop: 8 }}>
            {clockText(now)} 기준 · {hello.note}
          </p>
          {group('새 소식', fresh, true)}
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
            <Talk talk={talk} renderEvent={found} />
          </div>
          <AskBox
            placeholder="이런 뉴스가 있었던 것 같은데 찾아줘"
            examples={EXAMPLES.filter((q) => !talk.some((m) => m.question === q))}
            onAsk={onAsk}
          />
        </>
      )}
    </section>
  )
}
