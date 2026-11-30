import type { MouseEvent, ReactNode, RefObject } from 'react'
import { X } from 'lucide-react'
import './profile-dialog.css'

type Props = {
  dialog: RefObject<HTMLDialogElement | null>
  label: string
  onDismiss: () => void
  onContentClick?: (event: MouseEvent<HTMLDialogElement>) => void
  children: ReactNode
}

export default function ProfileDialog({ dialog, label, onDismiss, onContentClick, children }: Props) {
  return <dialog ref={dialog} className="profile-dialog" aria-label={label}
    onCancel={event => {
      if (event.target !== event.currentTarget) return
      event.preventDefault()
      onDismiss()
    }}
    onClick={event => {
      if (event.target === event.currentTarget) {
        const box = event.currentTarget.getBoundingClientRect()
        if (event.clientX < box.left || event.clientX >= box.right || event.clientY < box.top || event.clientY >= box.bottom) onDismiss()
      } else {
        onContentClick?.(event)
      }
    }}>
    <header className="profile-dialog-bar"><h2>친구 프로필</h2>
      <button type="button" aria-label="프로필 닫기" onClick={onDismiss} autoFocus><X size={20} aria-hidden="true"/></button>
    </header>
    <div className="profile-dialog-body" role="region" aria-label="프로필 내용" tabIndex={0}>{children}</div>
  </dialog>
}
