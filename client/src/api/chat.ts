import { Chat, ChatWithMessages, Invoke } from "@/lib/types/Chat"
import { AssistantMessage, Message, UserMessage } from "@/lib/types/Message"
import RequestError from "@/lib/types/RequestError";

export type ChatApprovalRequest = {
  approvalId: string
  toolName: string
  arguments: Record<string, unknown>
  targetPath?: string
  preview?: unknown
}

type ChatResponsePayload = {
  status?: unknown
  approval_id?: unknown
  tool_name?: unknown
  arguments?: Record<string, unknown>
  target_path?: unknown
  preview?: unknown
  error?: { message?: unknown }
  detail?: unknown
  answer?: unknown
  sources?: Invoke["sources"]
  attachments?: Invoke["attachments"]
  metadata?: Invoke["metadata"]
}

export function isPlaceholderChatName(name: string | null | undefined): boolean {
  return name?.trim().toLowerCase() === "conversation title generation request"
}

async function chatCompletion(
  chatId: string,
  action: "regenerate" | "expand" | "chat",
  userMessage: UserMessage,
  internal_knowledge: boolean,
  checkpoint: number | null,
  assistantAnswer: AssistantMessage | null,
  chatName: string | null,
  socketId: string | undefined,
  workspaceFiles: Record<string, string> = {},
  uploadedFiles: File[] = [],
  signal?: AbortSignal,
  approvalId: string | null = null,
  approvalAttempts = 0,
  useGoogleWorkspace = false,
  onApproval?: (approval: ChatApprovalRequest) => Promise<boolean>,
): Promise<Invoke> {
  const locale = localStorage.getItem('vite-ui-locale') ?? import.meta.env.VITE_LOCALE
  const uploadedFilePayload = await Promise.all(uploadedFiles.map(async (file) => {
    const bytes = new Uint8Array(await file.arrayBuffer())
    let binary = ""
    for (let offset = 0; offset < bytes.length; offset += 0x8000) {
      binary += String.fromCharCode(...bytes.subarray(offset, offset + 0x8000))
    }
    return {
      filename: file.name,
      media_type: file.type || "application/octet-stream",
      content_base64: btoa(binary),
    }
  }))

  const response = await fetch(`/api/general/v0/chats/${chatId}/invoke` , {
    method: "POST",
    credentials: 'same-origin',
    body: JSON.stringify({
      invoke: action,
      selected_language: locale,
      user_question: userMessage.content,
      internal_knowledge: internal_knowledge,
      checkpoint: checkpoint,
      assistant_answer: assistantAnswer,
      chat_name: chatName,
      socket_id: socketId,
      workspace_files: workspaceFiles,
      uploaded_files: uploadedFilePayload,
      approval_id: approvalId,
      use_google_workspace: useGoogleWorkspace,
    }),
    signal,
    headers: {
      'Content-Type': "application/json; charset=UTF-8",
    },
  })

  let valueResponse: ChatResponsePayload
  try {
    valueResponse = await response.json() as ChatResponsePayload
  } catch {
    throw new Error(
      `The chat server returned an invalid response (${response.status}).`,
    )
  }

  if (response.status === 202 && valueResponse.status === "approval_required") {
    if (approvalAttempts >= 4) {
      throw new Error("The agent requested too many approvals in one turn.")
    }
    if (typeof valueResponse.approval_id !== "string") {
      throw new Error("The approval response did not include an approval ID.")
    }

    if (typeof onApproval !== "function") {
      throw new Error("An approval is required, but no approval UI is available.")
    }
    const confirmed = await onApproval({
      approvalId: valueResponse.approval_id,
      toolName: typeof valueResponse.tool_name === "string" ? valueResponse.tool_name : "Workspace action",
      arguments: valueResponse.arguments ?? {},
      targetPath: typeof valueResponse.target_path === "string" ? valueResponse.target_path : undefined,
      preview: valueResponse.preview,
    })
    try {
      const resolution = await resolveApproval(valueResponse.approval_id, confirmed)
      if (!resolution.resolved) throw new Error("The approval request could not be resolved.")
    } catch (error) {
      throw new Error(`The approval could not be resolved: ${(error as Error).message}`)
    }
    if (!confirmed && valueResponse.tool_name === "run_code") {
      return {
        answer: "Code execution was denied, so the code was not run.",
        sources: [],
        metadata: { input_tokens: 0, output_tokens: 0, llm_model: "None" },
      }
    }

    return chatCompletion(
      chatId,
      action,
      userMessage,
      internal_knowledge,
      checkpoint,
      assistantAnswer,
      chatName,
      socketId,
      workspaceFiles,
      uploadedFiles,
      signal,
      valueResponse.approval_id,
      approvalAttempts + 1,
      useGoogleWorkspace,
      onApproval,
    )
  }
  
  if (!response.ok) {
    const errorMessage =
      valueResponse?.error?.message ||
      valueResponse?.detail ||
      `The request failed (${response.status}).`
    return {
      answer: typeof errorMessage === "string" ? errorMessage : String(errorMessage),
      sources: [],
      metadata: {
        input_tokens: 0,
        output_tokens: 0,
        llm_model: "None",
      }
    }
  }

  return valueResponse as Invoke
}

