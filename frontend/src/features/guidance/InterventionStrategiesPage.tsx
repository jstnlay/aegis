import { ExternalLink, Lightbulb, Sparkles } from "lucide-react"
import { useMemo, useState } from "react"
import { Link } from "react-router-dom"

import {
  EmptyState,
  ErrorNote,
  LoadingState,
} from "@/components/feedback/Feedback"
import { Badge } from "@/components/ui/badge"
import { Button } from "@/components/ui/button"
import {
  Card,
  CardContent,
  CardDescription,
  CardHeader,
  CardTitle,
} from "@/components/ui/card"
import { Input } from "@/components/ui/input"
import { Label } from "@/components/ui/label"
import {
  useInterventionStrategies,
  useInterventionWordingDraft,
  type InterventionPriority,
  type InterventionWordingDraft,
  type StrategyPattern,
  type StudentStrategyRecommendation,
} from "@/features/guidance/api"
import { useTermFilter } from "@/features/terms/TermFilter"
import { normalizeApiError } from "@/lib/error"

const PRIORITY_LABELS: Record<InterventionPriority, string> = {
  high: "High priority",
  moderate: "Moderate priority",
  monitor: "Monitor",
}

const PRIORITY_VARIANTS: Record<
  InterventionPriority,
  "destructive" | "secondary" | "outline"
> = {
  high: "destructive",
  moderate: "secondary",
  monitor: "outline",
}

const PATTERN_LABELS: Record<StrategyPattern["kind"], string> = {
  risk: "Risk",
  academic: "Academic",
  attendance: "Attendance",
  behavior: "Behavior",
}

/**
 * Deterministic intervention strategies drawn from each student's recorded
 * academic, attendance, behavioral and risk patterns. The page is read-only:
 * a counselor reviews the reasoning, then opens the student or intervention
 * page to act. The optional assistant draft rewords the same reviewed steps;
 * it changes nothing else and is not saved.
 */
function RecommendationCard({
  recommendation,
  termId,
}: {
  recommendation: StudentStrategyRecommendation
  termId: string | null
}) {
  const {
    id,
    name,
    student_id: studentId,
    section,
    grade_level: gradeLevel,
    priority,
    goal,
    review_in_days: reviewInDays,
    patterns,
    strategies,
  } = recommendation

  const wording = useInterventionWordingDraft(termId)
  const [drafted, setDrafted] = useState<InterventionWordingDraft | null>(null)

  const steps = drafted?.strategies ?? strategies
  const placement = [section, gradeLevel].filter(Boolean).join(" · ")
  const profileUrl = `/app/students/${id}`
  const planUrl = `/app/interventions?student=${encodeURIComponent(id)}`

  return (
    <Card data-student-id={studentId}>
      <CardHeader className="gap-2">
        <div className="flex flex-wrap items-start justify-between gap-3">
          <div className="min-w-0 space-y-1">
            <p className="text-xs font-semibold uppercase tracking-wide text-muted-foreground">
              Intervention plan
            </p>
            <CardTitle className="text-base">
              <Link
                to={profileUrl}
                className="hover:underline focus-visible:underline"
              >
                {name}
              </Link>
            </CardTitle>
            <CardDescription>
              {studentId}
              {placement ? ` · ${placement}` : ""}
            </CardDescription>
          </div>
          <Badge variant={PRIORITY_VARIANTS[priority]}>
            {PRIORITY_LABELS[priority]}
          </Badge>
        </div>
      </CardHeader>

      <CardContent className="space-y-4">
        {goal || reviewInDays ? (
          <div className="rounded-md border bg-muted/30 p-3">
            {goal ? (
              <>
                <h3 className="text-xs font-semibold uppercase tracking-wide text-muted-foreground">
                  Plan goal for {name}
                </h3>
                <p className="mt-1 text-sm font-medium">{goal}</p>
              </>
            ) : null}
            {reviewInDays ? (
              <p className="mt-1 text-xs text-muted-foreground">
                Review progress within {reviewInDays} days.
              </p>
            ) : null}
          </div>
        ) : null}

        <div>
          <h3 className="text-xs font-semibold uppercase tracking-wide text-muted-foreground">
            Recorded patterns
          </h3>
          <ul className="mt-2 space-y-1">
            {patterns.map((pattern, index) => (
              <li key={`${pattern.kind}-${index}`} className="text-sm">
                <span className="font-medium">
                  {PATTERN_LABELS[pattern.kind]}
                </span>
                <span className="text-muted-foreground">
                  : {pattern.detail}
                </span>
              </li>
            ))}
          </ul>
        </div>

        <div>
          <div className="flex flex-wrap items-center justify-between gap-2">
            <h3 className="text-xs font-semibold uppercase tracking-wide text-muted-foreground">
              Plan steps
            </h3>
            {drafted ? (
              <Button
                type="button"
                size="xs"
                variant="ghost"
                onClick={() => setDrafted(null)}
              >
                Use reviewed wording
              </Button>
            ) : (
              <Button
                type="button"
                size="xs"
                variant="outline"
                disabled={wording.isPending}
                onClick={() =>
                  wording.mutate(id, { onSuccess: setDrafted })
                }
              >
                <Sparkles aria-hidden="true" />
                {wording.isPending ? "Drafting…" : "Draft wording with AI"}
              </Button>
            )}
          </div>
          <p className="mt-1 text-xs text-muted-foreground">
            Select a step to open a new intervention plan prefilled for {name}.
          </p>
          {wording.isError ? (
            <div className="mt-2">
              <ErrorNote message={normalizeApiError(wording.error).message} />
            </div>
          ) : null}
          {drafted ? (
            <p className="mt-2 rounded-md border bg-muted/30 p-2 text-xs text-muted-foreground">
              {drafted.source === "gemini"
                ? "Assistant wording. The steps are unchanged: review the reasoning before saving."
                : "The assistant is unavailable, so the reviewed wording is shown."}
            </p>
          ) : null}
          <ol className="mt-2 space-y-2">
            {steps.map((strategy, index) => {
              const stepNumber = strategy.order ?? index + 1
              const logistics = [strategy.owner, strategy.timeframe]
                .filter(Boolean)
                .join(" · ")
              return (
                <li key={`${strategy.pattern}-${index}`}>
                  <Link
                    to={planUrl}
                    className="group block rounded-md border p-3 transition hover:bg-muted/50 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring"
                  >
                    <span className="flex items-start justify-between gap-2">
                      <span className="text-sm font-medium group-hover:underline">
                        Step {stepNumber}: {strategy.title}
                      </span>
                      <ExternalLink
                        className="mt-0.5 size-3.5 shrink-0 text-muted-foreground"
                        aria-hidden="true"
                      />
                    </span>
                    <span className="mt-1 block text-sm text-muted-foreground">
                      {strategy.reason}
                    </span>
                    {logistics ? (
                      <span className="mt-1 block text-xs text-muted-foreground">
                        {logistics}
                      </span>
                    ) : null}
                  </Link>
                </li>
              )
            })}
          </ol>
        </div>

        <div className="flex flex-wrap gap-2">
          <Button asChild size="xs" variant="outline">
            <Link to={profileUrl}>View student profile</Link>
          </Button>
          <Button asChild size="xs">
            <Link to={planUrl}>
              Open intervention plan
              <ExternalLink aria-hidden="true" />
            </Link>
          </Button>
        </div>
      </CardContent>
    </Card>
  )
}

