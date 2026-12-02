import chatCompletion, { cancelChatAnswer, isPlaceholderChatName, newChat, saveChatWithMessages } from "@/api/chat"
import ChatDocuments, { hasDocumentSources } from "@/components/sections/ChatDocuments"
import ChatHeader from "@/components/sections/ChatHeader"
import ChatMessages, { AssistantMessageComponent, UserMessageComponent } from "@/components/sections/ChatMessages"
import ChatTextbox from "@/components/sections/ChatTextbox"
import { AgentActionFrame, isAgentActionFrame } from "@/lib/types/AgentAction"
import Navigation from "@/components/ui/custom/navigation"
import { ScrollArea } from "@/components/ui/scroll-area"
import { Toggle } from "@/components/ui/toggle"
import useSocket, { waitForSocketConnection } from "@/lib/hooks/useSocket"
import { DEFAULT_WORKFLOW, Message, MessageRole, UserMessage, Workflow, workflowToMode } from "@/lib/types/Message"
import { Route } from "@/lib/types/Route"
import { Book, BotMessageSquare } from "lucide-react"
import { useEffect, useMemo, useRef, useState } from "react"
import { defer, useLoaderData, useRevalidator, useSearchParams } from "react-router-dom"
import { Chat, DocumentSource, Source } from "@/lib/types/Chat"
import { Trans } from "@lingui/react/macro"
import { t } from "@lingui/core/macro"
import { getModels } from "@/api/model"
import { Model } from "@/lib/types/Model"
import { AlertDialog, AlertDialogAction, AlertDialogContent, AlertDialogDescription, AlertDialogFooter, AlertDialogHeader, AlertDialogTitle } from "@/components/ui/alert-dialog"
import useAuth from "@/lib/hooks/useAuth"
import { notifyTokenUsageUpdated } from "@/api/usage"

