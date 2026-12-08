import axios, { AxiosError, type InternalAxiosRequestConfig } from "axios"

import { tokenStorage } from "@/lib/auth-storage"
import { rewriteProxiedApiUrl } from "@/lib/api-proxy"
import { hydrateBlobError, normalizeApiError } from "@/lib/error"

/**
 * Centralized HTTP layer for the frozen AEGIS API contract.
 *
 * - baseURL: VITE_API_BASE_URL (defaults to the local Django API).
 * - Authorization: Bearer header added automatically.
 * - 401 handling: single-flight silent refresh (token ROTATION is enabled
 *   on the backend, so the response contains a new refresh token too),
 *   then the original request is retried once.
 * - PH8.7 onboarding 401s ("Password change required.") are NOT retried.
 *
 * Must not be modified to fit the backend — the API contract is frozen.
 * (docs/BACKEND_SPECIFICATION.md, PH10)
 */

declare module "axios" {
  export interface InternalAxiosRequestConfig {
    /** Internal retry marker for the silent-refresh flow. */
    _retry?: boolean
    /** Internal retry marker for a cold-start gateway/network failure. */
    _coldStartRetry?: number
  }
}

const isServer = () => typeof window === "undefined"

function resolveBaseUrl(): string {
  if (!isServer() && import.meta.env.VITE_API_BASE_URL) {
    return import.meta.env.VITE_API_BASE_URL
  }
  return "http://localhost:8000/api/v1"
}

export const API_BASE_URL = resolveBaseUrl()

const PUBLIC_AUTH_PATHS = ["/auth/login/", "/auth/token/refresh/"]

const isPublicPath = (url?: string) =>
  typeof url === "string" && PUBLIC_AUTH_PATHS.some((p) => url.includes(p))

function authHeader(): Record<string, string> {
  const token = tokenStorage.getAccessToken()
  return token ? { Authorization: `Bearer ${token}` } : {}
}

export const apiClient = axios.create({
  baseURL: API_BASE_URL,
  // A free Render instance sleeps after fifteen minutes idle and takes about
  // a minute to wake. The first request after that window is often a write -
  // a chat message or a draft generation - and the cold-start retry below
  // deliberately does not replay writes. 30s cut those requests off mid-wake
  // and the reader saw "Unable to reach the server." 90s covers the wake plus
  // the request itself and stays under the edge's 100s proxy limit.
  timeout: 90_000,
  headers: { "Content-Type": "application/json" },
})

/** Two retries cover a free-tier cold start without hiding a real outage. */
const COLD_START_RETRIES = 2

function isColdStartFailure(error: AxiosError): boolean {
  if (error.code === "ERR_CANCELED") return false
  if (!error.response) return true
  return [502, 503, 504].includes(error.response.status)
}

function wait(ms: number): Promise<void> {
  return new Promise((resolve) => setTimeout(resolve, ms))
}

apiClient.interceptors.request.use((config) => {
  config.url = rewriteProxiedApiUrl(
    config.url,
    API_BASE_URL,
    import.meta.env.VITE_API_UPSTREAM_URL
  )
  if (!isPublicPath(config.url)) {
    Object.assign(config.headers, authHeader())
  }
  return config
})

/**
 * A plain instance for the refresh request itself — it must never go
 * through the interceptors (no token to refresh with yet, and no
 * recursion into the 401 handler).
 */
const refreshClient = axios.create({
  baseURL: API_BASE_URL,
  timeout: 15_000,
  headers: { "Content-Type": "application/json" },
})

let refreshPromise: Promise<boolean> | null = null

/** Single-flight silent refresh. Rotates access AND refresh tokens. */
async function ensureFreshAccessToken(): Promise<boolean> {
  if (!refreshPromise) {
    refreshPromise = doSilentRefresh().finally(() => {
      refreshPromise = null
    })
  }
  return refreshPromise
}

async function doSilentRefresh(): Promise<boolean> {
  const refresh = tokenStorage.getRefreshToken()
  if (!refresh) return false
  try {
    const { data } = await refreshClient.post("/auth/token/refresh/", {
      refresh,
    })
    const access: unknown = data?.access
    const nextRefresh: unknown = data?.refresh
    if (typeof access !== "string" || typeof nextRefresh !== "string") {
      tokenStorage.clear()
      runSessionExpiredHandlers()
      return false
    }
    tokenStorage.setTokens(access, nextRefresh)
    return true
  } catch {
    tokenStorage.clear()
    runSessionExpiredHandlers()
    return false
  }
}

type SessionExpiredHandler = () => void
const sessionExpiredHandlers = new Set<SessionExpiredHandler>()

/** Registers a handler invoked when a silent refresh ultimately fails. */
export function onSessionExpired(handler: SessionExpiredHandler): () => void {
  sessionExpiredHandlers.add(handler)
  return () => sessionExpiredHandlers.delete(handler)
}

function runSessionExpiredHandlers(): void {
  for (const handler of sessionExpiredHandlers) handler()
}

apiClient.interceptors.response.use(
  (response) => response,
  async (error: AxiosError) => {
    // File downloads request `responseType: "blob"`, so a failed export
    // arrives as bytes: read the JSON envelope back out before normalizing,
    // otherwise EXPORT_EMPTY's "No data is available…" collapses into
    // "Request failed with status 400."
    await hydrateBlobError(error)

    const original = error.config as
      (InternalAxiosRequestConfig & { _retry?: boolean }) | undefined
    if (!original) return Promise.reject(normalizeApiError(error))

    // A sleeping Render instance answers with a gateway error, or with
    // nothing at all, before the app ever sees the request. Retrying a read
    // (and the login POST, which changes nothing but an audit row) turns the
    // first visit after a quiet night into a slow success instead of the
    // "Unable to reach the server" dead end the QA log recorded.
    const method = original.method?.toLowerCase()
    const mayRetry =
      method === "get" ||
      method === "head" ||
      (method === "post" && isPublicPath(original.url))
    if (
      mayRetry &&
      isColdStartFailure(error) &&
      (original._coldStartRetry ?? 0) < COLD_START_RETRIES
    ) {
      original._coldStartRetry = (original._coldStartRetry ?? 0) + 1
      await wait(original._coldStartRetry === 1 ? 1_500 : 4_000)
      return apiClient(original)
    }

    const status = error.response?.status
    const normalized = normalizeApiError(error)

    const shouldAttemptRefresh =
      status === 401 &&
      !original._retry &&
      !isPublicPath(original.url) &&
      !normalized.isPasswordChangeRequired

    if (shouldAttemptRefresh) {
      original._retry = true
      const ok = await ensureFreshAccessToken()
      if (ok) {
        const token = tokenStorage.getAccessToken()
        original.headers.set("Authorization", `Bearer ${token}`)
        return apiClient(original)
      }
    }

    return Promise.reject(normalized)
  }
)

/**
 * Request cancellation: pass an `AbortSignal` via the request config
 * (`signal`) or use `axios.CancelToken`. The interceptor chain is
 * signal-agnostic, so cancelling rejects with a normalizer-recognized
 * `ERR_CANCELED` error (code "REQUEST_CANCELLED").
 */
