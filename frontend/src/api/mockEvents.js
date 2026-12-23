// 서버가 준비되기 전까지 쓰는 예시 소식. 값의 이름은 기획서(PRD)의 사건 카드와 같다.
// 숫자와 링크는 공식 발표와 기사에서 확인했다. importance와 buzz는 예시값이고, related의 제목은 한국어로 옮겨 적은 것이다.
export const MOCK_EVENTS = [
  {
    id: 'pce',
    status: '신규',
    title_ko: '미국 물가가 1년 전보다 3.8% 올랐어요',
    summary_ko: '10월 3.9%보다 조금 낮아졌어요. 한 달 전보다는 0.1% 올랐어요.',
    key_label: '11월 물가 상승률',
    key_value: '3.8%',
    published_at: '2026-12-23T22:30:00+09:00',
    importance: 5,
    reliability: 1,
    buzz: 0.8,
    compare_title: '10월과 비교하면',
    compare: [
      { label: '1년 전 대비', value: '3.9% → 3.8%' },
      { label: '한 달 전 대비', value: '0.3% → 0.1%' },
      { label: '식품·에너지 제외, 1년 전 대비', value: '3.3% → 3.4%' }
    ],
    why_ko: '연준이 금리를 정할 때 중요하게 보는 숫자예요. 목표인 2%보다 아직 높아요.',
    good_ko: '전체 물가 상승률이 10월보다 낮아졌어요.',
    worry_ko: '식품과 에너지를 뺀 물가는 오히려 더 올랐어요. 높은 금리가 오래갈 수 있어요.',
    updates: [
      {
        source: '미국 경제분석국(BEA)',
        label: '12월 23일 22:30 발표',
        url: 'https://www.bea.gov/news/2026/personal-income-and-outlays-november-2026'
      }
    ],
    related: [
      {
        publisher: 'CNBC',
        title_ko: '근원 물가 상승률, 3년 만에 가장 높아',
        url: 'https://www.cnbc.com/2026/12/23/pce-inflation-november.html'
      },
      {
        publisher: 'Fox Business',
        title_ko: '연준이 중시하는 물가, 11월에도 높은 수준',
        url: 'https://www.foxbusiness.com/economy/november-2026-pce-inflation-report'
      }
    ],
    example_question: '10월보다 나아진 거야?'
  },
  {
    id: 'gdp',
    status: '후속',
    title_ko: '미국 3분기 성장률, 4.3% 그대로예요',
    summary_ko: '11월 발표에서 바뀌지 않았어요. 2분기 2.2%보다는 높아요.',
    key_label: '3분기 경제성장률',
    key_value: '4.3%',
    published_at: '2026-12-23T22:30:00+09:00',
    importance: 4,
    reliability: 1,
    buzz: 0.6,
    compare_title: '지난 발표와 비교하면',
    compare: [
      { label: '성장률', value: '4.3% → 4.3%' },
      { label: '투자·수출', value: '올려 잡음' },
      { label: '소비', value: '내려 잡음' }
    ],
    why_ko: '미국 경제가 얼마나 빨리 커지는지 보여줘요. 금리와 기업 실적 전망에 영향을 줘요.',
    good_ko: '2분기보다 성장 속도가 빨라졌어요.',
    worry_ko: '소비는 지난 발표보다 덜 늘어난 것으로 나왔어요.',
    updates: [
      {
        source: '미국 경제분석국(BEA)',
        label: '12월 23일 22:30 · 3차 발표',
        url: 'https://www.bea.gov/news/2026/gdp-third-estimate-industries-corporate-profits-state-gdp-and-state-personal-income-3rd'
      },
      {
        source: '미국 경제분석국(BEA)',
        label: '11월 25일 · 2차 발표',
        url: 'https://www.bea.gov/news/2026/gdp-second-estimate-and-corporate-profits-3rd-quarter-2026'
      }
    ],
    related: [
      {
        publisher: 'The Tribune',
        title_ko: '미국 3분기 성장률 4.3%, 이전 발표와 같아',
        url: 'https://www.tribuneindia.com/news/business/us-real-gdp-rises-at-4-3-annual-rate-in-q3-2026-unchanged-from-previous-estimate'
      }
    ],
    example_question: '같은 숫자를 왜 또 발표해?'
  },
  {
    id: 'coal',
    status: '신규',
    title_ko: '수입 무연탄에 100% 관세가 붙어요',
    summary_ko: '2027년 1월 11일부터예요. 한국산에는 15%가 적용돼요.',
    key_label: '수입 무연탄 관세',
    key_value: '100%',
    published_at: '2026-12-22T06:29:00+09:00',
    importance: 3,
    reliability: 1,
    buzz: 0.3,
    compare_title: '이렇게 바뀌어요',
    compare: [
      { label: '기본 관세율', value: '100%' },
      { label: '한국·일본·대만·EU 등', value: '15%' },
      { label: '영국', value: '10%' },
      { label: '시작일', value: '2027년 1월 11일' }
    ],
    why_ko: '미국의 수입 규제가 원자재로 넓어지는 사례예요.',
    good_ko: '미국의 무연탄 생산 기업에는 유리할 수 있어요.',
    worry_ko: '무연탄을 수입해 쓰는 기업은 비용이 늘 수 있어요.',
    updates: [
      {
        source: '백악관',
        label: '12월 22일 06:29 공개',
        url: 'https://www.whitehouse.gov/presidential-actions/2026/12/adjusting-imports-of-anthracite-coal-into-the-united-states/'
      }
    ],
    related: [
      {
        publisher: 'Kitco News',
        title_ko: '트럼프, 수입 무연탄에 100% 관세 부과',
        url: 'https://www.kitco.com/news/off-the-wire/2026-12-21/trump-imposes-100-tariff-us-anthracite-coal-imports'
      },
      {
        publisher: 'Yahoo Finance',
        title_ko: '안보 위험을 이유로 무연탄에 100% 관세',
        url: 'https://finance.yahoo.com/economy/policy/articles/trump-imposes-100-tariff-u-225656111.html'
      }
    ],
    example_question: '한국도 100%가 적용돼?'
  },
  {
    id: 'bank',
    status: '신규',
    title_ko: '대형 은행 자본 기준이 2027년까지 유지돼요',
    summary_ko: '2026년 수준을 그대로 적용해요.',
    key_label: '대형 은행 추가 자본 기준',
    key_value: '유지',
    published_at: '2026-12-22T06:00:00+09:00',
    importance: 3,
    reliability: 1,
    buzz: 0.2,
    compare_title: '이렇게 적용돼요',
    compare: [
      { label: '2027년 말까지', value: '2026년 수준' },
      { label: '2028년 1월 1일부터', value: '새 기준' }
    ],
    why_ko: '은행이 쌓아야 하는 돈은 대출과 배당 여력에 영향을 줘요.',
    good_ko: '은행이 계획을 세우기 쉬워요.',
    worry_ko: '2028년부터는 새 기준에 맞춰야 해요.',
    updates: [
      {
        source: '미국 연준',
        label: '12월 22일 06:00 발표',
        url: 'https://www.federalreserve.gov/newsevents/pressreleases/bcreg20261221a.htm'
      }
    ],
    related: [
      {
        publisher: 'FF News',
        title_ko: 'JP모건·뱅크오브아메리카 추가 자본, 2026년 수준으로 제한',
        url: 'https://ffnews.com/news/fed-caps-big-bank-surcharge-ulys-017e9d08'
      },
      {
        publisher: 'Banking Dive',
        title_ko: '연준, 대형 은행 자본 규칙 최종 확정',
        url: 'https://www.bankingdive.com/news/fed-basel-gsib-surcharge-capital-requirements-bowman-barr-cook-jefferson-bank/876984/'
      }
    ],
    example_question: '새 기준은 언제부터야?'
  },
  {
    id: 'fed',
    status: '신규',
    title_ko: '연준이 금리를 0.25%p 올렸어요',
    summary_ko: '이제 4.00~4.25%예요. 위원 12명이 모두 찬성했어요.',
    key_label: '미국 기준금리 상단',
    key_value: '4.25%',
    published_at: '2026-12-10T04:00:00+09:00',
    importance: 5,
    reliability: 1,
    buzz: 0.5,
    compare_title: '이렇게 바뀌었어요',
    compare: [
      { label: '인상 폭', value: '0.25%p' },
      { label: '현재 금리', value: '4.00~4.25%' }
    ],
    why_ko: '미국 금리는 대출 이자와 환율, 주가에 두루 영향을 줘요.',
    good_ko: '물가 안정에 도움이 될 수 있어요.',
    worry_ko: '대출 이자 부담이 커질 수 있어요.',
    updates: [
      {
        source: '미국 연준',
        label: '12월 10일 04:00 발표',
        url: 'https://www.federalreserve.gov/newsevents/pressreleases/monetary20261209a.htm'
      }
    ],
    related: [
      {
        publisher: 'CNBC',
        title_ko: '12월 금리 결정 실시간 정리',
        url: 'https://www.cnbc.com/2026/12/09/fed-rate-decision-december-2026-live-updates.html'
      },
      {
        publisher: 'Kiplinger',
        title_ko: '12월 연준 회의 소식과 해설',
        url: 'https://www.kiplinger.com/investing/live/december-fed-meeting-2026-updates-and-commentary'
      },
      {
        publisher: 'U.S. Bank',
        title_ko: '올해 두 번째 금리 인상, 2027년 두 번 더 예고',
        url: 'https://www.usbank.com/investing/financial-perspectives/market-news/federal-reserve-interest-rate.html'
      }
    ],
    example_question: '몇 명이 찬성했어?'
  }
]

