import { dotDate } from '../lib/watchlist'
import { LinkRow } from './ExternalLink'

const KINDS = { event: '이번 소식을 확인한 곳', filing: '회사의 사업을 확인한 곳' }

// 답이 더 인용한 공시. 같은 문서의 같은 항목은 링크가 같아서 한 번만 보여준다.
const linkOf = (e) => `${e.url} ${e.section}`
const others = (evidence, extra) => {
  const seen = new Set(evidence.map(linkOf))
  return extra.filter((e) => !seen.has(linkOf(e)) && seen.add(linkOf(e)))
}

// 근거 두 개와, 질문에 맞춰 더 찾은 공시(extra). 누르면 원문이 새 탭으로 열린다.
export default function Evidence({ evidence, extra = [] }) {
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
      {others(evidence, extra).map((e) => (
        <LinkRow
          key={linkOf(e)}
          href={e.url}
          kind="질문에 맞춰 더 찾은 공시"
          title={e.label}
          from={`${dotDate(e.published_on)} · ${e.section}`}
        />
      ))}
    </div>
  )
}
