import {
  Legend,
  Line,
  LineChart,
  CartesianGrid,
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
  CHART_COLORS,
  GRID_COLOR,
  SCORE_DOMAIN,
  SCORE_TICKS,
  formatScoreValue,
} from "@/components/charts/chart-config"
import { useSubjectTrends, type SubjectTrendData } from "@/features/admin/api"

/**
 * Subject performance across grading periods, from
 * `/analytics/subjects/trends/`.
 *
 * Period order and identity
 * -------------------------
 * The endpoint keys each average by grading-period id and returns the period
 * metadata (`name`, `order`, `end_date`, `term`, `academic_year`). Ordering by
 * name would put "Second Term" before "Third Term" and merge the same quarter
 * from two school years into one point. Ids keep them apart, and the axis label
 * adds the school year whenever the chart spans more than one.
 *
 * The palette holds five distinguishable colours, so a chart with more than
 * five subjects plots the first five and states plainly how many were not
 * plotted. Silently truncating to five lines and calling it the trend would
 * misstate the data.
 */

const MAX_SERIES = CHART_COLORS.length

interface TrendPoint {
  period: string
  [subjectCode: string]: string | number | null
}

function toPoints(
  data: SubjectTrendData,
  subjects: readonly string[]
): TrendPoint[] {
  const periods = data.periods
  const years = new Set(
    periods
      .map((period) => period.academic_year)
      .filter((year): year is string => Boolean(year))
  )
  const includeYear = years.size > 1

  return periods.map((period) => {
    const point: TrendPoint = {
      period:
        includeYear && period.academic_year
          ? `${period.period} · ${period.academic_year}`
          : period.period,
    }
    for (const subject of subjects) {
      // A subject with no grades in a period is left null, not zero: the gap is
      // meaningful, and a zero would read as a failing score.
      point[subject] = data.trends[subject]?.[period.period_id] ?? null
    }
    return point
  })
}

export function SubjectTrendChart({
  months,
}: {
  months?: number | null
}) {
  const query = useSubjectTrends(months)
  const data = query.data ?? { trends: {}, periods: [] }

  const allSubjects = Object.keys(data.trends).sort()
  const subjects = allSubjects.slice(0, MAX_SERIES)
  const omitted = allSubjects.length - subjects.length

  const points = toPoints(data, subjects)
  const hasAnyValue = points.some((point) =>
    subjects.some((subject) => point[subject] !== null)
  )

  return (
    <ChartCard
      title="Subject performance across periods"
      description="Average finalized grade per subject, by grading period, in academic order."
      footer={
        omitted > 0
          ? `Showing ${subjects.length} of ${allSubjects.length} subjects — ${omitted} more are not plotted, because only ${MAX_SERIES} series can be told apart by colour alone.`
          : undefined
      }
    >
      <ChartState
        isLoading={query.isLoading}
        error={query.isError ? query.error : null}
        loadingLabel="Loading subject trends"
        isEmpty={!hasAnyValue}
        emptyMessage="No finalized grades are recorded across any subject and period yet."
      >
        <ChartFrame
          label={`Line chart of average grade per subject across grading periods. ${subjects
            .map((subject) => {
              const values = points
                .map(
                  (point) =>
                    `${point.period}: ${formatScoreValue(point[subject] as number | null)}`
                )
                .join(", ")
              return `${subject} — ${values}`
            })
            .join(". ")}`}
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
                // PH11.11. Period names are free text ("Second Semester") and this
                // is the widest-label chart in the set. Without a gap requirement
                // Recharts overlapped them at narrow widths. Dropping a tick loses
                // nothing: the tooltip carries every period's value and the frame's
                // `aria-label` names them all.
                minTickGap={8}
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
                  return (
                    <div className="rounded-md border border-border bg-background p-2 text-sm shadow-sm">
                      <p className="font-medium">{label}</p>
                      {payload.map((entry) => (
                        <p
                          key={String(entry.dataKey)}
                          className="text-muted-foreground"
                        >
                          {String(entry.name)}:{" "}
                          {formatScoreValue(entry.value as number | null)}
                        </p>
                      ))}
                    </div>
                  )
                }}
              />
              <Legend
                verticalAlign="bottom"
                iconType="plainline"
                formatter={(value) => (
                  <span style={{ color: AXIS_COLOR, fontSize: 12 }}>
                    {value}
                  </span>
                )}
              />
              {subjects.map((subject, index) => (
                <Line
                  key={subject}
                  type="monotone"
                  dataKey={subject}
                  name={subject}
                  stroke={CHART_COLORS[index]}
                  strokeWidth={3}
                  dot={{ r: 3 }}
                  // A gap stays a gap: connectNulls would draw a straight line
                  // across a period with no grades and imply data that is not
                  // there.
                  connectNulls={false}
                  isAnimationActive={false}
                />
              ))}
            </LineChart>
          </ResponsiveContainer>
        </ChartFrame>
      </ChartState>
    </ChartCard>
  )
}
