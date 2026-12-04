import { useState } from "react"
import { Check, Eye, ShieldAlert, X } from "lucide-react"
import { Button } from "@/components/ui/button"
import { Card } from "@/components/ui/card"

export type PendingChatApproval = {
  approvalId: string
  toolName: string
  arguments: Record<string, unknown>
  resolve: (approved: boolean) => void
}

function safePreview(value: unknown, depth = 0): unknown {
  if (depth > 4) return "[nested content omitted]"
  if (Array.isArray(value)) return value.slice(0, 12).map((item) => safePreview(item, depth + 1))
  if (value && typeof value === "object") {
    return Object.fromEntries(
      Object.entries(value as Record<string, unknown>)
        .slice(0, 30)
        .map(([key, item]) => [
          key,
          /token|secret|password|authorization|credential/i.test(key)
            ? "[hidden]"
            : safePreview(item, depth + 1),
        ]),
    )
  }
  if (typeof value === "string") {
    return value.length > 1200 ? `${value.slice(0, 1200)}… [truncated]` : value
  }
  return value
}

function getCategory(toolName: string): { label: string; icon: typeof ShieldAlert; tone: string } {
  const name = toolName.toLowerCase()
  if (name.startsWith("gmail") && /get|read|fetch|download/.test(name)) {
    return { label: "Read email", icon: Eye, tone: "border-sky-500/40" }
  }
  if (/(send|draft|gmail)/.test(name)) {
    return { label: "Email action", icon: ShieldAlert, tone: "border-amber-500/40" }
  }
  if (/(drive|file|folder)/.test(name)) {
    return { label: "Drive action", icon: ShieldAlert, tone: "border-amber-500/40" }
  }
  return { label: "Workspace action", icon: ShieldAlert, tone: "border-amber-500/40" }
}

export default function ChatApprovalCard({ approval }: { approval: PendingChatApproval }) {
  const [deciding, setDeciding] = useState(false)
  const category = getCategory(approval.toolName)
  const Icon = category.icon
  const decide = (approved: boolean) => {
    if (deciding) return
    setDeciding(true)
    approval.resolve(approved)
  }
  return (
    <Card className={`ml-10 max-w-2xl space-y-3 border ${category.tone} bg-card p-4`}>
      <div className="flex items-start gap-3">
        <Icon className="mt-0.5 size-4 shrink-0 text-primary" aria-hidden="true" />
        <div className="min-w-0 flex-1">
          <p className="font-medium">Approval required · {category.label}</p>
          <p className="break-all text-sm text-muted-foreground">{approval.toolName}</p>
        </div>
      </div>
      <pre className="max-h-64 overflow-auto whitespace-pre-wrap break-words rounded-md border bg-background/70 p-3 text-xs">
        {JSON.stringify(safePreview(approval.arguments), null, 2) || "No parameters"}
      </pre>
      <div className="flex justify-end gap-2">
        <Button type="button" variant="outline" size="sm" disabled={deciding} onClick={() => decide(false)}>
          <X className="mr-1 size-4" /> Deny
        </Button>
        <Button type="button" size="sm" disabled={deciding} onClick={() => decide(true)}>
          <Check className="mr-1 size-4" /> Approve
        </Button>
      </div>
    </Card>
  )
}
