import { Crown } from "lucide-react"

import {
  ANNOUNCEMENT_TYPE_LABELS,
  type CmsAnnouncement,
} from "@/features/admin/api"
import { AnnouncementCover } from "@/features/cms/AnnouncementCover"
import { CmsRichText } from "@/features/cms/CmsRichText"

/**
 * The newest school announcement, in the featured event-card layout.
 *
 * Everything on the card comes from the CMS feed, so the school edits it in
 * the CMS rather than in code. The announcement list below skips whichever
 * announcement is featured here, so the same item never shows twice.
 */
export function FeaturedAnnouncement({
  announcement,
  isPublic = true,
}: {
  announcement: CmsAnnouncement
  /** True on the anonymous landing page. */
  isPublic?: boolean
}) {
  return (
    <article
      className={
        announcement.cover_image
          ? "landing-event"
          : "landing-event landing-event--copy-only"
      }
      aria-labelledby="landing-event-title"
    >
      {announcement.cover_image ? (
        <div className="landing-event-media">
          <div className="landing-event-poster">
            <AnnouncementCover
              documentId={announcement.document_id}
              coverImage={announcement.cover_image}
              isPublic={isPublic}
              alt={`Cover image for ${announcement.title}`}
            />
          </div>
        </div>
      ) : null}
      <div className="landing-event-copy">
        <span className="landing-event-label">
          <Crown aria-hidden="true" className="size-4" />
          {ANNOUNCEMENT_TYPE_LABELS[announcement.announcement_type]}
        </span>
        <h3 id="landing-event-title">{announcement.title}</h3>
        <CmsRichText
          content={announcement.content}
          documentId={announcement.document_id}
          isPublic={isPublic}
        />
      </div>
    </article>
  )
}
