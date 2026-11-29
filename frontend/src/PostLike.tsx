import { useEffect, useRef, useState } from 'react'
import { Heart } from 'lucide-react'
import { apiResponse, csrfToken, RequestError } from './chat'
import './social.css'

type Post = { id: number; version: number; liked: boolean }
type LikeState = { liked: boolean; busy?: boolean; error?: string }

// The feed stays mounted behind its profile dialog. Both buttons observe the same write.
const pending = new Map<string, LikeState>()
const changes = new EventTarget()
const notify = (key: string, state: LikeState) => changes.dispatchEvent(new CustomEvent(key, { detail: state }))

export default function PostLike({ post }: { post: Post }) {
  const key = post.id + ':' + post.version
  const button = useRef<HTMLButtonElement>(null)
  const [edit, setEdit] = useState<{ post: Post; state: LikeState } | null>(null)
  const state = pending.get(key) ?? (edit?.post === post ? edit.state : { liked: post.liked })

  useEffect(() => {
    const update = (event: Event) => setEdit({ post, state: (event as CustomEvent<LikeState>).detail })
    changes.addEventListener(key, update)
    return () => changes.removeEventListener(key, update)
  }, [key, post])

  async function save(liked: boolean) {
    if (pending.has(key)) return
    const saving = { liked, busy: true }
    pending.set(key, saving)
    notify(key, saving)
    let settled: LikeState
    try {
      await apiResponse('/api/feed/' + post.id + '/like/?version=' + post.version, {
        method: liked ? 'POST' : 'DELETE', headers: { 'X-CSRFToken': csrfToken() },
      })
      settled = { liked }
    } catch (error) {
      settled = { liked: !liked, error: error instanceof RequestError && error.status === 404
        ? '이 게시물은 더 이상 볼 수 없어요.' : '좋아요를 저장하지 못했어요.' }
    }
    pending.delete(key)
    notify(key, settled)
  }

  return <span className="ws-post-like">
    <button ref={button} type="button" className="ws-like-button" aria-pressed={state.liked}
      aria-disabled={state.busy} aria-busy={state.busy}
      onClick={() => void save(!state.liked)}>
      <Heart size={17} fill={state.liked ? 'currentColor' : 'none'} aria-hidden="true"/>좋아요
    </button>
    {state.error && <span className="ws-like-error" role="alert">{state.error}
      <button type="button" onClick={() => {
        button.current?.focus({ preventScroll: true })
        void save(!state.liked)
      }}>다시 시도</button>
    </span>}
  </span>
}
