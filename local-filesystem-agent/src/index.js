import { randomUUID } from "node:crypto"
import { spawn } from "node:child_process"
import { createServer } from "node:http"
import fs from "node:fs/promises"
import path from "node:path"

const TOKEN = process.env.FILESYSTEM_COMPANION_TOKEN
const PORT = Number(process.env.FILESYSTEM_COMPANION_PORT || 8765)
const ALLOWED_ORIGINS = new Set(
  (process.env.FILESYSTEM_ALLOWED_ORIGINS || "http://localhost:5173,http://127.0.0.1:5173")
    .split(",")
    .map((origin) => origin.trim())
    .filter(Boolean),
)
const WORKSPACE_ROOT = "/workspace"
const MAX_BODY = 32 * 1024 * 1024

if (!TOKEN) {
  console.error("Set FILESYSTEM_COMPANION_TOKEN before starting the local filesystem agent.")
  process.exit(1)
}

async function bodyJson(request) {
  const chunks = []
  let size = 0
  for await (const chunk of request) {
    size += chunk.length
    if (size > MAX_BODY) throw Object.assign(new Error("Request is too large."), { status: 413 })
    chunks.push(chunk)
  }
  return JSON.parse(Buffer.concat(chunks).toString("utf8") || "{}")
}

function send(response, status, value, origin) {
  response.writeHead(status, {
    "Content-Type": "application/json; charset=utf-8",
    "Cache-Control": "no-store",
    ...(origin ? {
      "Access-Control-Allow-Origin": origin,
      "Access-Control-Allow-Methods": "GET, POST, OPTIONS",
      "Access-Control-Allow-Headers": "Content-Type",
      "Access-Control-Allow-Private-Network": "true",
      "Vary": "Origin",
    } : {}),
  })
  response.end(JSON.stringify(value))
}

function isAuthorized(request) {
  return request.headers.authorization === `Bearer ${TOKEN}`
}

function assertOrigin(request) {
  const origin = request.headers.origin
  if (origin && !ALLOWED_ORIGINS.has(origin)) {
    throw Object.assign(new Error("This website is not allowed to use the local filesystem agent."), { status: 403 })
  }
  return origin
}

function showNativePicker(kind) {
  if (process.platform !== "win32") {
    return Promise.reject(Object.assign(new Error("Native path selection is currently supported on Windows only."), { status: 501 }))
  }
  const script = kind === "folder"
    ? [
        "Add-Type -AssemblyName System.Windows.Forms",
        "$dialog = New-Object System.Windows.Forms.FolderBrowserDialog",
        "$dialog.Description = 'Select a folder to allow AskMe to access'",
        "if ($dialog.ShowDialog() -eq [System.Windows.Forms.DialogResult]::OK) { Write-Output $dialog.SelectedPath }",
      ].join("; ")
    : [
        "Add-Type -AssemblyName System.Windows.Forms",
        "$dialog = New-Object System.Windows.Forms.OpenFileDialog",
        "$dialog.Title = 'Select a file to allow AskMe to access'",
        "$dialog.CheckFileExists = $true",
        "if ($dialog.ShowDialog() -eq [System.Windows.Forms.DialogResult]::OK) { Write-Output $dialog.FileName }",
      ].join("; ")
  const encoded = Buffer.from(script, "utf16le").toString("base64")
  return new Promise((resolve, reject) => {
    const child = spawn("powershell.exe", ["-NoLogo", "-NoProfile", "-STA", "-EncodedCommand", encoded], {
      windowsHide: false,
      stdio: ["ignore", "pipe", "pipe"],
    })
    let stdout = ""
    let stderr = ""
    child.stdout.setEncoding("utf8").on("data", (chunk) => { stdout += chunk })
    child.stderr.setEncoding("utf8").on("data", (chunk) => { stderr += chunk })
    child.once("error", reject)
    child.once("close", (code) => {
      if (code !== 0) reject(new Error(stderr.trim() || "The Windows path picker failed."))
      else resolve(stdout.trim())
    })
  })
}

