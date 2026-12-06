import { fireEvent, render, screen, within } from "@testing-library/react"
import { useState } from "react"
import { describe, expect, it } from "vitest"

import { StudentTargetPicker, type StudentTarget } from "./StudentTargetPicker"

const STUDENTS: StudentTarget[] = [
  {
    id: "a",
    name: "Alice Cruz",
    code: "STU-002",
    section: "Alpha",
    gradeLevel: "Grade 7",
    riskLevel: "high",
  },
  {
    id: "b",
    name: "Bob Reyes",
    code: "STU-001",
    section: "Alpha",
    gradeLevel: "Grade 7",
    riskLevel: "moderate",
  },
  {
    id: "c",
    name: "Carol Lim",
    code: "STU-003",
    section: "Beta",
    gradeLevel: "Grade 8",
    riskLevel: null,
  },
  {
    id: "d",
    name: "Dave Tan",
    code: "STU-004",
    section: "Beta",
    gradeLevel: "Grade 8",
    riskLevel: null,
  },
]

function Harness({ showRisk = false }: { showRisk?: boolean }) {
  const [ids, setIds] = useState<string[]>([])
  return (
    <StudentTargetPicker
      items={STUDENTS}
      selectedIds={ids}
      onChange={setIds}
      showRisk={showRisk}
    />
  )
}

function shownNames(): string[] {
  const group = screen.getByRole("group", { name: "Students" })
  return within(group)
    .queryAllByRole("checkbox")
    .map((box) => box.closest("label")?.textContent ?? "")
}

describe("StudentTargetPicker", () => {
  it("searches by name, student number and section", () => {
    render(<Harness />)
    const search = screen.getByLabelText("Search")

    fireEvent.change(search, { target: { value: "carol" } })
    expect(shownNames()).toHaveLength(1)
    expect(shownNames()[0]).toContain("Carol Lim")

    fireEvent.change(search, { target: { value: "STU-001" } })
    expect(shownNames()[0]).toContain("Bob Reyes")

    fireEvent.change(search, { target: { value: "beta" } })
    expect(shownNames()).toHaveLength(2)
  })

  it("filters by section and grade level", () => {
    render(<Harness />)

    fireEvent.change(screen.getByLabelText("Section"), {
      target: { value: "Beta" },
    })
    expect(shownNames()).toHaveLength(2)
    expect(shownNames().every((text) => text.includes("Beta"))).toBe(true)

    fireEvent.change(screen.getByLabelText("Grade level"), {
      target: { value: "Grade 7" },
    })
    expect(shownNames()).toHaveLength(0)
    expect(
      screen.getByText(/No students match the current search and filters/i)
    ).toBeInTheDocument()
  })

  it("filters by risk level when guidance asks for it", () => {
    render(<Harness showRisk />)

    fireEvent.change(screen.getByLabelText("Risk level"), {
      target: { value: "high" },
    })

    expect(shownNames()).toHaveLength(1)
    expect(shownNames()[0]).toContain("Alice Cruz")
  })

  it("sorts by each supported order", () => {
    render(<Harness showRisk />)
    const sort = screen.getByLabelText("Sort by")

    fireEvent.change(sort, { target: { value: "name-asc" } })
    expect(shownNames()[0]).toContain("Alice Cruz")
    expect(shownNames()[3]).toContain("Dave Tan")

    fireEvent.change(sort, { target: { value: "name-desc" } })
    expect(shownNames()[0]).toContain("Dave Tan")

    fireEvent.change(sort, { target: { value: "code" } })
    expect(shownNames()[0]).toContain("Bob Reyes")

    fireEvent.change(sort, { target: { value: "section" } })
    expect(shownNames()[0]).toContain("Alpha")
    expect(shownNames()[3]).toContain("Beta")

    fireEvent.change(sort, { target: { value: "risk" } })
    expect(shownNames()[0]).toContain("Alice Cruz")
    expect(shownNames()[1]).toContain("Bob Reyes")
  })

  it("selects only the rows currently shown, then keeps them when the filter changes", () => {
    render(<Harness />)

    fireEvent.change(screen.getByLabelText("Section"), {
      target: { value: "Alpha" },
    })
    fireEvent.click(
      screen.getByRole("checkbox", { name: /Select all 2 shown/i })
    )

    expect(screen.getByText("2 selected")).toBeInTheDocument()
    expect(shownNames()).toHaveLength(2)

    fireEvent.change(screen.getByLabelText("Section"), {
      target: { value: "Beta" },
    })

    // The two Alpha students stay selected; the Beta rows are not added.
    expect(screen.getByText("2 selected")).toBeInTheDocument()
    const selectAll = screen.getByRole("checkbox", {
      name: /Select all 2 shown/i,
    }) as HTMLInputElement
    expect(selectAll.checked).toBe(false)
    expect(selectAll.indeterminate).toBe(false)
  })

  it("shows an indeterminate select-all when only some shown rows are selected", () => {
    render(<Harness />)

    fireEvent.click(
      screen.getByRole("checkbox", { name: /Alice Cruz/i })
    )

    const selectAll = screen.getByRole("checkbox", {
      name: /Select all 4 shown/i,
    }) as HTMLInputElement
    expect(selectAll.checked).toBe(false)
    expect(selectAll.indeterminate).toBe(true)
    expect(screen.getByText("1 selected")).toBeInTheDocument()
  })

  it("clears every selection", () => {
    render(<Harness />)

    fireEvent.click(screen.getByRole("checkbox", { name: /Select all 4 shown/i }))
    expect(screen.getByText("4 selected")).toBeInTheDocument()

    fireEvent.click(screen.getByRole("button", { name: "Clear all" }))
    expect(screen.getByText("0 selected")).toBeInTheDocument()
  })
})
