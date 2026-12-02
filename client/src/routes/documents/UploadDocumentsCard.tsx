import { processDocuments } from "@/api/document"
import { Button } from "@/components/ui/button"
import ErrorAlert, { BasicError } from "@/components/ui/custom/error-alert"
import LoadingButton from "@/components/ui/custom/loading-button"
import { MultiSelect } from "@/components/ui/custom/multi-select"
import { FiletypeIcon, HumanReadableFileSize, StyledDropzone } from "@/components/ui/custom/styled-dropzone"
import SuccessAlert from "@/components/ui/custom/success-alert"
import { Dialog, DialogContent, DialogDescription, DialogFooter, DialogHeader, DialogTitle } from "@/components/ui/dialog"
import { Form, FormControl, FormField, FormItem, FormMessage } from "@/components/ui/form"
import { Select, SelectContent, SelectItem, SelectTrigger, SelectValue } from "@/components/ui/select"
import useAuth from "@/lib/hooks/useAuth"
import useSocket from "@/lib/hooks/useSocket"
import { zodResolver } from "@hookform/resolvers/zod"
import { Trans } from "@lingui/react/macro"
import { LoaderCircle, Plus } from "lucide-react"
import { useEffect, useState } from "react"
import { useForm } from "react-hook-form"
import { useRevalidator } from "react-router-dom"
import { z } from "zod"
import { t } from "@lingui/core/macro";

// Carrara-specific complete org-group catalogue. Previously the
// MultiSelect rendered every entry and disabled the ones the user
// wasn't a member of — but in deployments where `user.groups` doesn't
// overlap this list, every option is disabled and the form is
// unsubmittable. Phase 32 follow-up: derive the dropdown source from
// `user.groups` at render time instead (see `visibilityGroupItems`
// inside the component) so any deployment's users see the groups
// they're actually a member of.
//
// Kept here as a static fallback when the user object has no groups
// (e.g. a misconfigured OIDC provider that forgot to map groups).
const FALLBACK_VISIBILITY_GROUPS = [
  "hr italy",
  "share-commonit-rw",
  "share-financedogane-rw",
  "share-qualitydepartment-ro",
  "share-corporateimage-rw",
  "share-globalsourcng-auditors-ro",
  "share-lo-rw",
  "share-supplychainarea-rw",
  "share-budrivelinedrivers-rw",
  "share-crlogistica-rw",
  "share-globalsourcing-rw",
  "share-csr-rw",
  "share-engineering_and_innovation-rw",
  "agritalia-all",
  "argentina-all",
  "askme-all",
  "askmechina-all-users",
  "askmena-all",
  "cil-all-users",
  "ctl-all-users",
  "poggiofiorito-all",
  "ricambi-all",
  "siap-all",
  "research-and-development",
  "user-support",
  "temp_finance-hq",
  "temp_hr-corporate",
  "temp_ricambi-sp",
  "temp_test"
].map(v => v.toLowerCase())


type ProgressEvent = {
  stage: "queued" | "extracting" | "converting" | "analyzing_tables" | "describing_tables" | "chunking" | "embedding" | "stored" | "indexing" | "ready" | "failed"
  source_id?: string
  filename?: string
  chunks_count?: number | null
  error?: string
}

type TrackedProgressEvent = ProgressEvent & { startedAt: number }

const STAGE_PROGRESS: Record<ProgressEvent["stage"], number> = {
  queued: 0,
  extracting: 10,
  converting: 20,
  stored: 30,
  analyzing_tables: 40,
  describing_tables: 50,
  chunking: 65,
  embedding: 80,
  indexing: 92,
  ready: 100,
  failed: 100,
}

