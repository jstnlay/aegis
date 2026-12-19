import {
  BookMarked,
  BookmarkCheck,
  ExternalLink,
  Eye,
  Lightbulb,
  Save,
} from "lucide-react"
import { useId, useState } from "react"

import { Badge } from "@/components/ui/badge"
import { Button } from "@/components/ui/button"
import {
  Card,
  CardContent,
  CardDescription,
  CardHeader,
  CardTitle,
} from "@/components/ui/card"
import {
  Dialog,
  DialogClose,
  DialogContent,
  DialogDescription,
  DialogFooter,
  DialogHeader,
  DialogTitle,
} from "@/components/ui/dialog"
import { ErrorNote, PendingRegion } from "@/components/feedback/Feedback"
import { Skeleton } from "@/components/ui/skeleton"
import {
  INTERACTION_TYPE_LABELS,
  useRecordInteraction,
  useStudentRecommendations,
  type Recommendation,
} from "@/features/student/recommendations-api"
import { normalizeApiError } from "@/lib/error"
import { getSubjectTheme } from "@/features/student/subject-appearance"

/**
 * Recommended learning items for the signed-in student.
 *
 * The source is labelled rather than flattened, because the two methods are
 * different claims:
 *
 *   "Similar to what other students used"      — collaborative filtering, over
 *                                               real interaction history.
 *   "Based on your grades and attendance"      — content-based, over academic
 *                                               needs derived from this
 *                                               student's own records.
 *
 * A student shown an unexplained list would reasonably read both as "the system
 * knows what I need". They do not say that.
 *
 * An empty list is rendered as a real empty state. It is never padded with
 * placeholder items.
 */
export function RecommendationsCard({
  studentId,
}: {
  studentId: string | null
}) {
  const query = useStudentRecommendations(studentId)
  const record = useRecordInteraction()
  const [expanded, setExpanded] = useState(false)
  const [viewingItem, setViewingItem] = useState<Recommendation | null>(null)
  const listId = useId()

  const data = query.data
  const items = data?.recommendations ?? []
  const savedIds = new Set(data?.saved_item_ids ?? [])
  const viewedIds = new Set(data?.viewed_item_ids ?? [])
  if (record.isSuccess && record.variables) {
    if (record.variables.interactionType === "saved") {
      savedIds.add(record.variables.learningItemId)
    }
    if (record.variables.interactionType === "viewed") {
      viewedIds.add(record.variables.learningItemId)
    }
  }

  const viewItem = (item: Recommendation) => {
    setViewingItem(item)
    if (!viewedIds.has(item.learning_item_id)) {
      record.mutate({
        learningItemId: item.learning_item_id,
        interactionType: "viewed",
      })
    }
  }

  return (
    <Card
      data-panel="resources"
      className="student-recommendations col-span-2 lg:col-span-3"
    >
      <CardHeader>
        <div className="flex flex-row items-center justify-between space-y-0">
          <CardTitle className="student-card-title">
            <Lightbulb
              className="size-4 text-muted-foreground"
              aria-hidden="true"
            />
            Recommended for you
          </CardTitle>
        </div>
        <CardDescription>
          {data
            ? METHOD_EXPLANATION[data.method]
            : "Learning resources matched to your records."}
        </CardDescription>
      </CardHeader>
      <CardContent>
        {query.isLoading ? (
          <PendingRegion label="Recommendations">
            <div className="space-y-2">
              <Skeleton className="h-12 w-full" />
              <Skeleton className="h-12 w-full" />
            </div>
          </PendingRegion>
        ) : query.isError ? (
          <ErrorNote message={normalizeApiError(query.error).message} />
        ) : items.length === 0 ? (
          <p className="text-sm text-muted-foreground">
            No recommendations are available for you right now. A teacher can
            approve learning resources for recommendation.
          </p>
        ) : (
          <div className="space-y-3">
            <ul id={listId} className="student-recommendation-list">
              {(expanded ? items : items.slice(0, 3)).map((item) => (
                <RecommendationRow
                  key={item.learning_item_id}
                  item={item}
                  isSaved={savedIds.has(item.learning_item_id)}
                  onView={() => viewItem(item)}
                  onSave={() =>
                    record.mutate({
                      learningItemId: item.learning_item_id,
                      interactionType: "saved",
                    })
                  }
                  disabled={record.isPending}
                />
              ))}
            </ul>
            {items.length > 3 ? (
              <Button
                type="button"
                variant="outline"
                className="w-full"
                aria-expanded={expanded}
                aria-controls={listId}
                onClick={() => setExpanded((current) => !current)}
              >
                {expanded
                  ? "Show less"
                  : `Show all ${items.length} recommendations`}
              </Button>
            ) : null}
          </div>
        )}

        {record.isSuccess && record.variables?.interactionType === "saved" ? (
          <p role="status" className="mt-2 text-xs text-muted-foreground">
            {INTERACTION_TYPE_LABELS.saved} for later.
          </p>
        ) : null}

        {record.isError ? (
          <p className="mt-2 text-xs text-destructive">
            {normalizeApiError(record.error).message}
          </p>
        ) : null}

        <Dialog
          open={viewingItem !== null}
          onOpenChange={(open) => {
            if (!open) setViewingItem(null)
          }}
        >
          {viewingItem ? (
            <DialogContent className="sm:max-w-lg">
              <DialogHeader>
                <DialogTitle>{viewingItem.title}</DialogTitle>
                <DialogDescription>{viewingItem.reason}</DialogDescription>
              </DialogHeader>

              <div className="flex flex-wrap items-center gap-2">
                <Badge variant="secondary">
                  {ITEM_TYPE_LABELS[viewingItem.item_type] ??
                    viewingItem.item_type}
                </Badge>
                {viewingItem.subject ? (
                  <Badge variant="outline">{viewingItem.subject}</Badge>
                ) : null}
                {viewingItem.topic ? (
                  <span className="text-xs text-muted-foreground">
                    {viewingItem.topic}
                  </span>
                ) : null}
              </div>

              <p className="whitespace-pre-wrap text-sm leading-relaxed">
                {viewingItem.description ||
                  "No description accompanies this recommendation. Ask your teacher for the activity details."}
              </p>

              {viewingItem.relevance_score > 0 ? (
                <p className="text-xs text-muted-foreground">
                  Match score: {viewingItem.relevance_score.toFixed(1)}
                </p>
              ) : null}

              <DialogFooter>
                <Button
                  type="button"
                  variant="outline"
                  disabled={
                    record.isPending ||
                    savedIds.has(viewingItem.learning_item_id)
                  }
                  onClick={() =>
                    record.mutate({
                      learningItemId: viewingItem.learning_item_id,
                      interactionType: "saved",
                    })
                  }
                >
                  <Save aria-hidden="true" />
                  {savedIds.has(viewingItem.learning_item_id)
                    ? "Saved"
                    : "Save for later"}
                </Button>
                {recommendationUrl(viewingItem) ? (
                  <Button asChild variant="outline">
                    <a
                      href={recommendationUrl(viewingItem) ?? undefined}
                      target="_blank"
                      rel="noreferrer"
                    >
                      <ExternalLink aria-hidden="true" />
                      Open resource
                    </a>
                  </Button>
                ) : null}
                <DialogClose asChild>
                  <Button type="button" variant="outline">
                    Close
                  </Button>
                </DialogClose>
              </DialogFooter>
            </DialogContent>
          ) : null}
        </Dialog>
      </CardContent>
    </Card>
  )
}

