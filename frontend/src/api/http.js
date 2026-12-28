// FastAPI 서버와 주고받는다. 접속하지 못하거나 서버가 실패로 답하면 오류를 던진다.
// 서버가 답한 실패에는 status와 서버의 안내 문장(detail)이 붙는다.
const BASE = import.meta.env?.VITE_API_URL?.replace(/\/+$/, '') ?? ''

async function request(path, { body, seconds = 10 } = {}) {
  const res = await fetch(BASE + path, {
    signal: AbortSignal.timeout(seconds * 1000),
    ...(body && { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(body) }),
  })
  const reset = body?.history?.length && res.headers.get('X-Chat-History') === 'reset'
  if (!res.ok) {
    const reply = await res.json().catch(() => null)
    throw Object.assign(new Error(`서버 응답 ${res.status}`), {
      status: res.status, detail: reply?.detail, historyReset: Boolean(reset),
    })
  }
  const result = await res.json()
  return reset ? { ...result, historyReset: true } : result
}

export const getEvents = () => request('/events')

// 없는 소식(404)은 null. 접속 실패와 구분한다.
export const getEvent = (id, { includeRevision = false } = {}) =>
  request(`/events/${encodeURIComponent(id)}${includeRevision ? '?include_revision=true' : ''}`).catch((e) => {
    if (e.status === 404) return null
    throw e
  })

// since는 서버가 준 checked_at을 그대로 보낸다. 시간대의 +는 %2B로 바꿔야 서버가 읽는다.
export const getNewEvents = (since) => request(`/events/new?since=${encodeURIComponent(since)}`)

export const getCompanies = () => request('/companies')

export const getBriefings = (tickers) => request(`/briefings?tickers=${tickers.map(encodeURIComponent).join()}`)

export const askQuestion = (body) => request('/ask', { body, seconds: 60 }) // 답변 생성은 오래 걸릴 수 있다
