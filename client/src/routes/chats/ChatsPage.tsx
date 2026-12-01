import { Book } from "lucide-react"
import { useState } from "react"
import { Route } from "../../lib/types/Route"
import { defer, Navigate, useOutlet } from "react-router-dom"
import { Toggle } from "@/components/ui/toggle"
import { getChats } from "@/api/chat"
import { Chat } from "@/lib/types/Chat"
import ChatRoute from "./item/ChatPage"
import Navigation from "@/components/ui/custom/navigation"
import { Trans } from "@lingui/react/macro"
import RecentChatsGroup from "./RecentChatsGroup"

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
    ChatRoute
  ],
  loader: async () => {
    // the user will be the username given by the login
    const chats = getChats()

    return defer({ chats: chats })
  },
  handle: {
    getPageName: () => <Trans>Chats</Trans>,
    getPageActions: (data, open) => {
      const chats = (data as { chats: Chat[] }).chats

        return <RecentChatsGroup chats={chats} open={open} />
    }
  }
}

export default ChatsRoute