# 관심 기업 브리핑 · 문서 안내

[프로젝트 홈](../README.md) · [AI 작업 지침](../AGENTS.md)

## 지금 시작하려면

1. **[주말 작업 목록](tasks-prd-관심기업브리핑.md)**에서 할 일 하나와 통과 조건을 고른다.
2. **[개발 기록](개발기록.md)**에서 마지막 시도와 막힌 이유를 확인한다. 이번 시도의 실제 결과도 여기에 남긴다.
3. 판단 기준이 궁금하면 **[기획서](prd-관심기업브리핑.md)**에서 F1~F5와 엔비디아 사례를 확인한다.

## 필요한 부분만 찾아보기

| 궁금한 내용 | 참고 문서 |
|---|---|
| 어떤 값을 주고받을까? | [API 명세서](API명세서.md) |
| 회사와 사건을 어떻게 연결할까? | [ERD와 DB 전환](ERD.md) |
| 일반 뉴스는 언제 발행하고 공시는 언제 검색할까? | [처리 흐름](로직흐름도.md) |
| 어떤 실험을 했고 무엇을 더 측정할까? | [평가 계획과 기존 실험](검증결과.md) |
| 어떻게 실행할까? | [화면](../frontend/README.md) · [DB](../backend/README.md) |

## 발표 자료

[화면 시안](diagrams/화면설계_전체.png) · [전체 구조](diagrams/NewsControlRoom_Overview.png) · [알림 동작](diagrams/흐름도5_새소식알림.png)

- [프로그램 흐름 PDF 5쪽](diagrams/NewsControlRoom_Flows.pdf) · 전체, 수집, 발행, 브리핑, 질문 순서
- [데이터 설계 PDF 3쪽](diagrams/NewsControlRoom_DB_Atlas.pdf) · 저장 위치, 관계도, 평가 기준
- [개별 흐름도 PNG 5장](diagrams/NewsControlRoom_Diagrams.zip?raw=true) · 발표에 필요한 그림만 골라 쓰기
