const line = { fill: 'none', strokeLinecap: 'round', strokeLinejoin: 'round', 'aria-hidden': true }

export const PaperIcon = () => (
  <svg width="18" height="18" viewBox="0 0 20 20" stroke="currentColor" strokeWidth="1.6" {...line}>
    <path d="M2.5 3.5h12v11a2 2 0 0 0 2 2h-12a2 2 0 0 1-2-2zM14.5 7.5h3v7a2 2 0 0 1-2 2M5.5 7h6M5.5 10h6M5.5 13h3.5" />
  </svg>
)
export const BuildingIcon = () => (
  <svg width="18" height="18" viewBox="0 0 20 20" stroke="currentColor" strokeWidth="1.6" {...line}>
    <path d="M3.5 16.5v-12a1 1 0 0 1 1-1h5a1 1 0 0 1 1 1v12M10.5 8.5h5a1 1 0 0 1 1 1v7M2 16.5h16M6.2 7h1.6M6.2 10h1.6M6.2 13h1.6M13.5 11.5v0M13.5 14v0" />
  </svg>
)
export const BubbleIcon = () => (
  <svg width="18" height="18" viewBox="0 0 20 20" stroke="currentColor" strokeWidth="1.6" {...line}>
    <path d="M10 3c4.4 0 7.5 2.8 7.5 6.4s-3.1 6.4-7.5 6.4c-.9 0-1.8-.1-2.6-.4L3.5 17l.9-3.2C3.2 12.7 2.5 11.1 2.5 9.4 2.5 5.8 5.6 3 10 3z" />
  </svg>
)
export const MenuIcon = () => (
  <svg width="20" height="14" viewBox="0 0 20 14" stroke="currentColor" strokeWidth="2" {...line}>
    <path d="M1 1h18M1 7h18M1 13h18" />
  </svg>
)
export const BackIcon = () => (
  <svg width="9" height="16" viewBox="0 0 9 16" stroke="currentColor" strokeWidth="2" {...line}>
    <path d="M8 1 1 8l7 7" />
  </svg>
)
export const SendIcon = () => (
  <svg width="16" height="18" viewBox="0 0 16 18" stroke="#fff" strokeWidth="2.4" {...line}>
    <path d="M8 17V1M1 8l7-7 7 7" />
  </svg>
)
export const OutIcon = () => (
  <svg width="14" height="14" viewBox="0 0 14 14" stroke="#8b95a1" strokeWidth="1.8" {...line}>
    <path d="M5 2H2v10h10V9M8 1h5v5M13 1 6 8" />
  </svg>
)
// 주요 소식 표시
export const FlagIcon = ({ size = 18, filled = false }) => (
  <svg width={size} height={size} viewBox="0 0 20 20" stroke="currentColor" strokeWidth={filled ? 2.2 : 1.6} {...line}>
    <path d="M4.5 17.5v-14" />
    <path d="M4.5 3.5h11.5l-2.8 4 2.8 4H4.5z" fill={filled ? 'currentColor' : 'none'} />
  </svg>
)
export const FindIcon = () => (
  <svg width="18" height="18" viewBox="0 0 20 20" stroke="currentColor" strokeWidth="1.6" {...line}>
    <path d="M9 3.5a5.5 5.5 0 1 0 0 11 5.5 5.5 0 0 0 0-11zM13 13l4 4" />
  </svg>
)
export const NextIcon = () => (
  <svg width="8" height="14" viewBox="0 0 9 16" stroke="#8b95a1" strokeWidth="2" {...line}>
    <path d="m1 1 7 7-7 7" />
  </svg>
)
export const DownIcon = () => (
  <svg width="12" height="8" viewBox="0 0 12 8" stroke="currentColor" strokeWidth="1.8" {...line}>
    <path d="m1 1.5 5 5 5-5" />
  </svg>
)
export const MoonIcon = () => (
  <svg width="20" height="20" viewBox="0 0 20 20" stroke="currentColor" strokeWidth="1.6" {...line}>
    <path d="M16.5 12.2A7 7 0 0 1 7.8 3.500a7 7 0 1 0 8.7 8.700z" />
  </svg>
)
export const SunIcon = () => (
  <svg width="20" height="20" viewBox="0 0 20 20" stroke="currentColor" strokeWidth="1.6" {...line}>
    <circle cx="10" cy="10" r="3.5" />
    <path d="M10 1.800v1.700M10 16.500v1.700M1.8 10h1.700M16.5 10h1.700M4.2 4.200l1.2 1.200M14.6 14.600l1.2 1.200M15.8 4.200l-1.2 1.200M5.4 14.600l-1.2 1.2" />
  </svg>
)
