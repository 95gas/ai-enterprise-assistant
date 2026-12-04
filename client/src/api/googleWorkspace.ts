export type GoogleWorkspaceStatus = {
  available: boolean
  enabled: boolean
  connected: boolean
  google_email: string | null
}

export type UserPreferences = {
  ui_language?: "en" | "it" | "zh"
  google_workspace_enabled?: boolean
}

async function readError(response: Response): Promise<string> {
  const payload = await response.json().catch(() => null)
  return payload?.detail ?? payload?.error?.message ?? `${response.status} ${response.statusText}`
}

export async function getGoogleWorkspaceStatus(): Promise<GoogleWorkspaceStatus> {
  const response = await fetch("/api/general/v0/settings/google-workspace", {
    credentials: "same-origin",
  })
  if (!response.ok) throw new Error(await readError(response))
  return response.json()
}

export async function saveUserPreferences(prefs: UserPreferences): Promise<UserPreferences> {
  const response = await fetch("/api/general/v0/settings/preferences", {
    method: "PUT",
    credentials: "same-origin",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(prefs),
  })
  if (!response.ok) throw new Error(await readError(response))
  return response.json()
}

export async function startGoogleWorkspaceOAuth(returnTo = "/settings"): Promise<void> {
  const response = await fetch("/api/general/v0/settings/google-workspace/oauth/start", {
    method: "POST",
    credentials: "same-origin",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ return_to: returnTo }),
  })
  if (!response.ok) throw new Error(await readError(response))
  const payload = await response.json()
  if (typeof payload.authorization_url !== "string") {
    throw new Error("The Google sign-in URL was missing.")
  }
  window.location.assign(payload.authorization_url)
}

export async function disconnectGoogleWorkspace(): Promise<void> {
  const response = await fetch("/api/general/v0/settings/google-workspace", {
    method: "DELETE",
    credentials: "same-origin",
  })
  if (!response.ok) throw new Error(await readError(response))
}
