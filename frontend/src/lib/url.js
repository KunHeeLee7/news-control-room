// 바깥 링크로 열어도 되는 주소인지 본다. javascript: 같은 주소는 링크로 만들지 않는다.
export function isWebUrl(url) {
  if (typeof url !== 'string' || !/^https?:\/\//i.test(url)) return false
  try {
    const parsed = new URL(url)
    return Boolean(parsed.hostname) && !parsed.username && !parsed.password
  } catch {
    return false
  }
}
