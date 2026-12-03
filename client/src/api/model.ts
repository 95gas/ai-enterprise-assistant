import { ChatModelStatus } from "@/lib/types/ChatModelStatus"

async function getChatModelStatus(): Promise<ChatModelStatus> {
  const response = await fetch('/api/general/v0/user_token', {
    method: 'GET',
    credentials: 'same-origin',
    cache: 'no-store',
  })

  if (!response.ok) {
    throw new Error(`${response.status} ${response.statusText}`)
  }

  return response.json() as Promise<ChatModelStatus>
}

export { getChatModelStatus }
