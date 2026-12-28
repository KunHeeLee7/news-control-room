import { isBig } from '../lib/figure'
import { timeAgo } from '../lib/time'
import ExternalLink from './ExternalLink'
import MajorBadge from './MajorBadge'

export default function NewsCard({ event, now, top, selected, unread, onOpen }) {
  const big = isBig(event.key_value)
  const className = ['news', top && 'top', selected && 'cur'].filter(Boolean).join(' ')
  // 박스 어디를 눌러도 상세가 열리지만, 관련 뉴스 링크는 그 기사로만 간다.
  const open = (e) => {
    if (!e.target.closest('a')) onOpen(event.id)
  }
  return (
    <article className={className} onClick={open}>
      <div className={big ? 'hd' : undefined}>
        {big && <span className="n">{event.key_value}</span>}
        <div>
          {event.major && <MajorBadge />}
          <h3>
            <button type="button">{event.title_ko}</button>
          </h3>
          <p>{event.summary_ko}</p>
          <span className={unread ? 'sm dot' : 'sm'}>
            {timeAgo(event.published_at, now)} · {event.key_label}
            {!big && ` · ${event.key_value}`}
            {event.status === '후속' && ' · 이어진 소식'}
          </span>
        </div>
      </div>
      {event.related.length > 0 && (
        <div className="rel">
          <span>관련 뉴스</span>
          {event.related.map((r) => (
            <ExternalLink key={r.url} href={r.url} title={r.title_ko}>
              {r.publisher}
            </ExternalLink>
          ))}
        </div>
      )}
    </article>
  )
}
