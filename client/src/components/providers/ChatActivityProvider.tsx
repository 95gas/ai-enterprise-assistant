import { createContext, PropsWithChildren, useCallback, useContext, useMemo, useState } from "react"

type ChatActivityContextValue = {
  generatingChatIds: ReadonlySet<string>
  setChatGenerating: (chatId: string, generating: boolean) => void
}

const ChatActivityContext = createContext<ChatActivityContextValue | undefined>(undefined)

export function ChatActivityProvider({ children }: PropsWithChildren) {
  const [generatingChatIds, setGeneratingChatIds] = useState<Set<string>>(() => new Set())

  const setChatGenerating = useCallback((chatId: string, generating: boolean) => {
    setGeneratingChatIds((current) => {
      if (current.has(chatId) === generating) return current
      const next = new Set(current)
      if (generating) next.add(chatId)
      else next.delete(chatId)
      return next
    })
  }, [])

  const value = useMemo(
    () => ({ generatingChatIds, setChatGenerating }),
    [generatingChatIds, setChatGenerating],
  )

  return <ChatActivityContext.Provider value={value}>{children}</ChatActivityContext.Provider>
}

// eslint-disable-next-line react-refresh/only-export-components
export function useChatActivity() {
  const context = useContext(ChatActivityContext)
  if (!context) throw new Error("useChatActivity must be used within ChatActivityProvider")
  return context
}
