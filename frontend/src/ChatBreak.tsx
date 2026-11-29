import { useEffect, useState } from 'react'

const kstDay = new Intl.DateTimeFormat('en-CA', { timeZone: 'Asia/Seoul', dateStyle: 'short' })
const threshold = 60 * 60 * 1000

// Count foreground time on this browser only. A background tab or suspended device earns no time.
export default function ChatBreak({ account }: { account: string | undefined }) {
  const [show, setShow] = useState(false)
  useEffect(() => {
    if (!account) return
    const key = 'wassup:chat-time:' + account
    let active = !document.hidden && document.hasFocus()
    let last = Date.now()
    let day = kstDay.format(last)
    let elapsed = 0
    const tick = () => {
      const now = Date.now()
      const today = kstDay.format(now)
      let delta = active ? Math.max(0, Math.min(now - last, 15000)) : 0
      last = now
      active = !document.hidden && document.hasFocus()
      if (today !== day) {
        day = today
        elapsed = delta = 0
        setShow(false)
      }
      if (!delta) return
      try {
        const entry = JSON.parse(localStorage.getItem(key) || 'null')
        if (entry?.day === day && Number.isFinite(entry.elapsed)) elapsed = Math.max(elapsed, entry.elapsed)
      } catch { /* Private browsing can disable storage. */ }
      if (elapsed >= threshold) return
      elapsed = Math.min(threshold, elapsed + delta)
      try { localStorage.setItem(key, JSON.stringify({ day, elapsed })) } catch { /* Use this visit only. */ }
      if (elapsed === threshold) setShow(true)
    }
    const timer = window.setInterval(tick, 10000)
    window.addEventListener('focus', tick)
    window.addEventListener('blur', tick)
    window.addEventListener('pagehide', tick)
    document.addEventListener('visibilitychange', tick)
    return () => {
      window.clearInterval(timer)
      window.removeEventListener('focus', tick)
      window.removeEventListener('blur', tick)
      window.removeEventListener('pagehide', tick)
      document.removeEventListener('visibilitychange', tick)
      tick()
    }
  }, [account])
  return show ? <aside className="chat-break" aria-label="이용 시간 안내">
    <span role="status">오늘 한 시간 동안 대화했어요. 잠깐 쉬어 가도 좋아요.</span>
    <button type="button" onClick={() => setShow(false)}>닫기</button>
  </aside> : null
}
