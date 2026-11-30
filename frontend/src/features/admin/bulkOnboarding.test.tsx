import { renderHook, waitFor } from "@testing-library/react"
import { QueryClient, QueryClientProvider } from "@tanstack/react-query"
import type { ReactNode } from "react"
import { afterEach, describe, expect, it, vi } from "vitest"

import { apiClient } from "@/lib/api"

import {
  downloadBulkStudentCodes,
  useBulkEmailSetPasswordLinks,
} from "@/features/admin/api"

vi.mock("@/lib/api", () => ({
  apiClient: { get: vi.fn(), post: vi.fn() },
}))

const mockedPost = vi.mocked(apiClient.post)

function createWrapper() {
  const client = new QueryClient({
    defaultOptions: { queries: { retry: false } },
  })
  return ({ children }: { children: ReactNode }) => (
    <QueryClientProvider client={client}>{children}</QueryClientProvider>
  )
}

afterEach(() => {
  vi.clearAllMocks()
  vi.restoreAllMocks()
})

describe("bulk onboarding", () => {
  it("mails the cohort within the chosen term", async () => {
    mockedPost.mockResolvedValueOnce({
      data: { detail: "Sent 2 set-password links.", sent: 2, failed: 0, remaining: 0 },
    } as never)

    const { result } = renderHook(() => useBulkEmailSetPasswordLinks(), {
      wrapper: createWrapper(),
    })

    result.current.mutate({ term_id: "term-1" })

    await waitFor(() => expect(result.current.isSuccess).toBe(true))
    expect(mockedPost).toHaveBeenCalledWith("/admin/student-invites/email/", {
      term_id: "term-1",
    })
    expect(result.current.data?.sent).toBe(2)
  })

  it("downloads the codes as a file under the server's filename", async () => {
    vi.spyOn(URL, "createObjectURL").mockReturnValue("blob:mock")
    const revokeObjectURL = vi
      .spyOn(URL, "revokeObjectURL")
      .mockImplementation(() => {})
    const clicked: HTMLAnchorElement[] = []
    const originalCreate = document.createElement.bind(document)
    vi.spyOn(document, "createElement").mockImplementation((tag: string) => {
      const element = originalCreate(tag)
      if (tag === "a") {
        element.addEventListener("click", (event) => {
          event.preventDefault()
          clicked.push(element as HTMLAnchorElement)
        })
      }
      return element
    })

    mockedPost.mockResolvedValueOnce({
      data: new Blob(["bytes"]),
      headers: {
        "content-disposition":
          "attachment; filename*=UTF-8''aegis_student_codes_export.xlsx",
      },
    } as never)

    await downloadBulkStudentCodes("xlsx", "term-1")

    expect(mockedPost).toHaveBeenCalledWith(
      "/admin/student-invites/codes/",
      { term_id: "term-1" },
      { params: { file_format: "xlsx" }, responseType: "blob" }
    )
    expect(clicked).toHaveLength(1)
    expect(clicked[0]!.download).toBe("aegis_student_codes_export.xlsx")
    expect(revokeObjectURL).toHaveBeenCalledWith("blob:mock")
  })

  it("asks for the whole cohort when no term is chosen", async () => {
    vi.spyOn(URL, "createObjectURL").mockReturnValue("blob:mock")
    vi.spyOn(URL, "revokeObjectURL").mockImplementation(() => {})
    const originalCreate = document.createElement.bind(document)
    vi.spyOn(document, "createElement").mockImplementation((tag: string) => {
      const element = originalCreate(tag)
      if (tag === "a") {
        element.addEventListener("click", (event) => event.preventDefault())
      }
      return element
    })

    mockedPost.mockResolvedValueOnce({
      data: new Blob(["bytes"]),
      headers: {},
    } as never)

    await downloadBulkStudentCodes("csv")

    expect(mockedPost).toHaveBeenCalledWith(
      "/admin/student-invites/codes/",
      {},
      { params: { file_format: "csv" }, responseType: "blob" }
    )
  })

  it("propagates a failure rather than reporting a silent success", async () => {
    const createObjectURL = vi.spyOn(URL, "createObjectURL")
    mockedPost.mockRejectedValueOnce(
      Object.assign(new Error("Request failed"), {
        isAxiosError: true,
        response: { status: 400, data: {} },
      })
    )

    await expect(downloadBulkStudentCodes("xlsx")).rejects.toThrow()
    expect(createObjectURL).not.toHaveBeenCalled()
  })
})
