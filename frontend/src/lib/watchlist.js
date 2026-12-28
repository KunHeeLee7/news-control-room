import { readJson, writeJson } from './storage.js'
import { isWebUrl } from './url.js'

// 고른 기업의 티커만 브라우저에 저장한다.
const KEY = 'watch-tickers'

export function loadPicked() {
  const saved = readJson(KEY)
  return Array.isArray(saved) ? [...new Set(saved.filter((t) => typeof t === 'string'))] : []
}

export const savePicked = (tickers) => writeJson(KEY, tickers)

// 기업 소식을 받지 못한 이유. 관련이 없는 것과 헷갈리지 않게 따로 알린다.
export const FAILED = {
  server: '서버에서 기업 소식을 불러오지 못했어요.',
  network: '서버에 연결할 수 없어요. 네트워크를 확인해 주세요.',
  unavailable: '지금은 공시를 확인할 수 없어요.',
  companies: '기업 목록을 불러오지 못했어요.',
}

const RELATIONS = { direct: '직접 관련', indirect: '간접 관련' }

// 기업이 직접 낸 발표는 관련 정도 대신 회사 발표라고 적는다.
export const relationOf = ({ own, match }) => (own ? '회사 발표' : RELATIONS[match.relation])

// '2023-10-17' → '2023.10.17'
export const dotDate = (day) => day.replaceAll('-', '.')

// 화면에 쓰는 기업 이름. 표시명이 같은 기업은 티커로 구분한다.
export function nameOf(companies, ticker) {
  const name = companies.find((c) => c.ticker === ticker)?.name_ko ?? ticker
  return companies.some((c) => c.ticker !== ticker && c.name_ko === name) ? `${name} (${ticker})` : name
}

// '엔비디아' → '엔비디아와', '애플' → '애플과'. 영문과 숫자는 읽는 소리로 받침을 본다. (ASML → 엘 → '과')
export function withAnd(name) {
  const last = name.at(-1)
  const code = last.charCodeAt(0) - 0xac00
  const hasFinal = code >= 0 && code < 11172 ? code % 28 > 0 : /[lmnr013678]/i.test(last)
  return name + (hasFinal ? '과' : '와')
}

const positive = (id) => Number.isSafeInteger(id) && id > 0
const present = (id) => typeof id === 'string' && id.trim().length > 0

// 사건이 그대로여도 공시를 다시 판정하면 근거가 바뀔 수 있다.
export function evidenceKey(evidence) {
  if (!Array.isArray(evidence) || evidence.length !== 2) return null
  const [event, filing] = evidence
  if (event?.kind !== 'event' || filing?.kind !== 'filing') return null
  if (!positive(event.article_id) || !positive(filing.document_version)) return null
  if (!present(filing.document_id) || !present(filing.part_id)) return null
  if (!isWebUrl(event.url) || !isWebUrl(filing.url)) return null
  return JSON.stringify([
    event.article_id, event.url, filing.document_id, filing.document_version, filing.part_id, filing.url,
  ])
}

export const isConfirmed = ({ evidence }) => evidenceKey(evidence) !== null

const dayOf = (card) => card.matches[0].evidence[0].published_on

// 확인되지 않은 연결은 빼고, 뺀 것이 있으면 '일부 미확인'(partial)으로 바꾼다.
// 서버는 처리한 순서로 준다. 밀린 기사를 처리하면 오래된 소식이 위로 오므로 발표일이 늦은 순서로 놓는다.
export function confirmed(result) {
  const items = result.items
    .map((card) => ({ ...card, matches: card.matches.filter(isConfirmed) }))
    .filter((card) => card.matches.length)
    .sort((a, b) => dayOf(b).localeCompare(dayOf(a)))
  const dropped = result.items.some((card) => !card.matches.every(isConfirmed))
  const analysis_status = dropped && result.analysis_status === 'ready' ? 'partial' : result.analysis_status
  return { ...result, items, analysis_status }
}
