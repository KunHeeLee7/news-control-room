import { useData } from '../lib/data'
import { go } from '../lib/nav'
import { timeAgo } from '../lib/time'
import { dotDate, FAILED, nameOf, relationOf } from '../lib/watchlist'
import { AskHere } from './Chat'
import ExternalLink from './ExternalLink'
import { OutIcon } from './Icons'
import Mascot from './Mascot'
import { FirmCard } from './NewsCard'
import Notice from './Notice'
import { Dot, Face } from './Small'

// 기업 소식을 받지 못했을 때의 안내. 이미 받은 소식은 그대로 보인다.
export function Status() {
  const { watchStatus, watchLoaded, retryWatch } = useData()
  const text = FAILED[watchStatus]
  if (text) return <Notice actions={{ '다시 시도': retryWatch }}>{text}</Notice>
  if (watchStatus === 'partial') return <p className="sm sub">일부 소식은 기업과의 관련을 아직 확인하지 못했어요.</p>
  return watchLoaded ? null : <Notice>관련 소식을 불러오고 있어요…</Notice>
}

function NoCompanies() {
  const { companiesReady, companiesFailed, retryWatch } = useData()
  const home = { '전체 소식 보기': () => go('home') }
  return (
    <div className="in">
      <h1 tabIndex={-1}>관심 기업</h1>
      {companiesFailed ? <Notice actions={{ '다시 시도': retryWatch, ...home }}>기업 목록을 불러오지 못했어요.</Notice>
        : companiesReady ? <Notice actions={home}>아직 고를 수 있는 기업이 없어요. 기업 자료가 준비되면 여기에 나타나요.</Notice>
        : <Notice>기업 목록을 불러오고 있어요…</Notice>}
    </div>
  )
}

function FirmBox({ ticker }) {
  const { companies, firmNews, sort, now } = useData()
  const list = firmNews(ticker)
  const fresh = list.filter((x) => x.event && sort.isNew(x.event)).length
  const [last] = list
  const name = nameOf(companies, ticker)
  return (
    <button type="button" className="firm" data-f={`big-${ticker}`} onClick={() => go(`watch/${ticker}`)}>
      <span className="nm">
        <Face name={name} />
        <span>{name}<small>{ticker}</small></span>
        <span className={fresh ? 'cnt' : 'cnt no'}>{fresh ? <><Dot /> 새 소식 {fresh}개</> : '새 소식 없음'}</span>
      </span>
      {last ? (
        <>
          <span className="last two">{last.title}</span>
          <span className="sm">
            {relationOf(last.firm)} · {last.event ? timeAgo(last.event.published_at, now) : dotDate(last.firm.match.evidence[0].published_on)}
          </span>
        </>
      ) : (
        <span className="sm" style={{ marginTop: 14 }}>확인된 소식이 아직 없어요.</span>
      )}
    </button>
  )
}

// 관심 기업 첫 화면
export function WatchHome() {
  const { companies, picked, firmNews, sort, openPicker } = useData()
  if (!companies.length) return <NoCompanies />
  if (!picked.length) {
    return (
      <div className="in">
        <div className="hello">
          <Mascot />
          <h1 tabIndex={-1}>관심 기업을 골라 주세요.</h1>
          <p className="sub">고른 기업의 소개와 소식을 여기에 모아드려요.</p>
          <div className="acts"><button type="button" data-f="pop2" onClick={openPicker}>기업 고르기</button></div>
        </div>
      </div>
    )
  }
  const n = picked.filter((t) => firmNews(t).some((x) => x.event && sort.isNew(x.event))).length
  return (
    <div className="in">
      <h1 tabIndex={-1}>관심 기업 {picked.length}곳을 지켜보고 있어요.</h1>
      <p className="sm sub">{n ? `${n}곳에 새 소식이 있어요.` : '안 읽은 새 소식은 없어요.'} 기업을 누르면 소개와 소식을 볼 수 있어요.</p>
      <Status />
      <div className="firms">
        {picked.map((t) => <FirmBox key={t} ticker={t} />)}
        <button type="button" className="firm plus" data-f="plus" onClick={openPicker}>+ 관심 기업 고르기</button>
      </div>
    </div>
  )
}

// 기업 화면: 어떤 회사이고 무슨 소식이 있었는지
export function CompanyPage({ ticker }) {
  const { companies, picked, firmNews, sort, watchLoaded, pick } = useData()
  if (!companies.length) return <NoCompanies />
  const company = companies.find((c) => c.ticker === ticker)
  if (!company) {
    return (
      <div className="in">
        <h1 tabIndex={-1}>아직 볼 수 없는 기업이에요.</h1>
        <Notice actions={{ '관심 기업 보기': () => go('watch') }}>기업 자료가 준비되면 여기에 나타나요.</Notice>
      </div>
    )
  }
  const name = nameOf(companies, ticker)
  const list = firmNews(ticker)
  const fresh = list.filter((x) => x.event && sort.isNew(x.event))
  const past = list.filter((x) => !fresh.includes(x))
  const cards = (items) => items.map((x) => <FirmCard key={x.id} item={x} />)
  return (
    <>
      <div className="in">
        {picked.length > 0 && (
          <div className="acts narrow" style={{ margin: '0 0 18px' }}>
            {picked.map((t) => (
              <button key={t} type="button" data-f={`tab-${t}`} aria-current={t === ticker || undefined} onClick={() => go(`watch/${t}`)}>
                {nameOf(companies, t)}
              </button>
            ))}
          </div>
        )}
        <div className="title">
          <Face name={name} />
          <h1 tabIndex={-1}>{name}</h1>
          <span className="tick">{ticker}</span>
        </div>
        <p className="sub">{company.intro}</p>
        <div className="acts">
          {!picked.includes(ticker) && (
            <button type="button" data-f="add" onClick={() => pick(ticker, true)}>+ 관심 기업에 추가</button>
          )}
          {company.filings && <ExternalLink href={company.filings}>연간 보고서 <OutIcon /></ExternalLink>}
        </div>
        <Status />
        {watchLoaded && (
          <>
            <h2>새 소식</h2>
            {fresh.length ? cards(fresh) : <p className="sub">안 읽은 새 소식은 없어요.</p>}
            <h2>지난 소식</h2>
            {past.length ? cards(past) : <p className="sub">확인된 소식이 아직 없어요.</p>}
          </>
        )}
      </div>
      <AskHere room={`chat/${ticker}`} about={{ ticker }} what={`${name} 채팅`} placeholder={`${name}에 대해 물어보세요`} />
    </>
  )
}
