import { useEffect, useState } from "react"
import { createPortal } from "react-dom"
import { BellRing, ShieldAlert, TriangleAlert, X } from "lucide-react"
import { useAuth } from "@/features/auth/AuthContext"
import { NotificationDetails } from "./NotificationDetails"
import { PushPermissionPrompt } from "./PushPermissionPrompt"
import { normalizeApiError } from "@/lib/error"
import {
  sortNotifications,
  NOTIFICATION_TYPE_LABELS,
  useMarkNotificationRead,
  useNotifications,
  type Notification,
} from "./api"
import "./notification-previews.css"

/** How long one compact toast stays before it dismisses itself. */
const TOAST_LIFETIME_MS = 7_000

/** Dismissing a toast never deletes or marks the inbox notification read. */
export function NotificationPreviews() {
  const { user } = useAuth()
  return user ? (
    <UserNotificationPreviews key={user.id} userId={user.id} />
  ) : null
}

function UserNotificationPreviews({ userId }: { userId: string }) {
  const storageKey = `aegis-notification-previews:${userId}`
  const [dismissed, setDismissed] = useState<Set<string>>(() => {
    try {
      const saved: unknown = JSON.parse(
        sessionStorage.getItem(storageKey) ?? "[]"
      )
      return new Set(
        Array.isArray(saved)
          ? saved.filter((id): id is string => typeof id === "string")
          : []
      )
    } catch {
      return new Set()
    }
  })
  const inbox = useNotifications()
  const markRead = useMarkNotificationRead()
  const [selected, setSelected] = useState<Notification | null>(null)
  const [readError, setReadError] = useState<string>()

  const queue = sortNotifications(inbox.data ?? []).filter(
    (item) => !item.is_read && !dismissed.has(item.id)
  )
  const visible = queue.slice(0, 3)
  const visibleKey = visible.map((item) => item.id).join("|")

  function dismissMany(ids: string[]) {
    const next = new Set([...dismissed, ...ids])
    setDismissed(next)
    try {
      sessionStorage.setItem(storageKey, JSON.stringify([...next]))
    } catch {
      // Storage can be disabled; toasts still work for the current visit.
    }
  }

  useEffect(() => {
    if (!visibleKey) return
    const ids = visibleKey.split("|")
    const timers = ids.map((id) =>
      window.setTimeout(() => {
        setDismissed((current) => {
          const next = new Set(current).add(id)
          try {
            sessionStorage.setItem(storageKey, JSON.stringify([...next]))
          } catch {
            // Ignore storage failures; the timer already hid the toast.
          }
          return next
        })
      }, TOAST_LIFETIME_MS)
    )
    return () => timers.forEach((timer) => window.clearTimeout(timer))
  }, [visibleKey, storageKey])

  function view(item: Notification) {
    dismissMany([item.id])
    setReadError(undefined)
    setSelected(item)
    markRead.mutate(item.id, {
      onSuccess: () =>
        setSelected((current) =>
          current?.id === item.id ? { ...current, is_read: true } : current
        ),
      onError: (error) => setReadError(normalizeApiError(error).message),
    })
  }

  return (
    <>
      {visible.length > 0
        ? createPortal(
            <aside
              className="notification-toasts"
              aria-label="New notifications"
              aria-live="polite"
            >
              {visible.map((item) => (
                <article
                  key={item.id}
                  className="notification-toast"
                  data-tone={
                    item.notification_type === "BEHAVIORAL_INCIDENT"
                      ? "danger"
                      : item.notification_type === "BEHAVIORAL_WARNING" ||
                          item.notification_type === "ATTENDANCE_THRESHOLD"
                        ? "warning"
                        : "school"
                  }
                >
                  <span className="notification-toast-emblem" aria-hidden="true">
                    {item.notification_type === "BEHAVIORAL_INCIDENT" ? (
                      <ShieldAlert />
                    ) : item.notification_type === "BEHAVIORAL_WARNING" ||
                      item.notification_type === "ATTENDANCE_THRESHOLD" ? (
                      <TriangleAlert />
                    ) : (
                      <BellRing />
                    )}
                  </span>
                  <div className="notification-toast-copy">
                    <p className="notification-toast-eyebrow">
                      {NOTIFICATION_TYPE_LABELS[item.notification_type] ??
                        "School update"}
                    </p>
                    <p className="notification-toast-title">{item.title}</p>
                    <p className="notification-toast-message">{item.message}</p>
                  </div>
                  <div className="notification-toast-actions">
                    <button
                      type="button"
                      className="notification-toast-view"
                      aria-label={`View notification: ${item.title}`}
                      onClick={() => view(item)}
                    >
                      Open
                    </button>
                    <button
                      type="button"
                      className="notification-toast-close"
                      aria-label={`Dismiss notification: ${item.title}`}
                      onClick={() => dismissMany([item.id])}
                    >
                      <X aria-hidden="true" />
                    </button>
                  </div>
                </article>
              ))}
              <PushPermissionPrompt />
            </aside>,
            document.body
          )
        : null}
      <NotificationDetails
        notification={selected}
        onClose={() => {
          setSelected(null)
          setReadError(undefined)
        }}
        readError={readError}
      />
    </>
  )
}
