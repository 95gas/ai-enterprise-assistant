
import { Avatar, AvatarFallback, AvatarImage } from "../ui/avatar";
import { Button } from "../ui/button";
import { memo, useEffect, useState } from "react";
import { Card } from "../ui/card";
import { AssistantMessage, Message, UserMessage } from "@/lib/types/Message";
import { AgentActionFrame } from "@/lib/types/AgentAction";
import { Brain, Copy, Download, FileText, LoaderCircle, ThumbsDown, ThumbsUp, User } from "lucide-react";
import { StyledMarkdown } from "../ui/custom/styled-markdown";
import { PersistentTraceBlock } from "./PersistentTraceBlock";
import AgentActionRow from "./AgentActionRow";
import ChatAttachmentCard from "./ChatAttachmentCard";
import { Trans } from "@lingui/react/macro";
import { toast } from "sonner";
import { t } from "@lingui/core/macro";
import copy from "copy-to-clipboard";
import { Source } from "@/lib/types/Chat";
import { getChatFile, getChatFileDownloadUrl, saveMessageFeedback } from "@/api/chat";
import Markdown from "react-markdown";
import remarkGfm from "remark-gfm";
import { PythonMarkdownFence } from "./PythonCodeBlock";

function MessageTimestamp({ timestamp }: { timestamp?: string }) {
  if (!timestamp) return null
  const date = new Date(timestamp)
  if (Number.isNaN(date.getTime())) return null

  const now = new Date()
  const isSameLocalDate = (first: Date, second: Date) =>
    first.getFullYear() === second.getFullYear() &&
    first.getMonth() === second.getMonth() &&
    first.getDate() === second.getDate()
  const time = new Intl.DateTimeFormat(undefined, {
    hour: "numeric",
    minute: "2-digit",
  }).format(date)
  const yesterday = new Date(now)
  yesterday.setDate(yesterday.getDate() - 1)

  let label = time
  if (isSameLocalDate(date, yesterday)) {
    label = `${t`Yesterday`} · ${time}`
  } else if (!isSameLocalDate(date, now)) {
    const dateLabel = new Intl.DateTimeFormat(undefined, {
      month: "short",
      day: "numeric",
      ...(date.getFullYear() !== now.getFullYear() ? { year: "numeric" as const } : {}),
    }).format(date)
    label = `${dateLabel} · ${time}`
  }

  const fullDateTime = new Intl.DateTimeFormat(undefined, {
    dateStyle: "full",
    timeStyle: "short",
  }).format(date)

  return (
    <time
      dateTime={timestamp}
      title={fullDateTime}
      aria-label={t`Message sent ${fullDateTime}`}
      className="whitespace-nowrap text-xs leading-5 text-muted-foreground opacity-0 transition-opacity group-hover/message:opacity-100 group-focus-within/message:opacity-100 [@media(hover:none)]:opacity-100"
    >
      {label}
    </time>
  )
}

function UserMessageComponent({ message }: { message: UserMessage }) {
  return (
    <div className="group/message w-full flex space-x-2">
      <div className="max-w-full min-w-0 ml-auto flex flex-col space-y-1">
        <Card
          className="max-w-[min(42rem,88vw)] rounded-2xl border border-foreground/[0.08] bg-foreground/[0.055] px-4 py-3 text-sm text-foreground shadow-none whitespace-pre-wrap"
          style={{ overflowWrap: "anywhere" }}
        >
          <Markdown components={{
            pre: ({ children }) => <PythonMarkdownFence>{children}</PythonMarkdownFence>,
          }}>
            {message.content}
          </Markdown>
        </Card>
        {message.attachments && message.attachments.length > 0 && (
          <div
            className="w-full max-w-full min-w-0 overflow-x-auto overscroll-x-contain"
            aria-label="Message attachments"
          >
            <div className="flex w-max min-w-full flex-nowrap justify-start gap-2 pb-1">
              {message.attachments.map((attachment, index) => (
                <ChatAttachmentCard
                  key={`${attachment.filename}-${index}`}
                  filename={attachment.filename}
                />
              ))}
            </div>
          </div>
        )}
        <div className="flex w-full items-center justify-end gap-1">
          <MessageTimestamp timestamp={message.timestamp} />
          <div className="flex items-center opacity-0 transition-opacity group-hover/message:opacity-100 group-focus-within/message:opacity-100 [@media(hover:none)]:opacity-100">
            <Button variant={"ghost"} size={"icon"} className="h-8 w-8" aria-label="Copy message" title="Copy message" onClick={() => {
              copy(message.content)
              toast.info(t`Message copied to clipboard`)
            }}>
              <Copy className="w-4 h-4" aria-hidden />
              <span className="sr-only"><Trans>Copy</Trans></span>
            </Button>
          </div>
        </div>
      </div>
      <Avatar className="bg-background">
        <AvatarImage src="" alt="@you"/>
        <AvatarFallback>
          <User className="h-5 w-5"/>
        </AvatarFallback>
      </Avatar>
    </div>
  )
}

