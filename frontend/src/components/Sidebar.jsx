import { BubbleIcon, FlagIcon, PaperIcon } from './Icons'

const page = (on) => (on ? 'page' : undefined)

export default function Sidebar({ view, selectedId, fresh, past, hasNew, isUnread, onView, onOpen, children }) {
  const group = (title, events) =>
    events.length > 0 && (
      <>
        <h2>{title}</h2>
        {events.map((e) => (
          <button
            key={e.id}
            type="button"
            className={isUnread(e) ? 'item dot' : 'item'}
            aria-current={page(e.id === selectedId)}
            onClick={() => onOpen(e.id)}
          >
            <span>{e.title_ko}</span>
            {e.major && (
              <i role="img" aria-label="주요">
                <FlagIcon size={12} filled />
              </i>
            )}
          </button>
        ))}
      </>
    )

  return (
    <aside className="side">
      <span className="brand">경제 뉴스 관제실</span>
      <nav aria-label="메뉴">
        <button
          type="button"
          className={hasNew ? 'dot' : undefined}
          aria-current={page(view === 'home' && !selectedId)}
          onClick={() => onView('home')}
        >
          <PaperIcon />
          오늘의 브리핑
        </button>
        <button type="button" aria-current={page(view === 'major' && !selectedId)} onClick={() => onView('major')}>
          <FlagIcon />
          주요 소식
        </button>
        <button type="button" aria-current={page(view === 'chat' && !selectedId)} onClick={() => onView('chat')}>
          <BubbleIcon />
          전체 채팅
        </button>
        <div className="items">
          {group('새 소식', fresh)}
          {group('지난 소식', past)}
        </div>
      </nav>
      {children}
    </aside>
  )
}
