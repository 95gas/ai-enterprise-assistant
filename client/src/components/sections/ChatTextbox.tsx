import { Maximize2, Minimize2, Plus, Send, Square, Trash2 } from "lucide-react";
import { Button } from "../ui/button";
import { Textarea } from "../ui/textarea";
import { useRef, useState } from "react";
import { Trans } from "@lingui/react/macro";
import { TypographyMuted } from "../ui/typography/muted";
import { ModelUsage } from "@/lib/types/ChatModelStatus";
import ChatAttachmentCard from "./ChatAttachmentCard";
import { Switch } from "@/components/ui/switch";
import { Label } from "@/components/ui/label";

const whitespaceRegex = /\S/
const MAX_WORKSPACE_FILES = 2
const MAX_UPLOAD_FILES = 5
const MAX_UPLOAD_FILE_BYTES = 10_000_000
const MAX_UPLOAD_TOTAL_BYTES = 20_000_000

// NOTE: this must be used inside a relative ScrollArea
function ChatTextbox({message, setMessage, chatModel, loading, workspaceFiles, setWorkspaceFiles, uploadedFiles, setUploadedFiles, onSend, onStop, disabled, useGoogleWorkspace, onUseGoogleWorkspaceChange, googleWorkspaceAvailable, googleWorkspaceEnabled, googleWorkspaceConnected, onConnectGoogleWorkspace, activeTurnConflict = false, stopping = false}: {
  message: string
  setMessage: (message: string) => void
  chatModel: ModelUsage | undefined,
  workspaceFiles: Record<string, string>,
  setWorkspaceFiles: (files: Record<string, string>) => void,
  uploadedFiles: File[],
  setUploadedFiles: (files: File[]) => void,
  loading: boolean
  onSend: () => Promise<void>
  disabled?: boolean
  useGoogleWorkspace: boolean
  onUseGoogleWorkspaceChange: (enabled: boolean) => void
  googleWorkspaceAvailable: boolean
  googleWorkspaceEnabled: boolean
  googleWorkspaceConnected: boolean
  onConnectGoogleWorkspace: () => void
  onStop: () => void
  activeTurnConflict?: boolean
  stopping?: boolean
}) {
  const [maximize, setMaximize] = useState(false)
  const filesInput = useRef<HTMLInputElement>(null)
  const overMaxLength = (message.length / 4) > Math.floor((chatModel?.context_window ?? 0) / 4)
  const disableSend = !whitespaceRegex.test(message) || overMaxLength || loading || chatModel === undefined

  const handleKeyDown = (e: React.KeyboardEvent<HTMLTextAreaElement>) => {
    const key = e.key
    const shiftKey = e.shiftKey

    if (key === "Enter" && shiftKey === false) {
      e.preventDefault()
      if (!disableSend) {
        setMaximize(false)
        onSend()
      }
    }
  }

  const handleClick = () => {
    setMaximize(false)
    onSend()
  }

  const addUploadedFiles = async (selected: FileList | null) => {
    if (!selected?.length) return
    const allowed = /\.(py|js|ts|tsx|jsx|json|toml|ya?ml|txt|md|html|css|pdf|csv|xlsx|xls|png|jpe?g|webp|bmp)$/i
    const selectedFiles = Array.from(selected)
    const incomingFiles = [...uploadedFiles]
    const codeFiles = { ...workspaceFiles }
    const incoming: Record<string, string> = {}
    for (const file of selectedFiles) {
      if (!allowed.test(file.name)) {
        window.alert(`Unsupported file type: ${file.name}`)
        return
      }
      if (file.size > MAX_UPLOAD_FILE_BYTES) {
        window.alert(`File is larger than 10 MB: ${file.name}`)
        return
      }
      if (incomingFiles.some((existing) => existing.name === file.name)) {
        window.alert(`A file named ${file.name} is already attached.`)
        return
      }
      incomingFiles.push(file)
      if (/\.(py|js|ts|tsx|jsx|json|toml|ya?ml|html|css)$/i.test(file.name)) {
        incoming[file.name] = await file.text()
      }
    }

    if (incomingFiles.length > MAX_UPLOAD_FILES) {
      window.alert(`You can attach at most ${MAX_UPLOAD_FILES} files.`)
      return
    }
    if (incomingFiles.reduce((total, file) => total + file.size, 0) > MAX_UPLOAD_TOTAL_BYTES) {
      window.alert("The combined file size cannot exceed 20 MB.")
      return
    }
    Object.assign(codeFiles, incoming)
    if (Object.keys(codeFiles).length > MAX_WORKSPACE_FILES) {
      window.alert(`You can use at most ${MAX_WORKSPACE_FILES} code or text files in the sandbox.`)
      return
    }
    setUploadedFiles(incomingFiles)
    setWorkspaceFiles(codeFiles)
  }

  return (
  <div className="absolute bottom-0 flex w-full flex-col items-center bg-gradient-to-t from-90% from-background px-4 pb-4 pt-12">
    <div className="chat-composer mb-3 flex w-full max-w-[45rem] flex-col gap-3 rounded-2xl border p-3 backdrop-blur-xl ring-offset-background transition-[border-color,box-shadow] duration-200 focus-within:border-ring/50 focus-within:shadow-[0_0_0_3px_hsl(var(--ring)/0.12)] sm:p-4">
      {uploadedFiles.length > 0 && (
        <div className="flex flex-wrap gap-3" aria-label="Attached files">
          {uploadedFiles.map((file) => (
            <ChatAttachmentCard
              key={file.name}
              filename={file.name}
            >
              <Button
                type="button"
                variant="ghost"
                size="icon"
                className="absolute -right-2 -top-2 h-6 w-6 rounded-full bg-card text-muted-foreground hover:text-destructive"
                aria-label={`Remove ${file.name}`}
                title={`Remove ${file.name}`}
                disabled={disabled}
                onClick={() => {
                  setUploadedFiles(uploadedFiles.filter((existing) => existing.name !== file.name))
                  const remainingFiles = Object.fromEntries(
                    Object.entries(workspaceFiles).filter(([name]) => name !== file.name)
                  )
                  setWorkspaceFiles(remainingFiles)
                }}
              >
                <Trash2 className="h-3 w-3" />
              </Button>
            </ChatAttachmentCard>
          ))}
        </div>
      )}
      <Textarea
        disabled={disabled}
        className="resize-none border-none bg-transparent p-0 ring-0 ring-offset-card focus-visible:ring-0"
        placeholder={import.meta.env.VITE_NAME}
        value={message}
        rows={maximize ? 24 : 2}
        onChange={(e) => setMessage(e.target.value)}
        onKeyDown={handleKeyDown}
      />
      <div className="flex flex-row justify-between">
        <div className="flex flex-row flex-wrap gap-3 items-center">
          <input
            ref={filesInput}
            className="hidden"
            type="file"
            multiple
            accept=".py,.js,.ts,.tsx,.jsx,.json,.toml,.yaml,.yml,.txt,.md,.html,.css,.pdf,.csv,.xlsx,.xls,.png,.jpg,.jpeg,.webp,.bmp"
            onChange={(event) => {
              void addUploadedFiles(event.currentTarget.files)
              event.currentTarget.value = ""
            }}
          />
          <Button
            size="icon"
            type="button"
            variant="outline"
            disabled={disabled}
            aria-label="Add files"
            title={`Add files (${uploadedFiles.length}/${MAX_UPLOAD_FILES})`}
            onClick={() => filesInput.current?.click()}
          >
            <Plus className="h-4 w-4" />
          </Button>
          <div
            className="flex items-center gap-2"
            title={
              !googleWorkspaceAvailable
                ? "Google Workspace is not configured for this deployment."
                : !googleWorkspaceEnabled
                  ? "Enable Google Workspace in Settings first."
                  : googleWorkspaceConnected
                    ? "Allow this conversation to use Gmail, Drive, and more."
                    : "Connect your Google account to continue."
            }
          >
            <Label htmlFor="use-google-workspace" className="cursor-pointer text-sm text-muted-foreground">
              Google Workspace
            </Label>
            <Switch
              id="use-google-workspace"
              checked={useGoogleWorkspace}
              disabled={!googleWorkspaceAvailable || !googleWorkspaceEnabled || disabled}
              onCheckedChange={(checked) => {
                if (checked && !googleWorkspaceConnected) onConnectGoogleWorkspace()
                else onUseGoogleWorkspaceChange(checked)
              }}
            />
          </div>
          {(message.length >= 100 || message.split("\n").length > 10 || maximize) && (
            <Button size="icon" variant={"outline"} onClick={() => setMaximize(!maximize)}>
              {maximize ? <Minimize2 className="h-4 w-4"/> : <Maximize2 className="h-4 w-4"/>}
            </Button>
          )}
          {overMaxLength && (
            <p className="text-destructive "><Trans>Message is over the maximum allowed length</Trans></p>
          )}
        </div>
        {loading || activeTurnConflict ? (
          <Button size="sm" type="button" variant="destructive" disabled={stopping} onClick={onStop}>
            <Square className="h-4 w-4 fill-current" />
            {activeTurnConflict ? <Trans>Stop active turn</Trans> : <Trans>Stop</Trans>}
          </Button>
        ) : (
       <Button size="icon" className="rounded-xl" onClick={handleClick} disabled={disableSend}>
            <Send className="h-4 w-4"/>
          </Button>
        )}
      </div>
    </div>
    <div className="chat-composer-caption">
      <TypographyMuted><Trans>Keep in mind that {import.meta.env.VITE_NAME} uses AI. Always double check important information.</Trans></TypographyMuted>
    </div>
  </div>
  )
}

export default ChatTextbox
