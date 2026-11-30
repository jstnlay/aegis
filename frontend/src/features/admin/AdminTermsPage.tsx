import { useState } from "react"

import { Badge } from "@/components/ui/badge"
import { Button } from "@/components/ui/button"
import {
  Card,
  CardContent,
  CardDescription,
  CardHeader,
  CardTitle,
} from "@/components/ui/card"
import { ConfirmDialog } from "@/components/ui/confirm-dialog"
import { DataTable, type DataTableColumn } from "@/components/ui/data-table"
import { useDataTablePagination } from "@/components/ui/data-table-pagination"
import { Field } from "@/components/ui/form-field"
import {
  Dialog,
  DialogContent,
  DialogDescription,
  DialogFooter,
  DialogHeader,
  DialogTitle,
  DialogTrigger,
} from "@/components/ui/dialog"
import { ErrorNote } from "@/components/feedback/Feedback"
import {
  useActivateTerm,
  useCreateTerm,
  useTerms,
  type AcademicTerm,
} from "@/features/terms/api"
import { normalizeApiError } from "@/lib/error"

/**
 * Academic term management.
 *
 * One term is active at all times: the default every dashboard, filter and
 * import opens on. Grades, attendance, risk scores, analytics and imports are
 * each tagged with a term, and a report never mixes two of them. Terms are
 * never deleted, so a past term's records stay queryable after the school
 * moves on.
 */
export function AdminTermsPage() {
  const termsQuery = useTerms()
  const terms = termsQuery.data ?? []

  const { pagination, pageRows, setPageSize } = useDataTablePagination(
    terms,
    15,
    "terms"
  )

  const columns: readonly DataTableColumn<AcademicTerm>[] = [
    {
      key: "name",
      header: "Term",
      cell: (term) => (
        <div className="min-w-0">
          <div className="font-medium whitespace-nowrap">{term.name}</div>
          <div className="text-xs whitespace-nowrap text-muted-foreground">
            {term.academic_year}
          </div>
        </div>
      ),
    },
    {
      key: "dates",
      header: "Dates",
      cell: (term) => (
        <span className="text-sm text-muted-foreground">
          {formatRange(term.start_date, term.end_date)}
        </span>
      ),
    },
    {
      key: "status",
      header: "Status",
      cell: (term) => (
        <Badge
          status={term.is_active ? "active" : "inactive"}
          variant="outline"
        >
          {term.is_active ? "Active" : "Archived"}
        </Badge>
      ),
    },
    {
      key: "actions",
      header: <span className="sr-only">Actions</span>,
      cell: (term) => <ActivateTermButton term={term} />,
    },
  ]

  return (
    <div className="space-y-6">
      <div className="flex flex-col gap-1">
        <h2 className="text-2xl font-bold text-foreground">Terms</h2>
        <p className="text-sm text-muted-foreground">
          The active term is the default every dashboard and filter opens on.
          Activating a term archives the previous one without touching its
          records.
        </p>
      </div>

      <Card>
        <CardHeader>
          <div className="flex flex-wrap items-start justify-between gap-3">
            <div className="space-y-1">
              <CardTitle>Academic terms</CardTitle>
              <CardDescription>
                {terms.length} term{terms.length === 1 ? "" : "s"}.
              </CardDescription>
            </div>
            <NewTermDialog />
          </div>
        </CardHeader>
        <CardContent>
          <DataTable
            caption="Academic terms"
            columns={columns}
            rows={pageRows}
            rowKey={(term) => term.id}
            isLoading={termsQuery.isLoading}
            error={
              termsQuery.isError
                ? normalizeApiError(termsQuery.error).message
                : null
            }
            loadingLabel="Loading terms"
            emptyMessage="No terms exist yet. Create the first one to start tagging records."
            pagination={pagination}
            onPageSizeChange={setPageSize}
          />
        </CardContent>
      </Card>
    </div>
  )
}

