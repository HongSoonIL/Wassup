import { EmptyState, ReplyToPost, SectionTitle } from './PageParts'
import { useRef, useState } from 'react'
import type { MouseEvent, ReactNode } from 'react'
import { ArrowUpRight, ChevronDown, Images, MessageCircle, Settings2 } from 'lucide-react'
import { getProfile } from './chat'
import type { Profile } from './chat'
import FriendPortrait from './FriendPortrait'
import { PostPhoto } from './SocialMedia'
import PreviousPost from './PreviousPost'
import ProfilePhotoHistory from './ProfilePhotoHistory'
import PostLike from './PostLike'
import './profile.css'

type Post = Profile['posts'][number]
type ProfileProps = {
  profile: Profile
  onChat?: () => void
  onQuote?: (post: Post) => void
  children?: ReactNode
}
const published = new Intl.DateTimeFormat('ko-KR', {
  timeZone: 'Asia/Seoul', month: 'short', day: 'numeric', hour: '2-digit', minute: '2-digit', hourCycle: 'h23',
})

export function isPlainClick(event: MouseEvent) {
  return event.button === 0 && !event.defaultPrevented && !event.metaKey && !event.ctrlKey && !event.altKey && !event.shiftKey
}

function Album({ profile, onQuote }: Pick<ProfileProps, 'profile' | 'onQuote'>) {
  const [extra, setExtra] = useState<{ posts: Post[]; next_cursor: string | null } | null>(null)
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState('')
  const waiting = useRef(false)
  const cursor = extra ? extra.next_cursor : profile.next_cursor
  const posts = extra ? [...profile.posts, ...extra.posts] : profile.posts

  async function loadOlder() {
    if (!cursor || waiting.current) return
    waiting.current = true
    setBusy(true)
    setError('')
    try {
      const next = await getProfile(profile.id, cursor)
      setExtra(previous => ({ posts: [...(previous?.posts || []), ...next.posts], next_cursor: next.next_cursor }))
    } catch (e) {
      setError((e as Error).message)
    } finally {
      waiting.current = false
      setBusy(false)
    }
  }

  return <section className="profile-records" aria-label="일상 기록">
    <div className="profile-section-title"><Images size={20} aria-hidden="true"/><SectionTitle>일상 기록</SectionTitle></div>
    {!posts.length && <EmptyState>아직 올라온 소식이 없어요.</EmptyState>}
    <div className="profile-album-grid">{posts.map(post => (
      <article className="profile-post" key={post.id}>
        <PostPhoto src={post.photo.url} alt={post.photo.alt} className="profile-post-photo"/>
        <div className="profile-post-text">
          <div className="profile-post-meta"><time dateTime={post.published_at}>{published.format(new Date(post.published_at))}</time>
            {post.photo.ai_generated && <small>AI 생성 사진</small>}</div>
          <p className="profile-post-caption">{post.caption}</p>
          <div className="profile-post-actions">
            <PostLike post={post}/>
            <ReplyToPost id={post.id} name={profile.name} onClick={event => {
              if (onQuote && isPlainClick(event)) { event.preventDefault(); onQuote(post) }
            }}/>
          </div>
        </div>
        <div className="profile-post-footer">
          <a href={`/feed/#post-${post.id}`}>피드에서 보기 <ArrowUpRight size={13} aria-hidden="true"/></a>
          {post.previous_post && <PreviousPost key={post.version} id={post.id} version={post.version}/>}
        </div>
      </article>
    ))}</div>
    {error && <p className="profile-error" role="alert">{error}</p>}
    {cursor && <button type="button" className="profile-more" disabled={busy} onClick={() => void loadOlder()}>
      {busy ? '이전 소식을 불러오는 중…' : error ? '다시 시도' : '이전 소식 더 보기'}<ChevronDown size={16} aria-hidden="true"/>
    </button>}
  </section>
}

export default function ProfileBody({ profile, onChat, onQuote, children }: ProfileProps) {
  return <div className="ws-profile">
    <section className="profile-hero" aria-label={profile.name+' 프로필'}>
      {profile.background_image && <PostPhoto key={profile.background_image} className="profile-cover"
        src={profile.background_image} alt={profile.name + ' 배경 사진'} revealOnLoad/>}
      <div className="profile-hero-body">
        <div className="profile-portrait">
          <FriendPortrait person={profile}/>
          <ProfilePhotoHistory key={profile.id} name={profile.name} photos={profile.profile_photos ?? []}
            url={profile.profile_images_url}/>
        </div>
        <div className="profile-identity">
          <span className="profile-kind">AI 친구</span>
          <h1 className="profile-name">{profile.name}</h1>
          {profile.status_message && <p>{profile.status_message}</p>}
          {profile.current_activity && <span className="profile-activity"><i aria-hidden="true"/><span className="sr-only">현재 활동 </span>{profile.current_activity}</span>}
          <a className="profile-chat" href={`/chat/${profile.room_id}/`} onClick={event => {
            if (onChat && isPlainClick(event)) { event.preventDefault(); onChat() }
          }}><MessageCircle size={17} aria-hidden="true"/>대화하기<ArrowUpRight size={16} aria-hidden="true"/></a>
        </div>
      </div>
    </section>
    {children && <details className="profile-settings">
      <summary><Settings2 size={16} aria-hidden="true"/>대화 설정과 기억<ChevronDown size={16} aria-hidden="true"/></summary>
      {children}
    </details>}
    <Album key={profile.id} profile={profile} onQuote={onQuote}/>
  </div>
}
