# 경제 뉴스 관제실 프론트엔드

React와 Vite로 만든 [관심 기업 화면](../docs/prd-관심기업브리핑.md#6-화면과-시연)이다. 전체 소식과 기업별 소식을 읽고, 발표·공시 근거를 확인하고, 채팅방에서 질문할 수 있다.

[운영 홈페이지](https://news-control-room.vercel.app/)의 전체 소식 → 새 소식에는 공식 소식 아래 [언론 보도](src/components/MarketWire.jsx)가 별도로 표시된다. 여러 매체가 같은 소식을 보도한 묶음이 있을 때만 ‘여러 언론사가 보도’ 필터가 나타난다. [주소 선택](src/lib/marketWire.js)에서 지정된 운영 도메인과 HTTPS API, 또는 명시적으로 켠 로컬 미리보기만 허용한다. 아래 예시 서버에는 이 영역이 없을 수 있다. [RSS 설정과 점검](../docs/deploy/실행안내.md#rss-84-홈페이지-인계)

[시스템 구성도](../docs/diagrams/NewsControlRoom_System.png) · 운영 화면은 브라우저에서 실행되며 API 주소는 빌드할 때 정해진다. [CI](../.github/workflows/ci.yml)는 main 푸시의 백엔드·프론트 검사가 통과하면 Vercel 운영 화면을 먼저 배포한다. 배포에 실패하면 새 서버 이미지를 만들지 않는다.

## 실행

PowerShell에서 `frontend`로 이동해 `npm.cmd ci`를 실행한다. 아래 두 방식 중 하나를 고른다. 모드를 바꾸면 기존 개발 서버를 종료하고 다시 시작한다. 배포 파일은 환경변수를 바꾼 뒤 다시 빌드한다.

**예시 화면** · 서버 없이 예시 배지와 시계가 표시된다. 별도 Vite 환경 파일에도 주소가 없어야 한다.

```powershell
$env:VITE_API_URL = $null
npm.cmd run dev -- --host 127.0.0.1 --port 5173 --strictPort
```

**FastAPI 화면** · 다른 터미널에서 [합성 기업 서버](../backend/README.md#관심-기업-조회-api)를 시작한다. 8011은 CHIP과 CARS, [8012 시연](../docs/인계리허설.md)은 사전 준비한 NVDA 공시와 고정 답변을 사용한다. 8012를 쓰려면 아래 포트만 바꾼다.

```powershell
$env:VITE_API_URL = 'http://127.0.0.1:8011'
npm.cmd run dev -- --host 127.0.0.1 --port 5173 --strictPort
```

[화면 열기](http://127.0.0.1:5173) · 서버 모드에서 서버를 중지하고 새로고침하면 오류 안내가 나와야 한다. 예시 뉴스로 바뀌면 실행 환경과 빌드 주소를 확인한다. 서버를 다시 켠 뒤 재시도한다. 브라우저에 전달되는 `VITE_*` 변수에는 키를 넣지 않는다.

검사는 `npm.cmd test`, `npm.cmd run lint`, `npm.cmd run build` 순서로 진행한다.

## 폴더

| 위치 | 하는 일 |
|---|---|
| `src/App.jsx` | 소식·읽음·질문 상태를 모으고 화면을 연결 |
| `src/components/Sidebar.jsx` | 왼쪽 메뉴, 소식 묶음, 관심 기업, 채팅방 목록 |
| `src/components/Picker.jsx` | 오른쪽 위 관심 기업 고르기 |
| `src/components/Stage.jsx` | 화면을 옮길 때의 움직임과 보던 위치 |
| `src/components/NewsList.jsx` | 전체 소식과 주요 소식 |
| `src/components/MarketWire.jsx`, `MarketWire.css` | 전체 소식의 새 소식에만 붙는 언론 목록, 매체 필터와 원문 링크 |
| `src/lib/marketWire.js` | 허용 주소, 언론 HTML 검사, 표시 중 약 45초 간격 조회 |
| `src/lib/hooks.js`, `poll.js` | 등록 기업 전체 조회, 분석 결과 갱신, 요청이 끝난 뒤 다음 조회 예약 |
| `src/components/WatchPages.jsx` | 관심 기업 첫 화면과 기업 화면 |
| `src/components/NewsCard.jsx` | 소식 박스 |
| `src/components/NewsDetail.jsx` | 소식 자세히 보기 |
| `src/components/BriefingDetail.jsx` | 기업 기준으로 보는 소식과 근거 |
| `src/components/ChatRoom.jsx`, `Chat.jsx` | 채팅방, 대화와 질문창 |
| `src/components/Mascot.jsx` | 캐릭터 토리 |
| `src/components/ThemeButton.jsx` | 밝게·어둡게 버튼 |
| `src/api/index.js` | VITE_API_URL로 서버와 예시 모드 선택 |
| `src/api/http.js` | 실제 HTTP 요청과 오류 처리 |
| `src/api/mockEvents.js`, `mockBriefings.js` | 예시 소식과 예시 기업 |
| `src/lib/route.js`, `nav.js` | 주소와 화면 이동 |
| `src/lib/news.js` | 읽음, 새 소식·지난 소식, 소식과 기업 연결 |
| `src/lib/talk.js` | 답 확인, 이어 묻기, 대화 저장 |
| `src/lib/companies.js` | 기업 소개와 연간 보고서 주소 |
| `src/index.css` | 색과 모양. 어두운 색은 맨 위에 모아 둔다 |

읽은 소식, 고른 기업, 나눈 대화, 화면 색은 이 브라우저에 저장한다. 서버는 [이어 묻기 대조값](../backend/app/chat_memory.py)을 별도 DB에 남긴다. 예시와 서버 모드의 대화는 분리한다. 채팅방마다 최근 문답 40개를 보관한다.

## 기업에 관해 질문하기

관심 기업에서 회사를 열고 아래 질문창에 바로 묻는다. 소식을 고르지 않으면 해당 기업의 최근 판정 소식과 질문 시점에 공개된 공시에서 후보를 찾는다. 소식 하나만 묻으려면 기업 채팅방의 **소식 하나만 자세히 묻기**에서 고르거나 기업별 소식 상세에서 묻는다. 자료에 없어 일반 지식으로 답하면 답 아래에 그 사실을 표시한다.

전체 채팅(`#chat`), 기업 전체 대화(`#chat/CHIP`), 같은 기사의 일반 대화(`#chat/rule`)와 기업 대화(`#chat/CHIP/rule`, `#chat/CARS/rule`)는 따로 보관한다. 기업 근거가 사라지면 이전 답을 숨기고 전송을 멈춘다. 소식 하나와 기업을 함께 물을 때는 연결이 확인된 소식을 고른다. 기업 전체 대화는 티커만 있어도 된다.

## 요청과 응답

[API 명세서](../docs/API명세서.md)에서 응답 구조와 오류를 확인한다.

| 화면 동작 | 서버 요청 |
|---|---|
| 일반 목록과 상세 | `GET /events`, `GET /events/{id}`. 맞춤 본문은 `?include_revision=true`를 붙여 카드 판을 비교한다. |
| 언론 보도 | `GET /rss/home` · 최근 24시간, 처음 5묶음. 탭이 숨겨지면 조회를 멈춘다. `/rss` JSON은 사용하지 않는다. |
| 1분마다 새 소식 확인 | `GET /events/new?since=...` · 마지막으로 성공한 서버의 checked_at 사용 |
| 기업과 맞춤 카드 | `GET /companies`, 등록된 모든 기업으로 `GET /briefings?tickers=…`. 두 요청은 각각 약 1분 주기로 갱신한다. 관심 기업은 브라우저에서 추린다. |
| 전체 검색·소식·기업 질문 | `POST /ask/stream` · 답을 쓰는 대로 받고 마지막 줄의 결과로 확정한다. 이 주소가 없는 예전 서버에는 `POST /ask`로 다시 묻는다. 기업 전체는 티커만, 소식과 기업을 함께 물을 때는 소식 ID와 티커를 보낸다. 같은 범위의 최근 문답을 최대 6개 보내며, 자료에서 답을 찾지 못한 문답도 넣고 거절과 실패는 뺀다. |

## 같은 소식이 다르게 보일 때

- [목록 구분](src/lib/news.js)에서 발표 후 24시간이 지나거나 읽은 카드는 지난 소식으로 보낸다. 읽는 동안에는 위치가 유지된다. 서버의 `fresh` 건수와 화면의 미열람 건수는 다를 수 있다.
- [기업 연결](src/lib/news.js)은 API의 검증된 직접·간접 판정에 SEC 원문의 기업 번호(CIK)가 일치하는 회사 발표를 합친다. 한 사건과 한 기업은 한 번만 세고 [회사 발표를 우선 표시](src/lib/watchlist.js)한다. 이때 AI 판정이 없을 수도 있다.
- [로컬에서 언론 보도 확인](../docs/실행안내.md#로컬에서-언론-보도-확인)은 같은 출처의 통합 화면과 서버가 필요하다. 5173번 개발 화면에 서버 주소만 넣어서는 언론 보도가 나타나지 않는다.