export function InterventionStrategiesPage() {
  const { termId } = useTermFilter()
  const query = useInterventionStrategies(termId)
  const [search, setSearch] = useState("")

  const rows = useMemo(
    () => query.data?.recommendations ?? [],
    [query.data]
  )

  const visible = useMemo(() => {
    const needle = search.trim().toLowerCase()
    if (!needle) return rows
    return rows.filter((row) =>
      [row.name, row.student_id, row.section ?? "", row.grade_level ?? ""]
        .join(" ")
        .toLowerCase()
        .includes(needle)
    )
  }, [rows, search])

  return (
    <div className="guidance-page space-y-6">
      <div className="guidance-page-heading flex flex-col gap-1">
        <div className="flex items-center gap-3">
          <Lightbulb
            className="size-5 text-muted-foreground"
            aria-hidden="true"
          />
          <h2 className="text-2xl font-bold text-foreground">
            Intervention Strategies
          </h2>
        </div>
        <p className="text-sm text-muted-foreground">
          A proposed intervention plan for each student from their recorded
          academic, attendance, behavioral and risk patterns. Select a step or
          button to open a prefilled plan in Interventions. You can also ask
          the assistant to reword the steps for one student; it changes the
          wording only, and nothing is saved here.
        </p>
      </div>

      {query.isLoading ? (
        <Card>
          <CardContent>
            <LoadingState label="Loading intervention strategies" />
          </CardContent>
        </Card>
      ) : query.isError ? (
        <ErrorNote message={normalizeApiError(query.error).message} />
      ) : (
        <Card>
          <CardHeader className="gap-3">
            <div className="space-y-1">
              <CardTitle>Student intervention plans</CardTitle>
              <CardDescription>
                Showing {visible.length} of {rows.length} plans
                {query.data?.term ? ` in ${query.data.term}` : ""}. Students
                whose only record is an attendance absence are left out.
              </CardDescription>
            </div>
            <div className="max-w-sm space-y-1.5">
              <Label htmlFor="strategies-search">Search</Label>
              <Input
                id="strategies-search"
                type="search"
                value={search}
                placeholder="Name, student code, section or grade"
                onChange={(event) => setSearch(event.target.value)}
              />
            </div>
          </CardHeader>

          <CardContent>
            {rows.length === 0 ? (
              <EmptyState message="No student has a recorded risk alert, finalized weak grade, behavioral warning or active intervention in this term. If grades were just imported, finalize them first." />
            ) : visible.length === 0 ? (
              <EmptyState message="No student matches this search." />
            ) : (
              <div className="space-y-4">
                {visible.map((recommendation) => (
                  <RecommendationCard
                    key={recommendation.id}
                    recommendation={recommendation}
                    termId={termId}
                  />
                ))}
              </div>
            )}
          </CardContent>
        </Card>
      )}
    </div>
  )
}
