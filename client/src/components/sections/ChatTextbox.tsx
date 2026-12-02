import { FileCode2, FileImage, FileJson2, FileSpreadsheet, FileText, Maximize2, Minimize2, Plus, Send, Square, Trash2 } from "lucide-react";
import { Button } from "../ui/button";
import { Textarea } from "../ui/textarea";
import { useRef, useState } from "react";
import { Trans } from "@lingui/react/macro";
import { TypographyMuted } from "../ui/typography/muted";
import { ModelUsage } from "@/lib/types/ChatModelStatus";

const whitespaceRegex = /\S/
const MAX_WORKSPACE_FILES = 2
const MAX_UPLOAD_FILES = 5
const MAX_UPLOAD_FILE_BYTES = 10_000_000
const MAX_UPLOAD_TOTAL_BYTES = 20_000_000

function WorkspaceFileIcon({ filename }: { filename: string }) {
  const extension = filename.split(".").pop()?.toLowerCase()
  if (["png", "jpg", "jpeg", "webp", "bmp"].includes(extension ?? "")) {
    return <FileImage className="h-7 w-7" aria-hidden="true" />
  }
  if (["xlsx", "xls", "csv"].includes(extension ?? "")) {
    return <FileSpreadsheet className="h-7 w-7" aria-hidden="true" />
  }
  if (["py", "js", "ts", "tsx", "jsx", "html", "css"].includes(extension ?? "")) {
    return <FileCode2 className="h-7 w-7" aria-hidden="true" />
  }
  if (["json", "toml", "yaml", "yml"].includes(extension ?? "")) {
    return <FileJson2 className="h-7 w-7" aria-hidden="true" />
  }
  return <FileText className="h-7 w-7" aria-hidden="true" />
}

// NOTE: this must be used inside a relative ScrollArea
function ChatTextbox({message, setMessage, chatModel, loading, workspaceFiles, setWorkspaceFiles, uploadedFiles, setUploadedFiles, onSend, onStop, disabled, centered = false}: {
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
  centered?: boolean
  onStop: () => void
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
  <div className={`absolute ${centered ? "top-1/2 -translate-y-1/2" : "bottom-0"} flex w-full flex-col items-center bg-gradient-to-t from-90% from-background px-4 pb-4`}>
    <div className="mb-3 flex w-full max-w-3xl flex-col gap-3 rounded-2xl border border-border/80 bg-card/95 p-3 shadow-2xl backdrop-blur-md ring-offset-background focus-within:outline-none focus-within:ring-2 focus-within:ring-ring focus-within:ring-offset-2 sm:p-4">
      {uploadedFiles.length > 0 && (
        <div className="flex flex-wrap gap-3" aria-label="Attached files">
          {uploadedFiles.map((file) => (
            <div
              key={file.name}
              className="relative flex w-20 flex-col items-center gap-1 rounded-md border border-border bg-muted/40 p-2 text-center"
              title={file.name}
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
              <div className="flex items-center gap-1">
                <WorkspaceFileIcon filename={file.name} />
                <span className="text-[10px] font-medium uppercase text-muted-foreground">
                  {file.name.split(".").pop()}
                </span>
              </div>
              <span className="w-full truncate text-xs" title={file.name}>{file.name}</span>
            </div>
          ))}
        </div>
      )}
      <Textarea
        disabled={disabled}
        className="border-none resize-none p-0 ring-offset-card bg-card focus-visible:ring-card focus-visible:ring-0"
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
          <div className="flex items-center gap-1">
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
          </div>
          {(message.length >= 100 || maximize) && (
            <Button size="icon" variant={"outline"} onClick={() => setMaximize(!maximize)}>
              {maximize ? <Minimize2 className="h-4 w-4"/> : <Maximize2 className="h-4 w-4"/>}
            </Button>
          )}
          {overMaxLength && (
            <p className="text-destructive "><Trans>Message is over the maximum allowed length</Trans></p>
          )}
        </div>
        {loading ? (
          <Button size="sm" type="button" variant="destructive" onClick={onStop}>
            <Square className="h-4 w-4 fill-current" />
            <Trans>Stop</Trans>
          </Button>
        ) : (
          <Button size="icon" onClick={handleClick} disabled={disableSend}>
            <Send className="h-4 w-4"/>
          </Button>
        )}
      </div>
    </div>
    <TypographyMuted>
      <Trans>Keep in mind that {import.meta.env.VITE_NAME} uses AI. Always double check important information.</Trans>
    </TypographyMuted>
  </div>
  )
}

export default ChatTextbox