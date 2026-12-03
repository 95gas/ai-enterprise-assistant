/**
 * Phase 45.D — persistent collapsible trace block.
 *
 * Renders below every persisted assistant message in the chat
 * history. Reads `message.metadata.actions` (populated by the
 * backend at end-of-turn) and produces a `<details>` block whose
 * collapsed summary line shows the headline numbers
 * ("Trace — 3 steps · 1.4 s · 600 tokens") and whose expanded
 * body renders the same chip layout the in-flight chip-row uses
 * — reasoning sub-row on top, action chips below.
 *
 * The live in-flight chip-row (`AgentActionRow.tsx`) sits above
 * the streaming bubble during a turn and clears on envelope
 * arrival (EW-44.6). This block is the *persisted* analogue:
 * available on every past message so an operator can replay how
 * the agent answered a question two hours ago.
 *
 * Both rows share the same chip render (`AgentActionRow`-style
 * `<Badge>` markup); the differences are:
 *
 * - This block is per-message + collapsible (defaults closed).
 * - Frames come from `metadata.actions` (in-memory rehydration)
 *   rather than the live Socket.IO stream.
 * - The component is self-contained: no parent state, no event
 *   listeners. Pure render off the persisted shape.
 *
 * Wire contract pinned by
 * `tests/agents/test_persistent_trace_round_trip.py` in
 * project-ask; see `docs/guides/agent-trace-replay.md` for the
 * full design note.
 */

import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Tooltip, TooltipContent, TooltipProvider, TooltipTrigger } from "@/components/ui/tooltip";
import { Trans } from "@lingui/react/macro";
import { PersistedAgentActionFrame } from "@/lib/types/Message";
import { cn } from "@/lib/utils";
import {
  AlertTriangle,
  Brain,
  CheckCircle2,
  Clock,
  Info,
  LoaderCircle,
  Settings2,
} from "lucide-react";
import { ReactNode } from "react";

function PhaseIcon({
  phase,
  tool_name,
}: {
  phase: PersistedAgentActionFrame["phase"];
  tool_name: string;
}): ReactNode {
  if (tool_name === "reasoning" && phase !== "complete") {
    return <Brain className="size-3" aria-hidden />;
  }
  switch (phase) {
    case "summary":
      return <Settings2 className="size-3" aria-hidden />;
    case "start":
      return <LoaderCircle className="size-3" aria-hidden />;
    case "complete":
      return <CheckCircle2 className="size-3" aria-hidden />;
    case "error":
      return <AlertTriangle className="size-3" aria-hidden />;
    case "awaiting_approval":
      // Phase 48.A — persisted trace shows that a HITL pause happened
      // historically. No spinner (the wait is over) — just a clock
      // icon next to the amber styling.
      return <Clock className="size-3" aria-hidden />;
  }
}

function phaseClassname(
  phase: PersistedAgentActionFrame["phase"],
  tool_name: string,
): string {
  if (tool_name === "reasoning") {
    return "border-dashed bg-muted/30 text-muted-foreground italic";
  }
  switch (phase) {
    case "summary":
      return "border-dashed bg-muted/40";
    case "start":
      return "bg-muted/60";
    case "complete":
      return "bg-muted/40 text-muted-foreground";
    case "error":
      return "bg-destructive/15 text-destructive border-destructive/30";
    case "awaiting_approval":
      return "bg-amber-50 text-amber-900 border-amber-300 dark:bg-amber-950/40 dark:text-amber-200 dark:border-amber-800";
  }
}

/**
 * Same collapse rule the live chip-row uses: paired
 * (start, complete/error) frames share an id; keep only the
 * latest. Reasoning frames get unique ids per block so they
 * all survive.
 */
