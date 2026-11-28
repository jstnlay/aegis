import { act, render, screen, waitFor } from "@testing-library/react"
import { useEffect } from "react"
import { beforeEach, describe, expect, it, vi } from "vitest"

import { AuthProvider, useAuth } from "@/features/auth/AuthContext"
import {
  changePasswordRequest,
  fetchCurrentUser,
  loginRequest,
  logoutRequest,
  restorePersistedTokens,
} from "@/features/auth/api"
import { tokenStorage } from "@/lib/auth-storage"
import { queryClient } from "@/lib/queryClient"
import type { User } from "@/types/auth"

/* ---------- vi.hoisted: shared between vi.mock factory + test code --- */

const apiState = vi.hoisted(() => {
  const handlers = new Set<() => void>()
  return {
    emitSessionExpired: () => handlers.forEach((h) => h()),
    onSessionExpired: (handler: () => void) => {
      handlers.add(handler)
      return () => handlers.delete(handler)
    },
  }
})

vi.mock("@/lib/api", () => ({
  onSessionExpired: apiState.onSessionExpired,
}))

vi.mock("@/features/auth/api", () => ({
  loginRequest: vi.fn(),
  logoutRequest: vi.fn(),
  fetchCurrentUser: vi.fn(),
  changePasswordRequest: vi.fn(),
  restorePersistedTokens: vi.fn(),
}))

const mockedLogin = vi.mocked(loginRequest)
const mockedLogout = vi.mocked(logoutRequest)
const mockedMe = vi.mocked(fetchCurrentUser)
const mockedChangePassword = vi.mocked(changePasswordRequest)
const mockedRestore = vi.mocked(restorePersistedTokens)

/* ---------- Test fixtures --------------------------------------------- */

const user: User = {
  id: "u-1",
  email: "student@school.edu",
  username: "student1",
  first_name: "Ana",
  last_name: "Cruz",
  role: "student",
  profile_photo: null,
  phone_number: null,
  address: null,
  language_preference: null,
  is_active: true,
  created_at: "2025-01-01T00:00:00Z",
  updated_at: "2025-01-01T00:00:00Z",
}

const tokenPair = {
  access: "access-token",
  refresh: "refresh-token",
  remember_me: false,
}

/**
 * A NormalizedApiError-shaped object — `normalizeApiError()` is idempotent
 * (it short-circuits when `error.name === "ApiClientError"`), so passing a
 * pre-built object avoids needing a real AxiosError in the test context.
 */
function makeNormalizedError(
  overrides: Partial<{
    code: string
    message: string
    isPasswordChangeRequired: boolean
  }> = {}
) {
  return {
    name: "ApiClientError" as const,
    code: overrides.code ?? "ERROR",
    message: overrides.message ?? "An error occurred.",
    isNetworkError: false,
    isCancelled: false,
    isPasswordChangeRequired: overrides.isPasswordChangeRequired ?? false,
  }
}

/* ---------- Tiny probe / harness components --------------------------- */

function Probe() {
  const {
    status,
    user: currentUser,
    mustChangePassword,
    sessionExpired,
    sessionEndedBy,
  } = useAuth()
  return (
    <div>
      <span data-testid="status">{status}</span>
      <span data-testid="must-change">{String(mustChangePassword)}</span>
      <span data-testid="user-email">{currentUser?.email ?? ""}</span>
      <span data-testid="session-expired">{String(sessionExpired)}</span>
      <span data-testid="session-ended-by">{sessionEndedBy ?? ""}</span>
    </div>
  )
}

/** Exposes the AuthContext action methods to the test via a module-level ref. */
let harnessRef: ReturnType<typeof useAuth> | null = null
function Harness() {
  const auth = useAuth()
  useEffect(() => {
    harnessRef = auth
  }, [auth])
  return <Probe />
}

function renderAuth(children?: React.ReactNode) {
  return render(<AuthProvider>{children ?? <Harness />}</AuthProvider>)
}

