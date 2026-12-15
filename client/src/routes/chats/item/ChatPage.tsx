import chatCompletion, { ActiveChatTurnError, cancelActiveChatTurn, cancelChatAnswer, getChatNameFromFirstMessage, getChatTurnStatus, getChatWithMessages, isPlaceholderChatName, saveChatWithMessages, type ChatApprovalChoice, type ChatApprovalRequest } from "@/api/chat";
import { Skeleton } from "@/components/ui/skeleton";
import { ChatWithMessages, DocumentSource, Source } from "@/lib/types/Chat";
import { AgentActionFrame, isAgentActionFrame } from "@/lib/types/AgentAction";
import { Route } from "@/lib/types/Route";
import { Suspense, useCallback, useEffect, useLayoutEffect, useMemo, useRef, useState } from "react";
import { Await, useAsyncError, useLoaderData, useOutletContext, useRevalidator } from "react-router-dom";
import { createStoppedAssistantMessage, Message, MessageRole, UserMessage } from "@/lib/types/Message";
import { ScrollArea } from "@/components/ui/scroll-area";
import Repeat from "@/components/ui/custom/repeat";
import ChatDocuments, { getDocumentSources, hasDocumentSources } from "@/components/sections/ChatDocuments";
import ChatMessages, { AssistantMessageComponent, UserMessageComponent } from "@/components/sections/ChatMessages";
import ChatHeader from "@/components/sections/ChatHeader";
import ChatTextbox from "@/components/sections/ChatTextbox";
import useSocket, { waitForSocketConnection } from "@/lib/hooks/useSocket";
import { t } from "@lingui/core/macro";
import { ChatModelStatus, SelectableChatModel } from "@/lib/types/ChatModelStatus";
import { getChatModelStatus } from "@/api/model";
import { AlertDialog, AlertDialogAction, AlertDialogContent, AlertDialogDescription, AlertDialogFooter, AlertDialogHeader, AlertDialogTitle } from "@/components/ui/alert-dialog"
import useAuth from "@/lib/hooks/useAuth";
import { Trans } from "@lingui/react/macro";
import { notifyTokenUsageUpdated } from "@/api/usage";
import ChatApprovalCard, { type PendingChatApproval } from "@/components/sections/ChatApprovalCard"
import { getGoogleWorkspaceStatus, startGoogleWorkspaceOAuth, type GoogleWorkspaceStatus } from "@/api/googleWorkspace"
import { notifyChatNameUpdated } from "@/lib/events/chat"
import { useChatActivity } from "@/components/providers/ChatActivityProvider"
import { getLocalFileAccess, setLocalFileAccess as persistLocalFileAccess, subscribeToLocalFileAccess } from "@/lib/localFileAccess"

// Keep turn state outside the route component: navigating to Documents unmounts
// ChatPage while the request and socket stream continue in the background.
const activeRequests = { current: new Map<string, AbortController>() }
const activeTurns = { current: new Map<string, { oldMessages: Message[], userMessage: UserMessage }>() }
const activeStreamStates = { current: new Map<string, { text: string, actions: AgentActionFrame[] }>() }
const completedConversations = { current: new Map<string, Message[]>() }
const streamListeners = { current: new Map<string, (data: unknown) => void>() }

