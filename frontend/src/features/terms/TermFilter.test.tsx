import { fireEvent, render, screen, waitFor } from "@testing-library/react"
import { beforeEach, describe, expect, it, vi } from "vitest"

import {
  TermFilterProvider,
  TermSelect,
  useTermFilter,
} from "./TermFilter"

const TERMS = [
  {
    id: "term-1",
    name: "Term 1",
    academic_year: "2025-2026",
    is_active: false,
    start_date: null,
    end_date: null,
    created_at: "2025-06-01T00:00:00Z",
    updated_at: "2025-06-01T00:00:00Z",
  },
  {
    id: "term-2",
    name: "Term 1",
    academic_year: "2026-2027",
    is_active: true,
    start_date: null,
    end_date: null,
    created_at: "2026-06-01T00:00:00Z",
    updated_at: "2026-06-01T00:00:00Z",
  },
]

vi.mock("@/features/terms/api", () => ({
  useTerms: () => ({ data: TERMS, isLoading: false }),
}))

function Probe() {
  const { termId } = useTermFilter()
  return (
    <>
      <TermSelect />
      <output data-testid="scope">{termId ?? "all"}</output>
    </>
  )
}

function renderFilter() {
  return render(
    <TermFilterProvider>
      <Probe />
    </TermFilterProvider>
  )
}

async function openTermSelect() {
  const trigger = screen.getByRole("combobox", { name: "Academic term" })
  await waitFor(() => expect(trigger).toBeEnabled())
  fireEvent.keyDown(trigger, { key: "ArrowDown" })
}

beforeEach(() => {
  window.localStorage.clear()
})

describe("TermFilter", () => {
  it("defaults to the active term", () => {
    renderFilter()
    expect(screen.getByTestId("scope")).toHaveTextContent("term-2")
  })

  it("switches to every term and keeps that choice", async () => {
    renderFilter()
    await openTermSelect()
    fireEvent.click(
      await screen.findByRole("option", {
        name: "All terms (every school year)",
      })
    )

    expect(screen.getByTestId("scope")).toHaveTextContent("all")
    expect(window.localStorage.getItem("aegis.selectedTermId")).toBe(
      "__all_terms__"
    )
  })

  it("restores a stored all-terms choice on the next load", () => {
    window.localStorage.setItem("aegis.selectedTermId", "__all_terms__")
    renderFilter()
    expect(screen.getByTestId("scope")).toHaveTextContent("all")
  })
})
