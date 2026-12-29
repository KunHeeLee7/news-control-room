# RSS 7.0-D · 본문으로 확인한 새 소식과 장중 공급량

2026-12-29 KST · `feature/minho-rss` · 기준 `7f2b74d` · [PRD](prd-경제뉴스RSS.md#84-rss-70-d-원문-검토) · [작업](tasks-prd-경제뉴스RSS.md#미국-경제-뉴스-공급-확대) · [검산 코드](../backend/tests/test_rss_free_supply.py) · [시험 결과](검증결과.md#rss-70-d-원문-검산)

**결론**　본문은 날짜와 조건을 바로잡는 데 유용했다. 추가 피드 12개에서 장중 주소 9개를 찾았지만 새 기업 발표로 남은 것은 **MIMEDX의 인수 완료 1건**이다. 기존 [7.0-C 보도 후보 6건](RSS-7.0-C-무료조합.md)과 공시 기반 단서 1건을 구분한다. 이번에 운영 게시 대상으로 추가한 건은 0건이다. 장중 실시간 수신량은 미측정이다.

## 1. 원문을 읽었을 때 달라진 판단

| 항목 | 뉴욕 시각 기준 교차 확인 | 집계 |
|---|---|---|
| New Fortress Energy | [원문](https://www.sec.gov/Archives/edgar/data/1749723/000174972326000192/nfeflng1update1227263.htm)의 FLNG 1 재가동은 12/24다. 12/28 [09:20 배포](https://www.quantisnow.com/insight/new-fortress-energys-flng-1-is-back-online-and-producing-6840985) 뒤 [10:04:48 접수](https://www.sec.gov/Archives/edgar/data/1749723/000174972326000192/0001749723-26-000192-index.htm)됐다. | 발표는 장전이다. 장중 공시를 새 사건으로 더하지 않았다. |
| MIMEDX | [회사 원문](https://www.sec.gov/Archives/edgar/data/1376339/000137633926000099/ex991-closingpressreleas.htm)에서 인수 완료와 현금·주식 조건을 확인했다. 12/28 [13:30 배포](https://www.globenewswire.com/news-release/2026/12/28/3427821/0/en/mimedx-completes-acquisition-of-sanara-medtech.html) 뒤 [13:32:02 접수](https://www.sec.gov/Archives/edgar/data/1376339/000137633926000099/0001376339-26-000099-index.htm)됐다. | 인수 합의와 완료는 서로 다른 조치다. 같은 완료 발표를 한 번만 센다. |

두 사례 모두 제목만으로는 날짜나 교환 비율을 다 알 수 없었다. 이번에는 피드 설명에도 단서가 있어 공시 첨부본과 대조할 수 있었다. **권장 순서**는 허용된 피드 본문 확인 → 필요한 경우에만 허용된 공식 원문 조회 → 주체·행동·대상·수치·조건과 발생일·발표일·접수일·최초 수신일 분리 → 반복 기사 묶기다. 시간대나 원문이 빠지면 추정하지 않는다. 화면에는 허용된 범위에서 출처·링크와 확인된 사실을 보여준다. 본문 복제와 외부 모델 전송은 따로 검토한다.

## 2. 실제 피드 표본

12/29 한국 시각 11:53에 공개 XML을 브라우저로 한 번씩 열었다. 이는 뉴욕 12/28 21:53이다. C와 동일하게 뉴욕 00:00 이상 19:40 미만의 행만 남겼다. 정규장은 09:30 이상 16:00 미만이다. 공시 피드의 시계는 접수 시각이다. 각 목록에서 표시 시각을 전부 확인했다. 배열의 맨 위가 최신이라는 가정은 쓰지 않았다.

| 기호 · 무료 경로 | 조회 KST | 전체 | 가장 이른 날~최근 일시 ET | 구간 행 | 장중 행 | 처리 |
|---|---|---:|---|---:|---:|---|
| [A · CDW 기업 발표](https://capitaldatawire.com/feeds/announcements.rss) | 11:53:06 | 50 | 12/22~12/28 17:27:58 | 18 | 2 | 접수번호 18개와 원문 확인 |
| [DV · 배당](https://capitaldatawire.com/feeds/announcements/dividend.rss) | 11:53:25 | 50 | 12/07~12/28 16:19:05 | 1 | 0 | A5와 같은 링크·GUID |
| [ER · 실적](https://capitaldatawire.com/feeds/announcements/results.rss) | 11:53:39 | 50 | 12/10~12/23 17:17:58 | 0 | 0 | 구간 밖 |
| [AMD · 기업 IR](https://ir.amd.com/news-events/press-releases/rss) | 11:53:08 | 10 | 10/06~12/08 16:05 | 0 | 0 | 구간 밖 |
| [SC · ScienceDaily 전체](https://www.sciencedaily.com/rss/all.xml) | 11:53:14 | 60 | 12/16~12/28 12:07:57 | 6 | 4 | 연구 소개, 미국 기업 조치 확인 불가 |
| [ST · 기술](https://www.sciencedaily.com/rss/top/technology.xml) | 11:53:31 | 60 | 12/10~12/28 11:53:48 | 1 | 1 | SC1과 같은 링크·GUID |
| [AR · Ars Technica](https://feeds.arstechnica.com/arstechnica/index) | 11:53:30 | 20 | 12/23~12/28 16:06:04 | 7 | 3 | 과거 통계·회고·연구 등. 장애 소식의 신규성 미확인 |
| [EN · EIA 새 자료](https://www.eia.gov/about/new/WNtest3.php) | 11:53:27 | 10 | 11/30~12/23 00:00 | 0 | 0 | 구간 밖. HTTP 주소, 자정은 정확한 발표 시각으로 쓰지 않음 |
| [EP · EIA 보도](https://www.eia.gov/rss/press_rss.xml) | 11:53:29 | 14 | 01/13~12/08 12:00 | 0 | 0 | 구간 밖. 상대 주소 |
| [FP · FDA 보도](https://www.fda.gov/about-fda/contact-fda/stay-informed/rss-feeds/press-releases/rss.xml) | 11:53:40 | 20 | 10/20~12/18 17:34:36 | 0 | 0 | 구간 밖 |
| [FR · FDA 회수](https://www.fda.gov/about-fda/contact-fda/stay-informed/rss-feeds/recalls/rss.xml) | 11:53:41 | 20 | 12/09~12/28 17:36 | 1 | 0 | HTTP 주소라 유효 표본에서 제외 |
| [DOJ · 경쟁 정책](https://www.justice.gov/news/rss?field_component=376&require_all=0&search_api_language=en&show_public_archived=0&type%5B0%5D=image_gallery&type%5B1%5D=press_release&type%5B2%5D=speech&type%5B3%5D=youtube_video) | 11:53:41 | 25 | 08/06~12/22 07:00 | 0 | 0 | 구간 밖 |
| **합계** | | **389** | | **34** | **10** | **비교 구간에 날짜만 있는 행 0** |

각 행 번호는 해당 구간에서 피드 순서대로 붙였다. SC1은 전체 XML의 여섯 번째, ST1은 네 번째다. [FDA 발표](https://www.fda.gov/safety/recalls-market-withdrawals-safety-alerts/south-asian-food-inc-issues-alert-uneviscerated-dry-silver-pomfret)는 회사·기관 발표일이 12/28로 일치하지만 피드의 HTTP 링크를 임의로 HTTPS로 바꿔 더하지 않았다. Ars의 [석탄 기사](https://arstechnica.com/science/2026/12/trumps-attempts-to-prop-up-coal-arent-working/)는 과거 자료를 해석한 글이다. 원문이 불명확한 건은 보류한다.

12개 모두 목록을 열었지만 검색 도구가 DOJ와 FDA XML 본문을 읽지 못해 브라우저에서 별도로 확인했다. 가장 이른 행은 모두 전날 이전이다. 중간 누락, 삭제, 수정, 시각 기본값, 피드 길이 제한은 배제할 수 없다. 0행은 그 목록의 비교 구간에서 찾지 못했다는 뜻이다. 한 거래일의 장후 표본으로 향후 공급이나 지연 시간을 보장하지 않는다.

**비교용 경로는 더하지 않았다.** CDW 기본 피드 40행 중 같은 구간 2행, 장중 0행으로 C와 같다. 11:54:07~11 KST에 별도로 확인한 기존 5개 기관 목록은 노동부 10·에너지정보청 21·연준 15·백악관 조치 30·백악관 설명자료 30행이다. 비교 구간 6행 중 장중 3행이었고 위 두 기업 조치와 같은 사건은 확인하지 못했다. 운영 DB의 전체 공시·뉴스 중복 검사까지 수행한 것은 아니다.

## 3. 중복률과 장중 순증

HTTPS 주소가 유효한 행에서 같은 링크의 두 번째 등장부터 중복이다. 사건은 같은 회사·조치·대상·시점을 한 번만 세고 변경이 확인된 후속 조치는 분리했다. 반복률은 (행 수 − 고유 수) / 행 수다. 0행은 계산하지 않는다. 광고, 순수 가상자산 동향, 연말 회고, 옛 발표 재전송은 새 사건에서 제외했다.

| 표본 | 주소 행 → 고유 | 주소 반복률 | 장중 주소 행 → 고유 | 장중 반복률 | 검토 후보 행 → 고유 사건 | 사건 반복률 |
|---|---:|---:|---:|---:|---:|---:|
| C의 14개 경로 | 95 → 93 | 2.11% | 48 → 46 | 4.17% | 18 → 15 | 16.67% |
| D의 12개 경로 | 33 → 31 | 6.06% | 10 → 9 | 10.00% | 11 → 10 | 9.09% |
| C와 D 산술 합집합 | 128 → 124 | 3.13% | 58 → 55 | 5.17% | 29 → 25 | 13.79% |

D의 HTTPS 표본을 경로별로만 보면 A 18개, DV 1개, SC 6개, ST 1개, AR 7개 모두 내부 주소 중복 0%다. A 단독의 후보 10건, DV 단독 1건도 각각 내부 중복 0%다. 배당과 기술 피드는 각각 넓은 피드에 겹쳐 순증 0건이다. 나머지 후보 0개 경로의 사건 반복률은 계산하지 않는다. 서로 다른 주소의 같은 사건은 원문·요약과 C의 검토 목록을 수동 대조했다. 주제만 비슷한 글을 자동으로 합치지 않았다. 전체 뉴스 시장의 중복률로 해석할 수 없다.

| 구간 ET | D 행 | D 고유 주소 | 장중 접수된 후보 | 앞선 발표 반영 후 D 추가 | C 첫 보도 | C 보도와 D 단서 합계 |
|---|---:|---:|---:|---:|---:|---:|
| 09:30~10:30 | 4 | 4 | 1 | 0 | 0 | 0 |
| 10:30~11:30 | 0 | 0 | 0 | 0 | 1 | 1 |
| 11:30~12:30 | 4 | 3 | 0 | 0 | 4 | 4 |
| 12:30~13:30 | 0 | 0 | 0 | 0 | 1 | 1 |
| 13:30~14:30 | 1 | 1 | 1 | 1 | 0 | 1 |
| 14:30~15:30 | 1 | 1 | 0 | 0 | 0 | 0 |
| 15:30~16:00 | 0 | 0 | 0 | 0 | 0 | 0 |
| **합계** | **10** | **9** | **2** | **1** | **6** | **7** |

A1·A2·A7·A8은 앞선 배포 시각을 반영했다. 장후 배당 가이던스는 [16:15 발표](https://www.globenewswire.com/en/news/banks-financial-services/reit), 차환은 [16:05 보도](https://www.streetinsider.com/Corporate%2BNews/Braemar%2BHotels%2Brefinances%2BCapital%2BHilton%2Bwith%2Blower%2Brate%2C%2Bfixed%2Bswap/27518834.html)로 장중 신규 근거를 찾지 못했다. 시각 대조용 외부 페이지를 새 피드나 후보로 더하지 않았다. 확인된 가장 이른 배포 시각이 전 세계 최초 보도임을 보장하지 않는다.

C의 15건은 보도 후보이고 D에서 추가한 10건은 기업의 자체 발표 단서다. 합계는 두 종류를 모두 센 참고치다. D의 후보 10개 발행사 중 관심 10개사에 해당한 회사는 0곳이다. 간접 영향은 미평가다. C에서 원제에 관심 기업이 나온 후보 3건과 발행사 수는 다른 지표다. 7개 구간 모두 **최초 수신·실제 화면 노출 미측정**이다. 시간당 10건, 마지막 30분 5건, 하루 100건 기준은 9.0의 연속 관측 전까지 보류한다.

### 공시 18건의 확인 근거

A의 GUID에서 제출번호를 읽고 하이픈을 제거한 뒤 아래 SEC 첨부 문서 경로와 대조했다. 18건 모두 일치하고 서로 다르다. 시각은 피드 기준이다. 직접 공시를 검토해 당일 새 발표 10건, 이전 발표 5건, 기타 제외 3건으로 나눴다. DV1은 A5와 같은 제출번호다.

| 행 | 시각 ET | SEC 원문 | 분류 | 판단 근거 |
|---|---|---|---|---|
| A1 | 17:27:58 | [NRXP](https://www.sec.gov/Archives/edgar/data/1719406/000143774926040778/ex_1062648.htm) | 후보 | 미 정부와 자회사 공동 연구계약. [07:00 발표](https://www.globenewswire.com/news-release/2026/12/28/3427655/0/en/nrx-pharmaceuticals-announces-cooperative-research-and-development-agreement-to-advance-rapid-depression-trial-for-active-duty-military.html)로 장전이다. |
| A2 | 17:03:20 | [III](https://www.sec.gov/Archives/edgar/data/1371489/000110465926141035/tm2632704d1_ex99-1.htm) | 후보 | 이사 선임, 효력은 2027-01-01. [16:20 발표](https://markets.financialcontent.com/wedbush/article/bizwire-2026-12-28-isg-names-steven-oakland-to-board-of-directors). |
| A3 | 17:00:29 | [NTHI](https://www.sec.gov/Archives/edgar/data/1979414/000182912626013858/neonctechnologies_ex99-1.htm) | 이전 | FDA 관련 회사 발표일이 12/23이다. |
| A4 | 16:59:50 | [DERM](https://www.sec.gov/Archives/edgar/data/1867066/000110465926141034/tm2632495d1_ex99-1.htm) | 이전 | 12/21 신용계약. 계약 종료로 단정하지 않는다. |
| A5 | 16:19:05 | [ARR](https://www.sec.gov/Archives/edgar/data/1428205/000142820526000140/prforjanuary2027commondivi.htm) | 후보 | 2027년 1월 배당 가이던스. 확정 지급으로 쓰지 않는다. DV1과 같다. |
| A6 | 16:04:11 | [BHR](https://www.sec.gov/Archives/edgar/data/1574085/000157408526000202/ex991capitalhiltonpr.htm) | 후보 | 호텔 담보대출 차환. 조건부 추가 인출액을 실행액에 더하지 않는다. |
| A7 | 13:32:02 | [MDXG](https://www.sec.gov/Archives/edgar/data/1376339/000137633926000099/ex991-closingpressreleas.htm) | 후보 | Sanara 인수 완료. [13:30 발표](https://www.globenewswire.com/news-release/2026/12/28/3427821/0/en/mimedx-completes-acquisition-of-sanara-medtech.html), 주당 현금 33달러와 MIMEDX 보통주 0.4735주. |
| A8 | 10:04:48 | [NFE](https://www.sec.gov/Archives/edgar/data/1749723/000174972326000192/nfeflng1update1227263.htm) | 후보 | 멕시코 해상 설비 재가동은 12/24, [발표는 12/28 09:20](https://wqow.marketminute.com/article/bizwire-2026-12-28-new-fortress-energys-flng-1-is-back-online-and-producing-lng-offshore-altamira). |
| A9 | 09:23:10 | [NUCL](https://www.sec.gov/Archives/edgar/data/2089283/000110465926140824/tm2632519d1_ex99-1.htm) | 후보 | 우라늄 사업 인수 본계약 체결. 인수 완료 여부는 별개다. |
| A10 | 09:17:02 | [PLAB](https://www.sec.gov/Archives/edgar/data/810136/000081013626000013/plabpr_dec2026repurchincr.htm) | 후보 | 최대 5천만 달러의 자사주 추가 매입 승인. 실제 매입액은 미확인이다. |
| A11 | 08:45:19 | [BMNR](https://www.sec.gov/Archives/edgar/data/1829311/000149315226058342/ex99-1.htm) | 제외 | 가상자산 보유 현황 중심. |
| A12 | 08:39:01 | [SLS](https://www.sec.gov/Archives/edgar/data/1390478/000110465926140812/tm2632741d1_ex99-1.htm) | 제외 | 주주 서한의 연간 실적 회고와 전망. 새 조치가 확인되지 않았다. |
| A13 | 08:30:21 | [NMAD](https://www.sec.gov/Archives/edgar/data/1335105/000149315226058336/ex99-1.htm) | 이전 | 매각 제한 관련 발표는 12/24이다. |
| A14 | 08:30:17 | [KAPA](https://www.sec.gov/Archives/edgar/data/1962011/000149315226058334/ex99-1.htm) | 제외 | 연말 사업 회고 중심. 별개의 신규 조치가 불확실하다. |
| A15 | 08:15:02 | [SGRY](https://www.sec.gov/Archives/edgar/data/1638833/000110465926140804/tm2632781d1_ex99-1.htm) | 후보 | 12/22 받은 제안에 대해 위원회가 새로 내린 판단이다. [12/28 공표 확인](https://www.sec.gov/Archives/edgar/data/1638833/000110465926140805/tm2632781d2_defa14a.htm). 거래 성사 전이다. |
| A16 | 08:00:48 | [SPEG](https://www.sec.gov/Archives/edgar/data/2028735/000121390026132810/ea031611001ex99-1.htm) | 이전 | 기업결합 본계약 발표는 12/23이다. |
| A17 | 07:08:00 | [XIFR](https://www.sec.gov/Archives/edgar/data/1603145/000110465926140786/tm2632419d1_ex99-3.htm) | 이전 | 현금 인수 관련 공동 발표는 12/24이다. |
| A18 | 07:05:33 | [TNXP](https://www.sec.gov/Archives/edgar/data/1430306/000149315226058301/ex99-1.htm) | 후보 | 의약품 보험 적용 계약 발표. 가입자 수는 처방 건수가 아니다. |

## 4. 본문 추출 검증

- **신규 공개 목록 관찰**　[CDW 기본 RSS](https://capitaldatawire.com/feeds/main.rss) 2건에서 브라우저가 해석한 description은 출처 표시 등을 포함해 3,766자와 2,916자였다. 기업 발표 A 18건은 276~705자였다. 양쪽 모두 별도 content:encoded 필드를 확인하지 못했다. 기본 RSS의 전문 제공 안내만 보고 모든 공시의 설명을 완전한 원문으로 간주하면 안 된다.
- **과거 실응답 재생**　6.2-B의 12/27 저장본 `replay-20261227T024225902864Z`를 읽기 전용으로 처리했다. [연준 파서](../backend/app/fed_feed.py)로 상세 HTML 15/15건에서 서로 다른 본문 184~3,278자를 얻었다. 메뉴·스크립트·연락처 등 점검 문자열 6종은 0건이었다. 184자짜리 안내에는 첨부표 데이터가 없다. 숫자는 추정하지 않는다.
- **기관 목록 재생**　[기존 파서](../backend/app/us_feeds.py)로 노동부 10/10, EIA 18/21, 백악관 조치 30/30, 설명자료 30/30으로 총 88/91건을 추출했다. EIA는 주소 무효 1건, 링크 충돌 2건을 거부했다. 연준까지 합쳐 103/106건에서 텍스트를 얻었다. 노동부와 EIA는 설명, 백악관은 본문 필드이므로 103건 모두 전문이라는 뜻은 아니다.
- **현재 앱 경계**　[일반 RSS 파서](../backend/app/rss_parse.py)는 제목·링크·시각만 남긴다. 합성 피드로 설명의 명령문이 결과에 섞이지 않고, 허용된 도메인이어도 다른 경로와 날짜 누락·일자뿐인 항목이 거부됨을 검증했다. 실제 외부 모델의 지시문 저항성·범용 광고 제거·자동 사건 추출 정확도는 시험하지 않았다.

## 5. 무료 이용 조건과 연결 결정

2026-12-29에 공개 안내와 약관을 점검했다. 조사 비용 0원, 카드·신규 계정·체험판 이용 0건이다. 아래는 프로젝트의 보수적인 처리 판단이다. '보류'는 권한을 확인하지 못했거나 앱에서 아직 승인하지 않은 경우다. 7일은 우리 보관 기준이다. 피드 구독 가능 여부만으로 기사 페이지 수집, DB 저장, API 재배포, 모델 전송을 허용하지 않는다.

| 출처와 공식 근거 | 자동 조회·본문 판독 | 7일 보관 | 원제·링크 표시 | JSON 재전달 | 외부 AI 입력 |
|---|---|---|---|---|---|
| CDW 자체 기사 [RSS](https://capitaldatawire.com/docs/rss) · [라이선스](https://capitaldatawire.com/copyright) | 공식 전문 피드 우선. 5분 간격 권장, ETag와 304 활용 | 현행 원제만. 전문 보관 미적용 | 출처·영구 링크, 앱은 AI 작성 표시 | 허용된 원제·출처·링크만. 원피드 복제 보류 | 보류 |
| CDW 기업 발표 A·DV·ER · [SEC 접근](https://www.sec.gov/search-filings/edgar-search-assistance/accessing-edgar-data) | 공식 피드는 제공. SEC는 식별 가능한 요청과 전체 초당 10회 이하 등 정책 준수. 발행사 저작물 별도 | 보류 | 원문 확인 링크만 조사. 앱 표시 보류 | 보류 | 보류 |
| [AMD IR](https://ir.amd.com/news-events/press-releases) · [사이트 조건](https://www.amd.com/en/legal/copyright.html) | RSS 열람. 사이트 개인 사용 제한, IR 별도 재사용 허용 미확인 | 보류 | 보류 | 보류 | 보류 |
| [ScienceDaily RSS](https://www.sciencedaily.com/newsfeeds.htm) · [조건](https://www.sciencedaily.com/terms.htm) | 공식 피드. 전문 게시 불가 | 보류 | 원형 유지·출처 필요. 제목만 떼거나 번역해 표시하지 않음 | 보류 | 보류 |
| [Ars RSS](https://arstechnica.com/rss-feeds/) · [Condé Nast](https://www.condenast.com/user-agreement) | 공개 목록 확인. 자동 수집·복제 제한으로 서비스 수집 제외 | 제외 | 보류 | 제외 | 제외 |
| [EIA RSS](https://www.eia.gov/tools/rssfeeds/) · [정책](https://www.eia.gov/about/copyrights_reuse.php) | 기관 자체 자료만. 주소·시각 먼저 검증 | 자체 자료 가능 | 출처·발행일, 번역 시 번역 주체·원문 링크 | 자체 자료 가능 | 보류 |
| [FDA RSS](https://www.fda.gov/about-fda/contact-fda/subscribe-podcasts-and-news-feeds) · [정책](https://www.fda.gov/about-fda/about-website/website-policies) | 기관 자체 자료와 회사 제공 회수문 구분 | 자체 자료 가능 | 기관 명의와 원문, 예외 제외 | 자체 자료 가능 | 보류 |
| [DOJ RSS](https://www.justice.gov/atr/news-feeds) · [정책](https://www.justice.gov/legalpolicies) | 공식 피드, 외부 자료 분리 | 자체 자료 가능 | 기관 출처 표시 | 자체 자료 가능 | 보류 |

[연준](https://www.federalreserve.gov/disclaimer.htm) 자체 자료는 예외 표시와 타사 자료를 분리하고 출처를 남긴다. [NVIDIA IR](https://investor.nvidia.com/investor-resources/rss/default.aspx)은 [사이트 조건](https://www.nvidia.com/en-us/about-nvidia/terms-of-service/)상 자동 접근 범위를 별도 확인해야 한다. [PR Newswire](https://www.prnewswire.com/terms-of-use/)는 자동 검색·스크래핑 제한으로 본문 수집 대상에서 제외했다. 두 곳은 12개 표본에 없고 공급량은 미측정이다.

**후속 제안**　CDW 자체 기사와 재사용 근거가 명확한 기관 자체 자료를 먼저 검토한다. 기업 발표는 SEC 8-K와 제출번호로 대조해 이미 처리한 자료에 원문 근거만 보강하는 방식이 적합하다. [현재 등록부](../backend/app/rss_sources.py) 변경, 원문 덤프, 운영 DB 쓰기, 실제 모델 요청, 새 피드 공개·배포는 모두 없었다. 8.0의 적용 범위는 별도 승인 후 결정한다.
