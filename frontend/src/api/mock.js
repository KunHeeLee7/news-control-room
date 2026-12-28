// 예시 데이터로 답하는 가짜 서버. 네트워크를 쓰지 않는다. 함수와 돌려주는 값의 모양은 http.js와 같다.
import { MOCK_BRIEFING_EVENT, MOCK_BRIEFINGS, MOCK_COMPANIES, MOCK_COMPANY_ANSWERS } from './mockBriefings'
import { MOCK_ANSWERS, MOCK_EVENTS, MOCK_KEYWORDS } from './mockEvents'
import { classify, toLists } from '../lib/score'

const MINUTE = 60_000
let known = [] // 지금 시각까지 저장된 소식 전체. 서버의 DB를 대신한다.
let clock = Date.now() // 시안용 시계가 가리키는 시각

// GET /events : 화면에 보일 소식 { checked_at, fresh, past, major, sources }. 지난 소식은 50개, 주요 소식은 10개까지.
// 소식마다 place는 'new'(새 소식), 'past'(지난 소식), 'hidden'(저장만 함). major는 주요 표시
export async function getEvents(now) {
  clock = now
  known = MOCK_EVENTS.filter((e) => Date.parse(e.published_at) <= now).map((e) => classify(e, now))
  return { checked_at: new Date(now).toISOString(), ...toLists(known), sources: [] }
}

// GET /events/{id} : 소식 하나. 목록에서 빠진 소식도 가져온다. 없으면 null
export async function getEvent(id) {
  return [...known, MOCK_BRIEFING_EVENT].find((e) => e.id === id) ?? null
}

// GET /events/new?since= : 마지막 확인 뒤 들어온 새 소식 { checked_at, events }
export async function getNewEvents(since) {
  const from = Date.parse(since)
  const events = MOCK_EVENTS.filter((e) => {
    const at = Date.parse(e.published_at)
    return at > from && at <= from + MINUTE && classify(e, at).place !== 'hidden'
  })
  return { checked_at: new Date(from + MINUTE).toISOString(), events }
}

// GET /companies : 고를 수 있는 기업 [{ ticker, name_ko }]
export async function getCompanies() {
  return MOCK_COMPANIES
}

// GET /briefings?tickers= : 고른 기업과 관련된 소식 { checked_at, analysis_status, items }
// 소식마다 고른 기업별 matches가 붙는다: 직접·간접, 이유, 아직 모르는 점, 근거 두 개(발표와 공시)
export async function getBriefings(tickers) {
  const items = MOCK_BRIEFINGS.map((b) => ({ ...b, matches: b.matches.filter((m) => tickers.includes(m.ticker)) }))
  return { checked_at: new Date(clock).toISOString(), analysis_status: 'ready', items: items.filter((b) => b.matches.length) }
}

const TRADING = /주가|살까|팔까|매수|매도/
const WHOLE_QUESTION = '요즘 어떤 일이 있었어?'
const NO_AI = '아직 AI를 연결하기 전이라 예시 질문에만 답할 수 있어요.'

// POST /ask : { answer, source, event_ids }. event_id가 없으면 화면에 없는 것까지 저장된 뉴스 전체에서 찾는다.
// ticker가 있으면 기업 질문이다: { event_id, revision, ticker, answer_status, answer, evidence }
export async function askQuestion({ question, event_id, ticker, history }) {
  if (ticker && !event_id) {
    const held = (answer) => ({ ticker, answer_status: 'insufficient_evidence', answer, event_ids: [] })
    if (TRADING.test(question)) return held('매매 추천과 주가 예측은 제공하지 않아요.')
    if (question !== WHOLE_QUESTION) return held(NO_AI)
    const event_ids = MOCK_BRIEFINGS.filter((b) => b.matches.some((m) => m.ticker === ticker)).map((b) => b.event_id)
    return { answer: event_ids.length ? '이 기업과 관련된 소식을 찾았어요.' : '이 기업의 소식을 아직 찾지 못했어요.', event_ids }
  }
  if (ticker) return askCompany({ question, event_id, ticker, history })
  const event = await getEvent(event_id)
  if (event && question === event.example_question) {
    return { answer: MOCK_ANSWERS[event.id], source: event.updates[0] }
  }
  if (TRADING.test(question)) {
    return { answer: '수집한 자료에서 근거를 찾을 수 없어요. 주가 예측이나 매매 추천은 하지 않아요.' }
  }
  if (event) return { answer: NO_AI }

  const text = question.toLowerCase()
  const scored = known.map((e) => ({ id: e.id, hits: MOCK_KEYWORDS[e.id].filter((k) => text.includes(k)).length }))
  const best = Math.max(0, ...scored.map((s) => s.hits))
  const event_ids = best ? scored.filter((s) => s.hits === best).map((s) => s.id) : []
  if (!event_ids.length) {
    return { answer: '모아둔 뉴스에서 비슷한 소식을 찾지 못했어요. 회사 이름이나 날짜처럼 기억나는 내용을 더 알려주세요.' }
  }
  return { answer: event_ids.length > 1 ? `비슷한 소식을 ${event_ids.length}개 찾았어요.` : '이 소식인 것 같아요.', event_ids }
}

// 꼬리 질문은 앞에서 답을 받은 대화(history)에서만 답한다.
function askCompany({ question, event_id, ticker, history }) {
  const { revision, matches } = MOCK_BRIEFINGS.find((b) => b.event_id === event_id)
  const { evidence, unknown_ko } = matches.find((m) => m.ticker === ticker)
  const followUp = history.length > 0 && question === '그럼 더 확인할 점은?'
  const answer = followUp ? unknown_ko : MOCK_COMPANY_ANSWERS[question]
  const scope = { event_id, revision, ticker }
  if (answer) return { ...scope, answer_status: 'answered', answer, evidence }
  const held = TRADING.test(question) ? '매매 추천과 주가 예측은 제공하지 않아요.' : NO_AI
  return { ...scope, answer_status: 'insufficient_evidence', answer: held, evidence: [] }
}
