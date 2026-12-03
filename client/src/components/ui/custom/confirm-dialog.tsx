import { PropsWithChildren, useCallback, useEffect, useState } from "react";
import { AlertDialog, AlertDialogAction, AlertDialogCancel, AlertDialogContent, AlertDialogDescription, AlertDialogFooter, AlertDialogHeader, AlertDialogTitle, AlertDialogTrigger } from "../alert-dialog";
import ErrorAlert, { BasicError } from "./error-alert";
import { useRevalidator } from "react-router-dom";
import LoadingButton from "./loading-button";
import SuccessAlert from "./success-alert";
import { t } from "@lingui/core/macro";
import { Trans } from "@lingui/react/macro";

type ConfirmDialogProps = PropsWithChildren & {
  action: "delete" | "logout"
  objectName: string,
  onSubmit: () => Promise<Response>
  open?: boolean
  onOpenChange?: (open: boolean) => void
  revalidateOnSuccess?: boolean
}

function ConfirmDialog({
  action,
  objectName,
  onSubmit,
  children,
  open,
  onOpenChange,
  revalidateOnSuccess = true,
}: ConfirmDialogProps) {
  const revalidator = useRevalidator()

  function getActionText(action: ConfirmDialogProps["action"], objectName: ConfirmDialogProps["objectName"]) {
    switch (action) {
      case "delete":
        return {
          title: t`Delete ${objectName}`,
          subtitle: t`Are you sure you want to delete ${objectName}?`,
          success: t`Deleted ${objectName} correctly`
        }
        
      case "logout": 
        return {
          title: t`Log out user '${objectName}'`,
          subtitle: t`Are you sure you want to log out of AskMe?`,
          success: t`Log out user '${objectName}' completed correctly.`
        }
    }
  }

  const [internalOpen, setInternalOpen] = useState(false)
  const [loading, setLoading] = useState(false)
  const [success, setSuccess] = useState(false)
  const [error, setError] = useState<BasicError>()
  const actionText = getActionText(action, objectName)

  const handleSubmit = async () => {
    setLoading(true)
    setError(undefined)
    try {
      const req = await onSubmit()
      if (!req.ok) {
        setError({code: req.status, message: req.statusText})
      } else {
        if (action === "logout") {
          setInternalOpen(false)
          onOpenChange?.(false)
        } else {
          setSuccess(true)
        }
      }
    } catch (submitError) {
      setError({
        code: undefined,
        message: submitError instanceof Error ? submitError.message : t`The request failed.`,
      })
    } finally {
      setLoading(false)
    }
  }

  const handleDialog = useCallback((open: boolean) => {
    if (open) {
      setLoading(false)
      setSuccess(false)
      setError(undefined)
    } else if (success && revalidateOnSuccess) {
      revalidator.revalidate()
    }

    setInternalOpen(open)
    if (onOpenChange) {
      onOpenChange(open)
    }
  }, [onOpenChange, revalidateOnSuccess, revalidator, success])

  useEffect(() => {
    if (open !== undefined) {
      setInternalOpen(open)
      if (open) {
        setLoading(false)
        setSuccess(false)
        setError(undefined)
      }
    }
  }, [open])

  return (
    <AlertDialog open={internalOpen} onOpenChange={handleDialog}>
      {children && <AlertDialogTrigger asChild>{children}</AlertDialogTrigger>}
      <AlertDialogContent>
        <AlertDialogHeader>
          <AlertDialogTitle>
            {actionText.title}
          </AlertDialogTitle>
          <AlertDialogDescription>
            {actionText.subtitle}
          </AlertDialogDescription>
        </AlertDialogHeader>
        {success && <SuccessAlert className="mt-4">{actionText.success}</SuccessAlert>}
        <ErrorAlert error={error} />
        <AlertDialogFooter>
          <AlertDialogCancel><Trans>Cancel</Trans></AlertDialogCancel>
          {success
            ? <AlertDialogAction><Trans>Continue</Trans></AlertDialogAction>
            : <LoadingButton onClick={handleSubmit} loading={loading}><Trans>Continue</Trans></LoadingButton>
          }
        </AlertDialogFooter>
      </AlertDialogContent>
    </AlertDialog>
  )
}

export default ConfirmDialog