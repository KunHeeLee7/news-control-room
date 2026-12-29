// 주소의 # 뒤로 화면을 정한다.
// #home, #home/past, #home/past/<쪽>, #home/<소식>, #major도 같다. #watch, #watch/<기업>, #watch/<기업>/<소식>, #chat, #chat/<기업>, #chat/<소식>
// #chat/<기업>은 기업 전체에 대한 대화이고, #chat/<기업>/<소식>은 소식 하나와 그 기업에 대한 대화다.
export const VIEW_NAMES = { watch: '관심 기업', home: '전체 소식', major: '주요 소식', chat: '채팅' }
export const GROUP_NAMES = { new: '새 소식', past: '지난 소식' }

// 지난 소식은 한 쪽에 10개씩 보여준다. 쪽은 1부터 세고, 없는 쪽을 열면 가장 가까운 쪽을 보여준다.
export const PAGE = 10
export const pastPath = (view, page = 1) => (page > 1 ? `${view}/past/${page}` : `${view}/past`)
export const pageAt = (list, id) => Math.floor(Math.max(0, list.findIndex((e) => e.id === id)) / PAGE) + 1
export function pageOf(list, wanted = 1) {
  const pages = Math.max(1, Math.ceil(list.length / PAGE))
  const page = Math.min(Math.max(1, wanted), pages)
  return { page, pages, items: list.slice((page - 1) * PAGE, page * PAGE) }
}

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
  if (a && a !== 'past') return { view: list, id: a }
  if (!a) return { view: list, group: 'new' }
  return /^[1-9]\d{0,5}$/.test(b) && b !== '1' ? { view: list, group: 'past', page: Number(b) } : { view: list, group: 'past' }
}

export const pathOf = ({ view, group, page, ticker, id, room }) =>
  (group === 'past' ? pastPath(view, page) : [view, ticker, id ?? room].filter(Boolean).join('/'))

const depth = ({ view, ticker, id }) => (view === 'watch' ? (ticker ? 1 : 0) + (id ? 1 : 0) : id ? 1 : 0)

export const start = (hash) => {
  const route = parse(hash)
  const path = pathOf(route)
  return { route, path, motion: null, jump: null, risen: null, lastGroup: route.group ?? 'new', lastList: route.group ? { [route.view]: path } : {}, back: false, turned: false }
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
  // 지난 소식의 쪽을 넘길 때. 이때는 보던 위치를 되살리지 않고 맨 위부터 보여준다.
  const turned = !back && same && old.route.group === 'past' && route.group === 'past'
  const motion = turned ? ((route.page ?? 1) > (old.route.page ?? 1) ? 'inR' : 'inL')
    : rise ? 'rise'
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
    turned,
    risen: rise ? path : null,
    lastGroup: route.group ?? old.lastGroup, // 전체 소식과 주요 소식이 함께 쓰는 새 소식·지난 소식 선택
    lastList: route.group ? { ...old.lastList, [route.view]: path } : old.lastList, // 소식을 열기 전에 보던 목록의 주소
  }
}
