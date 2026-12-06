import chatCompletion, { cancelChatAnswer, getChatWithMessages, isPlaceholderChatName, saveChatWithMessages, type ChatApprovalRequest } from "@/api/chat";
import { Skeleton } from "@/components/ui/skeleton";
import { ChatWithMessages, DocumentSource, Source } from "@/lib/types/Chat";
import { AgentActionFrame, isAgentActionFrame } from "@/lib/types/AgentAction";
import { Route } from "@/lib/types/Route";
import { Suspense, useCallback, useEffect, useMemo, useRef, useState } from "react";
import { Await, defer, useAsyncError, useLoaderData, useOutletContext, useRevalidator } from "react-router-dom";
import { createStoppedAssistantMessage, Message, MessageRole, UserMessage } from "@/lib/types/Message";
import { ScrollArea } from "@/components/ui/scroll-area";
import Repeat from "@/components/ui/custom/repeat";
import ChatDocuments, { hasDocumentSources } from "@/components/sections/ChatDocuments";
import ChatMessages, { AssistantMessageComponent, UserMessageComponent } from "@/components/sections/ChatMessages";
import ChatHeader from "@/components/sections/ChatHeader";
import ChatTextbox from "@/components/sections/ChatTextbox";
import useSocket, { waitForSocketConnection } from "@/lib/hooks/useSocket";
import { t } from "@lingui/core/macro";
import { ChatModelStatus } from "@/lib/types/ChatModelStatus";
import { getChatModelStatus } from "@/api/model";
import { AlertDialog, AlertDialogAction, AlertDialogContent, AlertDialogDescription, AlertDialogFooter, AlertDialogHeader, AlertDialogTitle } from "@/components/ui/alert-dialog"
import useAuth from "@/lib/hooks/useAuth";
import { Trans } from "@lingui/react/macro";
import { notifyTokenUsageUpdated } from "@/api/usage";
import ChatApprovalCard, { type PendingChatApproval } from "@/components/sections/ChatApprovalCard"
import { getGoogleWorkspaceStatus, startGoogleWorkspaceOAuth, type GoogleWorkspaceStatus } from "@/api/googleWorkspace"