function collapseFrames(
  frames: PersistedAgentActionFrame[],
): PersistedAgentActionFrame[] {
  const latestById = new Map<string, PersistedAgentActionFrame>();
  const firstSeenAt = new Map<string, string>();
  for (const frame of frames) {
    if (!firstSeenAt.has(frame.id)) firstSeenAt.set(frame.id, frame.ts);
    latestById.set(frame.id, frame);
  }
  return Array.from(latestById.values()).sort((a, b) => {
    const aFirstSeen = firstSeenAt.get(a.id) ?? a.ts;
    const bFirstSeen = firstSeenAt.get(b.id) ?? b.ts;
    return aFirstSeen.localeCompare(bFirstSeen);
  });
}

function isRedactedFrame(frame: PersistedAgentActionFrame): boolean {
  const marker = /<REDACTED>/i;
  return [frame.tool_name, frame.label, frame.message, frame.detail].some(
    (value) => typeof value === "string" && marker.test(value),
  );
}

function isOverallCompletionFrame(frame: PersistedAgentActionFrame): boolean {
  return frame.tool_name === "orchestrator"
    && frame.phase === "complete"
    && frame.message === "Response completed";
}

function compactTokens(n: number): string {
  if (n >= 1000) return `${(n / 1000).toFixed(1)}k`;
  return String(n);
}

function formatDuration(ms: number): string {
  if (ms >= 60_000) {
    const minutes = Math.floor(ms / 60_000);
    const seconds = ((ms % 60_000) / 1000).toFixed(1);
    return `${minutes} min ${seconds} s`;
  }
  if (ms >= 1000) return `${(ms / 1000).toFixed(2)} s`;
  return `${ms} ms`;
}

/**
 * The planning frame's `detail` is a compact `key=value; key=value` string
 * (e.g. `available=...; selected=document_search; why=document_search: ...`).
 * Split on `; ` only when the next segment starts a known key so that
 * semicolons inside a "why" clause stay with their value.
 */
function formatReasoningDetail(detail: string): { label: string; value: string }[] {
  return detail
    .split(/;\s+(?=(?:available|selected|why|fast-path)=)/)
    .map((part) => {
      const separator = part.indexOf("=");
      if (separator === -1) return { label: "", value: part };
      return { label: part.slice(0, separator), value: part.slice(separator + 1) };
    });
}

function ReasoningLabel({ label }: { label: string }): ReactNode {
  switch (label) {
    case "available":
      return <Trans>Available tools</Trans>;
    case "selected":
      return <Trans>Selected tools</Trans>;
    case "why":
      return <Trans>Why</Trans>;
    default:
      return <>{label}</>;
  }
}

function getTotalDuration(
  frames: PersistedAgentActionFrame[],
  steps: PersistedAgentActionFrame[],
): number {
  const timestamps = frames
    .filter((frame) => frame.phase === "start" || frame.phase === "complete" || frame.phase === "error")
    .map((frame) => Date.parse(frame.ts))
    .filter(Number.isFinite);
  if (timestamps.length >= 2) {
    return Math.max(...timestamps) - Math.min(...timestamps);
  }
  return steps.reduce((total, frame) => total + (frame.duration_ms ?? 0), 0);
}

function TelemetryBadge({ frame }: { frame: PersistedAgentActionFrame }) {
  const parts: string[] = [];
  if (
    (frame.tokens_in !== null && frame.tokens_in !== undefined && frame.tokens_in > 0) ||
    (frame.tokens_out !== null && frame.tokens_out !== undefined && frame.tokens_out > 0)
  ) {
    parts.push(
      `${compactTokens(frame.tokens_in ?? 0)} in / ${compactTokens(frame.tokens_out ?? 0)} out`,
    );
  }
  if (parts.length === 0) return null;
  return (
    <span className="ml-1 text-[10px] tabular-nums text-muted-foreground/70 whitespace-nowrap">
      · {parts.join(" · ")}
    </span>
  );
}

