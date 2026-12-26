import { StrictMode } from 'react'
import { createRoot } from 'react-dom/client'
import './index.css'
import App from './App.jsx'
import { loadPicked } from './lib/watchlist'

// 고른 기업이 있으면 관심 기업부터 연다. 없으면 전체 뉴스가 열린다.
if (!location.hash && loadPicked().length) history.replaceState(null, '', '#watch')

createRoot(document.getElementById('root')).render(
  <StrictMode>
    <App />
  </StrictMode>,
)