async function resolveForCheck(rawPath) {
  if (typeof rawPath !== "string" || !rawPath.trim()) {
    throw Object.assign(new Error("Every filesystem tool call must include a path."), { status: 400 })
  }
  let candidate = path.resolve(rawPath.trim())
  const suffix = []
  while (true) {
    try {
      const real = await fs.realpath(candidate)
      return path.resolve(real, ...suffix)
    } catch (error) {
      if (error.code !== "ENOENT" && error.code !== "ENOTDIR") throw error
      const parent = path.dirname(candidate)
      if (parent === candidate) throw error
      suffix.unshift(path.basename(candidate))
      candidate = parent
    }
  }
}

function within(candidate, root) {
  const relative = path.relative(root, candidate)
  return relative === "" || (!relative.startsWith(`..${path.sep}`) && relative !== ".." && !path.isAbsolute(relative))
}

async function normalizePaths(paths) {
  if (!Array.isArray(paths) || paths.length > 128) {
    throw Object.assign(new Error("Provide an array of no more than 128 paths."), { status: 400 })
  }
  const normalized = []
  const seen = new Set()
  for (const raw of paths) {
    if (typeof raw !== "string" || !raw.trim()) {
      throw Object.assign(new Error("Allowed paths must be non-empty strings."), { status: 400 })
    }
    let canonical
    try {
      canonical = await fs.realpath(raw.trim())
    } catch (error) {
      throw Object.assign(new Error(`Allowed path does not exist on this computer: ${raw}`), { status: 400, cause: error })
    }
    const info = await fs.stat(canonical)
    if (!info.isFile() && !info.isDirectory()) {
      throw Object.assign(new Error(`Path is not a file or folder: ${raw}`), { status: 400 })
    }
    if (path.parse(canonical).root.toLowerCase() === canonical.toLowerCase()) {
      throw Object.assign(new Error(`Root paths cannot be allowed: ${raw}`), { status: 400 })
    }
    const key = process.platform === "win32" ? canonical.toLowerCase() : canonical
    if (!seen.has(key)) {
      normalized.push(canonical)
      seen.add(key)
    }
  }
  return normalized
}

async function resolveWorkspaceTarget(paths, rawPath) {
  if (typeof rawPath !== "string" || !rawPath.trim()) {
    throw Object.assign(new Error("Filesystem operation requires a valid workspace path."), { status: 400 })
  }
  const virtualPath = path.posix.normalize(rawPath.trim().replaceAll("\\", "/"))
  if (virtualPath !== WORKSPACE_ROOT && !virtualPath.startsWith(`${WORKSPACE_ROOT}/`)) {
    throw Object.assign(new Error("Path is outside the filesystem workspace."), { status: 403 })
  }
  const relative = virtualPath.slice(WORKSPACE_ROOT.length).replace(/^\/+/, "")
  const parts = relative ? relative.split("/") : []
  if (parts.some((part) => !part || part === "." || part === "..")) {
    throw Object.assign(new Error("Filesystem path is not valid."), { status: 400 })
  }
  if (parts.length === 0) return { virtualPath: WORKSPACE_ROOT, kind: "workspace" }

  const match = /^grant-(\d+)$/.exec(parts[0])
  if (!match) throw Object.assign(new Error("Path is outside the allowed local paths."), { status: 403 })
  const index = Number(match[1])
  const allowed = await normalizePaths(paths)
  const grant = allowed[index]
  if (!grant) throw Object.assign(new Error("Local path grant is no longer available."), { status: 403 })
  const grantInfo = await fs.stat(grant)
  const tail = parts.slice(1)

  if (grantInfo.isFile()) {
    if (tail.length === 0) return { virtualPath, kind: "file-grant-root", grant, index }
    if (tail.length !== 1 || tail[0].toLowerCase() !== path.basename(grant).toLowerCase()) {
      throw Object.assign(new Error("Path is outside the allowed local paths."), { status: 403 })
    }
    return { virtualPath, kind: "file", grant, index, physicalPath: grant, grantRoot: path.dirname(grant) }
  }

  const physicalPath = path.join(grant, ...tail)
  const resolved = await resolveForCheck(physicalPath)
  if (!within(resolved, grant)) {
    throw Object.assign(new Error("Path is outside the allowed local paths."), { status: 403 })
  }
  return { virtualPath, kind: "directory-grant", grant, index, physicalPath, grantRoot: grant }
}

