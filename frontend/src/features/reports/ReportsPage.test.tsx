import { fireEvent, render, screen } from "@testing-library/react"
import { beforeEach, describe, expect, it, vi } from "vitest"

import { downloadExport } from "@/lib/export"

import { ReportsPage } from "./ReportsPage"

const authState: { user: { role: string } } = { user: { role: "admin" } }

vi.mock("@/features/auth/AuthContext", () => ({
  useAuth: () => ({ user: authState.user }),
}))

vi.mock("@/features/terms/TermFilter", () => ({
  useTermFilter: () => ({
    terms: [
      { id: "term-1", name: "Term 1", academic_year: "2026-2027" },
      { id: "term-2", name: "Term 2", academic_year: "2026-2027" },
    ],
    termId: "term-1",
    setTermId: vi.fn(),
    isLoading: false,
  }),
}))

vi.mock("@/lib/export", () => ({
  downloadExport: vi.fn(async () => undefined),
}))

const mockedDownload = vi.mocked(downloadExport)

describe("ReportsPage", () => {
  beforeEach(() => {
    authState.user = { role: "admin" }
    mockedDownload.mockClear()
  })

  it("defaults to the official PDF and the selected term", () => {
    render(<ReportsPage />)

    expect(screen.getAllByText("Download PDF").length).toBeGreaterThan(0)
    expect(screen.getAllByText("Term 1 (2026-2027)").length).toBeGreaterThan(0)

    fireEvent.click(screen.getAllByText("Download PDF")[0]!)

    expect(mockedDownload).toHaveBeenCalledWith(
      "grades",
      "pdf",
      "standard",
      { term_id: "term-1" }
    )
  })

  it("offers XLSX and the counselor record report", () => {
    render(<ReportsPage />)

    const format = screen.getByLabelText("File format")
    fireEvent.click(format)

    expect(screen.getByText("XLSX — formatted workbook")).toBeTruthy()
    expect(screen.getByText("Counseling records report")).toBeTruthy()
  })
})
