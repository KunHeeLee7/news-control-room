// Run on trusted Vite builds only. See 프론트감사-5.7-A.md. Simulated unless --local explicitly selects a demo server.
import assert from 'node:assert/strict'
import { readFileSync } from 'node:fs'
import { join } from 'node:path'
import { setTimeout as delay } from 'node:timers/promises'
import { Script } from 'node:vm'
import { JSDOM } from 'jsdom'

const [demoDir, apiDir] = process.argv.slice(2)
const localPort = process.argv[4]==='--local' ? process.argv[5] : null
if(process.argv.includes('--local')) assert.ok(['8011','8012'].includes(localPort))
const origin = 'http://127.0.0.1:'+(localPort??'8011')
const at = '2026-12-26T20:00:00.123456+09:00'
const later = '2026-12-26T20:01:00.123456+09:00'
const companies = [{ticker:'NVDA', name_ko:'엔비디아'}, {ticker:'AAPL', name_ko:'애플'}]
const event = {
  id:'rule', revision:1, title_ko:'규정 1판', summary_ko:'본문 1판', published_at:at,
  importance:5, reliability:1, buzz:0.7, place:'hidden', major:false, status:'신규',
  key_label:'요건', key_value:'대상', compare_title:'', compare:[], why_ko:'이유',
  good_ko:'기회', worry_ko:'주의', updates:[], related:[], example_question:null,
}
const feed = {
  checked_at:at, fresh:[{...event,id:'feed',place:'new',title_ko:'일반 기사'}],
  major:[], past:[], sources:[{name:'출처A',ok:false,last_success_at:null}],
}
const pair = (ticker, revision=1) => [
  {kind:'event',label:'규정',published_on:'2026-12-26',section:'원문',
   article_id:revision,url:'https://example.org/rule/'+revision},
  {kind:'filing',label:'공시',published_on:'2026-02-24',section:'Item 1A',
   document_id:ticker,document_version:1,part_id:'risk-1',url:'https://example.org/'+ticker},
]
function cards(tickers, revision=1) {
  return {checked_at:at,analysis_status:'ready',items:[{
    event_id:'rule',revision,title_ko:'규정 '+revision+'판',
    matches:tickers.map(ticker=>({ticker,relation:ticker==='NVDA'?'indirect':'direct',
      reason_ko:ticker+' 이유 '+revision,unknown_ko:'미확인',evidence:pair(ticker,revision)})),
  }]}
}
const answer = (ticker,revision=1) => ({
  event_id:'rule',revision,ticker,answer_status:'answered',answer:ticker+' 응답',
  evidence:pair(ticker,revision),
})
const response = (data,status=200) => Response.json(data,{status})
const deferred = () => Promise.withResolvers()
const tests = []
const evidence = []
let ui
async function test(name,run) {
  try {
    await run()
    tests.push({name,ok:true})
  } catch(e) {
    tests.push({name,ok:false,error:e.message.replace(/\s+/g,' ').slice(0,190)})
  } finally {
    ui?.close()
    ui = undefined
  }
}
async function until(fn, label) {
  for(let i=0;i<(localPort?400:100);i++) {
    if(fn()) return
    await delay(15)
  }
  throw Error('timeout: '+label+' / '+ui?.text('main')?.slice(0,125))
}

