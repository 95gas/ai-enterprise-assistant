import { cancelDocumentProcessing, processDocuments } from "@/api/document"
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
import { LoaderCircle, Plus, Square } from "lucide-react"
import { PropsWithChildren, useContext, useEffect, useRef, useState } from "react"
import { useForm } from "react-hook-form"
import { useLocation, useRevalidator } from "react-router-dom"
import { z } from "zod"
import { t } from "@lingui/core/macro";
import { UploadDialogContext } from "./UploadDocumentsContext"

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
  stage: "queued" | "extracting" | "converting" | "analyzing_tables" | "describing_tables" | "chunking" | "embedding" | "stored" | "indexing" | "ready" | "failed" | "cancelled"
  source_id?: string
  filename?: string
  chunks_count?: number | null
  page_index?: number | null
  page_count?: number | null
  error?: string
}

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
  cancelled: 100,
}

export function UploadDocumentsProvider({ children }: PropsWithChildren) {
  const location = useLocation()
  const [dialogOpen, setDialogOpen] = useState(false)
  const [uploading, setUploading] = useState(false)

  useEffect(() => {
    setDialogOpen(false)
  }, [location.pathname])

  return (
    <UploadDialogContext.Provider value={{ openUploadDialog: () => setDialogOpen(true), uploading, setUploading }}>
      {children}
      <UploadDocumentsDialog
        dialogOpen={dialogOpen}
        setDialogOpen={setDialogOpen}
        setUploading={setUploading}
      />
    </UploadDialogContext.Provider>
  )
}

function UploadDocumentsCard() {
  const context = useContext(UploadDialogContext)
  if (!context) throw new Error("UploadDocumentsCard must be used within UploadDocumentsProvider")

  return (
    <Button onClick={context.openUploadDialog}>
      {context.uploading
        ? <LoaderCircle className="h-4 w-4 animate-spin" aria-hidden="true" />
        : <Plus className="h-4 w-4" />}
      {context.uploading ? <Trans>Upload in progress</Trans> : <Trans>Upload New</Trans>}
    </Button>
  )
}

