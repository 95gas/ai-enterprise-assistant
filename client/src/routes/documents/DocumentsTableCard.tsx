import { deleteDocument } from "@/api/document"
import { Button } from "@/components/ui/button"
import ConfirmDialog from "@/components/ui/custom/confirm-dialog"
import { DataTable } from "@/components/ui/custom/data-table"
import { getDocuments } from "@/api/document"
import { DataTablePagination } from "@/components/ui/custom/data-table-pagination"
import { Document } from "@/lib/types/Document"
import { ColumnDef, ColumnFiltersState, getCoreRowModel, getFilteredRowModel, getPaginationRowModel, getSortedRowModel, SortingState, useReactTable } from "@tanstack/react-table"
import { ArrowDown, ArrowUp, ArrowUpDown, FileText, Trash2 } from "lucide-react"
import { Suspense, startTransition, useMemo, useState, useEffect } from "react"
import { Await, useLoaderData } from "react-router-dom"
import AsyncErrorAlert from "@/components/ui/custom/async-error-alert"
import { Dialog, DialogContent, DialogDescription, DialogHeader, DialogTitle, DialogTrigger } from "@/components/ui/dialog"
import DocumentViewer from "@/components/ui/custom/document-viewer"
import { DataTableFilter } from "@/components/ui/custom/data-table-filter"
import useAuth from "@/lib/hooks/useAuth"
import { t } from "@lingui/core/macro"
import { Trans } from "@lingui/react/macro"
import useSocket from "@/lib/hooks/useSocket"
import UploadDocumentsCard from "./UploadDocumentsCard"

