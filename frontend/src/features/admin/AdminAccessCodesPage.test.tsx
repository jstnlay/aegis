import { fireEvent, render, screen, waitFor } from "@testing-library/react"
import { QueryClient, QueryClientProvider } from "@tanstack/react-query"
import { beforeEach, describe, expect, it, vi } from "vitest"

import { AdminAccessCodesPage } from "./AdminAccessCodesPage"

/**
 * Issuing a student code used to mean typing an LRN from memory. The code
 * carries that number, so a typo it hands out a code that can never reach the
 * learner it names. The roster the school already imported is the source of
 * truth, so a student code now names a learner from it (staff still type their
 * own employee id, which is not in the roster).
 */

const { ROSTER, FACULTY } = vi.hoisted(() => ({
  ROSTER: [
    {
      id: "en-1",
      student: "sp-1",
      student_name: "Gabriel Andaya",
      student_id: "136884180155",
      section: "sec-1",
      section_name: "Timothy",
      academic_year: "ay-1",
      academic_year_name: "2026-2027",
      date_enrolled: "2026-06-08",
      is_active: true,
    },
    {
      id: "en-2",
      student: "sp-2",
      student_name: "Maria Bautista",
      student_id: "136884180156",
      section: "sec-1",
      section_name: "Timothy",
      academic_year: "ay-1",
      academic_year_name: "2026-2027",
      date_enrolled: "2026-06-08",
      is_active: true,
    },
  ],
  FACULTY: [
    { id: "fp-1", name: "Gerald Gutierrez", employee_id: "CLT-F001" },
    { id: "fp-2", name: "Cirila Cuevas", employee_id: "CLT-F002" },
  ],
}))

vi.mock("@/lib/api", () => ({
  apiClient: { get: vi.fn(), post: vi.fn(), patch: vi.fn(), delete: vi.fn() },
}))

vi.mock("@/lib/pagination", () => ({
  fetchAllPages: vi.fn(async () => ({ results: [] })),
}))

vi.mock("@/features/terms/api", () => ({
  useTerms: () => ({ data: [], isLoading: false, isError: false }),
}))

vi.mock("@/features/admin/api", async (importOriginal) => {
  const actual = await importOriginal<typeof import("@/features/admin/api")>()
  return {
    ...actual,
    useRoleAccessCodes: () => ({
      data: [],
      isLoading: false,
      isError: false,
    }),
    useEnrollments: () => ({
      list: { data: ROSTER, isLoading: false, isError: false },
    }),
    useFacultyProfiles: () => ({
      data: FACULTY,
      isLoading: false,
      isError: false,
    }),
    useCreateRoleAccessCode: () => ({
      mutate: vi.fn(),
      isPending: false,
      isError: false,
      error: null,
    }),
    useRevokeRoleAccessCode: () => ({
      mutate: vi.fn(),
      isPending: false,
      isError: false,
      error: null,
      reset: vi.fn(),
    }),
    useBulkEmailSetPasswordLinks: () => ({
      mutate: vi.fn(),
      isPending: false,
      isSuccess: false,
      isError: false,
      data: undefined,
      error: null,
    }),
    downloadBulkStudentCodes: vi.fn(),
  }
})

function renderPage() {
  const client = new QueryClient({
    defaultOptions: { queries: { retry: false } },
  })
  return render(
    <QueryClientProvider client={client}>
      <AdminAccessCodesPage />
    </QueryClientProvider>
  )
}

/** Open a Radix select, the same way the other page suites do. */
async function openSelect(trigger: HTMLElement) {
  await waitFor(() => expect(trigger).toBeEnabled())
  fireEvent.keyDown(trigger, { key: "ArrowDown" })
}

describe("AdminAccessCodesPage student picker", () => {
  beforeEach(() => {
    vi.clearAllMocks()
  })

  it("offers the imported learners, name, section and LRN", async () => {
    renderPage()

    fireEvent.click(screen.getByRole("button", { name: "New code" }))
    const picker = await screen.findByRole("combobox", { name: "Student" })
    await openSelect(picker)

    expect(
      await screen.findByRole("option", {
        name: /Gabriel Andaya — Timothy \(136884180155\)/,
      })
    ).toBeInTheDocument()
    expect(
      screen.getByRole("option", {
        name: /Maria Bautista — Timothy \(136884180156\)/,
      })
    ).toBeInTheDocument()
  })

  it("offers the faculty roster, name and employee ID", async () => {
    renderPage()

    fireEvent.click(screen.getByRole("button", { name: "New code" }))
    const role = await screen.findByRole("combobox", { name: "Role" })
    await openSelect(role)
    fireEvent.click(await screen.findByRole("option", { name: "Faculty" }))

    const picker = await screen.findByRole("combobox", {
      name: "Faculty member",
    })
    await openSelect(picker)

    expect(
      await screen.findByRole("option", { name: /Gerald Gutierrez \(CLT-F001\)/ })
    ).toBeInTheDocument()
    expect(
      screen.getByRole("option", { name: /Cirila Cuevas \(CLT-F002\)/ })
    ).toBeInTheDocument()
  })

  it("keeps a typed employee id where no roster exists", async () => {
    renderPage()

    fireEvent.click(screen.getByRole("button", { name: "New code" }))
    const role = await screen.findByRole("combobox", { name: "Role" })
    await openSelect(role)
    // Guidance has no list endpoint, so its employee id stays typed.
    fireEvent.click(
      await screen.findByRole("option", { name: "Guidance Counselor" })
    )

    const idField = await screen.findByRole("textbox", { name: "Employee ID" })
    expect(idField).toBeInTheDocument()
    expect(
      screen.queryByRole("combobox", { name: "Student" })
    ).not.toBeInTheDocument()
  })
})
