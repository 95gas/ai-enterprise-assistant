import {
  FileCode2,
  FileImage,
  FileJson2,
  FileSpreadsheet,
  FileText,
} from "lucide-react"

function ChatAttachmentIcon({ filename, className = "h-7 w-7" }: {
  filename: string
  className?: string
}) {
  const extension = filename.split(".").pop()?.toLowerCase()
  const iconClassName = `${className} shrink-0`

  if (["png", "jpg", "jpeg", "webp", "bmp"].includes(extension ?? "")) {
    return <FileImage className={iconClassName} aria-hidden="true" />
  }
  if (["xlsx", "xls", "csv"].includes(extension ?? "")) {
    return <FileSpreadsheet className={iconClassName} aria-hidden="true" />
  }
  if (["py", "js", "ts", "tsx", "jsx", "html", "css"].includes(extension ?? "")) {
    return <FileCode2 className={iconClassName} aria-hidden="true" />
  }
  if (["json", "toml", "yaml", "yml"].includes(extension ?? "")) {
    return <FileJson2 className={iconClassName} aria-hidden="true" />
  }
  return <FileText className={iconClassName} aria-hidden="true" />
}

export default ChatAttachmentIcon
