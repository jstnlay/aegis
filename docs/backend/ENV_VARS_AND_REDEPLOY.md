# Closed registration, HTTPS mail, and multi-term data — env & redeploy

This is the operator's checklist for the changes that ship together:

- **HTTPS mail** instead of SMTP (Render's free plan blocks ports 25/465/587).
- **Closed, role-based registration** — no public sign-up anywhere.
- **A CMS liveness probe** at `GET /health` that touches no database.
- **Academic terms** — one active term, every dataset tagged with a term, a
  global term filter in all five role dashboards.

Everything below is environment-only; no secret is stored in the repository.

---

## 1. New and changed environment variables

### 1a. Render — Backend (`aegis`) and CMS (`aegis-cms`)

| Variable | Service | Status | Value / meaning |
| --- | --- | --- | --- |
| `EMAIL_BACKEND` | Backend | **changed default** | Unset, production now defaults to `core.email.BrevoEmailBackend`. Set explicitly only to choose another HTTPS backend: `core.email.ResendEmailBackend`, `core.email.Smtp2GoEmailBackend`, or `core.email.AppsScriptEmailBackend`. |
| `BREVO_API_KEY` | Backend | **new (default provider)** | Brevo API key (`xkeysib-...`). Sends from a single verified email address, so no domain is needed. |
| `APPS_SCRIPT_EMAIL_URL` | Backend | **new** | Deployed Google Apps Script web-app URL. Used only when `EMAIL_BACKEND=core.email.AppsScriptEmailBackend`. |
| `APPS_SCRIPT_EMAIL_SECRET` | Backend | **new (optional)** | Shared value the Apps Script checks before sending. Optional. |
| `EMAIL_MX_VALIDATION_ENABLED` | Backend | **new** | `true` (default) checks the email domain has an MX record before activation. Set `false` only if the school's DNS resolver is unreliable. Transient resolver failures already fail open. |
| `EMAIL_TIMEOUT` | Backend | unchanged | Seconds before a provider call gives up. Default `10`. |
| `DEFAULT_FROM_EMAIL` | Backend | unchanged | Must match a sender the chosen provider has verified. |
| `AEGIS_FRONTEND_URL` | Backend | unchanged (now drives more links) | Base URL for every emailed link: password reset, activation, and the parent invitation `…/parent/accept-invite?token=…`. Already set to the Vercel URL. |
| `REDIS_URL` | Backend | unchanged | Shared throttle cache. Without it, rate limits are per worker. |

The SMTP set (`EMAIL_HOST`, `EMAIL_PORT`, `EMAIL_HOST_USER`, `EMAIL_HOST_PASSWORD`, `EMAIL_USE_TLS`) stays in `render.yaml` but is **for a paid plan only**. On the free plan, leaving `EMAIL_BACKEND` unset (or pointing it at an HTTPS backend) is correct.

| Variable | Service | Status | Value / meaning |
| --- | --- | --- | --- |
| `healthCheckPath` | CMS (`render.yaml`) | **new** | `/health/`. Render and uptime monitors get `200 {"status":"ok"}` from a middleware registered before anything touches the database. |
| `STRAPI_ADMIN_EMAIL` | CMS | **new** | Address of the CMS administrator. Paired with the password below, the bootstrap leaves that account at that password on every boot — the way back in when the reset email cannot be sent (see §2b). Unset: no account is created or reset. |
| `STRAPI_ADMIN_PASSWORD` | CMS | **new** | That administrator's password. Strapi's rule: at least 8 characters with one number and one uppercase letter. Unset: nothing is provisioned. |
| `HOST` | CMS | unchanged | `0.0.0.0` (required on Render). |

### 1b. Vercel — Frontend

No frontend variable changed for this work; the existing set keeps working:

| Variable | Status | Value / meaning |
| --- | --- | --- |
| `VITE_API_BASE_URL` | unchanged | Frontend → backend base URL. |
| `VITE_API_UPSTREAM_URL` | unchanged | Dev-proxy rewrite target (the Vercel rewrite in `frontend/vercel.json` also forwards `/api/*`). |
| `VITE_SENTRY_DSN` | unchanged | Frontend error reporting. Unset = off. |
| `VITE_VAPID_PUBLIC_KEY` | unchanged | Web Push public key; must pair with Render's `VAPID_PUBLIC_KEY`. |

### 1c. Deprecated / no longer required

| Item | Note |
| --- | --- |
| SMTP delivery on the free plan | Not deprecated API-wise, but unusable: the free plan blocks the SMTP ports. Use an HTTPS backend. |
| Public registration | There is no longer any public sign-up route or page. Accounts are created by an administrator or by redeeming a school-issued access code. This is not an env var; it removes a capability. |

---

## 2. Create the first administrator

Closed registration means no one can self-register as an administrator. Bootstrap
the first one on the service shell (Render → `aegis` → Shell), or locally against
production settings:

```bash
python manage.py createsuperuser   # or reuse the provisioned QA administrator
```

After that, every further account is issued from inside the app:

- **Admin → Access Codes**: issue a code for one role (and module). A student or
  staff code also carries the school's own number for that person (the student's
  LRN, or an employee ID), so the person never types it. Give the code to that
  person only: it admits exactly one account. See usage and revoke it here too.
