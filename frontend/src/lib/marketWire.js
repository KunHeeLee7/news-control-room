const journal = /^https:\/\/www\.(insurancejournal|claimsjournal)\.com\/(news\/(?:(?:international|midwest|national|southeast|east|southcentral|west)\/)?|uncategorized\/)(\d{4}\/\d{2}\/\d{2})\/\d+\.htm$/
const story = /^https:\/\/capitaldatawire\.com\/stories\/[A-Za-z0-9][A-Za-z0-9_-]*\/?$/
export const publishers = new Map([
  ['cdw', 'Capital Data Wire'],
  ['insurance_journal', 'Insurance Journal'],
  ['claims_journal', 'Claims Journal'],
])

// The hosted screen uses its existing HTTPS backend. Keep the local preview opt-in.
export function wireEndpoint(origin, api, flag) {
  if (!api || flag === '0') return null
  if (api === '/' && flag === '1' && /^https?:\/\/(localhost|127\.0\.0\.1)(:\d+)?$/.test(origin)) {
    return '/rss/home'
  }
  if (origin !== 'https://news-control-room.vercel.app') return null
  try {
    const url = new URL(api)
    if (url.protocol !== 'https:' || url.username || url.password || url.search || url.hash) return null
    return url.href.replace(/\/+$/, '') + '/rss/home'
  } catch {
    return null
  }
}

export function validLink(key, url) {
  if (!publishers.has(key) || typeof url !== 'string' || url.trim() !== url) return false
  if (key === 'cdw') return story.test(url)
  const match = journal.exec(url)
  if (!match || match[1] !== key.replace('_', '')) return false
  if (match[2] === 'uncategorized/' && key !== 'claims_journal') return false
  const day = match[3].replaceAll('/', '-')
  return !day.startsWith('0000') && Number.isFinite(Date.parse(day)) &&
    new Date(day).toISOString().slice(0, 10) === day
}

// Only extract text and checked attributes. Never mount markup supplied by the feed.
export function parseHome(html) {
  const doc = new DOMParser().parseFromString(html, 'text/html')
  const root = doc.querySelector('body > section')
  if (!root) throw new Error('No news section')
  const sources = [...root.querySelectorAll('ul > li')].map(el => ({
    key: el.dataset.key, publisher: el.textContent, status: el.dataset.status,
    checked: el.dataset.checkedAt, success: el.dataset.successAt, next: el.dataset.nextAt,
    latest: el.dataset.latestPublishedAt,
  }))
  const groups = [...root.querySelectorAll('article')].map(article =>
    [...article.querySelectorAll('a')].map(link => ({
      key: link.dataset.key, publisher: link.querySelector('b')?.textContent,
      url: link.getAttribute('href'), title: link.querySelector('span')?.textContent,
      published: link.querySelector('time')?.getAttribute('datetime'), received: link.dataset.received,
      saved: link.dataset.saved, revision: Number(link.dataset.revision), author: link.dataset.author,
    })))
  const { checked, articles, overlap, candidates } = root.dataset
  return { sources, groups, checked, articles: Number(articles), overlap: Number(overlap), total: Number(candidates) }
}

const states = new Set(['checking', 'waiting', 'ok', 'partial', 'failed', 'stale'])
export function validateWire(data) {
  const now = Date.parse(data?.checked)
  if (!Number.isFinite(now) || !Array.isArray(data?.groups) || !Array.isArray(data.sources) ||
      data.total !== data.groups.length || data.articles !== data.total + data.overlap) return false
  const sources = new Set()
  for (const s of data.sources) {
    if (!s || !publishers.has(s.key) || s.publisher !== publishers.get(s.key) ||
        sources.has(s.key) || !states.has(s.status)) return false
    sources.add(s.key)
  }
  const urls = new Set()
  let previous = now
  for (const group of data.groups) {
    if (!Array.isArray(group) || !group.length) return false
    const keys = new Set()
    let first = -Infinity
    for (const item of group) {
      const published = Date.parse(item?.published)
      const received = Date.parse(item?.received)
      if (!item || !sources.has(item.key) || keys.has(item.key) ||
          publishers.get(item.key) !== item.publisher || !validLink(item.key, item.url) ||
          urls.has(item.url) || typeof item.title !== 'string' || !item.title.trim() ||
          item.author !== (item.key === 'cdw' ? 'ai' : 'unknown') ||
          !Number.isSafeInteger(item.revision) || item.revision < 1 ||
          !(now - 86400000 < published && published <= received && received <= now)) return false
      if (!keys.size) first = published
      if (published < first) return false
      keys.add(item.key)
      urls.add(item.url)
    }
    if (first > previous) return false
    previous = first
  }
  return urls.size === data.articles
}

export function filterGroups(groups, filter) {
  if (filter === 'all') return groups
  if (filter === 'shared') return groups.filter(g => g.length > 1)
  return groups.filter(g => g.some(r => r.key === filter))
}

export function wireNotice(data, offline) {
  if (offline) return '언론 보도에 연결할 수 없어요. 잠시 후 다시 확인할게요.'
  if (!data) return '언론 보도를 확인하고 있어요.'
  if (!data.sources.length) return '언론 보도 수집이 꺼져 있어요.'
  const issues = data.sources.filter(s => ['failed', 'partial', 'stale'].includes(s.status))
  if (issues.length) return issues.map(s => s.publisher).join(', ') + ' 수집에 문제가 있어요. 매체별 수신 상태를 확인하세요.'
  if (data.sources.some(s => s.status === 'waiting')) return '일부 매체는 다음 수신을 기다리고 있어요.'
  if (data.sources.some(s => s.status === 'checking')) return '언론 보도를 확인하고 있어요.'
  return data.total ? '' : '최근 24시간에 발행된 보도가 없어요.'
}

// One in-flight request per mounted home. Hidden tabs do not keep polling.
export function watchWire(read, publish, page = document, interval = 45000) {
  let timer, active
  function stop() {
    clearTimeout(timer)
    active?.abort()
  }
  async function refresh() {
    stop()
    if (page.hidden) return
    const current = new AbortController()
    active = current
    try {
      const data = await read(AbortSignal.any([current.signal, AbortSignal.timeout(10000)]))
      if (!validateWire(data)) throw new Error('RSS format')
      if (!current.signal.aborted) publish(data)
    } catch {
      if (!current.signal.aborted) publish(null)
    } finally {
      if (!current.signal.aborted) timer = setTimeout(refresh, interval)
    }
  }
  page.addEventListener('visibilitychange', refresh)
  refresh()
  return () => {
    stop()
    page.removeEventListener('visibilitychange', refresh)
  }
}
