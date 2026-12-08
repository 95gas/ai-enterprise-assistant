export type ChatNameUpdate = {
  chatId: string
  name: string
}

const CHAT_NAME_UPDATED_EVENT = "chat-name-updated"

export function notifyChatNameUpdated(update: ChatNameUpdate) {
  window.dispatchEvent(new CustomEvent<ChatNameUpdate>(CHAT_NAME_UPDATED_EVENT, { detail: update }))
}

export function subscribeToChatNameUpdates(listener: (update: ChatNameUpdate) => void) {
  const handleEvent = (event: Event) => {
    listener((event as CustomEvent<ChatNameUpdate>).detail)
  }

  window.addEventListener(CHAT_NAME_UPDATED_EVENT, handleEvent)
  return () => window.removeEventListener(CHAT_NAME_UPDATED_EVENT, handleEvent)
}