function AskPage() {
  const { user } = useAuth()
  const data = useLoaderData() as unknown as { models: Promise<Model[]> }
  // Phase 44 round-4 (EW-44.16) — drive the chats-list sidebar
  // refresh after a new chat lands a real auto-generated name.
  // The chat-name BG task runs ~1-3 s AFTER the chat-invoke
  // response returns, so the immediate `.then(...)` revalidation
  // would still see the literal "New chat" placeholder; schedule
  // a single delayed revalidation 3 s after the closing envelope.
  const revalidator = useRevalidator()

  const [openDocuments, setOpenDocuments] = useState(false)
  const [models, setModels] = useState<Model[]>([])
  const socket = useSocket()

  const [message, setMessage] = useState("")
  const [selectedModel, setSelectedModel] = useState<Model>()
  const [workflow, setWorkflow] = useState<Workflow>(DEFAULT_WORKFLOW)

  // Phase 59.G — Apps sidebar tiles navigate here with `?app={workflow}`;
  // pick it up + set the workflow state once on mount. Cleared from the
  // URL after read so a refresh doesn't re-pin the workflow on the next
  // mount.
  const [searchParams, setSearchParams] = useSearchParams()
  useEffect(() => {
    const appWorkflow = searchParams.get("app")
    if (appWorkflow) {
      setWorkflow(appWorkflow as Workflow)
      setSearchParams((sp) => {
        sp.delete("app")
        return sp
      }, { replace: true })
    }
  }, [searchParams, setSearchParams])
  const mode = workflowToMode(workflow)
  const [workspaceFiles, setWorkspaceFiles] = useState<Record<string, string>>({})
  const [uploadedFiles, setUploadedFiles] = useState<File[]>([])

  const [tokensBlock, setTokensBlock] = useState(false)
  const dateBlock = useMemo(() => {
    const expiry = new Date(user!.expiring_date_trial)
    const current = new Date()

    return expiry <= current
  }, [user])

  const [latestAssistantMessage, setLatestAssistantMessage] = useState<string | undefined>()
  const [latestUserMessage, setLatestUserMessage] = useState<string | undefined>()
  const [hideStreamingCitations, setHideStreamingCitations] = useState(false)
  // Phase 44 / UC-23 — in-flight agent-action chip frames. Same pattern
  // as `ChatPage.tsx`: the chat-{id} listener dispatches by payload
  // shape; this list is cleared at the top of every turn.
  const [agentActions, setAgentActions] = useState<AgentActionFrame[]>([])
  const bottomRef = useRef<HTMLDivElement | null>(null)

  const [messages, setMessages] = useState<Message[]>([])
  const [chat, setChat] = useState<Chat | undefined>(undefined)
  const [loading, setLoading] = useState<boolean>(false)
  const [stopping, setStopping] = useState<boolean>(false)
  const activeRequest = useRef<AbortController | null>(null)
  const stoppingRef = useRef(false)

  const [openDocument, setOpenDocument] = useState<DocumentSource>()
  const [initialReferenceId, setInitialReferenceId] = useState<number | undefined>()

  useEffect(() => {
    if (!hasDocumentSources(messages)) setOpenDocuments(false)
  }, [messages])

  useEffect(() => {
    data.models.then((models) => {
      setModels(models)
      const defaultModel = models[0]
      setSelectedModel(defaultModel && defaultModel.tot_tokens_timeframe < defaultModel.tokens_limit ? defaultModel : undefined)

      if (!defaultModel || defaultModel.tot_tokens_timeframe >= defaultModel.tokens_limit || models.reduce((a, b) => a + b.tot_tokens_timeframe, 0) >= user!.tot_token_limit) {
        setTokensBlock(true)
      }
    })

  }, [user, data.models])

  useEffect(() => {
    if (chat?.id) {
      // Phase 44 — dispatch by payload shape. Action frames feed the
      // chip row; strings feed the streaming text bubble; the closing
      // envelope is handled by `callChatCompletion`'s `.then(...)`.
      socket.on(`chat-${chat.id}`, (data) => {
        if (isAgentActionFrame(data)) {
          setAgentActions(prev => [...prev, data])
          return
        }
        if (typeof data === "string") {
          setLatestAssistantMessage(data)
        }
      })

      return () => {
        socket.off(`chat-${chat.id}`)
      }
    }

  }, [socket, chat])

  const callChatCompletion = async (
    oldMessages: Message[],
    userMessage: UserMessage,
    workflow: Workflow,
  ) => {
    let tmpChat = chat
    stoppingRef.current = false
    setLoading(true)
    const controller = new AbortController()
    activeRequest.current = controller

    try {
      if (tmpChat === undefined) {
        const req = await newChat(null)
        if (controller.signal.aborted) {
          if (activeRequest.current === controller) activeRequest.current = null
          setLoading(false)
          return
        }
        if (req.ok) {
          tmpChat = await req.json() as Chat
          setChat(tmpChat)
        }
      }

      if (tmpChat && !controller.signal.aborted) {
        const chatForRequest = tmpChat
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
          workflow,
          true,
          oldMessages.length,
          null,
          chatForRequest.name,
          socketId,
          workspaceFiles,
          uploadedFiles,
          controller.signal,
        ).then((res) => {
          if (controller.signal.aborted || stoppingRef.current) return
          notifyTokenUsageUpdated()
          const updatedMessages: Message[] = [
            ...oldMessages,
            userMessage,
            {
              role: MessageRole.Assistant,
              content: res.answer,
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
          setAgentActions([])
          setTimeout(() => revalidator.revalidate(), 3000)

          let updatedSelectedModel = selectedModel
          const updatedModels = models.map(model => {
            if (model.model === selectedModel?.model && model.provider === selectedModel.provider) {
              updatedSelectedModel = {
                ...model,
                tot_tokens: model.tot_tokens + res.metadata.input_tokens + res.metadata.output_tokens,
                tot_tokens_timeframe: model.tot_tokens_timeframe + res.metadata.input_tokens + res.metadata.output_tokens
              }

              return updatedSelectedModel
            }

            return model
          })

          setModels(updatedModels)
          const defaultModel = updatedModels[0]
          setSelectedModel(defaultModel && defaultModel.tot_tokens_timeframe < defaultModel.tokens_limit ? defaultModel : undefined)
          if (!defaultModel || defaultModel.tot_tokens_timeframe >= defaultModel.tokens_limit || updatedModels.reduce((a, b) => a + b.tot_tokens_timeframe, 0) >= user!.tot_token_limit) {
            setTokensBlock(true)
          }

          const generatedChatName = (!chatForRequest.name || isPlaceholderChatName(chatForRequest.name)) ? res.metadata.chat_name : undefined
          saveChatWithMessages(chatForRequest.id, updatedMessages, generatedChatName)
          if (generatedChatName) {
            setChat({...chatForRequest, name: generatedChatName})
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
      } else {
        if (activeRequest.current === controller) activeRequest.current = null
        setLoading(false)
      }
    } catch (error) {
      if (!controller.signal.aborted) {
        setLatestAssistantMessage(t`Something went wrong, retry or change question.`)
        console.error("Something went wrong:", error)
      }
      if (activeRequest.current === controller) activeRequest.current = null
      setLoading(false)
    }
  }

  const onStop = async () => {
    const controller = activeRequest.current
    if (!controller || stopping) return
    setStopping(true)
    stoppingRef.current = true
    setLatestAssistantMessage(undefined)
    setAgentActions([])
    const cancellation = chat?.id ? cancelChatAnswer(chat.id) : Promise.resolve()
    controller.abort()
    try {
      await cancellation
      if (activeRequest.current === controller) activeRequest.current = null
      stoppingRef.current = false
      setLoading(false)
    } catch (error) {
      stoppingRef.current = false
      console.error("Unable to stop the response:", error)
      window.alert(t`Unable to stop the response on the server. It may continue running.`)
    } finally {
      setStopping(false)
    }
  }

  const onSend = async () => {
    const userQuestion = message
    setHideStreamingCitations(uploadedFiles.length > 0)
    setLatestUserMessage(userQuestion)
    setLatestAssistantMessage("")
    setAgentActions([])
    setMessage("")

    const oldMessages = messages
    setUploadedFiles([])
    setWorkspaceFiles({})
    await callChatCompletion(oldMessages, {role: MessageRole.User, llm_model: selectedModel!.model, provider: selectedModel!.provider, mode: mode, content: userQuestion}, workflow)
  }

  const onSourceClick = (source: Source, referenceId?: number) => {
    if (source.type === "docs") {
      setOpenDocuments(true)
      setOpenDocument(source)
      setInitialReferenceId(referenceId)
    }
  }

  return (
    <div className="w-full flex flex-col h-screen">
      <Navigation>
        {hasDocumentSources(messages) && (
          <Toggle onClick={() => setOpenDocuments(!openDocuments)} variant="outline" pressed={openDocuments}>
            <Book className="h-4 w-4 mr-0 md:mr-2" /> <span className="hidden md:block"><Trans>Documents list</Trans></span>
          </Toggle>
        )}
      </Navigation>
      <main className="h-full overflow-hidden">
        <div className="flex h-full relative">
          <ScrollArea className="w-full h-full relative">
            <div className="flex justify-center pt-4">
              <div className="flex flex-col space-y-4 w-full max-w-[58rem] mx-4">
                <ChatHeader/>
                {chat && <ChatMessages messages={messages} chatId={chat.id} bottomRef={bottomRef} loading={loading && latestAssistantMessage === undefined} onSourceClick={onSourceClick}/>}
                {latestUserMessage !== undefined && <UserMessageComponent message={{role: MessageRole.User, llm_model: selectedModel!.model, provider: selectedModel!.provider, mode: mode, content: latestUserMessage}} />}
                {(loading || latestAssistantMessage !== undefined) && (
                  <AssistantMessageComponent
                    text={latestAssistantMessage ?? ""}
                    loading={loading && !stopping}
                    reasoningFrames={agentActions.filter((frame) => frame.tool_name === "reasoning")}
                    actionFrames={agentActions}
                    chatId={chat?.id}
                    hideCitations={hideStreamingCitations}
                  />
                )}
                <div className="pt-[18.5rem]" ref={bottomRef} />
              </div>
            </div>
            <ChatTextbox
              disabled={tokensBlock || dateBlock}
              message={message}
              setMessage={setMessage}
              selectedModel={selectedModel}
              workspaceFiles={workspaceFiles} setWorkspaceFiles={setWorkspaceFiles}
              uploadedFiles={uploadedFiles} setUploadedFiles={setUploadedFiles}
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
    const models = getModels()

    return defer({ chatWithMessages, models })
  },
  handle: {
    getPageName: () => import.meta.env.VITE_NAME,
    getPageSidebar: () => ({
      group: "workarea",
      icon: <BotMessageSquare className='h-4 w-4'/>
    }),
  }
}

export default AskRoute