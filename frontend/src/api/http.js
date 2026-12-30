// FastAPI 서버와 주고받는다. 접속하지 못하거나 서버가 실패로 답하면 오류를 던진다.
// 서버가 답한 실패에는 status와 서버의 안내 문장(detail)이 붙는다.
const BASE = import.meta.env?.VITE_API_URL?.replace(/\/+$/, '') ?? ''

async function request(path) {
  const res = await fetch(BASE + path, { signal: AbortSignal.timeout(10_000) })
  if (!res.ok) {
    const reply = await res.json().catch(() => null)
    throw Object.assign(new Error(`서버 응답 ${res.status}`), { status: res.status, detail: reply?.detail })
  }
  return res.json()
}

export const getEvents = () => request('/events')

export async function getWireNews(endpoint, signal) {
  const res = await fetch(endpoint, {
    signal, mode: endpoint === '/rss/home' ? 'same-origin' : 'cors',
    credentials: 'omit', cache: 'no-store', redirect: 'error', headers: { Accept: 'text/html' },
  })
  if (!res.ok || !res.headers.get('content-type')?.startsWith('text/html')) throw new Error('RSS unavailable')
  return res.text()
}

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

// 답을 쓰는 대로 받는다. 한 줄에 JSON 하나씩 오고, 앞의 줄은 지금까지 쓴 답(text), 마지막 줄은 확인을 마친 결과(status)다.
// 자료를 찾고 답을 만드느라 오래 걸릴 수 있어 100초까지 기다린다.
export async function askQuestion(body, onText) {
  const post = (path, data) => fetch(BASE + path, {
    signal: AbortSignal.timeout(100_000),
    method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(data),
  })
  const res = await post('/ask/stream', body)
  let last = { status: res.status, detail: null }
  // 화면과 서버는 따로 배포한다. 예전 서버에는 이 주소가 없으므로 한 번에 받는 주소로 다시 묻는다.
  // 없는 소식은 200으로 와서 마지막 줄에 404가 적히므로 섞이지 않는다. 예전 서버는 이전 문답을 3개까지만 받는다.
  if (res.status === 404 || res.status === 405) {
    const old = await post('/ask', { ...body, history: body.history?.slice(-3) })
    const reply = await old.json().catch(() => null)
    last = { status: old.status, detail: reply?.detail, result: reply, history_reset: old.headers.get('X-Chat-History') === 'reset' }
  } else if (!res.ok) last.detail = (await res.json().catch(() => null))?.detail
  else {
    last = null
    const read = (line) => {
      if (!line.trim()) return
      const data = JSON.parse(line)
      if (data.status) last = data
      else if (typeof data.text === 'string') onText?.(data.text)
    }
    const reader = res.body.pipeThrough(new TextDecoderStream()).getReader()
    let rest = ''
    for (let part = await reader.read(); !part.done; part = await reader.read()) {
      const lines = (rest + part.value).split('\n')
      rest = lines.pop()
      lines.forEach(read)
    }
    read(rest)
    if (!last) throw new Error('답이 중간에 끊겼어요')
  }
  const historyReset = Boolean(body.history?.length && last.history_reset)
  if (last.status !== 200) {
    throw Object.assign(new Error(`서버 응답 ${last.status}`), { status: last.status, detail: last.detail, historyReset })
  }
  return historyReset ? { ...last.result, historyReset } : last.result
}
