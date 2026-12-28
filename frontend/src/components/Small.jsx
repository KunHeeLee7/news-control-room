import { MajorBadge } from './MajorBadge'
import { NextIcon } from './Icons'

// 여러 화면에서 함께 쓰는 작은 조각
export const Dot = () => <i className="dot" role="img" aria-label="안 읽음" />
export const Face = ({ name }) => <span className="face" aria-hidden="true">{name[0]}</span>
export const Badge = ({ children }) => <div><span className="badge">{children}</span></div>

// 기업과의 관련 표시. 관련이 없는 화면에서는 주요 표시만 붙인다.
export const Tag = ({ event, label }) => (label ? <Badge>{label}</Badge> : event?.major ? <div><MajorBadge /></div> : null)

// .box 안에 넣는 한 줄 버튼
export const RowButton = ({ kind, title, from, ...rest }) => (
  <button type="button" {...rest}>
    <span>
      <span className="kind">{kind}</span>
      <b>{title}</b>
      {from && <small className="two">{from}</small>}
    </span>
    <NextIcon />
  </button>
)
