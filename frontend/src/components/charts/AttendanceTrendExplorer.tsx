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
import { Label } from "@/components/ui/label"
import {
  Select,
  SelectContent,
  SelectItem,
  SelectTrigger,
  SelectValue,
} from "@/components/ui/select"
import {
  useSchoolWideAttendanceByTerm,
  type AttendanceTermSummary,
} from "@/features/admin/api"

const STATUS_SERIES = [
  { key: "present", label: "Present", color: "var(--chart-2)" },
  { key: "late", label: "Late", color: "var(--chart-4)" },
  { key: "absent", label: "Absent", color: "var(--destructive)" },
] as const

function percent(value: number | null): string {
  return value === null ? "—" : `${(value * 100).toFixed(1)}%`
}

interface MonthPoint {
  month: string
  label: string
  present: number
  late: number
  absent: number
  rate: number | null
}

/**
 * The first month inside the reader's window, as a "YYYY-MM" key.
 *
 * Mirrors the backend's `months_ago`: a calendar-month window, not a 30-day
 * approximation. A null window means every recorded month.
 */
function cutoffMonth(months?: number | null): string | null {
  if (!months) return null
  const now = new Date()
  const index = now.getFullYear() * 12 + now.getMonth() - months
  const year = Math.floor(index / 12)
  const month = (index % 12) + 1
  return `${year}-${String(month).padStart(2, "0")}`
}

const MONTH_LABELS = [
  "Jan",
  "Feb",
  "Mar",
  "Apr",
  "May",
  "Jun",
  "Jul",
  "Aug",
  "Sep",
  "Oct",
  "Nov",
  "Dec",
] as const

/** "Jun 2026" from a "YYYY-MM" key. */
function monthLabel(key: string): string {
  const [year, month] = key.split("-")
  const index = Number(month) - 1
  return `${MONTH_LABELS[index] ?? month} ${year}`
}

/** Every calendar month key between two ISO dates, inclusive. */
function monthsInRange(start: string, end: string): string[] {
  const [startYear, startMonth] = start.split("-").map(Number)
  const [endYear, endMonth] = end.split("-").map(Number)
  if (!startYear || !startMonth || !endYear || !endMonth) return []
  const keys: string[] = []
  let index = startYear * 12 + (startMonth - 1)
  const last = endYear * 12 + (endMonth - 1)
  while (index <= last) {
    const year = Math.floor(index / 12)
    const month = (index % 12) + 1
    keys.push(`${year}-${String(month).padStart(2, "0")}`)
    index += 1
  }
  return keys
}

/**
 * Merge the monthly rows of the given terms into one ordered series.
 *
 * Terms do not overlap on the calendar, so summing the same month across terms
 * is safe and gives the combined Term 1 to Term 3 trend the panel asked for.
 * Months inside a term's date range with no records are kept as zero/gap
 * entries so the chart shows the whole term instead of only the imported month.
 */
function monthPoints(
  terms: readonly AttendanceTermSummary[],
  cutoff: string | null
): MonthPoint[] {
  const buckets = new Map<
    string,
    { label: string; present: number; late: number; absent: number }
  >()

  const bucketFor = (key: string, label?: string) => {
    let bucket = buckets.get(key)
    if (!bucket) {
      bucket = {
        label: label ?? monthLabel(key),
        present: 0,
        late: 0,
        absent: 0,
      }
      buckets.set(key, bucket)
    }
    return bucket
  }

  for (const term of terms) {
    const rangeKeys =
      term.start_date && term.end_date
        ? monthsInRange(term.start_date, term.end_date)
        : []
    for (const key of rangeKeys) {
      if (cutoff && key < cutoff) continue
      bucketFor(key)
    }

    for (const month of term.months) {
      if (cutoff && month.month < cutoff) continue
      const bucket = bucketFor(month.month, month.label)
      bucket.present += month.present
      bucket.late += month.late
      bucket.absent += month.absent
    }
  }

  return [...buckets.entries()]
    .sort(([left], [right]) => left.localeCompare(right))
    .map(([month, bucket]) => {
      const total = bucket.present + bucket.late + bucket.absent
      return {
        month,
        label: bucket.label,
        present: bucket.present,
        late: bucket.late,
        absent: bucket.absent,
        rate: total
          ? Math.round(((bucket.present + bucket.late) / total) * 1000) / 10
          : null,
      }
    })
}

