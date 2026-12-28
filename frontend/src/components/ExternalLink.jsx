import { isWebUrl } from '../lib/url'
import { OutIcon } from './Icons'

// 새 탭으로 여는 바깥 링크. 주소는 외부 기사에서 오므로 http(s)가 아니면 링크로 만들지 않는다.
export default function ExternalLink({ href, title, className, children }) {
  if (!isWebUrl(href)) return <span title={title} className={className}>{children}</span>
  return (
    <a href={href} title={title} className={className} target="_blank" rel="noopener noreferrer">
      {children}
    </a>
  )
}

// 한 줄을 차지하는 링크. .box 안에 넣는다.
export const LinkRow = ({ href, kind, title, from }) => (
  <ExternalLink href={href}>
    <span>
      {kind && <span className="kind">{kind}</span>}
      <b>{title}</b>
      <small>{from}</small>
    </span>
    <OutIcon />
  </ExternalLink>
)
