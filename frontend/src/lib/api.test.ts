import {
  AxiosError,
  type AxiosResponse,
  type InternalAxiosRequestConfig,
} from "axios"
import { afterEach, describe, expect, it } from "vitest"

import { apiClient } from "@/lib/api"

/**
 * The cold-start retry: the deployed API sleeps on a free instance and answers
 * the first request with nothing at all, which the reader saw as "Unable to
 * reach the server." A read is retried so that first visit becomes a slow
 * success; a write is not, because a retried write is a duplicate.
 */

const originalAdapter = apiClient.defaults.adapter

afterEach(() => {
  apiClient.defaults.adapter = originalAdapter
})

function offline(config: InternalAxiosRequestConfig): AxiosError {
  // No `response` is what the interceptor reads as "nothing answered".
  return new AxiosError("Network Error", "ERR_NETWORK", config)
}

function answering(
  config: InternalAxiosRequestConfig,
  data: unknown
): AxiosResponse {
  return { data, status: 200, statusText: "OK", headers: {}, config }
}

describe("api client cold-start retry", () => {
  it("retries a read that got no answer and returns the second attempt", async () => {
    let attempts = 0
    apiClient.defaults.adapter = async (config) => {
      attempts += 1
      if (attempts === 1) throw offline(config)
      return answering(config, { ok: true })
    }

    const response = await apiClient.get("/health/")

    expect(attempts).toBe(2)
    expect(response.data).toEqual({ ok: true })
  }, 10_000)

  it("retries the login POST, which changes nothing but an audit row", async () => {
    let attempts = 0
    apiClient.defaults.adapter = async (config) => {
      attempts += 1
      if (attempts === 1) throw offline(config)
      return answering(config, { access: "a", refresh: "r" })
    }

    await apiClient.post("/auth/login/", {
      email: "qa@test.com",
      password: "secret",
    })

    expect(attempts).toBe(2)
  }, 10_000)

  it("does not retry a write, and names the failure the reader saw", async () => {
    let attempts = 0
    apiClient.defaults.adapter = async (config) => {
      attempts += 1
      throw offline(config)
    }

    await expect(
      apiClient.post("/cms/announcements/manage/", { title: "Once" })
    ).rejects.toMatchObject({ message: "Unable to reach the server." })
    expect(attempts).toBe(1)
  })
})
