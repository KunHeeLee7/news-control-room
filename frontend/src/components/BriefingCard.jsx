import { dotDate, RELATIONS } from '../lib/watchlist'

// 관심 기업 소식 박스. 한 소식이 여러 기업과 관련되면 박스는 하나만 두고 기업 표시를 나란히 붙인다.
export default function BriefingCard({ card, companies }) {
  const [first] = card.matches
  const nameOf = (ticker) => companies.find((c) => c.ticker === ticker)?.name_ko ?? ticker
  return (
    <article className="news">
      <div className="tags">
        {card.matches.map((m) => (
          <span key={m.ticker}>
            <span className="badge">{RELATIONS[m.relation]}</span>
            {nameOf(m.ticker)}
          </span>
        ))}
      </div>
      <h3>{card.title_ko}</h3>
      <p className="two">{first.reason_ko}</p>
      <div className="ft">
        {dotDate(first.evidence.find((e) => e.kind === 'event').published_on)}
        <b>근거 {first.evidence.length}개</b>
      </div>
    </article>
  )
}
