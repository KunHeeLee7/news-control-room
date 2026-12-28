// 예시 소식을 나누는 기준. 서버 모드에서는 서버가 나눈 값을 그대로 쓴다.
const DAY = 24 * 3_600_000

const byNewest = (a, b) => Date.parse(b.published_at) - Date.parse(a.published_at)
const byWeight = (a, b) => b.major - a.major || b.buzz - a.buzz || byNewest(a, b)

export function classify(event, now) {
  const isRecent = now - Date.parse(event.published_at) < DAY
  return {
    ...event,
    // 중요도 1~2점은 저장만 한다. 나머지는 24시간을 기준으로 새 소식과 지난 소식으로 나눈다.
    place: event.importance < 3 ? 'hidden' : isRecent ? 'new' : 'past',
    // 주요 소식: 시장 전체에 영향을 주고(4점 이상), 공식 발표이거나 서로 다른 기사가 2건 이상(0.5 이상)
    major: event.importance >= 4 && event.reliability >= 0.5,
  }
}

// 화면에 보여줄 개수. 넘친 소식도 지우지 않으며, 전체 채팅에서 찾을 수 있다.
const MAX_PAST = 50
const MAX_MAJOR = 10

export function toLists(events) {
  const shown = events.filter((e) => e.place !== 'hidden').sort(byNewest)
  return {
    fresh: shown.filter((e) => e.place === 'new').sort(byWeight), // 주요 소식, 화제성 높은 순
    past: shown.filter((e) => e.place === 'past').slice(0, MAX_PAST), // 최근 순
    major: shown.filter((e) => e.major).slice(0, MAX_MAJOR), // 새 소식과 지난 소식을 합쳐 최근 10개
  }
}
