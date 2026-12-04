import { getChatWithMessages } from "@/api/chat"
import { Button } from "@/components/ui/button"
import {
  Dialog,
  DialogContent,
  DialogDescription,
  DialogHeader,
  DialogTitle,
} from "@/components/ui/dialog"
import { Input } from "@/components/ui/input"
import { Chat } from "@/lib/types/Chat"
import { Message } from "@/lib/types/Message"
import { t } from "@lingui/core/macro"
import { Trans } from "@lingui/react/macro"
import { LoaderCircle, Search } from "lucide-react"
import { FormEvent, useState } from "react"
import { useNavigate } from "react-router-dom"

type SearchResult = {
  chat: Chat
  message?: string
}

function getMatchingMessage(messages: Message[], query: string) {
  const matchingMessage = messages.find((message) =>
    typeof message.content === "string" &&
    message.content.toLocaleLowerCase().includes(query),
  )
  if (!matchingMessage) return undefined

  const content = matchingMessage.content
  if (typeof content !== "string") return undefined
  const matchIndex = content.toLocaleLowerCase().indexOf(query)
  const start = Math.max(0, matchIndex - 45)
  const end = Math.min(content.length, matchIndex + query.length + 55)
  return `${start > 0 ? "…" : ""}${content.slice(start, end)}${end < content.length ? "…" : ""}`
}

function SearchChatsDialog({
  chats,
  open,
  onOpenChange,
}: {
  chats: Chat[] | Promise<Chat[]>
  open: boolean
  onOpenChange: (open: boolean) => void
}) {
  const navigate = useNavigate()
  const [query, setQuery] = useState("")
  const [results, setResults] = useState<SearchResult[]>([])
  const [searched, setSearched] = useState(false)
  const [loading, setLoading] = useState(false)
  const [error, setError] = useState<string>()

  const search = async (event: FormEvent<HTMLFormElement>) => {
    event.preventDefault()
    const normalizedQuery = query.trim().toLocaleLowerCase()
    if (!normalizedQuery) return

    setLoading(true)
    setError(undefined)
    setSearched(true)
    try {
      const allChats = await chats
      const matchingResults: (SearchResult | null)[] = new Array(allChats.length).fill(null)
      let nextChatIndex = 0
      const searchNextChat = async () => {
        while (nextChatIndex < allChats.length) {
          const index = nextChatIndex++
          const chat = allChats[index]
          const chatWithMessages = await getChatWithMessages(chat.id)
          const message = getMatchingMessage(chatWithMessages.messages, normalizedQuery)
          const nameMatches = chat.name?.toLocaleLowerCase().includes(normalizedQuery) ?? false
          if (nameMatches || message) matchingResults[index] = { chat, message }
        }
      }

      await Promise.all(
        Array.from({ length: Math.min(5, allChats.length) }, () => searchNextChat()),
      )
      setResults(matchingResults.filter((result): result is SearchResult => result !== null))
    } catch (searchError) {
      setError(searchError instanceof Error ? searchError.message : t`Unable to search chats.`)
      setResults([])
    } finally {
      setLoading(false)
    }
  }

  const openChat = (chatId: string) => {
    onOpenChange(false)
    navigate(`/chats/${chatId}`)
  }

  return (
    <Dialog open={open} onOpenChange={onOpenChange}>
      <DialogContent className="sm:max-w-xl">
        <DialogHeader>
          <DialogTitle><Trans>Search chats</Trans></DialogTitle>
          <DialogDescription>
            <Trans>Search chat names and conversation messages.</Trans>
          </DialogDescription>
        </DialogHeader>
        <form className="flex gap-2" onSubmit={search}>
          <Input
            type="search"
            autoFocus
            placeholder={t`Search chats`}
            aria-label={t`Search chats`}
            value={query}
            onChange={(event) => setQuery(event.target.value)}
          />
          <Button type="submit" disabled={loading || !query.trim()} aria-label={t`Search`}>
            {loading ? <LoaderCircle className="size-4 animate-spin" /> : <Search className="size-4" />}
            <span className="sr-only"><Trans>Search</Trans></span>
          </Button>
        </form>

        <div className="max-h-80 overflow-y-auto" aria-live="polite">
          {loading && (
            <p className="py-6 text-center text-sm text-muted-foreground">
              <Trans>Searching chats...</Trans>
            </p>
          )}
          {error && <p className="py-4 text-sm text-destructive" role="alert">{error}</p>}
          {!loading && !error && searched && results.length === 0 && (
            <p className="py-6 text-center text-sm text-muted-foreground">
              <Trans>No results found.</Trans>
            </p>
          )}
          {!loading && results.length > 0 && (
            <ul className="divide-y">
              {results.map(({ chat, message }) => (
                <li key={chat.id}>
                  <button
                    type="button"
                    className="w-full rounded-md px-3 py-3 text-left hover:bg-accent focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring"
                    onClick={() => openChat(chat.id)}
                  >
                    <span className="block truncate text-sm font-medium">
                      {chat.name || <Trans>New chat</Trans>}
                    </span>
                    {message && (
                      <span className="mt-1 block line-clamp-2 text-xs text-muted-foreground">
                        {message}
                      </span>
                    )}
                  </button>
                </li>
              ))}
            </ul>
          )}
        </div>
      </DialogContent>
    </Dialog>
  )
}

export default SearchChatsDialog
