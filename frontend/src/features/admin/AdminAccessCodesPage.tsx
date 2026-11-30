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
  useAllowedUsers,
  useCreateAllowedUser,
  useCreateRoleAccessCode,
  useDeleteAllowedUser,
  useRevokeRoleAccessCode,
  useRoleAccessCodes,
  type AllowedUserRosterEntry,
  type RoleAccessCode,
  type UserRole,
} from "@/features/admin/api"
import { normalizeApiError } from "@/lib/error"

/**
 * Closed registration controls.
 *
 * AEGIS has no public sign-up. A school-issued access code is the only
 * self-service way to create an account, and the code carries the role and
 * module the account receives — the applicant never chooses either. The
 * roster below is the optional second check: when it is populated, activation
 * also requires the person's institutional id to be listed and unclaimed.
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

      <RosterCard />
    </div>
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

const EMPTY_CODE_FORM = {
  code: "",
  assigned_role: "student" as UserRole,
  max_uses: "1",
  expires_at: "",
}

function NewAccessCodeDialog() {
  const create = useCreateRoleAccessCode()
  const [open, setOpen] = useState(false)
  const [form, setForm] = useState(EMPTY_CODE_FORM)

  const maxUses = Number.parseInt(form.max_uses, 10)
  const canSubmit = Number.isInteger(maxUses) && maxUses >= 1

  return (
    <Dialog open={open} onOpenChange={setOpen}>
      <DialogTrigger asChild>
        <Button>New code</Button>
      </DialogTrigger>
      <DialogContent className="sm:max-w-lg">
        <DialogHeader>
          <DialogTitle>Issue an access code</DialogTitle>
          <DialogDescription>
            The role below decides where the person lands after activating.
            Leave the code blank to have the server generate one.
          </DialogDescription>
        </DialogHeader>

        <form
          className="space-y-3"
          onSubmit={(event) => {
            event.preventDefault()
            if (!canSubmit) return
            create.mutate(
              {
                ...(form.code.trim() ? { code: form.code.trim() } : {}),
                assigned_role: form.assigned_role,
                max_uses: maxUses,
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
          <Field
            label="Maximum uses"
            id="new-code-max-uses"
            type="number"
            value={form.max_uses}
            onChange={(value) => setForm({ ...form, max_uses: value })}
            hint="How many people may activate with this one code."
            required
          />
          <Field
            label="Expires on"
            id="new-code-expires"
            type="date"
            value={form.expires_at}
            onChange={(value) => setForm({ ...form, expires_at: value })}
            hint="Optional. Leave blank for a code that never expires."
          />
          <Field
            label="Code"
            id="new-code-value"
            value={form.code}
            onChange={(value) => setForm({ ...form, code: value })}
            hint="Optional. Leave blank to generate one."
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

/**
 * The optional activation roster.
 *
 * Populating it makes activation require a matching, unclaimed institutional
 * id. Leaving it empty means a code alone admits the person.
 */
function RosterCard() {
  const rosterQuery = useAllowedUsers()
  const rows = rosterQuery.data ?? []

  const { pagination, pageRows, setPageSize } = useDataTablePagination(
    rows,
    10,
    "roster"
  )

  const columns: readonly DataTableColumn<AllowedUserRosterEntry>[] = [
    {
      key: "name",
      header: "Name",
      cell: (entry) => (
        <div className="min-w-0">
          <div className="font-medium whitespace-nowrap">{entry.full_name}</div>
          <div className="text-xs whitespace-nowrap text-muted-foreground">
            {entry.institutional_id}
          </div>
        </div>
      ),
    },
    {
      key: "role",
      header: "Role",
      cell: (entry) => (
        <Badge variant="secondary" data-user-role={entry.assigned_role}>
          {USER_ROLE_LABELS[entry.assigned_role] ?? entry.assigned_role}
        </Badge>
      ),
    },
    {
      key: "claimed",
      header: "Claimed",
      cell: (entry) => (
        <span className="text-sm text-muted-foreground whitespace-nowrap">
          {entry.is_claimed
            ? (entry.claimed_by_email ?? "Yes")
            : "Not yet"}
        </span>
      ),
    },
    {
      key: "actions",
      header: <span className="sr-only">Actions</span>,
      cell: (entry) => <DeleteRosterButton entry={entry} />,
    },
  ]

  return (
    <Card>
      <CardHeader>
        <div className="flex flex-wrap items-start justify-between gap-3">
          <div className="space-y-1">
            <CardTitle>Activation roster</CardTitle>
            <CardDescription>
              Optional. When this list has entries, activation also requires the
              institutional id to be listed here and not already claimed.
            </CardDescription>
          </div>
          <NewRosterEntryDialog />
        </div>
      </CardHeader>
      <CardContent>
        <DataTable
          caption="Activation roster"
          columns={columns}
          rows={pageRows}
          rowKey={(entry) => entry.id}
          isLoading={rosterQuery.isLoading}
          error={
            rosterQuery.isError
              ? normalizeApiError(rosterQuery.error).message
              : null
          }
          loadingLabel="Loading roster"
          emptyMessage="The roster is empty, so a code alone admits a person."
          pagination={pagination}
          onPageSizeChange={setPageSize}
        />
      </CardContent>
    </Card>
  )
}

