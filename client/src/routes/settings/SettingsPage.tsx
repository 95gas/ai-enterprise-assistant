import Navigation from "@/components/ui/custom/navigation"
import { ScrollArea } from "@/components/ui/scroll-area"
import { Route } from "@/lib/types/Route"
import { Trans } from "@lingui/react/macro"
import { useEffect, useState } from "react"
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from "@/components/ui/card"
import { Select, SelectContent, SelectItem, SelectTrigger, SelectValue } from "@/components/ui/select"
import { Button } from "@/components/ui/button"
import { Label } from "@/components/ui/label"
import { toast } from "sonner"
import { t } from "@lingui/core/macro"
import { useLingui } from "@lingui/react/macro"
import { dynamicActivate } from "@/i18n"
import { Switch } from "@/components/ui/switch"
import { Input } from "@/components/ui/input"
import { FileText, Folder, X } from "lucide-react"
import { disconnectGoogleWorkspace, getGoogleWorkspaceStatus, saveUserPreferences, startGoogleWorkspaceOAuth, type GoogleWorkspaceStatus } from "@/api/googleWorkspace"

type Preferences = {
  ui_language?: "en" | "it" | "zh"
  google_workspace_enabled?: boolean
  mcp_allowed_paths?: string[]
}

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

const LANGUAGES = [
  { id: "en" as const, label: "English" },
  { id: "it" as const, label: "Italiano" },
  { id: "zh" as const, label: "中文" },
]

