import { useState } from "react"
import { Link } from "react-router-dom"
import { KeyRound, Loader2, MailCheck } from "lucide-react"

import { Button } from "@/components/ui/button"
import {
  Card,
  CardContent,
  CardDescription,
  CardHeader,
} from "@/components/ui/card"
import { ChoiceField, Field } from "@/components/ui/form-field"
import {
  requestActivationOtpRequest,
  verifyActivationOtpRequest,
} from "@/features/auth/api"
import { normalizeApiError } from "@/lib/error"

const RELATIONSHIPS = [
  { value: "mother", label: "Mother" },
  { value: "father", label: "Father" },
  { value: "guardian", label: "Guardian" },
  { value: "other", label: "Other" },
] as const

/**
 * Closed, role-based account activation (no public registration).
 *
 * AEGIS has no open sign-up. A person creates an account only when the school
 * has issued them an access code, or when an administrator provisioned the
 * account directly. This page is the first path: the applicant proves control
 * of their email with a six-digit code, then chooses a password. The role and
 * module come from the access code, never from this form.
 */
export function ActivateAccountPage() {
  const [step, setStep] = useState<"request" | "verify">("request")
  const [email, setEmail] = useState("")
  const [accessCode, setAccessCode] = useState("")
  const [fullName, setFullName] = useState("")
  const [institutionalId, setInstitutionalId] = useState("")
  const [otp, setOtp] = useState("")
  const [password, setPassword] = useState("")
  const [confirmPassword, setConfirmPassword] = useState("")
  const [studentId, setStudentId] = useState("")
  const [employeeId, setEmployeeId] = useState("")
  const [relationship, setRelationship] = useState("other")
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState<string | null>(null)
  const [doneEmail, setDoneEmail] = useState<string | null>(null)

  async function onRequest(event: React.FormEvent) {
    event.preventDefault()
    setError(null)
    setBusy(true)
    try {
      await requestActivationOtpRequest({
        email,
        full_name: fullName,
        access_code: accessCode,
        institutional_id: institutionalId,
      })
      setStep("verify")
    } catch (caught) {
      const normalized = normalizeApiError(caught)
      if (normalized.isCancelled) return
      setError(normalized.message)
    } finally {
      setBusy(false)
    }
  }

  async function onVerify(event: React.FormEvent) {
    event.preventDefault()
    setError(null)
    if (password !== confirmPassword) {
      setError("The two passwords do not match.")
      return
    }
    setBusy(true)
    try {
      const result = await verifyActivationOtpRequest({
        email,
        otp,
        password,
        confirm_password: confirmPassword,
        full_name: fullName,
        institutional_id: institutionalId,
        student_id: studentId,
        employee_id: employeeId,
        relationship,
      })
      setDoneEmail(result.email)
    } catch (caught) {
      const normalized = normalizeApiError(caught)
      if (normalized.isCancelled) return
      setError(normalized.message)
    } finally {
      setBusy(false)
    }
  }

  if (doneEmail) {
    return (
      <Shell icon={<MailCheck aria-hidden="true" />} title="Your account is ready">
        <p className="text-sm text-muted-foreground">
          Sign in with <span className="font-medium">{doneEmail}</span> and the
          password you just chose. You will land in the module your access code
          assigned.
        </p>
        <Button asChild className="w-full">
          <Link to="/login">Sign in</Link>
        </Button>
      </Shell>
    )
  }

  return (
    <Shell
      icon={<KeyRound aria-hidden="true" />}
      title={step === "request" ? "Activate your account" : "Enter your code"}
    >
      <p className="text-sm text-muted-foreground">
        {step === "request"
          ? "Enter the access code your school gave you. We will email a six-digit code to confirm your address."
          : `We sent a six-digit code to ${email}. It works once, for ten minutes.`}
      </p>

      {error ? (
        <div
          role="alert"
          className="rounded-sm border border-destructive/20 bg-destructive/5 px-3 py-2 text-sm text-destructive"
        >
          {error}
        </div>
      ) : null}

      {step === "request" ? (
        <form className="space-y-4" onSubmit={(e) => void onRequest(e)} noValidate>
          <Field
            id="activate-name"
            label="Full name"
            value={fullName}
            onChange={setFullName}
          />
          <Field
            id="activate-email"
            label="Email address"
            value={email}
            onChange={setEmail}
            required
          />
          <Field
            id="activate-code"
            label="Access code"
            value={accessCode}
            onChange={setAccessCode}
            required
          />
          <Field
            id="activate-institutional"
            label="Institutional ID"
            value={institutionalId}
            onChange={setInstitutionalId}
            hint="Only if your school listed you on a roster."
          />
          <Button type="submit" className="w-full" disabled={busy}>
            {busy ? (
              <Loader2 className="size-4 animate-spin" aria-hidden="true" />
            ) : null}
            {busy ? "Sending…" : "Send my code"}
          </Button>
        </form>
      ) : (
        <form className="space-y-4" onSubmit={(e) => void onVerify(e)} noValidate>
          <Field
            id="activate-otp"
            label="Six-digit code"
            value={otp}
            onChange={setOtp}
            maxLength={6}
            required
            hint="Tip: you can paste the code from the email."
          />
          <Field
            id="activate-password"
            label="Choose a password"
            type="password"
            value={password}
            onChange={setPassword}
            required
          />
          <Field
            id="activate-confirm"
            label="Confirm password"
            type="password"
            value={confirmPassword}
            onChange={setConfirmPassword}
            required
          />

          {/*
            One of these applies, depending on the role the access code
            carries. The server reads the role from the code and ignores the
            fields that do not belong to it, so leaving the others blank is
            correct — not an incomplete form.
          */}
          <details className="rounded-sm border border-border px-3 py-2">
            <summary className="cursor-pointer text-sm font-medium">
              Student or staff details
            </summary>
            <div className="mt-3 space-y-4">
              <Field
                id="activate-student"
                label="Student number"
                value={studentId}
                onChange={setStudentId}
                hint="Required for a Student code. The number your school issued to you."
              />
              <Field
                id="activate-employee"
                label="Employee ID"
                value={employeeId}
                onChange={setEmployeeId}
                hint="Required for a Faculty or Guidance code."
              />
              <ChoiceField
                id="activate-relationship"
                label="Relationship to student"
                value={relationship}
                onChange={setRelationship}
                options={RELATIONSHIPS}
              />
            </div>
          </details>

          <Button type="submit" className="w-full" disabled={busy}>
            {busy ? (
              <Loader2 className="size-4 animate-spin" aria-hidden="true" />
            ) : null}
            {busy ? "Creating account…" : "Create my account"}
          </Button>
          <Button
            type="button"
            variant="ghost"
            className="w-full"
            onClick={() => {
              setStep("request")
              setError(null)
            }}
            disabled={busy}
          >
            Use a different code
          </Button>
        </form>
      )}

      <p className="text-center text-sm text-muted-foreground">
        Already have an account? <Link to="/login">Sign in</Link>
      </p>
    </Shell>
  )
}

function Shell({
  icon,
  title,
  children,
}: {
  icon: React.ReactNode
  title: string
  children: React.ReactNode
}) {
  return (
    <div className="flex min-h-svh items-center justify-center bg-background px-4 py-10">
      <Card className="w-full max-w-md">
        <CardHeader className="gap-2 text-center">
          <div className="mx-auto flex size-12 items-center justify-center rounded-md bg-primary text-primary-foreground [&_svg]:size-6">
            {icon}
          </div>
          <h1 className="text-xl font-bold text-foreground">{title}</h1>
          <CardDescription className="sr-only">
            Account activation with a school-issued access code.
          </CardDescription>
        </CardHeader>
        <CardContent className="space-y-4">{children}</CardContent>
      </Card>
    </div>
  )
}
