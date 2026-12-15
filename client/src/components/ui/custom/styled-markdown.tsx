import Markdown from "react-markdown";
import remarkBreaks from "remark-breaks"
import { TypographyH1 } from "../typography/h1";
import { TypographyH2 } from "../typography/h2";
import { TypographyH3 } from "../typography/h3";
import { TypographyH4 } from "../typography/h4";
import { TypographyBlockquote } from "../typography/blockquote";
import { TypographyInlineCode } from "../typography/inlinecode";
import { TypographyP } from "../typography/p";
import { TypographySmall } from "../typography/small";
import { TypographyUl } from "../typography/ul";
import { TypographyOl } from "../typography/ol";
import remarkGfm from 'remark-gfm';
import rehypeRaw from "rehype-raw";
import rehypeSlug from "rehype-slug";
import { Table, TableBody, TableCell, TableFooter, TableHead, TableHeader, TableRow } from "../table";
import { PhrasingContent, Root, RootContent } from "mdast";
import { VFile } from "vfile";
import { visit, SKIP } from "unist-util-visit";
import { PropsWithChildren, type ReactNode } from "react";
import { TypographyA } from "../typography/a";
import { Tooltip, TooltipContent, TooltipProvider, TooltipTrigger } from "../tooltip";
import { cn } from "@/lib/utils";
import { PythonMarkdownFence } from "@/components/sections/PythonCodeBlock";

// This is a simplified conceptual representation, not directly usable code.
function remerkHighlight({ highlight }: {
  highlight?: [number, number]
}) {
  return function (tree: Root, file: VFile) {
    if (!highlight) {
      return
    }

    visit(tree, "text", (node, index, parent) => {
      if (!node.position || node.position.start.offset === undefined || node.position.end.offset === undefined || !parent || typeof index !== 'number') {
        return // Skip unusable nodes
      }

      const nodeStart = node.position.start.offset
      const nodeEnd = node.position.end.offset
      const highlightStart = highlight[0]
      const highlightEnd = highlight[1]

      if (nodeStart >= highlightEnd || nodeEnd <= highlightStart) {
        return // Skip nodes outside highlight range
      }

      const originalValue = node.value
      const newNodes: RootContent[] | PhrasingContent[] = []

      // calculate the text before the start of the highlight
      let beforeStartTextLength = 0
      if (nodeStart < highlightStart) {
        const beforeStartMarkdown = file.value.slice(nodeStart, highlightStart)
        if (beforeStartMarkdown.length > 0) {
          for (let i = 0; i < beforeStartMarkdown.length; i++) {
            if (beforeStartMarkdown.at(i) === originalValue.at(beforeStartTextLength)) {
              beforeStartTextLength += 1
            }
          }
        }
      }

      // calculate the text (highlighted) before the end of the highlight
      let beforeEndTextLenght = originalValue.length
      if (nodeEnd > highlightEnd) {
        beforeEndTextLenght = 0
        const beforeMarkdown = file.value.slice(nodeStart, highlightEnd)
        if (beforeMarkdown.length > 0) {
          for (let i = 0; i < beforeMarkdown.length; i++) {
            if (beforeMarkdown.at(i) === originalValue.at(beforeEndTextLenght)) {
              beforeEndTextLenght += 1
            }
          }
        }
      }

      if (beforeStartTextLength > 0) {
        const beforeStartText = originalValue.substring(0, beforeStartTextLength)
        newNodes.push({ type: 'text', value: beforeStartText })
      }

      if (beforeStartTextLength !== beforeEndTextLenght) {
        const text = originalValue.substring(beforeStartTextLength, beforeEndTextLenght)
        newNodes.push({ type: 'html', value: `<mark>${text}</mark>` })
      }

      if (beforeEndTextLenght > 0) {
        const afterEndText = originalValue.substring(beforeEndTextLenght)
        newNodes.push({ type: 'text', value: afterEndText })
      }

      if (newNodes.length > 0) {
        parent.children.splice(index, 1, ...newNodes)
        return [SKIP, index + newNodes.length]
      }
    })
  }
}

function TableWrapper({ children }: PropsWithChildren) {
  return (
    <div className="my-4 w-full overflow-x-auto rounded-lg border bg-card shadow-sm">
      <Table className="w-max min-w-full border-separate border-spacing-0">
        {children}
      </Table>
    </div>
  )
}

function MarkdownTableHeader(props: React.ComponentProps<typeof TableHeader>) {
  return <TableHeader {...props} className={cn("[&_tr]:border-b-0", props.className)} />
}

function MarkdownTableRow(props: React.ComponentProps<typeof TableRow>) {
  return (
    <TableRow
      {...props}
      className={cn(
        "border-b border-border/70 odd:bg-background even:bg-muted/30 hover:bg-accent/60",
        props.className,
      )}
    />
  )
}

