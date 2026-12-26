import { DEMO_TIMES } from '../lib/demo'

// 시안용 버튼. 예시 데이터를 쓸 때만 보인다.
export default function DemoTimes({ current, onPick }) {
  return (
    <div className="demo">
      시안용 · 시간대 바꿔보기
      <div>
        {DEMO_TIMES.map((t) => (
          <button key={t.key} type="button" aria-pressed={t.key === current} onClick={() => onPick(t)}>
            {t.label}
          </button>
        ))}
      </div>
    </div>
  )
}
