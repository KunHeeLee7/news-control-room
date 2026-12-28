import { createContext, useContext } from 'react'

// 지금 표정: idle, hi, listen, think, talk, happy, sleep
export const Mood = createContext('idle')

// 모든 화면이 함께 쓰는 자료와 동작. App.jsx에서 채운다.
export const Data = createContext(null)
export const useData = () => useContext(Data)
