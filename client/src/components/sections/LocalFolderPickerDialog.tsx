import { type FormEvent, useEffect, useState } from "react"
import { ArrowUp, Folder, FolderOpen, Loader2 } from "lucide-react"
import { toast } from "sonner"
import { t } from "@lingui/core/macro"
import { Trans } from "@lingui/react/macro"
import { Button } from "@/components/ui/button"
import { Dialog, DialogContent, DialogDescription, DialogFooter, DialogHeader, DialogTitle } from "@/components/ui/dialog"
import { Input } from "@/components/ui/input"

type LocalPathEntry = {
  name: string
  path: string
  is_dir: boolean
}

type LocalPathListing = {
  path: string
  parent: string | null
  entries: LocalPathEntry[]
}

async function browseLocalPaths(path?: string): Promise<LocalPathListing> {
  const response = await fetch("http://127.0.0.1:8765/browse", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(path ? { path } : {}),
  })
  if (!response.ok) {
    const error = await response.json().catch(() => null)
    throw new Error(error?.detail ?? `${response.status} ${response.statusText}`)
  }
  return response.json()
}

export default function LocalFolderPickerDialog({ open, onOpenChange, onFolderAdded }: {
  open: boolean
  onOpenChange: (open: boolean) => void
  onFolderAdded: (path: string) => void
}) {
  const [listing, setListing] = useState<LocalPathListing | null>(null)
  const [pathInput, setPathInput] = useState("")
  const [loading, setLoading] = useState(false)
  const [saving, setSaving] = useState(false)
  const [error, setError] = useState<string | null>(null)

  const loadPath = async (path?: string) => {
    setLoading(true)
    setError(null)
    try {
      const nextListing = await browseLocalPaths(path)
      setListing(nextListing)
      setPathInput(nextListing.path)
    } catch (cause) {
      setError((cause as Error).message)
    } finally {
      setLoading(false)
    }
  }

  const navigateToEnteredPath = (event: FormEvent<HTMLFormElement>) => {
    event.preventDefault()
    const path = pathInput.trim()
    if (path && !loading && !saving) void loadPath(path)
  }

  useEffect(() => {
    if (open) void loadPath()
  }, [open])

  const addFolder = async () => {
    if (!listing) return
    setSaving(true)
    try {
      onFolderAdded(listing.path)
      toast.success(t`Local folder added`)
      onOpenChange(false)
    } catch (cause) {
      toast.error(t`Unable to add local folder: ${(cause as Error).message}`)
    } finally {
      setSaving(false)
    }
  }

  return (
    <Dialog open={open} onOpenChange={onOpenChange}>
      <DialogContent className="flex max-h-[min(38rem,calc(100vh-2rem))] flex-col gap-4 sm:max-w-xl">
        <DialogHeader>
          <DialogTitle className="flex items-center gap-2"><FolderOpen className="size-5" /><Trans>Add a local folder</Trans></DialogTitle>
          <DialogDescription><Trans>Choose a folder to make it available to the assistant.</Trans></DialogDescription>
        </DialogHeader>
        <div className="flex min-h-0 flex-1 flex-col gap-3">
          <form onSubmit={navigateToEnteredPath} className="flex min-w-0 items-center gap-2 rounded-md border bg-muted/20 px-3 py-2 text-xs">
            <FolderOpen className="size-4 shrink-0 text-muted-foreground" />
            <Input
              aria-label={t`Folder path. Type or paste a path and press Enter to navigate.`}
              title={t`Type or paste a folder path and press Enter to navigate.`}
              value={pathInput}
              onChange={(event) => {
                setPathInput(event.target.value)
                setError(null)
              }}
              placeholder={t`Local computer`}
              disabled={loading || saving}
              className="h-8 min-w-0 border-0 bg-transparent px-0 font-mono text-xs shadow-none focus-visible:ring-0 focus-visible:ring-offset-0"
            />
            <Button
              type="button"
              variant="outline"
              size="icon"
              className="ml-auto size-8 shrink-0"
              aria-label={t`Go up one folder`}
              disabled={!listing?.parent || loading || saving}
              onClick={() => listing?.parent && void loadPath(listing.parent)}
            >
              <ArrowUp />
            </Button>
          </form>
          <div className="min-h-40 overflow-y-auto rounded-md border">
            {loading ? (
              <div className="flex h-40 items-center justify-center text-sm text-muted-foreground"><Loader2 className="mr-2 size-4 animate-spin" /><Trans>Connecting to local computer…</Trans></div>
            ) : error ? (
              <p className="p-4 text-sm text-destructive">{error}</p>
            ) : listing?.entries.filter((entry) => entry.is_dir).length ? (
              listing.entries.filter((entry) => entry.is_dir).map((entry) => (
                <button
                  type="button"
                  key={entry.path}
                  className="flex w-full items-center gap-2 border-b px-3 py-2.5 text-left text-sm last:border-b-0 hover:bg-accent"
                  disabled={saving}
                  onClick={() => void loadPath(entry.path)}
                >
                  <Folder className="size-4 text-muted-foreground" />{entry.name}
                </button>
              ))
            ) : (
              <p className="p-4 text-sm text-muted-foreground"><Trans>No folders in this location.</Trans></p>
            )}
          </div>
        </div>
        <DialogFooter className="flex-row justify-between gap-2 sm:justify-between">
          <Button type="button" variant="outline" onClick={() => onOpenChange(false)} disabled={saving}><Trans>Cancel</Trans></Button>
          <Button type="button" onClick={() => void addFolder()} disabled={!listing || !listing.parent || pathInput.trim() !== listing.path || loading || saving || Boolean(error)}>
            {saving && <Loader2 className="animate-spin" />}<Trans>Add folder</Trans>
          </Button>
        </DialogFooter>
      </DialogContent>
    </Dialog>
  )
}
