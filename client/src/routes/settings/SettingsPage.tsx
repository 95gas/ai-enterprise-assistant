import Navigation from "@/components/ui/custom/navigation"
import { ScrollArea } from "@/components/ui/scroll-area"
import { Route } from "@/lib/types/Route"
import { Trans } from "@lingui/react/macro"
import { useEffect, useState } from "react"
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from "@/components/ui/card"
import { Select, SelectContent, SelectItem, SelectTrigger, SelectValue } from "@/components/ui/select"
import { Button } from "@/components/ui/button"
import { Label } from "@/components/ui/label"
import { Dialog, DialogContent, DialogDescription, DialogFooter, DialogHeader, DialogTitle } from "@/components/ui/dialog"
import { toast } from "sonner"
import { t } from "@lingui/core/macro"
import { useLingui } from "@lingui/react/macro"
import { dynamicActivate } from "@/i18n"
import { Switch } from "@/components/ui/switch"
import { ArrowUp, FileText, Folder, FolderOpen, HardDrive, Loader2, Plus, Search, X } from "lucide-react"
import { Input } from "@/components/ui/input"
import { disconnectGoogleWorkspace, getGoogleWorkspaceStatus, saveUserPreferences, startGoogleWorkspaceOAuth, type GoogleWorkspaceStatus } from "@/api/googleWorkspace"
import useAuth from "@/lib/hooks/useAuth"

type Preferences = {
  ui_language?: "en" | "it" | "zh"
  google_workspace_enabled?: boolean
  mcp_allowed_paths?: string[]
}

type LocalPathEntry = {
  name: string
  path: string
  is_dir: boolean
  size: number | null
}

type LocalPathListing = {
  path: string
  parent: string | null
  entries: LocalPathEntry[]
}

type LocalAgentState = "checking" | "unavailable" | "available"

async function fetchPreferences(): Promise<Preferences> {
  const res = await fetch("/api/general/v0/settings/preferences", {
    credentials: "same-origin",
    headers: { "Content-Type": "application/json" },
  })
  if (!res.ok) throw new Error(`${res.status} ${res.statusText}`)
  return res.json()
}

