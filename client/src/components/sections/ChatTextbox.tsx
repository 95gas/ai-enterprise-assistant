import { BookOpen, Check, ChevronDown, Cloud, FolderOpen, FolderPlus, Globe, Maximize2, Minimize2, Plus, Send, Square, Trash2, Upload, X } from "lucide-react";
import { Button } from "../ui/button";
import { Textarea } from "../ui/textarea";
import { useRef, useState } from "react";
import { Trans } from "@lingui/react/macro";
import { TypographyMuted } from "../ui/typography/muted";
import { ModelUsage, SelectableChatModel } from "@/lib/types/ChatModelStatus";
import ChatAttachmentCard from "./ChatAttachmentCard";
import { Popover, PopoverContent, PopoverTrigger } from "@/components/ui/popover";
import LocalFolderPickerDialog from "./LocalFolderPickerDialog";
import { DropdownMenu, DropdownMenuContent, DropdownMenuRadioGroup, DropdownMenuRadioItem, DropdownMenuTrigger } from "@/components/ui/dropdown-menu";
import { getLocalFolderName } from "@/lib/localFileAccess";

const whitespaceRegex = /\S/
const MAX_WORKSPACE_FILES = 2
const MAX_UPLOAD_FILES = 5
const MAX_UPLOAD_FILE_BYTES = 10_000_000
const MAX_UPLOAD_TOTAL_BYTES = 20_000_000

