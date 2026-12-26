import { BackIcon } from './Icons'

// 오른쪽에서 밀려 나오는 칸의 틀
export default function DetailPane({ ref, backLabel, onClose, children }) {
  return (
    <section className="pane detail" aria-label="소식 자세히 보기" tabIndex={-1} ref={ref}>
      <div className="bar">
        <button type="button" onClick={onClose}>
          <BackIcon />
          {backLabel}
        </button>
      </div>
      {children}
    </section>
  )
}
