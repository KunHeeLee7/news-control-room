// 바깥 링크로 열어도 되는 주소인지 본다. javascript: 같은 주소는 링크로 만들지 않는다.
export const isWebUrl = (url) => /^https?:\/\//i.test(url)
