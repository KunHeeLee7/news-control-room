import { readJson, writeJson } from './storage.js'

const KEY = 'theme'

// 직접 고른 적이 없으면 컴퓨터 설정을 따른다.
export function loadTheme() {
  const saved = readJson(KEY)
  if (saved === 'dark' || saved === 'light') return saved
  return window.matchMedia?.('(prefers-color-scheme: dark)').matches ? 'dark' : 'light'
}

export const showTheme = (theme) => {
  document.documentElement.dataset.theme = theme
}

export const saveTheme = (theme) => writeJson(KEY, theme)