function ChatPage() {
  const { user } = useAuth()
  const { openDocuments, setOpenDocuments, setHasCitedDocuments, setSourceCount } = useOutletContext() as {
    openDocuments: boolean
    setOpenDocuments: (value: boolean) => void
    setHasCitedDocuments: (value: boolean) => void
    setSourceCount: (value: number) => void
  }
  const socket = useSocket()
  const { setChatGenerating } = useChatActivity()
  // Revalidate persisted chat state when a recovered turn finishes.
  const revalidator = useRevalidator()

  const [message, setMessage] = useState("")
  const [chatModel, setChatModel] = useState<ChatModelStatus["chat_model"]>()
  const [availableModels, setAvailableModels] = useState<SelectableChatModel[]>([])
  const [selectedModel, setSelectedModel] = useState("")
  const [workspaceFiles, setWorkspaceFiles] = useState<Record<string, string>>({})
  const [uploadedFiles, setUploadedFiles] = useState<File[]>([])
  const [googleWorkspace, setGoogleWorkspace] = useState<GoogleWorkspaceStatus>({ available: false, enabled: false, connected: false, google_email: null })
  const [useGoogleWorkspace, setUseGoogleWorkspace] = useState(false)
  const [webSearchEnabled, setWebSearchEnabled] = useState(true)
  const [documentSearchEnabled, setDocumentSearchEnabled] = useState(true)
  const [localFilesystemEnabled, setLocalFilesystemEnabled] = useState(false)
  const [localFolderPath, setLocalFolderPath] = useState<string | null>(null)
  const [pendingApproval, setPendingApproval] = useState<PendingChatApproval | null>(null)
  const approvalResolver = useRef<((choice: ChatApprovalChoice) => void) | null>(null)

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
  // Keep the route id available to async turn handlers. The component is
  // reused when navigating between chats, so a completion must not update
  // whichever chat happens to be on screen when it arrives.
  const activeRouteChatId = useRef(data.id)
  activeRouteChatId.current = data.id
  const [messages, setMessages] = useState<Message[]>([])
  const [chatName, setChatName] = useState<string | null>(null)
  const [chatId, setChatId] = useState<string>("")
  const [loading, setLoading] = useState<boolean>(false)
  const [stopping, setStopping] = useState<boolean>(false)
  const [activeTurnConflict, setActiveTurnConflict] = useState(false)
  const stoppingRef = useRef(false)

  const removeStreamListener = useCallback((requestChatId: string, clearState = true) => {
    const listener = streamListeners.current.get(requestChatId)
    if (listener) socket.off(`chat-${requestChatId}`, listener)
    streamListeners.current.delete(requestChatId)
    if (clearState) activeStreamStates.current.delete(requestChatId)
  }, [socket])

  useEffect(() => {
    setUseGoogleWorkspace(false)
    setWebSearchEnabled(true)
    setDocumentSearchEnabled(true)
    approvalResolver.current?.("deny")
  }, [chatId])

  useLayoutEffect(() => {
    const access = getLocalFileAccess(data.id)
    setLocalFilesystemEnabled(access.enabled)
    setLocalFolderPath(access.folderPath)
  }, [data.id])

  useEffect(() => subscribeToLocalFileAccess((changedChatId, access) => {
    if (changedChatId !== data.id) return
    setLocalFilesystemEnabled(access.enabled)
    setLocalFolderPath(access.folderPath)
  }), [data.id])

  useEffect(() => {
    bottomRef.current?.scrollIntoView({ behavior: "auto", block: "end", inline: "center" })
  }, [messages, latestUserMessage, latestAssistantMessage, agentActions, loading])

  useEffect(() => {
    const hasSources = hasDocumentSources(messages)
    setHasCitedDocuments(hasSources)
    setSourceCount(getDocumentSources(messages).length)
    if (!hasSources) setOpenDocuments(false)
  }, [messages, setHasCitedDocuments, setOpenDocuments, setSourceCount])

  const [openDocument, setOpenDocument] = useState<DocumentSource>()
  const [initialReferenceId, setInitialReferenceId] = useState<number | undefined>()
  
  useEffect(() => {
    let cancelled = false
    setMessage("")
    setLoading(false)
    setStopping(false)
    setActiveTurnConflict(false)
    setLatestAssistantMessage(undefined)
    setLatestUserMessage(undefined)
    setLatestUserTimestamp(undefined)
    setAgentActions([])

    data.chatWithMessages.then(c => {
      if (cancelled) return
      const pendingTurn = activeTurns.current.get(c.id)
      const completedMessages = completedConversations.current.get(c.id)
      const loadedMessages = completedMessages ?? c.messages
      const messagesWithPendingUser = pendingTurn
        && !loadedMessages.some((existing) => existing.timestamp === pendingTurn.userMessage.timestamp && existing.role === MessageRole.User)
        ? [...loadedMessages, pendingTurn.userMessage]
        : loadedMessages
      setMessages(messagesWithPendingUser)
      setChatName(c.name)
      setChatId(c.id)
      const activeRequest = activeRequests.current.get(c.id)
      setChatGenerating(c.id, Boolean(activeRequest && !activeRequest.signal.aborted))
      if (!activeRequest) completedConversations.current.delete(c.id)
      if (activeRequest && !activeRequest.signal.aborted && !completedMessages) {
        setLoading(true)
        const streamState = activeStreamStates.current.get(c.id)
        setLatestAssistantMessage(streamState?.text ?? "")
        setAgentActions(streamState?.actions ?? [])
      } else if (!activeRequest) {
        // Component and module state are lost on a full page reload. Recover
        // the server-side turn status so the user can still stop that turn.
        void getChatTurnStatus(c.id).then((active) => {
          if (cancelled || !active || activeRequests.current.has(c.id)) return
          setActiveTurnConflict(true)
          setLoading(true)
          setChatGenerating(c.id, true)
          setLatestAssistantMessage(t`This response is still running. Its live stream was disconnected when the page reloaded.`)
        }).catch((error) => {
          console.warn("Unable to restore chat turn status:", error)
        })
      }
    })
    return () => { cancelled = true }
  }, [data.chatWithMessages, setChatGenerating])

  // A turn recovered after reload has no client-side stream to receive its
  // completion envelope. Poll the server status and reload persisted messages
  // once the turn finishes so the Stop control does not remain stale.
  useEffect(() => {
    if (!activeTurnConflict || !chatId || activeRequests.current.has(chatId)) return

    let cancelled = false
    const intervalId = window.setInterval(() => {
      void getChatTurnStatus(chatId).then((active) => {
        if (cancelled || active) return
        setActiveTurnConflict(false)
        setLoading(false)
        setChatGenerating(chatId, false)
        setLatestAssistantMessage(undefined)
        revalidator.revalidate()
      }).catch((error) => {
        console.warn("Unable to refresh chat turn status:", error)
      })
    }, 1500)

    return () => {
      cancelled = true
      window.clearInterval(intervalId)
    }
  }, [activeTurnConflict, chatId, revalidator, setChatGenerating])

  // A different route can unmount ChatPage during generation. On return, the
  // request's original listener still updates the shared stream snapshot; mirror
  // that snapshot into this newly mounted component until the turn completes.
  useEffect(() => {
    if (!chatId || !activeRequests.current.has(chatId)) return

    function syncTurnState() {
      const completedMessages = completedConversations.current.get(chatId)
      if (completedMessages) {
        setMessages(completedMessages)
        setLatestAssistantMessage(undefined)
        setLatestUserMessage(undefined)
        setLatestUserTimestamp(undefined)
        setAgentActions([])

        const activeRequest = activeRequests.current.get(chatId)
        if (activeRequest && !activeRequest.signal.aborted) {
          // The response is ready, but its completed conversation is still
          // being persisted by the original request handler.
          setLoading(true)
        } else {
          completedConversations.current.delete(chatId)
          setLoading(false)
          window.clearInterval(intervalId)
        }
        return
      }

      const activeRequest = activeRequests.current.get(chatId)
      if (activeRequest && !activeRequest.signal.aborted) {
        setLoading(true)
        const streamState = activeStreamStates.current.get(chatId)
        if (streamState) {
          setLatestAssistantMessage((previous) =>
            previous === streamState.text ? previous : streamState.text,
          )
          setAgentActions((previous) =>
            previous.length === streamState.actions.length
              ? previous
              : [...streamState.actions],
          )
        }
        return
      }

      setLoading(false)
      window.clearInterval(intervalId)
    }

    const intervalId = window.setInterval(syncTurnState, 150)
    syncTurnState()
    return () => window.clearInterval(intervalId)
  }, [chatId])

  useEffect(() => {
    data.chatModelStatus.then((status) => {
      setChatModel(status.chat_model)
      const models = status.available_models ?? []
      setAvailableModels(models)
      const savedModel = localStorage.getItem("selected-chat-model")
      const initialModel = models.some((model) => model.id === savedModel)
        ? savedModel!
        : models[0]?.id ?? status.chat_model.model
      setSelectedModel(initialModel)
      if (models.some((model) => model.id === initialModel)) {
        localStorage.setItem("selected-chat-model", initialModel)
      }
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

  const waitForApproval = (approval: ChatApprovalRequest) => new Promise<ChatApprovalChoice>((resolve) => {
    const resolveDecision = (decision: ChatApprovalChoice) => {
      approvalResolver.current = null
      setPendingApproval(null)
      setAgentActions([])
      resolve(decision)
    }
    approvalResolver.current = resolveDecision
    setPendingApproval({
      ...approval,
      resolve: resolveDecision,
    })
  })

  const callChatCompletion = (
    requestChatId: string,
    requestChatName: string | null,
    oldMessages: Message[],
    userMessage: UserMessage,
  ) => {
    stoppingRef.current = false
    setLoading(true)
    setChatGenerating(requestChatId, true)
    let keepSidebarActivity = false
    const controller = new AbortController()
    activeRequests.current.set(requestChatId, controller)
    activeStreamStates.current.set(requestChatId, { text: "", actions: [] })
    const streamListener = (data: unknown) => {
      if (controller.signal.aborted) return
      const streamState = activeStreamStates.current.get(requestChatId)
      if (!streamState) return
      if (isAgentActionFrame(data)) {
        streamState.actions.push(data)
        if (activeRouteChatId.current === requestChatId) {
          setAgentActions((previous) => [...previous, data])
        }
      } else if (typeof data === "string") {
        streamState.text = data
        if (activeRouteChatId.current === requestChatId) setLatestAssistantMessage(data)
      }
    }
    streamListeners.current.set(requestChatId, streamListener)
    socket.on(`chat-${requestChatId}`, streamListener)
    waitForSocketConnection(socket, controller.signal).then(async (socketId) => {
      if (controller.signal.aborted) return undefined
      // Persist the user turn before generation. If the user changes chats
      // while waiting, their submitted message is still present on reload.
      const firstMessageChatName = oldMessages.length === 0
        && (!requestChatName || isPlaceholderChatName(requestChatName))
        ? getChatNameFromFirstMessage(userMessage.content)
        : undefined
      const pendingSave = await saveChatWithMessages(
        requestChatId,
        [...oldMessages, userMessage],
        firstMessageChatName,
      )
      if (!pendingSave.ok) {
        throw new Error(`Failed to save the user message (${pendingSave.status}).`)
      }
      if (firstMessageChatName) {
        notifyChatNameUpdated({ chatId: requestChatId, name: firstMessageChatName })
        if (activeRouteChatId.current === requestChatId) setChatName(firstMessageChatName)
      }
      if (controller.signal.aborted) return undefined
      return chatCompletion(
        requestChatId,
        "chat",
        userMessage,
        true,
        oldMessages.length,
        null,
        firstMessageChatName ?? (isPlaceholderChatName(requestChatName) ? null : requestChatName),
        socketId,
        workspaceFiles,
        uploadedFiles,
        controller.signal,
        null,
        0,
        useGoogleWorkspace,
        waitForApproval,
        webSearchEnabled,
        documentSearchEnabled,
        selectedModel,
        localFilesystemEnabled,
        localFilesystemEnabled && localFolderPath ? [localFolderPath] : [],
      )
    }).then(async (res) => {
      if (!res) return
      if (!controller.signal.aborted) {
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
        completedConversations.current.set(requestChatId, updatedMessages)
        activeTurns.current.delete(requestChatId)
        removeStreamListener(requestChatId)

        const isCurrentChat = activeRouteChatId.current === requestChatId
        const showCompletedTurn = () => {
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
        }
        if (isCurrentChat) showCompletedTurn()

        getChatModelStatus().then((status) => {
          setChatModel(status.chat_model)
          if (status.chat_model.tot_tokens_timeframe >= status.chat_model.tokens_limit || status.total_tokens_timeframe >= user!.tot_token_limit) {
            setTokensBlock(true)
          }
        })

        // Save against the originating chat even if navigation changed while
        // the response was being generated.
        try {
          const response = await saveChatWithMessages(requestChatId, updatedMessages)
          if (!response.ok) throw new Error(`Failed to save the completed conversation (${response.status}).`)
          if (!isCurrentChat && activeRouteChatId.current === requestChatId) showCompletedTurn()
        } catch (error) {
          console.error("Unable to save the completed conversation:", error)
        }
      }
    }).catch((error) => {
      if (controller.signal.aborted || error instanceof DOMException && error.name === "AbortError") {
        return
      }
      if (error instanceof ActiveChatTurnError) {
        keepSidebarActivity = true
        setChatGenerating(requestChatId, true)
        if (activeRouteChatId.current === requestChatId) {
          setActiveTurnConflict(true)
          setLatestAssistantMessage(t`Another response is still active for this chat. Stop it below before retrying.`)
          setMessage(userMessage.content)
          setLatestUserMessage(undefined)
          setLatestUserTimestamp(undefined)
        }
        activeTurns.current.delete(requestChatId)
        return
      }
      if (activeRouteChatId.current === requestChatId) {
        setLatestAssistantMessage(t`Something went wrong, retry or change question.`)
      }
      console.log("Something went wrong: ", error)
    }).finally(() => {
      // onStop owns cleanup after aborting: it still needs the turn snapshot
      // to persist the stopped-message marker after server cancellation.
      if (!controller.signal.aborted && activeRequests.current.get(requestChatId) === controller) {
        activeRequests.current.delete(requestChatId)
        activeTurns.current.delete(requestChatId)
        removeStreamListener(requestChatId)
        if (!keepSidebarActivity) setChatGenerating(requestChatId, false)
        if (activeRouteChatId.current === requestChatId) {
          stoppingRef.current = false
          setLoading(false)
        }
      }
    })
  }

  const onStop = async () => {
    if (activeTurnConflict) {
      if (stopping) return
      setStopping(true)
      try {
        const stopped = await cancelActiveChatTurn(chatId)
        setActiveTurnConflict(!stopped)
        setLoading(!stopped)
        setChatGenerating(chatId, !stopped)
        setLatestAssistantMessage(stopped
          ? t`The active response was stopped. You can retry your message now.`
          : t`Cancellation was requested, but the response is still active. Try stopping it again in a moment.`)
      } catch (error) {
        console.error("Unable to cancel the active response:", error)
        window.alert(t`Unable to stop the active response. Please try again.`)
      } finally {
        setStopping(false)
      }
      return
    }
    const requestChatId = chatId
    const controller = activeRequests.current.get(requestChatId)
    if (!controller || stopping) return
    pendingApproval?.resolve("deny")
    setStopping(true)
    stoppingRef.current = true
    setLatestAssistantMessage(undefined)
    setAgentActions([])
    const cancellation = requestChatId ? cancelChatAnswer(requestChatId) : Promise.resolve()
    controller.abort()
    let serverStopped = false
    try {
      await cancellation
      serverStopped = true
      const turn = activeTurns.current.get(requestChatId)
      if (turn) {
        const updatedMessages: Message[] = [
          ...turn.oldMessages,
          turn.userMessage,
          createStoppedAssistantMessage(),
        ]
        if (activeRouteChatId.current === requestChatId) {
          setMessages(updatedMessages)
          setLatestUserMessage(undefined)
          setLatestUserTimestamp(undefined)
        }
        const response = await saveChatWithMessages(requestChatId, updatedMessages)
        if (!response.ok) {
          throw new Error(`Failed to save stopped conversation (${response.status}).`)
        }
        activeTurns.current.delete(requestChatId)
      }
      if (activeRequests.current.get(requestChatId) === controller) activeRequests.current.delete(requestChatId)
      removeStreamListener(requestChatId)
      stoppingRef.current = false
      if (activeRouteChatId.current === requestChatId) setLoading(false)
      setChatGenerating(requestChatId, false)
    } catch (error) {
      stoppingRef.current = false
      if (activeRouteChatId.current === requestChatId) setLoading(false)
      setChatGenerating(requestChatId, !serverStopped)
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
    if (activeRequests.current.has(chatId)) return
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
      llm_model: selectedModel || chatModel.model,
      provider: "openrouter",
      content: userQuestion,
      timestamp,
      attachments: uploadedFiles.map(({ name }) => ({ filename: name })),
    }
    activeTurns.current.set(chatId, { oldMessages, userMessage })
    callChatCompletion(chatId, chatName, oldMessages, userMessage)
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

  const savingCurrentConversation = completedConversations.current.has(chatId)
    && activeRequests.current.has(chatId)

  return (
    <div className="flex h-full relative">
      <ScrollArea className="min-w-0 flex-1 h-full relative">
        <div className="chat-thread">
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
            
            {latestUserMessage !== undefined && chatModel && <UserMessageComponent message={{role: MessageRole.User, llm_model: selectedModel || chatModel.model, provider: "openrouter", content: latestUserMessage, timestamp: latestUserTimestamp, attachments: activeTurns.current.get(chatId)?.userMessage.attachments}} />}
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
        <ChatTextbox
          disabled={tokensBlock || dateBlock || savingCurrentConversation}
          message={message}
          setMessage={setMessage}
          chatModel={chatModel}
          availableModels={availableModels}
          selectedModel={selectedModel}
          onSelectedModelChange={(model) => {
            setSelectedModel(model)
            localStorage.setItem("selected-chat-model", model)
          }}
          workspaceFiles={workspaceFiles} setWorkspaceFiles={setWorkspaceFiles}
          uploadedFiles={uploadedFiles} setUploadedFiles={setUploadedFiles}
          useGoogleWorkspace={useGoogleWorkspace}
          onUseGoogleWorkspaceChange={setUseGoogleWorkspace}
          googleWorkspaceAvailable={googleWorkspace.available}
          googleWorkspaceEnabled={googleWorkspace.enabled}
          googleWorkspaceConnected={googleWorkspace.connected}
          webSearchEnabled={webSearchEnabled}
          onWebSearchEnabledChange={setWebSearchEnabled}
          documentSearchEnabled={documentSearchEnabled}
          onDocumentSearchEnabledChange={setDocumentSearchEnabled}
          filesystemAccess={Boolean(user?.groups?.includes("filesystem-access-enabled") || user?.groups?.includes("admin"))}
          localFilesystemEnabled={localFilesystemEnabled}
          localFolderPath={localFolderPath}
          onFolderAdded={(path) => {
            const access = { enabled: true, folderPath: path }
            setLocalFilesystemEnabled(true)
            setLocalFolderPath(path)
            persistLocalFileAccess(data.id, access)
          }}
          onLocalFolderRemoved={() => {
            const access = { enabled: false, folderPath: null }
            setLocalFilesystemEnabled(false)
            setLocalFolderPath(null)
            persistLocalFileAccess(data.id, access)
          }}
          onLocalFilesystemEnabledChange={(enabled) => {
            const access = { enabled, folderPath: localFolderPath }
            setLocalFilesystemEnabled(enabled)
            persistLocalFileAccess(data.id, access)
          }}
          onConnectGoogleWorkspace={() => {
            sessionStorage.setItem("google-workspace-enable-turn", "1")
            void startGoogleWorkspaceOAuth(`${window.location.pathname}${window.location.search}`).catch((error) => {
              sessionStorage.removeItem("google-workspace-enable-turn")
              console.error("Google OAuth could not be started:", error)
            })
          }}
          loading={loading && !savingCurrentConversation}
          activeTurnConflict={activeTurnConflict}
          stopping={stopping}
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

    return { id: params.chatId, chatWithMessages, chatModelStatus }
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
