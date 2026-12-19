import type { ChangeEvent, CompositionEvent } from 'react'

// Native maxLength counts UTF-16 units; Django counts Unicode code points.
type TextField = HTMLInputElement | HTMLTextAreaElement

// Without `update` the field keeps its own text, as in a form the browser submits.
export function limitedText(limit: number, update: (text: string) => void = () => {}) {
  function commit(input: TextField) {
    const { value } = input
    const caret = input.selectionStart ?? value.length
    if (value.length > limit) {
      // Keep the existing suffix when pasting into the middle of a draft.
      const available = Math.max(0, limit - Array.from(value.slice(caret)).length)
      let end = 0
      let count = 0
      for (const char of value) {
        if (end >= caret || count >= available) break
        end += char.length
        count++
      }
      if (end < caret) input.setRangeText('', end, caret, 'end')
    }
    update(input.value)
  }

  return {
    onChange(event: ChangeEvent<TextField>) {
      // Let the IME finish the Korean syllable before enforcing the limit.
      if ((event.nativeEvent as InputEvent).isComposing) update(event.currentTarget.value)
      else commit(event.currentTarget)
    },
    onCompositionEnd(event: CompositionEvent<TextField>) {
      commit(event.currentTarget)
    },
  }
}
