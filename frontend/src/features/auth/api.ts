import { apiClient } from "@/lib/api"
import { tokenStorage } from "@/lib/auth-storage"
import { normalizeApiError } from "@/lib/error"
import type {
  AuthTokens,
  LoginResponse,
  LogoutPayload,
  PasswordChangePayload,
  User,
} from "@/types/auth"

/**
 * Thin, typed wrappers around the frozen auth endpoints.
 * Only the confirmed contract is used — nothing is invented.
 */

/** POST /api/v1/auth/login/ -> { access, refresh, must_change_password } */
export async function loginRequest(
  email: string,
  password: string,
  rememberMe = false
): Promise<LoginResponse> {
  try {
    const { data } = await apiClient.post<LoginResponse>(
      "/auth/login/",
      {
        email,
        password,
        // Session length only: ticked keeps the session for a day, unticked
        // leaves it idle-bounded at 15 minutes. It grants no permission.
        remember_me: rememberMe,
      },
      // A cold instance needs most of a minute to answer; the default request
      // timeout would abort before the server had a chance to wake.
      { timeout: 60_000 }
    )
    return data
  } catch (error) {
    throw normalizeApiError(error)
  }
}

/** POST /api/v1/auth/logout/ — revokes the given refresh token. */
export async function logoutRequest(refreshToken: string): Promise<void> {
  try {
    const payload: LogoutPayload = { refresh: refreshToken }
    await apiClient.post("/auth/logout/", payload)
  } catch {
    // Logout is best-effort: token state is cleared client-side regardless.
  }
}

/** POST /api/v1/auth/token/refresh/ — rotates the pair (PH10). */
export async function refreshRequest(
  refreshToken: string
): Promise<AuthTokens> {
  try {
    const { data } = await apiClient.post<AuthTokens>("/auth/token/refresh/", {
      refresh: refreshToken,
    })
    return data
  } catch (error) {
    throw normalizeApiError(error)
  }
}

/** GET /api/v1/accounts/me/ */
export async function fetchCurrentUser(): Promise<User> {
  try {
    const { data } = await apiClient.get<User>("/accounts/me/")
    return data
  } catch (error) {
    throw normalizeApiError(error)
  }
}

/** POST /api/v1/accounts/password/change/ */
export async function changePasswordRequest(
  payload: PasswordChangePayload
): Promise<void> {
  try {
    await apiClient.post("/accounts/password/change/", payload)
  } catch (error) {
    throw normalizeApiError(error)
  }
}

/** Restores persisted tokens into storage (used by the provider bootstrap). */
export function restorePersistedTokens(): AuthTokens | null {
  const access = tokenStorage.getAccessToken()
  const refresh = tokenStorage.getRefreshToken()
  if (!access || !refresh) return null
  return { access, refresh }
}

/**
 * POST /api/v1/accounts/password/forgot/ - asks for a reset link.
 *
 * The answer is the same whether or not the address belongs to an account,
 * so this call cannot be used to find out who has one.
 */
export async function forgotPasswordRequest(email: string): Promise<void> {
  try {
    await apiClient.post("/accounts/password/forgot/", { email })
  } catch (error) {
    throw normalizeApiError(error)
  }
}

/** POST /api/v1/accounts/password/reset/ - redeems a reset link. */
export async function resetPasswordRequest(payload: {
  token: string
  new_password: string
  confirm_password: string
}): Promise<void> {
  try {
    await apiClient.post("/accounts/password/reset/", payload)
  } catch (error) {
    throw normalizeApiError(error)
  }
}

/**
 * POST /api/v1/accounts/parent-invitations/ - nominate a parent.
 *
 * A nomination is a request. An administrator approves it and issues the
 * invitation; only then does the parent get a link.
 */
export async function submitParentInvitationRequest(payload: {
  full_name: string
  email: string
  relationship: string
}): Promise<void> {
  try {
    await apiClient.post("/accounts/parent-invitations/", payload)
  } catch (error) {
    throw normalizeApiError(error)
  }
}

/**
 * POST /api/v1/accounts/parent-invitations/accept/ - redeem an invitation.
 *
 * Accepting creates the parent account and the link to the child.
 */
export async function acceptParentInvitationRequest(payload: {
  token: string
  password: string
  confirm_password: string
}): Promise<void> {
  try {
    await apiClient.post("/accounts/parent-invitations/accept/", payload)
  } catch (error) {
    throw normalizeApiError(error)
  }
}

/**
 * POST /api/v1/auth/request-activation-otp/ - ask for a six-digit code.
 *
 * The access code is the credential: the server answers the same way whether
 * or not the address can be activated, so this cannot be used to discover
 * which addresses already have accounts.
 */
export async function requestActivationOtpRequest(payload: {
  email: string
  full_name?: string
  access_code: string
  institutional_id?: string
}): Promise<void> {
  try {
    await apiClient.post("/auth/request-activation-otp/", payload, {
      timeout: 60_000,
    })
  } catch (error) {
    throw normalizeApiError(error)
  }
}

/** POST /api/v1/auth/verify-activation-otp/ - redeem the code and set a password. */
export async function verifyActivationOtpRequest(payload: {
  email: string
  otp: string
  password: string
  confirm_password: string
  full_name?: string
  institutional_id?: string
  student_id?: string
  employee_id?: string
  relationship?: string
}): Promise<{ detail: string; email: string; role: string }> {
  try {
    const { data } = await apiClient.post<{
      detail: string
      email: string
      role: string
    }>("/auth/verify-activation-otp/", payload)
    return data
  } catch (error) {
    throw normalizeApiError(error)
  }
}