function getGeneratedFiles(content: unknown, chatId: string) {
  const found: string[] = []
  if (typeof content !== "string") return found
  const pattern = /\[Preview ([A-Za-z0-9][A-Za-z0-9._-]{0,119}\.(?:md|tex))\]\(([^)]+)\)/g
  for (const match of content.matchAll(pattern)) {
    const filename = match[1]
    const expectedUrl = `/api/general/v0/chats/${encodeURIComponent(chatId)}/files/${encodeURIComponent(filename)}`
    if (match[2] === expectedUrl && !found.includes(filename)) {
      found.push(filename)
    }
  }
  return found
}

function GeneratedFilePreview({ chatId, filename }: { chatId: string; filename: string }) {
  const [open, setOpen] = useState(false)
  const [content, setContent] = useState<string>()
  const [error, setError] = useState<string>()
  const [loading, setLoading] = useState(false)

  useEffect(() => {
    if (!open || content !== undefined) return
    const controller = new AbortController()
    setLoading(true)
    setError(undefined)
    getChatFile(chatId, filename, controller.signal)
      .then(setContent)
      .catch((fetchError: unknown) => {
        if (!controller.signal.aborted) {
          setError(fetchError instanceof Error ? fetchError.message : t`Unable to load generated file.`)
        }
      })
      .finally(() => {
        if (!controller.signal.aborted) setLoading(false)
      })
    return () => controller.abort()
  }, [chatId, content, filename, open])

  return (
    <details
      className="rounded-md border bg-muted/30 p-3"
      onToggle={(event) => setOpen(event.currentTarget.open)}
    >
      <summary className="flex cursor-pointer items-center gap-2 font-medium">
        <FileText className="h-4 w-4" />
        <Trans>Generated file:</Trans> {filename}
      </summary>
      <div className="mt-3 space-y-3">
        {loading && <p className="text-sm text-muted-foreground"><Trans>Loading preview...</Trans></p>}
        {error && <p className="text-sm text-destructive" role="alert">{error}</p>}
        {content !== undefined && (filename.endsWith(".md")
          ? (
            <div className="max-h-[32rem] overflow-auto rounded-md border bg-background p-4 text-sm">
              <Markdown remarkPlugins={[remarkGfm]}>{content}</Markdown>
            </div>
          )
          : (
            <pre className="max-h-[32rem] overflow-auto rounded-md border bg-background p-4 text-xs">
              <code>{content}</code>
            </pre>
          ))}
        <a href={getChatFileDownloadUrl(chatId, filename)}>
          <Button type="button" variant="outline" size="sm">
            <Download className="mr-2 h-4 w-4" />
            <Trans>Download</Trans>
          </Button>
        </a>
      </div>
    </details>
  )
}