function workspaceEntry(name, virtualPath, info) {
  return {
    name,
    path: path.posix.normalize(virtualPath),
    is_dir: info.isDirectory(),
    size: info.isFile() ? info.size : null,
  }
}

async function workspaceStat(paths, rawPath) {
  const target = await resolveWorkspaceTarget(paths, rawPath)
  if (target.kind === "workspace" || target.kind === "file-grant-root") {
    return { name: path.posix.basename(target.virtualPath), path: target.virtualPath, is_dir: true, size: null }
  }
  const info = await fs.stat(target.physicalPath)
  return workspaceEntry(path.posix.basename(target.virtualPath), target.virtualPath, info)
}

async function workspaceList(paths, rawPath) {
  const target = await resolveWorkspaceTarget(paths, rawPath)
  if (target.kind === "workspace") {
    return {
      entries: (await normalizePaths(paths)).map((_, index) => ({
        name: `grant-${index}`,
        path: `${WORKSPACE_ROOT}/grant-${index}`,
        is_dir: true,
        size: null,
      })),
    }
  }
  if (target.kind === "file-grant-root") {
    const info = await fs.stat(target.grant)
    return {
      entries: [workspaceEntry(path.basename(target.grant), `${target.virtualPath}/${path.basename(target.grant)}`, info)],
    }
  }
  const info = await fs.stat(target.physicalPath)
  if (!info.isDirectory()) throw Object.assign(new Error("Not a directory."), { status: 400 })
  const names = await fs.readdir(target.physicalPath)
  const entries = []
  for (const name of names) {
    const childPath = path.join(target.physicalPath, name)
    try {
      const resolved = await resolveForCheck(childPath)
      if (!within(resolved, target.grantRoot)) continue
      const childInfo = await fs.stat(childPath)
      entries.push(workspaceEntry(name, path.posix.join(target.virtualPath, name), childInfo))
    } catch (error) {
      if (error.code === "ENOENT" || error.code === "ENOTDIR") continue
      if (error.status === 403) {
        // The entry name is safe to list, but the external symlink target is not traversed.
        entries.push({ name, path: path.posix.join(target.virtualPath, name), is_dir: false, size: null })
        continue
      }
      throw error
    }
  }
  return { entries }
}

async function workspaceRealpath(paths, rawPath) {
  const target = await resolveWorkspaceTarget(paths, rawPath)
  if (target.kind === "workspace" || target.kind === "file-grant-root") {
    return { path: target.virtualPath }
  }
  const resolved = await resolveForCheck(target.physicalPath)
  if (!within(resolved, target.grantRoot)) {
    throw Object.assign(new Error("Path is outside the allowed local paths."), { status: 403 })
  }
  if (target.kind === "file") return { path: target.virtualPath }
  const relative = path.relative(target.grantRoot, resolved).split(path.sep).join("/")
  return { path: path.posix.join(WORKSPACE_ROOT, `grant-${target.index}`, relative) }
}

async function workspaceRead(paths, rawPath) {
  const target = await resolveWorkspaceTarget(paths, rawPath)
  if (target.kind === "workspace" || target.kind === "file-grant-root") {
    throw Object.assign(new Error("Path is a directory."), { status: 400 })
  }
  const info = await fs.stat(target.physicalPath)
  if (!info.isFile()) throw Object.assign(new Error("Path is a directory."), { status: 400 })
  const data = await fs.readFile(target.physicalPath)
  return { content_base64: data.toString("base64") }
}

async function workspaceWrite(paths, rawPath, encoded) {
  const target = await resolveWorkspaceTarget(paths, rawPath)
  if (target.kind === "workspace" || target.kind === "file-grant-root") {
    throw Object.assign(new Error("A workspace directory cannot be overwritten."), { status: 400 })
  }
  const data = Buffer.from(encoded, "base64")
  if (data.length > MAX_BODY) throw Object.assign(new Error("File content is too large."), { status: 413 })
  const parent = path.dirname(target.physicalPath)
  const resolvedParent = await resolveForCheck(parent)
  if (!within(resolvedParent, target.grantRoot)) {
    throw Object.assign(new Error("Path is outside the allowed local paths."), { status: 403 })
  }
  await fs.mkdir(parent, { recursive: true })
  await fs.writeFile(target.physicalPath, data)
  return { written: true }
}

