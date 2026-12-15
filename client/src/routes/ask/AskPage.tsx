import chatCompletion, { ActiveChatTurnError, cancelActiveChatTurn, cancelChatAnswer, getChatNameFromFirstMessage, isPlaceholderChatName, newChat, saveChatWithMessages, type ChatApprovalChoice, type ChatApprovalRequest } from "@/api/chat"
import ChatDocuments, { getDocumentSources, hasDocumentSources } from "@/components/sections/ChatDocuments"
import ChatHeader from "@/components/sections/ChatHeader"
import ChatMessages, { AssistantMessageComponent, UserMessageComponent } from "@/components/sections/ChatMessages"
import ChatTextbox from "@/components/sections/ChatTextbox"
import { AgentActionFrame, isAgentActionFrame } from "@/lib/types/AgentAction"
import Navigation from "@/components/ui/custom/navigation"
import { ScrollArea } from "@/components/ui/scroll-area"
import { Toggle } from "@/components/ui/toggle"
import useSocket, { waitForSocketConnection } from "@/lib/hooks/useSocket"
import { createStoppedAssistantMessage, Message, MessageRole, UserMessage } from "@/lib/types/Message"
import { Route } from "@/lib/types/Route"
import { Book, BotMessageSquare } from "lucide-react"
import { useCallback, useEffect, useMemo, useRef, useState } from "react"
import { useLoaderData, useLocation, useNavigate } from "react-router-dom"
import { Chat, DocumentSource, Source } from "@/lib/types/Chat"
import { Trans } from "@lingui/react/macro"
import { t } from "@lingui/core/macro"
import { getChatModelStatus } from "@/api/model"
import { ChatModelStatus, SelectableChatModel } from "@/lib/types/ChatModelStatus"
import { AlertDialog, AlertDialogAction, AlertDialogContent, AlertDialogDescription, AlertDialogFooter, AlertDialogHeader, AlertDialogTitle } from "@/components/ui/alert-dialog"
import useAuth from "@/lib/hooks/useAuth"
import { notifyTokenUsageUpdated } from "@/api/usage"
import ChatApprovalCard, { type PendingChatApproval } from "@/components/sections/ChatApprovalCard"
import { getGoogleWorkspaceStatus, startGoogleWorkspaceOAuth, type GoogleWorkspaceStatus } from "@/api/googleWorkspace"
import { notifyChatNameUpdated } from "@/lib/events/chat"
import { getLocalFileAccess, setLocalFileAccess as persistLocalFileAccess, subscribeToLocalFileAccess } from "@/lib/localFileAccess"

