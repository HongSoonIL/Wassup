import { EmptyState, RetryNotice, SectionTitle } from './PageParts'
import { useCallback, useEffect, useRef, useState } from 'react'
import type { MouseEvent } from 'react'
import { ArrowRight, MessageCircle } from 'lucide-react'
import { announceHistoryRevision, getFriends, knownHistoryRevision, messagePreview, onHistoryCleared } from './chat'
import type { Friend, Message } from './chat'
import { sampleFriend } from './preview'
import { FriendIdentity } from './SocialMedia'
import { Wordmark } from './Wordmark'

const timezone = 'Asia/Seoul'
const day = new Intl.DateTimeFormat('ko-KR', { timeZone: timezone, dateStyle: 'short' })
const date = new Intl.DateTimeFormat('ko-KR', { timeZone: timezone, month: 'short', day: 'numeric' })
const clock = new Intl.DateTimeFormat('ko-KR', { timeZone: timezone, hour: '2-digit', minute: '2-digit', hourCycle: 'h23' })

export function useInbox(demo: boolean) {
  const [friends, setFriends] = useState<Friend[] | null>(demo ? [sampleFriend] : null)
  const [error, setError] = useState('')
  const refresh = useRef<() => void>(() => {})

  useEffect(() => {
    if (demo) return
    let active = true
    let loading = false
    let queued = false
    let revision = 0

    async function load() {
      if (!active || document.hidden) return
      if (loading) { queued = true; return }
      loading = true
      const requested = revision
      try {
        const { friends } = await getFriends()
        if (active && requested === revision) {
          for (const friend of friends) announceHistoryRevision(friend.room_id, friend.history_revision ?? 0)
          setFriends(current => friends.map(friend => {
            const latest = knownHistoryRevision(friend.room_id)
            if ((friend.history_revision ?? 0) >= latest) return friend
            return current?.find(item => item.room_id === friend.room_id && item.history_revision === latest)
              ?? { ...friend, history_revision: latest, last_message: null, unread_count: 0 }
          }))
          setError('')
        }
      } catch (error) {
        if (active && requested === revision) setError((error as Error).message)
      } finally {
        loading = false
        if (queued) {
          queued = false
          void load()
        }
      }
    }

    // Discard a list response requested before a local message or read update.
    refresh.current = () => {
      revision++
      void load()
    }
    const unsubscribe = onHistoryCleared((room, next) => {
      setFriends(current => current?.map(friend => friend.room_id === room && (friend.history_revision ?? 0) < next
        ? { ...friend, history_revision: next, last_message: null, unread_count: 0 } : friend)
        .sort((a, b) => (b.last_message?.id ?? 0) - (a.last_message?.id ?? 0)) ?? null)
      refresh.current()
    })
    void load()
    const timer = window.setInterval(() => { if (!loading) void load() }, 3000)
    const restored = (event: PageTransitionEvent) => { if (event.persisted) void load() }
    const resume = () => { void load() }
    window.addEventListener('pageshow', restored)
    window.addEventListener('online', resume)
    document.addEventListener('visibilitychange', resume)
    return () => {
      active = false
      unsubscribe()
      clearInterval(timer)
      window.removeEventListener('pageshow', restored)
      window.removeEventListener('online', resume)
      document.removeEventListener('visibilitychange', resume)
    }
  }, [demo])

  const updatePreview = useCallback((room: number, message: Message) => {
    setFriends(current => current?.map(friend => friend.room_id === room && message.id > (friend.last_message?.id ?? 0)
      ? { ...friend, last_message: message, unread_count: friend.unread_count + Number(message.sender === 'character' && !message.read_at) }
      : friend).sort((a, b) => (b.last_message?.id ?? 0) - (a.last_message?.id ?? 0)) ?? null)
    refresh.current()
  }, [])

  const updateUnread = useCallback((room: number, count: number) => {
    setFriends(current => current?.map(friend => friend.room_id === room ? { ...friend, unread_count: count } : friend) ?? null)
    refresh.current()
  }, [])

  return { friends, error, retry: () => refresh.current(), updatePreview, updateUnread }
}

export function InboxList({ friends, error, retry, room, demo = false, onSelect }: {
  friends: Friend[] | null
  error: string
  retry: () => void
  room?: number
  demo?: boolean
  onSelect: (event: MouseEvent<HTMLAnchorElement>, room: number) => void
}) {
  const today = day.format(new Date())
  return <aside className="side" aria-labelledby="conversation-list-title">
    {demo && <div className="brand" role="img" aria-label="wassup"><Wordmark/></div>}
    <div className="side-heading"><SectionTitle id="conversation-list-title">대화</SectionTitle></div>
    {error && <RetryNotice className="inbox-notice" onRetry={retry}>{error}</RetryNotice>}
    {friends === null && !error && <p className="inbox-notice" role="status">대화 목록을 불러오는 중…</p>}
    {friends?.length === 0 && <EmptyState action={<a className="people-secondary" href="/home/#recommendations">첫 친구 만나기 <ArrowRight size={16}/></a>}>아직 대화할 친구가 없어요.</EmptyState>}
    {Boolean(friends?.length) && <nav aria-label="채팅방">{friends?.map(friend => {
      const selected = room === friend.room_id
      const last = friend.last_message
      const preview = messagePreview(last, '첫 메시지를 보내 보세요')
      const sent = last && new Date(last.created_at)
      return <a key={friend.room_id} className={'friend-row' + (selected ? ' selected' : '')}
        href={demo ? '#' : `/chat/${friend.room_id}/`} aria-current={selected ? 'page' : undefined}
        onClick={event => onSelect(event, friend.room_id)}>
        <FriendIdentity person={friend.character} detail={last?.sender === 'user' ? '나 · ' + preview : preview}/>
        <span className="row-meta">
          {sent && <time dateTime={last.created_at}>{(day.format(sent) === today ? clock : date).format(sent)}</time>}
          {friend.unread_count > 0 && <span className="room-unread">
            <span aria-hidden="true">{friend.unread_count > 99 ? '99+' : friend.unread_count}</span>
            <span className="ws-sr">안 읽은 메시지 {friend.unread_count}개</span>
          </span>}
        </span>
      </a>
    })}</nav>}
    {demo && <small className="preview-note">샘플 대화 미리보기</small>}
  </aside>
}

export function InboxPlaceholder({ hasFriends }: { hasFriends: boolean }) {
  return <div className="inbox-placeholder">
    {hasFriends && <>
      <MessageCircle size={30} aria-hidden="true"/>
      <p>대화 목록에서 친구를 선택해 주세요.</p>
    </>}
  </div>
}
