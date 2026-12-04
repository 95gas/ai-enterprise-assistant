import { PropsWithChildren, useEffect, useState } from "react"
import { Dialog, DialogContent, DialogDescription, DialogHeader, DialogTitle, DialogTrigger } from "../ui/dialog"
import { Trans, useLingui } from "@lingui/react/macro"
import { getChatModelStatus } from "@/api/model"
import { ModelUsage } from "@/lib/types/ChatModelStatus"
import { type ColumnDef, getCoreRowModel, useReactTable } from "@tanstack/react-table"
import { DataTable } from "../ui/custom/data-table"
import { Progress } from "../ui/progress"
import useAuth from "@/lib/hooks/useAuth"
import { t } from "@lingui/core/macro"
import { TOKEN_USAGE_UPDATED_EVENT } from "@/api/usage"
import ErrorAlert, { BasicError } from "../ui/custom/error-alert"

function TokenUsageDialog({ children, open, onOpenChange }: PropsWithChildren & {
  open?: boolean,
  onOpenChange?: (open: boolean) => void
}) {
  const { i18n } = useLingui()
  const { user, refresh: refreshUser } = useAuth()
  const [usage, setUsage] = useState<ModelUsage[]>([])
  const [serverTotalUsage, setServerTotalUsage] = useState<number | null>(null)
  const [error, setError] = useState<BasicError | undefined>()
  // Prefer the account total computed by the server (the value used to enforce
  // the limit), falling back to the sum of the models while it is loading.
  const totalUsage = serverTotalUsage ?? usage.reduce((a, b) => a + b.tot_tokens_timeframe, 0)
  const totalTokensLimit = user?.tot_token_limit ?? 0
  const displayedTotalUsage = totalTokensLimit > 0
    ? Math.min(totalUsage, totalTokensLimit)
    : totalUsage
  const totalUsagePercentage = totalTokensLimit > 0
    ? Math.min(Math.ceil((totalUsage / totalTokensLimit) * 100), 100)
    : 0

  useEffect(() => {
    if (!open) return

    let active = true
    let refreshVersion = 0
    const refreshUsage = () => {
      const currentVersion = ++refreshVersion
      getChatModelStatus().then(status => {
        if (active && currentVersion === refreshVersion) {
          setUsage(status.models)
          setServerTotalUsage(status.total_tokens_timeframe ?? null)
          setError(undefined)
        }
      }).catch(error => {
        console.error("Failed to refresh token usage", error)
        if (active && currentVersion === refreshVersion) {
          setError({ code: undefined, message: t`Unable to load the latest token usage. The values shown may be out of date.` })
        }
      })
    }

    refreshUsage()
    // Also reload the user so the account limit isn't stuck at its login-time value
    void refreshUser()
    window.addEventListener(TOKEN_USAGE_UPDATED_EVENT, refreshUsage)
    return () => {
      active = false
      window.removeEventListener(TOKEN_USAGE_UPDATED_EVENT, refreshUsage)
    }
  }, [open, refreshUser])

  const columns: ColumnDef<ModelUsage>[] = [{
    accessorKey: "model",
    header: t`Model`
  }, {
    accessorKey: "provider",
    header: t`Provider`,
  }, {
    accessorKey: "limit_reset_period",
    header: t`Tokens reset period`
  }, {
    accessorKey: "resetting_datetime",
    header: t`Next reset`,
    cell: ({ cell }) => {
      const value = cell.getValue() as string
      const date = new Date(value)
      
      return i18n.date(date, {
        dateStyle: "long",
        timeStyle: "short"
      })
    }
  }, {
    id: "tokens_usage",
    header: t`Tokens usage`,
    cell: ({ row }) => {
      const model = row.original
      const percentage = model.tokens_limit > 0
        ? Math.min(Math.ceil((model.tot_tokens_timeframe / model.tokens_limit) * 100), 100)
        : 0
      const displayedUsage = model.tokens_limit > 0
        ? Math.min(model.tot_tokens_timeframe, model.tokens_limit)
        : model.tot_tokens_timeframe
      return (
        <div className="w-56 space-y-1">
          <Progress value={percentage} className="h-2"/>
          <div className="flex justify-between text-xs text-muted-foreground">
            <Trans>
              <span>{displayedUsage} of {model.tokens_limit} tokens</span>
              <span>{percentage}%</span>
            </Trans>
          </div>
        </div>
      )
    }
  }]

  const table = useReactTable({
    data: usage,
    columns,
    getCoreRowModel: getCoreRowModel(),
  })

  return (
    <Dialog open={open} onOpenChange={onOpenChange}>
      <DialogTrigger asChild>
        {children}
      </DialogTrigger>
      <DialogContent className="max-w-fit">
        <DialogHeader>
          <DialogTitle><Trans>Tokens Consumption</Trans></DialogTitle>
          <DialogDescription><Trans>Details on the usage of tokens</Trans></DialogDescription>
        </DialogHeader>
        <ErrorAlert error={error} />
        <div className="space-y-1">
          <div className="font-medium"><Trans>Account tokens usage</Trans></div>
          {user?.email && <div className="text-sm text-muted-foreground">{user.email}</div>}
        </div>
        <div className="w-full space-y-1 border p-4 rounded-md">
          <Progress value={totalUsagePercentage} className="h-2"/>
          <div className="flex justify-between text-xs text-muted-foreground">
            <Trans>
              <span>{displayedTotalUsage} of {user?.tot_token_limit} tokens</span>
              <span>{totalUsagePercentage}%</span>
            </Trans>
          </div>
        </div>
        <div><Trans>Models tokens usage</Trans></div>
        <DataTable loading={false} columns={columns} table={table} />
      </DialogContent>
    </Dialog>
  )
}

export default TokenUsageDialog