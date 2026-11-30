import { useEffect, useId, useRef, useState } from 'react'
import { Settings2 } from 'lucide-react'
import SupportContacts from './SupportContacts'
import { deleteFriend, deleteRoomHistory, getFriendSettings, getRoomHistoryRevision, RequestError, updateFriendSettings } from './chat'
import './room-settings.css'

function reportError(error: unknown, show: (message: string) => void) {
  if (error instanceof RequestError && error.status === 404) {
    window.location.replace('/home/')
  } else {
    show((error as Error).message)
  }
}

export default function RoomSettings({ room, name }: { room: number; name: string }) {
  const [enabled, setEnabled] = useState<boolean | null>(null)
  const [attempt, setAttempt] = useState(0)
  const [saving, setSaving] = useState(false)
  const [deleting, setDeleting] = useState(false)
  const [error, setError] = useState('')
  const [deleteError, setDeleteError] = useState('')
  const [action, setAction] = useState<'history' | 'friend'>('friend')
  const [revision, setRevision] = useState<number | null>(null)
  const [notice, setNotice] = useState('')
  const confirmation = useRef<HTMLDialogElement>(null)
  const trigger = useRef<HTMLButtonElement | null>(null)
  const opened = useRef(0)
  const titleId = useId()
  const descriptionId = useId()
  const deleteTitleId = useId()
  const deleteDescriptionId = useId()

  useEffect(() => {
    let active = true
    setError('')
    getFriendSettings(room)
      .then(settings => { if (active) setEnabled(settings.proactive_enabled) })
      .catch(error => { if (active) reportError(error, setError) })
    return () => { active = false }
  }, [room, attempt])

  async function toggle(checked: boolean) {
    setSaving(true)
    setError('')
    try {
      const settings = await updateFriendSettings(room, { proactive_enabled: checked })
      setEnabled(settings.proactive_enabled)
    } catch (error) {
      reportError(error, setError)
    } finally {
      setSaving(false)
    }
  }

  async function remove() {
    setDeleting(true)
    setDeleteError('')
    try {
      if (action === 'history' && revision !== null) {
        await deleteRoomHistory(room, revision)
        confirmation.current?.close()
        setNotice('대화 기록을 삭제했어요.')
      } else if (action === 'friend') {
        await deleteFriend(room)
        window.location.replace('/home/')
      }
    } catch (error) {
      reportError(error, setDeleteError)
    } finally {
      setDeleting(false)
    }
  }

  function openConfirmation(next: 'history' | 'friend', button: HTMLButtonElement) {
    trigger.current = button
    setAction(next)
    setDeleteError('')
    setNotice('')
    setRevision(null)
    confirmation.current?.showModal()
    const request = ++opened.current
    if (next === 'history') {
      getRoomHistoryRevision(room)
        .then(data => { if (request === opened.current && confirmation.current?.open) setRevision(data.history_revision) })
        .catch(error => {
          if (request === opened.current && confirmation.current?.open) reportError(error, setDeleteError)
        })
    }
  }

  const history = action === 'history'
  const canConfirm = !deleting && (!history || revision !== null)

  return <section className="room-settings" aria-labelledby={titleId}>
    <h2 id={titleId}><Settings2 size={18} aria-hidden="true"/>대화 설정</h2>
    <details className="room-help">
      <summary>지금 도움이 필요할 때</summary>
      <p>당장 위험하다면 가까이 있는 사람에게 도움을 요청하고 현지 응급번호로 전화해 주세요.</p>
      <SupportContacts/>
    </details>
    {enabled === null && !error && <p role="status">설정을 불러오는 중…</p>}
    {enabled !== null && <label className="room-contact">
      <span><strong>먼저 연락받기</strong>
        <small id={descriptionId}>일상·일정에 관한 선톡은 모든 친구를 합쳐 하루 한 번이에요. 공개한 생일에는 이 친구도 따로 축하 톡을 보낼 수 있어요.</small>
      </span>
      <input type="checkbox" checked={enabled} aria-label="먼저 연락받기" aria-describedby={descriptionId}
        disabled={saving} onChange={event => void toggle(event.target.checked)}/>
    </label>}
    {saving && <p role="status">설정을 저장하는 중…</p>}
    {error && <p role="alert" className="room-settings-error">{error} {enabled === null &&
      <button type="button" onClick={() => setAttempt(value => value + 1)}>다시 시도</button>}
    </p>}
    <div className="room-delete-buttons">
      <button type="button" className="room-delete" disabled={saving}
        onClick={event => openConfirmation('history', event.currentTarget)}>대화 기록 삭제</button>
      <button type="button" className="room-delete" disabled={saving}
        onClick={event => openConfirmation('friend', event.currentTarget)}>친구 삭제</button>
    </div>
    {notice && <p role="status">{notice}</p>}
    <dialog ref={confirmation} className="room-delete-dialog" aria-labelledby={deleteTitleId}
      aria-describedby={deleteDescriptionId} onCancel={event => {
        event.stopPropagation()
        if (deleting) event.preventDefault()
      }} onClose={() => trigger.current?.focus()}>
      <h2 id={deleteTitleId}>{history ? `${name} 대화 기록 삭제` : `친구 목록에서 ${name} 삭제`}</h2>
      <p id={deleteDescriptionId}>{history
        ? '이 방의 모든 메시지와 주고받은 사진, 대화에서 저장한 기억이 영구적으로 삭제돼요. 발송 대기 중인 답장도 취소되며, 삭제한 기록은 복구할 수 없어요. 친구 관계와 대화 설정은 유지돼요.'
        : '이 친구와의 대화 내역, 저장된 기억, 대화 설정, 발송 대기 중인 메시지가 영구적으로 삭제돼요. 다시 친구로 추가하면 새 대화가 시작돼요.'}</p>
      {deleteError && <p className="room-settings-error" role="alert">{deleteError}</p>}
      {history && revision === null && !deleteError && <p role="status">삭제할 대화 기록을 확인하는 중…</p>}
      <div className="room-delete-actions">
        <button autoFocus type="button" aria-disabled={deleting} onClick={() => {
          if (!deleting) confirmation.current?.close()
        }}>취소</button>
        <button className="room-delete-confirm" type="button" aria-disabled={!canConfirm} onClick={() => {
          if (canConfirm) void remove()
        }}>{deleting ? '삭제 중…' : history ? '대화 기록 삭제' : '친구 삭제'}</button>
      </div>
    </dialog>
  </section>
}
