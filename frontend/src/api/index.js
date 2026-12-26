// 서버와 주고받는 곳. 지금은 예시 데이터를 돌려준다.
// FastAPI가 준비되면 아래 함수들의 안쪽을 fetch로 바꾼다. App.jsx에서 고칠 것은 frontend/README.md에 있다.
// 주고받는 값은 docs/API명세서.md와 같다.
import { MOCK_BRIEFINGS, MOCK_COMPANIES } from './mockBriefings'
import { MOCK_ANSWERS, MOCK_EVENTS, MOCK_KEYWORDS } from './mockEvents'
import { classify, toLists } from '../lib/score'

const MINUTE = 60_000
let known = [] // 지금 시각까지 저장된 소식 전체. 서버의 DB를 대신한다.

// GET /events : 화면에 보일 소식 { checked_at, fresh, past, major }. 지난 소식은 50개, 주요 소식은 10개까지.
// 소식마다 place는 'new'(새 소식), 'past'(지난 소식), 'hidden'(저장만 함). major는 주요 표시
export async function getEvents(now) {
  known = MOCK_EVENTS.filter((e) => Date.parse(e.published_at) <= now).map((e) => classify(e, now))
  return { checked_at: new Date(now).toISOString(), ...toLists(known) }
}

// GET /events/{id} : 소식 하나. 목록에서 빠진 소식도 가져온다. 없으면 null
export async function getEvent(id) {
  return known.find((e) => e.id === id) ?? null
}

// GET /events/new?since= : 마지막 확인 뒤 들어온 새 소식 { checked_at, events }
export async function getNewEvents(since) {
  const events = MOCK_EVENTS.filter((e) => {
    const at = Date.parse(e.published_at)
    return at > since && at <= since + MINUTE && classify(e, at).place !== 'hidden'
  })
  return { checked_at: new Date(since + MINUTE).toISOString(), events }
}

// GET /companies : 고를 수 있는 기업 [{ ticker, name_ko }]
export async function getCompanies() {
  return MOCK_COMPANIES
}

// GET /briefings?tickers= : 고른 기업과 관련된 소식 { checked_at, analysis_status, items }
// 소식마다 고른 기업별 matches가 붙는다: 직접·간접, 이유, 아직 모르는 점, 근거 두 개(발표와 공시)
export async function getBriefings(tickers) {
  const items = MOCK_BRIEFINGS.map((b) => ({ ...b, matches: b.matches.filter((m) => tickers.includes(m.ticker)) }))
  return { checked_at: new Date().toISOString(), analysis_status: 'ready', items: items.filter((b) => b.matches.length) }
}

// POST /ask : { answer, source, event_ids }. event_id가 없으면 화면에 없는 것까지 저장된 뉴스 전체에서 찾는다.
export async function askQuestion({ question, event_id }) {
  const event = known.find((e) => e.id === event_id)
  if (event && question === event.example_question) {
    return { answer: MOCK_ANSWERS[event.id], source: event.updates[0] }
  }
  if (/주가|살까|팔까|매수|매도/.test(question)) {
    return { answer: '수집한 자료에서 근거를 찾을 수 없어요. 주가 예측이나 매매 추천은 하지 않아요.' }
  }
  if (event) return { answer: '아직 AI를 연결하기 전이라 예시 질문에만 답할 수 있어요.' }

  const text = question.toLowerCase()
  const scored = known.map((e) => ({ id: e.id, hits: MOCK_KEYWORDS[e.id].filter((k) => text.includes(k)).length }))
  const best = Math.max(0, ...scored.map((s) => s.hits))
  const event_ids = best ? scored.filter((s) => s.hits === best).map((s) => s.id) : []
  if (!event_ids.length) {
    return { answer: '모아둔 뉴스에서 비슷한 소식을 찾지 못했어요. 회사 이름이나 날짜처럼 기억나는 내용을 더 알려주세요.' }
  }
  return { answer: event_ids.length > 1 ? `비슷한 소식을 ${event_ids.length}개 찾았어요.` : '이 소식인 것 같아요.', event_ids }
}
