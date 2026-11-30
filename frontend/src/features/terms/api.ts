import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query"

import { apiClient } from "@/lib/api"
import { normalizeApiError } from "@/lib/error"
import { fetchAllPages } from "@/lib/pagination"

/**
 * The global academic term.
 *
 * Every dataset — grades, attendance, risk, analytics, imports — is tagged
 * with one term. Exactly one term is active: the default every dashboard
 * opens on. Terms are never deleted, so last term's records stay queryable.
 */
export interface AcademicTerm {
  id: string
  name: string
  academic_year: string
  is_active: boolean
  start_date: string | null
  end_date: string | null
  created_at: string
  updated_at: string
}

/**
 * Terms are small and change rarely, so they are read once and cached for
 * the session. `GET /academics/terms/` is read-only for every role; only an
 * administrator can write, which the API enforces.
 */
export function useTerms() {
  return useQuery<AcademicTerm[], Error>({
    queryKey: ["terms"],
    staleTime: 5 * 60_000,
    queryFn: async () => {
      const { results } = await fetchAllPages<AcademicTerm>("/academics/terms/")
      return results
    },
  })
}

export function useCreateTerm() {
  const queryClient = useQueryClient()
  return useMutation({
    mutationFn: async (payload: {
      name: string
      academic_year: string
      start_date?: string | null
      end_date?: string | null
      is_active?: boolean
    }) => {
      try {
        const { data } = await apiClient.post<AcademicTerm>(
          "/academics/terms/",
          payload
        )
        return data
      } catch (error) {
        throw normalizeApiError(error)
      }
    },
    onSuccess: () => {
      void queryClient.invalidateQueries({ queryKey: ["terms"] })
    },
  })
}

/** Promote one term to active; the server closes the previous one. */
export function useActivateTerm() {
  const queryClient = useQueryClient()
  return useMutation({
    mutationFn: async (termId: string) => {
      try {
        const { data } = await apiClient.post<AcademicTerm>(
          `/academics/terms/${termId}/activate/`
        )
        return data
      } catch (error) {
        throw normalizeApiError(error)
      }
    },
    onSuccess: () => {
      void queryClient.invalidateQueries({ queryKey: ["terms"] })
    },
  })
}