function unmountAll() {
  document.body.innerHTML = ""
}

beforeEach(() => {
  vi.clearAllMocks()
  localStorage.clear()
  unmountAll()
  harnessRef = null
})

/* =====================================================================
   1. valid login response
   ===================================================================== */
describe("valid login", () => {
  it("transitions from unauthenticated → authenticated and persists tokens", async () => {
    mockedRestore.mockReturnValue(null)
    mockedLogin.mockResolvedValue({
      ...tokenPair,
      must_change_password: false,
    })
    mockedMe.mockResolvedValue(user)

    renderAuth()

    await waitFor(() => {
      expect(screen.getByTestId("status")).toHaveTextContent("unauthenticated")
    })

    const harness = harnessRef as {
      login: (e: string, p: string) => Promise<void>
    }

    await act(async () => {
      await harness.login("student@school.edu", "secret")
    })

    expect(screen.getByTestId("status")).toHaveTextContent("authenticated")
    expect(screen.getByTestId("must-change")).toHaveTextContent("false")
    expect(screen.getByTestId("user-email")).toHaveTextContent(user.email)
    expect(tokenStorage.getAccessToken()).toBe(tokenPair.access)
    expect(tokenStorage.getRefreshToken()).toBe(tokenPair.refresh)
  })

  it("returns to unauthenticated without tokens when /me fails after login", async () => {
    mockedRestore.mockReturnValue(null)
    mockedLogin.mockResolvedValue({
      ...tokenPair,
      must_change_password: false,
    })
    mockedMe.mockRejectedValue(
      makeNormalizedError({
        code: "AUTHENTICATION_REQUIRED",
        message: "Token has expired.",
      })
    )

    renderAuth()

    await waitFor(() => {
      expect(screen.getByTestId("status")).toHaveTextContent("unauthenticated")
    })

    const harness = harnessRef as {
      login: (e: string, p: string) => Promise<void>
    }

    await act(async () => {
      await harness.login("student@school.edu", "secret")
    })

    expect(screen.getByTestId("status")).toHaveTextContent("unauthenticated")
    expect(screen.getByTestId("user-email")).toHaveTextContent("")
    expect(tokenStorage.getAccessToken()).toBeNull()
    expect(tokenStorage.getRefreshToken()).toBeNull()
  })
})

/* =====================================================================
   2. invalid credentials
   ===================================================================== */
describe("invalid credentials", () => {
  it("stays unauthenticated and does not persist tokens", async () => {
    mockedRestore.mockReturnValue(null)
    mockedLogin.mockRejectedValue(
      makeNormalizedError({
        code: "AUTHENTICATION_REQUIRED",
        message: "Incorrect email or password.",
      })
    )

    renderAuth()

    await waitFor(() => {
      expect(screen.getByTestId("status")).toHaveTextContent("unauthenticated")
    })

    const harness = harnessRef as {
      login: (e: string, p: string) => Promise<void>
    }

    await act(async () => {
      await expect(
        harness.login("student@school.edu", "wrong")
      ).rejects.toThrow()
    })

    expect(screen.getByTestId("status")).toHaveTextContent("unauthenticated")
    expect(tokenStorage.getAccessToken()).toBeNull()
  })
})

/* =====================================================================
   3. refresh success (session restore with valid tokens)
   ===================================================================== */
describe("refresh success", () => {
  it("restores an authenticated session from persisted tokens", async () => {
    tokenStorage.setTokens(tokenPair.access, tokenPair.refresh)
    mockedRestore.mockReturnValue(tokenPair)
    mockedMe.mockResolvedValue(user)

    renderAuth()

    await waitFor(() => {
      expect(screen.getByTestId("status")).toHaveTextContent("authenticated")
    })
    expect(screen.getByTestId("user-email")).toHaveTextContent(user.email)
  })
})

/* =====================================================================
   4. refresh failure (session restore with stale tokens)
   ===================================================================== */