function summarise(points: readonly MonthPoint[]): {
  total: number
  rate: number | null
} {
  let present = 0
  let late = 0
  let absent = 0
  for (const point of points) {
    present += point.present
    late += point.late
    absent += point.absent
  }
  const total = present + late + absent
  return { total, rate: total ? (present + late) / total : null }
}

/**
 * Attendance, every term together, then month by month inside the chosen term.
 *
 * The panel's request was explicit: the graph must not stop at one summary per
 * term. The "All terms" view is the first level - Term 1 to Term 3 merged into
 * one monthly trend, narrowed by the page's 6/12/24-month range - and the term
 * dropdown drills into that term's months. Every calendar month inside a term
 * is plotted, even when no records were imported for it yet.
 *
 * A term with no records stays selectable and says so. A scope with one month
 * draws that month and says a trend needs more data — it never invents a flat
 * line from a single point.
 */
export function AttendanceTrendExplorer({
  months,
}: {
  months?: number | null
}) {
  const query = useSchoolWideAttendanceByTerm()
  const terms = query.data?.terms ?? []
  const [pickedId, setPickedId] = useState<string>("all")

  const selected = terms.find((term) => term.term_id === pickedId) ?? null
  const cutoff = cutoffMonth(months)
  const points = monthPoints(selected ? [selected] : terms, cutoff)
  const summary = summarise(points)
  const recordedMonths = points.filter(
    (point) => point.present + point.late + point.absent > 0
  ).length
  const lowData = recordedMonths === 1
  const scopeLabel = selected ? selected.term_name : "All terms"

  return (
    <ChartCard
      title="Attendance by term and month"
      description="Monthly attendance across every term; choose a term to drill into its months."
      footer={
        summary.total > 0
          ? `${formatCountValue(summary.total)} records in ${scopeLabel} · Attendance rate ${percent(summary.rate)}`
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
          <div className="flex w-full max-w-xs flex-col gap-1.5">
            <Label htmlFor="attendance-term">Academic term</Label>
            <Select
              value={selected?.term_id ?? "all"}
              onValueChange={setPickedId}
            >
              <SelectTrigger
                id="attendance-term"
                className="h-10 w-full bg-background"
              >
                <SelectValue />
              </SelectTrigger>
              <SelectContent>
                <SelectItem value="all">All terms</SelectItem>
                {terms.map((term) => (
                  <SelectItem key={term.term_id} value={term.term_id}>
                    {term.term_name} ({term.academic_year})
                  </SelectItem>
                ))}
              </SelectContent>
            </Select>
          </div>

          {summary.total === 0 ? (
            <ChartEmptyState
              message={
                selected
                  ? `No attendance is recorded for ${selected.term_name} in the selected range.`
                  : "No attendance is recorded in the selected range."
              }
            />
          ) : (
            <SelectedTerm
              title={scopeLabel}
              points={points}
              lowData={lowData}
              singleMonthMessage={
                selected
                  ? "Only one month is recorded for this term. Import the remaining months to see a trend."
                  : "Only one month is recorded in this range. Import the remaining months to see a trend."
              }
            />
          )}
        </div>
      </ChartState>
    </ChartCard>
  )
}

function SelectedTerm({
  title,
  points,
  lowData,
  singleMonthMessage,
}: {
  title: string
  points: MonthPoint[]
  lowData: boolean
  singleMonthMessage: string
}) {
  return (
    <div className="space-y-2">
      <p className="text-sm font-medium">{title}</p>
      {lowData ? (
        <p
          role="status"
          className="rounded-md border border-dashed border-border bg-muted/40 px-3 py-2 text-xs text-muted-foreground"
        >
          {singleMonthMessage}
        </p>
      ) : null}
      <ChartFrame
        height={260}
        label={`Stacked bars of monthly attendance in ${title}, with the attendance rate line. ${points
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
                const point = payload[0]!.payload as MonthPoint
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
