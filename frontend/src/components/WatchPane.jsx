import { clockText } from '../lib/time'
import BriefingCard from './BriefingCard'
import Notice from './Notice'

const FAILED = {
  server: '서버에서 관심 기업 소식을 불러오지 못했어요.',
  network: '서버에 연결할 수 없어요. 네트워크를 확인해 주세요.',
}

// 관심 기업 화면. picker는 고른 기업이 없을 때 보여줄 선택 버튼이다.
export default function WatchPane({ watch, picker, selectedId, onHome, onOpen }) {
  const { companies, tickers, result } = watch
  const home = { '전체 뉴스 보기': onHome }
  const retry = { '다시 시도': watch.retry, ...home }

  const body = () => {
    if (watch.failed) return <Notice actions={retry}>기업 목록을 불러오지 못했어요.</Notice>
    if (!watch.ready) return <Notice>기업 목록을 불러오고 있어요…</Notice>
    if (!companies.length) return <Notice actions={home}>아직 고를 수 있는 기업이 없어요. 기업 자료가 준비되면 여기에 나타나요.</Notice>
    if (!tickers) return picker
    // 마지막 조회가 실패했으면 실패 안내만 보여준다. 카드는 전에 받은 것이 그대로 남는다.
    const failure = FAILED[result?.requestError]
    const status = failure ? null : result?.analysis_status
    return (
      <>
        <p style={{ marginTop: 6 }}>고른 기업과 관련된 소식만 모았어요.</p>
        {result?.items && (
          <p className="sm">{clockText(Date.parse(result.checked_at))} 기준 · 1분마다 다시 확인해요.</p>
        )}
        {failure && <Notice actions={retry}>{failure}</Notice>}
        {result?.items?.map((card) => (
          <BriefingCard
            key={card.event_id}
            card={card}
            companies={companies}
            selected={card.event_id === selectedId}
            onOpen={onOpen}
          />
        ))}
        {!result && <Notice>관련 소식을 불러오고 있어요…</Notice>}
        {status === 'partial' && (
          <Notice actions={retry}>
            {!result.items.length && '확인된 소식이 아직 없어요. '}관련이 있는지 아직 확인하지 못한 소식이 있어요.
          </Notice>
        )}
        {status === 'unavailable' && <Notice actions={retry}>지금은 공시를 확인할 수 없어요.</Notice>}
        {status === 'ready' && !result.items.length && <Notice actions={home}>확인된 소식이 아직 없어요.</Notice>}
      </>
    )
  }

  return (
    <div className="in">
      <h1>관심 기업 소식</h1>
      {body()}
    </div>
  )
}
