// Native maxlength counts UTF-16 units, so an emoji costs two; Django counts code points.
// Mirrors frontend/src/limitedText.ts for the server-rendered studio forms.
function trimToLimit(field) {
  const limit = Number(field.dataset.maxChars)
  const { value } = field
  if (!limit || value.length <= limit) return
  const caret = field.selectionStart ?? value.length
  // Keep the existing suffix when typing or pasting into the middle of the text.
  const available = Math.max(0, limit - Array.from(value.slice(caret)).length)
  let end = 0
  let count = 0
  for (const char of value) {
    if (end >= caret || count >= available) break
    end += char.length
    count++
  }
  if (end < caret) field.setRangeText('', end, caret, 'end')
}

// Delegated, so slots added from the template are covered too.
document.addEventListener('input', event => {
  // Let the IME finish the Korean syllable before enforcing the limit.
  if (event.target.matches?.('[data-max-chars]') && !event.isComposing) trimToLimit(event.target)
})
document.addEventListener('compositionend', event => {
  if (event.target.matches?.('[data-max-chars]')) trimToLimit(event.target)
})
