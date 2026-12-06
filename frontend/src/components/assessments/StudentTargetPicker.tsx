import { useEffect, useId, useMemo, useRef, useState } from "react"

import { Button } from "@/components/ui/button"
import { Input } from "@/components/ui/input"
import { Label } from "@/components/ui/label"

/**
 * One student a staff member may target.
 *
 * The two callers read different rosters — guidance's activity directory and
 * faculty's own-section enrollments — so the picker takes the union shape and
 * an item may legitimately carry no code, section or grade level.
 */
export interface StudentTarget {
  id: string
  name: string
  code?: string | null
  section?: string | null
  gradeLevel?: string | null
  riskLevel?: "high" | "moderate" | "low" | null
}

type SortKey = "name-asc" | "name-desc" | "code" | "section" | "risk"

const RISK_RANK = { high: 0, moderate: 1, low: 2 } as const

function riskRank(value: StudentTarget["riskLevel"]): number {
  return value === null || value === undefined ? 3 : RISK_RANK[value]
}

function uniqueSorted(values: Array<string | null | undefined>): string[] {
  return [...new Set(values.filter((value): value is string => Boolean(value)))]
    .sort((a, b) => a.localeCompare(b))
}

/**
 * Shared target-student picker for guidance and faculty assessments.
 *
 * "Select all" means the rows currently shown, never the whole roster: a
 * counselor who filters to one section and selects all has selected that
 * section, and the label states the number so the scope is visible before the
 * click. Changing the filter afterwards does not extend the selection.
 */
