import { useState } from "react"
import { FileDown } from "lucide-react"

import { Button } from "@/components/ui/button"
import {
  Card,
  CardContent,
  CardDescription,
  CardHeader,
  CardTitle,
} from "@/components/ui/card"
import { ErrorNote } from "@/components/feedback/Feedback"
import { Input } from "@/components/ui/input"
import { Label } from "@/components/ui/label"
import {
  Select,
  SelectContent,
  SelectItem,
  SelectTrigger,
  SelectValue,
} from "@/components/ui/select"
import { useAuth } from "@/features/auth/AuthContext"
import { useTermFilter } from "@/features/terms/TermFilter"
import { normalizeApiError } from "@/lib/error"
import {
  downloadExport,
  type ExportFormat,
  type ExportKind,
} from "@/lib/export"

interface ReportDef {
  kind: ExportKind
  label: string
  description: string
  /** Grades, attendance and counseling rows can be narrowed to one term. */
  termAware?: boolean
}

/**
 * Reports: compiled file downloads, one list per role.
 *
 * There is no separate report model. Each entry is a controlled export the
 * backend authorizes for the caller's own scope (staff see their sections,
 * students their rows, parents their linked children, admins the school).
 * Kinds outside a role's scope are not offered — a control that can only be
 * refused should not exist.
 */
const REPORTS_BY_ROLE: Record<string, readonly ReportDef[]> = {
  admin: [
    {
      kind: "grades",
      label: "Grades report",
      description: "Every grade record in scope, with subject and period.",
      termAware: true,
    },
    {
      kind: "attendance",
      label: "Attendance report",
      description: "Every attendance record in scope.",
      termAware: true,
    },
    {
      kind: "students",
      label: "Students report",
      description: "The enrollment roster. Administrators only.",
    },
    {
      kind: "guidance_records",
      label: "Counseling records report",
      description: "Consultation sessions for official guidance records.",
      termAware: true,
    },
  ],
  faculty: [
    {
      kind: "grades",
      label: "Subject performance report",
      description: "Grades you have encoded, with subject and grading period.",
      termAware: true,
    },
    {
      kind: "attendance",
      label: "Attendance report",
      description: "Attendance you have recorded for your sections.",
      termAware: true,
    },
    {
      kind: "advisory",
      label: "Advisory class summary",
      description:
        "One row per student in your class: attendance counts and grade average.",
    },
  ],
  guidance: [
    {
      kind: "grades",
      label: "Grades report",
      description: "Grade records in your guidance scope.",
      termAware: true,
    },
    {
      kind: "attendance",
      label: "Attendance report",
      description: "Attendance records in your guidance scope.",
      termAware: true,
    },
  ],
  student: [
    {
      kind: "grades",
      label: "My grades report",
      description: "Your finalized grade records.",
      termAware: true,
    },
    {
      kind: "attendance",
      label: "My attendance report",
      description: "Your attendance records.",
      termAware: true,
    },
  ],
  parent: [
    {
      kind: "grades",
      label: "Child grades report",
      description: "Finalized grades for your linked children.",
      termAware: true,
    },
    {
      kind: "attendance",
      label: "Child attendance report",
      description: "Attendance records for your linked children.",
      termAware: true,
    },
  ],
}

