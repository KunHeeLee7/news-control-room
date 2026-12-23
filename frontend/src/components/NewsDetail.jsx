import { useRef } from 'react'
import { useScrollToNewTalk } from '../lib/hooks'
import { timeAgo } from '../lib/time'
import { AskBox, Talk } from './Chat'
import ExternalLink from './ExternalLink'
import { BackIcon, OutIcon } from './Icons'
import MajorBadge from './MajorBadge'

const Row = ({ label, value }) => (
  <div className="kv">
    <span>{label}</span>
    <span>{value}</span>
  </div>
)
const LinkRow = ({ href, title, from }) => (
  <ExternalLink href={href}>
    <span>
      {title}
      <small>{from}</small>
    </span>
    <OutIcon />
  </ExternalLink>
)
const buzzText = (v) => (v >= 0.7 ? '높음' : v >= 0.4 ? '보통' : '낮음')
const reliabilityText = (v) => (v >= 1 ? '높음 (공식 발표)' : v >= 0.8 ? '높음' : v >= 0.5 ? '보통' : '낮음')

// 오른쪽에서 밀려 나오는 소식 자세히 보기
export default function NewsDetail({ event, now, backLabel, talk, onClose, onAsk }) {
  const pane = useRef(null)
  useScrollToNewTalk(pane, talk)
  const ago = timeAgo(event.published_at, now)
  const example = event.example_question
  const examples = example && !talk.some((m) => m.question === example) ? [example] : []

  return (
    <section className="pane detail" aria-label="소식 자세히 보기" ref={pane}>
      <div className="bar">
        <button type="button" onClick={onClose}>
          <BackIcon />
          {backLabel}
        </button>
      </div>
      <div className="in">
        {event.major && <MajorBadge />}
        <p className="sm">
          {event.key_label} · {ago}
        </p>
        <div className="big">{event.key_value}</div>
        <h1>{event.title_ko}</h1>
        <p>{event.summary_ko}</p>

        {event.compare.length > 0 && (
          <>
            <h2>{event.compare_title}</h2>
            <div>
              {event.compare.map((c) => (
                <Row key={c.label} {...c} />
              ))}
            </div>
          </>
        )}
        <h2>왜 중요해요?</h2>
        <p>{event.why_ko}</p>
        <h2>좋은 점</h2>
        <p>{event.good_ko}</p>
        <h2>걱정되는 점</h2>
        <p>{event.worry_ko}</p>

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
        <Talk talk={talk} />
      </div>
      <AskBox placeholder="이 소식에 대해 물어보세요" examples={examples} onAsk={onAsk} />
    </section>
  )
}