/**
 * Phase 48.D — budget-utilisation indicator on the persisted summary
 * chip. The live `AgentActionRow` shows a streaming-forecast badge
 * (`"≈ 1.2k expected"`) DURING streaming; once the turn is done,
 * what the user wants to see in history is "how much of my budget
 * did I actually use" — a percentage of the per-turn ceiling.
 *
 * Renders only when both `meta.max_output_tokens` (the per-turn
 * budget from Phase 47.G) AND a known `tokens_out` are present.
 * Older trace records that pre-date Phase 47.G simply omit the
 * badge.
 *
 * The badge uses amber styling when usage exceeds 80% so a user
 * scrolling through history can spot turns that came close to the
 * ceiling.
 */
function BudgetBadge({
  frame,
  totalTokensOut,
}: {
  frame: PersistedAgentActionFrame;
  /** Total output tokens for the whole turn (from the chat envelope).
   * Per-frame tokens_out on the summary chip is engine-dependent
   * and often null; the envelope total is the authoritative number. */
  totalTokensOut: number;
}) {
  const budget = frame.meta?.max_output_tokens;
  if (typeof budget !== "number" || budget <= 0) return null;
  if (totalTokensOut <= 0) return null;
  // Phase 50.E — no silent clamp. If a turn overshot the configured
  // budget (chunked summary chips that exceed `max_output_tokens` by
  // a multiple) we want the operator to see the real number, not a
  // capped 999% — the warn styling already makes overruns visible at
  // a glance, and 1234% is the actionable signal.
  const pct = Math.round((totalTokensOut / budget) * 100);
  const warn = pct >= 80;
  const over = pct > 100;
  return (
    <span
      className={cn(
        "ml-1 text-[10px] tabular-nums whitespace-nowrap",
        warn ? "text-amber-600 dark:text-amber-400 font-medium" : "text-muted-foreground/70",
      )}
      data-testid="persisted-budget-badge"
      role={over ? "status" : undefined}
      aria-label={
        over
          ? `Output-token budget overrun: ${totalTokensOut} of ${budget} (${pct}%).`
          : `${pct}% of output-token budget used`
      }
      title={`${totalTokensOut} of ${budget} output-token budget used (${pct}%)`}
    >
      · {pct}% of budget
    </span>
  );
}

function ChipBadge({
  frame,
  totalTokensOut,
}: {
  frame: PersistedAgentActionFrame;
  totalTokensOut: number;
}) {
  const isSummary = frame.phase === "summary";
  const chip = (
    <Badge
      variant="outline"
      className={cn(
        "px-2 py-1 text-xs font-normal inline-flex items-center gap-1.5 min-w-0 max-w-full",
        phaseClassname(frame.phase, frame.tool_name),
      )}
      data-phase={frame.phase}
      data-tool={frame.tool_name || "summary"}
    >
      <PhaseIcon phase={frame.phase} tool_name={frame.tool_name} />
      <span className="min-w-0 whitespace-normal break-words" style={{ overflowWrap: "anywhere" }}>
        {frame.message}
      </span>
      <TelemetryBadge frame={frame} />
      {isSummary && (
        <BudgetBadge frame={frame} totalTokensOut={totalTokensOut} />
      )}
    </Badge>
  );
  if (!frame.detail) return chip;
  return (
    <Tooltip>
      <TooltipTrigger asChild>{chip}</TooltipTrigger>
      <TooltipContent side="top" className="text-xs max-w-md break-words">
        {frame.detail}
      </TooltipContent>
    </Tooltip>
  );
}

