import { ScrollArea, ScrollBar } from "../scroll-area"
import { Button } from "../button"
import { ChevronLeft, ChevronRight, ChevronsLeft, ChevronsRight } from "lucide-react"
import { useEffect, useRef, useState } from "react"
import { StyledMarkdown } from "./styled-markdown"
import { Skeleton } from "../skeleton"
import { Document } from "@/lib/types/Document"
import { t } from "@lingui/core/macro"
import { Trans } from "@lingui/react/macro"
import { DocumentSource } from "@/lib/types/Chat"

type DocumentReference = DocumentSource["references"][number]

function getReferenceKey(reference: DocumentReference) {
  return JSON.stringify([
    reference.reference_id,
    reference.s3_page,
    reference.reference_index,
    reference.text,
  ])
}

// enum FileType {
//   PDF = ".pdf",
//   Markdown = ".md",
//   Text = ".txt",
//   Excel = ".xlsx",
// }

function MarkdownRenderer({ s3Bucket, s3Path, filename, pages, setPages, pageNumber, highlight, scrollAreaRef }: {
  s3Bucket: Document['s3_bucket'],
  s3Path: Document['s3_path'],
  filename: Document['filename'],
  pages: string[],
  setPages: (pages: string[]) => void,
  pageNumber: number,
  highlight?: [number, number],
  scrollAreaRef: React.RefObject<HTMLDivElement>
}) {
  const [markdownContent, setMarkdownContent] = useState("")
  const [loading, setLoading] = useState(true)
  const [loadError, setLoadError] = useState<"deleted" | "error" | null>(null)

  useEffect(() => {
    let active = true
    const loadPages = async () => {
      setLoading(true)
      setLoadError(null)
      setPages([])
      try {
        const response = await fetch(`/api/general/v0/docs/${s3Bucket}/${encodeURIComponent(s3Path)}/${encodeURIComponent(filename)}`)
        if (!active) return
        if (response.ok) {
          const body = await response.json()
          if (active) {
            const availablePages = Object.values(body) as string[]
            if (availablePages.length === 0) {
              setLoadError("deleted")
              setLoading(false)
            } else {
              setPages(availablePages)
            }
          }
        } else {
          setLoadError(response.status === 404 ? "deleted" : "error")
          setMarkdownContent(t`Error loading the document`)
          setLoading(false)
        }
      } catch {
        if (active) {
          setLoadError("error")
          setMarkdownContent(t`Error loading the document`)
          setLoading(false)
        }
      }
    }

    loadPages()
    return () => { active = false }
  }, [s3Bucket, s3Path, filename, setPages])

  useEffect(() => {
    let active = true
    const loadPage = async () => {
      setLoading(true)
      setLoadError(null)
      try {
        const params = new URLSearchParams({s3_page: pages[pageNumber - 1]})
        const response = await fetch(`/api/general/v0/docs/${s3Bucket}/${encodeURIComponent(s3Path)}/${encodeURIComponent(filename)}?${params.toString()}`)
        if (!active) return
        if (response.ok) {
          const text = await response.text()
          if (active) setMarkdownContent(text)
        } else {
          setLoadError(response.status === 404 ? "deleted" : "error")
          setMarkdownContent(t`Error loading the document`)
        }
      } catch {
        if (active) {
          setLoadError("error")
          setMarkdownContent(t`Error loading the document`)
        }
      } finally {
        if (active) setLoading(false)
      }
    }

    if (pages.length >= 1) {
      loadPage()
    }
    return () => { active = false }
  }, [s3Bucket, s3Path, filename, pages, pageNumber])

  useEffect(() => {
    if (!loading) {
      scrollAreaRef.current?.querySelector("mark")?.scrollIntoView({
        behavior: "smooth",
        block: "center",
      })
    }
  }, [loading, scrollAreaRef, highlight])

  if (loading) {
    return <Skeleton className="h-10" />
  } else if (loadError === "deleted") {
    return (
      <div className="flex min-h-full w-full items-center justify-center px-6 py-12 text-center text-muted-foreground">
        <p><Trans>Deleted from the knowledge base</Trans></p>
      </div>
    )
  } else {
    return <StyledMarkdown highlight={highlight}>{markdownContent}</StyledMarkdown>
  }
}

