import { useEffect, useState } from 'react'
import { getEvent } from '../api'
import { useData } from '../lib/data'
import { go } from '../lib/nav'
import { chatPath, scopeOf } from '../lib/talk'
import { timeAgo } from '../lib/time'
import { dotDate, FAILED, nameOf, relationOf, withAnd } from '../lib/watchlist'
import { AskHere } from './Chat'
import Evidence from './Evidence'
import { EventText, RelatedFirms, Row } from './NewsDetail'
import Notice from './Notice'
import { Tag } from './Small'

// 기업 기준으로 보는 소식. firm은 지금 확인된 연결이고, 본 적 없는 연결이면 missing을 보여준다.
// 소식이나 근거가 바뀌면 새 판정이 끝날 때까지 연결이 목록에서 빠진다. 서버가 공시를 읽지 못해도 빠진다.
// 그동안에도 쓰던 질문을 지키려고 마지막으로 확인된 연결을 기억한다.
export default function BriefingDetail({ card, firm, missing }) {
  const [last, setLast] = useState(null) // { card, firm }
  if (firm?.match && firm.match !== last?.firm.match) setLast({ card, firm })
  if (!firm?.match && !last) return missing
  return <Detail {...(firm?.match ? { card, firm } : last)} current={card} confirmed={Boolean(firm?.match)} />
}

// 관련 이유, 아직 모르는 점, 근거 두 개, 일반 설명, 질문. 확인되지 않은 동안에는 이전 설명을 숨기고 질문은 적어 둘 수만 있다.
function Detail({ card, firm, current, confirmed }) {
  const { companies, eventOf, now, watchStatus, reload } = useData()
  const { match, ticker } = firm
  const name = nameOf(companies, ticker)
  const listed = eventOf(card.event_id)
  const [body, setBody] = useState(null) // 일반 설명 { revision, event }. 받지 못했으면 event가 null이다
  const [tries, setTries] = useState(0)

  // 일반 설명은 판 번호까지 따로 받는다. 받지 못해도 위의 이유와 근거는 그대로 보인다.
  useEffect(() => {
    let active = true
    getEvent(card.event_id, { includeRevision: true })
      .catch(() => null)
      .then((event) => active && setBody({ revision: card.revision, event }))
    return () => {
      active = false
    }
  }, [card.event_id, card.revision, tries])
  const event = body?.revision === card.revision ? body.event : undefined // 받는 중이면 undefined
  const sameVersion = event && event.id === card.event_id && event.revision === card.revision
  const retry = () => {
    setBody(null)
    setTries((n) => n + 1)
  }

  const scope = scopeOf({ card, match })
  const [first] = useState(scope)

  return (
    <>
      <div className="in">
        <Tag label={`${name} · ${relationOf(firm)}`} />
        {confirmed && <p className="sm">{listed ? timeAgo(listed.published_at, now) : dotDate(match.evidence[0].published_on)}</p>}
        <h1 tabIndex={-1}>{(current ?? card).title_ko}</h1>
        {confirmed && scope !== first && <p className="sm">읽는 동안 내용이 바뀌었어요.</p>}
        {!confirmed && (
          <Notice actions={{ '전체 소식에서 열기': () => go(`home/${card.event_id}`) }}>
            {watchStatus === 'ready'
              ? `바뀐 내용에서는 ${withAnd(name)}의 관련이 확인되지 않았어요. 질문은 전체 소식에서 할 수 있어요.`
              : `소식이나 근거가 바뀌었을 수 있어요. ${withAnd(name)}의 관련이 다시 확인될 때까지 이전 설명은 숨겨 둘게요. 질문도 그때 보낼 수 있어요.`}
          </Notice>
        )}
        {confirmed && (
          <>
            {FAILED[watchStatus] && <Notice actions={{ '다시 시도': reload }}>{FAILED[watchStatus]} 마지막 확인 자료를 표시하고 있어요. 다시 확인하면 질문을 보낼 수 있어요.</Notice>}
            {sameVersion && <p>{event.summary_ko}</p>}
            <h2>{withAnd(name)} 어떤 관련이 있나요?</h2>
            <p className="reason">{match.reason_ko}</p>
            <div className="unk">
              <b>아직 알 수 없는 점</b>
              <p>{match.unknown_ko}</p>
            </div>
            <h2>근거</h2>
            <Evidence evidence={match.evidence} />

            <h2>이 소식 자세히</h2>
            {sameVersion && (
              <>
                <Row label={event.key_label} value={event.key_value} />
                <EventText event={event} H="h3" />
              </>
            )}
            {event && !sameVersion && (
              <Notice actions={{ '소식 새로 불러오기': () => { retry(); reload() } }}>
                소식 버전을 확인할 수 없어 설명을 잠시 숨겼어요.
              </Notice>
            )}
            {event === undefined && <p>설명을 불러오고 있어요…</p>}
            {event === null && <Notice actions={{ '다시 시도': retry }}>설명을 불러오지 못했어요.</Notice>}
          </>
        )}
        <RelatedFirms id={card.event_id} except={ticker} title="이 소식과 관련된 다른 기업" />
      </div>
      <AskHere
        room={chatPath(card.event_id, ticker)}
        about={{ event_id: card.event_id, ticker }}
        what={`${name} 공시 채팅`}
        placeholder={`이 소식과 ${name}에 대해 물어보세요`}
        examples={confirmed ? [`이 발표가 ${withAnd(name)} 어떤 관련이 있어?`] : []}
        busy={!confirmed || Boolean(FAILED[watchStatus]) || Boolean(event && !sameVersion)}
      />
    </>
  )
}
