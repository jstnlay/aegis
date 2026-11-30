import { fireEvent, render, screen, waitFor, within } from "@testing-library/react"
import { QueryClient, QueryClientProvider } from "@tanstack/react-query"
import { beforeEach, describe, expect, it, vi } from "vitest"

import { AdminUsersPage } from "./AdminUsersPage"

/**
 * The parent-nomination queue's close action.
 *
 * Closing a request is destructive — the school may have meant to approve it,
 * and the parent is never told — so it is confirmed first. What the action is
 * called depends on where the nomination stands: a pending one is *rejected*,
 * an already-issued one is *revoked* (its link stops working). A single stray
 * click used to send either straight through, and the button stayed labelled
 * "Reject" on a nomination whose invitation had already gone out.
 */

const { state, reject } = vi.hoisted(() => ({
  state: { rows: [] as Record<string, unknown>[] },
  reject: vi.fn(),
}))

vi.mock("@/lib/api", () => ({
  apiClient: { get: vi.fn(), post: vi.fn(), patch: vi.fn(), delete: vi.fn() },
}))

vi.mock("@/lib/pagination", () => ({
  fetchAllPages: vi.fn(async () => ({ results: [] })),
}))

vi.mock("@/features/auth/AuthContext", () => ({
  useAuth: () => ({ user: { id: "admin-1", role: "admin" } }),
}))

vi.mock("@/features/admin/api", async (importOriginal) => {
  const actual = await importOriginal<typeof import("@/features/admin/api")>()
  return {
    ...actual,
    useAdminUsers: () => ({ data: [], isLoading: false, isError: false }),
    useAdminParentInvitations: () => ({
      data: state.rows,
      isLoading: false,
      isError: false,
    }),
    useApproveParentInvitation: () => ({ mutate: vi.fn(), isPending: false }),
    useRejectParentInvitation: () => ({
      mutate: reject,
      isPending: false,
      isError: false,
      error: null,
      reset: vi.fn(),
    }),
  }
})

function nomination(overrides: Record<string, unknown>) {
  return {
    id: "inv-1",
    full_name: "Maria Santos",
    email: "maria@example.com",
    relationship: "Mother",
    status: "pending",
    student_name: "Juan Santos",
    student_code: "LRN-1",
    nominated_by_name: "Juan Santos",
    created_at: "2026-11-01T08:00:00Z",
    reviewed_at: null,
    review_note: "",
    ...overrides,
  }
}

function renderPage() {
  const client = new QueryClient({
    defaultOptions: { queries: { retry: false }, mutations: { retry: false } },
  })
  return render(
    <QueryClientProvider client={client}>
      <AdminUsersPage />
    </QueryClientProvider>
  )
}

describe("parent nominations", () => {
  beforeEach(() => {
    vi.clearAllMocks()
    state.rows = []
  })

  it("rejects only after the confirmation, never on the first click", async () => {
    state.rows = [nomination({})]
    renderPage()

    fireEvent.click(await screen.findByRole("button", { name: "Reject" }))

    // The dialog is up and nothing has been sent yet.
    const dialog = await screen.findByRole("dialog")
    expect(
      within(dialog).getByText("Reject this nomination?")
    ).toBeInTheDocument()
    expect(reject).not.toHaveBeenCalled()

    fireEvent.click(within(dialog).getByRole("button", { name: "Reject" }))

    await waitFor(() =>
      expect(reject).toHaveBeenCalledWith(
        { id: "inv-1" },
        expect.objectContaining({ onSuccess: expect.any(Function) })
      )
    )
  })

  it("revokes, not rejects, an invitation that was already issued", async () => {
    state.rows = [nomination({ status: "approved" })]
    renderPage()

    expect(await screen.findByText("Maria Santos")).toBeInTheDocument()
    // The link is already out, so the action is a revoke — never a reject.
    expect(
      screen.queryByRole("button", { name: "Reject" })
    ).not.toBeInTheDocument()

    fireEvent.click(screen.getByRole("button", { name: "Revoke" }))

    const dialog = await screen.findByRole("dialog")
    expect(
      within(dialog).getByText("Revoke this invitation?")
    ).toBeInTheDocument()

    fireEvent.click(within(dialog).getByRole("button", { name: "Revoke" }))

    await waitFor(() =>
      expect(reject).toHaveBeenCalledWith(
        { id: "inv-1" },
        expect.objectContaining({ onSuccess: expect.any(Function) })
      )
    )
  })

  it("offers no action once the invitation is closed", async () => {
    state.rows = [nomination({ status: "revoked" })]
    renderPage()

    expect(await screen.findByText("Maria Santos")).toBeInTheDocument()
    expect(
      screen.queryByRole("button", { name: "Reject" })
    ).not.toBeInTheDocument()
    expect(
      screen.queryByRole("button", { name: "Revoke" })
    ).not.toBeInTheDocument()
  })
})
