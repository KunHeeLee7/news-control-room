# 경제 뉴스 관제실 프론트엔드

React와 Vite로 만든 [관심 기업 화면](../docs/prd-관심기업브리핑.md#6-화면과-시연)이다. 전체 소식과 기업별 소식을 읽고, 발표·공시 근거를 확인하고, 채팅방에서 질문할 수 있다.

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

읽은 소식, 고른 기업, 나눈 대화, 화면 색은 이 브라우저에만 저장한다. 예시와 서버 모드의 대화는 분리한다. 채팅방마다 최근 문답 40개를 보관한다.

## 기업에 관해 질문하기

관심 기업에서 회사를 열고 아래 질문창에 바로 묻는다. 소식을 고르지 않으면 그 기업의 확인된 소식과 공시 전체에서 답을 찾는다. 소식 하나만 묻으려면 기업 채팅방의 **소식 하나만 자세히 묻기**에서 고르거나 기업별 소식 상세에서 묻는다. 자료에 없어 일반 지식으로 답하면 답 아래에 그 사실을 표시한다.

전체 채팅(`#chat`), 기업 전체 대화(`#chat/CHIP`), 같은 기사의 일반 대화(`#chat/rule`)와 기업 대화(`#chat/CHIP/rule`, `#chat/CARS/rule`)는 따로 보관한다. 기업 근거가 사라지면 이전 답을 숨기고 전송을 멈춘다. 기업 질문을 계속하려면 연결이 확인된 소식을 고른다.

## 요청과 응답

[API 명세서](../docs/API명세서.md)에서 응답 구조와 오류를 확인한다.

| 화면 동작 | 서버 요청 |
|---|---|
| 일반 목록과 상세 | `GET /events`, `GET /events/{id}` |
| 1분마다 새 소식 확인 | `GET /events/new?since=...` · 마지막으로 성공한 서버의 checked_at 사용 |
| 기업 선택과 맞춤 카드 | `GET /companies`, `GET /briefings?tickers=CHIP,CARS` |
| 전체 검색·소식·기업 질문 | `POST /ask/stream` · 답을 쓰는 대로 받고 마지막 줄의 결과로 확정한다. 이 주소가 없는 예전 서버에는 `POST /ask`로 다시 묻는다. 기업 전체는 티커만, 소식과 기업을 함께 물을 때는 소식 ID와 티커를 보낸다. 같은 범위의 최근 문답을 최대 6개 보내며, 자료에서 답을 찾지 못한 문답도 넣고 거절과 실패는 뺀다. |