function MarkdownTableHead(props: React.ComponentProps<typeof TableHead>) {
  return (
    <TableHead
      {...props}
      className={cn(
        "h-auto whitespace-nowrap border-b border-border bg-muted/70 px-4 py-3 text-xs font-semibold uppercase tracking-wide text-muted-foreground",
        props.className,
      )}
    />
  )
}

function MarkdownTableCell(props: React.ComponentProps<typeof TableCell>) {
  return (
    <TableCell
      {...props}
      className={cn(
        "whitespace-nowrap border-b border-border/70 px-4 py-3 align-middle leading-6",
        props.className,
      )}
    />
  )
}

/**
 * Phase 28.C: pre-process the markdown source to wrap inline `[N]`, `【N】`,
 * or `citeN` citation markers in a `<cite data-ref="N">【N】</cite>`
 * citation markers in a `<cite data-ref="N">[N]</cite>` HTML span,
 * which `rehype-raw` then surfaces as an element so the `components`
 * override below renders it as a Tooltip-wrapped span carrying the
 * chunk-text preview.
 *
 * Skips matches inside fenced code blocks (```…```) and inline code
 * (``…``) so a sample like `arr[0]` in a code snippet doesn't get
 * mistaken for a citation. Model-token markers are normalized to `【N】`
 * even while a reply is streaming before its source references arrive.
 * Provider turn-style markers are discarded because they cannot be mapped
 * safely to this app's source references.
 */
