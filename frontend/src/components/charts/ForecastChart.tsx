import {
  CartesianGrid,
  Legend,
  Line,
  LineChart,
  ResponsiveContainer,
  Tooltip,
  XAxis,
  YAxis,
} from "recharts"

import {
  ChartCard,
  ChartFrame,
  ChartState,
} from "@/components/charts/ChartCard"
import {
  AXIS_COLOR,
  GRID_COLOR,
  formatCountValue,
  formatPercentValue,
} from "@/components/charts/chart-config"
import type { ForecastResult } from "@/features/admin/api"

/**
 * Recorded month series with the projected point drawn as a dashed segment.
 *
 * The projection is an extension of the recorded line, not a second series
 * with equal standing: the first `Recorded` segment is solid, the segment that
 * reaches the estimate is dashed, and the tooltip names the projected month.
 * When a term is selected, every calendar month of that term is kept on the
 * axis with a gap for months the backend did not record, so the chart shows
 * the whole term instead of only the imported month.
 */

/** `2026-01` + 3 → `2026-04`, in UTC so a local timezone cannot shift the month. */
function addMonths(month: string, offset: number): string {
  const [year, index] = month.split("-").map(Number)
  if (!year || !index) return month
  const date = new Date(Date.UTC(year, index - 1 + offset, 1))
  return `${date.getUTCFullYear()}-${String(date.getUTCMonth() + 1).padStart(
    2,
    "0"
  )}`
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

export function ForecastChart({
  data,
  isLoading,
  error,
  termStart,
  termEnd,
}: {
  data: ForecastResult | undefined
  isLoading: boolean
  error: unknown
  termStart?: string | null
  termEnd?: string | null
}) {
  const series = data?.series ?? []
  const last = series[series.length - 1]
  const estimate = data?.estimate ?? null
  const unit = data?.unit ?? "count"

  const recordedByMonth = new Map(
    series.map((point) => [point.month, point.value])
  )
  const monthKeys = new Set(recordedByMonth.keys())
  if (termStart && termEnd) {
    for (const key of monthsInRange(termStart, termEnd)) monthKeys.add(key)
  }
  const projectedMonth =
    last && estimate !== null ? addMonths(last.month, data?.months ?? 0) : null
  const hasProjection = projectedMonth !== null && estimate !== null
  if (projectedMonth !== null) monthKeys.add(projectedMonth)

  const points: {
    month: string
    recorded: number | null
    projected: number | null
  }[] = [...monthKeys].sort().map((month) => {
    const recorded = recordedByMonth.get(month) ?? null
    let projected: number | null = null
    if (hasProjection) {
      // The projected key repeats the final recorded value so the dashed line
      // starts where the solid line ends; nothing earlier is duplicated.
      if (month === last?.month) projected = recorded
      else if (month === projectedMonth) projected = estimate
    }
    return { month, recorded, projected }
  })
  const emptyMonths = points
    .filter((point) => point.recorded === null && point.projected === null)
    .map((point) => point.month)

  const formatValue = (value: number | null | undefined) =>
    unit === "percent" ? formatPercentValue(value) : formatCountValue(value)

  return (
    <ChartCard
      title={
        hasProjection
          ? "Recorded months and the projected point"
          : "Recorded months"
      }
      description={
        data
          ? `${series.length} recorded month${
              series.length === 1 ? "" : "s"
            } from ${data.coverage.from ?? "—"} to ${data.coverage.to ?? "—"}.${
              hasProjection
                ? ` Extended ${data.months} month${
                    data.months === 1 ? "" : "s"
                  } ahead.`
                : " No projection is offered for this series."
            }`
          : "A monthly series and its projection."
      }
      footer={
        data?.trend === "up"
          ? "The fitted line rises across the recorded months."
          : data?.trend === "down"
            ? "The fitted line falls across the recorded months."
            : data?.trend === "flat"
              ? "The fitted line is flat across the recorded months."
              : undefined
      }
    >
      <ChartState
        isLoading={isLoading}
        error={error}
        loadingLabel="Loading forecast chart"
        isEmpty={points.length === 0}
        emptyMessage="No monthly points are recorded for this metric yet."
      >
        <ChartFrame
          height={260}
          label={`Line chart of ${data?.metric ?? "the metric"} per month. ${series
            .map((point) => `${point.month}: ${formatValue(point.value)}`)
            .join(", ")}${
            emptyMonths.length > 0
              ? `. ${emptyMonths
                  .map((month) => `${month}: no data recorded`)
                  .join(", ")}`
              : ""
          }.${
            hasProjection
              ? ` Projected ${projectedMonth} (${
                  data?.months ?? 0
                } months ahead): ${formatValue(estimate)}.`
              : " No projection is offered."
          }`}
        >
          <ResponsiveContainer width="100%" height="100%">
            <LineChart
              data={points}
              margin={{ top: 8, right: 8, bottom: 8, left: 0 }}
            >
              <CartesianGrid
                vertical={false}
                stroke={GRID_COLOR}
                strokeDasharray="3 3"
              />
              <XAxis
                dataKey="month"
                tick={{ fill: AXIS_COLOR, fontSize: 12 }}
                tickLine={false}
                axisLine={{ stroke: GRID_COLOR }}
                minTickGap={16}
              />
              <YAxis
                domain={unit === "percent" ? [0, 100] : undefined}
                tick={{ fill: AXIS_COLOR, fontSize: 12 }}
                tickLine={false}
                axisLine={false}
                width={48}
                tickFormatter={(value: number) =>
                  unit === "percent" ? `${value}%` : String(value)
                }
              />
              <Tooltip
                content={({ active, payload, label }) => {
                  if (!active) return null
                  const point =
                    (payload?.[0]?.payload as
                      (typeof points)[number] | undefined) ??
                    points.find((entry) => entry.month === label)
                  if (!point) return null
                  return (
                    <div className="rounded-md border border-border bg-background p-2 text-sm shadow-sm">
                      <p className="font-medium">{label}</p>
                      {point.recorded !== null ? (
                        <p className="text-muted-foreground">
                          Recorded {formatValue(point.recorded)}
                        </p>
                      ) : null}
                      {point.recorded === null && point.projected !== null ? (
                        <p className="text-muted-foreground">
                          Projected {formatValue(point.projected)}
                        </p>
                      ) : null}
                      {point.recorded === null && point.projected === null ? (
                        <p className="text-muted-foreground">
                          No data recorded for this month
                        </p>
                      ) : null}
                    </div>
                  )
                }}
              />
              {hasProjection ? (
                <Legend wrapperStyle={{ fontSize: 12 }} />
              ) : null}
              <Line
                type="monotone"
                dataKey="recorded"
                name="Recorded"
                stroke="var(--primary)"
                strokeWidth={2}
                dot={{ r: 4 }}
                connectNulls={false}
                isAnimationActive={false}
              />
              {hasProjection ? (
                <Line
                  type="monotone"
                  dataKey="projected"
                  name="Projected"
                  stroke="var(--chart-2)"
                  strokeWidth={2}
                  strokeDasharray="6 4"
                  dot={{ r: 3 }}
                  connectNulls
                  isAnimationActive={false}
                />
              ) : null}
            </LineChart>
          </ResponsiveContainer>
        </ChartFrame>
      </ChartState>
    </ChartCard>
  )
}
