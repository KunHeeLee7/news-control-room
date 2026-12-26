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

// until시 전까지 쓰는 인사. from시 이후에 들어온 소식을 "밤사이", "오전에" 들어온 것으로 센다.
const GREETINGS = [
  { until: 5, hello: '늦은 밤이에요.', when: '밤사이', from: 22 },
  { until: 9, hello: '좋은 아침이에요.', when: '밤사이', from: 22 },
  { until: 12, hello: '오전 소식을 확인했어요.', when: '오전에', from: 9 },
  { until: 18, hello: '좋은 오후예요.', when: '오후에', from: 12 },
  { until: 22, hello: '좋은 저녁이에요.', when: '저녁에', from: 18 },
  { until: 24, hello: '오늘 밤 소식이에요.', when: '밤에', from: 22 },
]

// fresh는 새 소식(24시간 이내), past는 지난 소식 목록
export function greeting(now, fresh, past) {
  const d = korea(now)
  const h = d.getUTCHours()
  const { hello, when, from } = GREETINGS.find((x) => h < x.until)
  const passed = ((h - from + 24) % 24) + d.getUTCMinutes() / 60
  const justIn = fresh.filter((e) => hoursSince(e.published_at, now) <= passed).length
  const alarm = '새 소식이 들어오면 바로 알려드릴게요.'

  if (justIn) return { hello, headline: `${when} 새 소식이 ${justIn}개 들어왔어요.`, note: alarm }
  if (fresh.length) return { hello, headline: `지금 볼 새 소식은 ${fresh.length}개예요.`, note: alarm }
  return { hello, headline: '새로 들어온 소식은 없어요.', note: past.length ? `${alarm} 지난 소식은 아래에서 볼 수 있어요.` : alarm }
}