async function newChat(chat_name: string | null) {
  // In the API call, create a new DB entry with user, chat_name, chat_id. Leave empty the messages  
  const response = await fetch('/api/general/v0/chats', {
    method: 'POST',
    credentials: 'same-origin',
    body: JSON.stringify({chat_name}),
    headers: {
      'Content-Type': "application/json; charset=UTF-8",      
    },
  })

  return response
}

async function getChats() {
  const maxAttempts = 3

  for (let attempt = 0; attempt < maxAttempts; attempt++) {
    const controller = new AbortController()
    const timeoutId = setTimeout(() => controller.abort(), 15_000)

    try {
      const response = await fetch('/api/general/v0/chats', {
        method: 'GET',
        credentials: 'same-origin',
        headers: {
          'Content-Type': "application/json; charset=UTF-8",
        },
        signal: controller.signal
      })

      if (!response.ok) {
        const error = new RequestError(response.status, response.statusText)
        if (response.status < 500 || attempt === maxAttempts - 1) {
          throw error
        }
      } else {
        return await response.json() as Chat[]
      }
    } catch (error) {
      const retryable =
        error instanceof TypeError ||
        (error instanceof DOMException && error.name === "AbortError")
      if (!retryable || attempt === maxAttempts - 1) {
        throw error
      }
    } finally {
      clearTimeout(timeoutId)
    }

    await new Promise(resolve => setTimeout(resolve, 500 * (attempt + 1)))
  }

  throw new Error("Unable to load chats.")
}

async function getChatWithMessages(chatId: string) {
  const controller = new AbortController()
  const timeoutId = setTimeout(
    () => controller.abort(new DOMException("The request timed out.", "TimeoutError")),
    15_000,
  )

  try {
    const response = await fetch('/api/general/v0/chats/' + encodeURIComponent(chatId), {
      method: 'GET',
      credentials: 'same-origin',
      headers: {
        'Content-Type': "application/json; charset=UTF-8",
      },
      signal: controller.signal,
    })

    if (!response.ok) {
      throw new RequestError(response.status, response.statusText)
    }

    return await response.json() as ChatWithMessages
  } catch (error) {
    if (controller.signal.aborted) {
      throw new Error("Loading this conversation timed out after 15 seconds. Please try again.")
    }
    throw error
  } finally {
    clearTimeout(timeoutId)
  }
}

async function getChatFile(chatId: string, filename: string, signal?: AbortSignal) {
  const response = await fetch(
    `/api/general/v0/chats/${encodeURIComponent(chatId)}/files/${encodeURIComponent(filename)}`,
    {
      credentials: 'same-origin',
      signal,
    },
  )
  if (!response.ok) {
    throw new RequestError(response.status, response.statusText)
  }
  return response.text()
}

