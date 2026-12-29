import { useData } from '../lib/data'
import { GROUP_NAMES } from '../lib/route'
import { go } from '../lib/nav'
import { clockText, greeting } from '../lib/time'
import { NewsCard } from './NewsCard'
import Notice from './Notice'
import MarketWire from './MarketWire'

// 전체 소식과 주요 소식의 목록. 새 소식과 지난 소식을 나눠 한 번에 하나만 보여준다.
export default function NewsList({ route: { view, group } }) {
  const { feed, failed, now, lists, links, picked, sort, reload } = useData()
  const wire = import.meta.env.VITE_NCR_RSS === '1' && import.meta.env.VITE_API_URL === '/' &&
    ['127.0.0.1', 'localhost'].includes(window.location.hostname) && view === 'home' && group === 'new'
  if (!feed) {
    return (
      <div className="in">
        <h1 tabIndex={-1}>{view === 'major' ? '주요 소식' : '전체 소식'}</h1>
        {wire && <MarketWire />}
        {failed ? <Notice actions={{ '다시 시도': reload }}>소식을 불러오지 못했어요.</Notice> : <Notice>소식을 불러오고 있어요…</Notice>}
      </div>
    )
  }
  const list = lists[view][group]
  const { past } = lists[view]
  const n = list.length
  const late = feed.sources.filter((s) => !s.ok).map((s) => s.name)
  const mine = list.filter((e) => links.get(e.id)?.firms.some((f) => picked.includes(f.ticker))).length

  const [title, sub] =
    group === 'past' ? [view === 'major' ? '지난 주요 소식' : '지난 소식', n ? '읽었거나 나온 지 하루가 지난 소식이에요.' : '아직 없어요.']
    : view === 'major' ? [n ? `안 읽은 주요 소식이 ${n}개 있어요.` : '새로 볼 주요 소식은 없어요.', '시장 전체에 영향을 줄 수 있고 믿을 만한 소식을 최근 10개까지 모았어요.']
    : [
        n ? `안 읽은 새 소식이 ${n}개 있어요.` : past.some(sort.recent) ? '새 소식을 모두 읽었어요.' : '새로 들어온 소식은 없어요.',
        `${clockText(now)} 기준 · 읽었거나 하루가 지난 소식은 지난 소식으로 옮겨져요.`,
      ]

  return (
    <div className="in">
      <h1 tabIndex={-1}>
        {view === 'home' && group === 'new' && <>{greeting(now)}<br /></>}
        {wire ? '오늘의 소식을 확인해 보세요.' : title}
      </h1>
      {wire && <MarketWire />}
      {wire && <h2>공식 소식 · {n ? '안 읽은 소식 ' + n + '건' : '새 소식 없음'}</h2>}
      <p className="sm sub">{sub}</p>
      {late.length > 0 && <p className="sm">일부 출처의 소식이 늦어지고 있어요: {late.join(', ')}</p>}
      {failed && <Notice actions={{ '다시 시도': reload }}>새 소식을 불러오지 못했어요.</Notice>}
      {group === 'new' && mine > 0 && <p className="sub">이 가운데 <b style={{ color: 'var(--bluet)' }}>{mine}개</b>가 관심 기업과 이어져요.</p>}
      <div className="acts narrow">
        {Object.entries(GROUP_NAMES).map(([g, name]) => (
          <button key={g} type="button" data-f={`tab-${g}`} aria-current={g === group || undefined} onClick={() => go(g === 'past' ? `${view}/past` : view)}>
            {name} {lists[view][g].length}
          </button>
        ))}
      </div>
      <div style={{ marginTop: 24 }}>
        {list.map((e, i) => <NewsCard key={e.id} event={e} view={view} first={group === 'new' && !i} />)}
      </div>
      {group === 'new' && !n && past.length > 0 && (
        <>
          <h2>가장 최근 소식</h2>
          {past.slice(0, 2).map((e) => <NewsCard key={e.id} event={e} view={view} />)}
          <button type="button" className="line" data-f="allpast" onClick={() => go(`${view}/past`)}>
            지난 소식 {past.length}개 모두 보기
          </button>
        </>
      )}
    </div>
  )
}
