export type Document = {
  filename: string
  s3_bucket: string
  s3_path: string
  og_uri: string | null
  upload_datetime: string
  uploaded_by: string
  totalTokens: number
}