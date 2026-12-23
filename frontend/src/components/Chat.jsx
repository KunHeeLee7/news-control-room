import { useState } from 'react'
import ExternalLink from './ExternalLink'
import { SendIcon } from './Icons'

// 주고받은 대화. renderEvent를 주면 답변이 찾은 소식을 박스로 보여준다.
export function Talk({ talk, renderEvent }) {
  return (
    <div className="talk" aria-live="polite">
      {talk.map((m) => (
        <div key={m.id}>
          <div className="q">{m.question}</div>
          <div className="a">
            {m.answer ?? '찾고 있어요…'}
            {m.source && (
              <ExternalLink href={m.source.url}>
                원문: {m.source.source}, {m.source.label}
              </ExternalLink>
            )}
            {renderEvent && m.event_ids?.map(renderEvent)}
          </div>
        </div>
      ))}
    </div>
  )
}

// 질문창. examples는 아직 묻지 않은 예시 질문이다.
export function AskBox({ placeholder, examples = [], onAsk }) {
  const [text, setText] = useState('')

  const submit = (e) => {
    e.preventDefault()
    const question = text.trim()
    if (!question) return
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
            <button key={q} type="button" onClick={() => onAsk(q)}>
              {q}
            </button>
          ))}
        </div>
        <form onSubmit={submit}>
          <textarea
            rows="1"
            maxLength={500}
            aria-label="질문"
            placeholder={placeholder}
            value={text}
            onChange={(e) => setText(e.target.value)}
            onKeyDown={onKeyDown}
          />
          <button aria-label="보내기">
            <SendIcon />
          </button>
        </form>
        <p className="fine">AI의 해석은 틀릴 수 있어요. 매수·매도를 권하지 않아요.</p>
      </div>
    </div>
  )
}
