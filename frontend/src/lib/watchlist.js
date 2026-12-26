import { isWebUrl } from './url.js'

// 고른 기업의 티커만 브라우저에 저장한다. 저장이 막혔거나 값이 깨졌어도 화면은 계속 쓸 수 있다.
const KEY = 'watch-tickers'

export function loadPicked() {
  try {
    const saved = JSON.parse(localStorage.getItem(KEY))
    return Array.isArray(saved) ? [...new Set(saved.filter((t) => typeof t === 'string'))] : []
  } catch {
    return []
  }
}

export function savePicked(tickers) {
  try {
    localStorage.setItem(KEY, JSON.stringify(tickers))
  } catch {
    // 저장하지 못하면 이 탭을 닫을 때까지만 선택이 유지된다.
  }
}

export const RELATIONS = { direct: '직접 관련', indirect: '간접 관련' }

// '2023-10-17' → '2023.10.17'
export const dotDate = (day) => day.replaceAll('-', '.')

export const nameOf = (companies, ticker) => companies.find((c) => c.ticker === ticker)?.name_ko ?? ticker

// '엔비디아' → '엔비디아와', '애플' → '애플과'. 영문과 숫자는 읽는 소리로 받침을 본다. (ASML → 엘 → '과')
export function withAnd(name) {
  const last = name.at(-1)
  const code = last.charCodeAt(0) - 0xac00
  const hasFinal = code >= 0 && code < 11172 ? code % 28 > 0 : /[lmnr013678]/i.test(last)
  return name + (hasFinal ? '과' : '와')
}

// 발표와 공시가 모두 있고 둘 다 열 수 있을 때만 확인된 연결로 본다.
export const isConfirmed = ({ evidence: [event, filing] }) =>
  event?.kind === 'event' && filing?.kind === 'filing' && isWebUrl(event.url) && isWebUrl(filing.url)

// 확인되지 않은 연결은 빼고, 뺀 것이 있으면 '일부 확인 중'(partial)으로 바꾼다.
export function confirmed(result) {
  const items = result.items
    .map((card) => ({ ...card, matches: card.matches.filter(isConfirmed) }))
    .filter((card) => card.matches.length)
  const dropped = result.items.some((card) => !card.matches.every(isConfirmed))
  const analysis_status = dropped && result.analysis_status === 'ready' ? 'partial' : result.analysis_status
  return { ...result, items, analysis_status }
}