async function workspaceMkdir(paths, rawPath) {
  const target = await resolveWorkspaceTarget(paths, rawPath)
  if (target.kind !== "directory-grant") {
    throw Object.assign(new Error("Only a directory grant can create directories."), { status: 403 })
  }
  await fs.mkdir(target.physicalPath, { recursive: true })
  return { created: true }
}

async function workspaceRemove(paths, rawPath) {
  const target = await resolveWorkspaceTarget(paths, rawPath)
  if (target.kind !== "directory-grant" || target.physicalPath === target.grant) {
    throw Object.assign(new Error("Removing a granted path is not permitted."), { status: 403 })
  }
  await fs.rm(target.physicalPath, { recursive: true, force: false })
  return { removed: true }
}

async function handle(request, response) {
  let origin
  try {
    origin = assertOrigin(request)
    if (request.method === "OPTIONS") return send(response, 200, {}, origin)
    const url = new URL(request.url, `http://127.0.0.1:${PORT}`)
    if (url.pathname === "/health" && request.method === "GET") {
      return send(response, 200, { available: true, platform: process.platform }, origin)
    }
    if (url.pathname === "/pick" && request.method === "POST") {
      const body = await bodyJson(request)
      if (!["file", "folder"].includes(body.kind)) {
        return send(response, 400, { error: "Choose either a file or folder." }, origin)
      }
      const selectedPath = await showNativePicker(body.kind)
      return send(response, 200, { cancelled: !selectedPath, path: selectedPath || null }, origin)
    }
    if (!isAuthorized(request)) return send(response, 401, { error: "Local filesystem agent authentication failed." }, origin)
    const body = request.method === "POST" ? await bodyJson(request) : {}
    if (url.pathname === "/validate" && request.method === "POST") {
      return send(response, 200, { paths: await normalizePaths(body.paths) })
    }
    if (url.pathname.startsWith("/workspace/") && request.method === "POST") {
      const route = url.pathname.slice("/workspace/".length)
      if (route === "read") return send(response, 200, await workspaceRead(body.paths, body.path))
      if (route === "write") return send(response, 200, await workspaceWrite(body.paths, body.path, body.content_base64))
      if (route === "stat") return send(response, 200, await workspaceStat(body.paths, body.path))
      if (route === "list") return send(response, 200, await workspaceList(body.paths, body.path))
      if (route === "mkdir") return send(response, 200, await workspaceMkdir(body.paths, body.path))
      if (route === "remove") return send(response, 200, await workspaceRemove(body.paths, body.path))
      if (route === "exists") {
        try {
          await workspaceStat(body.paths, body.path)
          return send(response, 200, { exists: true })
        } catch (error) {
          if (error.code === "ENOENT" || error.code === "ENOTDIR") return send(response, 200, { exists: false })
          throw error
        }
      }
      if (route === "realpath") return send(response, 200, await workspaceRealpath(body.paths, body.path))
      return send(response, 404, { error: "Unknown workspace operation." }, origin)
    }
    return send(response, 404, { error: "Unknown local filesystem agent route." }, origin)
  } catch (error) {
    console.error(`[${randomUUID()}] ${error.stack || error}`)
    const status = error.status || (error.code === "ENOENT" ? 404 : error.code === "ENOTDIR" ? 400 : 500)
    const isWorkspaceOperation = new URL(request.url, `http://127.0.0.1:${PORT}`).pathname.startsWith("/workspace/")
    const message = error.status
      ? error.message
      : error.code === "ENOENT"
        ? "Path not found."
        : error.code === "ENOTDIR"
          ? "A parent path is not a directory."
          : isWorkspaceOperation
            ? "Filesystem operation failed."
            : error.message || "Local filesystem agent error."
    return send(response, status, { error: message }, origin)
  }
}

const server = createServer((request, response) => { void handle(request, response) })
server.listen(PORT, "0.0.0.0", () => {
  console.log(`AskMe local filesystem agent listening on port ${PORT}`)
})
