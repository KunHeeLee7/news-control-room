import { useState } from 'react'
import { loadTheme, saveTheme, showTheme } from '../lib/theme'
import { MoonIcon, SunIcon } from './Icons'

// 오른쪽 아래의 밝게·어둡게 버튼
export default function ThemeButton() {
  const [theme, setTheme] = useState(loadTheme)
  const next = theme === 'dark' ? 'light' : 'dark'
  const name = next === 'dark' ? '어둡게 보기' : '밝게 보기'
  const change = () => {
    setTheme(next)
    showTheme(next)
    saveTheme(next)
  }
  return (
    <button type="button" className="theme" aria-label={name} title={name} onClick={change}>
      {next === 'dark' ? <MoonIcon /> : <SunIcon />}
    </button>
  )
}
