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

// 관심 기업 소식 자세히 보기. card는 지금 목록에 있는 카드이고, 본 적 없는 소식이면 missing을 보여준다.
// 소식이나 근거가 바뀌면 새 판정이 끝날 때까지 카드나 그 기업의 연결이 목록에서 빠진다. 서버가 공시를 읽지 못해도 빠진다.
// 그동안에도 보던 기업과 쓰던 질문을 지키려고 마지막으로 확인된 연결을 기억한다.
export default function BriefingDetail({ card, missing, ...rest }) {
  const [last, setLast] = useState(null) // { card, match }
  const ticker = last?.match.ticker ?? card?.matches[0].ticker
  const match = card?.matches.find((m) => m.ticker === ticker)
  if (match && match !== last?.match) setLast({ card, match })
  if (!match && !last) return missing

  return (
    <MatchDetail
      {...rest}
      {...(match ? { card, match } : last)}
      current={card}
      confirmed={Boolean(match)}
      onPick={(m) => setLast({ card, match: m })}
    />
  )
}

// 관련 이유, 아직 모르는 점, 근거 두 개, 일반 설명, 질문. 확인되지 않은 동안(confirmed)에는 이전 설명을 숨기고 질문은 적어 둘 수만 있다.
function MatchDetail({
  card,
  match,
  current,
  confirmed,
  checked,
  companies,
  inNews,
  backLabel,
  onClose,
  onReload,
  onPick,
}) {
  const name = nameOf(companies, match.ticker)
  const [body, setBody] = useState(null) // 일반 설명 { revision, event }. 받지 못했으면 event가 null이다
  const [tries, setTries] = useState(0)

  // 일반 설명은 따로 받는다. 받지 못해도 위의 이유와 근거는 그대로 보인다.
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

  // 대화는 기업마다 따로다. 꼬리 질문 예시는 답을 한 번 받은 다음에 보여준다.
  const key = companyKey(card, match.ticker)
  const { talks, ask: onAsk, changed, cleared } = useTalks(key, evidenceKey(match.evidence), match.ticker)
  const talk = talks[key] ?? NO_TALK
  const pane = useRef(null)
  useScrollToNewTalk(pane, talk, key)
  const examples = [`이 발표가 ${withAnd(name)} 어떤 관련이 있어?`]
  if (talk.some(hasSource)) examples.push('그럼 더 확인할 점은?')
  const ask = (question, old) => onAsk(key, { event_id: card.event_id, ticker: match.ticker }, question, old)

  // 보던 기업은 확인되지 않은 동안에도 탭에 남긴다.
  const tabs = companies.filter(
    ({ ticker }) => ticker === match.ticker || current?.matches.some((m) => m.ticker === ticker),
  )

  return (
    <DetailPane ref={pane} backLabel={backLabel} onClose={onClose}>
      <div className="in">
        {confirmed && (
          <p className="sm">
            {dotDate(match.evidence[0].published_on)} · {RELATIONS[match.relation]}
          </p>
        )}
        <h1>{(current ?? card).title_ko}</h1>
        {confirmed && changed && <p className="sm">읽는 동안 내용이 바뀌었어요.</p>}
        {tabs.length > 1 && (
          <div className="chips tabs" role="group" aria-label="관련 기업">
            {tabs.map(({ ticker }) => (
              <button
                key={ticker}
                type="button"
                aria-pressed={ticker === match.ticker}
                onClick={() => ticker !== match.ticker && onPick(current.matches.find((m) => m.ticker === ticker))}
              >
                {companyLabel(companies, ticker)}
              </button>
            ))}
          </div>
        )}

        {!confirmed && (
          <Notice actions={inNews}>
            {checked
              ? `바뀐 내용에서는 ${withAnd(name)}의 관련이 확인되지 않았어요. 질문은 전체 뉴스에서 할 수 있어요.`
              : `소식이나 근거가 바뀌었을 수 있어요. ${withAnd(name)}의 관련이 다시 확인될 때까지 이전 설명은 숨겨 둘게요. 질문도 그때 보낼 수 있어요.`}
          </Notice>
        )}
        {confirmed && (
          <>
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
            {cleared && <Notice>내용이 바뀌어 앞 대화를 비웠어요.</Notice>}
            <Talk talk={talk} onRetry={(m) => ask(m.question, m)} onReload={onReload} />
          </>
        )}
      </div>
      <AskBox
        key={match.ticker} // 기업을 바꾸면 쓰던 질문을 비운다. 소식이 바뀌면 그대로 둔다.
        placeholder={`이 소식과 ${name}에 대해 물어보세요`}
        examples={confirmed ? examples.filter((q) => !talk.some((m) => m.question === q)) : []}
        busy={!confirmed || talk.some((m) => m.waiting)}
        onAsk={(q) => ask(q)}
      />
    </DetailPane>
  )
}
