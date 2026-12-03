import { useContext } from "react"
import type { Socket } from "socket.io-client"
import { SocketContext } from "@/components/providers/SocketProvider"

const useSocket = () => {
  const context = useContext(SocketContext)

  if (context === undefined) {
    throw Error('useSocket must be used within SocketProvider')
  }

  return context
}

export function waitForSocketConnection(
  socket: Socket,
  signal?: AbortSignal,
): Promise<string> {
  if (signal?.aborted) {
    return Promise.reject(new DOMException("The request was aborted.", "AbortError"))
  }
  if (socket.connected && socket.id) {
    return Promise.resolve(socket.id)
  }

  return new Promise((resolve, reject) => {
    const timeoutId = window.setTimeout(() => {
      cleanup()
      reject(new Error("Timed out waiting for the chat stream connection."))
    }, 10_000)

    const cleanup = () => {
      window.clearTimeout(timeoutId)
      socket.off("connect", onConnect)
      signal?.removeEventListener("abort", onAbort)
    }
    const onConnect = () => {
      if (!socket.id) return
      cleanup()
      resolve(socket.id)
    }
    const onAbort = () => {
      cleanup()
      reject(new DOMException("The request was aborted.", "AbortError"))
    }

    socket.on("connect", onConnect)
    signal?.addEventListener("abort", onAbort, { once: true })
    if (signal?.aborted) {
      onAbort()
    } else {
      socket.connect()
      if (socket.connected) onConnect()
    }
  })
}

export default useSocket