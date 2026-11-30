import { useEffect, useRef, useState } from 'react'
import { ArrowRight, ChevronRight, Plus } from 'lucide-react'
import { csrfToken, getProfile, request } from './chat'
import type { Friend, Profile } from './chat'
import FriendMemory from './FriendMemory'
import MePage from './MePage'
import { EmptyState, PageTitle, RetryNotice, SectionTitle } from './PageParts'
import RoomSettings from './RoomSettings'
import { FriendIdentity } from './SocialMedia'
import ProfileBody from './ProfileBody'
import { UserNav, useFriendsOverview } from './UserNav'
import { usePageData } from './usePageData'
import './people.css'

type Person = Friend['character'] & { room_id: number | null }
const getDirectory = () => request<{ characters: Person[] }>('/api/characters/')

function Directory() {
  const { data, setData, error, retry } = usePageData(getDirectory)
  const [adding, setAdding] = useState<number | null>(null)
  const [failure, setFailure] = useState<{ id: number; message: string } | null>(null)
  const [announcement, setAnnouncement] = useState('')
  const pending = useRef(false)
  const initialAnchor = useRef(true)
  const newFriend = useRef<number | null>(null)
  const recommendations = useRef<HTMLElement>(null)
  const friends = data?.characters.filter(person => person.room_id !== null)
  const suggested = data?.characters.filter(person => person.room_id === null)
  const ready = data !== null

  useEffect(() => {
    if (!ready || !initialAnchor.current) return
    initialAnchor.current = false
    if (window.location.hash === '#recommendations') {
      recommendations.current?.focus({ preventScroll: true })
      recommendations.current?.scrollIntoView({ block: 'start' })
    }
  }, [ready])

  useEffect(() => {
    if (newFriend.current === null) return
    const profile = document.getElementById('directory-profile-' + newFriend.current)
    if (profile) {
      newFriend.current = null
      profile.focus()
    }
  }, [data])

  async function add(person: Person) {
    if (pending.current) return
    pending.current = true
    setAdding(person.id)
    setAnnouncement('')
    setFailure(null)
    try {
      const { room_id } = await request<{ room_id: number }>('/api/friends/', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json', 'X-CSRFToken': csrfToken() },
        body: JSON.stringify({ character_id: person.id }),
      })
      newFriend.current = person.id
      setData(previous => previous && {
        characters: previous.characters.map(entry => entry.id === person.id ? { ...entry, room_id } : entry),
      })
      setAnnouncement(person.name + '님을 내 친구에 추가했어요.')
      retry()
    } catch (e) {
      setFailure({ id: person.id, message: (e as Error).message })
    } finally {
      pending.current = false
      setAdding(null)
    }
  }

  return <>
    <PageTitle>친구</PageTitle>
    {error ? <RetryNotice className="people-alert" onRetry={retry}>{error}</RetryNotice>
      : !data && <p role="status" className="people-note">친구 목록을 불러오는 중…</p>}
    <p className="ws-sr" role="status">{adding !== null ? '친구를 추가하는 중…' : announcement}</p>
    <div className="directory-sections">
      <section aria-labelledby="my-friends-heading">
        <SectionTitle id="my-friends-heading">내 친구</SectionTitle>
        {friends?.length === 0 && <EmptyState action={suggested?.length ? <a className="people-secondary" href="#recommendations">
          추천 친구 보기 <ArrowRight size={15} aria-hidden="true"/>
        </a> : undefined}>아직 추가한 친구가 없어요.</EmptyState>}
        {!!friends?.length && <ul className="directory-list">{friends.map(person => <li className="directory-person" key={person.id}>
          <FriendIdentity person={person} detail={person.status_message || 'AI 친구'}/>
          <a className="people-secondary" id={'directory-profile-' + person.id} href={`/people/${person.id}/`}
            aria-label={person.name + ' 프로필 보기'}>프로필 <ChevronRight size={16} aria-hidden="true"/></a>
        </li>)}</ul>}
      </section>
      <section id="recommendations" ref={recommendations} aria-labelledby="recommendations-heading" tabIndex={-1}>
        <SectionTitle id="recommendations-heading">추천 친구</SectionTitle>
        {suggested?.length === 0 && <EmptyState>지금은 추천할 새 친구가 없어요.</EmptyState>}
        {!!suggested?.length && <ul className="directory-list">{suggested.map(person => <li className="directory-person" key={person.id}>
          <FriendIdentity person={person} detail={person.status_message || 'AI 친구'}/>
          <button type="button" className="people-primary" aria-disabled={adding !== null} aria-busy={adding === person.id}
            aria-describedby={failure?.id === person.id ? 'directory-add-error' : undefined}
            onClick={() => void add(person)}>
            <Plus size={16} aria-hidden="true"/><span className="ws-sr">{person.name} </span>
            {adding === person.id ? '추가 중…' : '친구 추가'}
          </button>
          {failure?.id === person.id && <p id="directory-add-error" className="directory-error" role="alert">{failure.message}</p>}
        </li>)}</ul>}
      </section>
    </div>
  </>
}

export function PersonProfile({ characterId, load = getProfile }: { characterId: number; load?: (id: number) => Promise<Profile> }) {
  const [profile, setProfile] = useState<Profile | null>(null)
  const [error, setError] = useState('')
  const [attempt, setAttempt] = useState(0)
  useEffect(() => {
    let active = true
    setProfile(null)
    setError('')
    load(characterId).then(result => { if (active) setProfile(result) })
      .catch(e => { if (active) setError((e as Error).message) })
    return () => { active = false }
  }, [characterId, load, attempt])
  if (error) return <RetryNotice className="people-alert" onRetry={() => setAttempt(n => n + 1)}>{error}</RetryNotice>
  if (!profile) return <p role="status" className="people-note">프로필 불러오는 중…</p>
  return <ProfileBody profile={profile}>
    <RoomSettings key={profile.room_id} room={profile.room_id} name={profile.name}/>
    <FriendMemory key={'memory-' + profile.room_id} room={profile.room_id} name={profile.name}/>
  </ProfileBody>
}

export default function FriendsPage({ page, characterId }: { page: string; characterId: number }) {
  const overview = useFriendsOverview()
  useEffect(() => {
    if (page !== 'profile') return
    // A reload on a feed-opened profile serves this standalone Django entry.
    // Back can still be a same-document traversal to the original feed URL.
    const restore = () => {
      if (location.pathname !== `/people/${characterId}/`) location.reload()
    }
    window.addEventListener('popstate', restore)
    return () => window.removeEventListener('popstate', restore)
  }, [page, characterId])
  return <div className="people">
    <div className="user-layout">
      <UserNav page={page} unreadCount={overview.unreadCount}/>
      <main className={'people-main people-'+page}>{page === 'me' ? <MePage overview={overview}/> : page === 'profile'
        ? <PersonProfile key={characterId} characterId={characterId}/> : <Directory/>}</main>
    </div>
  </div>
}
