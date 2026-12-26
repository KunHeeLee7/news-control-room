import BriefingCard from './BriefingCard'
import Notice from './Notice'

// 관심 기업 화면. picker는 고른 기업이 없을 때 보여줄 선택 버튼이다.
export default function WatchPane({ watch, picker, selectedId, onHome, onOpen }) {
  const { companies, tickers, result } = watch
  const home = { '전체 뉴스 보기': onHome }
  const retry = { '다시 시도': watch.retry, ...home }

  const body = () => {
    if (watch.failed) return <Notice actions={retry}>기업 목록을 불러오지 못했어요.</Notice>
    if (!watch.ready) return <Notice>기업 목록을 불러오고 있어요…</Notice>
    if (!companies.length) return <Notice actions={home}>아직 고를 수 있는 기업이 없어요.</Notice>
    if (!tickers) return picker
    if (result?.requestError) {
      const message = result.requestError === 'server'
        ? '서버에서 관심 기업 소식을 불러오지 못했어요.'
        : '서버에 연결할 수 없어요. 네트워크를 확인해 주세요.'
      return <Notice actions={retry}>{message}</Notice>
    }
    return (
      <>
        <p style={{ marginTop: 6 }}>고른 기업과 관련된 소식만 모았어요.</p>
        {result?.items.map((card) => (
          <BriefingCard
            key={card.event_id}
            card={card}
            companies={companies}
            selected={card.event_id === selectedId}
            onOpen={onOpen}
          />
        ))}
        {!result && <Notice>관련 소식을 불러오고 있어요…</Notice>}
        {result?.analysis_status === 'partial' && (
          <Notice actions={retry}>아직 확인 중인 소식이 있어요.</Notice>
        )}
        {result?.analysis_status === 'unavailable' && <Notice actions={retry}>지금은 공시를 확인할 수 없어요.</Notice>}
        {result?.analysis_status === 'ready' && !result.items.length && (
          <Notice actions={home}>확인된 소식이 아직 없어요.</Notice>
        )}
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
