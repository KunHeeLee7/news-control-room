import { VIEW_NAMES } from '../lib/hooks'
import { BubbleIcon, BuildingIcon, FlagIcon, PaperIcon } from './Icons'
import Watchlist from './Watchlist'

const ICONS = { watch: BuildingIcon, home: PaperIcon, major: FlagIcon, chat: BubbleIcon }

export default function Sidebar({ view, hasNew, watch, onView, onPick, children }) {
  return (
    <aside className="side">
      <div className="brand">
        경제 뉴스 관제실
        <small>예시</small>
      </div>
      <nav aria-label="메뉴">
        {Object.entries(VIEW_NAMES).map(([key, name]) => {
          const Icon = ICONS[key]
          return (
            <button
              key={key}
              type="button"
              className={key === 'home' && hasNew ? 'dot' : undefined}
              aria-current={key === view ? 'page' : undefined}
              onClick={() => onView(key)}
            >
              <Icon />
              {name}
            </button>
          )
        })}
      </nav>
      {watch.companies.length > 0 && (
        <>
          <h2>내 관심 기업</h2>
          <Watchlist companies={watch.companies} picked={watch.picked} onPick={onPick} />
        </>
      )}
      {children}
    </aside>
  )
}
