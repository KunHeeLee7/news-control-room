// 서버가 준비되기 전까지 쓰는 관심 기업 예시. 값은 API 명세서의 맞춤 카드 예시를 옮겼다.
export const MOCK_COMPANIES = [
  { ticker: 'NVDA', name_ko: '엔비디아' },
  { ticker: 'AAPL', name_ko: '애플' }
]

// 관심 기업 상세의 "이 소식 자세히"에 쓰는 일반 설명. 전체 뉴스의 예시 목록에는 넣지 않는다.
export const MOCK_BRIEFING_EVENT = {
  id: 'export-rule-20231017',
  revision: 1,
  status: '신규',
  title_ko: '미국, 첨단 반도체 수출 통제 기준 변경',
  summary_ko: '미국이 중국 등으로 수출하는 첨단 반도체의 통제 기준을 변경한다고 발표했다.',
  key_label: '발표 기관',
  key_value: '미국 상무부 BIS',
  published_at: '2023-10-17T14:00:00Z',
  importance: 3,
  reliability: 1,
  buzz: 0,
  place: 'past',
  major: false,
  compare_title: '',
  compare: [],
  why_ko: '수출 허가가 필요한 범위가 달라질 수 있다.',
  good_ko: '공개된 기준을 바탕으로 적용 조건을 확인할 수 있다.',
  worry_ko: '개별 제품에 미치는 영향은 추가 확인이 필요하다.',
  updates: [
    {
      source: '미국 상무부 BIS',
      label: 'BIS 2023-10-17',
      url: 'https://www.bis.gov/media/documents/2023.10.17-bis-press-release-acs-sme-rules-final-js.pdf'
    }
  ],
  related: [],
  example_question: null
}

// 관심 기업 예시 질문의 답
export const MOCK_COMPANY_ANSWERS = {
  '이 발표가 엔비디아와 어떤 관련이 있어?':
    '두 자료 모두 첨단 반도체의 중국 수출 허가 요건을 다뤄요. 새 기준이 어떤 제품에 적용되는지는 더 확인해야 해요.'
}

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
