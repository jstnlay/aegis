import {
  CartesianGrid,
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
  SCORE_DOMAIN,
  SCORE_TICKS,
  formatCountValue,
  formatScoreValue,
  toChartValue,
} from "@/components/charts/chart-config"
import { useSchoolWideAcademicTrend } from "@/features/admin/api"

/**
 * School-wide academic performance across grading periods, from
 * `GET /analytics/academic-trend/`.
 *
 * Why this is not `/analytics/subjects/trends/`
 * --------------------------------------------
 * That endpoint keys its periods by *name*, so the axis order is whatever the
 * dictionary happens to yield and "Second Term" lands before "First Term". This
 * endpoint aggregates the same finalized grades but returns `GradingPeriod.order`
 * with each entry, so the chart draws the real academic sequence. One series here
 * rather than one per subject: the requirement is the school-wide trend, and one
 * line is legible where ten are not.
 *
 * A period whose grades carry no score reports `average: null` and is plotted as
 * a gap rather than a zero — a zero would assert a failing average that the
 * database does not contain.
 *
 * When the chart reads more than one school year, the axis labels carry the
 * year. Both years have a "1st Quarter", and the same label twice would read
 * as one period measured twice rather than two separate school years.
 */
export function AcademicTrendChart({
  months,
}: {
  months?: number | null
}) {
  const query = useSchoolWideAcademicTrend(undefined, months)
  const periods = query.data?.periods ?? []
  const years = new Set(
    periods
      .map((period) => period.academic_year)
      .filter((year): year is string => Boolean(year))
  )
  const includeYear = years.size > 1

  const points = periods.map((period) => ({
    period:
      includeYear && period.academic_year
        ? `${period.period} · ${period.academic_year}`
        : period.period,
    // Kept as the raw number (or null) so Recharts draws a gap, not a zero.
    average: toChartValue(period.average),
    gradesCounted: period.grade_count,
  }))

  const hasAnyValue = points.some((point) => point.average !== null)

  return (
    <ChartCard
      title="Academic performance across periods"
      description="School-wide average of finalized grades per grading period, in academic order."
      footer={
        points.length > 0
          ? `${formatCountValue(
              points.reduce((sum, point) => sum + point.gradesCounted, 0)
            )} finalized grades counted across ${
              points.length
            } period${points.length === 1 ? "" : "s"}.`
          : undefined
      }
    >
      <ChartState
        isLoading={query.isLoading}
        error={query.isError ? query.error : null}
        loadingLabel="Loading academic trend"
        isEmpty={!hasAnyValue}
        emptyMessage="No finalized grades are recorded for any grading period yet."
      >
        <ChartFrame
          label={`Line chart of the school-wide average grade per grading period. ${points
            .map(
              (point) => `${point.period}: ${formatScoreValue(point.average)}`
            )
            .join(", ")}.`}
        >
          <ResponsiveContainer width="100%" height="100%">
            <LineChart
              data={points}
              margin={{ top: 8, right: 8, bottom: 8, left: 0 }}
            >
              <CartesianGrid
                vertical={false}
                stroke={GRID_COLOR}
                strokeDasharray="2 5"
              />
              <XAxis
                dataKey="period"
                tick={{ fill: AXIS_COLOR, fontSize: 12 }}
                tickLine={false}
                axisLine={{ stroke: GRID_COLOR }}
                // PH11.11. Same requirement as the attendance axis below: period
                // names are free text, so they overlapped at narrow widths unless
                // Recharts is told to drop the ones it cannot space.
                minTickGap={16}
              />
              <YAxis
                domain={SCORE_DOMAIN}
                ticks={SCORE_TICKS}
                tick={{ fill: AXIS_COLOR, fontSize: 12 }}
                tickLine={false}
                axisLine={false}
                width={40}
              />
              <Tooltip
                content={({ active, payload, label }) => {
                  if (!active || !payload?.length) return null
                  const point = payload[0]!.payload as (typeof points)[number]
                  return (
                    <div className="rounded-md border border-border bg-background p-2 text-sm shadow-sm">
                      <p className="font-medium">{label}</p>
                      <p className="text-muted-foreground">
                        Average {formatScoreValue(point.average)}
                      </p>
                      <p className="text-muted-foreground">
                        {formatCountValue(point.gradesCounted)} finalized grades
                        counted
                      </p>
                    </div>
                  )
                }}
              />
              <Line
                type="monotone"
                dataKey="average"
                name="Average score"
                stroke="var(--primary)"
                strokeWidth={3}
                dot={{ r: 4 }}
                // A period with no scores stays a gap; a straight line across it
                // would imply a measurement that does not exist.
                connectNulls={false}
                isAnimationActive={false}
              />
            </LineChart>
          </ResponsiveContainer>
        </ChartFrame>
      </ChartState>
    </ChartCard>
  )
}

