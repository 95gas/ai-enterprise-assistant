import { Chat, ChatWithMessages, Invoke } from "@/lib/types/Chat"
import { AssistantMessage, Message, UserMessage } from "@/lib/types/Message"
import RequestError from "@/lib/types/RequestError";

export function isPlaceholderChatName(name: string | null | undefined): boolean {
  return name?.trim().toLowerCase() === "conversation title generation request"
}

async function chatCompletion(
  chatId: string,
  action: "regenerate" | "expand" | "chat",
  userMessage: UserMessage,
  // Phase 51.B — `DeepResearch` is the canonical name (was `AllForOne`).
  // The alias stays in the union for one phase of soft-deprecation.
  // Phase 59.C — `General` is the new default (user-scoped orchestrator).
  workflow: "ExampleQuestions" | "FocusMode" | "UserSupport" | "QA" | "Report" | "DeepResearch" | "AllForOne" | "AdminAssistant" | "General",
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
      workflow: workflow,
      user_question: userMessage.content,
      internal_knowledge: internal_knowledge,
      checkpoint: checkpoint,
      assistant_answer: assistantAnswer,
      chat_name: chatName,
      socket_id: socketId,
      workspace_files: workspaceFiles,
      uploaded_files: uploadedFilePayload,
      approval_id: approvalId,
    }),
    signal,
    headers: {
      'Content-Type': "application/json; charset=UTF-8",
    },
  })

  const valueResponse = await response.json()

  if (response.status === 202 && valueResponse.status === "approval_required") {
    if (approvalAttempts >= 3) {
      throw new Error("The agent requested too many code execution approvals.")
    }
    if (typeof valueResponse.approval_id !== "string") {
      throw new Error("The approval response did not include an approval ID.")
    }

    const args = valueResponse.arguments ?? {}
    const language = String(args.language ?? "code")
    const preview = typeof args.code === "string"
      ? args.code
      : Object.entries(args.files ?? {})
        .map(([name, content]) => `${name}\n${String(content)}`)
        .join("\n\n")
    const truncated = preview.length > 1200 ? `${preview.slice(0, 1200)}\n\n[preview truncated]` : preview
    const confirmed = window.confirm(
      `The assistant wants to run ${language} ${args.run_tests ? "tests" : "code"} in an isolated temporary workspace. ` +
      "Networking is disabled; only supplied workspace files are available.\n\n" +
      (truncated || "(No source preview available)"),
    )
    const resolution = await resolveApproval(
      chatId,
      valueResponse.approval_id,
      confirmed,
    )
    if (!resolution.resolved) {
      throw new Error("The code execution approval could not be resolved.")
    }
    if (!confirmed) {
      return {
        answer: "Code execution was not approved, so the code was not run.",
        sources: [],
        metadata: { input_tokens: 0, output_tokens: 0, llm_model: "None" },
      }
    }

    return chatCompletion(
      chatId,
      action,
      userMessage,
      workflow,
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
    )
  }
  
  if (!response.ok) {
    return {
      answer: valueResponse.error.message,
      sources: [],
      metadata: {
        input_tokens: 0,
        output_tokens: 0,
        llm_model: "None",
      }
    }
  }

  return valueResponse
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
  const timeoutId = setTimeout(() => controller.abort(), 2000)

  const response = await fetch('/api/general/v0/chats/' + chatId, {
    method: 'GET',
    credentials: 'same-origin',
    headers: {
      'Content-Type': "application/json; charset=UTF-8",
    },
  })
  clearTimeout(timeoutId)

  if (!response.ok) {
    throw new RequestError(response.status, response.statusText)
  }

  const value_response = await response.json()

  return value_response as ChatWithMessages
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
  const timeoutId = setTimeout(() => controller.abort(), 10_000)
  try {
    return await fetch(url, { ...init, signal: controller.signal })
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
 * The chip-row's `awaiting_approval` chip renders Approve / Deny
 * inline action buttons that call this helper with `confirmed: true`
 * (Approve) or `false` (Deny). The backend's `ApprovalManager` signals
 * the paused engine, which then either runs the underlying tool or
 * raises `HITLDenied`. The chip then collapses to a `complete` /
 * `error` frame emitted by the backend's `emit_hitl_resolved`.
 *
 * Backend route: `POST /api/general/v0/chats/{chatId}/approvals/{taskId}`.
 * Body: `{confirmed: boolean, justification: string | null}`.
 * Returns: 200 `{resolved: true}` on success; 409 if already resolved;
 * 404 if the task isn't pending for this chat.
 */
async function resolveApproval(
  chatId: string,
  taskId: string,
  confirmed: boolean,
  justification?: string | null,
): Promise<{ resolved: boolean; status: number }> {
  const response = await fetch(
    `/api/general/v0/chats/${chatId}/approvals/${taskId}`,
    {
      method: 'POST',
      credentials: 'same-origin',
      body: JSON.stringify({ confirmed, justification: justification ?? null }),
      headers: { 'Content-Type': 'application/json; charset=UTF-8' },
    },
  )
  const ok = response.ok
  return { resolved: ok, status: response.status }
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