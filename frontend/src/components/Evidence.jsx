import { dotDate } from '../lib/watchlist'
import { LinkRow } from './ExternalLink'

const KINDS = { event: '발표 원문', filing: '기업 공시' }

// 번호를 붙인 근거 두 개. 누르면 원문이 새 탭으로 열린다.
export default function Evidence({ evidence }) {
  return (
    <div className="links">
      {evidence.map((e, i) => (
        <LinkRow
          key={e.kind}
          href={e.url}
          kind={`${'①②'[i]} ${KINDS[e.kind]}`}
          title={e.label}
          from={`${dotDate(e.published_on)} · ${e.section}`}
        />
      ))}
    </div>
  )
}
