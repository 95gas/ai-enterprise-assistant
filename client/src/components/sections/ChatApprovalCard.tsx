import { useState } from "react"
import { Check, Eye, ShieldAlert, X } from "lucide-react"
import { Button } from "@/components/ui/button"
import { Card } from "@/components/ui/card"
import type { ChatApprovalChoice } from "@/api/chat"

export type PendingChatApproval = {
  approvalId: string
  toolName: string
  arguments: Record<string, unknown>
  targetPath?: string
  preview?: unknown
  resolve: (choice: ChatApprovalChoice) => void
}

type ApprovalCopy = {
  title: string
  summary: string
  icon: typeof ShieldAlert
  tone: string
}

function firstText(...values: unknown[]): string | undefined {
  return values.find((value): value is string => typeof value === "string" && value.trim().length > 0)?.trim()
}

function shortText(value: string, maxLength = 360): string {
  return value.length > maxLength ? `${value.slice(0, maxLength).trimEnd()}…` : value
}

function getApprovalCopy(approval: PendingChatApproval): ApprovalCopy {
  const tool = approval.toolName.toLowerCase()
  if (tool === "run_code_agent") {
    return {
      title: "Run Python to complete your request",
      summary: "This runs in a temporary, restricted environment. It does not directly change files on your computer.",
      icon: ShieldAlert,
      tone: "border-amber-500/40",
    }
  }
  if (["write_file", "edit_file", "create_directory", "move_file"].includes(tool)) {
    const title = tool === "write_file" ? "Create or replace a file"
      : tool === "edit_file" ? "Make changes to a file"
        : tool === "create_directory" ? "Create a folder" : "Move a file or folder"
    return {
      title,
      summary: "Review the location and proposed content before allowing this change.",
      icon: ShieldAlert,
      tone: "border-amber-500/40",
    }
  }
  if (/send|email|gmail/.test(tool)) {
    const isEmailRead = /(^|_)(search|read|get|fetch|list|retrieve|download)(_|$)/.test(tool)
    return {
      title: isEmailRead ? "Read an email" : "Send or update an email",
      summary: isEmailRead
        ? "This action reads messages from your connected email account."
        : "This action may send a message using your connected email account.",
      icon: ShieldAlert,
      tone: "border-amber-500/40",
    }
  }
  if (/drive|file|folder/.test(tool)) {
    return {
      title: "Make a change in your files",
      summary: "Review the item and proposed change before allowing this action.",
      icon: ShieldAlert,
      tone: "border-amber-500/40",
    }
  }
  return {
    title: "Allow this action?",
    summary: "The assistant wants to make a change using one of your connected tools.",
    icon: Eye,
    tone: "border-amber-500/40",
  }
}

function getDetails(approval: PendingChatApproval): Array<[string, string]> {
  const args = approval.arguments
  const details: Array<[string, string]> = []
  const request = firstText(args.request_summary)
  if (request) details.push(["Your request", shortText(request)])

  const path = approval.targetPath || firstText(args.path, args.destination, args.source)
  if (path) details.push(["File or folder", path])

  const recipient = firstText(args.to, args.recipient, args.email)
  if (recipient && /email|gmail|send|reply|forward/.test(approval.toolName.toLowerCase())) {
    details.push(["Recipient", recipient])
  }

  const subject = firstText(args.subject)
  if (subject) details.push(["Subject", shortText(subject, 180)])

  // Show only information a person can review; omit model, executor, limits,
  // workspace internals and other implementation parameters.
  const content = firstText(args.content, args.message, args.body, args.text)
  if (content) details.push(["Message or change", shortText(content)])
  return details
}

export default function ChatApprovalCard({ approval }: { approval: PendingChatApproval }) {
  const [deciding, setDeciding] = useState(false)
  const copy = getApprovalCopy(approval)
  const Icon = copy.icon

  const details = getDetails(approval)
  const decide = (choice: ChatApprovalChoice) => {
    if (deciding) return
    setDeciding(true)
    approval.resolve(choice)
  }

  return (
    <Card className={`ml-10 max-w-2xl space-y-3 border ${copy.tone} bg-card p-4`}>
      <div className="flex items-start gap-3">
        <Icon className="mt-0.5 size-4 shrink-0 text-primary" aria-hidden="true" />
        <div className="min-w-0 flex-1">
          <p className="font-medium">Approval required · {copy.title}</p>
          <p className="mt-1 text-sm text-muted-foreground">{copy.summary}</p>
        </div>
      </div>

      {details.length > 0 && (
        <dl className="grid gap-2 rounded-md border bg-background/70 p-3 text-sm">
          {details.map(([label, value]) => (
            <div key={label} className="grid gap-0.5 sm:grid-cols-[9rem_1fr]">
              <dt className="font-medium text-muted-foreground">{label}</dt>
              <dd className="break-words">{value}</dd>
            </div>
          ))}
        </dl>
      )}

      <div className="flex flex-wrap justify-end gap-2">
        <Button type="button" variant="outline" size="sm" className="whitespace-nowrap" disabled={deciding} onClick={() => decide("deny")}>
          <X className="mr-1 size-4" /> Deny
        </Button>
        <Button type="button" variant="outline" size="sm" className="whitespace-nowrap" disabled={deciding} onClick={() => decide("once")}>
          <Check className="mr-1 size-4" /> Allow once
        </Button>
        <Button type="button" size="sm" className="whitespace-nowrap" disabled={deciding} onClick={() => decide("chat")}>
          <Check className="mr-1 size-4" /> Allow this tool in this chat
        </Button>
      </div>
    </Card>
  )
}
