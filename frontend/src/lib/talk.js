import { evidenceKey } from './watchlist.js'

// 대화는 key마다 따로 쌓는다. 전체 채팅은 'chat', 소식 하나는 'pce', 관심 기업 소식은 'pce/1/NVDA'(소식/버전/기업)다.
export const companyKey = ({ event_id, revision }, ticker) => [event_id, revision, ticker].join('/')

export const hasSource = (m) => !m.archived && Boolean(m.source || m.event_ids?.length || m.evidence?.length)

// 다음 질문과 함께 보낼 최근 문답 3개. 출처가 있는 답만 넣고 보류와 실패는 뺀다.
export const historyOf = (talk) =>
  talk
    .filter(hasSource)
    .slice(-3)
    .map(({ question, answer }) => ({ question, answer }))

// 보던 소식이나 근거가 바뀌면 답은 버린다. 답을 받지 못한 질문만 남겨 다시 물을 수 있게 한다.
export const unanswered = (talk) =>
  talk
    .filter((m) => !m.answer)
    .map(({ id, question }) => ({ id, question, error: '내용이 바뀌어 답을 받지 못했어요.' }))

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

export function askFailure(e) {
  let error = '답변을 가져오지 못했어요. 잠시 후 다시 시도해 주세요.'
  if (e.status === 503 && SAFE_MESSAGES.has(e.detail)) error = e.detail
  else if (e.status === 429) error = BUSY
  else if (e.status === 404) error = '소식을 찾을 수 없어요. 목록을 새로 확인해 주세요.'
  else if (e.status === 422) error = '질문 내용과 선택한 기업을 확인한 뒤 새로 질문해 주세요.'
  else if (e.name === 'TimeoutError') error = '답변이 오래 걸려요. 잠시 후 다시 시도해 주세요.'
  else if (e.name === 'TypeError') error = '서버에 연결할 수 없어요. 연결을 확인한 뒤 다시 시도해 주세요.'
  return { error, historyReset: e.historyReset === true, needsChange: e.status === 404 || e.status === 422 }
}

// 새 대화가 시작돼도 화면의 이전 문답은 남긴다. 바뀐 기업·판으로 이전 응답이 넘어가면 안 된다.
export function finishTalk(talk, id, reply) {
  if (!talk?.some((m) => m.id === id && m.waiting)) return talk
  return talk.map((m) => {
    if (m.id === id) return { ...m, ...reply, waiting: false }
    return reply.historyReset && m.id < id ? { ...m, archived: true } : m
  })
}