function getChatFileDownloadUrl(chatId: string, filename: string) {
  return `/api/general/v0/chats/${encodeURIComponent(chatId)}/files/${encodeURIComponent(filename)}?download=1`
}

async function saveChatWithMessages(chatId: string, conversation: Message[], chatName?: string) {
  const payload = { conversation, ...(chatName ? { chat_name: chatName } : {}) }
  return fetch('/api/general/v0/chats/' + chatId, {
    method: 'PATCH',
    credentials: 'same-origin',
    body: JSON.stringify(payload),
    headers: {
      'Content-Type': "application/json; charset=UTF-8",
    },
  })

}

async function chatMutation(url: string, init: RequestInit) {
  const controller = new AbortController()
  const timeoutId = setTimeout(
    () => controller.abort(new DOMException("The request timed out.", "TimeoutError")),
    30_000,
  )
  try {
    return await fetch(url, { ...init, signal: controller.signal })
  } catch (error) {
    if (controller.signal.aborted) {
      throw new Error("The request timed out after 30 seconds. Please try again.")
    }
    throw error
  } finally {
    clearTimeout(timeoutId)
  }
}

async function deleteChat(chat: Chat) {
  return chatMutation('/api/general/v0/chats/' + encodeURIComponent(chat.id), {
    credentials: 'same-origin',
    method: 'DELETE',
  })
}

async function renameChat(chatId: string, chatName: string) {
  return chatMutation('/api/general/v0/chats/' + encodeURIComponent(chatId), {
    method: 'PATCH',
    credentials: 'same-origin',
    body: JSON.stringify({ chat_name: chatName }),
    headers: {
      'Content-Type': "application/json; charset=UTF-8",
    },
  })
}

type MessageFeedback = {
  rating: 1 | -1
  timestamp: string
}

async function saveMessageFeedback(
  chatId: string,
  messageIndex: number,
  rating: 1 | -1,
): Promise<MessageFeedback> {
  const response = await fetch(
    `/api/general/v0/chats/${encodeURIComponent(chatId)}/message-feedback`,
    {
      method: 'POST',
      credentials: 'same-origin',
      body: JSON.stringify({ message_index: messageIndex, rating }),
      headers: { 'Content-Type': 'application/json; charset=UTF-8' },
    },
  )
  if (!response.ok) {
    throw new RequestError(response.status, response.statusText)
  }
  return response.json() as Promise<MessageFeedback>
}

/**
 * Phase 48.A — resolve an in-flight HITL approval from the chat UI.
 *
 * The inline approval card calls this helper with `confirmed: true` or
 * `false`. The decision applies to one chat-scoped, argument-bound request.
 *
 * Resolve the pending approval in chat-service before resuming the turn.
 */
async function resolveApproval(
  taskId: string,
  confirmed: boolean,
): Promise<{ resolved: boolean; status: number }> {
  const decision = confirmed ? "approve" : "reject"
  const response = await fetch(`/api/hitl/${encodeURIComponent(taskId)}/${decision}`, {
    method: "POST",
    credentials: "same-origin",
  })
  return { resolved: response.ok, status: response.status }
}

async function cancelChatAnswer(chatId: string): Promise<void> {
  const response = await fetch(
    `/api/general/v0/chats/${encodeURIComponent(chatId)}/cancel`,
    {
      method: 'POST',
      credentials: 'same-origin',
    },
  )
  if (!response.ok) {
    throw new RequestError(response.status, response.statusText)
  }
}

export default chatCompletion
export {
  newChat,
  getChats,
  getChatWithMessages,
  getChatFile,
  getChatFileDownloadUrl,
  saveChatWithMessages,
  deleteChat,
  renameChat,
  saveMessageFeedback,
  resolveApproval,
  cancelChatAnswer,
}