describe("refresh failure", () => {
  it("clears persisted tokens and returns to unauthenticated", async () => {
    tokenStorage.setTokens(tokenPair.access, tokenPair.refresh)
    mockedRestore.mockReturnValue(tokenPair)
    mockedMe.mockRejectedValue(
      makeNormalizedError({
        code: "AUTHENTICATION_REQUIRED",
        message: "Token has expired.",
      })
    )

    renderAuth()

    await waitFor(() => {
      expect(screen.getByTestId("status")).toHaveTextContent("unauthenticated")
    })
    expect(screen.getByTestId("user-email")).toHaveTextContent("")
  })
})

/* =====================================================================
   5. password-change-required response
   ===================================================================== */
describe("password-change-required", () => {
  it("enters restricted state when login returns must_change_password", async () => {
    mockedRestore.mockReturnValue(null)
    mockedLogin.mockResolvedValue({
      ...tokenPair,
      must_change_password: true,
    })

    renderAuth()

    await waitFor(() => {
      expect(screen.getByTestId("status")).toHaveTextContent("unauthenticated")
    })

    const harness = harnessRef as {
      login: (e: string, p: string) => Promise<void>
    }

    await act(async () => {
      await harness.login("student@school.edu", "secret")
    })

    expect(screen.getByTestId("status")).toHaveTextContent("restricted")
    expect(screen.getByTestId("must-change")).toHaveTextContent("true")
    expect(tokenStorage.getAccessToken()).toBe(tokenPair.access)
  })

  it("enters restricted state when /me rejects with password-change-required", async () => {
    tokenStorage.setTokens(tokenPair.access, tokenPair.refresh)
    mockedRestore.mockReturnValue(tokenPair)
    mockedMe.mockRejectedValue(
      makeNormalizedError({
        code: "AUTHENTICATION_REQUIRED",
        message: "Password change required.",
        isPasswordChangeRequired: true,
      })
    )

    renderAuth()

    await waitFor(() => {
      expect(screen.getByTestId("status")).toHaveTextContent("restricted")
    })
    expect(screen.getByTestId("must-change")).toHaveTextContent("true")
  })
})

/* =====================================================================
   /me outcomes after a successful login (password-change-required)
   ===================================================================== */
describe("login then /me password-change-required", () => {
  it("enters restricted when /me rejects with password-change-required after a normal login", async () => {
    mockedRestore.mockReturnValue(null)
    mockedLogin.mockResolvedValue({
      ...tokenPair,
      must_change_password: false,
    })
    mockedMe.mockRejectedValue(
      makeNormalizedError({
        code: "AUTHENTICATION_REQUIRED",
        message: "Password change required.",
        isPasswordChangeRequired: true,
      })
    )

    renderAuth()

    await waitFor(() => {
      expect(screen.getByTestId("status")).toHaveTextContent("unauthenticated")
    })

    const harness = harnessRef as {
      login: (e: string, p: string) => Promise<void>
    }

    await act(async () => {
      await harness.login("student@school.edu", "secret")
    })

    expect(screen.getByTestId("status")).toHaveTextContent("restricted")
    expect(screen.getByTestId("must-change")).toHaveTextContent("true")
    expect(tokenStorage.getAccessToken()).toBe(tokenPair.access)
  })
})

/* =====================================================================
   6. logout
   ===================================================================== */
describe("logout", () => {
  it("clears local auth state even if the server request fails", async () => {
    tokenStorage.setTokens(tokenPair.access, tokenPair.refresh)
    mockedRestore.mockReturnValue(tokenPair)
    mockedMe.mockResolvedValue(user)

    renderAuth()

    await waitFor(() => {
      expect(screen.getByTestId("status")).toHaveTextContent("authenticated")
    })

    mockedLogout.mockRejectedValue(new Error("server unavailable"))

    const harness = harnessRef as {
      logout: () => Promise<void>
    }

    await act(async () => {
      await harness.logout()
    })

    expect(screen.getByTestId("status")).toHaveTextContent("unauthenticated")
    expect(tokenStorage.getAccessToken()).toBeNull()
    expect(tokenStorage.getRefreshToken()).toBeNull()
  })
})

