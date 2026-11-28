import { fireEvent, render, screen, act } from "@testing-library/react"
import { afterEach, beforeEach, expect, it, vi } from "vitest"
import { NotificationPreviews } from "./NotificationPreviews"

const state = vi.hoisted(() => ({
  userId: "user-1",
  items: [] as Array<{
    id: string
    title: string
    message: string
    is_read: boolean
    created_at: string
    notification_type?: string
  }>,
  markRead: vi.fn(),
  notifications: vi.fn(),
}))
vi.mock("@/features/auth/AuthContext", () => ({
  useAuth: () => ({ user: { id: state.userId } }),
}))
vi.mock("./api", () => ({
  useNotifications: (...args: unknown[]) => {
    state.notifications(...args)
    return { data: state.items }
  },
  useMarkNotificationRead: () => ({ mutate: state.markRead }),
  NOTIFICATION_TYPE_LABELS: {},
  sortNotifications: (items: typeof state.items) =>
    [...items].sort((a, b) => b.created_at.localeCompare(a.created_at)),
}))
vi.mock("./NotificationDetails", () => ({
  NotificationDetails: ({
    notification,
  }: {
    notification: { title: string } | null
  }) => (notification ? <div role="dialog">{notification.title}</div> : null),
}))

beforeEach(() => {
  vi.clearAllMocks()
  sessionStorage.clear()
  state.userId = "user-1"
  state.items = Array.from({ length: 5 }, (_, index) => ({
    id: `n-${index}`,
    title: `Update ${index}`,
    message: `Details ${index}`,
    is_read: false,
    created_at: `2026-11-10T10:0${index}:00Z`,
  }))
})

afterEach(() => {
  vi.useRealTimers()
})

it("shows at most three compact toasts, newest first", () => {
  render(<NotificationPreviews />)
  expect(screen.getAllByRole("article")).toHaveLength(3)
  expect(screen.getByText("Update 4")).toBeInTheDocument()
  expect(screen.queryByText("Update 1")).not.toBeInTheDocument()
  expect(state.notifications).toHaveBeenCalledWith()
})

it("dismisses one toast without marking it read", () => {
  render(<NotificationPreviews />)
  fireEvent.click(
    screen.getByRole("button", { name: "Dismiss notification: Update 4" })
  )
  expect(screen.queryByText("Update 4")).not.toBeInTheDocument()
  expect(screen.getByText("Update 3")).toBeInTheDocument()
  expect(state.markRead).not.toHaveBeenCalled()
})

it("opens full details and marks read only when Open is clicked", () => {
  render(<NotificationPreviews />)
  fireEvent.click(
    screen.getByRole("button", { name: "View notification: Update 4" })
  )
  expect(screen.getByRole("dialog")).toHaveTextContent("Update 4")
  expect(state.markRead).toHaveBeenCalledWith("n-4", expect.any(Object))
})

it("auto-dismisses a toast after its lifetime", () => {
  vi.useFakeTimers()
  render(<NotificationPreviews />)
  expect(screen.getByText("Update 4")).toBeInTheDocument()
  act(() => {
    vi.advanceTimersByTime(8_000)
  })
  expect(screen.queryByText("Update 4")).not.toBeInTheDocument()
})

it("remembers dismissals for this session without affecting another user", () => {
  const { unmount } = render(<NotificationPreviews />)
  fireEvent.click(
    screen.getByRole("button", { name: "Dismiss notification: Update 4" })
  )
  unmount()
  const next = render(<NotificationPreviews />)
  expect(screen.queryByText("Update 4")).not.toBeInTheDocument()
  state.userId = "user-2"
  next.rerender(<NotificationPreviews />)
  expect(screen.getByText("Update 4")).toBeInTheDocument()
})

it("excludes already read notifications", () => {
  state.items = state.items.map((item) => ({ ...item, is_read: true }))
  const { rerender } = render(<NotificationPreviews />)
  expect(screen.queryByRole("article")).not.toBeInTheDocument()
  state.items = [
    ...state.items,
    { ...state.items[0]!, id: "new", title: "New arrival", is_read: false },
  ]
  rerender(<NotificationPreviews />)
  expect(screen.getByText("New arrival")).toBeInTheDocument()
})
