// 서버의 /companies에는 티커와 이름만 있다. 소개와 SEC 회사 번호는 여기에 직접 적는다.
const INFO = {
  AAPL: [320193, '아이폰, 맥, 아이패드 같은 기기와 앱스토어, 아이클라우드 같은 서비스를 만들어요.'],
  AMD: [2488, '데이터센터, PC, 게임에 쓰는 CPU와 GPU, 인공지능 가속기를 만들어요.'],
  AMZN: [1018724, '온라인 쇼핑몰과 클라우드 서비스(AWS), 광고, 구독 서비스를 운영해요.'],
  AVGO: [1730168, '통신과 데이터센터에 쓰는 반도체, 기업용 인프라 소프트웨어를 만들어요.'],
  GOOGL: [1652044, '구글의 모회사예요. 검색과 광고, 유튜브, 클라우드, 안드로이드를 운영해요.'],
  META: [1326801, '페이스북, 인스타그램, 왓츠앱을 운영하고 가상현실 기기도 만들어요.'],
  MSFT: [789019, '윈도우와 오피스, 클라우드 서비스 애저를 만들고 게임 사업도 해요.'],
  NFLX: [1065280, '영화와 시리즈를 보여주는 구독형 스트리밍 서비스를 운영해요.'],
  NVDA: [1045810, '인공지능을 학습시키고 돌리는 데 쓰는 그래픽칩(GPU)과 데이터센터용 시스템, 소프트웨어를 만들어요.'],
  TSLA: [1318605, '전기차와 에너지 저장 장치를 만들어요. 자율주행 기술과 로보택시, 로봇도 개발하고 있어요.'],
}

export function infoOf(ticker) {
  const [cik, intro] = Object.hasOwn(INFO, ticker) ? INFO[ticker] : []
  return {
    cik,
    intro: intro ?? '기업 소개는 아직 준비 중이에요.',
    // 새 보고서가 나와도 주소가 바뀌지 않도록 SEC의 연간 보고서 목록으로 연결한다.
    filings: cik && `https://www.sec.gov/cgi-bin/browse-edgar?action=getcompany&CIK=${String(cik).padStart(10, '0')}&type=10-K`,
  }
}

// SEC 공시 주소에 들어 있는 회사 번호. 공시가 아니면 null
export const cikOf = (url) => {
  const found = /^https:\/\/www\.sec\.gov\/Archives\/edgar\/data\/(\d+)\//.exec(url)
  return found && Number(found[1])
}
