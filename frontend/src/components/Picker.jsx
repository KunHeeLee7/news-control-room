import { useEffect, useRef } from 'react'
import { useData } from '../lib/data'
import { nameOf } from '../lib/watchlist'
import { DownIcon } from './Icons'

const USE = {
  watch: '고른 기업이 이 화면에 카드로 나와요.',
  chat: '고른 기업마다 채팅방이 생겨요.',
}

// 관심 기업 고르기. 어느 화면에서나 오른쪽 위에 있다. 고를 수 있는 기업은 서버가 준 만큼 나온다.
export default function Picker({ view, open, onOpen }) {
  const { companies, companiesReady, companiesFailed, retryWatch, picked, pick } = useData()
  const box = useRef(null)

  useEffect(() => {
    if (!open) return
    const away = (e) => !box.current.contains(e.target) && onOpen(false)
    document.addEventListener('pointerdown', away)
    return () => document.removeEventListener('pointerdown', away)
  }, [open, onOpen])

  const names = picked.length > 2 ? `${nameOf(companies, picked[0])} 외 ${picked.length - 1}곳` : picked.map((t) => nameOf(companies, t)).join(', ')
  return (
    <div className="picker" ref={box}>
      <button type="button" className="pbtn" data-f="pop" aria-expanded={open} onClick={() => onOpen(!open)}>
        <span>관심 기업</span>
        <b>{names || (companiesFailed ? '불러오지 못했어요' : companiesReady ? '골라 보세요' : '불러오는 중')}</b>
        <span className="few">{picked.length}</span>
        <DownIcon />
      </button>
      {open && (
        <div className="pop opening" role="group" aria-label="관심 기업 고르기">
          <p>
            {companies.length ? (USE[view] ?? '소식은 모두 보여드리고, 고른 기업을 카드 아래에 먼저 표시해요.')
              : companiesFailed ? '기업 목록을 불러오지 못했어요.'
              : companiesReady ? '아직 고를 수 있는 기업이 없어요. 기업 자료가 준비되면 나타나요.'
              : '기업 목록을 불러오고 있어요…'}
          </p>
          {companiesFailed && <button type="button" className="line" onClick={retryWatch}>다시 시도</button>}
          {companies.map((c) => (
            <label key={c.ticker}>
              <input type="checkbox" checked={picked.includes(c.ticker)} onChange={(e) => pick(c.ticker, e.target.checked)} />
              {c.name_ko}
              <small>{c.ticker}</small>
            </label>
          ))}
        </div>
      )}
    </div>
  )
}
