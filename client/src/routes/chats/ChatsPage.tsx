import { Book } from "lucide-react"
import { useState } from "react"
import { Route } from "../../lib/types/Route"
import { defer, Navigate, useOutlet } from "react-router-dom"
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
  const outlet = useOutlet({ openDocuments, setOpenDocuments, setHasCitedDocuments })

  return (
    <div className="w-full flex flex-col h-screen">
      <Navigation>
        {outlet && hasCitedDocuments && (
          <Toggle onClick={() => setOpenDocuments(!openDocuments)} variant="outline" pressed={openDocuments}>
            <Book className="h-4 w-4 mr-0 md:mr-2" /> <span className="hidden md:block"><Trans>Documents list</Trans></span>
          </Toggle>
        )}
      </Navigation>
      <main className="h-full overflow-hidden">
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
      loader: async () => defer({ chats: getChats() }),
    },
    ChatRoute
  ],
  handle: {
    getPageName: () => <Trans>Chats</Trans>,
  }
}

export default ChatsRoute