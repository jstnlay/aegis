import { useState } from "react"
import {
  Bar,
  CartesianGrid,
  ComposedChart,
  Line,
  ResponsiveContainer,
  Tooltip,
  XAxis,
  YAxis,
} from "recharts"

import {
  ChartCard,
  ChartEmptyState,
  ChartFrame,
  ChartState,
} from "@/components/charts/ChartCard"
import {
  AXIS_COLOR,
  GRID_COLOR,
  formatCountValue,
} from "@/components/charts/chart-config"
import {
  useSchoolWideAttendanceByTerm,
  type AttendanceTermSummary,
} from "@/features/admin/api"
import { useTermFilter } from "@/features/terms/TermFilter"

const STATUS_SERIES = [
  { key: "present", label: "Present", color: "var(--chart-2)" },
  { key: "late", label: "Late", color: "var(--chart-4)" },
  { key: "absent", label: "Absent", color: "var(--destructive)" },
] as const

function percent(value: number | null): string {
  return value === null ? "—" : `${(value * 100).toFixed(1)}%`
}

/**
 * Attendance, term by term, then month by month inside the chosen term.
 *
 * The panel's request was explicit: the graph must not show one summary per
 * term and stop there. The term buttons are the first level; the bars below are
 * the selected term's months, so a within-term trend is visible instead of a
 * single aggregate.
 *
 * A term with no records stays selectable and says so. A term with one month
 * draws that month and says a trend needs more data — it never invents a flat
 * line from a single point.
 */
export function AttendanceTrendExplorer() {
  const query = useSchoolWideAttendanceByTerm()
  const { termId: globalTermId } = useTermFilter()
  const terms = query.data?.terms ?? []
  const [pickedId, setPickedId] = useState<string | null>(null)

  // The reader's click wins while that term still exists; otherwise open on
  // the term the rest of the app is reading, then the latest term with
  // records. Derived during render, so a refetch never fights the selection.
  const selected =
    terms.find((term) => term.term_id === pickedId) ??
    terms.find((term) => term.term_id === globalTermId) ??
    [...terms].reverse().find((term) => term.total > 0) ??
    terms[0] ??
    null
  const points = (selected?.months ?? []).map((month) => ({
    label: month.label,
    present: month.present,
    late: month.late,
    absent: month.absent,
    rate:
      month.attendance_rate === null
        ? null
        : Math.round(month.attendance_rate * 1000) / 10,
  }))
  const lowData = points.length === 1

  return (
    <ChartCard
      title="Attendance by term and month"
      description="Choose a term, then read its month-by-month attendance pattern."
      footer={
        selected
          ? `${formatCountValue(selected.total)} records in ${selected.term_name} · Attendance rate ${percent(selected.attendance_rate)}`
          : undefined
      }
    >
      <ChartState
        isLoading={query.isLoading}
        error={query.isError ? query.error : null}
        loadingLabel="Loading attendance terms"
        isEmpty={terms.length === 0}
        emptyMessage="No academic terms are recorded yet."
      >
        <div className="space-y-3">
          <div
            className="flex flex-wrap gap-2"
            role="group"
            aria-label="Academic term"
          >
            {terms.map((term) => {
              const isSelected = term.term_id === selected?.term_id
              return (
                <button
                  key={term.term_id}
                  type="button"
                  aria-pressed={isSelected}
                  onClick={() => setPickedId(term.term_id)}
                  className={[
                    "rounded-md border px-3 py-2 text-left text-sm transition-colors",
                    isSelected
                      ? "border-primary bg-primary/10 text-foreground"
                      : "border-border text-muted-foreground hover:bg-muted/60",
                  ].join(" ")}
                >
                  <span className="block font-medium">
                    {term.term_name} ({term.academic_year})
                  </span>
                  <span className="block text-xs">
                    {formatCountValue(term.total)} records ·{" "}
                    {percent(term.attendance_rate)}
                  </span>
                </button>
              )
            })}
          </div>

          {selected ? (
            <SelectedTerm
              term={selected}
              points={points}
              lowData={lowData}
            />
          ) : null}
        </div>
      </ChartState>
    </ChartCard>
  )
}

