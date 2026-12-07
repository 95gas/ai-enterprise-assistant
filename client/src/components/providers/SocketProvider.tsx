import { createContext, PropsWithChildren, useEffect, useState } from "react";
import io, { Socket } from 'socket.io-client';
import useAuth from '@/lib/hooks/useAuth';

const SocketContext = createContext<Socket | undefined>(undefined)

function SocketProvider({ children }: PropsWithChildren) {
  const { user } = useAuth();
  // Realtime-service accepts authenticated browser sessions only. WebSocket-only
  // transport avoids Socket.IO polling's sticky-session requirement.
  const [socket] = useState<Socket>(() =>
    io({ autoConnect: false, transports: ["websocket"] }),
  )

  useEffect(() => {
    if (!user) {
      socket.disconnect();
      return;
    }

    /* NOTE: could be nice to use different namespaces for chats and documents
     * but for now prepending the namespace to the message is enough
     */
    const onConnect = () => {
      console.log(socket.id)
    }

    const onConnectError = (error: Error) => {
      if (socket.active) {
        // temporary failure, the socket will automatically try to reconnect
        console.log(error.message)
      } else {
        // the connection was denied by the server
        // in that case, `socket.connect()` must be manually called in order to reconnect
        console.log(error.message)
      }
    }

    socket.on('connect', onConnect)
    socket.on("connect_error", onConnectError)
    socket.connect()
    return () => {
      socket.off('connect', onConnect)
      socket.off("connect_error", onConnectError)
      socket.disconnect()
    }
  }, [socket, user])

  return (
    <SocketContext.Provider value={socket}>
      {children}
    </SocketContext.Provider>
  )
}

export default SocketProvider
export { SocketContext }
