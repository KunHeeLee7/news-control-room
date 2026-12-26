// 고른 기업의 티커만 브라우저에 저장한다. 저장이 막혔거나 값이 깨졌어도 화면은 계속 쓸 수 있다.
const KEY = 'watch-tickers'

export function loadPicked() {
  try {
    const saved = JSON.parse(localStorage.getItem(KEY))
    return Array.isArray(saved) ? [...new Set(saved.filter((t) => typeof t === 'string'))] : []
  } catch {
    return []
  }
}

export function savePicked(tickers) {
  try {
    localStorage.setItem(KEY, JSON.stringify(tickers))
  } catch {
    // 저장하지 못하면 이 탭을 닫을 때까지만 선택이 유지된다.
  }
}

export const RELATIONS = { direct: '직접 관련', indirect: '간접 관련' }

// '2023-10-17' → '2023.10.17'
export const dotDate = (day) => day.replaceAll('-', '.')
