import { createContext, useContext } from "react"

type UploadDialogContextValue = {
  openUploadDialog: () => void
  uploading: boolean
  setUploading: (uploading: boolean) => void
}

export const UploadDialogContext = createContext<UploadDialogContextValue | null>(null)

export function useDocumentsUploading() {
  const context = useContext(UploadDialogContext)
  if (!context) throw new Error("useDocumentsUploading must be used within UploadDocumentsProvider")
  return context.uploading
}
