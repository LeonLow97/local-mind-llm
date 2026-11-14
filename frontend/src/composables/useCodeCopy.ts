import { onBeforeUnmount, ref } from 'vue'

const COPY_FEEDBACK_DURATION_MS = 1800

export function useCodeCopy() {
  let isDisposed = false
  const copyAnnouncement = ref('')
  const copyFeedbackTimers = new Map<HTMLButtonElement, ReturnType<typeof setTimeout>>()

  async function copyCode(event: MouseEvent) {
    if (!(event.target instanceof Element)) return
    const button = event.target.closest<HTMLButtonElement>('[data-code-copy]')
    if (!(event.currentTarget instanceof Element) || !button || !event.currentTarget.contains(button)) return
    const codeText = button.closest('.code-block-wrapper')?.querySelector('pre code')?.textContent
    if (codeText === undefined || button.disabled) return
    button.disabled = true
    delete button.dataset.copyState
    copyAnnouncement.value = ''

    try {
      await navigator.clipboard.writeText(codeText)
      if (isDisposed || !button.isConnected) return
      copyAnnouncement.value = 'Code copied to clipboard.'
      button.dataset.copyState = 'copied'
      button.setAttribute('aria-label', 'Code copied')
      button.title = 'Code copied'
    } catch {
      if (isDisposed || !button.isConnected) return
      copyAnnouncement.value = 'Could not copy the code. Check clipboard permissions and try again.'
      button.setAttribute('aria-label', 'Copy failed. Try again')
      button.title = 'Copy failed. Try again'
      button.dataset.copyState = 'failed'
    } finally {
      button.disabled = false
    }

    const existingTimer = copyFeedbackTimers.get(button)
    if (existingTimer) clearTimeout(existingTimer)
    copyFeedbackTimers.set(button, setTimeout(() => {
      if (button.isConnected) {
        delete button.dataset.copyState
        button.setAttribute('aria-label', 'Copy code')
        button.title = 'Copy code'
      }
      copyFeedbackTimers.delete(button)
    }, COPY_FEEDBACK_DURATION_MS))
  }

  onBeforeUnmount(() => {
    isDisposed = true
    for (const timer of copyFeedbackTimers.values()) clearTimeout(timer)
    copyFeedbackTimers.clear()
  })

  return { copyAnnouncement, copyCode }
}
