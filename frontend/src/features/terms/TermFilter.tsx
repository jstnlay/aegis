import {
  createContext,
  useContext,
  useEffect,
  useMemo,
  useState,
  type ReactNode,
} from "react"

import {
  Select,
  SelectContent,
  SelectItem,
  SelectTrigger,
  SelectValue,
} from "@/components/ui/select"
import { useTerms, type AcademicTerm } from "@/features/terms/api"

const STORAGE_KEY = "aegis.selectedTermId"

/**
 * Stored marker for "all terms".
 *
 * Radix `SelectItem` rejects an empty string value, and `null` already means
 * "no stored choice, fall back to the active term", so the explicit choice
 * needs its own sentinel.
 */
const ALL_TERMS = "__all_terms__"

interface TermFilterValue {
  terms: AcademicTerm[]
  /**
   * The term every page should read by default: the selected one, active when
   * nothing else is chosen, or `null` when the reader chose **all terms**.
   *
   * `null` is deliberate: aggregates treat a missing `term_id` as every term,
   * so "All terms" makes trends span Term 1 to Term 3 and earlier school years.
   */
  termId: string | null
  setTermId: (termId: string | null) => void
  isLoading: boolean
}

const TermFilterContext = createContext<TermFilterValue>({
  terms: [],
  termId: null,
  setTermId: () => undefined,
  isLoading: false,
})

function readStoredTermId(): string | null {
  if (typeof window === "undefined") return null
  try {
    return window.localStorage.getItem(STORAGE_KEY)
  } catch {
    return null
  }
}

/**
 * One term selection shared by all five role dashboards.
 *
 * The default is the school's active term. A choice made here follows the
 * person between pages (and reloads) so a report does not silently switch
 * terms mid-read. If the stored term no longer exists — the school removed
 * it, or this is a different account — the active term takes over.
 */
export function TermFilterProvider({ children }: { children: ReactNode }) {
  const { data: terms = [], isLoading } = useTerms()
  const [selectedId, setSelectedId] = useState<string | null>(readStoredTermId)

  const activeId = useMemo(
    () => terms.find((term) => term.is_active)?.id ?? terms[0]?.id ?? null,
    [terms]
  )

  const choseAllTerms = selectedId === ALL_TERMS
  const storedTermId =
    selectedId && !choseAllTerms && terms.some((term) => term.id === selectedId)
      ? selectedId
      : null

  // Keep the stored selection valid once terms load: "all terms" stays as it
  // is, an id that is not in the list falls back to the active term, and the
  // fallback is persisted.
  const effectiveTermId = choseAllTerms
    ? null
    : storedTermId ?? activeId
  const persistedSelection = choseAllTerms
    ? ALL_TERMS
    : storedTermId ?? activeId

  useEffect(() => {
    if (persistedSelection) {
      try {
        window.localStorage.setItem(STORAGE_KEY, persistedSelection)
      } catch {
        // A blocked storage (private mode) only loses the preference, not
        // the filter itself, so there is nothing to recover.
      }
    }
  }, [persistedSelection])

  const value = useMemo<TermFilterValue>(
    () => ({
      terms,
      termId: effectiveTermId,
      setTermId: (termId: string | null) =>
        setSelectedId(termId ?? ALL_TERMS),
      isLoading,
    }),
    [terms, effectiveTermId, isLoading]
  )

  return (
    <TermFilterContext.Provider value={value}>
      {children}
    </TermFilterContext.Provider>
  )
}

export function useTermFilter(): TermFilterValue {
  return useContext(TermFilterContext)
}

/**
 * The global term dropdown. Renders only once terms exist: before that it
 * would offer a filter over nothing.
 *
 * "All terms" is how a reader asks for the whole record rather than the active
 * term: trends then span Term 1 to Term 3 and earlier school years. The write
 * flows (imports) still need one term and fall back to the active term when no
 * term id is sent, so this option only changes what is read.
 */
export function TermSelect({ className }: { className?: string }) {
  const { terms, termId, setTermId } = useTermFilter()

  if (terms.length === 0) return null

  return (
    <Select
      value={termId ?? ALL_TERMS}
      onValueChange={(value) =>
        setTermId(value === ALL_TERMS ? null : value)
      }
    >
      <SelectTrigger
        aria-label="Academic term"
        className={className ?? "h-9 w-[11rem] text-sm"}
      >
        <SelectValue placeholder="Select term" />
      </SelectTrigger>
      <SelectContent>
        <SelectItem value={ALL_TERMS}>All terms (every school year)</SelectItem>
        {terms.map((term) => (
          <SelectItem key={term.id} value={term.id}>
            {term.name} ({term.academic_year})
            {term.is_active ? " — active" : ""}
          </SelectItem>
        ))}
      </SelectContent>
    </Select>
  )
}