- **Admin → Terms**: create a term; the first term is active automatically. (The
  deploy migration `0006_seed_default_academic_terms` already creates **Term 1**,
  **Term 2** and **Term 3**, so a deployment needs no step here.)
- **Admin → Users**: provision an account directly (it gets a set-password link by email).

The person then opens the frontend **Sign in** page → **Activate your account**
(`/activate`) and enters their email, the code, the six-digit code mailed to
them, and a password. The role, the module and the person's school number all
come from the code.

### Onboarding an imported class

A student import creates one account per row with a password nobody knows, so an
imported student cannot sign in until they set their own. **Admin → Access
Codes → Bulk onboarding** does that for the whole cohort:

- **Email set-password links** mails the same one-time 24-hour link Admin →
  Users sends, to every student who has not finished onboarding. It runs in
  batches of 50 and reports how many are still waiting; run it again for the
  next batch. A student who still holds a live link is skipped.
- **Download codes** mints (or reuses) one code per student, carrying their LRN,
  and returns it as **Excel, CSV or PDF**. Hand the slip to a student with no
  working email address; they activate at `/activate` with their own email. The
  code claims that student's existing account — it cannot reach any other.

Both honour the **Term** selector: pick one term, or "All terms" for everyone
still waiting.

### 2b. Locked out of the CMS administrator account

Strapi sends its "forgot password" link by email, over SMTP — and Render's free
plan blocks the SMTP ports (§1c), so that mail never leaves the container. Two
ways back in.

**Preferred: provision it from the environment.** Set `STRAPI_ADMIN_EMAIL` and
`STRAPI_ADMIN_PASSWORD` on the `aegis-cms` service (§4b) and redeploy. The
bootstrap then leaves that account at that password on every boot, so the same
pair recovers it again next time. The password needs 8+ characters with a number
and an uppercase letter. Once signed in, change it under **Profile** if you want
one only you know — but the next deploy resets it to the env value, so put the
password you intend to keep in the env var.

**Without a deploy: set the password in the database.** Open the Supabase project
→ **SQL Editor**, and run this with the address and password you want:

```sql
create extension if not exists pgcrypto;

update admin_users
set password = extensions.crypt('<new password>', extensions.gen_salt('bf', 10))
where email = '<admin email>';
```

That writes the same bcrypt hash Strapi checks at sign-in.

---

## 3. Keep the CMS awake (optional, free plan)

A free Render web service spins down after 15 minutes idle and takes about a
minute to wake. To hide that from readers, point any uptime monitor (for example
UptimeRobot, or a Vercel cron) at:

```
https://aegis-cms.onrender.com/health
```