// NOTE: this must be used inside a relative ScrollArea
function ChatTextbox({message, setMessage, chatModel, availableModels, selectedModel, onSelectedModelChange, loading, workspaceFiles, setWorkspaceFiles, uploadedFiles, setUploadedFiles, onSend, onStop, disabled, useGoogleWorkspace, onUseGoogleWorkspaceChange, googleWorkspaceAvailable, googleWorkspaceEnabled, googleWorkspaceConnected, onConnectGoogleWorkspace, webSearchEnabled, onWebSearchEnabledChange, documentSearchEnabled, onDocumentSearchEnabledChange, filesystemAccess, localFilesystemEnabled = false, localFolderPath = null, onFolderAdded, onLocalFolderRemoved, onLocalFilesystemEnabledChange, activeTurnConflict = false, stopping = false}: {
  message: string
  setMessage: (message: string) => void
  chatModel: ModelUsage | undefined,
  availableModels: SelectableChatModel[]
  selectedModel: string
  onSelectedModelChange: (model: string) => void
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
  webSearchEnabled: boolean
  onWebSearchEnabledChange: (enabled: boolean) => void
  documentSearchEnabled: boolean
  onDocumentSearchEnabledChange: (enabled: boolean) => void
  filesystemAccess: boolean
  localFilesystemEnabled?: boolean
  localFolderPath?: string | null
  onFolderAdded?: (path: string) => void
  onLocalFolderRemoved?: () => void
  onLocalFilesystemEnabledChange?: (enabled: boolean) => void
  onStop: () => void
  activeTurnConflict?: boolean
  stopping?: boolean
}) {
  const [maximize, setMaximize] = useState(false)
  const [addMenuOpen, setAddMenuOpen] = useState(false)
  const [localFolderPickerOpen, setLocalFolderPickerOpen] = useState(false)
  const filesInput = useRef<HTMLInputElement>(null)
  const overMaxLength = (message.length / 4) > Math.floor((chatModel?.context_window ?? 0) / 4)
  const disableSend = !whitespaceRegex.test(message) || overMaxLength || loading || chatModel === undefined
  const activeModel = availableModels.find((model) => model.id === selectedModel)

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
    <div className="chat-composer mb-3 flex w-full max-w-3xl flex-col gap-3 rounded-xl border p-3 shadow-none transition-colors duration-200 focus-within:border-zinc-400 dark:focus-within:border-zinc-600 sm:p-4">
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
          <DropdownMenu>
            <DropdownMenuTrigger asChild>
              <Button
                type="button"
                variant="ghost"
                size="sm"
                  className="order-2 h-8 gap-1.5 rounded-full border border-zinc-200 px-3 text-xs text-zinc-500 hover:bg-zinc-100 hover:text-zinc-900 dark:border-zinc-800 dark:text-zinc-400 dark:hover:bg-zinc-800 dark:hover:text-zinc-100"
                disabled={availableModels.length === 0 || disabled}
                aria-label={`Select model. Current model: ${activeModel?.name ?? "loading"}`}
              >
                <span>OpenRouter / {activeModel?.name ?? "Select model"}</span>
                <ChevronDown className="size-3.5" />
              </Button>
            </DropdownMenuTrigger>
            <DropdownMenuContent align="start" side="top" className="w-72">
              <DropdownMenuRadioGroup value={selectedModel} onValueChange={onSelectedModelChange}>
                {availableModels.map((model) => (
                  <DropdownMenuRadioItem key={model.id} value={model.id} className="items-start py-2.5">
                    <span className="flex flex-col gap-0.5">
                      <span>{model.name}</span>
                      {model.description && <span className="text-xs font-normal text-muted-foreground">{model.description}</span>}
                    </span>
                  </DropdownMenuRadioItem>
                ))}
              </DropdownMenuRadioGroup>
            </DropdownMenuContent>
          </DropdownMenu>
          {localFolderPath && (
            <span className="relative order-3 inline-flex max-w-48">
              <span
                className={`inline-flex h-8 max-w-48 items-center gap-1.5 rounded-full border px-3 pr-5 text-xs ${localFilesystemEnabled
                  ? "border-emerald-200 bg-emerald-50 text-emerald-800 dark:border-emerald-900 dark:bg-emerald-950/40 dark:text-emerald-300"
                  : "border-zinc-200 bg-zinc-50 text-zinc-500 dark:border-zinc-800 dark:bg-zinc-900 dark:text-zinc-400"
                }`}
                title={localFolderPath}
                aria-label={`Local folder: ${localFolderPath}${localFilesystemEnabled ? "" : " (access disabled)"}`}
              >
                <FolderOpen className="size-3.5 shrink-0" />
                <span className="truncate">{getLocalFolderName(localFolderPath)}</span>
              </span>
              <button
                type="button"
                className="absolute -right-1 -top-1 z-10 flex size-4 items-center justify-center rounded-full border bg-background text-muted-foreground shadow-sm hover:text-destructive disabled:pointer-events-none disabled:opacity-50"
                aria-label="Remove local folder"
                title="Remove local folder"
                disabled={disabled}
                onClick={() => onLocalFolderRemoved?.()}
              >
                <X className="size-3" aria-hidden="true" />
              </button>
            </span>
          )}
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
          <Popover open={addMenuOpen} onOpenChange={setAddMenuOpen}>
            <PopoverTrigger asChild>
              <Button
                size="icon"
                 type="button"
                 variant="outline"
                  className="order-1 h-8 w-8 rounded-lg border-zinc-200 text-zinc-500 hover:bg-zinc-100 hover:text-zinc-900 dark:border-zinc-800 dark:text-zinc-400 dark:hover:bg-zinc-800 dark:hover:text-zinc-100"
                 disabled={disabled}
                aria-label="Add to chat"
                title="Add to chat"
              >
                <Plus className="h-4 w-4" />
              </Button>
            </PopoverTrigger>
            <PopoverContent align="start" side="top" className="w-72 rounded-xl p-1.5">
              <button
                type="button"
                className="flex h-9 w-full items-center gap-3 rounded-md px-2 text-left text-sm hover:bg-accent"
                onClick={() => {
                  setAddMenuOpen(false)
                  filesInput.current?.click()
                }}
              >
                <Upload className="size-4 text-muted-foreground" />
                <span><Trans>Upload files</Trans></span>
                <span className="ml-auto text-xs text-muted-foreground">{uploadedFiles.length}/{MAX_UPLOAD_FILES}</span>
              </button>
              <button
                type="button"
                className="flex h-9 w-full items-center gap-3 rounded-md px-2 text-left text-sm hover:bg-accent disabled:pointer-events-none disabled:opacity-50"
                disabled={!filesystemAccess}
                title={!filesystemAccess ? "Local filesystem access is not enabled for your account." : "Add a folder from your local computer."}
                onClick={() => {
                  setAddMenuOpen(false)
                  setLocalFolderPickerOpen(true)
                }}
              >
                <FolderPlus className="size-4 text-muted-foreground" />
                <span><Trans>Add a local folder</Trans></span>
              </button>
              <div className="my-1.5 border-t" />
              <button
                type="button"
                className="flex h-9 w-full items-center gap-3 rounded-md px-2 text-left text-sm hover:bg-accent disabled:pointer-events-none disabled:opacity-50"
                disabled={!filesystemAccess || disabled}
                title={!filesystemAccess ? "Local filesystem access is not enabled for your account." : undefined}
                aria-pressed={localFilesystemEnabled}
                onClick={() => onLocalFilesystemEnabledChange?.(!localFilesystemEnabled)}
              >
                <FolderOpen className="size-4 text-muted-foreground" />
                <span><Trans>Local file access</Trans></span>
                {localFilesystemEnabled && <Check className="ml-auto size-4 text-sky-500" />}
              </button>
              <div className="my-1.5 border-t" />
              <button
                type="button"
                className="flex h-9 w-full items-center gap-3 rounded-md px-2 text-left text-sm hover:bg-accent"
                aria-pressed={webSearchEnabled}
                onClick={() => onWebSearchEnabledChange(!webSearchEnabled)}
              >
                <Globe className="size-4 text-muted-foreground" />
                <span><Trans>Web search</Trans></span>
                {webSearchEnabled && <Check className="ml-auto size-4 text-sky-500" />}
              </button>
              <button
                type="button"
                className="flex h-9 w-full items-center gap-3 rounded-md px-2 text-left text-sm hover:bg-accent"
                aria-pressed={documentSearchEnabled}
                onClick={() => onDocumentSearchEnabledChange(!documentSearchEnabled)}
              >
                <BookOpen className="size-4 text-muted-foreground" />
                <span><Trans>Document search</Trans></span>
                {documentSearchEnabled && <Check className="ml-auto size-4 text-sky-500" />}
              </button>
              <button
                type="button"
                className="flex h-9 w-full items-center gap-3 rounded-md px-2 text-left text-sm hover:bg-accent disabled:pointer-events-none disabled:opacity-50"
                aria-pressed={useGoogleWorkspace}
                disabled={!googleWorkspaceAvailable || !googleWorkspaceEnabled || disabled}
                title={
                  !googleWorkspaceAvailable
                    ? "Google Workspace is not configured for this deployment."
                    : !googleWorkspaceEnabled
                      ? "Enable Google Workspace in Settings first."
                      : googleWorkspaceConnected
                        ? "Allow this conversation to use Gmail, Drive, and more."
                        : "Connect your Google account to continue."
                }
                onClick={() => {
                  if (!googleWorkspaceConnected) onConnectGoogleWorkspace()
                  else onUseGoogleWorkspaceChange(!useGoogleWorkspace)
                }}
              >
                <Cloud className="size-4 text-muted-foreground" />
                <span><Trans>Google Workspace</Trans></span>
                {useGoogleWorkspace && <Check className="ml-auto size-4 text-sky-500" />}
              </button>
            </PopoverContent>
          </Popover>
          <LocalFolderPickerDialog
            open={localFolderPickerOpen}
            onOpenChange={setLocalFolderPickerOpen}
            onFolderAdded={(path) => onFolderAdded?.(path)}
          />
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
           <Button size="icon" className="h-9 w-9 rounded-lg bg-zinc-900 text-white hover:bg-zinc-800 dark:bg-zinc-100 dark:text-zinc-900 dark:hover:bg-zinc-200" onClick={handleClick} disabled={disableSend}>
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
