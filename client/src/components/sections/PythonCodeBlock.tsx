import { useEffect, useMemo, useState } from "react"
import { Children, isValidElement, type ReactNode } from "react"
import {
  ChevronDown,
  ChevronRight,
  Clipboard,
  Download,
} from "lucide-react"
import copy from "copy-to-clipboard"
import { toast } from "sonner"
import { Button } from "@/components/ui/button"

type TestResult = {
  passed?: boolean
  summary?: string
  stdout?: string
  stderr?: string
  failures?: string
  timed_out?: boolean
}

export function PythonMarkdownFence({ children, isStreaming = false }: {
  children?: ReactNode
  isStreaming?: boolean
}) {
  const child = Children.toArray(children).find(isValidElement)
  const childProps = child?.props as { children?: ReactNode; className?: string } | undefined
  const className = childProps?.className ?? ""
  const language = className.match(/language-([^\s]+)/)?.[1] ?? "text"
  const code = Children.toArray(childProps?.children).map((part) => typeof part === "string" ? part : "").join("")
  return <PythonCodeBlock code={code} language={language} autoCollapse isStreaming={isStreaming} />
}

export function PythonCodeBlock({
  code,
  language,
  autoCollapse = false,
  isStreaming = false,
}: {
  code: string
  language: string
  autoCollapse?: boolean
  isStreaming?: boolean
}) {
  const lineCount = useMemo(() => Math.max(1, code.replace(/\n$/, "").split("\n").length), [code])
  const isTestResult = language === "test-result"
  const [collapsed, setCollapsed] = useState(autoCollapse && !isStreaming && lineCount > 25)
  const [userToggled, setUserToggled] = useState(false)
  const [resultOpen, setResultOpen] = useState(false)
  const [testResult, setTestResult] = useState<TestResult>()

  useEffect(() => {
    if (!isStreaming && autoCollapse && !userToggled && lineCount > 25) setCollapsed(true)
  }, [autoCollapse, isStreaming, lineCount, userToggled])

  useEffect(() => {
    if (!isTestResult) return
    try {
      setTestResult(JSON.parse(code) as TestResult)
    } catch {
      setTestResult({ passed: false, summary: "Test result unavailable", stdout: code })
    }
  }, [code, isTestResult])

  if (isTestResult) {
    const passed = Boolean(testResult?.passed)
    return (
      <section className="my-3 overflow-hidden rounded-lg border border-border/80 bg-slate-950/70 text-slate-100" aria-label="Python test results">
        <button
          type="button"
          className="flex w-full items-center gap-2 px-3 py-2 text-left hover:bg-white/5"
          aria-expanded={resultOpen}
          onClick={() => setResultOpen((open) => !open)}
        >
          {resultOpen ? <ChevronDown className="size-4" /> : <ChevronRight className="size-4" />}
          <span className={`rounded-full px-2 py-0.5 text-xs font-semibold ${passed ? "bg-emerald-500/15 text-emerald-300" : "bg-red-500/15 text-red-300"}`}>
            {passed ? "Passed" : "Failed"}
          </span>
          <span className="min-w-0 flex-1 truncate text-sm">{testResult?.summary ?? "Python tests"}</span>
        </button>
        {resultOpen && (
          <pre className="max-h-80 overflow-auto border-t border-white/10 px-3 py-3 text-xs leading-relaxed text-slate-300">
            {(testResult?.failures || testResult?.stdout || testResult?.stderr || "No test output.").trim()}
          </pre>
        )}
      </section>
    )
  }

  const languageLabel = language || "code"
  const isPythonFile = language === "python-file"
  const preview = code.split("\n").slice(0, 3).join("\n")
  const hiddenLineCount = Math.max(0, lineCount - preview.split("\n").length)
  return (
    <section className={`my-3 min-w-0 overflow-hidden rounded-lg border bg-slate-950/80 text-slate-100 shadow-sm ${collapsed ? "border-blue-400/50" : "border-slate-700/80"}`}>
      <header className="flex min-h-10 flex-wrap items-center gap-2 border-b border-slate-700/70 bg-slate-900/90 px-2 py-1">
        <Button
          type="button"
          size="icon"
          variant="ghost"
          className="size-7 text-slate-300 hover:bg-white/10 hover:text-white"
          aria-label={collapsed ? "Expand code block" : "Collapse code block"}
          aria-expanded={!collapsed}
          onClick={() => { setUserToggled(true); setCollapsed((value) => !value) }}
        >
          {collapsed ? <ChevronRight /> : <ChevronDown />}
        </Button>
        <span className="rounded bg-blue-400/10 px-2 py-0.5 font-mono text-[11px] text-blue-200">{isPythonFile ? "Python file" : languageLabel}</span>
        <span className="rounded-full bg-white/5 px-2 py-0.5 text-[11px] text-slate-400">{lineCount} {lineCount === 1 ? "line" : "lines"}</span>
        {collapsed && <span className="rounded-full bg-blue-400/10 px-2 py-0.5 text-[11px] text-blue-200">Preview</span>}
        <div className="ml-auto flex items-center gap-1">
          {isPythonFile && (
            <Button
              type="button"
              size="xs"
              variant="ghost"
              className="h-7 px-2 text-xs text-slate-300 hover:bg-white/10 hover:text-white"
              aria-label="Download Python file"
              onClick={() => {
                const blob = new Blob([code.endsWith("\n") ? code : `${code}\n`], {
                  type: "text/x-python;charset=utf-8",
                })
                const url = URL.createObjectURL(blob)
                const anchor = document.createElement("a")
                anchor.href = url
                anchor.download = "generated_code.py"
                document.body.appendChild(anchor)
                anchor.click()
                anchor.remove()
                window.setTimeout(() => URL.revokeObjectURL(url), 1_000)
              }}
            >
              <Download /> Download .py
            </Button>
          )}
          <Button type="button" size="xs" variant="ghost" className="h-7 px-2 text-xs text-slate-300 hover:bg-white/10 hover:text-white" onClick={() => { copy(code); toast.info("Code copied to clipboard") }}>
            <Clipboard /> Copy
          </Button>
        </div>
      </header>
      <div className={`relative overflow-hidden ${collapsed ? "max-h-20" : ""}`}>
        <pre className="overflow-auto px-4 py-3 text-xs leading-5 text-slate-200"><code>{collapsed ? preview : code}</code></pre>
        {collapsed && <div className="pointer-events-none absolute inset-x-0 bottom-0 h-8 bg-gradient-to-t from-slate-950 to-transparent" />}
      </div>
      {collapsed && (
        <button
          type="button"
          className="flex w-full items-center justify-center gap-2 border-t border-blue-400/20 bg-blue-400/[0.06] px-3 py-2 text-xs font-medium text-blue-200 transition-colors hover:bg-blue-400/[0.12] hover:text-white focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-inset focus-visible:ring-blue-300"
          aria-label={`Show all code, ${hiddenLineCount} more ${hiddenLineCount === 1 ? "line" : "lines"}`}
          onClick={() => { setUserToggled(true); setCollapsed(false) }}
        >
          <ChevronDown className="size-4" />
          <span>Show all code</span>
          <span className="text-blue-200/70">· {hiddenLineCount} more {hiddenLineCount === 1 ? "line" : "lines"}</span>
        </button>
      )}
    </section>
  )
}