function AssistantMessageComponent(props: {
  messageIndex: number,
  chatId: string,
  fullChat: Message[],
  loading: boolean,
  onSourceClick: (source: Source, referenceId?: number) => void,
  messageRating?: 1 | -1,
  feedbackPending?: boolean,
  onFeedback?: (rating: 1 | -1) => void,
} | {
  text: string,
  loading: boolean,
  reasoningFrames?: AgentActionFrame[],
  actionFrames?: AgentActionFrame[],
  chatId?: string,
  hideCitations?: boolean,
}) {
  if ("text" in props && !props.text && !props.loading && !props.reasoningFrames?.length && !props.actionFrames?.length) {
    return null
  }

  const renderMessage = () => {
    if ("text" in props) {
      const reasoningList = props.loading && props.reasoningFrames?.length ? (
        <section
          className="rounded-md border bg-muted/30 px-3 py-2"
          aria-label="Assistant reasoning"
          aria-live="polite"
          data-testid="assistant-reasoning-list"
        >
          <div className="mb-2 flex items-center gap-2 text-xs font-medium text-muted-foreground">
            <Brain className="size-3.5" aria-hidden="true" />
            <Trans>Reasoning summary</Trans>
          </div>
          <ol className="flex flex-col gap-2">
            {props.reasoningFrames.map((frame) => (
              <li key={frame.id} className="flex items-start gap-2 text-sm leading-relaxed">
                <span className="mt-1.5 size-1.5 shrink-0 rounded-full bg-muted-foreground/60" aria-hidden="true" />
                <span>{frame.message}</span>
              </li>
            ))}
          </ol>
        </section>
      ) : null
      return (
        <div className="w-full h-full min-h-7 flex flex-col space-y-4 text-foreground">
          {props.loading && (
            <div className="flex items-center gap-2 text-xs font-medium text-muted-foreground" role="status">
              <LoaderCircle className="size-3.5 animate-spin" aria-hidden="true" />
              {props.text
                ? <Trans>Writing your answer</Trans>
                : <Trans>Thinking through your request</Trans>}
            </div>
          )}
          {reasoningList}
          {props.loading && props.actionFrames && props.actionFrames.length > 0 && (
            <AgentActionRow
              frames={props.actionFrames}
              loading={props.loading}
              streamingText={props.text}
              chatId={props.chatId}
            />
          )}
          {props.text.length > 0 && (
          <div className="chat-markdown"><StyledMarkdown hideCitations={props.hideCitations} codeTools isStreaming={props.loading}>{props.text}</StyledMarkdown></div>
          )}
        </div>
      )
    } else {
      const message = props.fullChat[props.messageIndex] as AssistantMessage
      const messageContent = typeof message.content === "string" ? message.content : ""
      const hideCitations = Boolean(
        message.metadata?.hide_citations || message.sources?.some(
          (source) => source.type === "provided" || source.type === "image",
        ),
      )
      // Phase 55.E: typed narrowing via predicates so `endpoint_name`
      // on `DocumentSource.references[].endpoint_name` is reachable
      // without a cast in the JSX below.
      // Phase 28.C: flatten every source's references into a single
      // {reference_id, text} list so StyledMarkdown can resolve inline
      // `[N]` markers in the assistant body to per-chunk hover previews.
      const inlineCitations = (message.sources ?? []).flatMap(source =>
        source.references.map(ref => ({
          reference_id: ref.reference_id,
          text: ref.text ?? null,
          s3_page: 's3_page' in ref ? ref.s3_page : null,
          chunk_number: ref.chunk_number,
          uri: source.type === "web" ? ref.uri : null,
          onClick: source.type === "docs"
            ? () => props.onSourceClick(source, ref.reference_id)
            : undefined,
        }))
      )
      const generatedFiles = getGeneratedFiles(messageContent, props.chatId)
      return (
        <div className="w-full h-full min-h-7 flex flex-col space-y-4 hyphens-manual">
          <StyledMarkdown references={inlineCitations} hideCitations={hideCitations} codeTools isStreaming={props.loading}>
            {messageContent}
          </StyledMarkdown>
          {generatedFiles.map((filename) => (
            <GeneratedFilePreview
              key={filename}
              chatId={props.chatId}
              filename={filename}
            />
          ))}
        </div>
      )
    }
  }
  
  return (
    <>
      <div className="group/message w-full flex">
        <Avatar className="hidden p-1 bg-background shrink-0">
          <AvatarImage src={"/icon.svg"} alt="@assistant"/>
          <AvatarFallback>CA</AvatarFallback>
        </Avatar>
        <div className="max-w-full min-w-0 mr-auto flex flex-col space-y-1">
          <Card
            className={`border-none bg-transparent p-0 text-sm shadow-none ${"text" in props ? "" : ""}`}
            style={{ overflowWrap: "anywhere" }}
          >
            <div className="chat-markdown">{renderMessage()}</div>
          </Card>
          {!("text" in props) && (() => {
            const msg = props.fullChat[props.messageIndex] as AssistantMessage
            const actions = msg.metadata?.actions ?? []
            return (
              <div className="mt-1 flex items-center justify-start gap-2">
                <MessageTimestamp timestamp={msg.timestamp} />
                <div className="flex items-center gap-1 text-muted-foreground opacity-0 transition-opacity group-hover/message:opacity-100 group-focus-within/message:opacity-100 [@media(hover:none)]:opacity-100">
                  {actions.length > 0 && (
                    <PersistentTraceBlock
                      frames={actions}
                      tokensIn={msg.metadata?.input_tokens ?? 0}
                      tokensOut={msg.metadata?.output_tokens ?? 0}
                    />
                  )}
                  {props.messageIndex > 0 &&
                    props.fullChat[props.messageIndex - 1]?.role === "user" && (
                      <>
                        <Button
                          type="button"
                          variant="ghost"
                          size="icon"
                          className={`h-8 w-8 ${props.messageRating === 1 ? "bg-accent text-primary" : ""}`}
                          aria-label={t`Good response`}
                          title={t`Good response`}
                          aria-pressed={props.messageRating === 1}
                          disabled={props.feedbackPending}
                          onClick={() => props.onFeedback?.(1)}
                        >
                          <ThumbsUp className="size-4" aria-hidden />
                        </Button>
                        <Button
                          type="button"
                          variant="ghost"
                          size="icon"
                          className={`h-8 w-8 ${props.messageRating === -1 ? "bg-accent text-primary" : ""}`}
                          aria-label={t`Poor response`}
                          title={t`Poor response`}
                          aria-pressed={props.messageRating === -1}
                          disabled={props.feedbackPending}
                          onClick={() => props.onFeedback?.(-1)}
                        >
                          <ThumbsDown className="size-4" aria-hidden />
                        </Button>
                      </>
                    )}
                  <Button
                    type="button"
                    variant="ghost"
                    size="icon"
                    className="h-8 w-8"
                    aria-label="Copy response"
                    title="Copy response"
                    onClick={() => {
                      copy(typeof msg.content === "string" ? msg.content : "")
                      toast.info(t`Message copied to clipboard`)
                    }}
                  >
                    <Copy className="size-4" aria-hidden />
                  </Button>
                </div>
              </div>
            )
          })()}
        </div>
      </div>
    </>

  )
}

