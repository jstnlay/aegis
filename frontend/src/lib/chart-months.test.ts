import { describe, expect, it } from "vitest"

import { monthsInRange } from "./chart-months"

describe("monthsInRange", () => {
  it("includes both end months", () => {
    expect(monthsInRange("2026-06-08", "2026-09-15")).toEqual([
      "2026-06",
      "2026-07",
      "2026-08",
      "2026-09",
    ])
  })

  it("rolls across a year boundary", () => {
    expect(monthsInRange("2026-11-01", "2027-02-28")).toEqual([
      "2026-11",
      "2026-12",
      "2027-01",
      "2027-02",
    ])
  })

  it("returns nothing for an unparseable bound", () => {
    expect(monthsInRange("nonsense", "2026-09-15")).toEqual([])
  })
})
