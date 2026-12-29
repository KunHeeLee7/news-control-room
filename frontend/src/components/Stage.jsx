import { useEffect, useLayoutEffect, useRef, useState } from 'react'
import { placeOf } from '../lib/nav'

const LEAVE = { inR: 'outL', inL: 'outR', sink: 'sink' }

// 메인 화면. 화면을 옮기는 동안만 떠나는 화면(gone)을 함께 두고 움직인다.
export default function Stage({ nav, render }) {
  const [{ now, gone }, setShown] = useState({ now: nav, gone: null })
  if (now !== nav) setShown({ now: nav, gone: now })
  const box = useRef(null)

  useEffect(() => {
    if (!gone) return
    const end = setTimeout(() => setShown((s) => (s.now === now ? { now, gone: null } : s)), now.motion === 'rise' ? 760 : 380)
    return () => clearTimeout(end)
  }, [now, gone])

  // 옮긴 화면의 제목으로, 돌아왔으면 눌렀던 버튼으로 포커스를 옮긴다. 돌아온 화면과 목록은 보던 위치를 되살린다.
  // 화살표로 떠난 쪽은 맨 아래에 있었으므로, 뒤로 가기가 아니면 맨 위부터 보여준다.
  const first = useRef(now)
  useLayoutEffect(() => {
    if (first.current === now) return
    first.current = null
    const pane = box.current.querySelector('.pane:not([inert])')
    const place = placeOf(now.path)
    const { view, ticker, id } = now.route
    const list = !ticker && !id
    if (view !== 'chat') pane.querySelector('.in').scrollTop = now.back || (list && !now.turned && !place?.turned) ? (place?.top ?? 0) : 0
    const opener = now.back && place?.opener && pane.querySelector(`[data-f="${CSS.escape(place.opener)}"]`)
    const typing = now.motion === 'rise' && matchMedia('(hover:hover)').matches && pane.querySelector('textarea')
    ;(opener || typing || pane.querySelector('h1') || pane).focus({ preventScroll: true })
  }, [now])

  // 밝기 버튼이 질문창을 가리지 않도록 질문창의 지금 높이를 알려 준다.
  useLayoutEffect(() => {
    const body = box.current.parentElement
    const dock = box.current.querySelector('.pane:not([inert]) .dock')
    const tell = () => body.style.setProperty('--dock', `${dock?.offsetHeight ?? 0}px`)
    tell()
    if (!dock) return
    const watch = new ResizeObserver(tell)
    watch.observe(dock)
    return () => watch.disconnect()
  })

  const pane = ({ path, route }, moving) => (
    <section
      key={path}
      className={['pane', route.id && 'det', moving].filter(Boolean).join(' ')}
      tabIndex={-1}
      inert={Boolean(gone) && path === gone.path}
    >
      {render(route)}
    </section>
  )
  return (
    <main ref={box}>
      {gone && pane(gone, LEAVE[now.motion] ?? 'stay')}
      {pane(now, gone && now.motion !== 'sink' ? now.motion : null)}
    </main>
  )
}