function ChatPage() {
  const { user } = useAuth()
  const { openDocuments, setOpenDocuments, setHasCitedDocuments } = useOutletContext() as {
    openDocuments: boolean
    setOpenDocuments: (value: boolean) => void
    setHasCitedDocuments: (value: boolean) => void
  }
  const socket = useSocket()
  // Phase 44 round-4 (EW-44.16) — drive the sidebar refresh
  // after the chat-name BG task lands; same logic as AskPage.
  const revalidator = useRevalidator()

  const [message, setMessage] = useState("")
  const [chatModel, setChatModel] = useState<ChatModelStatus["chat_model"]>()
  const [workspaceFiles, setWorkspaceFiles] = useState<Record<string, string>>({})
  const [uploadedFiles, setUploadedFiles] = useState<File[]>([])
  const [googleWorkspace, setGoogleWorkspace] = useState<GoogleWorkspaceStatus>({ available: false, enabled: false, connected: false, google_email: null })
  const [useGoogleWorkspace, setUseGoogleWorkspace] = useState(false)
  const [pendingApproval, setPendingApproval] = useState<PendingChatApproval | null>(null)
  const approvalResolver = useRef<((approved: boolean) => void) | null>(null)

  const [tokensBlock, setTokensBlock] = useState(false)
  const dateBlock = useMemo(() => {
      const expiry = new Date(user!.expiring_date_trial)
      const current = new Date()
  
      return expiry <= current
    }, [user])
  
  const [latestAssistantMessage, setLatestAssistantMessage] = useState<string | undefined>()
  const [latestUserMessage, setLatestUserMessage] = useState<string | undefined>()
  const [latestUserTimestamp, setLatestUserTimestamp] = useState<string | undefined>()
  const [hideStreamingCitations, setHideStreamingCitations] = useState(false)
  // Phase 44 — per-turn agent-action chip frames (UC-23). Append-only;
  // the AgentActionRow collapses correlated start/complete pairs by id.
  // Cleared at the top of `onSend` so a new
  // turn starts with an empty row.
  const [agentActions, setAgentActions] = useState<AgentActionFrame[]>([])
  const bottomRef = useRef<HTMLDivElement | null>(null)

  const data = useLoaderData() as unknown as {id: string, chatWithMessages: Promise<ChatWithMessages>, chatModelStatus: Promise<ChatModelStatus>}
  const pageChanged = useRef(false)
  const [messages, setMessages] = useState<Message[]>([])
  const [chatName, setChatName] = useState<string | null>(null)
  const [chatId, setChatId] = useState<string>("")
  const [loading, setLoading] = useState<boolean>(false)
  const [stopping, setStopping] = useState<boolean>(false)
  const activeRequest = useRef<AbortController | null>(null)
  const activeTurn = useRef<{ oldMessages: Message[], userMessage: UserMessage } | null>(null)
  const stoppingRef = useRef(false)
  const streamFrame = useRef<number | null>(null)
  const pendingStreamText = useRef<string | undefined>()
  const pendingActionFrames = useRef<AgentActionFrame[]>([])

  const clearPendingStreamUpdates = useCallback(() => {
    if (streamFrame.current !== null) {
      window.cancelAnimationFrame(streamFrame.current)
      streamFrame.current = null
    }
    pendingStreamText.current = undefined
    pendingActionFrames.current = []
  }, [])

  useEffect(() => {
    setUseGoogleWorkspace(false)
    approvalResolver.current?.(false)
  }, [chatId])

  useEffect(() => {
    bottomRef.current?.scrollIntoView({ behavior: "auto", block: "end", inline: "center" })
  }, [messages, latestUserMessage, latestAssistantMessage, agentActions, loading])

  useEffect(() => {
    const hasSources = hasDocumentSources(messages)
    setHasCitedDocuments(hasSources)
    if (!hasSources) setOpenDocuments(false)
  }, [messages, setHasCitedDocuments, setOpenDocuments])

  const [openDocument, setOpenDocument] = useState<DocumentSource>()
  const [initialReferenceId, setInitialReferenceId] = useState<number | undefined>()
  
  useEffect(() => {
    pageChanged.current = true
    setMessage("")
    setLoading(false)
    setLatestAssistantMessage(undefined)
    setLatestUserMessage(undefined)
    setLatestUserTimestamp(undefined)

    data.chatWithMessages.then(c => {
      setMessages(c.messages)
      setChatName(c.name)
      setChatId(c.id)
    })
  }, [data.chatWithMessages])

  useEffect(() => {
    data.chatModelStatus.then((status) => {
      setChatModel(status.chat_model)
      if (status.chat_model.tot_tokens_timeframe >= status.chat_model.tokens_limit || status.total_tokens_timeframe >= user!.tot_token_limit) {
        setTokensBlock(true)
      }
    })

  }, [user, data.chatModelStatus])

  useEffect(() => {
    let cancelled = false
    getGoogleWorkspaceStatus()
      .then((status) => {
        if (cancelled) return
        setGoogleWorkspace(status)
      })
      .catch((error) => console.warn("Google Workspace status is unavailable:", error))
    return () => { cancelled = true }
  }, [])

  useEffect(() => {
    if (googleWorkspace.connected && sessionStorage.getItem("google-workspace-enable-turn") === "1") {
      sessionStorage.removeItem("google-workspace-enable-turn")
      setUseGoogleWorkspace(true)
    }
  }, [chatId, googleWorkspace.connected])

  const waitForApproval = (approval: ChatApprovalRequest) => new Promise<boolean>((resolve) => {
    const resolveDecision = (decision: boolean) => {
      approvalResolver.current = null
      setPendingApproval(null)
      resolve(decision)
    }
    approvalResolver.current = resolveDecision
    setPendingApproval({
      ...approval,
      resolve: resolveDecision,
    })
  })

  useEffect(() => {
    if (chatId !== "") {
      // Phase 44 — the `chat-{id}` channel carries three frame shapes:
      //   1. string chunks (legacy text-delta path).
      //   2. dict envelopes with `type: "agent-action"` (UC-23 chips).
      //   3. the final `ChatResponse` envelope (closing event).
      // We dispatch on shape: action frames feed `agentActions`,
      // strings feed the streaming text bubble, and the closing
      // envelope is handled by `callChatCompletion`'s `.then(...)`.
      socket.on(`chat-${chatId}`, (data) => {
        if (stoppingRef.current) return
        if (isAgentActionFrame(data)) {
          pendingActionFrames.current.push(data)
        } else if (typeof data === "string") {
          pendingStreamText.current = data
        } else {
          return
        }

        // Socket events can arrive much faster than React can render long
        // markdown messages. Coalesce them to one update per animation frame.
        if (streamFrame.current === null) {
          streamFrame.current = window.requestAnimationFrame(() => {
            streamFrame.current = null
            const text = pendingStreamText.current
            const frames = pendingActionFrames.current
            pendingStreamText.current = undefined
            pendingActionFrames.current = []
            if (text !== undefined) setLatestAssistantMessage(text)
            if (frames.length > 0) setAgentActions((previous) => [...previous, ...frames])
          })
        }
      })

      return () => {
        socket.off(`chat-${chatId}`)
        clearPendingStreamUpdates()
      }
    }

  }, [socket, chatId, clearPendingStreamUpdates])

  const callChatCompletion = (
    oldMessages: Message[],
    userMessage: UserMessage,
  ) => {
    pageChanged.current = false
    stoppingRef.current = false
    setLoading(true)
    const controller = new AbortController()
    activeRequest.current = controller
    waitForSocketConnection(socket, controller.signal).then((socketId) => {
      if (controller.signal.aborted) return undefined
      return chatCompletion(
        chatId,
        "chat",
        userMessage,
        true,
        oldMessages.length,
        null,
        chatName,
        socketId,
        workspaceFiles,
        uploadedFiles,
        controller.signal,
        null,
        0,
        useGoogleWorkspace,
        waitForApproval,
      )
    }).then((res) => {
      if (!res) return
      if (!controller.signal.aborted && !pageChanged.current && !stoppingRef.current) {
        clearPendingStreamUpdates()
        notifyTokenUsageUpdated()
        const responseAnswer = typeof res.answer === "string" ? res.answer : ""
        if (!responseAnswer.trim()) {
          console.warn("Chat API returned a missing or empty answer; showing fallback.")
        }
        const answer = responseAnswer.trim()
          ? responseAnswer
          : "I couldn't generate a complete answer this time. Please try again."
        const persistedUserMessage: UserMessage = {
          ...userMessage,
          attachments: res.attachments ?? userMessage.attachments,
        }
        const updatedMessages: Message[] = [
          ...oldMessages,
          persistedUserMessage,
          {
            role: MessageRole.Assistant,
            content: answer,
            timestamp: new Date().toISOString(),
            sources: res.sources,
            metadata: {
              ...res.metadata,
              hide_citations: uploadedFiles.length > 0,
            }
          }
        ]

        setMessages(updatedMessages)
        setLatestAssistantMessage(undefined)
        setLatestUserMessage(undefined)
        setLatestUserTimestamp(undefined)
        // Phase 44 round-3 (EW-44.6) — clear the in-flight chip-row
        // when the closing envelope lands. The chip-row's job is to
        // narrate the agent's work DURING the stream; once the
        // persisted assistant message is on screen with its sources
        // the row becomes stale and the user reads
        // it as "still in flight". `metadata.actions` on the
        // persisted message is the durable forensic-replay surface.
        setAgentActions([])
        // Phase 44 round-4 (EW-44.16) — refresh the sidebar's
        // "Recent chats" list 3 s after the closing envelope so a
        // freshly-created chat's backend-assigned name (from the
        // chat-name BG task) replaces the placeholder "New chat".
        setTimeout(() => revalidator.revalidate(), 3000)

        getChatModelStatus().then((status) => {
          setChatModel(status.chat_model)
          if (status.chat_model.tot_tokens_timeframe >= status.chat_model.tokens_limit || status.total_tokens_timeframe >= user!.tot_token_limit) {
            setTokensBlock(true)
          }
        })

        const generatedChatName = (!chatName || isPlaceholderChatName(chatName)) ? res.metadata?.chat_name : undefined
        saveChatWithMessages(chatId, updatedMessages, generatedChatName)
        if (generatedChatName) setChatName(generatedChatName)
      }
    }).catch((error) => {
      if (controller.signal.aborted || error instanceof DOMException && error.name === "AbortError") {
        return
      }
      setLatestAssistantMessage(t`Something went wrong, retry or change question.`)
      console.log("Something went wrong: ", error)
    }).finally(() => {
      if (!stoppingRef.current) {
        if (activeRequest.current === controller) activeRequest.current = null
        setLoading(false)
      }
    })
  }

  const onStop = async () => {
    const controller = activeRequest.current
    if (!controller || stopping) return
    clearPendingStreamUpdates()
    pendingApproval?.resolve(false)
    setStopping(true)
    stoppingRef.current = true
    setLatestAssistantMessage(undefined)
    setAgentActions([])
    const cancellation = chatId ? cancelChatAnswer(chatId) : Promise.resolve()
    controller.abort()
    let serverStopped = false
    try {
      await cancellation
      serverStopped = true
      const turn = activeTurn.current
      if (turn) {
        const updatedMessages: Message[] = [
          ...turn.oldMessages,
          turn.userMessage,
          createStoppedAssistantMessage(),
        ]
        setMessages(updatedMessages)
        setLatestUserMessage(undefined)
        setLatestUserTimestamp(undefined)
        const response = await saveChatWithMessages(chatId, updatedMessages)
        if (!response.ok) {
          throw new Error(`Failed to save stopped conversation (${response.status}).`)
        }
        activeTurn.current = null
      }
      if (activeRequest.current === controller) activeRequest.current = null
      stoppingRef.current = false
      setLoading(false)
    } catch (error) {
      setLoading(false)
      console.error("Unable to stop the response:", error)
      window.alert(serverStopped
        ? t`The response was stopped, but the conversation could not be saved.`
        : t`Unable to stop the response on the server. It may continue running.`)
    } finally {
      setStopping(false)
    }
  }

  const onSend = async () => {
    if (!chatModel) return
    clearPendingStreamUpdates()
    const userQuestion = message
    setHideStreamingCitations(uploadedFiles.length > 0)
    setLatestUserMessage(userQuestion)
    const timestamp = new Date().toISOString()
    setLatestUserTimestamp(timestamp)
    setLatestAssistantMessage("")
    setAgentActions([])
    setMessage("")

    const oldMessages = messages
    const userMessage: UserMessage = {
      role: MessageRole.User,
      llm_model: chatModel.model,
      provider: chatModel.provider,
      content: userQuestion,
      timestamp,
      attachments: uploadedFiles.map(({ name }) => ({ filename: name })),
    }
    activeTurn.current = { oldMessages, userMessage }
    callChatCompletion(oldMessages, userMessage)
    setUploadedFiles([])
    setWorkspaceFiles({})
  }

  const onSourceClick = useCallback((source: Source, referenceId?: number) => {
    if (source.type === "docs") {
      setOpenDocuments(true)
      setOpenDocument(source)
      setInitialReferenceId(referenceId)
    }
  }, [setOpenDocuments])

  return (
    <div className="flex h-full relative">
      <ScrollArea className="w-full h-full relative">
        <div className="flex justify-center pt-4">
          <div className="flex flex-col space-y-4 w-full max-w-[58rem] mx-4">
            <ChatHeader />
            <Suspense
              fallback={(
                <Repeat times={2}>
                  <div className="flex space-x-2">
                    <Skeleton className="rounded-lg ml-auto w-48" />
                    <Skeleton className="w-12 h-12 rounded-full" />
                  </div>
                  <div className="flex space-x-2">
                    <Skeleton className="w-12 h-12 rounded-full" />
                    <Skeleton className="rounded-lg ml-auto w-96" />
                  </div>
                </Repeat>
              )}
            >
              <Await resolve={data.chatWithMessages}>
                {() => <ChatMessages messages={messages} chatId={chatId} loading={loading && latestAssistantMessage === undefined} onSourceClick={onSourceClick}/>}
              </Await>
            </Suspense>
            
            {latestUserMessage !== undefined && chatModel && <UserMessageComponent message={{role: MessageRole.User, llm_model: chatModel.model, provider: chatModel.provider, content: latestUserMessage, timestamp: latestUserTimestamp, attachments: activeTurn.current?.userMessage.attachments}} />}
            {(loading || latestAssistantMessage !== undefined) && !stopping && (
              <AssistantMessageComponent
                text={latestAssistantMessage ?? ""}
                loading={loading && !stopping}
                reasoningFrames={agentActions.filter((frame) => frame.tool_name === "reasoning")}
                actionFrames={agentActions}
                chatId={chatId}
                hideCitations={hideStreamingCitations}
              />
            )}
            {pendingApproval && <ChatApprovalCard approval={pendingApproval} />}
            <div className="pt-[18.5rem]" ref={bottomRef} />
          </div>
        </div>
        <ChatTextbox
          disabled={tokensBlock || dateBlock}
          centered={messages.length === 0 && latestUserMessage === undefined && !loading}
          message={message}
          setMessage={setMessage}
          chatModel={chatModel}
          workspaceFiles={workspaceFiles} setWorkspaceFiles={setWorkspaceFiles}
          uploadedFiles={uploadedFiles} setUploadedFiles={setUploadedFiles}
          useGoogleWorkspace={useGoogleWorkspace}
          onUseGoogleWorkspaceChange={setUseGoogleWorkspace}
          googleWorkspaceAvailable={googleWorkspace.available}
          googleWorkspaceEnabled={googleWorkspace.enabled}
          googleWorkspaceConnected={googleWorkspace.connected}
          onConnectGoogleWorkspace={() => {
            sessionStorage.setItem("google-workspace-enable-turn", "1")
            void startGoogleWorkspaceOAuth(`${window.location.pathname}${window.location.search}`).catch((error) => {
              sessionStorage.removeItem("google-workspace-enable-turn")
              console.error("Google OAuth could not be started:", error)
            })
          }}
          loading={loading}
          onSend={onSend}
          onStop={onStop}
        />
      </ScrollArea>
      {openDocuments && <ChatDocuments messages={messages} openDocument={openDocument} setOpenDocument={setOpenDocument} initialReferenceId={initialReferenceId}/>}
      {tokensBlock && (
        <AlertDialog defaultOpen>
          <AlertDialogContent>
            <AlertDialogHeader>
              <AlertDialogTitle>
                <Trans>You have run out of tokens!</Trans>
              </AlertDialogTitle>
              <AlertDialogDescription>
                <Trans>
                  <div>Please wait for the reset period or ask an administrator to increase your tokens allocation, until then you won't be able to sent more messages.</div>
                  <div className="mt-2">You can find more informations about tokens consumption in the "Tokens Consumption" section of your settings.</div>
                </Trans>
              </AlertDialogDescription>
            </AlertDialogHeader>
            <AlertDialogFooter>
              <AlertDialogAction>
                <Trans>Continue</Trans>
              </AlertDialogAction>
            </AlertDialogFooter>
          </AlertDialogContent>
        </AlertDialog>
      )}
      {dateBlock && (
        <AlertDialog defaultOpen>
          <AlertDialogContent>
            <AlertDialogHeader>
              <AlertDialogTitle>
                <Trans>You have run out of time!</Trans>
              </AlertDialogTitle>
              <AlertDialogDescription>
                <Trans>
                  <div>Please ask an administration to update your expiration date, until then you won't be able to sent more messages.</div>
                  <div className="mt-2">You can find more information about your account expiration date in the "User Data" section of your settings.</div>
                </Trans>
              </AlertDialogDescription>
            </AlertDialogHeader>
            <AlertDialogFooter>
              <AlertDialogAction>
                <Trans>Continue</Trans>
              </AlertDialogAction>
            </AlertDialogFooter>
          </AlertDialogContent>
        </AlertDialog>
      )}
    </div>
  )
}

function ChatNameError() {
  const error = useAsyncError() as Error
  return (
    <span className="text-destructive">
      {error.message}
    </span>
  )
}

const ChatRoute: Route = {
  path: ":chatId",
  element: <ChatPage />,
  loader: async ({ params }) => {
    if (!params.chatId) {
      throw Error("Chat id required")
    }

    const chatId = params.chatId
    const chatWithMessages = getChatWithMessages(chatId)
    const chatModelStatus = getChatModelStatus()

    return defer({ id: params.chatId, chatWithMessages, chatModelStatus })
  },
  handle: {
    getPageName: (data) => {
      const chatReq = (data as { id: string, chatWithMessages: Promise<ChatWithMessages> }).chatWithMessages
      return (
        <Suspense
          fallback={(<Skeleton className="rounded-md h-4 w-12" />)}
        >
          <Await resolve={chatReq} errorElement={<ChatNameError />}>
            {(chat: ChatWithMessages) => chat.name}
          </Await>
        </Suspense>
      )
    }
  }
}

export default ChatRoute