export function StudentTargetPicker({
  items,
  selectedIds,
  onChange,
  showRisk = false,
}: {
  items: StudentTarget[]
  selectedIds: string[]
  onChange: (ids: string[]) => void
  /** Guidance lists at-risk students; faculty has no risk data. */
  showRisk?: boolean
}) {
  const baseId = useId()
  const [query, setQuery] = useState("")
  const [section, setSection] = useState("")
  const [gradeLevel, setGradeLevel] = useState("")
  const [risk, setRisk] = useState("")
  const [sort, setSort] = useState<SortKey>("name-asc")

  const selectedSet = useMemo(() => new Set(selectedIds), [selectedIds])
  const itemById = useMemo(
    () => new Map(items.map((item) => [item.id, item])),
    [items]
  )

  const sections = useMemo(
    () => uniqueSorted(items.map((item) => item.section)),
    [items]
  )
  const gradeLevels = useMemo(
    () => uniqueSorted(items.map((item) => item.gradeLevel)),
    [items]
  )

  const visible = useMemo(() => {
    const q = query.trim().toLowerCase()
    const filtered = items.filter((item) => {
      if (section && item.section !== section) return false
      if (gradeLevel && item.gradeLevel !== gradeLevel) return false
      if (risk && item.riskLevel !== risk) return false
      if (!q) return true
      return [item.name, item.code, item.section].some((value) =>
        (value ?? "").toLowerCase().includes(q)
      )
    })

    return [...filtered].sort((a, b) => {
      switch (sort) {
        case "name-desc":
          return b.name.localeCompare(a.name)
        case "code":
          return (a.code ?? "~").localeCompare(b.code ?? "~")
        case "section":
          return (
            (a.section ?? "~").localeCompare(b.section ?? "~") ||
            a.name.localeCompare(b.name)
          )
        case "risk":
          return riskRank(a.riskLevel) - riskRank(b.riskLevel) ||
            a.name.localeCompare(b.name)
        default:
          return a.name.localeCompare(b.name)
      }
    })
  }, [items, query, section, gradeLevel, risk, sort])

  const allShownSelected =
    visible.length > 0 && visible.every((item) => selectedSet.has(item.id))
  const someShownSelected = visible.some((item) => selectedSet.has(item.id))

  const selectAllRef = useRef<HTMLInputElement>(null)
  useEffect(() => {
    if (selectAllRef.current) {
      selectAllRef.current.indeterminate =
        someShownSelected && !allShownSelected
    }
  }, [someShownSelected, allShownSelected])

  function toggleTarget(id: string) {
    onChange(
      selectedSet.has(id)
        ? selectedIds.filter((item) => item !== id)
        : [...selectedIds, id]
    )
  }

  function toggleAllShown() {
    const shownIds = visible.map((item) => item.id)
    if (allShownSelected) {
      onChange(selectedIds.filter((id) => !shownIds.includes(id)))
      return
    }
    onChange([...new Set([...selectedIds, ...shownIds])])
  }

  return (
    <div className="space-y-2">
      {selectedIds.length > 0 ? (
        <div className="flex flex-wrap gap-1.5">
          {selectedIds.map((id) => {
            const item = itemById.get(id)
            const name = item?.name ?? id
            return (
              <Button
                key={id}
                type="button"
                size="sm"
                variant="secondary"
                aria-label={`Remove ${name} from targets`}
                onClick={() => toggleTarget(id)}
              >
                {name} &times;
              </Button>
            )
          })}
        </div>
      ) : null}

      <div className="grid gap-2 sm:grid-cols-2">
        <div className="space-y-1">
          <Label htmlFor={`${baseId}-search`}>Search</Label>
          <Input
            id={`${baseId}-search`}
            type="search"
            placeholder="Name, student number, or section"
            value={query}
            onChange={(event) => setQuery(event.target.value)}
          />
        </div>

        <div className="space-y-1">
          <Label htmlFor={`${baseId}-sort`}>Sort by</Label>
          <select
            id={`${baseId}-sort`}
            className="h-9 w-full rounded-md border border-input bg-background px-2 text-sm"
            value={sort}
            onChange={(event) => setSort(event.target.value as SortKey)}
          >
            <option value="name-asc">Name (A–Z)</option>
            <option value="name-desc">Name (Z–A)</option>
            <option value="code">Student number</option>
            <option value="section">Section</option>
            {showRisk ? (
              <option value="risk">Risk level (high first)</option>
            ) : null}
          </select>
        </div>

        <div className="space-y-1">
          <Label htmlFor={`${baseId}-section`}>Section</Label>
          <select
            id={`${baseId}-section`}
            className="h-9 w-full rounded-md border border-input bg-background px-2 text-sm"
            value={section}
            onChange={(event) => setSection(event.target.value)}
          >
            <option value="">All sections</option>
            {sections.map((value) => (
              <option key={value} value={value}>
                {value}
              </option>
            ))}
          </select>
        </div>

        <div className="space-y-1">
          <Label htmlFor={`${baseId}-grade`}>Grade level</Label>
          <select
            id={`${baseId}-grade`}
            className="h-9 w-full rounded-md border border-input bg-background px-2 text-sm"
            value={gradeLevel}
            onChange={(event) => setGradeLevel(event.target.value)}
          >
            <option value="">All grade levels</option>
            {gradeLevels.map((value) => (
              <option key={value} value={value}>
                {value}
              </option>
            ))}
          </select>
        </div>

        {showRisk ? (
          <div className="space-y-1">
            <Label htmlFor={`${baseId}-risk`}>Risk level</Label>
            <select
              id={`${baseId}-risk`}
              className="h-9 w-full rounded-md border border-input bg-background px-2 text-sm"
              value={risk}
              onChange={(event) => setRisk(event.target.value)}
            >
              <option value="">All risk levels</option>
              <option value="high">High</option>
              <option value="moderate">Moderate</option>
              <option value="low">Low</option>
            </select>
          </div>
        ) : null}
      </div>

      <div className="flex flex-wrap items-center justify-between gap-2">
        <label className="flex items-center gap-2 text-sm font-medium">
          <input
            ref={selectAllRef}
            type="checkbox"
            checked={allShownSelected}
            disabled={visible.length === 0}
            onChange={toggleAllShown}
          />
          Select all {visible.length} shown
        </label>
        <Button
          type="button"
          size="sm"
          variant="ghost"
          disabled={selectedIds.length === 0}
          onClick={() => onChange([])}
        >
          Clear all
        </Button>
      </div>

      <div
        role="group"
        aria-label="Students"
        className="max-h-56 space-y-1 overflow-y-auto rounded-md border border-border p-2"
      >
        {visible.length === 0 ? (
          <p className="text-xs text-muted-foreground">
            No students match the current search and filters.
          </p>
        ) : (
          visible.map((student) => (
            <label
              key={student.id}
              className="flex items-center gap-2 text-sm"
            >
              <input
                type="checkbox"
                checked={selectedSet.has(student.id)}
                onChange={() => toggleTarget(student.id)}
              />
              <span>{student.name}</span>
              {student.code ? (
                <span className="font-mono text-xs text-muted-foreground">
                  {student.code}
                </span>
              ) : null}
              {student.section ? (
                <span className="text-xs text-muted-foreground">
                  {student.section}
                </span>
              ) : null}
              {showRisk && student.riskLevel ? (
                <span className="text-xs capitalize text-muted-foreground">
                  {student.riskLevel}
                </span>
              ) : null}
            </label>
          ))
        )}
      </div>

      <p className="text-xs text-muted-foreground">
        {selectedIds.length} selected
      </p>
    </div>
  )
}
