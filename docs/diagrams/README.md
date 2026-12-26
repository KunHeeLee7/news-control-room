# 관심 기업 맞춤 브리핑 구조도

[프로젝트 홈](../../README.md) · [설계 문서](../README.md) · [화면 시안과 두 원문](../화면설계.md)

2026년 12월 26일 설계안이다. 먼저 전체 그림에서 일반 브리핑이 어느 시점에 공개되는지 확인하고, 기업 공시를 대조하는 경로를 따라가면 된다. 구현된 범위는 [기존 DB](../ERD.md)와 [검증 기록](../검증결과.md)에서 확인할 수 있다.

## 프로그램 흐름

[PDF 5쪽](NewsControlRoom_Flows.pdf) · [같은 순서의 PNG 5장 내려받기](NewsControlRoom_Diagrams.zip?raw=true) · [알림과 새로 고침 상세 그림](../images/흐름도5_새소식알림.png)

| **[1. 뉴스 한 건이 내 목록에 뜨기까지](NewsControlRoom_Overview.png)** | **[2. 수집과 사건 판별](NewsControlRoom_Collection.png)** |
| --- | --- |
| [![1. 뉴스 한 건이 내 목록에 뜨기까지](NewsControlRoom_Overview.png)](NewsControlRoom_Overview.png) | [![2. 수집과 사건 판별](NewsControlRoom_Collection.png)](NewsControlRoom_Collection.png) |
| **[3. 발행과 기업별 분석](NewsControlRoom_Publishing.png)** | **[4. 전체 뉴스와 관심 기업 목록](NewsControlRoom_Briefing.png)** |
| [![3. 발행과 기업별 분석](NewsControlRoom_Publishing.png)](NewsControlRoom_Publishing.png) | [![4. 전체 뉴스와 관심 기업 목록](NewsControlRoom_Briefing.png)](NewsControlRoom_Briefing.png) |
| **[5. 질문과 근거 확인](NewsControlRoom_Chat.png)** | **그림에서 확인할 점** |
| [![5. 질문과 근거 확인](NewsControlRoom_Chat.png)](NewsControlRoom_Chat.png) | 일반 목록은 사건이 저장되면 표시한다. 공시를 대조한 뒤에만 맞춤 카드에 연결 이유를 표시한다. 질문에 필요한 자료가 없으면 답변을 보류한다. [자세한 처리 규칙](../로직흐름도.md) |

## 데이터 설계와 평가

[PDF 3쪽](NewsControlRoom_DB_Atlas.pdf) · [데이터 관계 명세](../ERD.md) · [평가 기준](../검증결과.md)

| **[1. 뉴스와 공시의 저장 위치](NewsControlRoom_System.png)** | **[2. 사건과 기업을 연결하는 관계](NewsControlRoom_ERD.png)** |
| --- | --- |
| [![1. 뉴스와 공시의 저장 위치](NewsControlRoom_System.png)](NewsControlRoom_System.png) | [![2. 사건과 기업을 연결하는 관계](NewsControlRoom_ERD.png)](NewsControlRoom_ERD.png) |
| **[3. 공시 검색의 효과 확인](NewsControlRoom_Verification.png)** | **현재 구조와 비교하기** |
| [![3. 공시 검색의 효과 확인](NewsControlRoom_Verification.png)](NewsControlRoom_Verification.png) | [기존 물리 스키마 원본](NewsControlRoom_Physical_20261224.png)은 12월 24일 구조다. 위 관계도는 관심 기업 기능에 필요한 부분을 추렸다. 평가 때는 같은 사건·기업 30쌍으로 이름 검색, 공시 없는 모델, 공시 검색을 비교한다. |