/** Promote a term to active. The server closes the previously active one. */
function ActivateTermButton({ term }: { term: AcademicTerm }) {
  const activate = useActivateTerm()
  const [open, setOpen] = useState(false)

  if (term.is_active) {
    return <span className="text-xs text-muted-foreground">Current term</span>
  }

  return (
    <>
      <Button
        type="button"
        variant="ghost"
        size="sm"
        onClick={() => {
          activate.reset()
          setOpen(true)
        }}
      >
        Activate
      </Button>
      <ConfirmDialog
        open={open}
        onOpenChange={(next) => {
          if (!next) setOpen(false)
        }}
        title={`Make ${term.name} the active term?`}
        description="New grades, attendance, risk scores and imports will default to this term. Existing records keep the term they were saved with."
        confirmLabel="Activate"
        pending={activate.isPending}
        onConfirm={() =>
          activate.mutate(term.id, { onSuccess: () => setOpen(false) })
        }
      />
      {activate.isError ? (
        <ErrorNote message={normalizeApiError(activate.error).message} />
      ) : null}
    </>
  )
}

const EMPTY_TERM_FORM = {
  name: "",
  academic_year: "",
  start_date: "",
  end_date: "",
}

function NewTermDialog() {
  const create = useCreateTerm()
  const [open, setOpen] = useState(false)
  const [form, setForm] = useState(EMPTY_TERM_FORM)

  const canSubmit =
    form.name.trim().length > 0 && form.academic_year.trim().length > 0

  return (
    <Dialog open={open} onOpenChange={setOpen}>
      <DialogTrigger asChild>
        <Button>New term</Button>
      </DialogTrigger>
      <DialogContent className="sm:max-w-lg">
        <DialogHeader>
          <DialogTitle>Create a term</DialogTitle>
          <DialogDescription>
            The first term created becomes the active one automatically, so a
            fresh deployment never has an active-term filter with nothing to
            select.
          </DialogDescription>
        </DialogHeader>

        <form
          className="space-y-3"
          onSubmit={(event) => {
            event.preventDefault()
            if (!canSubmit) return
            create.mutate(
              {
                name: form.name.trim(),
                academic_year: form.academic_year.trim(),
                start_date: form.start_date || null,
                end_date: form.end_date || null,
              },
              {
                onSuccess: () => {
                  setOpen(false)
                  setForm(EMPTY_TERM_FORM)
                },
              }
            )
          }}
        >
          <Field
            label="Name"
            id="new-term-name"
            value={form.name}
            onChange={(value) => setForm({ ...form, name: value })}
            required
          />
          <Field
            label="Academic year"
            id="new-term-year"
            value={form.academic_year}
            onChange={(value) => setForm({ ...form, academic_year: value })}
            hint="For example 2026-2027."
            required
          />
          <div className="grid gap-3 sm:grid-cols-2">
            <Field
              label="Start date"
              id="new-term-start"
              type="date"
              value={form.start_date}
              onChange={(value) => setForm({ ...form, start_date: value })}
            />
            <Field
              label="End date"
              id="new-term-end"
              type="date"
              value={form.end_date}
              onChange={(value) => setForm({ ...form, end_date: value })}
            />
          </div>

          {create.isError ? (
            <ErrorNote message={normalizeApiError(create.error).message} />
          ) : null}

          <DialogFooter>
            <Button
              type="button"
              variant="outline"
              onClick={() => setOpen(false)}
            >
              Cancel
            </Button>
            <Button type="submit" disabled={!canSubmit || create.isPending}>
              {create.isPending ? "Creating…" : "Create term"}
            </Button>
          </DialogFooter>
        </form>
      </DialogContent>
    </Dialog>
  )
}

function formatRange(start: string | null, end: string | null): string {
  if (!start && !end) return "—"
  const format = (value: string | null) => {
    if (!value) return "?"
    const parsed = new Date(value)
    if (Number.isNaN(parsed.getTime())) return value
    return parsed.toLocaleDateString(undefined, {
      year: "numeric",
      month: "short",
      day: "numeric",
    })
  }
  return `${format(start)} – ${format(end)}`
}
