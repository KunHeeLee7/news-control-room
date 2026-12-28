// 이 브라우저에만 저장한다. 저장이 막혔거나 값이 깨졌어도 화면은 계속 쓸 수 있다.
export function readJson(key) {
  try {
    return JSON.parse(localStorage.getItem(key))
  } catch {
    return null
  }
}

export function writeJson(key, value) {
  try {
    localStorage.setItem(key, JSON.stringify(value))
  } catch {
    // 저장하지 못하면 이 탭을 닫을 때까지만 유지된다.
  }
}
