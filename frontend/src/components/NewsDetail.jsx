import { useRef } from 'react'
import { isBig } from '../lib/figure'
import { useScrollToNewTalk } from '../lib/hooks'
import { timeAgo } from '../lib/time'
import { AskBox, Talk } from './Chat'
import DetailPane from './DetailPane'
import { LinkRow } from './ExternalLink'
import MajorBadge from './MajorBadge'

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
        <div>
          {event.compare.map((c) => (
            <Row key={c.label} {...c} />
          ))}
        </div>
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

// 소식 자세히 보기
export default function NewsDetail({ event, now, backLabel, talk, onClose, onAsk }) {
  const pane = useRef(null)
  useScrollToNewTalk(pane, talk)
  const ago = timeAgo(event.published_at, now)
  const big = isBig(event.key_value)
  const example = event.example_question
  const examples = example && !talk.some((m) => m.question === example) ? [example] : []

  return (
    <DetailPane ref={pane} backLabel={backLabel} onClose={onClose}>
      <div className="in">
        {event.major && <MajorBadge />}
        <p className="sm">
          {big && `${event.key_label} · `}
          {ago}
        </p>
        {big && <div className="big">{event.key_value}</div>}
        <h1>{event.title_ko}</h1>
        <p>{event.summary_ko}</p>
        {!big && <Row label={event.key_label} value={event.key_value} />}

        <EventText event={event} />
        {event.related.length > 0 && (
          <>
            <h2>관련 뉴스</h2>
            <div className="links">
              {event.related.map((r) => (
                <LinkRow key={r.url} href={r.url} title={r.title_ko} from={r.publisher} />
              ))}
            </div>
          </>
        )}
        {event.updates.length > 0 && (
          <>
            <h2>공식 발표 원문</h2>
            <div className="links">
              {event.updates.map((u) => (
                <LinkRow key={u.url} href={u.url} title={u.label} from={u.source} />
              ))}
            </div>
          </>
        )}

        <h2>이 소식을 고른 이유</h2>
        <p>
          {event.major
            ? '시장 전체에 영향을 줄 수 있고 믿을 만해서 주요 소식이에요.'
            : '참고할 만하지만, 주요 소식 기준에는 들지 않아요.'}
        </p>
        <Row label="중요도" value={`${event.importance}점 / 5점`} />
        <Row label="신뢰도" value={reliabilityText(event.reliability)} />
        <Row label="화제성" value={buzzText(event.buzz)} />
        <Row label="신규성" value={`${ago} ${event.status === '후속' ? '새 내용 추가' : '처음 나옴'}`} />
        <Talk talk={talk} onRetry={(m) => onAsk(m.question, m)} />
      </div>
      <AskBox
        placeholder="이 소식에 대해 물어보세요"
        examples={examples}
        busy={talk.some((m) => m.waiting)}
        onAsk={(q) => onAsk(q)}
      />
    </DetailPane>
  )
}
