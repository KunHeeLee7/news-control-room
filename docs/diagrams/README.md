# 24시간 경제 뉴스 관제실 구조도

[프로젝트 홈](../../README.md) · [프로그램 흐름도 PDF 5쪽](NewsControlRoom_Flows.pdf) · [DB 구조도 PDF 3쪽](NewsControlRoom_DB_Atlas.pdf) · [프로그램 흐름도 PNG 5장 다운로드](NewsControlRoom_Diagrams.zip?raw=true)

그림 제목을 누르면 원본 크기로 볼 수 있다. 민트색 점은 구현된 기능, 보라색은 화면 시안, 노란색은 연동할 기능이다.

## 프로그램 흐름

| 1. [전체 프로그램](NewsControlRoom_Overview.png) | 2. [뉴스 수집과 사건 판별](NewsControlRoom_Collection.png) |
| --- | --- |
| [![뉴스가 카드로 바뀌고 질문에 답하는 전체 경로](NewsControlRoom_Overview.png)](NewsControlRoom_Overview.png) | [![중복 URL을 거르고 사건을 신규, 중복, 후속으로 분류하는 과정](NewsControlRoom_Collection.png)](NewsControlRoom_Collection.png) |
| **3. [카드 저장과 벡터 갱신](NewsControlRoom_Publishing.png)** | **4. [브리핑과 새 소식 알림](NewsControlRoom_Briefing.png)** |
| [![결과 검증, 카드 발행과 검색 색인 갱신](NewsControlRoom_Publishing.png)](NewsControlRoom_Publishing.png) | [![목록 선별 기준과 새 소식 알림 처리](NewsControlRoom_Briefing.png)](NewsControlRoom_Briefing.png) |
| **5. [질문과 이어 묻기](NewsControlRoom_Chat.png)** | **그림을 읽을 때** |
| [![이전 대화로 질문을 보완하고 근거를 검색해 답하는 과정](NewsControlRoom_Chat.png)](NewsControlRoom_Chat.png) | 처음에는 1번에서 전체 경로를 본다. 새 기사가 들어오면 2~3번, 화면에 표시될 때는 4번, 사용자가 질문할 때는 5번을 참고한다. |

## DB 구조와 검증

| 1. [시스템과 저장소](NewsControlRoom_System.png) | 2. [SQLite와 Chroma 관계도](NewsControlRoom_ERD.png) |
| --- | --- |
| [![수집, 분석, 사용자 요청에서 DB가 맡는 역할](NewsControlRoom_System.png)](NewsControlRoom_System.png) | [![SQLite 테이블 7개와 Chroma의 연결](NewsControlRoom_ERD.png)](NewsControlRoom_ERD.png) |
| **3. [DB 무결성 검증](NewsControlRoom_Verification.png)** | **GDP 발표 예시** |
| [![GDP 발표 사례와 외래키 검증 결과](NewsControlRoom_Verification.png)](NewsControlRoom_Verification.png) | 같은 발표를 인용한 기사가 늘어나도 사건 카드는 한 장이다. 새 공식 발표로 카드 내용이 바뀌면 새 버전이 생긴다. |

## 자료 기준

2026년 12월 24일에 작성했다. 프로그램 그림은 [ac61f3c](https://github.com/KunHeeLee7/news-control-room/commit/ac61f3c4710d0fe277aee6eac292ecf63df791e8), DB 그림과 테스트 17건은 [4d94c3c](https://github.com/KunHeeLee7/news-control-room/commit/4d94c3c5d632869dd9fda37b83e3e47c8dbe6101) 기준이다.

이후 [DB 수정 사항](https://github.com/KunHeeLee7/news-control-room/commit/98502566ca340e2966d610f47747b0625f983dd7)에 따라 기사만 있던 카드에 첫 공식 발표가 오면 카드를 다시 쓴다. 이미 공식 발표가 있는 카드에 더 오래된 발표가 뒤늦게 들어오면 링크만 추가한다.

최신 동작은 [로직 흐름도](../로직흐름도.md), [ERD](../ERD.md), [API 명세서](../API명세서.md), [DB 실행 및 테스트 방법](../../backend/README.md)에서 확인할 수 있다.
