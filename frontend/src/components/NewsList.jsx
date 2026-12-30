import { useData } from '../lib/data'
import { GROUP_NAMES, pageOf, pastPath } from '../lib/route'
import { go } from '../lib/nav'
import { clockText, greeting } from '../lib/time'
import { BackIcon, NextIcon } from './Icons'
import { NewsCard } from './NewsCard'
import Notice from './Notice'
import MarketWire from './MarketWire'
import { wireEndpoint } from '../lib/marketWire'

// 지난 소식을 10개씩 넘기는 화살표
function Turn({ view, page, pages }) {
  const arrow = (to, name, Icon) => (
    <button type="button" data-f={`page-${name}`} disabled={to < 1 || to > pages} aria-label={`${name} 소식 10개 (${pages}쪽 중 ${page}쪽을 보는 중)`} onClick={() => go(pastPath(view, to))}>
      <Icon />
    </button>
  )
  return <nav className="turn" aria-label="지난 소식 넘기기">{arrow(page - 1, '이전', BackIcon)}{arrow(page + 1, '다음', NextIcon)}</nav>
}

// 전체 소식과 주요 소식의 목록. 새 소식과 지난 소식을 나눠 한 번에 하나만 보여준다.
export default function NewsList({ route: { view, group, page: wanted } }) {
  const { feed, failed, now, lists, links, picked, sort, reload } = useData()
  const wire = view === 'home' && group === 'new' &&
    wireEndpoint(window.location.origin, import.meta.env.VITE_API_URL, import.meta.env.VITE_NCR_RSS)
  // 언론 보도는 공식 소식 아래에 둔다. key가 같아 공식 소식을 불러온 뒤에도 고른 매체가 유지된다.
  const press = wire && <MarketWire key="press" endpoint={wire} />
  if (!feed) {
    return (
      <div className="in">
        <h1 tabIndex={-1}>{view === 'major' ? '주요 소식' : '전체 소식'}</h1>
        {failed ? <Notice actions={{ '다시 시도': reload }}>소식을 불러오지 못했어요.</Notice> : <Notice>소식을 불러오고 있어요…</Notice>}
        {press}
      </div>
    )
  }
  const list = lists[view][group]
  const { past } = lists[view]
  const n = list.length
  const { page, pages, items } = group === 'past' ? pageOf(list, wanted) : { page: 1, pages: 1, items: list }
  const late = feed.sources.filter((s) => !s.ok).map((s) => s.name)
  const mine = list.filter((e) => links.get(e.id)?.firms.some((f) => picked.includes(f.ticker))).length

  const [title, sub] =
    group === 'past' ? [view === 'major' ? '지난 주요 소식' : '지난 소식', n ? '읽었거나 나온 지 하루가 지난 소식이에요.' : '아직 없어요.']
    : view === 'major' ? [n ? `안 읽은 주요 소식이 ${n}개 있어요.` : '새로 볼 주요 소식은 없어요.', '시장 전체에 영향을 줄 수 있고 믿을 만한 소식을 모았어요.']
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
      {wire && (
        <>
          <h2>공식 소식 · {n ? '안 읽은 소식 ' + n + '건' : '새 소식 없음'}</h2>
          <p className="sm">미국 정부 기관과 기업의 공식 발표를 AI가 한국어로 요약했어요. 누르면 요약과 발표 원문을 볼 수 있어요.</p>
        </>
      )}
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
        {items.map((e, i) => <NewsCard key={e.id} event={e} view={view} first={group === 'new' && !i} />)}
      </div>
      {pages > 1 && <Turn view={view} page={page} pages={pages} />}
      {group === 'new' && !n && past.length > 0 && (
        <>
          <h2>가장 최근 소식</h2>
          {past.slice(0, 2).map((e) => <NewsCard key={e.id} event={e} view={view} />)}
          <button type="button" className="line" data-f="allpast" onClick={() => go(`${view}/past`)}>
            지난 소식 {past.length}개 모두 보기
          </button>
        </>
      )}
      {press}
    </div>
  )
}