/* =====================================================================
   7. auth state transitions (session expiration)
   ===================================================================== */
describe("session expiration", () => {
  it("returns to unauthenticated when a session-expired event fires", async () => {
    tokenStorage.setTokens(tokenPair.access, tokenPair.refresh)
    mockedRestore.mockReturnValue(tokenPair)
    mockedMe.mockResolvedValue(user)

    renderAuth()

    await waitFor(() => {
      expect(screen.getByTestId("status")).toHaveTextContent("authenticated")
    })

    await act(async () => {
      apiState.emitSessionExpired()
    })

    expect(screen.getByTestId("status")).toHaveTextContent("unauthenticated")
    expect(screen.getByTestId("user-email")).toHaveTextContent("")
  })

  /*
   * PH11.11: expiry has to be *explainable*.
   *
   * Both transitions clear the tokens and set `unauthenticated`, and both send
   * the user to `/login`, so without a flag the sign-in page could not say why
   * they were back there. `sessionExpired` is that flag, and `LoginPage` renders
   * it as a polite status — a user mid-task needs to be told, but nothing failed
   * because of a mistake they made, so it must not interrupt.
   *
   * The second test is the one that stops the explanation from becoming a lie: it
   * must not survive a successful sign-in, or a later unrelated failure would
   * resurrect it.
   */
  it("marks the session as expired so the sign-in page can explain it", async () => {
    tokenStorage.setTokens(tokenPair.access, tokenPair.refresh)
    mockedRestore.mockReturnValue(tokenPair)
    mockedMe.mockResolvedValue(user)

    renderAuth()

    await waitFor(() => {
      expect(screen.getByTestId("status")).toHaveTextContent("authenticated")
    })
    expect(screen.getByTestId("session-expired")).toHaveTextContent("false")

    await act(async () => {
      apiState.emitSessionExpired()
    })

    expect(screen.getByTestId("session-expired")).toHaveTextContent("true")
  })

  it("clears the expired flag once the user signs in again", async () => {
    tokenStorage.setTokens(tokenPair.access, tokenPair.refresh)
    mockedRestore.mockReturnValue(tokenPair)
    mockedMe.mockResolvedValue(user)

    renderAuth()

    await waitFor(() => {
      expect(screen.getByTestId("status")).toHaveTextContent("authenticated")
    })
    await act(async () => {
      apiState.emitSessionExpired()
    })
    expect(screen.getByTestId("session-expired")).toHaveTextContent("true")

    mockedLogin.mockResolvedValue({
      access: "new-access",
      refresh: "new-refresh",
      must_change_password: false,
      remember_me: false,
    })

    await act(async () => {
      await harnessRef?.login("student@school.edu", "pw")
    })

    expect(screen.getByTestId("session-expired")).toHaveTextContent("false")
    expect(screen.getByTestId("status")).toHaveTextContent("authenticated")
  })

  it("clears restricted state and becomes authenticated after a successful password change", async () => {
    tokenStorage.setTokens(tokenPair.access, tokenPair.refresh)
    mockedRestore.mockReturnValue(tokenPair)
    mockedMe.mockRejectedValue(
      makeNormalizedError({
        code: "AUTHENTICATION_REQUIRED",
        message: "Password change required.",
        isPasswordChangeRequired: true,
      })
    )

    renderAuth()

    await waitFor(() => {
      expect(screen.getByTestId("status")).toHaveTextContent("restricted")
    })

    mockedChangePassword.mockResolvedValue()
    mockedMe.mockResolvedValue(user)

    const harness = harnessRef as {
      changePassword: (c: string, n: string) => Promise<void>
    }

    await act(async () => {
      await harness.changePassword("old-pw", "new-pw-ok")
    })

    expect(mockedChangePassword).toHaveBeenCalledWith({
      current_password: "old-pw",
      new_password: "new-pw-ok",
    })
    await waitFor(() => {
      expect(screen.getByTestId("status")).toHaveTextContent("authenticated")
    })
    expect(screen.getByTestId("must-change")).toHaveTextContent("false")
    expect(screen.getByTestId("user-email")).toHaveTextContent(user.email)
  })

  it("clears tokens and returns to unauthenticated when /me fails after password change", async () => {
    tokenStorage.setTokens(tokenPair.access, tokenPair.refresh)
    mockedRestore.mockReturnValue(tokenPair)
    mockedMe.mockRejectedValue(
      makeNormalizedError({
        code: "AUTHENTICATION_REQUIRED",
        message: "Password change required.",
        isPasswordChangeRequired: true,
      })
    )

    renderAuth()

    await waitFor(() => {
      expect(screen.getByTestId("status")).toHaveTextContent("restricted")
    })

    mockedChangePassword.mockResolvedValue()
    mockedMe.mockRejectedValue(
      makeNormalizedError({
        code: "AUTHENTICATION_REQUIRED",
        message: "Token has expired.",
      })
    )

    const harness = harnessRef as {
      changePassword: (c: string, n: string) => Promise<void>
    }

    await act(async () => {
      await harness.changePassword("old-pw", "new-pw-ok")
    })

    expect(screen.getByTestId("status")).toHaveTextContent("unauthenticated")
    expect(tokenStorage.getAccessToken()).toBeNull()
    expect(tokenStorage.getRefreshToken()).toBeNull()
  })

  it("stays restricted when /me still reports password-change-required after password change", async () => {
    tokenStorage.setTokens(tokenPair.access, tokenPair.refresh)
    mockedRestore.mockReturnValue(tokenPair)
    mockedMe.mockRejectedValue(
      makeNormalizedError({
        code: "AUTHENTICATION_REQUIRED",
        message: "Password change required.",
        isPasswordChangeRequired: true,
      })
    )

    renderAuth()

    await waitFor(() => {
      expect(screen.getByTestId("status")).toHaveTextContent("restricted")
    })

    mockedChangePassword.mockResolvedValue()

    const harness = harnessRef as {
      changePassword: (c: string, n: string) => Promise<void>
    }

    await act(async () => {
      await harness.changePassword("old-pw", "new-pw-ok")
    })

    expect(screen.getByTestId("status")).toHaveTextContent("restricted")
    expect(screen.getByTestId("must-change")).toHaveTextContent("true")
    expect(tokenStorage.getAccessToken()).toBe(tokenPair.access)
  })
})

