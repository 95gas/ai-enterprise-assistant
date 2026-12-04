import type { PropsWithChildren } from "react"
import ChatAttachmentIcon from "./ChatAttachmentIcon"

function ChatAttachmentCard({ filename, children }: PropsWithChildren<{ filename: string }>) {
  return (
    <div
      className="relative flex w-20 shrink-0 flex-col items-center gap-1 rounded-md border border-border bg-muted/40 p-2 text-center"
      title={filename}
    >
      {children}
      <div className="flex items-center gap-1">
        <ChatAttachmentIcon filename={filename} />
        <span className="text-[10px] font-medium uppercase text-muted-foreground">
          {filename.split(".").pop()}
        </span>
      </div>
      <span className="w-full truncate text-xs" title={filename}>{filename}</span>
    </div>
  )
}

export default ChatAttachmentCard
