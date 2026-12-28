import { readJson, writeJson } from './storage.js'
import { evidenceKey } from './watchlist.js'

// 같은 사건이라도 일반 질문과 회사별 공시 질문은 서로 다른 방에 둔다.
export const chatPath = (eventId, ticker) => ['chat', ticker, eventId].filter(Boolean).join('/')

// 기업만 고르면 그 기업 전체에 대한 질문이다. 소식도 고르면 근거가 확인된 관련만 묻는다.
export function questionTarget(eventId, ticker, match) {
  if (!ticker) return eventId ? { event_id: eventId } : {}
  if (!eventId) return { ticker }
  if ( match?.ticker !== ticker || !evidenceKey(match.evidence)) return null
  return { event_id: eventId, ticker }
}
export const companyKey = ({ event_id, revision }, ticker) => [event_id, revision, ticker].join('/')

export const hasSource = (m) => !m.archived && Boolean(['general', 'chat'].includes(m.basis) || m.source || m.event_ids?.length || m.evidence?.length || m.extra_evidence?.length)

// 다음 질문과 함께 보낼 최근 문답 6개. 자료에서 답을 못 찾은 질문(none)도 주제가 이어지게 넣고, 거절과 실패는 뺀다.
// 숨긴 답(old)이 있으면 그 뒤의 문답만 보낸다. 서버가 모르는 문답이 섞이면 대화를 모두 버리기 때문이다.
export const historyOf = (talk) =>
  talk
    .slice(talk.findLastIndex((m) => m.old) + 1)
    .filter((m) => hasSource(m) || (!m.archived && m.basis === 'none' && m.answer))
    .slice(-6)
    .map(({ question, answer }) => ({ question, answer }))

// 답을 받은 뒤 이어서 물어볼 만한 질문. 이미 물은 것은 뺀다.
// 예시 답변(예시 모드와 데모 서버)은 정해진 질문 하나에만 답할 수 있다.
export function nextQuestions(talk, name, demo, whole) {
  if (!talk.some(hasSource)) return []
  const fixed = demo || talk.some((m) => m.answer?.startsWith('[예시]'))
  const all = whole
    ? (demo ? [] : ['쉽게 한 문장으로 말해줘', '공시에 적힌 가장 큰 위험은 뭐야?', '무슨 사업으로 돈을 벌어?'])
    : fixed
    ? ['그럼 더 확인할 점은?']
    : ['쉽게 한 문장으로 말해줘', `${name} 공시에는 뭐라고 적혀 있어?`, '다른 회사도 나와?']
  return all.filter((q) => !talk.some((m) => m.question === q))
}

// 답이 실제로 인용한 근거만 보여준다. 이 값이 없는 예전 대화는 둘 다 보여준다.
export const sourcesOf = (m) => m.used_sources ? m.evidence.filter((e) => m.used_sources.includes(e.kind)) : (m.evidence ?? [])

// 기업 질문에 온 답을 확인한다. 물어본 소식·버전·기업의 답이 아니거나 근거 두 개가 없으면 보여주지 않는다.
export function checkAnswer(reply, key, expectedEvidence) {
  if (companyKey(reply, reply.ticker) !== key) {
    return { stale: true, error: '그사이 소식이 바뀌었어요. 새로 불러온 뒤 다시 물어봐 주세요.' }
  }
  if (reply.answer_status === 'insufficient_evidence') {
    return Array.isArray(reply.evidence) && !reply.evidence.length ? reply : { error: '답변을 확인하지 못했어요.' }
  }
  // 자료에 답이 없어 일반 지식으로 답했으면 근거가 없는 것이 맞다. 화면에 따로 표시한다.
  if (reply.answer_status === 'answered' && ['general', 'chat'].includes(reply.basis)) return reply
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
  const { scope } = talk.find((m) => m.id === id)
  return talk.map((m) => {
    if (m.id === id) return { ...m, ...reply, draft: undefined, waiting: false }
    return reply.historyReset && m.id < id && m.scope === scope ? { ...m, archived: true } : m
  })
}

// 무엇에 대해 물었는지. match는 기업 공시까지 함께 볼 때만 준다. 카드의 버전이나 근거가 바뀌면 값도 바뀐다.
export const scopeOf = ({ card, match, event }) =>
  match ? [companyKey(card, match.ticker), evidenceKey(match.evidence)].join('|') : event ? `event|${event.published_at}` : 'all'

// 소식이나 근거가 바뀐 뒤에는 이전 답을 보여주지 않는다. 질문은 남겨 다시 물을 수 있게 한다.
export function hideOld(talk, isOld) {
  return talk.map((m) => {
    if (m.draft && isOld(m)) return { ...m, draft: undefined }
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
  writeJson(KEY, Object.fromEntries(Object.entries(talks).map(([room, talk]) => [
    room, talk.slice(-MAX).map((m) => ({ ...m, draft: undefined })), // 쓰다 만 답은 남기지 않는다
  ])))
