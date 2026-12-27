import { dotDate, companyLabel, RELATIONS } from '../lib/watchlist'

// 관심 기업 소식 박스. 한 소식이 여러 기업과 관련되면 박스는 하나만 두고 기업 표시를 나란히 붙인다.
// 이유는 첫 기업 것만 보이므로 누구의 이유인지 함께 적는다.
export default function BriefingCard({ card, companies, selected, onOpen }) {
  const [first] = card.matches
  return (
    <article className={selected ? 'news cur' : 'news'} onClick={() => onOpen(card.event_id)}>
      <div className="tags">
        {card.matches.map((m) => (
          <span key={m.ticker}>
            <span className="badge">{RELATIONS[m.relation]}</span>
            {companyLabel(companies, m.ticker)}
          </span>
        ))}
      </div>
      <h3>
        <button type="button">{card.title_ko}</button>
      </h3>
      <p className="two">
        {card.matches.length > 1 && `${companyLabel(companies, first.ticker)} · `}
        {first.reason_ko}
      </p>
      <div className="ft">
        {dotDate(first.evidence[0].published_on)}
        <b>근거 {first.evidence.length}개</b>
      </div>
    </article>
  )
}
