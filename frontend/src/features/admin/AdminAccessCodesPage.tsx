import { useState } from "react"
import { Check, Copy } from "lucide-react"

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
import { ChoiceField, Field } from "@/components/ui/form-field"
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
  USER_ROLES,
  USER_ROLE_LABELS,
  downloadBulkStudentCodes,
  useBulkEmailSetPasswordLinks,
  useCreateRoleAccessCode,
  useEnrollments,
  useFacultyProfiles,
  useRevokeRoleAccessCode,
  useRoleAccessCodes,
  type RoleAccessCode,
  type UserRole,
} from "@/features/admin/api"
import { useTerms } from "@/features/terms/api"
import { normalizeApiError } from "@/lib/error"

/**
 * Closed registration controls.
 *
 * AEGIS has no public sign-up. A school-issued access code is the only
 * self-service way to create an account. The code carries the role, the module
 * the account lands in, and the school's own number for the person (a student's
 * LRN, or an employee ID) — the applicant never chooses or types any of them.
 */
export function AdminAccessCodesPage() {
  const codesQuery = useRoleAccessCodes()
  const codes = codesQuery.data ?? []

  const { pagination, pageRows, setPageSize } = useDataTablePagination(
    codes,
    15,
    "access-codes"
  )

  const columns: readonly DataTableColumn<RoleAccessCode>[] = [
    {
      key: "code",
      header: "Code",
      cell: (code) => (
        <div className="flex items-center gap-1">
          <span className="font-mono text-sm whitespace-nowrap">
            {code.code}
          </span>
          <CopyCodeButton code={code.code} />
        </div>
      ),
    },
    {
      key: "role",
      header: "Role & module",
      cell: (code) => (
        <div className="min-w-0">
          <Badge variant="secondary" data-user-role={code.assigned_role}>
            {USER_ROLE_LABELS[code.assigned_role] ?? code.assigned_role}
          </Badge>
          <div className="text-xs whitespace-nowrap text-muted-foreground">
            {code.assigned_module}
            {code.member_number ? ` · ${code.member_number}` : ""}
          </div>
        </div>
      ),
    },
    {
      key: "usage",
      header: "Usage",
      cell: (code) => (
        <span className="text-sm text-muted-foreground whitespace-nowrap">
          {code.used_count} / {code.max_uses}
        </span>
      ),
    },
    {
      key: "expires",
      header: "Expires",
      cell: (code) => (
        <span className="text-sm text-muted-foreground whitespace-nowrap">
          {code.expires_at ? formatDate(code.expires_at) : "Never"}
        </span>
      ),
    },
    {
      key: "status",
      header: "Status",
      cell: (code) => (
        <Badge
          status={code.is_usable ? "active" : "inactive"}
          variant="outline"
        >
          {code.is_usable
            ? "Usable"
            : !code.is_active
              ? "Revoked"
              : code.uses_left === 0
                ? "Used up"
                : "Expired"}
        </Badge>
      ),
    },
    {
      key: "actions",
      header: <span className="sr-only">Actions</span>,
      cell: (code) => <RevokeCodeButton code={code} />,
    },
  ]

  return (
    <div className="space-y-6">
      <div className="flex flex-col gap-1">
        <h2 className="text-2xl font-bold text-foreground">Access codes</h2>
        <p className="text-sm text-muted-foreground">
          Each code admits one person, with the role and module you choose here.
          There is no public registration anywhere in the app.
        </p>
      </div>

      <Card>
        <CardHeader>
          <div className="flex flex-wrap items-start justify-between gap-3">
            <div className="space-y-1">
              <CardTitle>Issued codes</CardTitle>
              <CardDescription>
                Revoking a code stops it working; its usage history is kept.
              </CardDescription>
            </div>
            <NewAccessCodeDialog />
          </div>
        </CardHeader>
        <CardContent>
          <DataTable
            caption="Role access codes"
            columns={columns}
            rows={pageRows}
            rowKey={(code) => code.id}
            isLoading={codesQuery.isLoading}
            error={
              codesQuery.isError
                ? normalizeApiError(codesQuery.error).message
                : null
            }
            loadingLabel="Loading access codes"
            emptyMessage="No access codes have been issued."
            pagination={pagination}
            onPageSizeChange={setPageSize}
          />
        </CardContent>
      </Card>

      <BulkOnboardingCard />
    </div>
  )
}

/**
 * Bulk onboarding for a term's imported students.
 *
 * A student import creates an account per row with a password nobody knows, so
 * an imported student cannot sign in until they set their own. This reaches the
 * whole cohort at once: mail the set-password link, or download one access code
 * per student to hand out.
 */
const ALL_TERMS = "all"