function UploadDocumentsCard() {
  const { user } = useAuth()
  const socket = useSocket()
  const revalidator = useRevalidator()
  const [loading, setLoading] = useState(false)
  const [dialogOpen, setDialogOpen] = useState(false)
  const [error, setError] = useState<BasicError>()
  const [uploadSuccess, setUploadSuccess] = useState(false);
  // Latest stage event per file, streamed while the upload request waits
  // for extraction, enrichment, chunking, embedding, and indexing.
  const [progressByFile, setProgressByFile] = useState<Record<string, TrackedProgressEvent>>({})
  const [now, setNow] = useState(Date.now())

  useEffect(() => {
    if (!loading) return
    const timer = window.setInterval(() => setNow(Date.now()), 1000)
    return () => window.clearInterval(timer)
  }, [loading])

  useEffect(() => {
    const onProgress = (data: ProgressEvent) => {
      const key = data.source_id ?? data.filename ?? "unknown"
      const receivedAt = Date.now()
      setProgressByFile((prev) => ({
        ...prev,
        [key]: { ...data, startedAt: prev[key]?.startedAt ?? receivedAt },
      }))
    }
    socket.on("docs-progress", onProgress)
    return () => {
      socket.off("docs-progress", onProgress)
    }
  }, [socket])

  const formSchema = z.object({
    documents: z.object({
      file: z.instanceof(File),
      visibility_groups: z.string().array().min(1, { message: t`Select at least one visibility group` }),
      s3_bucket: z.enum(["users", "shared"], { message: t`Select a storage` }),
      s3_path: z.string(),
      method: z.string(),
      tables: z.boolean(),
      images: z.boolean(),
    }).array().min(1, { message: t`Upload at least one document`}),
  })

  const form = useForm<z.infer<typeof formSchema>>({
    resolver: zodResolver(formSchema),
    defaultValues: {
      documents: []
    }
  })

  function closeDialog() {
    if (loading) return
    setDialogOpen(false)
    form.reset()
    setError(undefined)
    setProgressByFile({})
    setUploadSuccess(false)
  }

  async function onSubmit(values: z.infer<typeof formSchema>) {
    setLoading(true)
    setError(undefined)
    setUploadSuccess(false)
    setProgressByFile({})
    const startedAt = Date.now()
    setNow(startedAt)

    try {
      const req = await processDocuments(values.documents, socket.id)
      const body = await req.json().catch(() => ({}))

      if (!req.ok) {
        // The backend's HTTPException returns `{detail: {error: {message: "..."}}}`
        // (FastAPI default envelope); the legacy backend used a flat `{message}`.
        const reason =
          body?.detail?.error?.message
          ?? body?.detail?.message
          ?? body?.error?.message
          ?? body?.message
          ?? (typeof body?.detail === "string" ? body.detail : undefined)
          ?? t`Unknown error`
        setError({code: req.status, message: reason})
        return
      }

      const failedDocuments: string[] = Array.isArray(body?.data?.docs_failed)
        ? body.data.docs_failed
        : []
      const skippedDocuments = body?.data?.skipped && typeof body.data.skipped === "object"
        ? Object.keys(body.data.skipped)
        : []

      if (failedDocuments.length > 0 || skippedDocuments.length > 0) {
        const failedNames = [...new Set([...failedDocuments, ...skippedDocuments])]
        setError({
          code: undefined,
          message: t`Processing failed for: ${failedNames.join(", ")}`,
        })
        revalidator.revalidate()
        return
      }

      revalidator.revalidate()
      setUploadSuccess(true)
      form.reset()
    } catch (requestError) {
      setError({
        code: undefined,
        message: requestError instanceof Error ? requestError.message : t`Unknown error`,
      })
    } finally {
      setLoading(false)
    }
  }

  function stageLabel(stage: ProgressEvent["stage"]): string {
    switch (stage) {
      case "queued": return t`Queued for processing…`
      case "extracting": return t`Extracting text…`
      case "converting": return t`Markdown extracted`
      case "analyzing_tables": return t`Analyzing tables…`
      case "describing_tables": return t`Describing tables…`
      case "chunking": return t`Creating document chunks…`
      case "embedding": return t`Computing embeddings…`
      case "stored": return t`Markdown stored`
      case "indexing": return t`Indexing document…`
      case "ready": return t`Ready`
      case "failed": return t`Failed`
    }
  }

  function remainingTime(progress: TrackedProgressEvent): string | undefined {
    const percentage = STAGE_PROGRESS[progress.stage]
    if (percentage < 20 || percentage >= 100) return undefined

    const elapsedSeconds = (now - progress.startedAt) / 1000
    const estimatedRemaining = Math.ceil(elapsedSeconds * (100 - percentage) / percentage)
    if (estimatedRemaining <= 0) return undefined

    if (estimatedRemaining < 60) return t`about ${estimatedRemaining}s`
    const minutes = Math.floor(estimatedRemaining / 60)
    const seconds = estimatedRemaining % 60
    return seconds === 0 ? t`about ${minutes}m` : t`about ${minutes}m ${seconds}s`
  }

  const setValue = form.setValue
  const values = form.watch()

  if (!user?.permissions?.upload_common && !user?.permissions?.upload_private) {
    return null
  }

  return (
    <Dialog
      open={dialogOpen}
      onOpenChange={(open) => {
        if (!open) {
          closeDialog()
          return
        }
        setDialogOpen(true)
      }}
    >
      <Button onClick={() => setDialogOpen(true)}>
        <Plus className="h-4 w-4" />
        <Trans>Upload New</Trans>
      </Button>
      <DialogContent className="w-[calc(100%-2rem)] gap-0 overflow-hidden p-0 sm:max-w-xl">
        <DialogHeader className="border-b px-6 py-5 text-left">
          <DialogTitle><Trans>Upload documents</Trans></DialogTitle>
          <DialogDescription><Trans>Add documents to your knowledge base.</Trans></DialogDescription>
        </DialogHeader>
        <div className="space-y-4 p-6">
          {(loading || Object.keys(progressByFile).length > 0) && (
            <div className="space-y-2 text-sm">
              {Object.values(progressByFile).map((p) => {
                const percentage = STAGE_PROGRESS[p.stage]
                const eta = remainingTime(p)
                return (
                  <div
                    key={p.source_id ?? p.filename}
                    className={`rounded-md border px-3 py-2 ${p.stage === "failed" ? "border-destructive bg-destructive/5" : p.stage === "ready" ? "border-emerald-600 bg-emerald-50" : "border-border"}`}
                  >
                    <div className="flex items-center justify-between gap-2">
                      <span className="truncate">
                        <span className="font-medium">{p.filename ?? p.source_id}</span>
                        {" · "}
                        {stageLabel(p.stage)}
                        {typeof p.chunks_count === "number" && ` (${p.chunks_count} chunks)`}
                      </span>
                      {eta && <span className="shrink-0 text-xs text-muted-foreground"><Trans>Est. remaining: {eta}</Trans></span>}
                    </div>
                    <div
                      className="mt-2 h-1.5 overflow-hidden rounded-full bg-muted"
                      role="progressbar"
                      aria-label={stageLabel(p.stage)}
                      aria-valuemin={0}
                      aria-valuemax={100}
                      aria-valuenow={percentage}
                    >
                      <div
                        className={`h-full transition-[width] duration-500 ${p.stage === "failed" ? "bg-destructive" : p.stage === "ready" ? "bg-emerald-600" : "bg-primary"}`}
                        style={{ width: `${percentage}%` }}
                      />
                    </div>
                    {p.error && <div className="mt-1 text-xs text-destructive">{p.error}</div>}
                  </div>
                )
              })}
            </div>
          )}
          <Form {...form}>
            <form id="upload_documents" onSubmit={form.handleSubmit(onSubmit)}>
              <FormField
                control={form.control}
                name="documents"
                render={({ field }) => (
                  <FormItem>
                    <FormControl>
                      <StyledDropzone
                        value={field.value.map(v => v.file)}
                        disabled={loading}
                        onDrop={(files) => field.onChange(files.map(file => ({
                          file,
                          visibility_groups: form.getValues("documents").find(document => document.file.name === file.name)?.visibility_groups ?? [],
                          s3_bucket: "",
                          s3_path: "",
                          method: [
                            "application/pdf",
                            "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
                            "application/msword",
                            "application/vnd.openxmlformats-officedocument.presentationml.presentation",
                            "application/vnd.ms-powerpoint",
                            "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
                            "application/vnd.ms-excel",
                          ].includes(file.type) ? "fast" : "full",
                          tables: true,
                          images: true,
                        })))}
                        accept={{
                        // pdf
                        "application/pdf": [],
                        // excel
                        "application/vnd.ms-excel": [],
                        "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet": [],
                        // msword
                        "application/vnd.openxmlformats-officedocument.wordprocessingml.document": [],
                        "application/msword": [],
                        // csv
                        "text/csv": [],
                        // xml
                        "text/xml": [],
                        // ppt
                        "application/vnd.openxmlformats-officedocument.presentationml.presentation": [],
                        "application/vnd.ms-powerpoint" : [],
                        // markdown
                        "text/plain": [".md", ".dat"],
                        // eml
                        "message/rfc822": [],
                        // images
                        "image/jpeg": [],
                        // audio
                        "audio/mpeg": [],
                        // video
                        "video/mp4":[],
                      }}
                      renderFile={(file, index) => {
                        const progress = Object.values(progressByFile).find(item => item.filename === file.name)
                        return (
                        <div className={values.documents[index].s3_bucket === "shared"
                          ? "grid grid-cols-1 items-end gap-3 rounded-md border px-3 py-2 sm:grid-cols-[minmax(0,1fr)_9rem_9rem]"
                          : "grid grid-cols-1 items-end gap-3 rounded-md border px-3 py-2 sm:grid-cols-[minmax(0,1fr)_9rem]"}>
                          <div className="flex min-w-0 items-center gap-2 text-sm">
                            <FiletypeIcon type={file.type} />
                            <span className="min-w-0 flex-1 truncate">{file.name}</span>
                            <span className="shrink-0 text-xs text-muted-foreground">
                              <HumanReadableFileSize size={file.size} />
                            </span>
                          </div>
                          <div className="min-w-0">
                            <div className="space-y-1">
                              <span className="block text-xs text-muted-foreground"><Trans>Access</Trans></span>
                              <FormField
                                control={form.control}
                                name={`documents.${index}.s3_bucket`}
                                render={({ field }) => (
                                  <FormItem>
                                    <FormControl>
                                      <Select
                                        value={field.value}
                                        onValueChange={(newValue) => {
                                          field.onChange(newValue)
                                          if (newValue === "users") {
                                            setValue(`documents.${index}.s3_path`, user?.email ?? "")
                                            setValue(`documents.${index}.visibility_groups`, ["private"])
                                          } else {
                                            setValue(`documents.${index}.s3_path`, "Common")
                                            setValue(`documents.${index}.visibility_groups`, [])
                                          }
                                        }}
                                      >
                                        <SelectTrigger className="h-8 w-full">
                                          <SelectValue placeholder={t`Select access`} />
                                        </SelectTrigger>
                                        <SelectContent>
                                          {user?.permissions?.upload_private && (
                                            <SelectItem value="users"><Trans>Private</Trans></SelectItem>
                                          )}
                                          {user?.permissions?.upload_common && (
                                            <SelectItem value="shared"><Trans>Common</Trans></SelectItem>
                                          )}
                                        </SelectContent>
                                      </Select>
                                    </FormControl>
                                    <FormMessage />
                                  </FormItem>
                                )}
                              />
                            </div>
                          </div>
                          {values.documents[index].s3_bucket === "shared" && (
                            <FormField
                              control={form.control}
                              name={`documents.${index}.visibility_groups`}
                              render={({ field }) => (
                                <FormItem className="min-w-0">
                                  <FormControl>
                                    <MultiSelect
                                      searchable
                                      items={((user?.groups?.length ?? 0) > 0
                                        ? (user?.groups ?? [])
                                        : FALLBACK_VISIBILITY_GROUPS
                                      ).map(group => ({
                                        id: group,
                                        label: group,
                                        disabled: false,
                                      }))}
                                      objectName="visibility_group"
                                      values={field.value.map(value => ({ id: value, label: value }))}
                                      onValuesChange={(selected) => field.onChange(selected.map(value => value.id))}
                                      buttonClassName="h-8 w-full"
                                      popoverClassName="w-56"
                                    />
                                  </FormControl>
                                  <FormMessage />
                                </FormItem>
                              )}
                            />
                          )}
                          {loading && (
                            <div className="flex w-full items-center gap-1.5 text-xs text-amber-600 dark:text-amber-400" role="status">
                              {progress?.stage !== "ready" && progress?.stage !== "failed" && (
                                <LoaderCircle className="h-3.5 w-3.5 animate-spin" aria-hidden="true" />
                              )}
                              <span>{progress ? stageLabel(progress.stage) : <Trans>Queued for processing…</Trans>}</span>
                            </div>
                          )}
                        </div>
                        )
                      }}
                    />
                    </FormControl>
                    <FormMessage />
                  </FormItem>
                )}
              />
            </form>
          </Form>
          {uploadSuccess && !error && !Object.values(progressByFile).some((progress) => progress.stage === "failed") && (
            <SuccessAlert><Trans>Documents processed and uploaded correctly!</Trans></SuccessAlert>
          )}
          <ErrorAlert error={error} />
        </div>
        <DialogFooter className="border-t bg-muted/20 px-6 py-4">
          <Button type="button" variant="outline" onClick={closeDialog} disabled={loading}>
            <Trans>Cancel</Trans>
          </Button>
          <LoadingButton loading={loading} form="upload_documents" type="submit">
            <Trans>Process &amp; Index</Trans>
          </LoadingButton>
        </DialogFooter>
      </DialogContent>
    </Dialog>
  )
}

export default UploadDocumentsCard