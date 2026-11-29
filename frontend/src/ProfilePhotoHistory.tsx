import { useEffect, useId, useRef, useState } from 'react'
import { ChevronLeft, ChevronRight, ImageOff, X } from 'lucide-react'
import { request } from './chat'
import type { PrivateProfilePhoto, ProfilePhoto } from './chat'
import './profile-photos.css'

const changedOn = new Intl.DateTimeFormat('ko-KR', { timeZone: 'Asia/Seoul', year: 'numeric', month: 'long', day: 'numeric' })

// 프로필 사진 위에 겹쳐 놓는 버튼. 누르면 지난 프사를 최신순으로 넘겨 본다 (설계서 2.3절).
export default function ProfilePhotoHistory({ name, photos, url }: { name: string; photos: ProfilePhoto[]; url?: string }) {
  const [index, setIndex] = useState<number | null>(null)
  const [privatePhotos, setPrivatePhotos] = useState<ProfilePhoto[] | null>(null)
  const [loading, setLoading] = useState(false)
  const [error, setError] = useState(false)
  const [failed, setFailed] = useState<number[]>([])
  const dialog = useRef<HTMLDialogElement>(null)
  const trigger = useRef<HTMLButtonElement>(null)
  const caption = useId()
  const gallery = privatePhotos ?? (url ? [] : photos)
  const summary = privatePhotos ?? photos
  const photo = index === null ? null : gallery[index]
  const past = summary.filter(p => !p.current).length

  useEffect(() => {
    const element = dialog.current
    if (!element) return
    if (index !== null && !element.open) element.showModal()
    if (index === null && element.open) {
      element.close()
      trigger.current?.focus({ preventScroll: true })
    }
  }, [index])

  if (!summary.length && index === null) return null
  const currentIndex = (items: ProfilePhoto[]) => Math.max(0, items.findIndex(item => item.current))
  const move = (step: number) => setIndex(i => i === null || !gallery.length
    ? i : Math.min(gallery.length - 1, Math.max(0, i + step)))

  async function loadPhotos() {
    if (!url || loading) return
    setLoading(true)
    setError(false)
    try {
      const result = await request<{ photos: PrivateProfilePhoto[] }>(url)
      const items = result.photos.map(({ changed_at, ...item }) => ({ ...item, set_at: changed_at }))
      setPrivatePhotos(items)
      setIndex(i => i === null ? null : currentIndex(items))
    } catch {
      setError(true)
    } finally {
      setLoading(false)
    }
  }

  return <>
    <button ref={trigger} type="button" className="profile-photo-history" aria-haspopup="dialog"
      aria-label={`${name} 프로필 사진 보기, ${summary.length}장`} onClick={() => {
        setIndex(currentIndex(gallery))
        if (!privatePhotos) void loadPhotos()
      }}>
      {past > 0 && <span className="profile-photo-count" aria-hidden="true">지난 사진 {past}장</span>}
    </button>
    <dialog ref={dialog} className="ws-viewer profile-photo-viewer" aria-label={`${name}의 프로필 사진`}
      aria-describedby={photo ? caption : undefined}
      onCancel={event => { event.preventDefault(); event.stopPropagation(); setIndex(null) }}
      onClick={event => { if (event.target === dialog.current) setIndex(null) }}
      onKeyDown={event => {
        if (event.key === 'ArrowLeft') move(-1)
        if (event.key === 'ArrowRight') move(1)
      }}>
      {index !== null && <>
        <button type="button" className="ws-viewer-close" aria-label="사진 닫기" autoFocus onClick={() => setIndex(null)}><X size={22}/></button>
        {loading && <p className="profile-photo-caption" role="status">사진 불러오는 중…</p>}
        {error && <p className="profile-photo-caption" role="alert">사진을 불러올 수 없어요.
          <button type="button" onClick={() => void loadPhotos()}>다시 시도</button></p>}
        {!loading && !error && !photo && <p className="profile-photo-caption" role="status">등록된 프로필 사진이 없어요.</p>}
      </>}
      {photo && index !== null && <>
        {failed.includes(photo.id)
          ? <div className="ws-photo-error"><ImageOff aria-hidden="true"/><p>사진을 불러올 수 없어요.</p></div>
          : <img key={photo.id} className="ws-viewer-image" src={photo.url} alt={`${name}의 ${photo.current ? '현재' : '지난'} 프로필 사진`}
              onError={() => setFailed(ids => [...ids, photo.id])}/>}
        <button type="button" className="profile-photo-step prev" aria-label="더 최근 사진" disabled={index === 0}
          onClick={() => move(-1)}><ChevronLeft size={26}/></button>
        <button type="button" className="profile-photo-step next" aria-label="더 이전 사진" disabled={index === gallery.length - 1}
          onClick={() => move(1)}><ChevronRight size={26}/></button>
        <p id={caption} className="profile-photo-caption" aria-live="polite">
          <strong>{photo.current ? '현재 프로필 사진' : photo.set_at
            ? <><time dateTime={photo.set_at}>{changedOn.format(new Date(photo.set_at))}</time>에 설정</>
            : '지난 프로필 사진'}</strong>
          <span>{index + 1} / {gallery.length}</span>
          {photo.ai_generated && <small>AI 생성 사진</small>}
        </p>
      </>}
    </dialog>
  </>
}
