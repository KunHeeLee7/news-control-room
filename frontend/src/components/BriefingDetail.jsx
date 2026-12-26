import { useEffect, useRef, useState } from 'react'
import { getEvent } from '../api'
import { useScrollToNewTalk, useTalks } from '../lib/hooks'
import { companyKey, hasSource } from '../lib/talk'
import { companyLabel, dotDate, evidenceKey, nameOf, RELATIONS, withAnd } from '../lib/watchlist'
import { AskBox, Talk } from './Chat'
import DetailPane from './DetailPane'
import Evidence from './Evidence'
import { EventText, Row } from './NewsDetail'
import Notice from './Notice'

const NO_TALK = []

// 관심 기업 소식 자세히 보기: 관련 이유, 아직 모르는 점, 근거 두 개, 일반 설명, 질문
export default function BriefingDetail({ card, companies, backLabel, onClose, onReload }) {
  const [ticker, setTicker] = useState(card.matches[0].ticker)
  const match = card.matches.find((m) => m.ticker === ticker) ?? card.matches[0]
  const name = nameOf(companies, match.ticker)
  const [event, setEvent] = useState() // 일반 설명. 받는 중이면 undefined, 받지 못했으면 null
  const [tries, setTries] = useState(0)

  // 일반 설명은 따로 받는다. 받지 못해도 위의 이유와 근거는 그대로 보인다.
  useEffect(() => {
    let active = true
    getEvent(card.event_id, { includeRevision: true })
      .catch(() => null)
      .then((e) => active && setEvent(e))
    return () => {
      active = false
    }
  }, [card.event_id, card.revision, tries])
  const sameVersion = event && event.id === card.event_id && event.revision === card.revision
  const retry = () => {
    setEvent(undefined)
    setTries((n) => n + 1)
  }

  // 대화는 기업마다 따로다. 꼬리 질문 예시는 답을 한 번 받은 다음에 보여준다.
  const key = companyKey(card, match.ticker)
  const sourceKey = evidenceKey(match.evidence)
  const { talks, ask: onAsk } = useTalks(key, sourceKey)
  const talk = talks[key] ?? NO_TALK
  const pane = useRef(null)
  useScrollToNewTalk(pane, talk, key)
  const examples = [`이 발표가 ${withAnd(name)} 어떤 관련이 있어?`]
  if (talk.some(hasSource)) examples.push('그럼 더 확인할 점은?')
  const ask = (question, old) => onAsk(key, { event_id: card.event_id, ticker: match.ticker }, question, old)

  return (
    <DetailPane ref={pane} backLabel={backLabel} onClose={onClose}>
      <div className="in">
        <p className="sm">
          {dotDate(match.evidence[0].published_on)} · {RELATIONS[match.relation]}
        </p>
        <h1>{card.title_ko}</h1>
        {card.matches.length > 1 && (
          <div className="chips tabs" role="group" aria-label="관련 기업">
            {card.matches.map((m) => (
              <button key={m.ticker} type="button" aria-pressed={m === match} onClick={() => setTicker(m.ticker)}>
                {companyLabel(companies, m.ticker)}
              </button>
            ))}
          </div>
        )}

        <h2>{withAnd(name)} 어떤 관련이 있나요?</h2>
        <p className="reason">{match.reason_ko}</p>
        <div className="unknown">
          <h3>아직 알 수 없는 점</h3>
          <p>{match.unknown_ko}</p>
        </div>
        <h2>근거</h2>
        <Evidence evidence={match.evidence} />

        <h2>이 소식 자세히</h2>
        {sameVersion && (
          <>
            <p>{event.summary_ko}</p>
            <Row label={event.key_label} value={event.key_value} />
            <EventText event={event} H="h3" />
          </>
        )}
        {event && !sameVersion && (
          <Notice actions={{ '소식 새로 불러오기': () => { retry(); onReload() } }}>
            소식 버전을 확인할 수 없어 설명을 잠시 숨겼어요.
          </Notice>
        )}
        {event === undefined && <p>설명을 불러오고 있어요…</p>}
        {event === null && <Notice actions={{ '다시 시도': retry }}>설명을 불러오지 못했어요.</Notice>}
        <Talk talk={talk} onRetry={(m) => ask(m.question, m)} onReload={onReload} />
      </div>
      <AskBox
        key={JSON.stringify([key, sourceKey])}
        placeholder={`이 소식과 ${name}에 대해 물어보세요`}
        examples={examples.filter((q) => !talk.some((m) => m.question === q))}
        busy={talk.some((m) => m.waiting)}
        onAsk={(q) => ask(q)}
      />
    </DetailPane>
  )
}
