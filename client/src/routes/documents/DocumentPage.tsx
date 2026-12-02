import Navigation from "@/components/ui/custom/navigation"
import { Route } from "@/lib/types/Route"
import { Folder } from "lucide-react"
import { getDocuments } from "@/api/document"
import { defer } from "react-router-dom"
import { ScrollArea } from "@/components/ui/scroll-area"
import DocumentsTableCard from "./DocumentsTableCard"
import { Trans } from "@lingui/react/macro"
import { Breadcrumb, BreadcrumbItem, BreadcrumbList, BreadcrumbPage } from "@/components/ui/breadcrumb"

function DocumentPage() {
  return (
    <div className="w-full flex flex-col h-screen">
      <Navigation />
      <main className="h-full overflow-hidden">
        <ScrollArea className="h-full">
          <div className="w-full p-4 md:p-6">
            <div className="mb-5">
              <Breadcrumb>
                <BreadcrumbList>
                  <BreadcrumbItem>
                    <BreadcrumbPage><Trans>All Documents</Trans></BreadcrumbPage>
                  </BreadcrumbItem>
                </BreadcrumbList>
              </Breadcrumb>
            </div>
            <div className="grid gap-4">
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

    return defer({ documents })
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