/* =====================================================================
   8. two accounts in one browser (PH11 QA cycle 2, TC-GUI-05)
   ===================================================================== */

/**
 * `tokenStorage` holds one bearer pair per origin under a fixed key pair, so a
 * sign-in on any tab of a browser replaces the session on all of them. That is
 * what the QA run hit: a counselor's tab kept rendering the counselor's UI and
 * cached rows while every request it issued carried the *student's* token, and
 * the create-assessment call came back "You do not have permission to perform
 * this action." — correctly, because it really was the student's request.
 *
 * The backend is not at fault and cannot be: the frozen contract has no
 * per-tab session. The tab has to notice the swap itself, via the `storage`
 * event, and give up its own view of the session.
 */
describe("two accounts in one browser", () => {
  /**
   * Stands in for the SimpleJWT pair the login endpoint really returns, with a
   * `user_id` claim so the provider can tell the accounts apart. The opaque
   * `tokenPair` above cannot serve: it names no subject, and a reader that
   * quietly accepted it would make this whole section untestable.
   */
  function tokenFor(accountId: string): string {
    const encode = (value: object) =>
      btoa(JSON.stringify(value))
        .replace(/\+/g, "-")
        .replace(/\//g, "_")
        .replace(/=+$/, "")

    return `${encode({ alg: "HS256", typ: "JWT" })}.${encode({
      user_id: accountId,
      token_type: "access",
    })}.signature`
  }

  /**
   * What the *other* tab just did: overwrite the shared pair.
   *
   * Awaited on purpose. The provider records the signed-in account in an
   * effect, so a synchronous dispatch can arrive before that effect has run
   * and the listener then has no identity to compare against — the takeover
   * is ignored and the assertion fails intermittently under load. `await
   * act(...)` flushes the queued effects before the event is delivered.
   */
  async function replaceSessionInAnotherTab(accountId: string) {
    await act(async () => {
      window.dispatchEvent(
        new StorageEvent("storage", {
          key: "aegis.access_token",
          newValue: tokenFor(accountId),
        })
      )
    })
  }

  it("signs this tab out when another account signs in on the browser", async () => {
    const counselor = { ...user, id: "u-counselor", role: "guidance" as const }
    tokenStorage.setTokens(tokenFor(counselor.id), "refresh-counselor")
    mockedRestore.mockReturnValue(tokenPair)
    mockedMe.mockResolvedValue(counselor)

    renderAuth()

    await waitFor(() => {
      expect(screen.getByTestId("status")).toHaveTextContent("authenticated")
    })
    expect(screen.getByTestId("user-email")).toHaveTextContent(counselor.email)

    // A student signs in on another tab of the same browser.
    await replaceSessionInAnotherTab("u-student")

    // The tab stops being the counselor rather than continuing to act as the
    // student, which is the state that produced the 403.
    expect(screen.getByTestId("status")).toHaveTextContent("unauthenticated")
    expect(screen.getByTestId("user-email")).toHaveTextContent("")
    expect(screen.getByTestId("session-expired")).toHaveTextContent("true")
    /*
      The shared pair is left alone on purpose: it belongs to the student, who
      just signed in on their own tab. Clearing it here would sign *them* out.
    */
    expect(tokenStorage.getAccessToken()).toBe(tokenFor(counselor.id))
  })

  it("tells the sign-in page the session was replaced, not merely expired", async () => {
    tokenStorage.setTokens(tokenFor(user.id), "refresh-counselor")
    mockedRestore.mockReturnValue(tokenPair)
    mockedMe.mockResolvedValue(user)

    renderAuth()
    await waitFor(() => {
      expect(screen.getByTestId("status")).toHaveTextContent("authenticated")
    })

    await replaceSessionInAnotherTab("u-student")

    // "other-account", not "expiry": the credentials did not age out, somebody
    // else used the slot, and the affected user must be able to tell.
    expect(screen.getByTestId("session-ended-by")).toHaveTextContent(
      "other-account"
    )
  })

  it("keeps the session when the token is only rotated", async () => {
    /*
     * The other half of the defect: a silent refresh rewrites the pair in
     * *this* tab, which fires `storage` in every *other* tab. Treating that as
     * a takeover would sign a user out of their own session every time it
     * renewed, which would be a far worse regression than the bug being fixed.
     */
    tokenStorage.setTokens(tokenFor(user.id), "refresh-1")
    mockedRestore.mockReturnValue(tokenPair)
    mockedMe.mockResolvedValue(user)

    renderAuth()
    await waitFor(() => {
      expect(screen.getByTestId("status")).toHaveTextContent("authenticated")
    })

    await replaceSessionInAnotherTab(user.id)

    expect(screen.getByTestId("status")).toHaveTextContent("authenticated")
    expect(screen.getByTestId("session-expired")).toHaveTextContent("false")
  })

  it("ends the session when another tab signs out and clears the pair", async () => {
    tokenStorage.setTokens(tokenFor(user.id), "refresh-1")
    mockedRestore.mockReturnValue(tokenPair)
    mockedMe.mockResolvedValue(user)

    renderAuth()
    await waitFor(() => {
      expect(screen.getByTestId("status")).toHaveTextContent("authenticated")
    })

    await act(async () => {
      window.dispatchEvent(
        new StorageEvent("storage", {
          key: "aegis.access_token",
          newValue: null,
        })
      )
    })

    expect(screen.getByTestId("status")).toHaveTextContent("unauthenticated")
    expect(screen.getByTestId("session-ended-by")).toHaveTextContent("expiry")
  })

  it("does nothing when the other tab writes an unrelated key", async () => {
    tokenStorage.setTokens(tokenFor(user.id), "refresh-1")
    mockedRestore.mockReturnValue(tokenPair)
    mockedMe.mockResolvedValue(user)

    renderAuth()
    await waitFor(() => {
      expect(screen.getByTestId("status")).toHaveTextContent("authenticated")
    })

    await act(async () => {
      window.dispatchEvent(
        new StorageEvent("storage", {
          key: "aegis.show_archived",
          newValue: "1",
        })
      )
    })

    expect(screen.getByTestId("status")).toHaveTextContent("authenticated")
  })

  it("does not sign this tab out on a token it cannot read", async () => {
    tokenStorage.setTokens(tokenFor(user.id), "refresh-1")
    mockedRestore.mockReturnValue(tokenPair)
    mockedMe.mockResolvedValue(user)

    renderAuth()
    await waitFor(() => {
      expect(screen.getByTestId("status")).toHaveTextContent("authenticated")
    })

    // An unreadable subject is "unknown", and acting on a guess would sign a
    // user out of a session that is still theirs.
    await replaceSessionInAnotherTab("")

    expect(screen.getByTestId("status")).toHaveTextContent("authenticated")
  })

  it("does not sign out a tab that was never signed in", async () => {
    mockedRestore.mockReturnValue(null)

    renderAuth()
    await waitFor(() => {
      expect(screen.getByTestId("status")).toHaveTextContent("unauthenticated")
    })

    await replaceSessionInAnotherTab("u-somebody-else")

    expect(screen.getByTestId("status")).toHaveTextContent("unauthenticated")
    expect(screen.getByTestId("session-expired")).toHaveTextContent("false")
  })
})

/* =====================================================================
   9. sign-in must not inherit the previous account's cache
   ===================================================================== */

describe("signing in as a second account", () => {
  it("starts from an empty query cache", async () => {
    /*
     * Every query key is role-scoped but not user-scoped, so the keys collide
     * between accounts. `logout` and the session-expiry path already cleared
     * the cache; `login` did not, so the second account was served the first
     * account's dashboards (and their cached /accounts/me/ profile) for up to
     * `staleTime`. The cached data is cross-account, not merely stale, which
     * is the part that makes it a privacy defect and not a freshness one.
     */
    const spy = vi.spyOn(queryClient, "clear")
    spy.mockClear()

    mockedRestore.mockReturnValue(null)
    mockedLogin.mockResolvedValue({
      access: "access",
      refresh: "refresh",
      must_change_password: false,
      remember_me: false,
    })
    mockedMe.mockResolvedValue(user)

    renderAuth()
    await waitFor(() => {
      expect(screen.getByTestId("status")).toHaveTextContent("unauthenticated")
    })
    expect(spy).not.toHaveBeenCalled()

    await act(async () => {
      await harnessRef?.login("student@school.edu", "pw")
    })

    expect(spy).toHaveBeenCalled()
    await waitFor(() => {
      expect(screen.getByTestId("status")).toHaveTextContent("authenticated")
    })
  })

  it("keeps the cache when the sign-in fails", async () => {
    /*
     * The flip side of the guard: a rejected sign-in must not wipe the cache
     * of an account that is still validly signed in on this tab.
     */
    const spy = vi.spyOn(queryClient, "clear")
    spy.mockClear()

    mockedRestore.mockReturnValue(null)
    mockedLogin.mockRejectedValue(makeNormalizedError({ message: "No." }))

    renderAuth()
    await waitFor(() => {
      expect(screen.getByTestId("status")).toHaveTextContent("unauthenticated")
    })

    await act(async () => {
      await harnessRef?.login("student@school.edu", "wrong").catch(() => {})
    })

    expect(spy).not.toHaveBeenCalled()
  })
})