// 예시 질문의 답
export const MOCK_ANSWERS = {
  pce: '전체 상승률은 3.9%에서 3.8%로 낮아졌어요. 다만 식품과 에너지를 빼면 3.3%에서 3.4%로 높아졌어요.',
  gdp: '같은 분기를 더 많은 자료로 다시 계산해서 발표하기 때문이에요. 11월 25일이 2차, 12월 23일이 3차 발표예요.',
  coal: '아니에요. 한국산은 기존 관세를 포함해 15%가 되도록 정했어요.',
  bank: '2028년 1월 1일부터예요. 그전까지는 2026년 수준을 유지해요.',
  fed: '위원 12명이 모두 찬성했어요.'
}

// 전체 채팅에서 소식을 찾을 때 쓰는 단어. 실제로는 RAG가 이 일을 맡는다.
export const MOCK_KEYWORDS = {
  pce: [ '물가', '인플레이션', 'pce', '소비' ],
  gdp: [ '성장률', 'gdp', '성장', '경기' ],
  coal: [
    '관세',   '석탄',
    '무연탄', '수입',
    '무역',   '트럼프',
    '백악관'
  ],
  bank: [ '은행', '자본', 'jp모건', '연준', '규제' ],
  fed: [ '금리', '연준', '인상', 'fomc', '기준금리' ]
}