function UploadDocumentsDialog({
  dialogOpen,
  setDialogOpen,
  setUploading,
}: {
  dialogOpen: boolean
  setDialogOpen: (open: boolean) => void
  setUploading: (uploading: boolean) => void
}) {
  const { user } = useAuth()
  const socket = useSocket()
  const revalidator = useRevalidator()
  const [loading, setLoading] = useState(false)
  const [error, setError] = useState<BasicError>()
  const [uploadSuccess, setUploadSuccess] = useState(false);
  const [stoppingSourceIds, setStoppingSourceIds] = useState<Set<string>>(new Set())
  const cancelledFilenames = useRef(new Set<string>())
  const wasDialogOpen = useRef(false)
  // Latest stage event per file, streamed while the upload request waits
  // for extraction, enrichment, chunking, embedding, and indexing.
  const [progressByFile, setProgressByFile] = useState<Record<string, ProgressEvent>>({})

  useEffect(() => {
    if (dialogOpen && !wasDialogOpen.current && !loading) {
      setError(undefined)
      setUploadSuccess(false)
      setProgressByFile({})
      setStoppingSourceIds(new Set())
      cancelledFilenames.current.clear()
    }
    wasDialogOpen.current = dialogOpen
  }, [dialogOpen, loading])

  useEffect(() => {
    const onProgress = (data: ProgressEvent) => {
      const key = data.source_id ?? data.filename ?? "unknown"
      if (data.stage === "cancelled") {
        if (data.filename) cancelledFilenames.current.add(data.filename)
        const sourceId = data.source_id
        if (sourceId) {
          setStoppingSourceIds((previous) => {
            const next = new Set(previous)
            next.delete(sourceId)
            return next
          })
        }
      }
      setProgressByFile((prev) => ({
        ...prev,
        [key]: data,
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
    setDialogOpen(false)
    if (loading) return
    form.reset()
    setError(undefined)
    setProgressByFile({})
    setStoppingSourceIds(new Set())
    cancelledFilenames.current.clear()
    setUploadSuccess(false)
  }

  async function stopDocument(sourceId: string) {
    setStoppingSourceIds((previous) => new Set(previous).add(sourceId))
    try {
      const accepted = await cancelDocumentProcessing(sourceId)
      if (!accepted) {
        setStoppingSourceIds((previous) => {
          const next = new Set(previous)
          next.delete(sourceId)
          return next
        })
      }
    } catch (requestError) {
      setStoppingSourceIds((previous) => {
        const next = new Set(previous)
        next.delete(sourceId)
        return next
      })
      setError({
        code: undefined,
        message: requestError instanceof Error ? requestError.message : t`Unable to stop document processing`,
      })
    }
  }

  async function onSubmit(values: z.infer<typeof formSchema>) {
    setLoading(true)
    setUploading(true)
    setError(undefined)
    setUploadSuccess(false)
    setProgressByFile({})
    setStoppingSourceIds(new Set())
    cancelledFilenames.current.clear()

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
      const reportedFailures = [
        ...(Array.isArray(body?.data?.failed?.processment) ? body.data.failed.processment : []),
        ...(Array.isArray(body?.data?.failed?.ingestion) ? body.data.failed.ingestion : []),
      ]
      if (Array.isArray(body?.data?.cancelled)) {
        body.data.cancelled.forEach((name: unknown) => {
          if (typeof name === "string") cancelledFilenames.current.add(name)
        })
      }
      const cancelledNames = cancelledFilenames.current
      const unhandledFailures = [...new Set([...failedDocuments, ...reportedFailures])]
        .filter((name) => !cancelledNames.has(name))
      const skippedDocuments = body?.data?.skipped && typeof body.data.skipped === "object"
        ? Object.keys(body.data.skipped)
        : []

      if (unhandledFailures.length > 0 || skippedDocuments.length > 0) {
        const failedNames = [...new Set([...unhandledFailures, ...skippedDocuments])]
        setError({
          code: undefined,
          message: t`Processing failed for: ${failedNames.join(", ")}`,
        })
        if (cancelledNames.size > 0) {
          form.setValue(
            "documents",
            form.getValues("documents").filter((document) => !cancelledNames.has(document.file.name)),
          )
        }
        revalidator.revalidate()
        return
      }

      revalidator.revalidate()
      if (cancelledNames.size > 0) {
        form.reset()
      } else {
        setUploadSuccess(true)
        form.reset()
      }
    } catch (requestError) {
      setError({
        code: undefined,
        message: requestError instanceof Error ? requestError.message : t`Unknown error`,
      })
    } finally {
      setLoading(false)
      setUploading(false)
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
      case "cancelled": return t`Stopped`
    }
  }

  const setValue = form.setValue
  const values = form.watch()
  const documentProgress = values.documents.map((document) =>
    Object.values(progressByFile).find((progress) => progress.filename === document.file.name)
  )
  const progressPercent = (progress?: ProgressEvent) => {
    if (!progress) return 0
    if (progress.page_index != null && progress.page_count != null && progress.page_count > 0) {
      const pageProgress = (progress.page_index + STAGE_PROGRESS[progress.stage] / 100) / progress.page_count
      return Math.round(30 + pageProgress * 62)
    }
    return STAGE_PROGRESS[progress.stage]
  }
  const totalProgress = values.documents.length > 0
    ? Math.round(documentProgress.reduce((total, progress) => total + progressPercent(progress), 0) / values.documents.length)
    : 0
  const queuedCount = documentProgress.filter(Boolean).length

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
      <DialogContent
        overlayClassName="bg-black/30 backdrop-blur-[2px] dark:bg-black/60"
        className="flex max-h-[calc(100dvh-2rem)] w-[calc(100%-2rem)] flex-col gap-0 overflow-hidden rounded-xl border-border bg-background p-0 shadow-2xl sm:max-w-3xl sm:rounded-xl"
      >
        <DialogHeader className="shrink-0 border-b border-border px-6 py-5 text-left">
          <DialogTitle className="text-base font-semibold tracking-tight"><Trans>Upload documents</Trans></DialogTitle>
          <DialogDescription><Trans>Add documents to your knowledge base.</Trans></DialogDescription>
        </DialogHeader>
        <div className="upload-documents-scrollbar min-h-0 flex-1 space-y-5 overflow-y-auto p-6">
          {loading && (
            <div className="space-y-3 rounded-lg border border-border bg-muted/30 p-4" role="status">
              <div className="flex items-center justify-between gap-2 text-sm">
                <span className="flex min-w-0 items-center gap-2 font-medium">
                  <LoaderCircle className="h-4 w-4 shrink-0 animate-spin text-primary" aria-hidden="true" />
                  <span className="truncate"><Trans>Processing your documents…</Trans></span>
                </span>
                <span className="shrink-0 text-xs text-muted-foreground">{totalProgress}%</span>
              </div>
              <div
                className="h-1.5 overflow-hidden rounded-full bg-muted"
                role="progressbar"
                aria-label={t`Document processing progress`}
                aria-valuemin={0}
                aria-valuemax={100}
                aria-valuenow={totalProgress}
              >
                <div className="h-full bg-primary transition-[width] duration-500" style={{ width: `${totalProgress}%` }} />
              </div>
              <p className="text-xs text-muted-foreground">
                <Trans>{queuedCount} of {values.documents.length} documents queued</Trans>
              </p>
              <p className="text-xs text-muted-foreground">
                <Trans>You can close this window and continue browsing while processing continues.</Trans>
              </p>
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
                        showDropzone={!loading}
                        onDrop={(files) => {
                          const currentDocuments = form.getValues("documents")
                          const existingNames = new Set(currentDocuments.map(document => document.file.name))
                          const newDocuments = files
                            .filter(file => {
                              if (existingNames.has(file.name)) return false
                              existingNames.add(file.name)
                              return true
                            })
                            .map(file => ({
                              file,
                              visibility_groups: [],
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
                            }))
                          field.onChange([...currentDocuments, ...newDocuments])
                        }}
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
                        const progress = documentProgress[index]
                        const sourceId = progress?.source_id
                        const percentage = progressPercent(progress)
                        return (
                        <div className={values.documents[index].s3_bucket === "shared"
                          ? "grid grid-cols-1 items-end gap-3 rounded-lg border border-border/80 bg-background p-3 transition-colors hover:bg-muted/20 sm:grid-cols-[minmax(0,1fr)_9rem_9rem]"
                          : "grid grid-cols-1 items-end gap-3 rounded-lg border border-border/80 bg-background p-3 transition-colors hover:bg-muted/20 sm:grid-cols-[minmax(0,1fr)_9rem]"}>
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
                                        disabled={loading}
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
                                        <SelectTrigger className="h-8 w-full cursor-pointer">
                                          <SelectValue placeholder={t`Select access`} />
                                        </SelectTrigger>
                                        <SelectContent>
                                          {user?.permissions?.upload_private && (
                                            <SelectItem value="users" className="cursor-pointer"><Trans>Private</Trans></SelectItem>
                                          )}
                                          {user?.permissions?.upload_common && (
                                            <SelectItem value="shared" className="cursor-pointer"><Trans>Common</Trans></SelectItem>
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
                                      ).filter(group => group.toLowerCase() !== user?.email?.toLowerCase()).map(group => ({
                                        id: group,
                                        label: group,
                                        disabled: false,
                                      }))}
                                      objectName="visibility_group"
                                      values={field.value.map(value => ({ id: value, label: value }))}
                                      disabled={loading}
                                      onValuesChange={(selected) => field.onChange(selected.map(value => value.id))}
                                      buttonClassName="h-8 w-full cursor-pointer"
                                      popoverClassName="w-56"
                                    />
                                  </FormControl>
                                  <FormMessage />
                                </FormItem>
                              )}
                            />
                          )}
                          {loading && (
                            <div className="col-span-full min-w-0 w-full space-y-1">
                              <div className="flex min-w-0 items-center gap-1.5 text-xs text-muted-foreground" role="status">
                                {progress?.stage !== "ready" && progress?.stage !== "failed" && progress?.stage !== "cancelled" && (
                                  <LoaderCircle className="h-3.5 w-3.5 animate-spin" aria-hidden="true" />
                                )}
                                <span className="min-w-0 flex-1 truncate">
                                  {progress?.source_id && stoppingSourceIds.has(progress.source_id)
                                    ? <Trans>Stopping…</Trans>
                                    : progress ? stageLabel(progress.stage) : <Trans>Queued for processing…</Trans>}
                                </span>
                                {progress && sourceId &&
                                  !["ready", "failed", "cancelled"].includes(progress.stage) && (
                                  <Button
                                    type="button"
                                    variant="destructive"
                                    size="sm"
                                    className="ml-auto h-6 shrink-0 px-2"
                                    disabled={stoppingSourceIds.has(sourceId)}
                                    onClick={() => stopDocument(sourceId)}
                                  >
                                    <Square className="mr-1 h-3 w-3" aria-hidden="true" />
                                    <Trans>Stop</Trans>
                                  </Button>
                                )}
                              </div>
                              {progress && progress.stage !== "cancelled" && (
                                <div
                                  className="h-1 overflow-hidden rounded-full bg-muted"
                                  role="progressbar"
                                  aria-label={progress.filename ?? file.name}
                                  aria-valuemin={0}
                                  aria-valuemax={100}
                                  aria-valuenow={percentage}
                                >
                                  <div
                                    className={`h-full transition-[width] duration-500 ${progress.stage === "failed" ? "bg-destructive" : progress.stage === "ready" ? "bg-emerald-600" : "bg-zinc-500 dark:bg-zinc-300"}`}
                                    style={{ width: `${percentage}%` }}
                                  />
                                </div>
                              )}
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
        <DialogFooter className="shrink-0 border-t border-border bg-background px-6 py-4">
          <Button type="button" variant="outline" onClick={closeDialog}>
            {loading ? <Trans>Close</Trans> : <Trans>Cancel</Trans>}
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