/** Displays per-turn token usage, runtime, and ordered agent steps. */
export function PersistentTraceBlock({
  frames,
  tokensIn,
  tokensOut,
}: {
  frames: PersistedAgentActionFrame[];
  tokensIn: number;
  tokensOut: number;
}) {
  if (!frames || frames.length === 0) return null;

  const visibleFrames = frames.filter(
    (frame) => !isRedactedFrame(frame) && !isOverallCompletionFrame(frame),
  );
  if (visibleFrames.length === 0) return null;
  const collapsed = collapseFrames(visibleFrames);
  const steps = collapsed.filter((frame) => frame.phase !== "summary");
  // The planning frame carries the routing decision in `detail`: which
  // specialist was selected and why. Surface it in the response-details
  // panel instead of hiding it behind a hover-only chip tooltip.
  const reasoningDetails = collapsed
    .filter((frame) => frame.tool_name === "reasoning" && frame.detail)
    .map((frame) => frame.detail as string);
  const totalTokens = tokensIn + tokensOut;
  const totalDuration = getTotalDuration(visibleFrames, steps);

  return (
    <div
      className="inline-flex"
      data-testid="persistent-trace-block"
    >
      <TooltipProvider delayDuration={250}>
      <Tooltip>
        <TooltipTrigger asChild>
          <Button
            type="button"
            variant="ghost"
            size="icon"
            className="h-8 w-8 text-muted-foreground"
            aria-label="Show response trace"
            data-testid="trace-info-button"
          >
            <Info className="size-4" aria-hidden />
          </Button>
        </TooltipTrigger>
        <TooltipContent side="top" align="start" className="max-h-[85vh] w-[min(42rem,calc(100vw_-_2rem))] overflow-y-auto p-4 text-left text-xs leading-relaxed">
          <div className="mb-3">
            <div className="font-medium"><Trans>Response details</Trans></div>
            <div className="mt-2 grid grid-cols-[max-content_minmax(0,1fr)] gap-x-1 gap-y-1 text-muted-foreground">
              <span><Trans>Total tokens</Trans>:</span>
              <span className="min-w-0 font-medium text-foreground">{totalTokens.toLocaleString()} ({tokensIn.toLocaleString()} in · {tokensOut.toLocaleString()} out)</span>
              <span><Trans>Total running time</Trans>:</span>
              <span className="font-medium text-foreground">{totalDuration > 0 ? formatDuration(totalDuration) : <Trans>Not available</Trans>}</span>
              <span><Trans>Steps</Trans>:</span>
              <span className="font-medium text-foreground">{steps.length}</span>
            </div>
          </div>
          {reasoningDetails.length > 0 && (
            <div className="mb-3 rounded-md border bg-muted/30 p-2" data-testid="persisted-reasoning-detail">
              <div className="font-medium"><Trans>Reasoning</Trans></div>
              <div className="mt-1 space-y-1">
                {reasoningDetails.map((detail, detailIndex) => (
                  <div key={detailIndex} className="whitespace-pre-wrap break-words">
                    {formatReasoningDetail(detail).map(({ label, value }, partIndex) => (
                      <div key={partIndex} className="min-w-0">
                        {label && (
                          <span className="font-medium text-foreground">
                            <ReasoningLabel label={label} />:{" "}
                          </span>
                        )}
                        <span className="text-muted-foreground break-words" style={{ overflowWrap: "anywhere" }}>{value}</span>
                      </div>
                    ))}
                  </div>
                ))}
              </div>
            </div>
          )}
          <div className="flex flex-col gap-2">
              {steps.length > 0 && (
                <ol
                  className="list-none space-y-2 p-0"
                  aria-label="agent execution trace"
                  data-testid="persistent-action-row"
                >
                  {steps.map((frame, index) => (
                    <li key={frame.id} className="grid grid-cols-[1.25rem_minmax(0,1fr)] items-start gap-1">
                      <span className="text-muted-foreground">{index + 1}.</span>
                      <div className="flex min-w-0 flex-wrap items-center gap-1">
                        <ChipBadge frame={frame} totalTokensOut={tokensOut} />
                        {frame.duration_ms !== null && frame.duration_ms !== undefined && (
                          <span className="text-muted-foreground">· {formatDuration(frame.duration_ms)}</span>
                        )}
                      </div>
                    </li>
                  ))}
                </ol>
              )}
          </div>
        </TooltipContent>
      </Tooltip>
      </TooltipProvider>
    </div>
  );
}