function BulkOnboardingCard() {
  const termsQuery = useTerms()
  const terms = termsQuery.data ?? []
  const email = useBulkEmailSetPasswordLinks()

  const [termId, setTermId] = useState(ALL_TERMS)
  const [format, setFormat] = useState<"csv" | "xlsx" | "pdf">("xlsx")
  const [downloading, setDownloading] = useState(false)
  const [downloadError, setDownloadError] = useState<string | null>(null)

  const scope = termId === ALL_TERMS ? undefined : termId
  const termOptions = [
    { value: ALL_TERMS, label: "All terms" },
    ...terms.map((term) => ({
      value: term.id,
      label: `${term.name} (${term.academic_year})${term.is_active ? " — active" : ""}`,
    })),
  ]

  async function onDownload() {
    setDownloadError(null)
    setDownloading(true)
    try {
      await downloadBulkStudentCodes(format, scope)
    } catch (caught) {
      setDownloadError(normalizeApiError(caught).message)
    } finally {
      setDownloading(false)
    }
  }

  return (
    <Card>
      <CardHeader>
        <CardTitle>Bulk onboarding</CardTitle>
        <CardDescription>
          For a term&apos;s imported students: their accounts already exist but
          nobody knows the password, so they cannot sign in yet. One run reaches
          the whole cohort.
        </CardDescription>
      </CardHeader>
      <CardContent className="space-y-5">
        <ChoiceField
          label="Term"
          id="bulk-onboarding-term"
          value={termId}
          onChange={setTermId}
          options={termOptions}
          hint="Every student who still needs onboarding, or just one term's."
        />

        <div className="space-y-2">
          <Button
            onClick={() => email.mutate({ term_id: scope })}
            disabled={email.isPending}
          >
            {email.isPending ? "Sending…" : "Email set-password links"}
          </Button>
          <p className="text-xs text-muted-foreground">
            Sends the same one-time 24-hour link Admin → Users sends. Runs in
            batches; follow the count and press again if some are still waiting.
          </p>
          {email.isSuccess ? (
            <p role="status" className="text-sm text-muted-foreground">
              {email.data.detail}
              {email.data.remaining > 0
                ? ` ${email.data.remaining} still waiting — run it again for the next batch.`
                : " Nobody is left waiting."}
              {email.data.failed > 0
                ? ` ${email.data.failed} could not be sent.`
                : ""}
            </p>
          ) : null}
          {email.isError ? (
            <ErrorNote message={normalizeApiError(email.error).message} />
          ) : null}
        </div>

        <div className="flex flex-wrap items-end gap-3">
          <ChoiceField
            label="File format"
            id="bulk-onboarding-format"
            value={format}
            onChange={(value) => setFormat(value as "csv" | "xlsx" | "pdf")}
            options={[
              { value: "xlsx", label: "Excel (.xlsx)" },
              { value: "csv", label: "CSV" },
              { value: "pdf", label: "PDF" },
            ]}
            className="w-56"
          />
          <Button
            variant="outline"
            onClick={onDownload}
            disabled={downloading}
          >
            {downloading ? "Preparing…" : "Download codes"}
          </Button>
        </div>
        <p className="text-xs text-muted-foreground">
          One code per student, carrying their LRN, for students with no working
          email address — hand out the slip; they activate at /activate with
          their own email. Running it again reuses the same codes.
        </p>
        {downloadError ? <ErrorNote message={downloadError} /> : null}
      </CardContent>
    </Card>
  )
}

/**
 * Copy a code to the clipboard. The code is a credential the administrator
 * has to hand to a person, so retyping it is the only thing this saves.
 */
function CopyCodeButton({ code }: { code: string }) {
  const [copied, setCopied] = useState(false)

  return (
    <Button
      type="button"
      variant="ghost"
      size="sm"
      aria-label={`Copy access code ${code}`}
      onClick={() => {
        const written = navigator.clipboard?.writeText(code)
        if (!written) return
        void written.then(() => {
          setCopied(true)
          window.setTimeout(() => setCopied(false), 2000)
        })
      }}
    >
      {copied ? (
        <Check aria-hidden="true" className="size-4" />
      ) : (
        <Copy aria-hidden="true" className="size-4" />
      )}
      {copied ? "Copied" : "Copy"}
    </Button>
  )
}

/** Revoke a code without deleting it. */
function RevokeCodeButton({ code }: { code: RoleAccessCode }) {
  const revoke = useRevokeRoleAccessCode()
  const [open, setOpen] = useState(false)

  if (!code.is_active) {
    return <span className="text-xs text-muted-foreground">—</span>
  }

  return (
    <>
      <Button
        type="button"
        variant="ghost"
        size="sm"
        className="text-destructive hover:text-destructive"
        onClick={() => {
          revoke.reset()
          setOpen(true)
        }}
      >
        Revoke
      </Button>
      <ConfirmDialog
        open={open}
        onOpenChange={(next) => {
          if (!next) setOpen(false)
        }}
        title="Revoke this access code?"
        description="Anyone holding it can no longer create an account. Accounts it already admitted are unaffected."
        confirmLabel="Revoke"
        pending={revoke.isPending}
        onConfirm={() =>
          revoke.mutate({ id: code.id }, { onSuccess: () => setOpen(false) })
        }
      />
      {revoke.isError ? (
        <ErrorNote message={normalizeApiError(revoke.error).message} />
      ) : null}
    </>
  )
}