const METHOD_EXPLANATION: Record<"cf" | "content_based", string> = {
  cf: "Matched to what other students with a similar study history used.",
  content_based: "Matched to your grades and attendance.",
}

/**
 * The openable link for a recommendation, or null when it is not a public
 * http(s) URL. The backend already prefers an authored URL and falls back to a
 * DepEd LR Portal search, but the href is re-checked here so a stored value
 * can never become a `javascript:` link in the DOM.
 */
function recommendationUrl(item: Recommendation): string | null {
  const url = item.url?.trim()
  if (!url || !/^https?:\/\//i.test(url)) return null
  return url
}

function RecommendationRow({
  item,
  isSaved,
  onView,
  onSave,
  disabled,
}: {
  item: Recommendation
  isSaved: boolean
  onView: () => void
  onSave: () => void
  disabled: boolean
}) {
  const url = recommendationUrl(item)
  return (
    <li
      className="student-recommendation-item"
      data-subject-theme={getSubjectTheme(
        item.subject || item.topic || item.title
      )}
    >
      <span className="student-resource-icon" aria-hidden="true">
        <BookMarked />
      </span>
      <div className="student-resource-copy">
        <div className="student-resource-meta">
          <Badge variant="secondary">
            {ITEM_TYPE_LABELS[item.item_type] ?? item.item_type}
          </Badge>
          {item.subject ? <span>{item.subject}</span> : null}
          {item.topic ? <span>{item.topic}</span> : null}
          {isSaved ? <Badge variant="outline">Saved</Badge> : null}
        </div>
        <h4>{item.title}</h4>
        <p className="text-xs text-muted-foreground">{item.reason}</p>
        <div className="student-resource-actions flex flex-wrap gap-2">
          <Button
            type="button"
            size="xs"
            variant="outline"
            disabled={disabled}
            onClick={onView}
          >
            <Eye aria-hidden="true" />
            View
          </Button>
          <Button
            type="button"
            size="xs"
            variant="outline"
            disabled={disabled || isSaved}
            onClick={onSave}
          >
            <BookmarkCheck aria-hidden="true" />
            {isSaved ? "Saved" : "Save"}
          </Button>
          {url ? (
            <Button asChild size="xs" variant="outline">
              <a href={url} target="_blank" rel="noreferrer">
                <ExternalLink aria-hidden="true" />
                Open
              </a>
            </Button>
          ) : null}
        </div>
      </div>
    </li>
  )
}

const ITEM_TYPE_LABELS: Record<string, string> = {
  study_activity: "Study activity",
  learning_resource: "Learning resource",
  learning_strategy: "Learning strategy",
}
