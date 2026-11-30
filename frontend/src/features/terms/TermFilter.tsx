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

interface TermFilterValue {
  terms: AcademicTerm[]
  /** The term every page should read by default: the selected one, or active. */
  termId: string | null
  setTermId: (termId: string) => void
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

  // Keep the stored selection valid once terms load: an id that is not in
  // the list falls back to the active term, and the fallback is persisted.
  const validSelectedId =
    selectedId && terms.some((term) => term.id === selectedId)
      ? selectedId
      : activeId

  useEffect(() => {
    if (validSelectedId) {
      try {
        window.localStorage.setItem(STORAGE_KEY, validSelectedId)
      } catch {
        // A blocked storage (private mode) only loses the preference, not
        // the filter itself, so there is nothing to recover.
      }
    }
  }, [validSelectedId])

  const value = useMemo<TermFilterValue>(
    () => ({
      terms,
      termId: validSelectedId,
      setTermId: setSelectedId,
      isLoading,
    }),
    [terms, validSelectedId, isLoading]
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
 */
export function TermSelect({ className }: { className?: string }) {
  const { terms, termId, setTermId } = useTermFilter()

  if (terms.length === 0) return null

  return (
    <Select value={termId ?? undefined} onValueChange={setTermId}>
      <SelectTrigger
        aria-label="Academic term"
        className={className ?? "h-9 w-[11rem] text-sm"}
      >
        <SelectValue placeholder="Select term" />
      </SelectTrigger>
      <SelectContent>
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
