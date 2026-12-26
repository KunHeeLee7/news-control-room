// 서버가 준비되기 전까지 쓰는 관심 기업 예시. 값은 API 명세서의 맞춤 카드 예시를 옮겼다.
export const MOCK_COMPANIES = [
  { ticker: 'NVDA', name_ko: '엔비디아' },
  { ticker: 'AAPL', name_ko: '애플' }
]

export const MOCK_BRIEFINGS = [
  {
    event_id: 'export-rule-20231017',
    revision: 1,
    title_ko: '미국, 첨단 반도체 수출 통제 기준 변경',
    matches: [
      {
        ticker: 'NVDA',
        relation: 'indirect',
        reason_ko: '미국 발표와 엔비디아 공시는 모두 첨단 반도체의 중국 수출 허가 요건과 관련된다.',
        unknown_ko: '새 기준이 개별 제품에 적용되는지와 매출 영향은 추가 확인이 필요하다.',
        evidence: [
          {
            kind: 'event',
            article_id: 1,
            published_on: '2023-10-17',
            section: 'pp. 1–2',
            label: 'BIS 2023-10-17',
            url: 'https://www.bis.gov/media/documents/2023.10.17-bis-press-release-acs-sme-rules-final-js.pdf'
          },
          {
            kind: 'filing',
            document_id: 'nvda-fy23',
            document_version: 1,
            part_id: 'risk-151',
            published_on: '2023-02-24',
            section: 'Item 1A',
            label: 'NVIDIA FY2023 10-K · Item 1A',
            url: 'https://www.sec.gov/Archives/edgar/data/1045810/000104581023000017/nvda-20230129.htm'
          }
        ]
      }
    ]
  }
]
