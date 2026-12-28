// 서버와 주고받는 곳. VITE_API_URL이 있으면 그 서버에 묻고, 없으면 예시 데이터를 쓴다.
// 서버가 끊겨도 예시로 바꾸지 않는다. 주고받는 값은 docs/API명세서.md와 같다.
import * as http from './http'
import * as mock from './mock'

export const isDemo = !import.meta.env.VITE_API_URL
export const { getEvents, getEvent, getNewEvents, getCompanies, getBriefings, askQuestion } = isDemo ? mock : http