function ChatMessages({messages, chatId, loading, onSourceClick}: {
  messages: Message[],
  chatId: string,
  loading: boolean
  onSourceClick: (source: Source, referenceId?: number) => void,
}) {
  const [messageRatings, setMessageRatings] = useState<Record<number, 1 | -1>>({})
  const [pendingRatings, setPendingRatings] = useState<Record<number, boolean>>({})

  useEffect(() => {
    setMessageRatings({})
    setPendingRatings({})
  }, [chatId])

  const submitRating = async (messageIndex: number, rating: 1 | -1) => {
    setPendingRatings(current => ({ ...current, [messageIndex]: true }))
    try {
      const saved = await saveMessageFeedback(chatId, messageIndex, rating)
      setMessageRatings(current => ({ ...current, [messageIndex]: saved.rating }))
    } catch {
      toast.error(t`Unable to save feedback. Please try again.`)
    } finally {
      setPendingRatings(current => ({ ...current, [messageIndex]: false }))
    }
  }

  return (
    <div className="flex flex-col gap-8">
      {messages?.map((message, index) => {
        if (message.role === "assistant") return <div key={"message " + index}><AssistantMessageComponent chatId={chatId} messageIndex={index} fullChat={messages} loading={loading && index === (messages.length - 1)} onSourceClick={onSourceClick} messageRating={messageRatings[index]} feedbackPending={pendingRatings[index]} onFeedback={(rating) => submitRating(index, rating)}/></div>
        if (message.role === "user") return <div key={"message " + index}><UserMessageComponent message={message} /></div>
        return <></>
      })}
    </div>
  )
}

export default memo(ChatMessages)
export {UserMessageComponent, AssistantMessageComponent}