function SettingsPage() {
  const { i18n } = useLingui()
  const [loading, setLoading] = useState(true)
  const [saving, setSaving] = useState(false)
  const [prefs, setPrefs] = useState<Preferences>({})
  const [pathInput, setPathInput] = useState("")
  const [pathPickerBusy, setPathPickerBusy] = useState<"file" | "folder" | null>(null)
  const [filesystemAgentAvailable, setFilesystemAgentAvailable] = useState<boolean | null>(null)
  const [workspace, setWorkspace] = useState<GoogleWorkspaceStatus>({ available: false, enabled: false, connected: false, google_email: null })
  const [workspaceBusy, setWorkspaceBusy] = useState(false)

  useEffect(() => {
    let cancelled = false
    fetchPreferences()
      .then((p) => {
        if (!cancelled) setPrefs(p)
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
    let cancelled = false
    fetch("http://127.0.0.1:8765/health")
      .then((response) => {
        if (!response.ok) throw new Error("Local agent unavailable")
        return response.json()
      })
      .then(() => { if (!cancelled) setFilesystemAgentAvailable(true) })
      .catch(() => { if (!cancelled) setFilesystemAgentAvailable(false) })
    return () => { cancelled = true }
  }, [])

  const onSave = async () => {
    setSaving(true)
    try {
      const saved = await savePreferences(prefs)
      setPrefs(saved)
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

  const addAllowedPath = () => {
    const path = pathInput.trim()
    if (!path) return
    const paths = prefs.mcp_allowed_paths ?? []
    if (paths.includes(path)) {
      toast.error(t`That path is already in the allowed list`)
      return
    }
    setPrefs({ ...prefs, mcp_allowed_paths: [...paths, path] })
    setPathInput("")
  }

  const chooseAllowedPath = async (kind: "file" | "folder") => {
    setPathPickerBusy(kind)
    try {
      const response = await fetch("http://127.0.0.1:8765/pick", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ kind }),
      })
      const result = await response.json().catch(() => null)
      if (!response.ok) {
        throw new Error(result?.error ?? `${response.status} ${response.statusText}`)
      }
      if (result?.path) {
        setFilesystemAgentAvailable(true)
        const selectedPath = result.path as string
        setPrefs((current) => {
          const paths = current.mcp_allowed_paths ?? []
          if (paths.includes(selectedPath)) {
            toast.info(t`That path is already in the allowed list`)
            return current
          }
          return { ...current, mcp_allowed_paths: [...paths, selectedPath] }
        })
      }
    } catch (error) {
      setFilesystemAgentAvailable(false)
      toast.error(t`Unable to open the local path picker: ${(error as Error).message}. Start the AskMe local filesystem agent and try again.`)
    } finally {
      setPathPickerBusy(null)
    }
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

                      <section className="grid gap-3" aria-labelledby="allowed-paths-title">
                        <div className="grid gap-1">
                          <Label id="allowed-paths-title"><Trans>Allowed Local Folders &amp; Files</Trans></Label>
                          <p className="text-sm text-muted-foreground">
                            <Trans>The AI Assistant can only access paths in this list. Choose a path on this computer or enter one manually. File and folder selection requires the AskMe local filesystem agent.</Trans>
                          </p>
                          {filesystemAgentAvailable === false && (
                            <p className="text-sm text-amber-600" role="status">
                              <Trans>Local filesystem agent not detected. Start it on this computer to use the file and folder picker and save local paths.</Trans>
                            </p>
                          )}
                          {filesystemAgentAvailable === true && (
                            <p className="text-sm text-emerald-600" role="status">
                              <Trans>Local filesystem agent connected.</Trans>
                            </p>
                          )}
                        </div>
                        <div className="flex flex-wrap gap-2">
                          <Button type="button" variant="outline" onClick={() => void chooseAllowedPath("folder")} disabled={pathPickerBusy !== null}>
                            {pathPickerBusy === "folder" ? <Trans>Opening…</Trans> : <Trans>Choose folder…</Trans>}
                          </Button>
                          <Button type="button" variant="outline" onClick={() => void chooseAllowedPath("file")} disabled={pathPickerBusy !== null}>
                            {pathPickerBusy === "file" ? <Trans>Opening…</Trans> : <Trans>Choose file…</Trans>}
                          </Button>
                        </div>
                        <div className="flex flex-col gap-2 sm:flex-row">
                          <Input
                            value={pathInput}
                            placeholder={String.raw`/Users/name/Documents/project or C:\Users\name\notes.txt`}
                            aria-label={t`Local folder or file path`}
                            onChange={(event) => setPathInput(event.target.value)}
                            onKeyDown={(event) => {
                              if (event.key === "Enter") {
                                event.preventDefault()
                                addAllowedPath()
                              }
                            }}
                          />
                          <Button type="button" variant="outline" onClick={addAllowedPath} disabled={!pathInput.trim()}>
                            <Trans>Add</Trans>
                          </Button>
                        </div>
                        {(prefs.mcp_allowed_paths ?? []).length > 0 ? (
                          <ul className="grid gap-2">
                            {(prefs.mcp_allowed_paths ?? []).map((path) => {
                              const isFile = /\.[^\\/.]+$/.test(path)
                              const PathIcon = isFile ? FileText : Folder
                              return (
                                <li key={path} className="flex min-w-0 items-center gap-3 rounded-md border bg-muted/30 px-3 py-2">
                                  <PathIcon className="size-4 shrink-0 text-muted-foreground" aria-hidden="true" />
                                  <span className="min-w-0 flex-1 break-all text-sm">{path}</span>
                                  <Button
                                    type="button"
                                    variant="ghost"
                                    size="icon"
                                    className="size-8 shrink-0"
                                    aria-label={t`Remove ${path}`}
                                    title={t`Remove path`}
                                    onClick={() => setPrefs({
                                      ...prefs,
                                      mcp_allowed_paths: (prefs.mcp_allowed_paths ?? []).filter((item) => item !== path),
                                    })}
                                  >
                                    <X className="size-4" aria-hidden="true" />
                                  </Button>
                                </li>
                              )
                            })}
                          </ul>
                        ) : (
                          <p className="rounded-md border border-dashed px-3 py-4 text-sm text-muted-foreground">
                            <Trans>No local paths allowed yet.</Trans>
                          </p>
                        )}
                      </section>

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