function open({demo=false,picks=[],hash='',mock=()=>null}={}) {
  const dir = demo?demoDir:apiDir
  const html = readFileSync(join(dir,'index.html'),'utf8')
  const bundle = html.match(/src="\/(?:(?:demo|nvda)\/)?assets\/([\w.-]+\.js)"/)[1]
  const dom = new JSDOM(html,{url:'http://127.0.0.1:5173/'+hash,
    runScripts:'outside-only',pretendToBeVisual:true})
  const w = dom.window
  const one = q=>w.document.querySelector(q)
  const all = q=>[...w.document.querySelectorAll(q)]
  const text = q=>one(q)?.textContent??''
  const requests = []
  const timers = new Map()
  const setTimer = w.setTimeout.bind(w)
  const clear = w.clearTimeout.bind(w)
  let n=0
  w.setTimeout = (fn,ms,...args)=>{
    if(ms!==60000&&ms!==2500) return setTimer(fn,ms,...args) // 2500 is the demo clock's single check
    timers.set(--n,fn)
    return n
  }
  w.clearTimeout = id=>timers.delete(id)||clear(id)
  if(picks.length) w.localStorage.setItem('watch-tickers', JSON.stringify(picks))
  w.fetch = async (input,opts={})=>{
    const url=new URL(input)
    const path=url.pathname
    const body=opts.body?JSON.parse(opts.body):null
    const row={path,query:url.search,method:opts.method??'GET',body}
    requests.push(row)
    assert.equal(url.origin,origin)
    const tickers=url.searchParams.get('tickers')?.split(',')??[]
    let result = localPort
      ? await fetch(input,{...opts,signal:AbortSignal.timeout(6000),redirect:'error'})
      : await mock(path,body,tickers)
    if (!result) {
      if(path==='/events') result=response(feed)
      if(path==='/events/rule') result=response(event)
      if(path==='/companies') result=response(companies)
      if(path==='/briefings') result=response(cards(tickers))
      if(path==='/events/new') result=response({checked_at:later,events:[]})
      if(path==='/ask') result=response(body.ticker?answer(body.ticker):
        {answer:'일반 답변',event_ids:['feed'],source:null})
    }
    if(!result) throw Error('unknown path '+path)
    evidence.push({...row,status:result.status,result:await result.clone().json()})
    return result
  }
  const click = async q=>{
    const el=one(q)
    assert.ok(el,'missing '+q)
    el.click()
    await delay(35)
  }
  const type = async value=>{
    const area=one('main.on .detail textarea')??one('textarea')
    Object.getOwnPropertyDescriptor(w.HTMLTextAreaElement.prototype,'value').set.call(area,value)
    area.dispatchEvent(new w.Event('input',{bubbles:true}))
    await delay(20)
  }
  ui = {w,one,all,text,requests,click,type,close:()=>w.close(),
    submit:async value=>{await type(value); await click(one('main.on .detail textarea')?'.detail button[aria-label="보내기"]':'.list button[aria-label="보내기"]')},
    tick:async ()=>{
      await until(()=>timers.size>1,'60s timers registered')
      assert.equal(timers.size,2,'new events + company list')
      const due=[...timers.values()]
      timers.clear()
      await Promise.all(due.map(fn=>fn()))
      await delay(35)
    },
    // One minute passes: fire every registered 60s timer without waiting for slow replies.
    minute:async ()=>{
      await until(()=>timers.size>0,'60s timer registered')
      await delay(35)
      const due=[...timers.values()]
      timers.clear()
      due.forEach(fn=>fn())
      await delay(35)
    },
    timers:()=>timers.size,
    count:path=>requests.filter(x=>x.path===path).length,
    asks:()=>requests.filter(x=>x.path==='/ask').map(x=>x.body),
  }
  new Script(readFileSync(join(dir,'assets',bundle),'utf8')).runInContext(dom.getInternalVMContext())
  return ui
}
async function watch(mock,picks=['NVDA','AAPL']) {
  const u=open({picks,mock})
  await until(()=>u.one('.list .news'), 'watch')
  await u.click('.list .news h3 button')
  await until(()=>/본문|소식 버전을 확인/.test(u.text('.detail')), 'detail')
  return u
}
const tab = n=>'.tabs button:nth-child('+n+')'
if (localPort) {
  const port=Number(localPort)
  const health=await fetch(origin+'/health',{redirect:'error',signal:AbortSignal.timeout(6000)})
  const state=await health.json()
  assert.ok(health.ok && state.mode==='demo','Only start a separate demo server')
  if(port===8012) assert.equal(state.filing_search,'ready')
  const picks=port===8011?['CHIP','CARS']:['NVDA']
  const u=open({picks})
  try {
   await until(()=>u.one('.list .news'),'card')
   await u.click('.list .news h3 button')
   await until(()=>u.one('.detail textarea'),'detail')
   await u.minute()
   await until(()=>['/companies','/briefings','/events/new'].every(p=>evidence.some(r=>r.path===p)),'local fixtures')
   assert.deepEqual(evidence.find(r=>r.path==='/companies').result.map(c=>c.ticker).sort(),[...picks].sort())
   await u.submit('이 발표가 이 회사와 어떤 관련이 있어?')
   await until(()=>evidence.some(r=>r.path==='/ask'),'reply')
   await until(()=>!u.one('.detail button[aria-label="보내기"]').disabled,'rendered')
   console.log(port,evidence.map(r=>[r.method,r.path,r.status].join(' ')).join(', '))
   const get=p=>evidence.find(r=>r.path===p)?.result
   const cards=get('/briefings').items
   assert.equal(cards.length,1)
   const c=cards[0], a=get('/ask')
   assert.deepEqual(c.matches.map(m=>m.ticker).sort(),[...picks].sort())
   const detail=get('/events/'+c.event_id)
   assert.equal(detail.id,c.event_id)
   assert.equal(detail.revision,c.revision)
   assert.ok(u.text('.detail').includes(detail.summary_ko))
   assert.ok(!u.text('.detail').includes('소식 버전을 확인'))
   assert.ok(get('/events/new').checked_at)
   assert.equal(evidence.find(r=>r.path==='/events/new').query,'?since='+encodeURIComponent(get('/events').checked_at))
   assert.equal(get('/companies').length,picks.length)
   assert.ok(evidence.every(r=>r.status===200))
   assert.ok(c.matches.every(m=>m.evidence.length===2))
   assert.ok(a.event_id===c.event_id && a.revision===c.revision && a.answer_status==='answered')
   assert.equal(a.ticker,c.matches[0].ticker)
   assert.deepEqual(a.evidence,c.matches[0].evidence)
   assert.ok(u.text('.talk').includes(a.answer))
   assert.ok(u.all('.detail .links a').length>=2)
   console.log(c.event_id,c.revision,a.ticker,a.evidence[1].part_id,'matched, no sample banner')
   assert.ok(!u.text('.brand').includes('예시'))
  } finally { u.close() }
  process.exit(0)
}

