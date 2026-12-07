
import { ChevronsLeft, FileText, SquareArrowOutUpRight } from "lucide-react"
import { Button } from "../ui/button"
import { ScrollArea } from "../ui/scroll-area"
import { Suspense } from "react"
import DocumentViewer from "../ui/custom/document-viewer"
import AsyncErrorAlert from "@/components/ui/custom/async-error-alert"
import { Await, useLoaderData } from "react-router-dom"
import { Skeleton } from "@/components/ui/skeleton"
import Repeat from "@/components/ui/custom/repeat"
import { Message, MessageRole } from "@/lib/types/Message"
import { Card, CardDescription, CardHeader, CardTitle } from "@/components/ui/card"
import { Trans } from "@lingui/react/macro"
import { DocumentSource } from "@/lib/types/Chat"

// Public utility used by other routes; keep the component HMR rule disabled here.
// eslint-disable-next-line react-refresh/only-export-components
export function getDocumentSources(messages: Message[]) {
  const documentsGroup = new Map<string, DocumentSource>()

  for (const message of messages) {
    if (message.role === MessageRole.Assistant && message.sources) {
      for (const source of message.sources) {
        if (source.type === "docs" && source.references.length > 0) {
          const filename = source.filename
          const type = source.type
          const references = source.references
          const present = documentsGroup.get(filename)

          if (present) {
            const referencesSet = new Set(present.references.concat(references))
            documentsGroup.set(filename, {filename, type, references: Array.from(referencesSet.values())})
          } else {
            documentsGroup.set(filename, {filename, type , references})
          }
        }
      }
    }
  }

  return Array.from(documentsGroup.values())
}

// Public utility used by other routes; keep the component HMR rule disabled here.
// eslint-disable-next-line react-refresh/only-export-components
export function hasDocumentSources(messages: Message[]) {
  return getDocumentSources(messages).length > 0
}

function DocumentList({ messages, onDocumentClick }: {
  messages: Message[]
  onDocumentClick: (document: DocumentSource) => void
}) {
  // NOTE: chatWithMassages is of type ChageWithMessages but since the component is reused in Ask we are only expecting messges
  const data = useLoaderData() as unknown as { chatWithMessages: Promise<{messages: Message[]}> }

  return (
    <ScrollArea className="h-full">
      <div className="grid gap-2 p-6 pt-0">
        <Suspense
          fallback={(
            <Repeat times={5}>
              <Skeleton className="h-10" />
            </Repeat>
          )}
        >
          <Await resolve={data.chatWithMessages} errorElement={<AsyncErrorAlert />}>
            {() => (
              <>
                {getDocumentSources(messages).map((document, index) => (
                  <div className="flex space-x-2" key={"document" + index}>
                    <DocumentButton document={document} onClick={onDocumentClick} />
                  </div>
                ))}
              </>
            )}
          </Await>
        </Suspense>
      </div>
    </ScrollArea>

  )
}

function DocumentPreview({ document, onClose, initialReferenceId }: {
  document: DocumentSource
  onClose: () => void
  initialReferenceId?: number
}) {
  return (
    <div className="h-full min-h-0 flex flex-col p-4 pt-0 space-y-3">
      <div className="flex flex-none space-x-2">
        <Button variant="ghost" size="icon" className="flex-none" aria-label="Back to document list" onClick={onClose}>
          <ChevronsLeft className="h-4 w-4" />
        </Button>
        <DocumentButton document={document} onClick={() => undefined} />
        {document.references[0].uri && (
          <a href={document.references[0].uri} target="_blank">
            <Button variant="outline">
              <SquareArrowOutUpRight className="h-4 w-4" />
              <Trans>Original</Trans>
            </Button>
          </a>
        )}
      </div>
      <DocumentViewer s3Bucket={document.references[0].s3_bucket} s3Path={document.references[0].s3_path} filename={document.filename} references={document.references} initialReferenceId={initialReferenceId}/>
    </div>
  )
}

function DocumentButton({ document, onClick }: {
  document: DocumentSource,
  onClick: (document: DocumentSource) => void
}) {
  return (
    <Button
      variant="outline"
      size="default"
      className="w-full"
      onClick={() => onClick(document)}
    >
      <div className="flex justify-between w-full items-center">
        <FileText className="h-4 w-4 mr-2 flex-none" />
        <div className="min-w-0 flex-1 truncate text-left">
          <div className="truncate font-mono text-xs">{document.filename}</div>
          <div className="truncate text-[10px] text-muted-foreground">{document.references.length} matched {document.references.length === 1 ? "chunk" : "chunks"}</div>
        </div>
      </div>
    </Button>
  )
}

function ChatDocuments({ messages, openDocument, setOpenDocument, initialReferenceId }: {
  messages: Message[]
  openDocument: DocumentSource | undefined
  setOpenDocument: (value: DocumentSource | undefined) => void
  initialReferenceId?: number
}) {
  if (!hasDocumentSources(messages)) return null

  return (
    <Card className="chat-inspector m-0 flex h-full w-full shrink-0 flex-col overflow-hidden rounded-none border-y-0 border-r-0 border-l bg-background shadow-none md:w-[400px]">
      <CardHeader className="flex-none space-y-1 border-b border-border/70 px-5 py-4">
        <CardTitle className="text-sm font-semibold"><Trans>Documents list</Trans></CardTitle>
        <CardDescription className="text-xs"><Trans>List of documents referenced in the conversation</Trans></CardDescription>
      </CardHeader>
      <div className="flex-1 min-h-0 overflow-hidden">
        {openDocument
          ? (
            <DocumentPreview
              document={openDocument}
              onClose={() => setOpenDocument(undefined)}
              initialReferenceId={initialReferenceId}
            />
          )
          : (
            <DocumentList
              messages={messages}
              onDocumentClick={setOpenDocument}
            />
          )
        }
      </div>
    </Card>
  )
}

export default ChatDocuments
