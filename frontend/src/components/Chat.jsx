import { useState } from 'react'
import { useData } from '../lib/data'
import { go } from '../lib/nav'
import { sourcesOf } from '../lib/talk'
import { timeAgo } from '../lib/time'
import Evidence from './Evidence'
import ExternalLink from './ExternalLink'
import { SendIcon } from './Icons'
import Mascot from './Mascot'
import { RowButton } from './Small'

const MAX = 500 // 서버가 받는 질문 길이

// 답이 찾은 소식. 누르면 소식으로 가고, 돌아오면 보던 채팅이 다시 나온다.
function Found({ id }) {
  const { eventOf, now } = useData()
  const event = eventOf(id)
  if (!event) return null
  return (
    <RowButton
      data-f={`found-${id}`}
      kind="찾은 소식"
      title={event.title_ko}
      from={timeAgo(event.published_at, now)}
      onClick={() => go(`home/${id}`, { from: '채팅' })}
    />
  )
}

// 주고받은 대화. 실패한 질문은 다시 묻고(onRetry), 소식이 바뀌어 버린 답변은 소식을 새로 불러온다(onReload).
export function Talk({ talk, canRetry, onRetry, onReload }) {
  // 방에 들어온 뒤에 생긴 문답만 떠오르게 한다.
  const [seen] = useState(() => Math.max(0, ...talk.filter((m) => !m.waiting).map((m) => m.id)))
  return (
    <div className="talk" aria-live="polite">
      {talk.map((m, index) => {
        const msg = m.id > seen ? ' msg' : ''
        return (
          <div key={m.id}>
            {(m.historyReset || (!m.archived && talk[index - 1]?.archived)) && (
              <p className="sm" role="status" style={{ marginTop: 24 }}>
                이전 대화를 확인할 수 없어 여기서 새 대화를 시작했어요. 이어서 물으려면 기업명이나 소식 내용을 함께 적어 주세요.
              </p>
            )}
            <div className={'q' + msg}>{m.question}</div>
            <div className={'ans' + msg}>
              <Mascot mood={index < talk.length - 1 ? 'idle' : undefined} />
              <div>
                {m.answer_status === 'insufficient_evidence' && <span className="held">답변 보류</span>}
                {m.waiting && m.draft ? (
                  <p aria-busy="true">{m.draft} <span className="dots" aria-hidden="true"><i /><i /><i /></span></p>
                ) : m.waiting ? (
                  <span className="dots" role="status" aria-label="답을 찾고 있어요"><i /><i /><i /></span>
                ) : (
                  <p>{m.answer ?? m.error}</p>
                )}
                {m.basis === 'general' && <p className="sm">모아둔 자료에는 없어서 AI가 아는 일반 지식으로 답했어요.</p>}
                {m.source && (
                  <ExternalLink className="src" href={m.source.url}>
                    원문: {m.source.source}, {m.source.label}
                  </ExternalLink>
                )}
                {(m.evidence?.length > 0 || m.extra_evidence?.length > 0) && <Evidence evidence={sourcesOf(m)} extra={m.extra_evidence} />}
                {m.event_ids?.length > 0 && <div className="box">{m.event_ids.map((id) => <Found key={id} id={id} />)}</div>}
                {m.error && !m.needsChange && !m.archived && (
                  <div className="acts">
                    <button type="button" disabled={!m.stale && !canRetry(m)} onClick={() => (m.stale ? onReload() : onRetry(m))}>
                      {m.stale ? '소식 새로 불러오기' : m.old ? '다시 묻기' : '다시 시도'}
                    </button>
                  </div>
                )}
              </div>
            </div>
          </div>
        )
      })}
    </div>
  )
}

// 질문창. examples는 눌러서 바로 물을 수 있는 예시다. 답을 기다리는 동안(busy)에는 적어 둘 수만 있고 보내지 않는다.
export function AskBox({ room, placeholder, note, examples = [], busy, onAsk }) {
  const [text, setText] = useState('')

  const submit = (e) => {
    e.preventDefault()
    const question = text.trim()
    if (!question || question.length > MAX || busy) return
    setText('')
    onAsk(question)
  }
  // Enter는 보내기, Shift+Enter는 줄바꿈. 한글을 조합하는 중에는 보내지 않는다.
  const onKeyDown = (e) => {
    if (e.key === 'Enter' && !e.shiftKey && !e.nativeEvent.isComposing) submit(e)
  }

  return (
    <div className="dock">
      {examples.length > 0 && (
        <div className="acts">
          {examples.map((q) => (
            <button key={q} type="button" disabled={busy} data-f={`ex-${q}`} onClick={() => onAsk(q)}>
              {q}
            </button>
          ))}
        </div>
      )}
      {note && <p className="to">{note}</p>}
      <form onSubmit={submit}>
        <textarea
          rows="1"
          maxLength={MAX}
          aria-label="질문"
          placeholder={placeholder}
          data-f={`ask-${room}`}
          value={text}
          onChange={(e) => setText(e.target.value)}
          onKeyDown={onKeyDown}
        />
        <button aria-label="보내기" disabled={busy} data-f={`send-${room}`}>
          <SendIcon />
        </button>
      </form>
      <p className="fine">
        {text.length < MAX ? 'AI의 해석은 틀릴 수 있어요. 매수·매도를 권하지 않아요.' : `질문은 ${MAX}자까지 쓸 수 있어요.`}
      </p>
    </div>
  )
}

// 소식이나 기업 화면의 질문창. 보내면 그 채팅방이 열리고, 이미 나눈 대화가 있으면 바로 갈 수 있다.
export function AskHere({ room, what, about, ...rest }) {
  const { talks, ask, here } = useData()
  const count = talks[room]?.length
  const note = count ? (
    <button type="button" data-f="resume" onClick={() => go(room, { from: here })}>
      {what} 이어서 보기 · 질문 {count}개
    </button>
  ) : (
    `질문을 보내면 ${what}이 열려요.`
  )
  const waiting = talks[room]?.some((m) => m.waiting)
  return <AskBox {...rest} room={room} note={note} busy={rest.busy || waiting} onAsk={(q) => ask(about, q)} />
}