**Interval: 10–14 minutes.** Longer than 15 and Render sleeps the service before
the next ping; much shorter wastes the workspace's shared instance hours. The
Django API (`aegis`) is the service every role opens, so it is left to stay
warm on its own; a second always-on ticker would push a free workspace past its
750 shared instance hours and suspend *every* free service.

---

## 4. Update the dashboards and redeploy

### 4a. Render — Backend (`aegis`)

1. Open **Dashboard → aegis → Environment**.
2. Add `BREVO_API_KEY` (your Brevo key). Leave `EMAIL_BACKEND` unset to use the
   Brevo HTTPS default, or set it to another HTTPS backend listed in §1a.
3. Confirm `DEFAULT_FROM_EMAIL` is an address verified with that provider.
4. Optionally set `APPS_SCRIPT_EMAIL_URL` + `APPS_SCRIPT_EMAIL_SECRET` (Apps
   Script) or `EMAIL_MX_VALIDATION_ENABLED=false` (only if MX lookups misbehave).
5. Save. Render redeploys on the environment change; the build runs
   `pip install && python manage.py migrate && provision_qa_accounts`, so the
   new `AcademicTerm`, `RoleAccessCode`, `ActivationOTP` and term columns are
   created automatically. The `academics` migration `0006_seed_default_academic_terms`
   also creates **Term 1**, **Term 2** and **Term 3** (the current one active),
   so the header term selector has the three terms to offer with no admin step.

### 4b. Render — CMS (`aegis-cms`)

1. **Dashboard → aegis-cms → Settings → Health Check Path** → `/health/`
   (or apply the updated `render.yaml`).
2. **Dashboard → aegis-cms → Environment**: add `STRAPI_ADMIN_EMAIL` (the
   administrator's address) and `STRAPI_ADMIN_PASSWORD` (8+ characters with a
   number and an uppercase letter). This is the way back in if the password is
   ever lost (§2b); leave them unset and the bootstrap changes nothing.
3. Add the uptime monitor from §3 if you want the CMS kept warm.
4. Redeploy (Settings → Manual Deploy → Deploy latest commit). The new
   `global::health` middleware runs, and the boot log shows either
   `Reset the password of administrator <address>` or
   `Created the first administrator <address>`.

### 4c. Vercel — Frontend

1. No variable change required. Confirm `VITE_API_BASE_URL` still points at the
   Render backend.
2. Redeploy the latest commit (Vercel → Deployments → … → Redeploy, or push to
   the production branch). The new routes ship with the build:
   - `/activate` — access-code activation
   - `/parent/accept-invite` — parent invitation (`/accept-invitation` still works)
   - `/app/admin/terms` and `/app/admin/access-codes`

### 4d. Verify after deploy

1. `GET https://aegis-0pav.onrender.com/api/v1/health/` → `200`.
2. `GET https://aegis-cms.onrender.com/health` → `200 {"status":"ok"}`.
3. `https://aegis-cms.onrender.com/admin` → sign in with the
   `STRAPI_ADMIN_EMAIL` / `STRAPI_ADMIN_PASSWORD` pair.
4. Sign in as an administrator → **Terms** lists **Term 1**, **Term 2** and
   **Term 3** with the current one active → **Access Codes** lets you issue one.
5. Issue a code, open `/activate`, activate a test account, confirm the welcome
   email arrived and that sign-in lands in the code's role module.

---

## 5. Term data model (what the dropdown scopes)

`AcademicTerm` has `name`, `academic_year`, `start_date`, `end_date`,
`is_active`. Exactly one term is active; activating another archives the
previous one without deleting its records. These carry a `term` foreign key and
are never mixed across terms:

`StudentProfile`, `Enrollment`, `Grade`, `GradingPeriod`, `AttendanceRecord`,
`RiskScore`, `RiskAlert`, `ImportJob`.

Writes derive their term when it is not supplied (a grade from its grading
period, attendance from its date, a risk score from the student's term or the
active term). Every analytics and prediction endpoint accepts `?term_id=<uuid>`
and defaults to the active term.