async function savePreferences(prefs: Preferences): Promise<Preferences> {
  // Strip empty strings so the body matches the backend's exclude_none semantics.
  const body: Preferences = {}
  if (prefs.ui_language) body.ui_language = prefs.ui_language
  if (typeof prefs.google_workspace_enabled === "boolean") {
    body.google_workspace_enabled = prefs.google_workspace_enabled
  }
  if (Array.isArray(prefs.mcp_allowed_paths)) {
    body.mcp_allowed_paths = prefs.mcp_allowed_paths
  }
  const res = await fetch("/api/general/v0/settings/preferences", {
    method: "PUT",
    credentials: "same-origin",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(body),
  })
  if (!res.ok) {
    const err = await res.json().catch(() => null)
    throw new Error(err?.detail ?? err?.error?.message ?? `${res.status} ${res.statusText}`)
  }
  return res.json()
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

const LANGUAGES = [
  { id: "en" as const, label: "English" },
  { id: "it" as const, label: "Italiano" },
  { id: "zh" as const, label: "中文" },
]

function SettingsPage() {
  const { i18n } = useLingui()
  const { user } = useAuth()
  const filesystemAccess = Boolean(
    user?.groups?.includes("filesystem-access-enabled") || user?.groups?.includes("admin")
  )
  const [loading, setLoading] = useState(true)
  const [saving, setSaving] = useState(false)
  const [prefs, setPrefs] = useState<Preferences>({})
  const [pathInputs, setPathInputs] = useState<string[]>([""])
  const [filesystemAgentState, setFilesystemAgentState] = useState<LocalAgentState>("checking")
  const [pathPickerOpen, setPathPickerOpen] = useState(false)
  const [pathPickerListing, setPathPickerListing] = useState<LocalPathListing | null>(null)
  const [pathPickerLoading, setPathPickerLoading] = useState(false)
  const [pathPickerError, setPathPickerError] = useState<string | null>(null)
  const [pathPickerQuery, setPathPickerQuery] = useState("")
  const [workspace, setWorkspace] = useState<GoogleWorkspaceStatus>({ available: false, enabled: false, connected: false, google_email: null })
  const [workspaceBusy, setWorkspaceBusy] = useState(false)

  useEffect(() => {
    let cancelled = false
    fetchPreferences()
      .then((p) => {
        if (!cancelled) {
          setPrefs(p)
          setPathInputs([...(p.mcp_allowed_paths ?? []), ""])
        }
      })
      .catch((err) => {
        if (!cancelled) {
          console.error("Failed to load preferences", err)
          toast.error(t`Failed to load settings: ${err.message ?? err}`)
        }
      })
      .finally(() => {
        if (!cancelled) setLoading(false)
      })
    return () => {
      cancelled = true
    }
  }, [])

  useEffect(() => {
    const params = new URLSearchParams(window.location.search)
    if (params.get("google_workspace_connected") === "1") {
      toast.success(t`Google account connected`)
    }
    const error = params.get("google_workspace_error")
    if (error) {
      sessionStorage.removeItem("google-workspace-enable-turn")
      toast.error(error)
    }
    if (params.has("google_workspace_connected") || params.has("google_workspace_error")) {
      params.delete("google_workspace_connected")
      params.delete("google_workspace_error")
      const suffix = params.toString()
      window.history.replaceState({}, "", `${window.location.pathname}${suffix ? `?${suffix}` : ""}`)
    }
  }, [])

  useEffect(() => {
    let cancelled = false
    getGoogleWorkspaceStatus()
      .then((status) => { if (!cancelled) setWorkspace(status) })
      .catch((err) => {
        if (!cancelled) toast.error(t`Unable to load Google Workspace status: ${err.message ?? err}`)
      })
    return () => { cancelled = true }
  }, [])

  useEffect(() => {
    if (!filesystemAccess) return
    let cancelled = false
    setFilesystemAgentState("checking")
    fetch("http://127.0.0.1:8765/health", { cache: "no-store" })
      .then((response) => {
        if (!response.ok) throw new Error("Local agent unavailable")
        return response.json()
      })
      .then((status) => {
        if (cancelled) return
        setFilesystemAgentState(status.available === true ? "available" : "unavailable")
      })
      .catch(() => { if (!cancelled) setFilesystemAgentState("unavailable") })
    return () => { cancelled = true }
  }, [filesystemAccess])

  const onSave = async () => {
    setSaving(true)
    try {
      const allowedPaths = [...new Set(pathInputs.map((path) => path.trim()).filter(Boolean))]
      const saved = await savePreferences({ ...prefs, mcp_allowed_paths: allowedPaths })
      setPrefs(saved)
      setPathInputs([...(saved.mcp_allowed_paths ?? []), ""])
      // Persist the language client-side too so the i18n provider picks
      // it up on next reload (the backend's `ui_language` is the source
      // of truth across devices; localStorage is the fast read on boot).
      if (saved.ui_language) {
        localStorage.setItem("vite-ui-locale", saved.ui_language)
        await dynamicActivate(saved.ui_language)
      }
      toast.success(t`Settings saved`)
    } catch (err) {
      toast.error(t`Failed to save: ${(err as Error).message}`)
    } finally {
      setSaving(false)
    }
  }

  const openPathPicker = async () => {
    setPathPickerOpen(true)
    setPathPickerListing(null)
    setPathPickerError(null)
    setPathPickerQuery("")
    setPathPickerLoading(true)
    try {
      setPathPickerListing(await browseLocalPaths())
    } catch (err) {
      setPathPickerError((err as Error).message)
    } finally {
      setPathPickerLoading(false)
    }
  }

  const navigatePathPicker = async (path: string) => {
    setPathPickerLoading(true)
    setPathPickerError(null)
    setPathPickerQuery("")
    try {
      setPathPickerListing(await browseLocalPaths(path))
    } catch (err) {
      setPathPickerError((err as Error).message)
    } finally {
      setPathPickerLoading(false)
    }
  }

  const selectAllowedPath = (path: string) => {
    const paths = pathInputs.map((item) => item.trim()).filter(Boolean)
    if (paths.includes(path)) {
      toast.error(t`That path is already in the allowed list`)
      return
    }
    setPathInputs([...paths, path, ""])
    setPathPickerOpen(false)
  }

  const updatePathInput = (index: number, value: string) => {
    setPathInputs((current) => {
      const next = [...current]
      next[index] = value
      if (value.trim() && index === next.length - 1) next.push("")
      return next
    })
  }

  const removePathInput = (index: number) => {
    setPathInputs((current) => {
      const next = current.filter((_, itemIndex) => itemIndex !== index)
      return next.length > 0 ? next : [""]
    })
  }

  const onWorkspaceToggle = async (enabled: boolean) => {
    setWorkspaceBusy(true)
    try {
      const saved = await saveUserPreferences({ google_workspace_enabled: enabled })
      setPrefs((current) => ({ ...current, ...saved }))
      setWorkspace((current) => ({ ...current, enabled }))
    } catch (err) {
      toast.error(t`Unable to update Google Workspace: ${(err as Error).message}`)
    } finally {
      setWorkspaceBusy(false)
    }
  }

  const onDisconnect = async () => {
    setWorkspaceBusy(true)
    try {
      await disconnectGoogleWorkspace()
      setWorkspace((current) => ({ ...current, connected: false, google_email: null }))
      toast.success(t`Google account disconnected`)
    } catch (err) {
      toast.error(t`Unable to disconnect Google account: ${(err as Error).message}`)
    } finally {
      setWorkspaceBusy(false)
    }
  }

  return (
    <div className="w-full flex flex-col h-screen">
      <Navigation />
      <main className="h-full overflow-hidden">
        <ScrollArea className="w-full h-full">
          <div className="w-full flex justify-center">
            <div className="max-w-[48rem] w-full p-4 grid gap-4">
              <Card className="mt-20">
                <CardHeader>
                  <CardTitle>
                    <Trans>Settings</Trans>
                  </CardTitle>
                  <CardDescription>
                    <Trans>
                      User-controlled preferences. Saved server-side under your account so they
                      follow you across devices.
                    </Trans>
                  </CardDescription>
                </CardHeader>
                <CardContent className="grid gap-6">
                  {loading ? (
                    <p className="text-sm text-muted-foreground">
                      <Trans>Loading…</Trans>
                    </p>
                  ) : (
                    <>
                      <div className="grid gap-2">
                        <Label>
                          <Trans>UI language</Trans>
                        </Label>
                        <Select
                          value={prefs.ui_language ?? i18n.locale}
                          onValueChange={(value) =>
                            setPrefs({ ...prefs, ui_language: value as Preferences["ui_language"] })
                          }
                        >
                          <SelectTrigger className="w-64">
                            <SelectValue placeholder={t`Select language`} />
                          </SelectTrigger>
                          <SelectContent>
                            {LANGUAGES.map((l) => (
                              <SelectItem key={l.id} value={l.id}>
                                {l.label}
                              </SelectItem>
                            ))}
                          </SelectContent>
                        </Select>
                      </div>

                      {filesystemAccess ? <section className="grid gap-3" aria-labelledby="allowed-paths-title">
                        <div className="grid gap-1">
                          <Label id="allowed-paths-title"><Trans>Allowed Local Folders &amp; Files</Trans></Label>
                          <p className="text-sm text-muted-foreground">
                            <Trans>The AI Assistant can only access paths in this list. Enter absolute paths beneath the local agent's mounted folder; the agent validates each grant before access.</Trans>
                          </p>
                          {filesystemAgentState === "checking" && (
                            <p className="text-sm text-muted-foreground" role="status">
                              <Trans>Checking local filesystem agent…</Trans>
                            </p>
                          )}
                          {filesystemAgentState === "unavailable" && (
                            <p className="text-sm text-amber-600" role="status">
                              <Trans>Local filesystem agent not detected. Start its Docker container on the computer that owns these files.</Trans>
                            </p>
                          )}
                          {filesystemAgentState === "available" && (
                            <p className="text-sm text-emerald-600" role="status">
                              <Trans>Local filesystem agent detected. The assistant can use it when an agent for your account is connected.</Trans>
                            </p>
                          )}
                        </div>
                        <div className="grid gap-2">
                          {pathInputs.map((path, index) => (
                            <div key={index} className="flex min-w-0 items-center gap-2">
                              <Input
                                value={path}
                                onChange={(event) => updatePathInput(index, event.target.value)}
                                placeholder={t`Enter an absolute path`}
                                aria-label={t`Allowed path ${index + 1}`}
                                className="min-w-0"
                              />
                              {path.trim() && (
                                <Button
                                  type="button"
                                  variant="ghost"
                                  size="icon"
                                  className="size-10 shrink-0"
                                  aria-label={t`Remove path`}
                                  title={t`Remove path`}
                                  onClick={() => removePathInput(index)}
                                >
                                  <X className="size-4" aria-hidden="true" />
                                </Button>
                              )}
                              {index === pathInputs.length - 1 && (
                                <Button
                                  type="button"
                                  variant="outline"
                                  size="icon"
                                  className="size-10 shrink-0"
                                  aria-label={t`Select folder or file`}
                                  title={t`Select folder or file`}
                                  onClick={() => void openPathPicker()}
                                >
                                  <Plus className="h-4 w-4" aria-hidden="true" />
                                </Button>
                              )}
                            </div>
                          ))}
                        </div>
                      </section> : (
                        <p className="rounded-md border border-dashed px-3 py-4 text-sm text-muted-foreground" role="status">
                          <Trans>Local filesystem access is not enabled for your account. Ask an administrator to grant filesystem-access-enabled.</Trans>
                        </p>
                      )}

                      {filesystemAccess && <Dialog open={pathPickerOpen} onOpenChange={setPathPickerOpen}>
                        <DialogContent className="flex h-[min(42rem,calc(100vh-2rem))] max-h-[calc(100vh-2rem)] flex-col gap-0 overflow-hidden p-0 sm:max-w-4xl">
                          <DialogHeader className="border-b px-6 py-5 pr-12">
                            <DialogTitle className="flex items-center gap-2 text-base">
                              <FolderOpen className="size-5 text-primary" aria-hidden="true" />
                              <Trans>Select a local folder or file</Trans>
                            </DialogTitle>
                            <DialogDescription>
                              <Trans>Choose a folder or file to make it available to the assistant.</Trans>
                            </DialogDescription>
                          </DialogHeader>

                          <div className="flex min-h-0 flex-1 flex-col">
                            <div className="flex items-center gap-2 border-b bg-muted/20 px-4 py-3">
                              <Button
                                type="button"
                                variant="outline"
                                size="icon"
                                className="size-9 shrink-0"
                                aria-label={t`Go up one folder`}
                                title={t`Go up one folder`}
                                disabled={!pathPickerListing?.parent || pathPickerLoading}
                                onClick={() => pathPickerListing?.parent && void navigatePathPicker(pathPickerListing.parent)}
                              >
                                <ArrowUp className="size-4" aria-hidden="true" />
                              </Button>
                              <div className="flex min-w-0 flex-1 items-center gap-2 rounded-md border bg-background px-3 py-2">
                                <HardDrive className="size-4 shrink-0 text-muted-foreground" aria-hidden="true" />
                                <span className="truncate font-mono text-xs sm:text-sm" title={pathPickerListing?.path}>
                                  {pathPickerListing?.path ?? <Trans>Connecting to local computer…</Trans>}
                                </span>
                              </div>
                              <div className="relative hidden w-52 shrink-0 sm:block">
                                <Search className="absolute left-2.5 top-1/2 size-4 -translate-y-1/2 text-muted-foreground" aria-hidden="true" />
                                <Input
                                  value={pathPickerQuery}
                                  onChange={(event) => setPathPickerQuery(event.target.value)}
                                  placeholder={t`Search this folder`}
                                  aria-label={t`Search this folder`}
                                  className="h-9 pl-8"
                                  disabled={!pathPickerListing || pathPickerLoading}
                                />
                              </div>
                            </div>

                            <div className="flex min-h-0 flex-1">
                              <aside className="hidden w-52 shrink-0 border-r bg-muted/10 p-3 sm:block">
                                <p className="px-2 pb-2 text-xs font-semibold uppercase tracking-wide text-muted-foreground">
                                  <Trans>Browse</Trans>
                                </p>
                                <div className="flex items-center gap-2 rounded-md bg-accent px-2.5 py-2 text-sm font-medium text-accent-foreground">
                                  <HardDrive className="size-4 shrink-0" aria-hidden="true" />
                                  <span className="truncate"><Trans>This computer</Trans></span>
                                </div>
                                <div className="mt-4 rounded-md border bg-background p-3">
                                  <p className="text-xs font-medium"><Trans>Allowed locations</Trans></p>
                                  <p className="mt-1 text-xs text-muted-foreground">
                                    <Trans>{(prefs.mcp_allowed_paths ?? []).length} paths currently shared</Trans>
                                  </p>
                                </div>
                              </aside>

                              <div className="flex min-h-0 min-w-0 flex-1 flex-col">
                                <div className="grid grid-cols-[minmax(0,1fr)_5rem_5rem] items-center gap-3 border-b px-4 py-2 text-xs font-medium text-muted-foreground sm:grid-cols-[minmax(0,1fr)_8rem_6rem]">
                                  <span><Trans>Name</Trans></span>
                                  <span className="hidden sm:block"><Trans>Type</Trans></span>
                                  <span className="text-right"><Trans>Size</Trans></span>
                                </div>
                                <div className="min-h-64 flex-1 overflow-y-auto p-2" aria-live="polite">
                                  {pathPickerLoading ? (
                                    <div className="flex min-h-64 items-center justify-center gap-2 text-sm text-muted-foreground" role="status">
                                      <Loader2 className="size-4 animate-spin" aria-hidden="true" />
                                      <Trans>Loading folders and files…</Trans>
                                    </div>
                                  ) : pathPickerError ? (
                                    <p className="m-2 rounded-md border border-destructive/40 px-3 py-4 text-sm text-destructive" role="alert">
                                      {pathPickerError}
                                    </p>
                                  ) : pathPickerListing ? (() => {
                                    const visibleEntries = pathPickerListing.entries
                                      .filter((entry) => entry.name.toLowerCase().includes(pathPickerQuery.trim().toLowerCase()))
                                      .sort((a, b) => Number(b.is_dir) - Number(a.is_dir) || a.name.localeCompare(b.name))
                                    if (visibleEntries.length === 0) {
                                      return (
                                        <p className="flex min-h-64 items-center justify-center px-4 text-center text-sm text-muted-foreground">
                                          {pathPickerListing.entries.length === 0
                                            ? <Trans>This folder is empty.</Trans>
                                            : <Trans>No files match your search.</Trans>}
                                        </p>
                                      )
                                    }
                                    return (
                                      <ul className="grid gap-0.5">
                                        {visibleEntries.map((entry) => (
                                          <li key={entry.path} className="group grid grid-cols-[minmax(0,1fr)_5rem_5rem] items-center gap-3 rounded-md px-2 sm:grid-cols-[minmax(0,1fr)_8rem_6rem] hover:bg-accent/70">
                                            <button
                                              type="button"
                                              className="flex min-w-0 items-center gap-2.5 rounded-sm py-2 text-left text-sm focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring"
                                              onClick={() => entry.is_dir
                                                ? void navigatePathPicker(entry.path)
                                                : selectAllowedPath(entry.path)}
                                              title={entry.path}
                                            >
                                              {entry.is_dir
                                                ? <Folder className="size-5 shrink-0 fill-amber-400/20 text-amber-600 dark:text-amber-400" aria-hidden="true" />
                                                : <FileText className="size-5 shrink-0 text-muted-foreground" aria-hidden="true" />}
                                              <span className="truncate">{entry.name}</span>
                                            </button>
                                            <span className="hidden truncate text-xs text-muted-foreground sm:block">
                                              {entry.is_dir
                                                ? <Trans>Folder</Trans>
                                                : entry.name.includes(".") ? entry.name.split(".").pop()?.toUpperCase() : <Trans>File</Trans>}
                                            </span>
                                            <span className="text-right text-xs text-muted-foreground">
                                              {entry.is_dir || entry.size == null
                                                ? "—"
                                                : entry.size < 1024
                                                  ? `${entry.size} B`
                                                  : entry.size < 1024 * 1024
                                                    ? `${(entry.size / 1024).toFixed(1)} KB`
                                                    : `${(entry.size / (1024 * 1024)).toFixed(1)} MB`}
                                            </span>
                                          </li>
                                        ))}
                                      </ul>
                                    )
                                  })() : (
                                    <div className="flex min-h-64 items-center justify-center text-sm text-muted-foreground">
                                      <Trans>Connecting to local computer…</Trans>
                                    </div>
                                  )}
                                </div>
                                <div className="flex flex-wrap items-center justify-between gap-3 border-t bg-muted/20 px-4 py-3">
                                  <p className="min-w-0 truncate text-xs text-muted-foreground" title={pathPickerListing?.path}>
                                    {pathPickerListing
                                      ? <><Trans>Current folder:</Trans> <span className="font-mono">{pathPickerListing.path}</span></>
                                      : <Trans>Choose a location to continue.</Trans>}
                                  </p>
                                  <DialogFooter className="shrink-0 flex-row space-x-2 space-y-0">
                                    <Button type="button" variant="outline" size="sm" onClick={() => setPathPickerOpen(false)}>
                                      <Trans>Cancel</Trans>
                                    </Button>
                                    <Button
                                      type="button"
                                      size="sm"
                                      disabled={!pathPickerListing || pathPickerListing.parent === null || pathPickerLoading || Boolean(pathPickerError)}
                                      onClick={() => pathPickerListing && selectAllowedPath(pathPickerListing.path)}
                                    >
                                      <Trans>Select folder</Trans>
                                    </Button>
                                  </DialogFooter>
                                </div>
                              </div>
                            </div>
                          </div>
                        </DialogContent>
                      </Dialog>}

                      <div className="flex gap-2">
                        <Button onClick={onSave} disabled={saving}>
                          {saving ? <Trans>Saving…</Trans> : <Trans>Save</Trans>}
                        </Button>
                      </div>
                    </>
                  )}
                </CardContent>
              </Card>
              <Card>
                <CardHeader>
                  <CardTitle><Trans>Google Workspace Integration</Trans></CardTitle>
                  <CardDescription>
                    <Trans>Connect your account to let AskMe use Gmail, Drive, Calendar, and other Workspace services. Email content reads and all changes require your approval.</Trans>
                  </CardDescription>
                </CardHeader>
                <CardContent className="grid gap-5">
                  <div className="flex items-center justify-between gap-4">
                    <Label htmlFor="google-workspace-enabled" className="leading-relaxed">
                      <Trans>Enable Google Workspace (Gmail, Drive, Calendar)</Trans>
                    </Label>
                    <Switch
                      id="google-workspace-enabled"
                      checked={workspace.enabled}
                      disabled={!workspace.available || workspaceBusy}
                      onCheckedChange={(checked) => void onWorkspaceToggle(checked)}
                    />
                  </div>
                  <div className="flex flex-wrap items-center justify-between gap-3 rounded-lg border bg-muted/30 px-4 py-3">
                    {workspace.connected ? (
                      <div className="flex items-center gap-3 text-sm">
                        <span className="flex size-8 items-center justify-center rounded-full bg-background text-lg font-bold text-blue-600" aria-hidden="true">G</span>
                        <span><Trans>Connected as:</Trans> <strong>{workspace.google_email}</strong></span>
                      </div>
                    ) : (
                      <span className="text-sm text-muted-foreground">
                        {workspace.available ? <Trans>No Google account connected.</Trans> : <Trans>Google Workspace is not configured by your administrator.</Trans>}
                      </span>
                    )}
                    {workspace.connected ? (
                      <Button variant="outline" onClick={() => void onDisconnect()} disabled={workspaceBusy}>
                        <Trans>Disconnect Account</Trans>
                      </Button>
                    ) : (
                      <Button
                        disabled={!workspace.available || !workspace.enabled || workspaceBusy}
                        onClick={() => void startGoogleWorkspaceOAuth("/settings").catch((err) => toast.error(t`Unable to connect Google account: ${err.message ?? err}`))}
                      >
                        <Trans>Connect Google Account</Trans>
                      </Button>
                    )}
                  </div>
                  {!workspace.enabled && workspace.available && (
                    <p className="text-xs text-muted-foreground"><Trans>Enable the integration above before connecting an account.</Trans></p>
                  )}
                </CardContent>
              </Card>
            </div>
          </div>
        </ScrollArea>
      </main>
    </div>
  )
}

const SettingsRoute: Route = {
  path: "settings",
  element: <SettingsPage />,
  handle: {
    getPageName: () => <Trans>Settings</Trans>,
  },
}

export default SettingsRoute
