import { dotDate } from '../lib/watchlist'
import { LinkRow } from './ExternalLink'

const KINDS = { event: '이번 소식을 확인한 곳', filing: '회사의 사업을 확인한 곳' }

// 근거 두 개. 누르면 원문이 새 탭으로 열린다.
export default function Evidence({ evidence }) {
  return (
    <div className="box">
      {evidence.map((e) => (
        <LinkRow
          key={e.kind}
          href={e.url}
          kind={KINDS[e.kind]}
          title={e.label}
          from={`${dotDate(e.published_on)} · ${e.section}`}
        />
      ))}
    </div>
  )
}