/** Roles whose account needs the school's own number for the person. */
const ROLES_NEEDING_MEMBER_NUMBER: readonly UserRole[] = [
  "student",
  "faculty",
  "guidance",
]

const EMPTY_CODE_FORM = {
  assigned_role: "student" as UserRole,
  member_number: "",
  expires_at: "",
}

function NewAccessCodeDialog() {
  const create = useCreateRoleAccessCode()
  // The imported roster, so a student code can name a learner instead of a
  // typed LRN. Staff still type their own employee id: it is not in the roster.
  const enrollments = useEnrollments()
  // The staff roster, for the same reason: a code's member number is the
  // employee id, and that is a field the school already keeps on the profile.
  const faculty = useFacultyProfiles()
  const [open, setOpen] = useState(false)
  const [form, setForm] = useState(EMPTY_CODE_FORM)

  const needsMemberNumber = ROLES_NEEDING_MEMBER_NUMBER.includes(
    form.assigned_role
  )
  const memberNumber = form.member_number.trim()
  const canSubmit = !needsMemberNumber || memberNumber.length > 0

  // One entry per learner: an enrollment repeats if the learner appears in more
  // than one year. The LRN is the code's member number and its option value, so
  // the Label carries the name and section the administrator recognises.
  const byNumber = new Map(
    (enrollments.list.data ?? []).map((entry) => [entry.student_id, entry])
  )
  const studentOptions = [...byNumber.values()]
    .filter((entry) => entry.student_id)
    .sort((a, b) => a.student_name.localeCompare(b.student_name))
    .map((entry) => ({
      value: entry.student_id,
      label: `${entry.student_name} — ${entry.section_name} (${entry.student_id})`,
    }))

  const facultyOptions = (faculty.data ?? [])
    .filter((entry) => entry.employee_id)
    .map((entry) => ({
      value: entry.employee_id,
      label: `${entry.name} (${entry.employee_id})`,
    }))

  return (
    <Dialog open={open} onOpenChange={setOpen}>
      <DialogTrigger asChild>
        <Button>New code</Button>
      </DialogTrigger>
      <DialogContent className="sm:max-w-lg">
        <DialogHeader>
          <DialogTitle>Issue an access code</DialogTitle>
          <DialogDescription>
            The role below decides where the person lands after activating. A
            student or staff code also carries the school's own number for that
            person, so they never type it. One code admits one person; the code
            itself is generated for you.
          </DialogDescription>
        </DialogHeader>

        <form
          className="space-y-3"
          onSubmit={(event) => {
            event.preventDefault()
            if (!canSubmit) return
            create.mutate(
              {
                assigned_role: form.assigned_role,
                ...(memberNumber ? { member_number: memberNumber } : {}),
                // One code, one person: the code is single-use and generated
                // server-side, so neither is a field on this form.
                max_uses: 1,
                expires_at: form.expires_at || null,
              },
              {
                onSuccess: () => {
                  setOpen(false)
                  setForm(EMPTY_CODE_FORM)
                },
              }
            )
          }}
        >
          <ChoiceField
            label="Role"
            id="new-code-role"
            value={form.assigned_role}
            onChange={(value) =>
              setForm({ ...form, assigned_role: value as UserRole })
            }
            options={USER_ROLES.map((role) => ({
              value: role,
              label: USER_ROLE_LABELS[role],
            }))}
          />
          {needsMemberNumber ? (
            form.assigned_role === "student" ? (
              <ChoiceField
                label="Student"
                id="new-code-member-number"
                value={form.member_number}
                onChange={(value) =>
                  setForm({ ...form, member_number: value })
                }
                options={studentOptions}
                required
                emptyLabel="No imported students yet. Import the roster first."
                hint="Pick the learner; the code carries their LRN. Give this code only to them."
              />
            ) : form.assigned_role === "faculty" ? (
              <ChoiceField
                label="Faculty member"
                id="new-code-member-number"
                value={form.member_number}
                onChange={(value) =>
                  setForm({ ...form, member_number: value })
                }
                options={facultyOptions}
                required
                emptyLabel="No faculty accounts yet. Add the staff member first."
                hint="Pick the staff member; the code carries their employee ID. Give this code only to them."
              />
            ) : (
              <Field
                label="Employee ID"
                id="new-code-member-number"
                value={form.member_number}
                onChange={(value) =>
                  setForm({ ...form, member_number: value })
                }
                hint="The school's own number for this person. It is stored on the code, so give this code only to them."
                required
              />
            )
          ) : null}
          <Field
            label="Expires on"
            id="new-code-expires"
            type="date"
            value={form.expires_at}
            onChange={(value) => setForm({ ...form, expires_at: value })}
            hint="Optional. Leave blank for a code that never expires."
          />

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
              {create.isPending ? "Creating…" : "Create code"}
            </Button>
          </DialogFooter>
        </form>
      </DialogContent>
    </Dialog>
  )
}

function formatDate(value: string): string {
  const parsed = new Date(value)
  if (Number.isNaN(parsed.getTime())) return value
  return parsed.toLocaleDateString(undefined, {
    year: "numeric",
    month: "short",
    day: "numeric",
  })
}
