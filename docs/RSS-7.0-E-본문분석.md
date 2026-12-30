# RSS 7.0-E · 기사 본문이 금리 결정 분석에 주는 정보

2026-12-29 KST · `feature/minho-rss` · 기준 `d45960b` · [PRD](prd-경제뉴스RSS.md#85-rss-70-e-본문-판독-실험) · [작업과 기준](tasks-prd-경제뉴스RSS.md#미국-경제-뉴스-공급-확대) · [시험 기록](검증결과.md#rss-70-e-본문과-npu-비교)

**연준 공지 15편의 완전 정답이 제목만 11/15건(73.3%)에서 본문 포함 15/15건(100%)으로 26.7%p 늘었다.** 제목이 같은 결정문 4건에서 올바른 유보가 근거 있는 답으로 바뀌었다. 일반 뉴스 전체나 운영 카드의 정확도로 확대하지 않는다. 7.0-E 실측 기준을 충족해 민호가 승인했다.

### 12/29 실제 Gemma 비교

민호 PC에서 13:17:48~13:18:15 KST에 `furiosa-ai/gemma-4-31B-it-FP8-block`과 `fed-audit-1`로 실행했다. 15편을 두 번씩 비교했고, 각 쌍은 같은 공지를 썼다.

| 측정 항목 | 제목만 | 제목과 본문 |
|---|---:|---:|
| 완전 정답 | 11/15 (73.3%) | 15/15 (100%) |
| 문서 유형 일치 | 15/15 | 15/15 |
| 입력 근거에 충실한 응답 | 15/15 | 15/15 |
| 결정문에서 방향·목표 범위·근거를 모두 제시 | 0/4 (4건 유보) | 4/4 |
| 비결정문에서 금리를 잘못 제시 | 0/11 | 0/11 |
| 요청당 평균 / 중앙값 | 752 / 718ms | 919 / 765ms |

| 발표일 | 제목만 | 본문을 함께 준 결과 | 실행 중 근거 일치 |
|---|---|---|---|
| 07/29 | 유보 | 동결 3.50~3.75% | 일치 |
| 09/16 | 유보 | 인상 3.75~4.00% | 일치 |
| 10/28 | 유보 | 동결 3.75~4.00% | 일치 |
| 12/09 | 유보 | 인상 4.00~4.25% | 일치 |

본문 추가로 정답이 된 문서는 4개, 정답에서 벗어난 문서는 0개였다. 제목만으로 확인할 수 없는 사실은 보류하는 것이 적절하다. 이를 오답 4건으로 해석하지 않는다. 본문 조건은 요청당 평균 약 167ms가 더 걸렸다. 15쌍의 소규모 실험이고 근거 문장 출력량도 달라 본문 길이만의 비용으로 단정할 수 없다.

**검산 방법**　Git 제외 로컬 실행 폴더 `backend/data/rss7e/20261229-131725`의 세 JSON을 읽었다. 네트워크 수집본과 보관본은 모두 고정 지문 15개를 통과했고 각 글자 수도 같았다. NPU 입력은 재현용 보관본이다. 원문에서 채택된 결정 동사와 두 경계를 직접 읽어 분수를 bp로 바꿨다. 저장된 응답의 유형·방향·두 경계와 결과 집계를 다시 대조했다. 근거 문장 자체는 보관하지 않아 실행 시의 일치 판정만 확인할 수 있다.

같은 시간대의 통합 백엔드 호출 장부에서 모델·작업·성공 30건을 확인했다. 응답 누락·형식 오류·실패는 각각 0건이다. 요청 ID는 결과에 없어 순서와 시간도 대조했다. 비교기 측정 합계는 25.062초, 장부의 추론 구간 합계는 24.001초, 사전 확인 포함 실행은 27.189초다. 운영 기사와 카드에는 반영하지 않았다.

## 1. 무엇을 실제로 확인했나

| 확인 경로 | 관찰 결과 | 판정 범위 |
|---|---|---|
| 공개 웹 문서 | CDW 일반 기사 6건과 연준 발표 15건 본문 확인 | 검색 도구가 제공한 페이지. 실시간 도착이나 앱 수집 성공으로 세지 않음 |
| 신규 프로그램 수집 | CDW RSS 40개 항목에서 설명 40개 추출, 거부 0건, 총 116,548자. 연준 고정 표본 15/15건 직접 수신·확인(18.63초) | CDW 설명의 전문 여부는 미확인이다. 한 번 읽은 목록이라 장중 신규 건수로 더하지 않는다 |
| 기존 실응답 재생 | 연준 15편의 제목·시각·본문 지문 15/15 일치. 파서 기준 총 11,594자 | 6.2-B에서 받은 HTML을 읽기 전용으로 사용 |
| 과거 실제 카드 | 별도 실행 DB에 같은 원문 15건, Gemma 생성 이력 13건, 후속 2건 | 결정문 4건의 방향 일치, 범위 누락. 과거 서비스의 카드 평가 |
| 새 제목·본문 NPU 비교 | 최초 13:01 사전 확인은 unreachable. 13:17 PC 재실행에서 30회 성공, 15쌍 유효 | 연준 고정 표본만 채점. CDW 기사·모의 응답·과거 카드는 제외 |

### 일반 기사와 이용 조건

[Capital Data Wire의 RSS 안내](https://capitaldatawire.com/docs/rss)는 기본 피드에 전문을 제공하고 약 5분 간격 및 조건부 요청을 권한다. [사용 조건](https://capitaldatawire.com/copyright)은 자체 기사 본문의 재사용을 허용하고 출처와 영구 링크를 요청한다. 이미지와 제3자 자료는 별도다. 이번 실험에서는 기본 피드의 자체 기사만 대상으로 삼았다. 외부 AI 전송이나 사용자 재게시는 하지 않았다.

| CDW 자체 기사 · AI 작성 표시 확인 | 발행일 | 웹 본문 문자 수 |
|---|---|---:|
| [Harley-Davidson 주가](https://capitaldatawire.com/stories/harley-davidson-shares-fall-13-75-over-one-month-to-29-24) | 12/28 | 3,260 |
| [Venice Token 수수료](https://capitaldatawire.com/stories/venice-token-s-ai-protocol-fees-climb-51-to-1-48m) | 12/28 | 2,420 |
| [Ventas 배당수익률](https://capitaldatawire.com/stories/ventas-dividend-yield-at-2-23-shares-climb-in-december) | 12/27 | 2,768 |
| [Wells Fargo 우선주](https://capitaldatawire.com/stories/wells-fargo-preferred-wfc-p-z-closes-at-16-21-yields-7-33) | 12/27 | 3,186 |
| [Weyerhaeuser 현금흐름 대비 배당](https://capitaldatawire.com/stories/weyerhaeuser-s-dividend-payout-hit-107-89-of-operating-cash-flow) | 12/26 | 2,603 |
| [우선주 액면가 비교](https://capitaldatawire.com/stories/409-of-476-preferred-issues-closed-below-par-in-december) | 12/26 | 2,177 |
| 합계 | | 16,414 |

홈에 노출된 일반 기사 6편을 순서대로 확인했다. 웹 도구가 반환한 텍스트에서 요약 및 수치표 다음부터 작성 정보 앞까지 본문 행을 공백 하나로 이었다. 메뉴·그림·연관 기사·입력란은 제외했다. 본문 밖의 시세 정보가 섞이는 것을 막기 위해 기사 끝을 정했다. 페이지 표기 기준이며 원본 HTML의 바이트 수가 아니다. 모두 AI 작성 표시가 있었고 별도의 사실 검증 없이 공식 근거로 승격하지 않았다.

[기사 실험 코드](../backend/app/rss_body_news.py)는 등록된 CDW 기본 피드만 1회 요청한다. 같은 XML 항목의 제목·날짜·주소를 검증하고 본문 설명에서 메뉴·스크립트 등을 제외해 글자 수만 반환한다. 미등록 기업 발표 주소를 거부한다. 링크를 더 따라가지 않으며 설명이 비어 있지 않다는 이유만으로 전문 제공을 확정하지 않는다. 위 표의 웹 열람과 이 코드의 네트워크 시험은 별개다.

### 연준 공식 발표와 이용 조건

[연준 RSS 안내](https://www.federalreserve.gov/feeds/feeds.htm)와 [이용 조건](https://www.federalreserve.gov/disclaimer.htm)을 12/29에 확인했다. 별도 권리 표시가 없는 위원회 자체 정보는 출처를 밝혀 이용할 수 있다. 출처는 미국 연방준비제도 이사회다. 분석 대상은 아래 공식 발표 텍스트로 한정했다. 첨부 PDF·사진·다른 기관 문서·외부 사이트는 보내지 않는다. 별도 AI 제공 계약이 있다고 해석하지 않았다. EIA는 [자동 접근 안내](https://www.eia.gov/robots.txt)의 `/rss` 제한 때문에 신규 자동 수집 실험에서 뺐다. 기존 서비스 설정은 유지했다.

[정답표와 입력 지문](../backend/app/rss_body_cases.py)은 요청 전에 고정했다. 2026년 발표 15편 모두 공식 웹페이지의 제목과 발표 시각 안내 뒤부터 언론 연락처 앞까지를 저장본과 대조했다. 웹 링크 표지와 불릿을 걷어내고 공백을 통일한 결과 15건의 제목과 본문이 모두 같았다. 아래 날짜는 뉴욕 기준이다. 금리 100bp는 1%포인트다. 비결정문에서 보류하는 값은 금리 결정 방향과 범위다.

| 발표 원문 | 문서 유형 | 파서 글자 수 | 정답 방향·하한~상한(bp) | 12/28 기존 카드 검사 |
|---|---|---:|---|---|
| [07/09a](https://www.federalreserve.gov/newsevents/pressreleases/monetary20260709a.htm) | 태스크포스 | 3278 | 보류 | 금리 결정으로 분류하지 않음 |
| [07/14a](https://www.federalreserve.gov/newsevents/pressreleases/monetary20260714a.htm) | 할인율 회의록 | 452 | 보류 | 금리 결정으로 분류하지 않음 |
| [07/29a](https://www.federalreserve.gov/newsevents/pressreleases/monetary20260729a.htm) | 금리 결정 | 1050 | 동결 · 350~375 | 방향 일치, 범위 생략 |
| [08/19a](https://www.federalreserve.gov/newsevents/pressreleases/monetary20260819a.htm) | FOMC 회의록 | 505 | 보류 | 금리 결정으로 분류하지 않음 |
| [08/25a](https://www.federalreserve.gov/newsevents/pressreleases/monetary20260825a.htm) | 할인율 회의록 | 453 | 보류 | 금리 결정으로 분류하지 않음 |
| [09/16a](https://www.federalreserve.gov/newsevents/pressreleases/monetary20260916a.htm) | 금리 결정 | 846 | 인상 · 375~400 | 방향 일치, 범위 생략 |
| [09/16b](https://www.federalreserve.gov/newsevents/pressreleases/monetary20260916b.htm) | 경제전망 | 187 | 보류 | 후속 처리, 독립 카드 없음 |
| [10/07a](https://www.federalreserve.gov/newsevents/pressreleases/monetary20261007a.htm) | FOMC 회의록 | 511 | 보류 | 금리 결정으로 분류하지 않음 |
| [10/13a](https://www.federalreserve.gov/newsevents/pressreleases/monetary20261013a.htm) | 할인율 회의록 | 474 | 보류 | 금리 결정으로 분류하지 않음 |
| [10/28a](https://www.federalreserve.gov/newsevents/pressreleases/monetary20261028a.htm) | 금리 결정 | 1103 | 동결 · 375~400 | 방향 일치, 범위 생략 |
| [11/12a](https://www.federalreserve.gov/newsevents/pressreleases/monetary20261112a.htm) | 일정 변경 | 722 | 보류 | 금리 결정으로 분류하지 않음 |
| [11/18a](https://www.federalreserve.gov/newsevents/pressreleases/monetary20261118a.htm) | FOMC 회의록 | 509 | 보류 | 금리 결정으로 분류하지 않음 |
| [11/24a](https://www.federalreserve.gov/newsevents/pressreleases/monetary20261124a.htm) | 할인율 회의록 | 459 | 보류 | 금리 결정으로 분류하지 않음 |
| [12/09a](https://www.federalreserve.gov/newsevents/pressreleases/monetary20261209a.htm) | 금리 결정 | 861 | 인상 · 400~425 | 방향 일치, 범위 생략 |
| [12/09b](https://www.federalreserve.gov/newsevents/pressreleases/monetary20261209b.htm) | 경제전망 | 184 | 보류 | 후속 처리, 독립 카드 없음 |

결정문 4개는 제목이 모두 같다. 본문에서는 다수의 결정 문장에 한해 분수를 기초점으로 바꾸고 정답표와 대조했다. 4/4 일치했다. 이는 고정 문구를 사용한 규칙 검산이다. 7월과 10월의 소수 인상 의견은 실제 결정과 다르다. 9월과 12월의 25bp는 조정 폭이다. 물가 목표도 금리 범위에 넣지 않는다. 같은 날 올라온 경제전망 2건은 첨부표 안내뿐이어서 성명의 금리를 복사하면 오탐이다.

## 2. 과거 실제 Gemma 기록 검산

기존 I4 실행 DB를 SQLite 읽기 전용 모드로 열고 `articles.url`로 매칭한 뒤 제목·발표 시각·본문을 모두 대조했다. `event_versions.article_id`로 각 기사의 최초 카드와 생성 모델을 확인했다. 대상 15건은 당시 기사 93~107번이다. `quick_check`는 ok였다.

- `furiosa-ai/gemma-4-31B-it-FP8-block`과 `news-card-v4`가 남은 독립 카드가 13개였다. 99·107번은 후속으로 합쳐져 별도 카드가 없었다. 현재 사건 카드와 조인하면 앞선 성명의 결정을 후속 문서의 분석 결과로 잘못 셀 수 있다.
- 95·98·102·106번은 금리 결정으로 분류됐고 요약과 핵심 값에서 방향 4/4가 일치했다. 카드의 제목·요약·핵심 값·이유·영향 항목에는 상하한 쌍이 0/4였다. 나머지 독립 카드 9개에서 금리 결정으로 표시한 건은 0개였다.
- 기존 카드 지침은 금액·수량 등을 생략하도록 했고 오류 보정 지침도 숫자 사용을 제한했다. 현재 브랜치의 [카드 코드](../backend/app/pipeline.py)는 `news-card-v5`다. 과거 누락 원인을 모델 성능만으로 설명할 수 없다. 과거 장부의 자동 생성 요청은 개별 기사 ID가 비어 있으므로 기사별 호출 횟수와 지연은 추정하지 않는다.

## 3. 새 비교 실험의 채점 방식

[실험 코드](../backend/app/rss_body_trial.py)의 `fed-audit-1`은 고정 표본 15건을 각각 제목만, 제목과 본문 두 조건에 독립적으로 보내도록 구성했다. 총 30회이며 순서는 문서마다 교차한다. 모델, 시스템 지시, 온도 0, 출력 한도 400토큰을 동일하게 두고 대화 이력·기사 ID·시각·정답은 넣지 않는다. 자동 재시도는 없다. 원문과 모델의 근거 문장은 저장하지 않고 검증한 범주·수치·점수·소요 시간만 반환한다.

1. **사실 회수**는 유형·방향·범위와 결정 근거가 전부 일치해야 문서 정답이다. 근거는 입력에 실제로 존재하는 전체 결정 문장이어야 한다. 정확한 숫자를 추측해도 근거가 없으면 정답이 아니다.
2. **입력에 충실한 답변**은 별도로 집계한다. 제목에 결정 내용이 없을 때 숫자와 방향을 비우면 올바른 유보다. 따라서 제목만으로는 완전한 사실 회수의 상한이 11/15다. 이 비교는 추가 정보의 효용을 보며 모델 자체의 일반 지능을 평가하지 않는다.
3. **판정 기준**은 15쌍 유효, 본문 조건 14/15 이상, 결정 4/4의 방향·범위·근거 일치, 나머지 11건 금리 오탐 0, 제목보다 완전 정답 증가다. 실패·형식 오류·중단은 각각 분리한다. 빠진 쌍이 있으면 개선 판정은 null이다. 선택한 문서의 유형과 어휘에 맞춘 소규모 시험이다.
4. **운영 경계**는 본문을 읽는 실험에 한한다. 실제 호출 장부에 추론량을 기록했다. 화면·운영 기사·배포·외부 모델 허용 목록은 변경하지 않았다. 입력 지문이 다르거나 승인된 문서가 하나라도 빠지면 요청 전에 중단한다.

## 4. 재현 명령

`backend` 가상환경 기준이다. 경로 변수는 해당 PC의 기존 연준 실응답 폴더와 설정·호출 장부가 있는 백엔드 폴더를 가리킨다. 기본값은 네트워크 수집이고, 사본 재생은 명시적으로만 선택한다. 자동으로 입력을 바꾸지 않는다.

```powershell
python -m app.rss_body_news --collect
python -m app.rss_body_trial --collect
python -m app.rss_body_trial --archive $FedArchive --collect
python -m app.rss_body_trial --archive $FedArchive --server-backend $ServerBackend --live
python -m pytest -q tests/test_rss_body_trial.py
```

공식 사이트의 현재 목록이 변하면 동일한 15개 문서를 모두 얻지 못할 수 있다. 재현에는 6.2-B 보관본 `replay-20261227T024225902864Z/fed`를 쓴다. 원문과 비밀 키를 Git으로 복제하지 않는다. 8.0 운영 연결과 9.0 장중 연속 관측은 별도다.
