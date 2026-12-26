import { CheckIcon } from './Icons'

// 관심 기업 선택 버튼. 서버가 준 기업을 그대로 보여주므로 기업이 늘면 버튼도 늘어난다.
export default function Watchlist({ companies, picked, onPick }) {
  return (
    <div className="picks" role="group" aria-label="관심 기업 선택">
      {companies.map((c) => (
        <button
          key={c.ticker}
          type="button"
          className="pick"
          aria-pressed={picked.includes(c.ticker)}
          onClick={() => onPick(c.ticker)}
        >
          <CheckIcon />
          <span>{c.name_ko}</span>
          <small>{c.ticker}</small>
        </button>
      ))}
    </div>
  )
}
