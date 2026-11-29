const editor = document.querySelector('#day-editor')
const slotTemplate = document.querySelector('#day-slot-template')

if (editor && slotTemplate) {
  const slots = editor.querySelector('#day-slots')
  const add = editor.querySelector('button[value="add_slot"]')
  const status = document.querySelector('#day-unsaved')
  const reload = document.querySelector('[data-day-reload]')
  const savedOnly = document.querySelectorAll('[data-saved-only]')
  const formValues = () => JSON.stringify([...new FormData(editor)])
  const originalValues = formValues()

  function updateEditor() {
    const dirty = editor.hasAttribute('data-unsaved') || formValues() !== originalValues
    status.hidden = !dirty
    reload.hidden = !dirty
    savedOnly.forEach(button => { button.disabled = dirty })
  }

  function renumberSlots() {
    slots.querySelectorAll('.day-slot').forEach((slot, index) => {
      const remove = slot.querySelector('button[name="remove_slot"]')
      slot.querySelector('legend').textContent = `일과 ${index + 1}`
      remove.value = String(index)
      remove.setAttribute('aria-label', `일과 ${index + 1} 삭제`)
    })
  }

  editor.addEventListener('input', updateEditor)
  editor.addEventListener('submit', event => {
    const button = event.submitter
    if (button === add) {
      event.preventDefault()
      slots.append(slotTemplate.content.cloneNode(true))
      slots.lastElementChild.querySelector('input').focus()
    } else if (button?.name === 'remove_slot') {
      event.preventDefault()
      const removed = button.closest('.day-slot')
      const adjacent = removed.nextElementSibling || removed.previousElementSibling
      removed.remove()
      const nextFocus = adjacent?.querySelector('input') || add
      nextFocus.focus()
    } else {
      return
    }
    renumberSlots()
    updateEditor()
  })
}
