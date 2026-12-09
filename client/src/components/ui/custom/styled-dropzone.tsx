import Dropzone, { DropzoneProps } from 'react-dropzone';
import {File, FileText, FileUp } from 'lucide-react';
import { ReactNode } from 'react';
import { Trans } from '@lingui/react/macro';

export function FiletypeIcon({ type }: { type: string }) {
  switch (type) {
    case type.match(/^application\/.*/)?.input:
      return <FileText className="mr-2 h-4 w-4 text-muted-foreground" />

    default:
      return <File className="mr-2 h-4 w-4 text-muted-foreground" />
  }
}

export function HumanReadableFileSize({ size }: { size: number }) {
  const i = size == 0 ? 0 : Math.floor(Math.log(size) / Math.log(1000))
  return (
    <>
      {+((size / Math.pow(1000, i)).toFixed(2)) * 1 + ' ' + ['B', 'kB', 'MB', 'GB', 'TB'][i]}
    </>
  )
}

export function StyledDropzone({ value, onDrop, accept, renderFile, disabled = false, showDropzone = true }: {
  value: File[]
  onDrop: DropzoneProps["onDrop"]
  accept: DropzoneProps["accept"]
  renderFile?: (file: File, index: number) => ReactNode
  disabled?: boolean
  showDropzone?: boolean
}) {
  return (
    <div className="space-y-3">
      {showDropzone && (
        <Dropzone onDrop={onDrop} accept={accept} disabled={disabled}>
          {({getRootProps, getInputProps, isDragActive}) => (
            <div
              {...getRootProps()}
              className={`flex min-h-28 w-full justify-center rounded-xl border border-dashed p-6 transition-colors focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring focus-visible:ring-offset-2 ${
                disabled
                  ? "cursor-not-allowed border-border bg-muted/30 opacity-60"
                  : isDragActive
                    ? "cursor-copy border-zinc-500 bg-zinc-100 dark:border-zinc-400 dark:bg-zinc-800"
                    : "cursor-pointer border-zinc-300 bg-zinc-50/60 hover:border-zinc-400 hover:bg-zinc-50 dark:border-zinc-700 dark:bg-zinc-900/30 dark:hover:border-zinc-600 dark:hover:bg-zinc-900/60"
              }`}
            >
              <input {...getInputProps()} />
              <div className="flex flex-col items-center space-y-2 text-center text-sm text-muted-foreground">
                <FileUp className="h-5 w-5" />
                <p>
                  {disabled
                    ? <Trans>Processing your documents…</Trans>
                    : <Trans>
                        Upload your files by dragging them here or clicking to browse your files.
                      </Trans>}
                </p>
              </div>
            </div>
          )}
        </Dropzone>
      )}
      {value.length > 0 && (
        <ul className="flex flex-col space-y-2">
         {value?.map((f, index) => (
            <li key={f.name}>
              {(renderFile && renderFile(f, index)) ?? (
                <div className="flex items-center rounded-lg border border-border/80 bg-background p-3 text-sm transition-colors hover:bg-muted/30">
                  <FiletypeIcon type={f.type} />
                  {f.name}
                  <span className="ml-auto">
                    <HumanReadableFileSize size={f.size} />
                  </span>
                </div>
              )}
            </li>
          ))}
        </ul>
      )}
    </div>
  )
}
