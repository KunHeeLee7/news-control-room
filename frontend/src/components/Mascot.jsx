import { useContext } from 'react'
import { Mood } from '../lib/data'

// 관제실 캐릭터 토리. 머리는 관제실, 창문은 얼굴, 지붕의 등은 새 소식을 받는 안테나다. mood를 주지 않으면 지금 표정을 따라간다.
export default function Mascot({ mood }) {
  const now = useContext(Mood)
  return <span className={`toon ${mood ?? now}`}>{TORI}</span>
}

const TORI = (
    <svg viewBox="0 0 120 120" aria-hidden>
    <ellipse cx="60" cy="114" rx="27" ry="4" fill="#191f28" opacity=".09"/>
    <g className="all">
    <path d="M46 72h28l5 36q.6 5-4.500 5h-29q-5.100 0-4.500-5z" fill="#dfe6ff"/>
    <path d="M44.200 88h31.600l1.400 10H42.800z" fill="#6e8cfb"/>
    <g className="head">
    <path className="wave" d="M46 5q-6 7 0 15M74 5q6 7 0 15" fill="none" stroke="#ffb03a" strokeWidth="3" strokeLinecap="round"/>
    <path className="wave w2" d="M38 1q-10 11 0 23M82 1q10 11 0 23" fill="none" stroke="#ffb03a" strokeWidth="3" strokeLinecap="round"/>
    <path d="M60 28V15" stroke="#50589c" strokeWidth="4"/>
    <circle className="lamp" cx="60" cy="12.500" r="6" fill="#ffb03a"/>
    <rect x="34" y="25" width="52" height="12" rx="6" fill="#50589c"/>
    <path d="M24 33h72q8 0 6.500 8l-6 33q-1.500 7-9 7h-55q-7.500 0-9-7l-6-33q-1.500-8 6.500-8z" fill="#6e8cfb"/>
    <path d="M30 41h60q5 0 4 5l-4 22q-1 5-6 5H36q-5 0-6-5l-4-22q-1-5 4-5z" fill="#262f66"/>
    <path d="M34 45h9l-6 20-3-16z" fill="#fff" opacity=".1"/>
    <g className="open">
    <ellipse className="eye" cx="47" cy="55" rx="5.500" ry="7" fill="#fff"/>
    <ellipse className="eye" cx="73" cy="55" rx="5.500" ry="7" fill="#fff"/>
    </g>
    <path className="shut" d="M41 55q6 5 12 0M67 55q6 5 12 0" fill="none" stroke="#fff" strokeWidth="3.500" strokeLinecap="round"/>
    <path className="joy" d="M41 57q6-8 12 0M67 57q6-8 12 0" fill="none" stroke="#fff" strokeWidth="3.500" strokeLinecap="round"/>
    <ellipse cx="37.500" cy="64" rx="4" ry="2.600" fill="#ff9db0"/>
    <ellipse cx="82.500" cy="64" rx="4" ry="2.600" fill="#ff9db0"/>
    <path className="smile" d="M55.500 63q4.500 4.500 9 0" fill="none" stroke="#fff" strokeWidth="3" strokeLinecap="round"/>
    <ellipse className="mo" cx="60" cy="64.500" rx="4.500" ry="4" fill="#fff"/>
    </g>
    <path className="armL" d="M44 84q-10 4-10 14" fill="none" stroke="#a9bbff" strokeWidth="8" strokeLinecap="round"/>
    <path className="armR" d="M76 84q10 4 10 14" fill="none" stroke="#a9bbff" strokeWidth="8" strokeLinecap="round"/>
    <path className="upL" d="M44 85Q26 88 14 64" fill="none" stroke="#a9bbff" strokeWidth="8" strokeLinecap="round"/>
    <path className="upR" d="M76 85Q94 88 106 64" fill="none" stroke="#a9bbff" strokeWidth="8" strokeLinecap="round"/>
    </g>
    <g fill="none" stroke="#6e8cfb" strokeWidth="3" strokeLinecap="round" strokeLinejoin="round">
    <path className="zz" d="M94 24h8l-8 9h8"/>
    <path className="zz z2" d="M104 10h6l-6 7h6"/>
    </g>
    </svg>
)