await test('T03 demo marker, zero API requests',async()=>{
  const u=open({demo:true})
  await until(()=>u.one('.list .news'),'demo')
  assert.ok(u.text('.brand').includes('예시'))
  assert.equal(u.requests.length,0)
})
await test('T03 offline then retry, no sample news',async()=>{
  let down=true
  const u=open({mock:p=>{if(down&&p==='/events') throw Error('offline')}})
  await until(()=>u.text('main').includes('불러오지 못'),'outage')
  assert.ok(!u.text('.brand').includes('예시')&&!u.one('.news'))
  down=false
  await u.click('main button')
  await until(()=>u.text('.news').includes('일반 기사'),'retry')
})
await test('T04 delayed source, server major flag, 404',async()=>{
  const u=open({hash:'#home/unknown',mock:p=>p==='/events/unknown'?response({detail:'없음'},404):null})
  await until(()=>u.text('.detail').includes('없는 소식'),'404')
  assert.ok(u.text('.list').includes('출처A'))
  u.w.location.hash='major'
  await until(()=>u.text('.list').includes('아직 주요 소식이 없어요'),'major')
  assert.equal(u.all('.list .news').length,0)
})
await test('T05 cursor, retry, one timer, duplicate alert',async()=>{
  let count=0
  const u=open({mock:p=>{
    if(p==='/events/new') return ++count===2?response({detail:'장애'},503):
      response({checked_at:later,events:[feed.fresh[0]]})
  }})
  await until(()=>u.one('.list .news'),'feed')
  await u.tick(); await u.tick(); await u.tick()
  const queries=u.requests.filter(r=>r.path==='/events/new').map(r=>r.query)
  assert.deepEqual(queries,[at,later,later].map(ts=>'?since='+encodeURIComponent(ts)))
  assert.ok(u.text('.toast').includes('1개'))
  await u.click('.toast button')
  await until(()=>!u.one('.toast'),'close')
})
await test('T06 restore, ignore unknown, remove last ticker',async()=>{
  const u=open({picks:['NVDA','OLD']})
  await until(()=>u.text('.list').includes('NVDA 이유'),'restore')
  assert.equal(u.requests.find(r=>r.path==='/briefings').query,'?tickers=NVDA')
  await u.click('.side .pick')
  await until(()=>u.text('.list').includes('일반 기사'),'home')
  assert.deepEqual(Object.keys(u.w.localStorage),['watch-tickers'])
  assert.ok(!JSON.parse(u.w.localStorage.getItem('watch-tickers')).includes('NVDA'))
  assert.ok(u.requests.every(r=>r.method==='GET'))
})
await test('T07/T08 two tickers, one card, two source links',async()=>{
  const u=await watch()
  assert.equal(u.all('.list .news').length,1)
  assert.deepEqual(u.all('.detail .links a').map(a=>a.href),pair('NVDA').map(r=>r.url))
  assert.ok(u.all('.detail a').every(a=>a.target==='_blank'&&a.rel.includes('noopener')))
  await u.click(tab(2))
  assert.ok(u.text('.detail').includes('AAPL 이유')&&!u.text('.detail').includes('NVDA 이유'))
})
await test('T09 ignore late prior selection',async()=>{
  const slow=deferred()
  const u=open({picks:['NVDA'],mock:(p,_,ts)=>p==='/briefings'&&ts.length===1?slow.promise:null})
  await until(()=>u.count('/briefings')===1,'first')
  await u.click('.side .pick:nth-child(2)')
  await until(()=>u.text('.list').includes('애플'),'both')
  slow.resolve(response(cards(['NVDA'])))
  await delay(60)
  assert.ok(u.text('.list').includes('애플'))
})
await test('T10 global and event question scopes',async()=>{
  const u=open({hash:'#chat'})
  await until(()=>u.one('.list textarea'),'chat')
  await u.submit('전체')
  await until(()=>u.one('.talk .news'),'link')
  await u.click('.talk .news h3 button')
  await until(()=>u.one('.detail textarea'),'event')
  await u.submit('단건')
  assert.deepEqual(u.asks(),[
    {event_id:null,question:'전체',history:[]},
    {event_id:'feed',question:'단건',history:[]},
  ])
})
await test('T11 hold and failed answer do not enter history',async()=>{
  let n=0
  const u=await watch((p,b)=>{
    if(p!=='/ask') return
    if(++n===1) return response({...answer(b.ticker),answer_status:'insufficient_evidence',answer:'보류',evidence:[]})
    if(n===2) return response({detail:'일시 장애'},503)
  })
  await u.submit('질문1')
  await until(()=>u.one('.held'),'hold')
  await u.submit('질문2')
  await until(()=>u.text('.talk').includes('일시 장애'),'503')
  await u.click('.talk button')
  assert.equal(u.asks().length,3)
  assert.deepEqual(u.asks()[2].history,[])
})
await test('T12 limit, latest three turns and ticker isolation',async()=>{
  const u=await watch()
  await u.submit('  ');await u.submit('가'.repeat(501))
  assert.equal(u.count('/ask'),0)
  for(const question of ['가'.repeat(500),'둘','셋','넷','다섯']) {
    await u.submit(question)
    await until(()=>!u.one('.detail button[aria-label="보내기"]').disabled,'answer')
  }
  assert.deepEqual(u.asks()[4].history.map(m=>m.question),['둘','셋','넷'])
  await u.click(tab(2));await u.submit('애플')
  assert.deepEqual(u.asks()[5],{event_id:'rule',ticker:'AAPL',question:'애플',history:[]})
})

