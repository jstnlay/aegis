import { fireEvent, render, screen, waitFor } from "@testing-library/react"
import { QueryClient, QueryClientProvider } from "@tanstack/react-query"
import type { ReactNode } from "react"
import { beforeEach, describe, expect, it, vi } from "vitest"

import { AdminDataPage } from "./AdminDataPage"
import { apiClient } from "@/lib/api"
import { fetchAllPages } from "@/lib/pagination"

/**
 * The import screen must name the dataset when the file cannot.
 *
 * Header-row detection reads a flat table, but a filled DepEd form (SF2, SF9)
 * and the school's Electronic Class Record are multi-sheet, so detection cannot
 * tell which dataset an upload is; without the type the server answers 400. The
 * selector is what makes the school's own Term 1-3 workbooks importable.
 */

vi.mock("@/lib/api", () => ({
  apiClient: { get: vi.fn(), post: vi.fn() },
}))

vi.mock("@/lib/pagination", () => ({
  fetchAllPages: vi.fn(),
}))

vi.mock("@/features/terms/TermFilter", async (importOriginal) => ({
  ...(await importOriginal<typeof import("@/features/terms/TermFilter")>()),
  useTermFilter: () => ({
    terms: [],
    termId: "term-1",
    setTermId: () => undefined,
    isLoading: false,
  }),
}))

const mockedPost = vi.mocked(apiClient.post)
const mockedFetchAllPages = vi.mocked(fetchAllPages)

function renderPage() {
  const client = new QueryClient({
    defaultOptions: { queries: { retry: false } },
  })
  const wrapper = ({ children }: { children: ReactNode }) => (
    <QueryClientProvider client={client}>{children}</QueryClientProvider>
  )
  return render(<AdminDataPage />, { wrapper })
}

/** Open a Radix select, the same way the other page suites do. */
async function openSelect(trigger: HTMLElement) {
  await waitFor(() => expect(trigger).toBeEnabled())
  fireEvent.keyDown(trigger, { key: "ArrowDown" })
}

describe("AdminDataPage import type", () => {
  beforeEach(() => {
    vi.clearAllMocks()
    mockedFetchAllPages.mockImplementation(async () => ({
      count: 0,
      results: [],
    }))
  })

  it("offers every administrator type, plus detection", async () => {
    renderPage()

    await openSelect(await screen.findByRole("combobox", { name: "Import type" }))

    for (const name of [
      "Detect automatically",
      "Grades",
      "Attendance",
      "Students",
      "Guidance Records",
    ]) {
      expect(await screen.findByRole("option", { name })).toBeInTheDocument()
    }
  })

  it("sends the chosen type and the selected term", async () => {
    mockedPost.mockResolvedValue({
      data: { id: "job-1", status: "completed" },
    })
    renderPage()

    await openSelect(await screen.findByRole("combobox", { name: "Import type" }))
    fireEvent.click(await screen.findByRole("option", { name: "Students" }))

    const file = new File(["PK"], "GRADE-7.xlsx", {
      type: "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
    })
    fireEvent.change(screen.getByLabelText(/^file$/i), {
      target: { files: [file] },
    })
    fireEvent.click(screen.getByRole("button", { name: /upload and import/i }))

    await waitFor(() => expect(mockedPost).toHaveBeenCalledTimes(1))
    const body = mockedPost.mock.calls[0]![1] as FormData
    // The ECR carries a roster and the term summaries in one workbook, so the
    // caller names which dataset this upload is.
    expect(body.get("import_type")).toBe("students")
    expect(body.get("term_id")).toBe("term-1")
  })

  it("shows why a job failed without opening its row results", async () => {
    mockedFetchAllPages.mockResolvedValue({
      count: 1,
      results: [
        {
          id: "job-9",
          uploaded_by: { id: "u1", name: "QA Admin" },
          file_name: "GRADE-7.xlsx",
          import_type: "grades",
          status: "failed",
          total_rows: 120,
          processed_rows: 0,
          error_rows: 120,
          error_log: [
            {
              code: "FINALIZED_GRADE_LOCKED",
              message:
                "This grade is finalized and cannot be imported. Reopen it before importing a change.",
            },
          ],
          created_at: "2026-01-01T00:00:00Z",
          completed_at: "2026-01-01T00:01:00Z",
          record_summary: { success: 0, error: 120, skipped: 0 },
        },
      ],
    })

    renderPage()

    expect(
      await screen.findByText(/this grade is finalized/i)
    ).toBeInTheDocument()
  })
})