function wrapInlineCitations(
  source: string,
  references: CitationReference[],
  hideCitations = false,
): { markdown: string; referenceIdByDisplayId: Map<number, number> } {
  const knownIds = new Set(references.map(reference => reference.reference_id))
  const webReferenceIds = references
    .filter(reference => reference.isWeb && reference.uri)
    .sort((first, second) => first.reference_id - second.reference_id)
    .map(reference => reference.reference_id)
  const displayIdByOriginal = new Map<number, number>()
  const referenceIdByDisplayId = new Map<number, number>()
  const fallbackReferenceIdByOriginal = new Map<number, number>()
  const usedFallbackReferenceIds = new Set<number>()

  let out = ""
  let i = 0
  let inFence = false
  while (i < source.length) {
    if (source.startsWith("```", i)) {
      out += "```"
      i += 3
      inFence = !inFence
      continue
    }
    if (inFence) {
      out += source[i]
      i += 1
      continue
    }
    if (source[i] === "`") {
      const end = source.indexOf("`", i + 1)
      if (end !== -1 && source.slice(i + 1, end).indexOf("\n") === -1) {
        out += source.slice(i, end + 1)
        i = end + 1
        continue
      }
    }
    if (source[i] === "[" || source.startsWith("【", i) || source.startsWith("cite", i)) {
      const citation = /^(?:\[([\d\s,，\-–—]+)\]|【([\d\s,，\-–—]+)】|cite((?:turn)?\d+(?:[\s,，\-–—]*(?:[\s,，\-–—]*)?(?:turn)?\d+)*))/i.exec(source.slice(i))
      if (citation) {
        // These provider turn IDs do not identify our source references. Hide
        // them rather than risk linking a claim to an unrelated source.
        if (citation[3] && /turn\s*\d+/i.test(citation[3])) {
          i += citation[0].length
          continue
        }
        const ids = (citation[1] ?? citation[2] ?? citation[3] ?? "")
          .replace(//g, ",")
          .match(/\d+/g)
          ?.map(Number) ?? []
        if (hideCitations && (knownIds.size === 0 || ids.every(id => knownIds.has(id)))) {
          i += citation[0].length
          continue
        }
        if (ids.length > 0) {
          const hasUnknownIds = ids.some(id => !knownIds.has(id))
          const resolvedReferenceIds = ids.map(id => {
            if (!hasUnknownIds && knownIds.has(id)) return id

            let fallbackId = fallbackReferenceIdByOriginal.get(id)
            if (fallbackId === undefined) {
              fallbackId = webReferenceIds.find(referenceId => !usedFallbackReferenceIds.has(referenceId))
              if (fallbackId !== undefined) {
                fallbackReferenceIdByOriginal.set(id, fallbackId)
                usedFallbackReferenceIds.add(fallbackId)
              }
            }
            return fallbackId
          })

          if (resolvedReferenceIds.every((id): id is number => id !== undefined)) {
            out += ids.map((id, index) => {
            let displayId = displayIdByOriginal.get(id)
            if (displayId === undefined) {
              displayId = displayIdByOriginal.size + 1
              displayIdByOriginal.set(id, displayId)
            }
            referenceIdByDisplayId.set(displayId, resolvedReferenceIds[index])
            return `<cite data-ref="${displayId}">【${displayId}】</cite>`
            }).join(", ")
          }
          i += citation[0].length
          continue
        }
        if (ids.length > 0) {
          out += `【${ids.join(", ")}】`
          i += citation[0].length
          continue
        }
      }
    }
    out += source[i]
    i += 1
  }

  return { markdown: out, referenceIdByDisplayId }
}

export type CitationReference = {
  reference_id: number
  text?: string | null
  s3_page?: string | null
  chunk_number?: number | null
  uri?: string | null
  isWeb?: boolean
  onClick?: () => void
}

function CitationToken({
  refId,
  reference,
  children,
}: {
  refId: number
  reference?: CitationReference
  children: React.ReactNode
}) {
  const className =
    "chat-citation rounded px-1 font-medium focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring"
  const target = reference?.onClick
    ? (
      <button
        type="button"
        className={`${className} cursor-pointer`}
        onClick={reference.onClick}
        aria-label={`Open document citation ${refId}`}
      >
        {children}
      </button>
    )
    : reference?.uri
      ? (
        <a
          href={reference.uri}
          target="_blank"
          rel="noreferrer"
          className={`${className} cursor-pointer`}
          aria-label={`Open web citation ${refId} in a new tab`}
        >
          {children}
        </a>
      )
      : <span className="text-primary font-medium">{children}</span>
  if (!reference?.text) return target

  return (
    <Tooltip>
      <TooltipTrigger asChild>{target}</TooltipTrigger>
      <TooltipContent side="top" className="max-w-md text-xs whitespace-pre-line">
        {reference.text}
      </TooltipContent>
    </Tooltip>
  )
}

export function StyledMarkdown({ children, highlight, references, hideCitations = false, codeTools = false, isStreaming = false }: {
  children: string,
  highlight?: [number, number],
  hideCitations?: boolean,
  codeTools?: boolean,
  isStreaming?: boolean,
  /**
   * Optional citation references for inline `[N]` hover preview
   * (Phase 28.C). When supplied, every `[N]` whose `N` matches a
   * `reference_id` becomes a Tooltip showing the chunk text.
   * Undefined for non-chat callers (manual / privacy / changelog) so
   * the legacy code path is unaffected.
   */
  references?: CitationReference[],
}) {
  const { markdown: transformed, referenceIdByDisplayId } = wrapInlineCitations(
    children,
    references ?? [],
    hideCitations,
  )
  const refsById = new Map<number, CitationReference>()
  const referencesBySourceId = new Map((references ?? []).map(reference => [reference.reference_id, reference]))
  for (const [displayId, sourceId] of referenceIdByDisplayId) {
    const reference = referencesBySourceId.get(sourceId)
    if (reference) refsById.set(displayId, { ...reference, reference_id: displayId })
  }

  return (
    <TooltipProvider delayDuration={150}>
    <Markdown
      remarkPlugins={[ [remerkHighlight, { highlight: highlight }], remarkBreaks, remarkGfm ]}
      rehypePlugins={[rehypeRaw, rehypeSlug]}
      components={{
        h1: TypographyH1,
        h2: TypographyH2,
        h3: TypographyH3,
        h4: TypographyH4,
        p: TypographyP,
        blockquote: TypographyBlockquote,
        code: TypographyInlineCode,
        ...(codeTools ? {
          pre: ({ children: codeChildren }: { children?: ReactNode }) => (
            <PythonMarkdownFence isStreaming={isStreaming}>{codeChildren}</PythonMarkdownFence>
          ),
        } : {}),
        small: TypographySmall,
        ul: TypographyUl,
        ol: TypographyOl,
        a: TypographyA,
        table: TableWrapper,
        thead: MarkdownTableHeader,
        tbody: TableBody,
        tfoot: TableFooter,
        tr: MarkdownTableRow,
        th: MarkdownTableHead,
        td: MarkdownTableCell,
        mark: ({ children }) => (
          <mark className="rounded-sm bg-primary/20 px-0.5 text-foreground decoration-primary/50 ring-1 ring-inset ring-primary/30">
            {children}
          </mark>
        ),
        // Phase 28.C: render `<cite data-ref="N">[N]</cite>` (injected
        // by `wrapInlineCitations`) as a Tooltip-wrapped span carrying
        // the chunk-text preview. When `references` is empty, the
        // wrapper is skipped so this override never fires for static
        // markdown pages.
        cite: (props) => {
          const refIdRaw = (props as unknown as { 'data-ref'?: string })['data-ref']
          const refId = refIdRaw ? Number(refIdRaw) : NaN
          const reference = Number.isFinite(refId) ? refsById.get(refId) : undefined
          return <CitationToken refId={refId} reference={reference}>{props.children}</CitationToken>
        },
      }}
    >
      {transformed}
    </Markdown>
    </TooltipProvider>
  )
}
