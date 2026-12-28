import { cikOf } from './companies.js'
import { readJson, writeJson } from './storage.js'

const DAY = 24 * 3_600_000
const KEY = 'read-events'

// 이어진 소식은 번호가 그대로여도 발표 시각이 바뀐다. 시각까지 묶어 두면 새 내용은 다시 안 읽음이 된다.
export const readKey = (e) => `${e.id}@${e.published_at}`
export const isRecent = (e, now) => now - Date.parse(e.published_at) < DAY

const timeOfKey = (key) => Date.parse(key.slice(key.lastIndexOf('@') + 1))

export function loadRead() {
  const saved = readJson(KEY)
  return new Set(Array.isArray(saved) ? saved.filter((k) => typeof k === 'string') : [])
}

// 하루가 지난 소식은 어차피 지난 소식이므로 읽음 표시를 남기지 않는다.
export function saveRead(read, now) {
  writeJson(KEY, [...read].filter((k) => now - timeOfKey(k) < 2 * DAY))
}

const byNewest = (a, b) => Date.parse(b.published_at) - Date.parse(a.published_at)

// 새 소식은 나온 지 하루가 안 됐고 아직 안 읽은 소식이다.
// 방금 연 소식(reading)은 읽는 동안 새 소식에 남겨 둔다. 목록으로 돌아가면 지난 소식으로 옮긴다.
export function sorter({ now, read, reading }) {
  const unread = (e) => isRecent(e, now) && !read.has(readKey(e))
  const isNew = (e) => unread(e) || (isRecent(e, now) && reading.has(readKey(e)))
  const split = (events) => ({ new: events.filter(isNew), past: events.filter((e) => !isNew(e)).sort(byNewest) })
  return { unread, isNew, split }
}

// 이 기업이 직접 낸 발표인지. 발표와 공시 주소에 같은 회사 번호가 있으면 본인 발표다.
const ownMatch = (m) => {
  const cik = cikOf(m.evidence[0].url)
  return Boolean(cik) && cik === cikOf(m.evidence[1].url)
}

// 소식 번호마다 관련 기업을 모은다: Map(번호 → { card, firms: [{ ticker, match, own }] })
// 판정을 기다리는 본인 공시도 넣는다. 이때는 match가 없다.
export function linkCompanies(items, events, companies) {
  const links = new Map(
    items.map((card) => [card.event_id, { card, firms: card.matches.map((match) => ({ ticker: match.ticker, match, own: ownMatch(match) })) }]),
  )
  for (const e of events) {
    const ciks = new Set(e.updates.map((u) => cikOf(u.url)).filter(Boolean))
    if (!ciks.size) continue
    for (const { ticker, cik } of companies) {
      if (!cik || !ciks.has(cik)) continue
      const link = links.get(e.id) ?? { card: null, firms: [] }
      if (!link.firms.some((f) => f.ticker === ticker)) links.set(e.id, { ...link, firms: [...link.firms, { ticker, match: null, own: true }] })
    }
  }
  return links
}

const dayOf = (x) => (x.event ? Date.parse(x.event.published_at) : Date.parse(x.firm.match.evidence[0].published_on))

// 기업 하나의 소식. 목록에 없는 소식은 event가 비어 있고 제목과 발표일만 있다.
export function newsOf(links, ticker, eventOf) {
  const found = []
  for (const [id, { card, firms }] of links) {
    const firm = firms.find((f) => f.ticker === ticker)
    if (!firm) continue
    const event = eventOf(id) || null
    if (!event && !firm.match) continue
    found.push({ id, firm, event, title: event?.title_ko ?? card.title_ko })
  }
  return found.sort((a, b) => dayOf(b) - dayOf(a))
}
