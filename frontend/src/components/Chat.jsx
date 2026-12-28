import { useState } from 'react'
import Evidence from './Evidence'
import ExternalLink from './ExternalLink'
import { SendIcon } from './Icons'

const MAX = 500 // 서버가 받는 질문 길이

// 주고받은 대화. renderEvent를 주면 답변이 찾은 소식을 박스로 보여준다.
// 실패한 질문은 다시 묻고(onRetry), 소식이 바뀌어 버린 답변은 소식을 새로 불러온다(onReload).
export function Talk({ talk, renderEvent, onRetry, onReload }) {
  const busy = talk.some((m) => m.waiting)
  return (
    <div className="talk" aria-live="polite">
      {talk.map((m, index) => (
        <div key={m.id}>
          {(m.historyReset || (!m.archived && talk[index - 1]?.archived)) && (
            <p className="sm" role="status">
              이전 대화를 확인할 수 없어 여기서 새 대화를 시작했어요. 이어서 물으려면 기업명이나 소식 내용을 함께 적어 주세요.
            </p>
          )}
          <div className="q">{m.question}</div>
          <div className="a">
            {m.answer_status === 'insufficient_evidence' && <span className="held">답변 보류</span>}
            {m.waiting ? '찾고 있어요…' : (m.answer ?? m.error)}
            {m.source && (
              <ExternalLink href={m.source.url}>
                원문: {m.source.source}, {m.source.label}
              </ExternalLink>
            )}
            {m.evidence?.length > 0 && <Evidence evidence={m.evidence} />}
            {renderEvent && m.event_ids?.map(renderEvent)}
            {m.error && !m.needsChange && !m.archived && (
              <button type="button" disabled={busy} onClick={() => (m.stale ? onReload() : onRetry(m))}>
                {m.stale ? '소식 새로 불러오기' : '다시 시도'}
              </button>
            )}
          </div>
        </div>
      ))}
    </div>
  )
}

// 질문창. examples는 아직 묻지 않은 예시 질문이다. 답을 기다리는 동안(busy)에는 적어 둘 수만 있고 보내지 않는다.
export function AskBox({ placeholder, examples = [], busy, onAsk }) {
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
      <div>
        <div className="chips">
          {examples.map((q) => (
            <button key={q} type="button" disabled={busy} onClick={() => onAsk(q)}>
              {q}
            </button>
          ))}
        </div>
        <form onSubmit={submit}>
          <textarea
            rows="1"
            maxLength={MAX}
            aria-label="질문"
            placeholder={placeholder}
            value={text}
            onChange={(e) => setText(e.target.value)}
            onKeyDown={onKeyDown}
          />
          <button aria-label="보내기" disabled={busy}>
            <SendIcon />
          </button>
        </form>
        <p className="fine">
          {text.length < MAX ? 'AI의 해석은 틀릴 수 있어요. 매수·매도를 권하지 않아요.' : `질문은 ${MAX}자까지 쓸 수 있어요.`}
        </p>
      </div>
    </div>
  )
}
