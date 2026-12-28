import { readJson, writeJson } from './storage.js'
import { evidenceKey } from './watchlist.js'

// 같은 사건이라도 일반 질문과 회사별 공시 질문은 서로 다른 방에 둔다.
export const chatPath = (eventId, ticker) => ['chat', ticker, eventId].filter(Boolean).join('/')

// 기업 질문을 일반 질문으로 바꾸거나 사건 없이 서버에 보내지 않는다.
export function questionTarget(eventId, ticker, match) {
  if (!ticker) return eventId ? { event_id: eventId } : {}
  if (!eventId || match?.ticker !== ticker || !evidenceKey(match.evidence)) return null
  return { event_id: eventId, ticker }
}
export const companyKey = ({ event_id, revision }, ticker) => [event_id, revision, ticker].join('/')

export const hasSource = (m) => !m.archived && Boolean(m.source || m.event_ids?.length || m.evidence?.length)

// 다음 질문과 함께 보낼 최근 문답 3개. 출처가 있는 답만 넣고 보류와 실패는 뺀다.
export const historyOf = (talk) =>
  talk
    .filter(hasSource)
    .slice(-3)
    .map(({ question, answer }) => ({ question, answer }))

// 기업 질문에 온 답을 확인한다. 물어본 소식·버전·기업의 답이 아니거나 근거 두 개가 없으면 보여주지 않는다.
export function checkAnswer(reply, key, expectedEvidence) {
  if (companyKey(reply, reply.ticker) !== key) {
    return { stale: true, error: '그사이 소식이 바뀌었어요. 새로 불러온 뒤 다시 물어봐 주세요.' }
  }
  if (reply.answer_status === 'insufficient_evidence') {
    return Array.isArray(reply.evidence) && !reply.evidence.length ? reply : { error: '답변을 확인하지 못했어요.' }
  }
  const actual = evidenceKey(reply.evidence)
  if (reply.answer_status !== 'answered' || !actual) return { error: '답변의 근거를 확인하지 못했어요.' }
  if (actual !== expectedEvidence) {
    return { stale: true, error: '카드와 답변의 근거가 달라요. 소식을 다시 불러온 뒤 질문해 주세요.' }
  }
  return reply
}

// 서버가 보낸 임의의 detail이나 예외 메시지를 화면에 복사하지 않는다.
const BUSY = 'AI 서버에 요청이 많아요. 잠시 후 다시 시도해 주세요.'
const SAFE_MESSAGES = new Set([
  BUSY,
  '이 서버의 AI 질문 한도를 다 썼어요. 한도가 초기화된 뒤 다시 시도해 주세요.',
  '지금은 공시를 조회할 수 없어요. 잠시 후 다시 시도해 주세요.',
  '뉴스를 불러올 수 없어요. 잠시 후 다시 시도해 주세요.',
  '지금은 답변을 생성할 수 없어요. 잠시 후 다시 시도해 주세요.',
])

export function askFailure(e, target = {}) {
  let error = '답변을 가져오지 못했어요. 잠시 후 다시 시도해 주세요.'
  if (e.status === 503 && SAFE_MESSAGES.has(e.detail)) error = e.detail
  else if (e.status === 429) error = BUSY
  else if (e.status === 404) error = '소식을 찾을 수 없어요. 목록을 새로 확인해 주세요.'
  else if (e.status === 422 && target.ticker && !target.event_id) error = '기업 전체에 대한 질문은 아직 서버가 받지 못해요. 기업의 소식을 하나 열어 물어봐 주세요.'
  else if (e.status === 422) error = '질문 내용과 선택한 기업을 확인한 뒤 새로 질문해 주세요.'
  else if (e.name === 'TimeoutError') error = '답변이 오래 걸려요. 잠시 후 다시 시도해 주세요.'
  else if (e.name === 'TypeError') error = '서버에 연결할 수 없어요. 연결을 확인한 뒤 다시 시도해 주세요.'
  return { error, historyReset: e.historyReset === true, needsChange: e.status === 404 || e.status === 422 }
}

// 새 대화가 시작돼도 화면의 이전 문답은 남긴다. 바뀐 기업·판으로 이전 응답이 넘어가면 안 된다.
export function finishTalk(talk, id, reply) {
  if (!talk?.some((m) => m.id === id && m.waiting)) return talk
  const { scope } = talk.find((m) => m.id === id)
  return talk.map((m) => {
    if (m.id === id) return { ...m, ...reply, waiting: false }
    return reply.historyReset && m.id < id && m.scope === scope ? { ...m, archived: true } : m
  })
}

// 무엇에 대해 물었는지. match는 기업 공시까지 함께 볼 때만 준다. 카드의 버전이나 근거가 바뀌면 값도 바뀐다.
export const scopeOf = ({ card, match, event }) =>
  match ? [companyKey(card, match.ticker), evidenceKey(match.evidence)].join('|') : event ? `event|${event.published_at}` : 'all'

// 소식이나 근거가 바뀐 뒤에는 이전 답을 보여주지 않는다. 질문은 남겨 다시 물을 수 있게 한다.
export function hideOld(talk, isOld) {
  return talk.map((m) => {
    if ((!m.answer && !m.stale) || !isOld(m)) return m
    const { id, question, scope, ticker, title } = m
    return { id, question, scope, ticker, title, old: true, error: m.stale ? '그사이 내용이 바뀌어 답을 받지 못했어요.' : '그사이 소식이나 근거가 바뀌어 이전 답은 숨겼어요.' }
  })
}

const KEY = import.meta.env?.VITE_API_URL ? 'talks-server' : 'talks'
const MAX = 40 // 채팅방마다 남겨 두는 문답 수

// 지난번에 나눈 대화. 답을 기다리다 화면을 닫은 질문은 저절로 다시 묻지 않는다.
export function loadTalks() {
  const saved = readJson(KEY)
  if (!saved || typeof saved !== 'object') return {}
  return Object.fromEntries(
    Object.entries(saved)
      .filter(([, talk]) => Array.isArray(talk))
      .map(([room, talk]) => [
        room,
        talk
          .filter((m) => Number.isSafeInteger(m?.id) && typeof m.question === 'string')
          .map((m) => (m.waiting ? { ...m, waiting: false, error: '답을 받기 전에 화면이 닫혔어요.' } : m)),
      ])
      .filter(([, talk]) => talk.length),
  )
}

export const isTalksKey = (key) => key === KEY

export const saveTalks = (talks) =>
  writeJson(KEY, Object.fromEntries(Object.entries(talks).map(([room, talk]) => [room, talk.slice(-MAX)])))
