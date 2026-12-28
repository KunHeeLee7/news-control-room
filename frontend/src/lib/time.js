const HOUR = 3_600_000
const hoursSince = (at, now) => (now - Date.parse(at)) / HOUR
const korea = (now) => new Date(now + 9 * HOUR) // getUTC...로 읽으면 한국 시각이 된다

export function timeAgo(at, now) {
  const h = hoursSince(at, now)
  if (h < 0.1) return '방금'
  if (h < 1) return `${Math.round(h * 60)}분 전`
  if (h < 24) return `${Math.floor(h)}시간 전`
  return `${Math.floor(h / 24)}일 전`
}

export function clockText(now) {
  const d = korea(now)
  const h = d.getUTCHours()
  const minutes = String(d.getUTCMinutes()).padStart(2, '0')
  return `${d.getUTCMonth() + 1}월 ${d.getUTCDate()}일 ${h < 12 ? '오전' : '오후'} ${h % 12 || 12}:${minutes}`
}

// until시 전까지 쓰는 인사
const GREETINGS = [
  [5, '늦은 밤이에요.'],
  [12, '좋은 아침이에요.'],
  [18, '좋은 오후예요.'],
  [22, '좋은 저녁이에요.'],
  [24, '오늘 밤 소식이에요.'],
]

export const greeting = (now) => GREETINGS.find(([until]) => korea(now).getUTCHours() < until)[1]
