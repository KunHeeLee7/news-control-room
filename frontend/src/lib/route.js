// 주소의 # 뒤로 화면을 정한다.
// #home, #home/past, #home/<소식>, #major도 같다. #watch, #watch/<기업>, #watch/<기업>/<소식>, #chat, #chat/<기업>, #chat/<소식>
// #chat/<기업>은 기업 전체에 대한 대화이고, #chat/<기업>/<소식>은 소식 하나와 그 기업에 대한 대화다.
export const VIEW_NAMES = { watch: '관심 기업', home: '전체 소식', major: '주요 소식', chat: '채팅' }
export const GROUP_NAMES = { new: '새 소식', past: '지난 소식' }

const isTicker = (x) => /^[A-Z][A-Z0-9.-]{0,9}$/.test(x)

export function parse(hash) {
  const [view, a, b] = hash.replace(/^#/, '').split('/')
  if (view === 'watch') {
    if (!a) return { view }
    if (isTicker(a)) return b ? { view, ticker: a, id: b } : { view, ticker: a }
    return { view: 'home', id: a } // 예전 주소 #watch/<소식>
  }
  if (view === 'chat') {
    if (!a) return { view }
    if (!isTicker(a)) return { view, room: a }
    return b ? { view, ticker: a, room: b } : { view, ticker: a }
  }
  const list = view === 'major' ? 'major' : 'home'
  return a && a !== 'past' ? { view: list, id: a } : { view: list, group: a ? 'past' : 'new' }
}

export const pathOf = ({ view, group, ticker, id, room }) =>
  [view, ticker, id ?? room ?? (group === 'past' ? 'past' : '')].filter(Boolean).join('/')

const depth = ({ view, ticker, id }) => (view === 'watch' ? (ticker ? 1 : 0) + (id ? 1 : 0) : id ? 1 : 0)

export const start = (hash) => {
  const route = parse(hash)
  const path = pathOf(route)
  return { route, path, motion: null, jump: null, risen: null, lastGroup: route.group ?? 'new', lastList: {}, back: false }
}

// 화면을 옮긴 뒤의 상태. back은 뒤로 가기, from은 다른 메뉴로 건너갈 때 돌아올 곳의 이름이다.
// 더 자세한 화면으로 갈 때만 옆에서 밀려 들어오고, 옆 소식이나 옆 기업으로 갈 때는 그 자리에서 바뀐다.
export function step(old, route, { back = false, from = null } = {}) {
  const path = pathOf(route)
  if (path === old.path) return old
  const here = old.jump?.to === old.path ? old.jump : null
  const jump = back ? (here?.from === path ? here.prev : null) : from ? { to: path, from: old.path, label: from, prev: here } : null
  const rise = !back && Boolean(from) && route.view === 'chat'
  const moved = depth(route) - depth(old.route)
  const same = old.route.view === route.view && !moved
  const motion = rise ? 'rise'
    : back && old.risen === old.path ? 'sink'
    : same ? 'fade'
    : back ? (moved < 0 || (old.route.id && route.id) ? 'inL' : 'fade')
    : moved > 0 || (old.route.id && route.id) ? 'inR' : 'fade'
  return {
    route,
    path,
    motion,
    jump,
    back,
    risen: rise ? path : null,
    lastGroup: route.group ?? old.lastGroup, // 전체 소식과 주요 소식이 함께 쓰는 새 소식·지난 소식 선택
    lastList: route.group ? { ...old.lastList, [route.view]: route.group } : old.lastList,
  }
}
