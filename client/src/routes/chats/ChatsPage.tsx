import { Book } from "lucide-react"
import { useState } from "react"
import { Route } from "../../lib/types/Route"
import { Navigate, useOutlet } from "react-router-dom"
import { Toggle } from "@/components/ui/toggle"
import ChatRoute from "./item/ChatPage"
import Navigation from "@/components/ui/custom/navigation"
import { Trans } from "@lingui/react/macro"
import { getChats } from "@/api/chat"
import { ScrollArea } from "@/components/ui/scroll-area"
import ChatsTableCard from "./ChatsTableCard"

function ChatsPage() {
  const [openDocuments, setOpenDocuments] = useState(false)
  const [hasCitedDocuments, setHasCitedDocuments] = useState(false)
  const [sourceCount, setSourceCount] = useState(0)
  const outlet = useOutlet({ openDocuments, setOpenDocuments, setHasCitedDocuments, setSourceCount })

  return (
    <div className="w-full flex flex-col h-screen bg-white dark:bg-zinc-900">
      <Navigation>
        {outlet && hasCitedDocuments && (
          <Toggle className="h-8 rounded-lg border-border/70 px-2.5 text-xs data-[state=on]:border-primary/30 data-[state=on]:bg-primary/10" onClick={() => setOpenDocuments(!openDocuments)} variant="outline" pressed={openDocuments}>
            <Book className="mr-2 h-3.5 w-3.5" /> <span><Trans>Documents</Trans></span>
            <span className="ml-1 rounded bg-muted px-1.5 py-0.5 font-mono text-[10px] text-muted-foreground">{sourceCount}</span>
          </Toggle>
        )}
      </Navigation>
      <main className="h-full overflow-hidden bg-white dark:bg-zinc-900">
        {outlet ?? <Navigate to="/ask" replace />}
      </main>
    </div>
  )
}

const ChatsRoute: Route = {
  path: "chats",
  element: <ChatsPage />,
  children: [
    {
      index: true,
      element: (
        <ScrollArea className="h-full">
          <div className="w-full p-4 md:p-6">
            <ChatsTableCard />
          </div>
        </ScrollArea>
      ),
      loader: async () => ({ chats: getChats() }),
    },
    ChatRoute
  ],
  handle: {
    getPageName: () => <Trans>Chats</Trans>,
  }
}

export default ChatsRoute
