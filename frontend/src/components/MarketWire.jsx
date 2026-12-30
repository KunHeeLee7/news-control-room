import { useEffect, useRef, useState } from 'react'
import { getWireNews } from '../api/http'
import { filterGroups, parseHome, watchWire, wireNotice } from '../lib/marketWire'
import ExternalLink from './ExternalLink'
import { OutIcon } from './Icons'
import './MarketWire.css'

const local = new Intl.DateTimeFormat('ko-KR', {
  timeZone: 'Asia/Seoul', month: 'numeric', day: 'numeric', hour: '2-digit', minute: '2-digit', hourCycle: 'h23',
})
const when = value => Number.isFinite(Date.parse(value)) ? local.format(Date.parse(value)) : '기록 없음'
const status = { checking: '확인 중', waiting: '수신 대기', ok: '정상', partial: '일부 누락', failed: '실패', stale: '지연' }

function Headline({ item }) {
  const time = useRef(null)
  useEffect(() => {
    const element = time.current
    const container = element.closest('details')
    const record = () => {
      // A closed <details> can still return layout rectangles for its children.
      if (document.hidden || (container && !container.open)) return
      if (element.getClientRects().length && !element.dataset.shown) {
        element.dataset.shown = new Date().toISOString()
      }
    }
    record()
    container?.addEventListener('toggle', record)
    document.addEventListener('visibilitychange', record)
    return () => {
      container?.removeEventListener('toggle', record)
      document.removeEventListener('visibilitychange', record)
    }
  }, [item.url, item.revision])
  return (
    <ExternalLink className="wire-item" href={item.url} title={item.publisher + ' 원문 열기 (새 탭)'}>
      <span className="wire-meta">
        <b>{item.publisher}</b>
        <time ref={time} dateTime={item.published} data-received={item.received}
          data-saved={item.saved} data-revision={item.revision}>{when(item.published)}</time>
        <span>{item.author === 'ai' ? 'AI 작성' : '작성 방식 미확인'}</span>
        {item.revision > 1 && <b>정정 {item.revision}판</b>}
      </span>
      <span className="wire-title"><span lang="en">{item.title}</span><OutIcon /></span>
    </ExternalLink>
  )
}

function Coverage({ group, filter }) {
  const main = group.find(item => item.key === filter) ?? group[0]
  const others = group.filter(item => item !== main)
  return (
    <article>
      <Headline key={main.url + main.revision} item={main} />
      {others.length > 0 && (
        <details className="wire-others">
          <summary>같은 소식을 {others.map(item => item.publisher).join(', ')}도 보도했어요</summary>
          {others.map(item =>
            <Headline key={item.url + item.revision} item={item} />)}
        </details>
      )}
    </article>
  )
}

function Sources({ sources }) {
  return (
    <details className="wire-status">
      <summary>매체별 수신 상태 · 한국 시간</summary>
      {sources.map(source => (
        <div key={source.key}>
          <b>{source.publisher} · {status[source.status]}</b>
          <p>최근 확인 {when(source.checked)} · 다음 확인 {when(source.next)}</p>
          <p>마지막 수신 성공 {when(source.success)} · 최신 발행 {when(source.latest)}</p>
        </div>
      ))}
    </details>
  )
}

export default function MarketWire({ endpoint }) {
  const [{ data, offline }, setState] = useState({ data: null, offline: false })
  const [filter, setFilter] = useState('all')
  const [limit, setLimit] = useState(5)
  useEffect(() => {
    const readHome = async signal => parseHome(await getWireNews(endpoint, signal))
    return watchWire(readHome, next => setState({ data: next, offline: !next }))
  }, [endpoint])
  const notice = wireNotice(data, offline)
  const filters = [['all', '전체'], ...(data?.sources ?? []).map(s => [s.key, s.publisher])]
  if (filterGroups(data?.groups ?? [], 'shared').length) filters.push(['shared', '여러 언론사가 보도'])
  const current = filters.some(([key]) => key === filter) ? filter : 'all'
  const groups = filterGroups(data?.groups ?? [], current)
  return (
    <section className="wire" aria-label="언론 보도">
      <header>
        <h2>언론 보도 <small>시범 운영</small></h2>
        <span>최근 24시간{data && ' · 기사 ' + data.articles + '건' + (data.articles > data.total ? ' (같은 소식은 하나로 모았어요)' : '')}</span>
      </header>
      <p>언론사에서 낸 기사 제목을 그대로 보여드려요. 누르면 언론사 원문으로 이동해요.</p>
      {notice && <p role="status">{notice}</p>}
      {data?.sources.length > 0 && <>
        <div className="wire-filters" role="group" aria-label="매체별 보기">
          {filters.map(([key, label]) => (
            <button type="button" key={key} aria-pressed={key === current}
              onClick={() => { setFilter(key); setLimit(5) }}>
              {label} <b>{filterGroups(data.groups, key).length}</b>
            </button>
          ))}
        </div>
        {groups.slice(0, limit).map(group =>
          <Coverage key={group[0].url} group={group} filter={current} />)}
        {groups.length === 0 && current !== 'all' && (
          <p>이 매체에서 표시할 기사가 없어요.</p>
        )}
        {limit < groups.length && <button className="wire-more" type="button" onClick={() => setLimit(n => n + 5)}>
          {Math.min(5, groups.length - limit)}건 더 보기
        </button>}
        <Sources sources={data.sources} />
      </>}
    </section>
  )
}