function SelectedTerm({
  term,
  points,
  lowData,
}: {
  term: AttendanceTermSummary
  points: {
    label: string
    present: number
    late: number
    absent: number
    rate: number | null
  }[]
  lowData: boolean
}) {
  if (term.total === 0) {
    return (
      <ChartEmptyState message={`No attendance is recorded for ${term.term_name}. Import the term's attendance to see a monthly trend.`} />
    )
  }

  return (
    <div className="space-y-2">
      <p className="text-sm font-medium">{term.term_name}</p>
      {lowData ? (
        <p
          role="status"
          className="rounded-md border border-dashed border-border bg-muted/40 px-3 py-2 text-xs text-muted-foreground"
        >
          Only one month is recorded for this term. Import the remaining months
          to see a trend.
        </p>
      ) : null}
      <ChartFrame
        height={260}
        label={`Stacked bars of monthly attendance in ${term.term_name}, with the attendance rate line. ${points
          .map(
            (point) =>
              `${point.label}: ${point.present} present, ${point.late} late, ${point.absent} absent, ${point.rate === null ? "no rate" : `${point.rate}%`}`
          )
          .join(". ")}.`}
      >
        <ResponsiveContainer width="100%" height="100%">
          <ComposedChart
            data={points}
            margin={{ top: 8, right: 8, bottom: 8, left: 0 }}
          >
            <CartesianGrid
              vertical={false}
              stroke={GRID_COLOR}
              strokeDasharray="2 5"
            />
            <XAxis
              dataKey="label"
              tick={{ fill: AXIS_COLOR, fontSize: 12 }}
              tickLine={false}
              axisLine={{ stroke: GRID_COLOR }}
              minTickGap={16}
            />
            <YAxis
              tick={{ fill: AXIS_COLOR, fontSize: 12 }}
              tickLine={false}
              axisLine={false}
              width={40}
              allowDecimals={false}
            />
            <YAxis
              yAxisId="rate"
              orientation="right"
              domain={[0, 100]}
              tick={{ fill: AXIS_COLOR, fontSize: 12 }}
              tickLine={false}
              axisLine={false}
              width={40}
              tickFormatter={(value: number) => `${value}%`}
            />
            <Tooltip
              content={({ active, payload, label }) => {
                if (!active || !payload?.length) return null
                const point = payload[0]!.payload as (typeof points)[number]
                return (
                  <div className="rounded-md border border-border bg-background p-2 text-sm shadow-sm">
                    <p className="font-medium">{label}</p>
                    <p className="text-muted-foreground">
                      Present: {formatCountValue(point.present)}
                    </p>
                    <p className="text-muted-foreground">
                      Late: {formatCountValue(point.late)}
                    </p>
                    <p className="text-muted-foreground">
                      Absent: {formatCountValue(point.absent)}
                    </p>
                    <p className="text-muted-foreground">
                      Attendance rate:{" "}
                      {point.rate === null ? "—" : `${point.rate}%`}
                    </p>
                  </div>
                )
              }}
            />
            {STATUS_SERIES.map((series) => (
              <Bar
                key={series.key}
                dataKey={series.key}
                name={series.label}
                stackId="attendance"
                fill={series.color}
                isAnimationActive={false}
              />
            ))}
            <Line
              yAxisId="rate"
              type="monotone"
              dataKey="rate"
              name="Attendance rate"
              stroke="var(--primary)"
              strokeWidth={2}
              dot={{ r: 3 }}
              connectNulls={false}
              isAnimationActive={false}
            />
          </ComposedChart>
        </ResponsiveContainer>
      </ChartFrame>
    </div>
  )
}