function DocumentViewer({ s3Bucket, s3Path, filename, references, initialReferenceId }: {
  s3Bucket: Document['s3_bucket'],
  s3Path: Document['s3_path'],
  filename: Document['filename'],
  references?: DocumentSource['references']
  initialReferenceId?: number
}) {
  const [pages, setPages] = useState<string[]>([])
  const [pageNumber, setPageNumber] = useState<number>(1)
  const [selectedReferenceKey, setSelectedReferenceKey] = useState<string>()
  const scrollAreaRef = useRef<HTMLDivElement>(null)
  const selectedReference = references?.find(reference => getReferenceKey(reference) === selectedReferenceKey)

  const onReferenceChange = (reference: DocumentReference) => {
    setSelectedReferenceKey(getReferenceKey(reference))
    const pageIndex = pages.findIndex(page => page === reference.s3_page)
    if (pageIndex >= 0) {
      setPageNumber(pageIndex + 1)
    }
  }

  const onPageNumberChange = (value: number) => {
    setSelectedReferenceKey(undefined)
    setPageNumber(value)
  }

  useEffect(() => {
    setPageNumber(1)
    setSelectedReferenceKey(undefined)
  }, [s3Bucket, s3Path, filename])

  // Phase 27.B+C.2: pre-select the reference the user clicked on the
  // chat-message citation badge. We can only resolve the page once
  // `pages` has loaded (the indexOf below depends on it), so this
  // effect waits for both inputs.
  useEffect(() => {
    if (initialReferenceId === undefined || pages.length === 0) return
    const reference = references?.find(r => r.reference_id === initialReferenceId)
    if (!reference) return
    setSelectedReferenceKey(getReferenceKey(reference))
    const idx = pages.findIndex(p => p === reference.s3_page)
    if (idx >= 0) {
      setPageNumber(idx + 1)
    }
  }, [initialReferenceId, pages, references])

  return (
    <div className="flex h-full min-h-0 flex-1 flex-col overflow-hidden gap-3">
      <ScrollArea className="w-full min-h-0 flex-1 rounded-md border bg-muted/20">
        <div ref={scrollAreaRef} className="chat-document-reader min-h-full px-5 py-7 text-sm leading-[1.8]">
          <div className="mx-auto w-full max-w-[68ch]">
            <MarkdownRenderer
              s3Bucket={s3Bucket}
              s3Path={s3Path}
              filename={filename}
              pages={pages}
              setPages={setPages}
              pageNumber={pageNumber}
              highlight={selectedReference && selectedReference.s3_page === pages[pageNumber - 1]
                ? selectedReference.reference_index
                : undefined}
              scrollAreaRef={scrollAreaRef}
            />
          </div>
        </div>
        <ScrollBar orientation="vertical" />
      </ScrollArea>
      {pages.length > 1 && (
        <div className="flex flex-none items-center justify-center space-x-1.5 font-mono tabular-nums">
          <Button variant="outline" size="icon" aria-label={t`First page`} disabled={pageNumber <= 1} onClick={() => onPageNumberChange(1)}>
            <ChevronsLeft className="h-4 w-4"/>
          </Button>
          <Button variant="outline" size="icon" aria-label={t`Previous page`} disabled={pageNumber <= 1} onClick={() => onPageNumberChange(pageNumber - 1)}>
            <ChevronLeft className="h-4 w-4"/>
          </Button>
          <p className="px-2 text-xs text-muted-foreground"><Trans>Page {pageNumber} of {pages.length}</Trans></p>
          <Button variant="outline" size="icon" aria-label={t`Next page`} disabled={pageNumber >= pages.length} onClick={() => onPageNumberChange(pageNumber + 1)}>
            <ChevronRight className="h-4 w-4"/>
          </Button>
          <Button variant="outline" size="icon" aria-label={t`Last page`} disabled={pageNumber >= pages.length} onClick={() => onPageNumberChange(pages.length)}>
            <ChevronsRight className="h-4 w-4"/>
          </Button>
        </div>
      )}
      {references && references.length > 0 && (
        <div className="flex-none">
          <div className="mb-1 flex items-center justify-between px-1">
            <p className="text-xs font-medium text-foreground"><Trans>Cited passages</Trans></p>
            {selectedReference && <p className="text-[10px] text-muted-foreground"><Trans>Selected source</Trans></p>}
          </div>
          <ScrollArea className="h-24 w-full rounded-md">
            <div className="grid gap-1 pr-3">
              {references.map(reference => {
                const referenceKey = getReferenceKey(reference)
                const isSelected = referenceKey === selectedReferenceKey
                const referencePage = pages.findIndex(page => page === reference.s3_page) + 1
                return (
                  <button
                    key={referenceKey}
                    type="button"
                    aria-pressed={isSelected}
                    className={`citation-source-row ${isSelected ? "citation-source-row-selected" : ""}`}
                    onClick={() => onReferenceChange(reference)}
                  >
                    <span className="flex min-w-0 items-center justify-between gap-3">
                      <span className="truncate text-xs font-medium">
                        <Trans>Chunk {reference.chunk_number ?? reference.reference_id}</Trans>
                      </span>
                      {referencePage > 0 && (
                        <span className="shrink-0 font-mono text-[10px] text-muted-foreground">
                          <Trans>Page {referencePage}</Trans>
                        </span>
                      )}
                    </span>
                    {reference.text && <span className="citation-source-excerpt">{reference.text}</span>}
                  </button>
                )
              })}
            </div>
          </ScrollArea>
        </div>
      )}
    </div>
  )
}
export default DocumentViewer