function DocumentTable({ loading, documents }: {
  loading?: boolean,
  documents: Document[]
}) {
  const { user } = useAuth()
  const [columnFilters, setColumnFilters] = useState<ColumnFiltersState>([])
  const [columnSorting, setColumnSorting] = useState<SortingState>([{id: "filename", desc: false}])
  
  const columns: ColumnDef<Document>[] = useMemo(() => {
    const main: ColumnDef<Document>[] = [{
      accessorKey: "filename",
      header: ({ column }) => {
        const sorted = column.getIsSorted()
        return (
          <div className="-m-4 p-2 flex items-center">
            <Button
              variant="ghost"
              size="xs"
              onClick={() => sorted === "desc" ?  column.clearSorting() : column.toggleSorting(sorted === "asc")}
            >
              {sorted === false && <ArrowUpDown className="h-4 w-4" />}
              {sorted === "asc" && <ArrowUp className="h-4 w-4" />}
              {sorted === "desc" && <ArrowDown className="h-4 w-4" />}
              <Trans>Name</Trans>
            </Button>
          </div>
        )
      },
      cell: ({ row }) => {
        const document = row.original
        const extension = document.filename.split(".").pop()?.toLowerCase()
        const iconClassName = extension === "pdf"
          ? "text-red-500"
          : ["doc", "docx"].includes(extension ?? "")
            ? "text-blue-500"
            : "text-muted-foreground"

        return (
          <div className="flex min-w-0 items-center">
            <Dialog>
              <DialogTrigger asChild>
                <Button variant="ghost" size="xs" className="min-w-0 max-w-full justify-start gap-2 px-1">
                  <FileText className={`h-4 w-4 shrink-0 ${iconClassName}`} />
                  <span className="truncate">{row.original.filename}</span>
                </Button>
              </DialogTrigger>
              <DialogContent className="max-w-[42rem] max-h-[58rem] h-full">
                <DialogHeader>
                  <DialogTitle className="truncate max-w-[38rem]">
                    <Trans>Document view</Trans>
                  </DialogTitle>
                  <DialogDescription className="truncate max-w-[38rem]">
                    <Trans>Viewing document {row.original.filename}</Trans>
                  </DialogDescription>
                </DialogHeader>
                <div className="flex flex-col overflow-hidden">
                  <DocumentViewer s3Bucket={document.s3_bucket} s3Path={document.s3_path} filename={document.filename}/>
                </div>
              </DialogContent>
            </Dialog>
          </div>
        )
      },
      filterFn: (row, columnId, filterValue) => {
        const value = String(row.getValue(columnId) ?? '').toLowerCase()
        return value.includes(String(filterValue).toLowerCase())
      },
      sortingFn: (rowA, rowB) => {
        const nameA = rowA.original.filename.toLowerCase()
        const nameB = rowB.original.filename.toLowerCase()
        return nameA.localeCompare(nameB)
      }
    }, {
      id: "date",
      header: t`Date`,
      cell: ({ row }) => {
        return <span className="whitespace-nowrap font-mono tabular-nums text-[13px] text-muted-foreground">{row.original.upload_datetime}</span>
      }
    }, {
      id: "token",
      header: t`Token`,
      cell: ({ row }) => {
        const tokenCount = Number(row.original.totalTokens)
        return <span className="whitespace-nowrap font-mono tabular-nums text-[13px]">{Number.isFinite(tokenCount) ? tokenCount.toLocaleString("en-US") : row.original.totalTokens}</span>
      }
    }, {
      id: "access",
      header: t`Access`,
      cell: ({ row }) => (
        <span className="text-sm text-muted-foreground">
          {row.original.s3_bucket === "users" ? t`Private` : t`Common`}
        </span>
      )
    }, {
      id: "status",
      header: t`Status`,
      cell: () => (
        <span className="inline-flex items-center gap-2 rounded-full bg-emerald-500/10 px-2.5 py-1 text-xs font-medium text-emerald-700 dark:text-emerald-400">
          <span aria-hidden="true" className="size-1.5 rounded-full bg-emerald-500 dark:bg-emerald-400" />
          <Trans>Indexed</Trans>
        </span>
      )
    }]


    const actions: ColumnDef<Document> = {
      id: "actions",
      header: () => <div className="text-right"><Trans>Actions</Trans></div>,
      cell: ({ row }) => {
        const document = row.original
        const canDelete = (user?.permissions?.upload_common && document.s3_bucket === "shared") || (user?.permissions?.upload_private && document.s3_bucket === "users")
        return (
          <div className="flex justify-end">
            <ConfirmDialog action={"delete"} objectName={`the document`} onSubmit={() => deleteDocument(document)}>
              <Button variant="ghost" size="xs" className="text-muted-foreground/40 opacity-0 transition-opacity duration-200 group-hover:opacity-100 group-focus-within:opacity-100 focus-visible:opacity-100 disabled:opacity-0 hover:text-destructive" disabled={!canDelete} aria-label={t`Delete document`}>
                <Trash2 className="h-4 w-4" />
              </Button>
            </ConfirmDialog>
          </div>
        )
      }
    }

    return [...main, actions]
  }, [user])
  
  const table = useReactTable({
    data: documents,
    columns: columns,
    getPaginationRowModel: getPaginationRowModel(),
    getFilteredRowModel: getFilteredRowModel(),
    getSortedRowModel: getSortedRowModel(),
    getCoreRowModel: getCoreRowModel(),
    onColumnFiltersChange: setColumnFilters,
    onSortingChange: setColumnSorting,
    state: {
      sorting: columnSorting,
      columnFilters
    }
  })

  return (
    <div className="grid gap-4 w-full">
      <div className="flex flex-col gap-3 sm:flex-row sm:items-center sm:justify-between">
        <DataTableFilter table={table} column={"filename"} columnName={t`Name`} className="bg-card ring-offset-card sm:max-w-sm"/>
        <UploadDocumentsCard />
      </div>
      <DataTable
        loading={loading}
        columns={columns}
        table={table}
        className="overflow-visible rounded-none border-0 [&_thead_tr]:border-border [&_tbody_tr]:group [&_tbody_tr]:transition-colors [&_tbody_tr]:duration-200 [&_tbody_tr:hover]:bg-zinc-50/80 dark:[&_tbody_tr:hover]:bg-zinc-800/40 [&_th]:h-10 [&_th]:px-4 [&_th]:text-[11px] [&_th]:font-semibold [&_th]:uppercase [&_th]:tracking-wide [&_td]:px-4 [&_td]:py-3"
      />
      <DataTablePagination table={table} paginationSelectorClassName="bg-card ring-offset-card"/>
    </div>
  )
}

function DocumentsTableCard() {
  const socket = useSocket()
  const data = useLoaderData() as unknown as { documents: Promise<Document[]> }

  // Initialize state with the promise from the loader
  const [documentsPromise, setDocumentsPromise] = useState<Promise<Document[]>>(data.documents)

  // this is needed to refresh the component after the load of the page such as when delete operation happens
  useEffect(() => {
    startTransition(() => setDocumentsPromise(data.documents))
  }, [data.documents])

  // this is refreshing the component as something on the socket comes
  useEffect(() => {
    if (!socket) return;
    const eventName = "current_doc_processing"

    const handleEvent = () => {
      setDocumentsPromise(getDocuments())
    }

    socket.on(eventName, handleEvent)

    return () => {
        socket.off(eventName, handleEvent)
    }
  }, [socket])
  
  return (
    <div className="grid w-full gap-8">
      <header className="space-y-2">
        <h1 className="text-2xl font-semibold tracking-tight">
          <Trans>Uploaded documents</Trans>
        </h1>
        <p className="text-sm text-muted-foreground"><Trans>Manage documents in your knowledge base.</Trans></p>
      </header>
        <Suspense
          fallback={<DocumentTable loading documents={[]}/>}
        >
          <Await resolve={documentsPromise} errorElement={<AsyncErrorAlert/>}>
          {(documents: Document[]) => {
              return <DocumentTable documents={documents}/>
            }}
          </Await>
        </Suspense>
    </div>
  )
}

export default DocumentsTableCard
