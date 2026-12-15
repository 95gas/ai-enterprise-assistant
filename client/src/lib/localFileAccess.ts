export type LocalFileAccess = {
  enabled: boolean
  folderPath: string | null
}

const eventName = "local-file-access-change"

function storageKey(chatId: string) {
  return `local-file-access:${chatId}`
}

export function getLocalFileAccess(chatId: string): LocalFileAccess {
  try {
    const value = localStorage.getItem(storageKey(chatId))
    if (!value) return { enabled: false, folderPath: null }
    const parsed = JSON.parse(value) as Partial<LocalFileAccess>
    return {
      enabled: parsed.enabled === true,
      folderPath: typeof parsed.folderPath === "string" ? parsed.folderPath : null,
    }
  } catch {
    return { enabled: false, folderPath: null }
  }
}

export function setLocalFileAccess(chatId: string, access: LocalFileAccess) {
  try {
    localStorage.setItem(storageKey(chatId), JSON.stringify(access))
  } catch {
    // Keep the current UI synchronized even when browser storage is unavailable.
  } finally {
    window.dispatchEvent(new CustomEvent(eventName, { detail: { chatId, access } }))
  }
}

export function subscribeToLocalFileAccess(
  listener: (chatId: string, access: LocalFileAccess) => void,
) {
  const handleChange = (event: Event) => {
    const detail = (event as CustomEvent<{ chatId?: unknown; access?: unknown }>).detail
    if (
      typeof detail?.chatId === "string"
      && detail.access
      && typeof detail.access === "object"
    ) {
      listener(detail.chatId, detail.access as LocalFileAccess)
    }
  }
  window.addEventListener(eventName, handleChange)
  const handleStorage = (event: StorageEvent) => {
    if (!event.key?.startsWith("local-file-access:") || !event.newValue) return
    try {
      const access = JSON.parse(event.newValue) as LocalFileAccess
      listener(event.key.slice("local-file-access:".length), access)
    } catch {
      // Ignore malformed state written by another tab.
    }
  }
  window.addEventListener("storage", handleStorage)
  return () => {
    window.removeEventListener(eventName, handleChange)
    window.removeEventListener("storage", handleStorage)
  }
}

export function getLocalFolderName(folderPath: string | null) {
  if (!folderPath) return ""
  return folderPath.split(/[\\/]/).filter(Boolean).at(-1) ?? folderPath
}
