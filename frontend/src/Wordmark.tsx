import wordmark from './assets/wassup-wordmark.svg?no-inline'
import './wordmark.css'

export function Wordmark() {
  return <svg className="ws-wordmark" aria-hidden="true" focusable="false" viewBox="0 0 256 58">
    <use href={wordmark + '#wordmark'}/>
  </svg>
}