function DeleteRosterButton({ entry }: { entry: AllowedUserRosterEntry }) {
  const remove = useDeleteAllowedUser()
  const [open, setOpen] = useState(false)

  return (
    <>
      <Button
        type="button"
        variant="ghost"
        size="sm"
        className="text-destructive hover:text-destructive"
        onClick={() => {
          remove.reset()
          setOpen(true)
        }}
      >
        Remove
      </Button>
      <ConfirmDialog
        open={open}
        onOpenChange={(next) => {
          if (!next) setOpen(false)
        }}
        title={`Remove ${entry.full_name}?`}
        description="They will no longer be accepted during activation. A claimed entry is not affected by name; removing it only closes the listing."
        confirmLabel="Remove"
        pending={remove.isPending}
        onConfirm={() =>
          remove.mutate({ id: entry.id }, { onSuccess: () => setOpen(false) })
        }
      />
      {remove.isError ? (
        <ErrorNote message={normalizeApiError(remove.error).message} />
      ) : null}
    </>
  )
}

const EMPTY_ROSTER_FORM = {
  institutional_id: "",
  full_name: "",
  assigned_role: "student" as UserRole,
}

function NewRosterEntryDialog() {
  const create = useCreateAllowedUser()
  const [open, setOpen] = useState(false)
  const [form, setForm] = useState(EMPTY_ROSTER_FORM)

  const canSubmit =
    form.institutional_id.trim().length > 0 &&
    form.full_name.trim().length > 0

  return (
    <Dialog open={open} onOpenChange={setOpen}>
      <DialogTrigger asChild>
        <Button variant="outline">Add person</Button>
      </DialogTrigger>
      <DialogContent className="sm:max-w-lg">
        <DialogHeader>
          <DialogTitle>Add to the roster</DialogTitle>
          <DialogDescription>
            The institutional id is what activation checks. It is the student
            or employee number the school already uses.
          </DialogDescription>
        </DialogHeader>

        <form
          className="space-y-3"
          onSubmit={(event) => {
            event.preventDefault()
            if (!canSubmit) return
            create.mutate(
              {
                institutional_id: form.institutional_id.trim(),
                full_name: form.full_name.trim(),
                assigned_role: form.assigned_role,
              },
              {
                onSuccess: () => {
                  setOpen(false)
                  setForm(EMPTY_ROSTER_FORM)
                },
              }
            )
          }}
        >
          <Field
            label="Institutional ID"
            id="new-roster-id"
            value={form.institutional_id}
            onChange={(value) => setForm({ ...form, institutional_id: value })}
            required
          />
          <Field
            label="Full name"
            id="new-roster-name"
            value={form.full_name}
            onChange={(value) => setForm({ ...form, full_name: value })}
            required
          />
          <ChoiceField
            label="Role"
            id="new-roster-role"
            value={form.assigned_role}
            onChange={(value) =>
              setForm({ ...form, assigned_role: value as UserRole })
            }
            options={USER_ROLES.map((role) => ({
              value: role,
              label: USER_ROLE_LABELS[role],
            }))}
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
              {create.isPending ? "Adding…" : "Add person"}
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