export function ReportsPage() {
  const { user } = useAuth()
  const { terms, termId } = useTermFilter()
  // PDF is the official document; XLSX is the formatted workbook and CSV is
  // the raw data file. The school's default download should be the one that
  // can be signed and filed.
  const [format, setFormat] = useState<ExportFormat>("pdf")
  // `undefined` follows the global term filter, "all" opts out for a
  // school-wide pull, and a term id pins the download.
  const [selectedTerm, setSelectedTerm] = useState<string | undefined>()
  // Optional narrowing to one student, by the student number the roster shows.
  const [studentId, setStudentId] = useState("")
  const [pendingKind, setPendingKind] = useState<ExportKind | null>(null)
  const [error, setError] = useState<string | null>(null)

  if (!user) return null
  const reports = REPORTS_BY_ROLE[user.role] ?? []
  const effectiveTerm = selectedTerm ?? termId ?? "all"
  const activeTerm = terms.find((term) => term.id === effectiveTerm)

  const run = async (report: ReportDef) => {
    setPendingKind(report.kind)
    setError(null)
    try {
      const filters: Record<string, string> = {}
      if (report.termAware && effectiveTerm !== "all") {
        filters.term_id = effectiveTerm
      }
      const student = studentId.trim()
      if (student) filters.student_id = student
      await downloadExport(report.kind, format, "standard", filters)
    } catch (caught) {
      setError(normalizeApiError(caught).message)
    } finally {
      setPendingKind(null)
    }
  }

  return (
    <div
      className={
        user.role === "parent"
          ? "parent-page parent-reports space-y-6"
          : "space-y-6"
      }
    >
      <div
        className={
          user.role === "parent"
            ? "parent-page-heading flex flex-col gap-1"
            : "flex flex-col gap-1"
        }
      >
        <div className="flex items-center gap-3">
          <FileDown
            className="size-5 text-muted-foreground"
            aria-hidden="true"
          />
          <h2 className="text-2xl font-bold text-foreground">Reports</h2>
        </div>
        <p className="text-sm text-muted-foreground">
          {user.role === "parent"
            ? "Download grade and attendance records for the children linked to your account."
            : "File downloads compiled for your role. Each file contains only what you are authorized to see."}
        </p>
      </div>

      <Card>
        <CardHeader>
          <CardTitle>Available reports</CardTitle>
          <CardDescription>
            Showing {reports.length} report
            {reports.length === 1 ? "" : "s"}.
          </CardDescription>
        </CardHeader>
        <CardContent className="space-y-4">
          <div className="flex flex-wrap gap-4">
            <div className="w-48 space-y-1.5">
              <Label htmlFor="reports-format">File format</Label>
              <Select
                value={format}
                onValueChange={(value) => setFormat(value as ExportFormat)}
              >
                <SelectTrigger id="reports-format">
                  <SelectValue />
                </SelectTrigger>
                <SelectContent>
                  <SelectItem value="pdf">PDF — official report</SelectItem>
                  <SelectItem value="xlsx">XLSX — formatted workbook</SelectItem>
                  <SelectItem value="csv">CSV — raw data</SelectItem>
                </SelectContent>
              </Select>
            </div>

            <div className="w-56 space-y-1.5">
              <Label htmlFor="reports-student">Student ID (optional)</Label>
              <Input
                id="reports-student"
                placeholder="e.g. 2026-00001"
                value={studentId}
                onChange={(event) => setStudentId(event.target.value)}
              />
              <p className="text-xs text-muted-foreground">
                Narrows every report to one student number.
              </p>
            </div>

            {terms.length > 0 ? (
              <div className="w-56 space-y-1.5">
                <Label htmlFor="reports-term">Term</Label>
                <Select
                  value={effectiveTerm}
                  onValueChange={(value) =>
                    setSelectedTerm(value === termId ? undefined : value)
                  }
                >
                  <SelectTrigger id="reports-term">
                    <SelectValue />
                  </SelectTrigger>
                  <SelectContent>
                    <SelectItem value="all">All terms</SelectItem>
                    {terms.map((term) => (
                      <SelectItem key={term.id} value={term.id}>
                        {term.name} ({term.academic_year})
                      </SelectItem>
                    ))}
                  </SelectContent>
                </Select>
                <p className="text-xs text-muted-foreground">
                  Applies to grades, attendance and counseling records.
                </p>
              </div>
            ) : null}
          </div>

          {error ? <ErrorNote message={error} /> : null}

          <ul className="space-y-2">
            {reports.map((report) => (
              <li
                key={report.kind}
                className="flex flex-wrap items-center justify-between gap-2 rounded-md border border-border p-3"
              >
                <div className="min-w-0">
                  <p className="font-medium">{report.label}</p>
                  <p className="text-xs text-muted-foreground">
                    {report.description}
                  </p>
                  <p className="mt-1 text-xs font-medium text-muted-foreground">
                    {report.termAware
                      ? activeTerm
                        ? `${activeTerm.name} (${activeTerm.academic_year})`
                        : "All terms"
                      : "Not term-scoped"}
                  </p>
                </div>
                <Button
                  type="button"
                  variant="outline"
                  size="sm"
                  disabled={pendingKind !== null}
                  onClick={() => void run(report)}
                >
                  {pendingKind === report.kind
                    ? "Preparing…"
                    : `Download ${format.toUpperCase()}`}
                </Button>
              </li>
            ))}
          </ul>
        </CardContent>
      </Card>
    </div>
  )
}
