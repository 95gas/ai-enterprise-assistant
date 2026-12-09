import Navigation from "@/components/ui/custom/navigation"
import { Route } from "@/lib/types/Route"
import { Folder } from "lucide-react"
import { getDocuments } from "@/api/document"
import { ScrollArea } from "@/components/ui/scroll-area"
import DocumentsTableCard from "./DocumentsTableCard"
import { Trans } from "@lingui/react/macro"

function DocumentPage() {
  return (
    <div className="w-full flex flex-col h-screen">
      <Navigation />
      <main className="h-full overflow-hidden">
        <ScrollArea className="h-full">
          <div className="w-full px-6 py-8 md:px-10 md:py-10 xl:px-14">
            <div className="mx-auto w-full max-w-7xl">
              <DocumentsTableCard />
            </div>
          </div>
        </ScrollArea>
      </main>
    </div>
  )
}

const DocumentRoute: Route = {
  path: "documents",
  element: <DocumentPage/>,
  loader: async () => {
    const documents = getDocuments()

    return { documents }
  },
  handle: {
    getPageName: () => <Trans>Documents</Trans>,
    getPageSidebar: () => ({
      group: "workarea",
      icon: <Folder className='h-4 w-4'/>
    }),
  }
}

export default DocumentRoute