await test('T08 reject unsafe or incomplete evidence',async()=>{
  const data=cards(['NVDA','AAPL'])
  data.items[0].matches[0].evidence[1].url='not-a-web-link'
  data.items[0].matches[1].evidence.pop()
  const u=open({picks:['NVDA','AAPL'],mock:p=>p==='/briefings'?response(data):null})
  await until(()=>u.text('.list').includes('아직 확인하지 못한'),'pending')
  assert.equal(u.all('.list .news').length,0)
})
await test('T09 unavailable and retry to empty',async()=>{
  let outage=true
  const u=open({picks:['NVDA'],mock:p=>p==='/briefings'?
    response({checked_at:at,analysis_status:outage?'unavailable':'ready',items:[]}):null})
  await until(()=>u.text('.list').includes('공시를 확인할 수 없어요'),'outage')
  outage=false
  const retry=u.all('.list button').find(b=>b.textContent==='다시 시도')
  retry.click()
  await until(()=>u.text('.list').includes('확인된 소식이 아직 없어요'),'empty')
})
await test('T12 reject stale version reply',async()=>{
  const u=await watch(p=>p==='/ask'?response(answer('NVDA',2)):null)
  await u.submit('이전 질문')
  await until(()=>u.text('.talk').includes('소식 새로 불러오기'),'stale')
  assert.ok(!u.text('.talk').includes('NVDA 응답'))
})
await test('R1 old and new versions must not appear together',async()=>{
  const u=await watch(p=>p==='/events/rule'?
    response({...event, revision:2, title_ko:'규정 2판',summary_ko:'본문 2판',status:'후속'}):null)
  assert.ok(!(u.text('.detail').includes('NVDA 이유 1')&&u.text('.detail').includes('본문 2판')),
    'mixed: old evidence/heading and newer body')
  assert.ok(u.text('.detail').includes('소식 버전을 확인'))
  assert.equal(u.requests.find(r=>r.path==='/events/rule').query,'?include_revision=true')
})
await test('R2 discard delayed answer after changing company and returning',async()=>{
  const slow=deferred()
  const u=await watch(p=>p==='/ask'?slow.promise:null)
  await u.submit('이전 회사 질문')
  assert.equal(u.asks().length,1)
  await u.click(tab(2))
  assert.ok(u.text('.detail').includes('AAPL 이유'))
  slow.resolve(response(answer('NVDA')))
  await delay(60)
  assert.ok(!u.text('.talk').includes('NVDA 응답'))
  await u.click(tab(1))
  const old=u.text('.talk').includes('NVDA 응답')
  await u.submit('복귀 후 질문')
  assert.ok(!old&&u.asks().at(-1).history.length===0,
    'NVDA reply restored='+old+', next history='+u.asks().at(-1).history.length)
})
await test('R3 isolate unsent drafts across company tabs',async()=>{
  const u=await watch()
  await u.type('NVDA 전용 질문')
  await u.click(tab(2))
  assert.ok(u.text('.detail').includes('AAPL 이유'))
  const draft=u.one('.detail textarea').value
  await u.click('.detail button[aria-label="보내기"]')
  assert.ok(!draft&&u.asks().length===0,'draft='+draft+', sent to '+u.asks()[0]?.ticker)
})
await test('R4 pending watchlist can recover in place',async()=>{
  let ready=false
  const u=open({picks:['NVDA'],mock:p=>p==='/briefings'&&!ready?
    response({checked_at:at,analysis_status:'partial',items:[]}):null})
  await until(()=>u.text('.list').includes('아직 확인하지 못한'),'pending')
  assert.ok(u.text('.list').includes('확인된 소식이 아직 없어요. 관련이'))
  ready=true
  await u.minute()
  await u.minute()
  const retry=u.all('.list button').find(b=>b.textContent==='다시 시도')
  assert.ok(u.count('/briefings')>1||retry,'after 2 polls: briefings='+u.count('/briefings')+', retry='+!!retry)
  if(retry) retry.click()
  await until(()=>u.text('.list').includes('NVDA 이유'),'pending recovered')
  // Open + click, or open + one automatic refresh per minute (6.6.2).
  assert.equal(u.count('/briefings'),retry?2:3)
})
await test('R5 distinguish HTTP/network failure from filing outage',async()=>{
  const u=open({picks:['NVDA'],mock:p=>p==='/briefings'?response({detail:'서버 오류'},503):null})
  await until(()=>u.text('.list').includes('다시 시도'),'retry')
  assert.ok(!u.text('.list').includes('지금은 공시를 확인할 수 없어요'),'HTTP 503 shown as a filing outage')
})
await test('R6 reject a different pair for the same event revision',async()=>{
  const wrong=answer('NVDA')
  wrong.evidence[1].part_id='risk-9'
  wrong.evidence[1].document_version=2
  const u=await watch(p=>p==='/ask'?response(wrong):null)
  await u.submit('근거가 일치하나요?')
  await until(()=>!u.one('.detail button[aria-label="보내기"]').disabled,'reply')
  assert.ok(!u.text('.talk').includes('NVDA 응답'),'document version 1 in card but 2 in answer')
})
await test('R7 deselect while opening a company-only card',async()=>{
  const u=await watch(undefined,['NVDA'])
  await u.click('.side .pick')
  await until(()=>u.text('.list').includes('일반 기사'),'home')
  assert.ok(!u.one('main.on')&&!u.one('.detail'))
})
await test('C2 delayed reply even after returning to NVDA',async()=>{
  const slow=deferred()
  const u=await watch((p,b)=>p==='/ask'&&b.question==='이전'?slow.promise:null)
  await u.submit('이전')
  await u.click(tab(2));await u.click(tab(1))
  await u.submit('현재')
  await until(()=>u.text('.talk').includes('NVDA 응답'),'current')
  slow.resolve(response({...answer('NVDA'),answer:'늦은 답'}))
  await delay(60)
  assert.ok(!u.text('.talk').includes('늦은 답'))
  await u.submit('이어서')
  assert.deepEqual(u.asks().at(-1).history,[{question:'현재',answer:'NVDA 응답'}])
})
await test('C2 different event and back, no history or draft',async()=>{
  const u=await watch()
  await u.submit('이전')
  await until(()=>u.text('.talk').includes('NVDA 응답'),'answered')
  await u.type('쓰던 질문')
  u.w.location.hash='home/feed'
  await until(()=>u.text('.detail').includes('일반 기사'),'other event')
  u.w.location.hash='watch/rule'
  await until(()=>u.text('.detail').includes('NVDA 이유'),'return')
  assert.equal(u.one('.detail textarea').value,'')
  assert.ok(!u.text('.talk').includes('NVDA 응답'))
})
await test('C2 revision refresh keeps the draft and clears old turns',async()=>{
  let rev=1
  const u=await watch((p,b,ts)=>{
    if(p==='/briefings') return response(cards(ts,rev))
    if(p==='/events/rule') return response({...event,revision:rev,title_ko:'규정 '+rev+'판'})
    if(p==='/ask') return response(answer('NVDA',rev))
  })
  await u.submit('첫 질문')
  await until(()=>u.text('.talk').includes('NVDA 응답'),'first')
  rev=2
  await u.submit('버전 변경')
  await until(()=>u.text('.talk').includes('소식 새로 불러오기'),'stale')
  await u.type('이전 초안')
  await u.click('.talk button')
  await until(()=>u.text('.detail').includes('NVDA 이유 2'),'new revision')
  assert.equal(u.one('.detail textarea').value,'이전 초안')
  assert.ok(!u.text('.talk').includes('NVDA 응답')&&u.count('/ask')===2)
  await u.submit('새 질문')
  assert.deepEqual(u.asks().at(-1).history,[])
})
await test('C3 server, offline, filing and recovery without leaving watch',async()=>{
  let attempt=0
  const u=open({picks:['NVDA'],mock:p=>{
    if(p!=='/briefings') return
    if(++attempt===1) return response({detail:'장애'},503)
    if(attempt===2) throw Error('offline')
    if(attempt===3) return response({checked_at:at,analysis_status:'unavailable',items:[]})
  }})
  for(const msg of ['서버에서','네트워크','공시를 확인할 수 없어요']){
    await until(()=>u.text('.list').includes(msg),msg)
    u.all('.list button').find(b=>b.textContent==='다시 시도').click()
  }
  await until(()=>u.text('.list').includes('NVDA 이유'),'recovery')
  assert.equal(u.count('/briefings'),4)
  assert.equal(u.count('/events'),1)
  u.w.location.hash='home'
  await until(()=>u.text('.list').includes('일반 기사'),'general feed preserved')
})
await test('C4 older, missing or wrong identity held, matching detail recovers',async()=>{
  let attempt=0
  const u=await watch((p,_,ts)=>{
    if(p==='/briefings') return response(cards(ts,2))
    if(p==='/events/rule') {
      attempt++
      return response({...event,revision:[1,undefined,2,2][attempt-1],
        id:attempt===3?'other':'rule',summary_ko:attempt===4?'일치한 본문':'숨길 본문'})
    }
  })
  for(let i=1;i<=3;i++){
    await until(()=>attempt===i&&u.text('.detail').includes('소식 버전을 확인'),'unverified')
    assert.ok(!u.text('.detail').includes('숨길 본문'))
    u.all('.detail button').find(b=>b.textContent==='소식 새로 불러오기').click()
    await delay(60)
  }
  await until(()=>u.text('.detail').includes('일치한 본문'),'recovered')
})
await test('C5 source change: suppress result, reload pair, keep only the draft',async()=>{
  let changed=false
  const u=await watch((path,b,ts)=>{
    if(path==='/briefings' && changed) {
      const fresh=cards(ts)
      fresh.items[0].matches[0].evidence[1].part_id='risk-9'
      fresh.items[0].matches[0].reason_ko='새 근거'
      return response(fresh)
    }
    if(path==='/ask' && changed){
      const next=answer('NVDA')
      next.answer='새 문단 답변'
      next.evidence[1].part_id='risk-9'
      return response(next)
    }
  })
  await u.submit('이전 근거')
  await until(()=>u.text('.talk').includes('NVDA 응답'),'first')
  changed=true
  await u.submit('근거 변경')
  await until(()=>u.text('.talk').includes('근거가 달라요'),'hold')
  assert.ok(!u.text('.talk').includes('새 문단 답변'))
  await u.type('지난 근거의 초안')
  await u.click('.talk button')
  await until(()=>u.text('.detail').includes('새 근거'),'updated card')
  assert.equal(u.one('.detail textarea').value,'지난 근거의 초안')
  assert.ok(!u.text('.talk').includes('NVDA 응답'))
  await u.submit('재확인')
  await until(()=>u.text('.talk').includes('새 문단 답변'),'new answer')
  assert.deepEqual(u.asks().at(-1).history,[])
})
// 6.6.1-6.6.2: the open watch tab refreshes by itself.
await test('W1 judgement finished later appears in the open tab without a new event',async()=>{
  let done=false
  const u=open({picks:['NVDA','AAPL'],mock:p=>p==='/briefings'&&!done?
    response({...cards(['NVDA']),analysis_status:'partial'}):null})
  await until(()=>u.text('.list').includes('아직 확인하지 못한'),'one company judged')
  assert.ok(!u.text('.list .news').includes('애플')&&!u.text('.list').includes('확인된 소식이 아직 없어요'))
  done=true
  await u.minute()
  await until(()=>u.text('.list .news').includes('애플'),'second company in the open tab')
  assert.ok(!u.text('.list').includes('아직 확인하지 못한')&&!u.one('.toast'))
  assert.equal(u.all('.list .news').length,1)
  assert.deepEqual([u.count('/briefings'),u.count('/events/new')],[2,1])
})
await test('W2 failed refresh keeps card, detail and draft, then recovers by itself',async()=>{
  let state='ok'
  const u=await watch((p,_,ts)=>{
    if(p!=='/briefings'||state==='ok') return
    if(state==='network') throw Error('offline')
    return state==='server'?response({detail:'장애'},503):response({...cards(ts),checked_at:later})
  })
  await u.type('쓰던 질문')
  for(const [next,msg] of [['server','서버에서'],['network','네트워크']]){
    state=next
    await u.minute()
    await until(()=>u.text('.list').includes(msg),msg)
    assert.equal(u.all('.list .news').length,1)
    assert.ok(u.one('main.on .detail')&&u.text('.detail').includes('NVDA 이유'),'detail stays open')
    assert.equal(u.one('.detail textarea').value,'쓰던 질문')
    assert.ok(u.text('.list').includes('12월 26일 오후 8:00'),'last refresh time')
    assert.ok(u.all('.list button').some(b=>b.textContent==='다시 시도'))
  }
  state='back'
  await u.minute()
  await until(()=>u.text('.list').includes('12월 26일 오후 8:01'),'new refresh time')
  assert.ok(!/서버에서|네트워크/.test(u.text('.list')))
  assert.equal(u.one('.detail textarea').value,'쓰던 질문')
})
await test('W3 returning to the tab while the server is down keeps the last cards',async()=>{
  let down=false
  const u=open({picks:['NVDA'],mock:p=>p==='/briefings'&&down?response({detail:'장애'},503):null})
  await until(()=>u.text('.list').includes('NVDA 이유'),'cards')
  u.w.location.hash='home'
  await until(()=>u.text('.list').includes('일반 기사'),'home')
  down=true
  u.w.location.hash='watch'
  await until(()=>u.text('.list').includes('서버에서'),'failure shown')
  assert.ok(u.text('.list').includes('NVDA 이유'),'cards were wiped by a failed refresh')
  down=false
  u.all('.list button').find(b=>b.textContent==='다시 시도').click()
  await until(()=>!u.text('.list').includes('서버에서'),'retry')
  assert.ok(u.text('.list').includes('NVDA 이유'))
})
await test('W4 slow refresh never overlaps or replaces a newer selection',async()=>{
  const slow=deferred()
  let hold=false
  const u=open({picks:['NVDA','AAPL'],mock:(p,_,ts)=>p==='/briefings'&&hold&&ts.length===2?slow.promise:null})
  await until(()=>u.text('.list .news').includes('애플'),'both')
  hold=true
  await u.minute();await u.minute()
  assert.equal(u.count('/briefings'),2,'open + one refresh still waiting')
  await u.click('.side .pick:nth-child(2)')
  await until(()=>u.one('.list .news')&&!u.text('.list .news').includes('애플'),'NVDA only')
  slow.resolve(response(cards(['NVDA','AAPL'])))
  await delay(60)
  assert.ok(!u.text('.list .news').includes('애플'))
  assert.equal(u.count('/briefings'),3)
})
await test('W5 one timer per loop after switching tabs, companies and retrying',async()=>{
  const u=open({picks:['NVDA','AAPL'],mock:(p,_,ts)=>p==='/briefings'?
    response({...cards(ts),analysis_status:'partial'}):null})
  for(let i=0;i<3;i++){
    u.w.location.hash='watch'
    await until(()=>u.text('.list').includes('아직 확인하지 못한'),'watch')
    await u.click('.side .pick:nth-child(2)');await u.click('.side .pick:nth-child(2)')
    u.all('.list button').find(b=>b.textContent==='다시 시도').click()
    await delay(60)
    assert.equal(u.timers(),3,'new events + company list + open watch tab')
    u.w.location.hash='home'
    await until(()=>u.text('.list').includes('일반 기사'),'home')
    assert.equal(u.timers(),2,'new events + company list')
  }
  u.w.location.hash='watch'
  await until(()=>u.text('.list').includes('아직 확인하지 못한'),'watch again')
  await delay(35)
  const before=['/briefings','/events/new'].map(u.count)
  await u.minute()
  assert.deepEqual(['/briefings','/events/new'].map(u.count),before.map(n=>n+1))
})
await test('W6 same version again keeps turns, draft and the waiting answer',async()=>{
  const slow=deferred()
  const u=await watch((p,b)=>p==='/ask'&&b.question==='둘'?slow.promise:null)
  await u.submit('하나')
  await until(()=>u.text('.talk').includes('NVDA 응답'),'first answer')
  await u.submit('둘')
  await u.type('쓰던 질문')
  await u.minute()
  assert.equal(u.count('/briefings'),2)
  assert.equal(u.one('.detail textarea').value,'쓰던 질문')
  slow.resolve(response({...answer('NVDA'),answer:'둘의 답'}))
  await until(()=>u.text('.talk').includes('둘의 답'),'answer after a refresh')
  assert.ok(u.text('.talk').includes('NVDA 응답'))
  assert.deepEqual([u.count('/ask'),u.count('/events/rule')],[2,1])
})
await test('W7 page opened while the server is down recovers by itself, alerts included',async()=>{
  let down=true
  const u=open({picks:['NVDA'],mock:p=>{
    if(down) throw Error('offline')
    if(p==='/events/new') return response({checked_at:later,events:[feed.fresh[0]]})
  }})
  await until(()=>u.text('.list').includes('기업 목록을 불러오지 못했어요'),'outage')
  await u.minute()
  assert.ok(u.text('.list').includes('기업 목록을 불러오지 못했어요'),'still down')
  down=false
  await u.minute()
  await until(()=>u.text('.list').includes('NVDA 이유'),'cards without a click')
  await until(()=>u.timers()===3,'new events + company list + open watch tab')
  await u.minute()
  await until(()=>u.text('.toast').includes('1개'),'new event alert')
})
await test('W8 demo clock asks for new news only once',async()=>{
  const u=open({demo:true})
  await until(()=>u.one('.list .news'),'demo')
  assert.equal(u.timers(),1,'company list only')
  await u.click('.demo button:nth-child(4)')
  await u.minute()
  await until(()=>u.text('.toast').includes('새 소식'),'alert')
  assert.equal(u.timers(),1,'company list only')
})
// 6.6.3-6.6.4: a follow-up or new evidence arrives while the detail is open.
const none=status=>response({checked_at:at,analysis_status:status,items:[]})
function follow(extra=()=>null) {
  const s={rev:1,list:null}
  return [s,(p,b,ts)=>{
    const own=extra(p,b,ts)
    if(own) return own
    if(p==='/briefings') return s.list?s.list(ts):response(cards(ts,s.rev))
    if(p==='/events/rule') return response({...event,revision:s.rev,summary_ko:'본문 '+s.rev+'판'})
    if(p==='/ask') return response(answer(b.ticker,s.rev))
  }]
}
await test('V1 version judged again: old text hidden, typing uninterrupted, nothing sent',async()=>{
  const [s,mock]=follow()
  const u=await watch(mock)
  await u.submit('첫 질문')
  await until(()=>u.text('.talk').includes('NVDA 응답'),'answered')
  const box=u.one('.detail textarea')
  box.focus()
  await u.type('쓰던 질문')
  s.list=()=>none('partial')
  await u.minute()
  await until(()=>u.text('.detail').includes('엔비디아와의 관련이 다시 확인될 때까지 이전 설명은 숨겨 둘게요. 질문도 그때 보낼 수 있어요.'),'reason shown')
  assert.ok(!/NVDA 이유|본문 1판|NVDA 응답/.test(u.text('.detail')),'old explanation hidden')
  assert.equal(u.all('.detail .links a').length,0)
  assert.ok(u.one('.detail textarea')===box&&u.w.document.activeElement===box,'typing interrupted')
  assert.equal(box.value,'쓰던 질문')
  assert.ok(u.one('.detail button[aria-label="보내기"]').disabled)
  box.dispatchEvent(new u.w.KeyboardEvent('keydown',{key:'Enter',bubbles:true,cancelable:true}))
  await delay(35)
  assert.equal(u.count('/ask'),1)
  s.list=null
  s.rev=2
  await u.minute()
  await until(()=>/NVDA 이유 2[^]*본문 2판/.test(u.text('.detail')),'new version')
  assert.ok(u.one('.detail textarea')===box&&u.w.document.activeElement===box,'typing interrupted')
  assert.equal(box.value,'쓰던 질문')
  assert.ok(u.text('.detail').includes('읽는 동안 내용이 바뀌었어요')&&u.text('.detail').includes('앞 대화를 비웠어요'))
  assert.ok(!u.text('.talk').includes('NVDA 응답'))
  assert.equal(u.count('/ask'),1,'sent by itself')
  await u.click('.detail button[aria-label="보내기"]')
  assert.deepEqual(u.asks().at(-1),{event_id:'rule',ticker:'NVDA',question:'쓰던 질문',history:[]})
})
await test('V2 other company confirmed first: stay on the chosen company',async()=>{
  const [s,mock]=follow()
  const u=await watch(mock)
  await u.click(tab(2))
  await u.type('애플 질문')
  s.rev=2
  s.list=()=>response({...cards(['NVDA'],2),analysis_status:'partial'})
  await u.minute()
  await until(()=>u.text('.detail').includes('애플과의 관련이 다시 확인될 때까지'),'chosen company waiting')
  assert.ok(!/이유 [12]/.test(u.text('.detail')))
  assert.equal(u.one('.detail textarea').value,'애플 질문')
  assert.deepEqual(u.all('.detail .tabs button').map(b=>[b.textContent,b.getAttribute('aria-pressed')]),
    [['엔비디아','false'],['애플','true']])
  s.list=null
  await u.minute()
  await until(()=>u.text('.detail').includes('AAPL 이유 2'),'chosen company confirmed')
  assert.equal(u.one('.detail textarea').value,'애플 질문')
  await u.click(tab(1))
  assert.ok(u.text('.detail').includes('NVDA 이유 2')&&!u.one('.detail textarea').value,'tab switch still clears')
})
await test('V3 question waiting at the change can be asked again, never resent',async()=>{
  const slow=deferred()
  const [s,mock]=follow(p=>p==='/ask'&&s.rev===1?slow.promise:null)
  const u=await watch(mock)
  await u.submit('기다리던 질문')
  s.rev=2
  await u.minute()
  await until(()=>u.text('.detail').includes('NVDA 이유 2'),'new version')
  assert.ok(/기다리던 질문[^]*답을 받지 못했어요/.test(u.text('.talk')),'question lost')
  slow.resolve(response(answer('NVDA',1)))
  await delay(60)
  assert.ok(!u.text('.talk').includes('NVDA 응답'),'late answer of the old version')
  assert.equal(u.count('/ask'),1)
  await u.click('.talk button')
  await until(()=>u.text('.talk').includes('NVDA 응답'),'asked again')
  assert.deepEqual([u.asks().at(-1).history,u.all('.talk .q').length],[[],1])
})
await test('V4 evidence changed while waiting: the old-evidence answer stays hidden, even after a retry',async()=>{
  const slow=deferred()
  let changed=false
  const renew=r=>{r.evidence[1].part_id='risk-9';return r}
  const u=await watch((p,_,ts)=>{
    if(p==='/ask') return changed?response({...renew(answer('NVDA')),answer:'새 근거의 답'}):slow.promise
    if(p!=='/briefings'||!changed) return
    const next=cards(ts)
    renew(next.items[0].matches[0]).reason_ko='새 근거'
    return response(next)
  })
  await u.submit('기다리던 질문')
  changed=true
  await u.minute()
  await until(()=>u.text('.detail').includes('새 근거'),'new evidence')
  assert.ok(/기다리던 질문[^]*답을 받지 못했어요/.test(u.text('.talk')),'question lost')
  assert.equal(u.count('/ask'),1,'sent by itself')
  await u.click('.talk button')
  await until(()=>u.text('.talk').includes('새 근거의 답'),'asked again')
  slow.resolve(response(answer('NVDA')))
  await delay(60)
  assert.ok(!u.text('.talk').includes('NVDA 응답')&&u.text('.talk').includes('새 근거의 답'),'late answer of the old evidence')
  assert.equal(u.all('.talk .q').length,1)
})
await test('V5 judged unrelated after the change',async()=>{
  const [s,mock]=follow()
  const u=await watch(mock)
  await u.type('쓰던 질문')
  s.list=()=>none('ready')
  await u.minute()
  await until(()=>u.text('.detail').includes('바뀐 내용에서는 엔비디아와의 관련이 확인되지 않았어요'),'unrelated')
  assert.ok(!u.text('.detail').includes('NVDA 이유')&&!u.text('.detail').includes('아직'))
  assert.equal(u.one('.detail textarea').value,'쓰던 질문')
  u.all('.detail button').find(b=>b.textContent==='전체 뉴스에서 열기').click()
  await until(()=>u.w.location.hash==='#home/rule','general news')
})
await test('V6 address outside the list or reloaded while waiting, then it appears',async()=>{
  let status='ready'
  const u=open({picks:['NVDA'],hash:'#watch/rule',mock:p=>p==='/briefings'&&status?none(status):null})
  await until(()=>u.text('.detail').includes('소식 목록에는 없는 소식'),'not listed')
  assert.ok(!u.one('.detail textarea')&&!u.text('.detail').includes('나중에'))
  status='partial'
  await u.minute()
  await until(()=>u.text('.detail').includes('나중에 나올 수도 있어요'),'may appear later')
  status=null
  await u.minute()
  await until(()=>u.text('.detail').includes('NVDA 이유 1'),'listed')
  assert.ok(!u.text('.detail').includes('내용이 바뀌었어요'))
})
await test('V7 same version back after a gap keeps the conversation',async()=>{
  const [s,mock]=follow()
  const u=await watch(mock)
  await u.submit('첫 질문')
  await until(()=>u.text('.talk').includes('NVDA 응답'),'answered')
  s.list=()=>none('partial')
  await u.minute()
  await until(()=>!u.text('.detail').includes('NVDA 이유'),'gap')
  s.list=null
  await u.minute()
  await until(()=>u.text('.talk').includes('NVDA 응답'),'conversation back')
  assert.ok(!u.text('.detail').includes('내용이 바뀌었어요'))
  await u.submit('이어서')
  assert.deepEqual(u.asks().at(-1).history,[{question:'첫 질문',answer:'NVDA 응답'}])
})
// 6.6.5: the page is already open while the filings are being prepared.
await test('V8 companies registered later appear in the open page one by one',async()=>{
  let ready=0
  const u=open({picks:['NVDA','AAPL'],hash:'#watch',mock:p=>p==='/companies'?response(companies.slice(0,ready)):null})
  await until(()=>u.text('.list').includes('아직 고를 수 있는 기업이 없어요'),'not ready')
  await u.minute()
  assert.ok(u.text('.list').includes('아직 고를 수 있는 기업이 없어요'),'still not ready')
  assert.equal(u.count('/briefings'),0)
  ready=1
  await u.minute()
  await until(()=>u.text('.list').includes('NVDA 이유'),'first company')
  assert.equal(u.all('.side .pick').length,1)
  ready=2
  await u.minute()
  await until(()=>u.all('.side .pick').length===2,'second company')
  await until(()=>u.text('.list .news').includes('애플'),'news of the second company')
  assert.deepEqual(JSON.parse(u.w.localStorage.getItem('watch-tickers')),['NVDA','AAPL'])
})
await test('V9 older news collected late fills the open list only while it is at rest',async()=>{
  const old=(id,title_ko)=>({...event,id,title_ko,place:'past'})
  let lists={...feed,fresh:[],sources:[]}
  let news=[]
  const u=open({mock:p=>p==='/events'?response(lists):p==='/events/new'?response({checked_at:later,events:news}):null})
  await until(()=>u.text('.list').includes('새로 들어온 소식은 없어요'),'empty')
  lists={...lists,past:[old('a','지난 기사')]}
  await u.minute()
  await until(()=>u.text('.list').includes('지난 기사'),'late news without a reload')
  assert.ok(!u.one('.toast'))

  await u.click('.list .news h3 button') // reading a detail
  lists={...lists,past:[old('b','둘째 기사'),...lists.past]}
  await u.minute()
  assert.ok(!u.text('.list').includes('둘째 기사'),'detail open')
  await u.click('.detail .bar button')
  u.one('.list .in').scrollTop=300 // reading further down
  await u.minute()
  assert.ok(!u.text('.list').includes('둘째 기사'),'scrolled')
  u.one('.list .in').scrollTop=0
  await u.minute()
  await until(()=>u.text('.list').includes('둘째 기사'),'back at the top')

  news=[feed.fresh[0]]
  await u.minute()
  await until(()=>u.text('.toast').includes('1개'),'alert')
  news=[]
  const loads=u.count('/events')
  await u.minute()
  assert.ok(u.text('.toast').includes('1개'),'the alert waits for its button')
  assert.equal(u.count('/events'),loads)
})
await test('V10 newest announcement first, and the reason says whose it is',async()=>{
  const card=(event_id,day,tickers)=>{
    const [item]=cards(tickers).items
    return {...item,event_id,title_ko:day,matches:item.matches.map(m=>
      ({...m,evidence:[{...m.evidence[0],published_on:day},m.evidence[1]]}))}
  }
  const u=open({picks:['NVDA','AAPL'],mock:p=>p==='/briefings'?response({checked_at:at,analysis_status:'ready',
    items:[card('old','2026-10-08',['NVDA']),card('new','2026-12-24',['NVDA','AAPL']),card('mid','2026-12-16',['AAPL'])]}):null})
  await until(()=>u.all('.list .news').length===3,'cards')
  assert.deepEqual(u.all('.list .news h3').map(h=>h.textContent),['2026-12-24','2026-12-16','2026-10-08'])
  assert.deepEqual(u.all('.list .two').map(p=>p.textContent),['엔비디아 · NVDA 이유 1','AAPL 이유 1','NVDA 이유 1'])
})
await test('V11 only a short key value takes the large slot',async()=>{
  const long='화이트칼라 일자리 해외 이전 방지'
  const u=open({mock:p=>p==='/events'?response({...feed,fresh:[],past:[
    {...event,id:'long',place:'past',key_value:long},{...event,id:'rate',place:'past',key_value:'4.25%'}]}):null})
  await until(()=>u.all('.list .news').length===2,'cards')
  assert.deepEqual(u.all('.list .n').map(n=>n.textContent),['4.25%'])
  assert.ok(u.text('.list .news .sm').includes('요건 · '+long))
  await u.click('.list .news h3 button')
  assert.ok(!u.one('.detail .big')&&u.text('.detail .kv').includes(long))
  await u.click('.list .news:nth-of-type(2) h3 button')
  assert.equal(u.text('.detail .big'),'4.25%')
})
const baseline=tests.filter(t=>/^[TR]/.test(t.name))
assert.equal(baseline.length,20)
console.log('Baseline',baseline.filter(t=>t.ok).length,'/ 20')
for(const t of tests) console.log(t.ok?'PASS':'FAIL',t.name,t.error??'')
const failed=tests.filter(t=>!t.ok)
console.log(JSON.stringify({total:tests.length,passed:tests.length-failed.length,failed:failed.length}))
if(process.argv.includes('--traffic')) console.log(JSON.stringify(evidence))
process.exitCode=failed.length?1:0
