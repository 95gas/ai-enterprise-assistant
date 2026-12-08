import { useEffect, useState } from "react"
import { ArrowUp, Folder, FolderOpen, Loader2 } from "lucide-react"
import { toast } from "sonner"
import { t } from "@lingui/core/macro"
import { Trans } from "@lingui/react/macro"
import { Button } from "@/components/ui/button"
import { Dialog, DialogContent, DialogDescription, DialogFooter, DialogHeader, DialogTitle } from "@/components/ui/dialog"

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

export default function LocalFolderPickerDialog({ open, onOpenChange }: {
  open: boolean
  onOpenChange: (open: boolean) => void
}) {
  const [listing, setListing] = useState<LocalPathListing | null>(null)
  const [loading, setLoading] = useState(false)
  const [saving, setSaving] = useState(false)
  const [error, setError] = useState<string | null>(null)

  const loadPath = async (path?: string) => {
    setLoading(true)
    setError(null)
    try {
      setListing(await browseLocalPaths(path))
    } catch (cause) {
      setError((cause as Error).message)
    } finally {
      setLoading(false)
    }
  }

  useEffect(() => {
    if (open) void loadPath()
  }, [open])

  const addFolder = async () => {
    if (!listing) return
    setSaving(true)
    try {
      const preferencesResponse = await fetch("/api/general/v0/settings/preferences", {
        credentials: "same-origin",
      })
      if (!preferencesResponse.ok) throw new Error(`${preferencesResponse.status} ${preferencesResponse.statusText}`)
      const preferences = await preferencesResponse.json() as { mcp_allowed_paths?: string[] }
      const paths = preferences.mcp_allowed_paths ?? []
      if (paths.includes(listing.path)) {
        toast.info(t`That folder is already available to the assistant.`)
        onOpenChange(false)
        return
      }

      const saveResponse = await fetch("/api/general/v0/settings/preferences", {
        method: "PUT",
        credentials: "same-origin",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ mcp_allowed_paths: [...paths, listing.path] }),
      })
      if (!saveResponse.ok) {
        const payload = await saveResponse.json().catch(() => null)
        throw new Error(payload?.detail ?? `${saveResponse.status} ${saveResponse.statusText}`)
      }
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
          <div className="flex min-w-0 items-center gap-2 rounded-md border bg-muted/20 px-3 py-2 text-xs">
            <FolderOpen className="size-4 shrink-0 text-muted-foreground" />
            <span className="truncate font-mono" title={listing?.path}>{listing?.path ?? <Trans>Local computer</Trans>}</span>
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
          </div>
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
          <Button type="button" onClick={() => void addFolder()} disabled={!listing || !listing.parent || loading || saving || Boolean(error)}>
            {saving && <Loader2 className="animate-spin" />}<Trans>Add folder</Trans>
          </Button>
        </DialogFooter>
      </DialogContent>
    </Dialog>
  )
}