function AskPage() {
  const { user } = useAuth()
  const data = useLoaderData() as unknown as { chatModelStatus: Promise<ChatModelStatus> }
  const navigate = useNavigate()
  const location = useLocation()

  const [openDocuments, setOpenDocuments] = useState(false)
  const socket = useSocket()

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
  // Phase 44 / UC-23 — in-flight agent-action chip frames. Same pattern
  // as `ChatPage.tsx`: the chat-{id} listener dispatches by payload
  // shape; this list is cleared at the top of every turn.
  const [agentActions, setAgentActions] = useState<AgentActionFrame[]>([])
  const bottomRef = useRef<HTMLDivElement | null>(null)

  const [messages, setMessages] = useState<Message[]>([])
  const [chat, setChat] = useState<Chat | undefined>(undefined)
  const [draftChatName, setDraftChatName] = useState<string | null>(null)
  const [loading, setLoading] = useState<boolean>(false)
  const [stopping, setStopping] = useState<boolean>(false)
  const [activeTurnConflictChatId, setActiveTurnConflictChatId] = useState<string | null>(null)
  const activeRequest = useRef<AbortController | null>(null)
  const activeTurn = useRef<{ oldMessages: Message[], userMessage: UserMessage } | null>(null)
  const stoppingRef = useRef(false)
  const streamFrame = useRef<number | null>(null)
  const pendingStreamText = useRef<string | undefined>()
  const pendingActionFrames = useRef<AgentActionFrame[]>([])

  useEffect(() => {
    if (!chat?.id) return
    const access = getLocalFileAccess(chat.id)
    setLocalFilesystemEnabled(access.enabled)
    setLocalFolderPath(access.folderPath)
    return subscribeToLocalFileAccess((changedChatId, updated) => {
      if (changedChatId !== chat.id) return
      setLocalFilesystemEnabled(updated.enabled)
      setLocalFolderPath(updated.folderPath)
    })
  }, [chat?.id])

  useEffect(() => {
    const state = location.state as { draftChatName?: unknown } | null
    if (typeof state?.draftChatName !== "string") return

    setDraftChatName(state.draftChatName)
    navigate(location.pathname, { replace: true, state: null })
  }, [location.key, location.pathname, location.state, navigate])

  const clearPendingStreamUpdates = useCallback(() => {
    if (streamFrame.current !== null) {
      window.cancelAnimationFrame(streamFrame.current)
      streamFrame.current = null
    }
    pendingStreamText.current = undefined
    pendingActionFrames.current = []
  }, [])

  useEffect(() => {
    bottomRef.current?.scrollIntoView({ behavior: "auto", block: "end", inline: "center" })
  }, [messages, latestUserMessage, latestAssistantMessage, agentActions, loading])

  const [openDocument, setOpenDocument] = useState<DocumentSource>()
  const [initialReferenceId, setInitialReferenceId] = useState<number | undefined>()

  useEffect(() => {
    if (!hasDocumentSources(messages)) setOpenDocuments(false)
  }, [messages])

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
        if (status.connected && sessionStorage.getItem("google-workspace-enable-turn") === "1") {
          sessionStorage.removeItem("google-workspace-enable-turn")
          setUseGoogleWorkspace(true)
        }
      })
      .catch((error) => console.warn("Google Workspace status is unavailable:", error))
    return () => { cancelled = true }
  }, [])

  const waitForApproval = (approval: ChatApprovalRequest) => new Promise<ChatApprovalChoice>((resolve) => {
    setPendingApproval({
      ...approval,
      resolve: (decision) => {
        setPendingApproval(null)
        clearPendingStreamUpdates()
        setAgentActions([])
        resolve(decision)
      },
    })
  })

  useEffect(() => {
    if (chat?.id) {
      // Phase 44 — dispatch by payload shape. Action frames feed the
      // chip row; strings feed the streaming text bubble; the closing
      // envelope is handled by `callChatCompletion`'s `.then(...)`.
      socket.on(`chat-${chat.id}`, (data) => {
        if (stoppingRef.current) return
        if (isAgentActionFrame(data)) {
          pendingActionFrames.current.push(data)
        } else if (typeof data === "string") {
          pendingStreamText.current = data
        } else {
          return
        }

        // Coalesce high-frequency socket events so long markdown responses
        // do not trigger a full render for every individual chunk.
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
        socket.off(`chat-${chat.id}`)
        clearPendingStreamUpdates()
      }
    }

  }, [socket, chat, clearPendingStreamUpdates])

  const callChatCompletion = async (
    oldMessages: Message[],
    userMessage: UserMessage,
  ) => {
    let tmpChat = chat
    stoppingRef.current = false
    setLoading(true)
    const controller = new AbortController()
    activeRequest.current = controller

    try {
      if (tmpChat === undefined) {
        const req = await newChat(draftChatName)
        if (req.ok) {
          tmpChat = await req.json() as Chat
          setChat(tmpChat)
          if (localFilesystemEnabled || localFolderPath) {
            persistLocalFileAccess(tmpChat.id, {
              enabled: localFilesystemEnabled,
              folderPath: localFolderPath,
            })
          }
          setDraftChatName(null)
        }
      }
      if (controller.signal.aborted) {
        if (stoppingRef.current && tmpChat) {
          try {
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
              const response = await saveChatWithMessages(tmpChat.id, updatedMessages)
              if (!response.ok) {
                throw new Error(`Failed to save stopped conversation (${response.status}).`)
              }
              activeTurn.current = null
            }
          } catch (error) {
            console.error("Unable to save the stopped response:", error)
            window.alert(t`The response was stopped, but the conversation could not be saved.`)
          } finally {
            if (activeRequest.current === controller) activeRequest.current = null
            stoppingRef.current = false
            setStopping(false)
            setLoading(false)
          }
        } else {
          if (stoppingRef.current) {
            stoppingRef.current = false
            setStopping(false)
            window.alert(t`The response could not be saved because the chat could not be created.`)
          }
          if (activeRequest.current === controller) activeRequest.current = null
          setLoading(false)
        }
        return
      }

      if (tmpChat && !controller.signal.aborted) {
        let chatForRequest = tmpChat
        const firstMessageChatName = oldMessages.length === 0
          && (!chatForRequest.name || isPlaceholderChatName(chatForRequest.name))
          ? getChatNameFromFirstMessage(userMessage.content)
          : undefined
        if (firstMessageChatName) {
          const saveUserMessage = await saveChatWithMessages(
            chatForRequest.id,
            [...oldMessages, userMessage],
            firstMessageChatName,
          )
          if (!saveUserMessage.ok) {
            throw new Error(`Failed to save the first user message (${saveUserMessage.status}).`)
          }
          chatForRequest = { ...chatForRequest, name: firstMessageChatName }
          setChat(chatForRequest)
          notifyChatNameUpdated({ chatId: chatForRequest.id, name: firstMessageChatName })
        }
        const socketId = await waitForSocketConnection(socket, controller.signal)
        if (controller.signal.aborted) {
          if (activeRequest.current === controller) activeRequest.current = null
          setLoading(false)
          return
        }
        chatCompletion(
          chatForRequest.id,
          "chat",
          userMessage,
          true,
          oldMessages.length,
          null,
          chatForRequest.name,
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
        ).then(async (res) => {
          if (controller.signal.aborted || stoppingRef.current) return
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
          setAgentActions([])
          getChatModelStatus().then((status) => {
            setChatModel(status.chat_model)
            if (status.chat_model.tot_tokens_timeframe >= status.chat_model.tokens_limit || status.total_tokens_timeframe >= user!.tot_token_limit) {
              setTokensBlock(true)
            }
          })

          const saveResponse = await saveChatWithMessages(chatForRequest.id, updatedMessages)
          if (oldMessages.length === 0 && saveResponse.ok) {
            navigate(`/chats/${chatForRequest.id}`)
          }
        }).catch((error) => {
          if (controller.signal.aborted || error instanceof DOMException && error.name === "AbortError") {
            return
          }
          if (error instanceof ActiveChatTurnError) {
            setActiveTurnConflictChatId(chatForRequest.id)
            setLatestAssistantMessage(t`Another response is still active for this chat. Stop it below before retrying.`)
            setMessage(userMessage.content)
            setLatestUserMessage(undefined)
            setLatestUserTimestamp(undefined)
            activeTurn.current = null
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
      } else {
        if (activeRequest.current === controller) activeRequest.current = null
        setLoading(false)
      }
    } catch (error) {
      if (!controller.signal.aborted) {
        setLatestAssistantMessage(t`Something went wrong, retry or change question.`)
        console.error("Something went wrong:", error)
      } else if (stoppingRef.current && !tmpChat) {
        stoppingRef.current = false
        setStopping(false)
        window.alert(t`The response could not be saved because the chat could not be created.`)
      }
      if (activeRequest.current === controller) activeRequest.current = null
      setLoading(false)
    }
  }

  const onStop = async () => {
    if (activeTurnConflictChatId) {
      if (stopping) return
      setStopping(true)
      try {
        const stopped = await cancelActiveChatTurn(activeTurnConflictChatId)
        setActiveTurnConflictChatId(stopped ? null : activeTurnConflictChatId)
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
    const controller = activeRequest.current
    if (!controller || stopping) return
    clearPendingStreamUpdates()
    pendingApproval?.resolve("deny")
    setStopping(true)
    stoppingRef.current = true
    setLatestAssistantMessage(undefined)
    setAgentActions([])
    const cancellation = chat?.id ? cancelChatAnswer(chat.id) : Promise.resolve()
    controller.abort()
    if (!chat?.id) return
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
        const response = await saveChatWithMessages(chat.id, updatedMessages)
        if (!response.ok) {
          throw new Error(`Failed to save stopped conversation (${response.status}).`)
        }
        if (turn.oldMessages.length === 0) {
          navigate(`/chats/${chat.id}`)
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
      llm_model: selectedModel || chatModel.model,
      provider: "openrouter",
      content: userQuestion,
      timestamp,
      attachments: uploadedFiles.map(({ name }) => ({ filename: name })),
    }
    activeTurn.current = { oldMessages, userMessage }
    setUploadedFiles([])
    setWorkspaceFiles({})
    await callChatCompletion(oldMessages, userMessage)
  }

  const onSourceClick = useCallback((source: Source, referenceId?: number) => {
    if (source.type === "docs") {
      setOpenDocuments(true)
      setOpenDocument(source)
      setInitialReferenceId(referenceId)
    }
  }, [])

  return (
      <div className="w-full flex flex-col h-screen bg-white dark:bg-zinc-900">
      <Navigation>
        {hasDocumentSources(messages) && (
          <Toggle className="h-8 rounded-lg border-border/70 px-2.5 text-xs data-[state=on]:border-primary/30 data-[state=on]:bg-primary/10" onClick={() => setOpenDocuments(!openDocuments)} variant="outline" pressed={openDocuments}>
            <Book className="mr-2 h-3.5 w-3.5" /> <span><Trans>Documents</Trans></span>
            <span className="ml-1 rounded bg-muted px-1.5 py-0.5 font-mono text-[10px] text-muted-foreground">{getDocumentSources(messages).length}</span>
          </Toggle>
        )}
      </Navigation>
      <main className="h-full overflow-hidden bg-white dark:bg-zinc-900">
        <div className="flex h-full relative">
          <ScrollArea className="min-w-0 flex-1 h-full relative">
            <div className="chat-thread">
                <ChatHeader/>
                {chat && <ChatMessages messages={messages} chatId={chat.id} loading={loading && latestAssistantMessage === undefined} onSourceClick={onSourceClick}/>}
                {latestUserMessage !== undefined && chatModel && <UserMessageComponent message={{role: MessageRole.User, llm_model: selectedModel || chatModel.model, provider: "openrouter", content: latestUserMessage, timestamp: latestUserTimestamp, attachments: activeTurn.current?.userMessage.attachments}} />}
                {(loading || latestAssistantMessage !== undefined) && !stopping && (
                  <AssistantMessageComponent
                    text={latestAssistantMessage ?? ""}
                    loading={loading && !stopping}
                    reasoningFrames={agentActions.filter((frame) => frame.tool_name === "reasoning")}
                    actionFrames={agentActions}
                    chatId={chat?.id}
                    hideCitations={hideStreamingCitations}
                  />
                )}
                {pendingApproval && <ChatApprovalCard approval={pendingApproval} />}
                <div className="pt-[18.5rem]" ref={bottomRef} />
            </div>
            <ChatTextbox
              disabled={tokensBlock || dateBlock}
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
                setLocalFilesystemEnabled(true)
                setLocalFolderPath(path)
                if (chat?.id) {
                  persistLocalFileAccess(chat.id, { enabled: true, folderPath: path })
                }
              }}
              onLocalFolderRemoved={() => {
                setLocalFilesystemEnabled(false)
                setLocalFolderPath(null)
                if (chat?.id) {
                  persistLocalFileAccess(chat.id, { enabled: false, folderPath: null })
                }
              }}
              onLocalFilesystemEnabledChange={(enabled) => {
                setLocalFilesystemEnabled(enabled)
                if (chat?.id) {
                  persistLocalFileAccess(chat.id, { enabled, folderPath: localFolderPath })
                }
              }}
              onConnectGoogleWorkspace={() => {
                sessionStorage.setItem("google-workspace-enable-turn", "1")
                void startGoogleWorkspaceOAuth(`${window.location.pathname}${window.location.search}`).catch((error) => {
                  sessionStorage.removeItem("google-workspace-enable-turn")
                  console.error("Google OAuth could not be started:", error)
                })
              }}
              loading={loading}
              activeTurnConflict={activeTurnConflictChatId !== null}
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
                      <div>Please wait for the reset period or ask to the administration to increase your token allocation, until then you won't be able to sent more messages.</div>
                      <div className="mt-2">You can find more informations about tokens consumtion in the "Tokens Consumption" section of your settings.</div>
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
                      <div>Please ask to the administration to update your expiration date, until then you won't be able to sent more messages.</div>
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
      </main>
    </div>
  )
}

const AskRoute: Route = {
  path: "ask",
  element: <AskPage />,
  loader: async () => {
    const chatWithMessages = new Promise((res) => res({messages: []}))
    const chatModelStatus = getChatModelStatus()

    return { chatWithMessages, chatModelStatus }
  },
  handle: {
    getPageName: () => t`New chat`,
    getPageSidebar: () => ({
      group: "workarea",
      icon: <BotMessageSquare className='h-4 w-4'/>
    }),
  }
}

export default AskRoute
