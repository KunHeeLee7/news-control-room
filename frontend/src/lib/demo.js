// 시안용 시계. 예시 데이터를 쓸 때만 필요하다. 서버 모드에서는 서버가 준 시각을 쓴다.
const at = (s) => Date.parse(`${s}+09:00`)

export const DEMO_TIMES = [
  { key: 'am7', label: '아침 7시', now: at('2026-12-24T07:00') },
  { key: 'am10', label: '오전 10시', now: at('2026-12-24T10:00') },
  { key: 'pm3', label: '오후 3시', now: at('2026-12-24T15:00') },
  { key: 'night', label: '밤 10시 29분', now: at('2026-12-23T22:29'), newsAfter: 2500 },
]
export const DEMO_AFTER_NEWS = at('2026-12-23T22:31')
