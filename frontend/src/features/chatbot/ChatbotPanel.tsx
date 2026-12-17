import "./chatbot-panel.css"
import {
  ArrowLeft,
  ArrowUp,
  BookOpen,
  ChevronDown,
  ExternalLink,
  History,
  Info,
  Plus,
  ShieldAlert,
  ShieldCheck,
  Sparkles,
  Trash2,
  X,
} from "lucide-react"
import { useEffect, useMemo, useRef, useState, type FormEvent } from "react"

import { useQueryClient } from "@tanstack/react-query"

import { Badge } from "@/components/ui/badge"
import { Button } from "@/components/ui/button"
import { ErrorNote } from "@/components/feedback/Feedback"
import { Label } from "@/components/ui/label"
import { Textarea } from "@/components/ui/textarea"
import { useAuth } from "@/features/auth/AuthContext"
import { AegiMark, AegiMascot } from "@/features/chatbot/AegiMark"
import {
  MAX_MESSAGE_LENGTH,
  suggestedPrompts,
  useAcceptNotice,
  useChatNotice,
  useChatThread,
  useChatThreads,
  useDeleteAllChatHistory,
  useDeleteChatThread,
  useSendChatMessage,
  type ChatMessage,
  type ChatResponse,
  type InterventionRecommendations,
  type LearningResource,
} from "@/features/chatbot/api"
import { normalizeApiError } from "@/lib/error"

/**
 * The AEGIS assistant panel.
 *
 * Deliberately a panel rather than a route: it is a persistent side tool, not a
 * destination, so it opens over the current page instead of navigating away from
 * whatever the user was reading.
 *
 * What the panel does and does not pretend to be:
 *
 * - **It is deterministic first.** `policies.py` classifies with keyword tables
 *   and `service._deterministic_reply` answers from templates. Gemini may
 *   rewrite a reply for a message that is not sensitive, and may raise the
 *   severity of one that is, but it never decides intent or routing.
 * - **Chats are saved.** Every turn is written to `ChatMessage` under a
 *   `ChatThread`, so History can reopen a conversation and delete it. A safety
 *   flag is not deleted with the chat; Guidance still sees it.
 * - **It stores what you send.** A message that trips the screening is written
 *   to a flag that Guidance sees. That is stated in the panel, because a
 *   student who believes nothing is stored cannot give informed consent.
 * - **A student must accept the notice first.** Until the notice for the
 *   current version is accepted, the panel shows the notice and refuses to
 *   send.
 */
/**
 * A message id that is stable and unique within the transcript.
 *
 * A module counter rather than `Date.now()`: the id must not depend on wall
 * clock time, and two messages sent inside the same millisecond would collide
 * on a timestamp.
 */
let messageCounter = 0
function nextMessageId(prefix: "u" | "a"): string {
  messageCounter += 1
  return `${prefix}-${messageCounter}`
}

function threadDate(value: string): string {
  const date = new Date(value)
  if (Number.isNaN(date.getTime())) return ""
  return date.toLocaleDateString(undefined, { month: "short", day: "numeric" })
}

/**
 * Slash commands are shorthand for a record question the pipeline already
 * understands. They give an explicit, typo-proof way to reach a grade or an
 * attendance count; ordinary questions keep working unchanged. The command is
 * expanded before it is sent, so the transcript shows the question that was
 * actually answered.
 */
const COMMANDS: Record<
  string,
  { hint: string; takesArgument: boolean; build: (argument: string) => string }
> = {
  grades: {
    hint: "Your grade in a subject",
    takesArgument: true,
    build: (argument) =>
      argument ? `What is my grade in ${argument}?` : "What is my grade?",
  },
  attendance: {
    hint: "Your attendance count",
    takesArgument: false,
    build: () => "What is my attendance?",
  },
  resources: {
    hint: "Approved materials for a subject",
    takesArgument: true,
    build: (argument) =>
      argument
        ? `Do you have study materials for ${argument}?`
        : "Where can I find study materials?",
  },
  help: {
    hint: "What the assistant can do",
    takesArgument: false,
    build: () => "What can you do?",
  },
}

function expandCommand(text: string): string | null {
  const [name = "", ...rest] = text.slice(1).split(/\s+/)
  const command = COMMANDS[name.toLowerCase()]
  return command ? command.build(rest.join(" ").trim()) : null
}

/**
 * Commands to show while the draft is still just `/letters`. Typing a space
 * starts the argument, so the menu gets out of the way.
 */
function matchingCommands(text: string) {
  const match = /^\/(\w*)$/.exec(text.trim())
  if (!match) return []
  const prefix = (match[1] ?? "").toLowerCase()
  return Object.entries(COMMANDS)
    .filter(([name]) => name.startsWith(prefix))
    .map(([name, command]) => ({ name, ...command }))
}

export function ChatbotPanel({
  open,
  onClose,
}: {
  open: boolean
  onClose: () => void
}) {
  const { user } = useAuth()
  const send = useSendChatMessage()
  const noticeQuery = useChatNotice(open)
  const acceptNotice = useAcceptNotice()
  const threadsQuery = useChatThreads(open)
  const deleteThread = useDeleteChatThread()
  const deleteAll = useDeleteAllChatHistory()
  const queryClient = useQueryClient()

  const [messages, setMessages] = useState<ChatMessage[]>([])
  const [draft, setDraft] = useState("")
  // A fresh conversation. History is one click away; reopening the last chat
  // on every login made a new question look like a continuation of it.
  const [activeThreadId, setActiveThreadId] = useState<string | null>(null)
  const [historyOpen, setHistoryOpen] = useState(false)
  const [pendingDelete, setPendingDelete] = useState<string | null>(null)
  const [confirmDeleteAll, setConfirmDeleteAll] = useState(false)

  const threadQuery = useChatThread(
    activeThreadId ?? null,
    open && Boolean(activeThreadId)
  )

  const logRef = useRef<HTMLDivElement>(null)
  const inputRef = useRef<HTMLTextAreaElement>(null)

  useEffect(() => {
    if (open) inputRef.current?.focus()
  }, [open])

  useEffect(() => {
    const log = logRef.current
    if (log) log.scrollTop = log.scrollHeight
  }, [messages, send.isPending, threadQuery.data])

  /*
   * The transcript is the active thread's saved turns plus the turns sent in
   * this sitting. Deriving it beats copying the thread into state: the copy
   * would have to be invalidated whenever the query resolves, and a stale copy
   * would show a student a transcript that no longer matches the record.
   *
   * The local turn carries the server's `chat_message_id`, so when the thread
   * refetch brings the same turn back the two collapse into one entry instead
   * of appearing twice.
   */
  const transcript = useMemo(() => {
    const byId = new Map<string, ChatMessage>()
    for (const entry of threadQuery.data?.messages ?? []) {
      byId.set(`h-${entry.id}-u`, {
        id: `h-${entry.id}-u`,
        role: "user",
        text: entry.message,
      })
      if (entry.reply) {
        byId.set(`h-${entry.id}-a`, {
          id: `h-${entry.id}-a`,
          role: "assistant",
          text: entry.reply,
        })
      }
    }
    for (const message of messages) {
      byId.set(message.id, message)
    }
    return [...byId.values()]
  }, [threadQuery.data, messages])

  if (!open || !user) return null

  const prompts = suggestedPrompts(user.role)
  const blank = draft.trim().length === 0
  const tooLong = draft.trim().length > MAX_MESSAGE_LENGTH
  const commandOptions = matchingCommands(draft)

  const notice = noticeQuery.data
  // Only a student is gated: the notice is about a student's own messages.
  const mustAccept =
    user.role === "student" && notice !== undefined && !notice.accepted
  const threads = threadsQuery.data ?? []

  function startNewChat() {
    setActiveThreadId(null)
    setMessages([])
    setDraft("")
    setHistoryOpen(false)
    setPendingDelete(null)
    setConfirmDeleteAll(false)
  }

  function openThread(threadId: string) {
    setActiveThreadId(threadId)
    setMessages([])
    setHistoryOpen(false)
    setPendingDelete(null)
  }

  function removeThread(threadId: string) {
    deleteThread.mutate(threadId, {
      onSuccess: () => {
        setPendingDelete(null)
        if (activeThreadId === threadId) {
          setActiveThreadId(null)
          setMessages([])
        }
      },
    })
  }

  function removeAllThreads() {
    deleteAll.mutate(undefined, {
      onSuccess: () => {
        setConfirmDeleteAll(false)
        setActiveThreadId(null)
        setMessages([])
        setHistoryOpen(false)
      },
    })
  }

  async function submit(text: string) {
    const raw = text.trim()
    if (
      raw.length === 0 ||
      raw.length > MAX_MESSAGE_LENGTH ||
      send.isPending ||
      mustAccept
    )
      return

    let message = raw
    if (raw.startsWith("/")) {
      const expanded = expandCommand(raw)
      if (expanded === null) {
        // A typo is answered here, not sent to the model as prose.
        setMessages((current) => [
          ...current,
          { id: nextMessageId("u"), role: "user", text: raw },
          {
            id: nextMessageId("a"),
            role: "assistant",
            text: "Unknown command. Try /grades, /attendance, /resources, or /help.",
          },
        ])
        setDraft("")
        return
      }
      message = expanded
    }

    const userMessage: ChatMessage = {
      id: nextMessageId("u"),
      role: "user",
      text: message,
    }
    setMessages((current) => [...current, userMessage])
    setDraft("")

    try {
      const response = await send.mutateAsync({
        message,
        threadId: activeThreadId ?? null,
      })
      // The server's id for the turn, so the local copy and the saved turn
      // collapse into one entry when the thread refetch brings it back.
      const turnId = response.data.chat_message_id ?? nextMessageId("u")
      setMessages((current) => [
        ...current.map((entry) =>
          entry.id === userMessage.id
            ? { ...entry, id: `h-${turnId}-u` }
            : entry
        ),
        {
          id: `h-${turnId}-a`,
          role: "assistant",
          text: response.reply,
          response,
        },
      ])

      const createdThreadId = response.data.thread_id
      if (!activeThreadId && createdThreadId) {
        setActiveThreadId(createdThreadId)
      }
      void queryClient.invalidateQueries({ queryKey: ["chatbot", "threads"] })
      if (createdThreadId) {
        void queryClient.invalidateQueries({
          queryKey: ["chatbot", "thread", createdThreadId],
        })
      }
    } catch (error) {
      // 428 means the notice was not accepted, or the version changed since
      // the panel loaded it. Refreshing the notice brings the gate back.
      if (normalizeApiError(error).status === 428) {
        void queryClient.invalidateQueries({ queryKey: ["chatbot", "notice"] })
      }
      // Anything else is surfaced from `send.isError` below. The user's message
      // stays in the transcript so they can see what was not answered.
    }
  }

  function handleSubmit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault()
    void submit(draft)
  }

  return (
    <section
      className="aegis-chat"
      data-chatbot-panel="open"
      aria-label="Aegi, the AEGIS assistant"
      onKeyDown={(event) => {
        if (event.key === "Escape") onClose()
      }}
    >
      <header className="aegis-chat-header">
        <div className="aegis-chat-brand">
          <span className="aegis-chat-mark">
            <AegiMark />
          </span>
          <div>
            <h2>Aegi</h2>
            <p>
              <span className="aegis-chat-status" /> Your AEGIS school assistant
            </p>
          </div>
        </div>
        <div className="aegis-chat-header-actions">
          <button
            className="aegis-chat-header-button"
            type="button"
            aria-label="New chat"
            title="New chat"
            onClick={startNewChat}
          >
            <Plus aria-hidden="true" />
          </button>
          <button
            className="aegis-chat-header-button"
            type="button"
            aria-label="Chat history"
            title="Chat history"
            aria-expanded={historyOpen}
            onClick={() => {
              setHistoryOpen((current) => !current)
              setPendingDelete(null)
              setConfirmDeleteAll(false)
            }}
          >
            <History aria-hidden="true" />
          </button>
          <button
            className="aegis-chat-close"
            type="button"
            aria-label="Close assistant"
            onClick={onClose}
          >
            <X aria-hidden="true" />
          </button>
        </div>
      </header>

      <div
        className="aegis-chat-body"
        ref={logRef}
        role={historyOpen ? undefined : "log"}
        aria-live={historyOpen ? undefined : "polite"}
        aria-label={historyOpen ? "Chat history" : "Assistant conversation"}
      >
        {historyOpen ? (
          <div className="aegis-chat-history">
            <div className="aegis-chat-history-head">
              <button
                type="button"
                className="aegis-chat-history-back"
                onClick={() => setHistoryOpen(false)}
              >
                <ArrowLeft aria-hidden="true" /> Back
              </button>
              <span>Chat history</span>
            </div>

            {threadsQuery.isError ? (
              <ErrorNote
                message={normalizeApiError(threadsQuery.error).message}
              />
            ) : null}
            {threadsQuery.isLoading ? (
              <p className="aegis-chat-history-note">Loading chats…</p>
            ) : null}
            {!threadsQuery.isLoading && threads.length === 0 ? (
              <p className="aegis-chat-history-note">
                No saved chats yet. Start a conversation and it will appear
                here.
              </p>
            ) : null}

            <ul className="aegis-chat-history-list">
              {threads.map((thread) => (
                <li className="aegis-chat-history-item" key={thread.id}>
                  <button
                    type="button"
                    className="aegis-chat-history-open"
                    onClick={() => openThread(thread.id)}
                  >
                    <span className="aegis-chat-history-title">
                      {thread.title || "Untitled chat"}
                    </span>
                    <span className="aegis-chat-history-meta">
                      {threadDate(thread.updated_at)} · {thread.message_count}{" "}
                      message
                      {thread.message_count === 1 ? "" : "s"}
                    </span>
                  </button>
                  {pendingDelete === thread.id ? (
                    <div
                      className="aegis-chat-history-confirm"
                      role="group"
                      aria-label={`Delete ${thread.title || "Untitled chat"}`}
                    >
                      <p>
                        Delete this chat? A chat that raised a safety concern
                        stays with Guidance.
                      </p>
                      <div>
                        <button
                          type="button"
                          disabled={deleteThread.isPending}
                          onClick={() => removeThread(thread.id)}
                        >
                          {deleteThread.isPending ? "Deleting…" : "Delete"}
                        </button>
                        <button
                          type="button"
                          onClick={() => setPendingDelete(null)}
                        >
                          Cancel
                        </button>
                      </div>
                    </div>
                  ) : (
                    <button
                      type="button"
                      className="aegis-chat-history-delete"
                      aria-label={`Delete chat: ${thread.title || "Untitled chat"}`}
                      onClick={() => setPendingDelete(thread.id)}
                    >
                      <Trash2 aria-hidden="true" />
                    </button>
                  )}
                </li>
              ))}
            </ul>

            {threads.length > 0 ? (
              <div className="aegis-chat-history-clear">
                {confirmDeleteAll ? (
                  <>
                    <p>
                      Delete all saved chats? Safety-related messages stay with
                      Guidance.
                    </p>
                    <div>
                      <button
                        type="button"
                        disabled={deleteAll.isPending}
                        onClick={removeAllThreads}
                      >
                        {deleteAll.isPending ? "Deleting…" : "Delete all"}
                      </button>
                      <button
                        type="button"
                        onClick={() => setConfirmDeleteAll(false)}
                      >
                        Cancel
                      </button>
                    </div>
                  </>
                ) : (
                  <button
                    type="button"
                    onClick={() => setConfirmDeleteAll(true)}
                  >
                    Delete all chats
                  </button>
                )}
              </div>
            ) : null}
          </div>
        ) : (
          <div className="aegis-chat-transcript">
            {transcript.length === 0 ? (
              <div className="aegis-chat-welcome">
                <AegiMascot />
              </div>
            ) : null}
            <p className="aegis-chat-session-label">
              <span /> Aegi <span />
            </p>
            <ChatBubble
              message={{
                id: "welcome",
                role: "assistant",
                text: `Hi${user.first_name?.trim() ? `, ${user.first_name.trim()}` : ""}! ${user.role === "student" || user.role === "parent" ? "I can help with grades, attendance, and learning resources. What would you like to check?" : "Need a hand finding something in AEGIS? Ask me about the tools available to you."}`,
              }}
            />
            {mustAccept ? (
              <div
                className="aegis-chat-quick-replies"
                role="group"
                aria-label="Student notice"
              >
                <p>Student notice (version {notice?.version ?? ""})</p>
                <p>{notice?.text}</p>
                <button
                  type="button"
                  disabled={acceptNotice.isPending}
                  onClick={() => void acceptNotice.mutate({})}
                >
                  {acceptNotice.isPending
                    ? "Accepting…"
                    : "I accept this notice, and I understand my messages are stored and screened."}
                </button>
                {acceptNotice.isError ? (
                  <p>{normalizeApiError(acceptNotice.error).message}</p>
                ) : null}
              </div>
            ) : null}
            {transcript.length === 0 && !mustAccept ? (
              <div className="aegis-chat-quick-replies">
                <p>Choose a question to get started</p>
                {prompts.map((prompt) => (
                  <button
                    key={prompt}
                    type="button"
                    disabled={send.isPending}
                    onClick={() => void submit(prompt)}
                  >
                    {prompt}
                  </button>
                ))}
              </div>
            ) : null}
            {threadQuery.isError ? (
              <ErrorNote
                message={normalizeApiError(threadQuery.error).message}
              />
            ) : null}
            {transcript.map((message) => (
              <ChatBubble key={message.id} message={message} />
            ))}
            {send.isPending ? (
              <div className="aegis-chat-thinking" role="status">
                <AegiMark />
                <span>Finding your answer</span>
                <span className="aegis-chat-dots" aria-hidden="true">
                  <i />
                  <i />
                  <i />
                </span>
              </div>
            ) : null}
          </div>
        )}
      </div>

      <footer className="aegis-chat-footer">
        {send.isError ? (
          <ErrorNote message={normalizeApiError(send.error).message} />
        ) : null}
        {!historyOpen ? (
          <form onSubmit={handleSubmit} className="aegis-chat-composer">
            <Label htmlFor="chatbot-message" className="sr-only">
              Message
            </Label>
            {commandOptions.length > 0 ? (
              <div
                className="aegis-chat-commands"
                role="group"
                aria-label="Chat commands"
              >
                {commandOptions.map((option) => (
                  <button
                    key={option.name}
                    type="button"
                    className="aegis-chat-command"
                    onClick={() => {
                      setDraft(
                        option.takesArgument
                          ? `/${option.name} `
                          : `/${option.name}`
                      )
                      inputRef.current?.focus()
                    }}
                  >
                    <code>/{option.name}</code>
                    <span>{option.hint}</span>
                  </button>
                ))}
              </div>
            ) : null}
            <Textarea
              ref={inputRef}
              id="chatbot-message"
              rows={2}
              value={draft}
              maxLength={MAX_MESSAGE_LENGTH}
              placeholder="Ask anything — or use /grades, /attendance, /resources"
              disabled={mustAccept}
              aria-invalid={tooLong || undefined}
              aria-describedby={
                tooLong ? "chatbot-message-error" : "chatbot-message-hint"
              }
              onChange={(event) => setDraft(event.target.value)}
              onKeyDown={(event) => {
                if (
                  event.key === "Enter" &&
                  !event.shiftKey &&
                  !event.nativeEvent.isComposing
                ) {
                  event.preventDefault()
                  void submit(draft)
                }
              }}
            />
            <div className="aegis-chat-composer-bottom">
              <span className="aegis-chat-composer-mode">
                <Sparkles aria-hidden="true" /> Aegi
              </span>
              <span id="chatbot-message-hint" className="sr-only">
                Enter to send. Shift + Enter for a new line.
              </span>
              <Button
                type="submit"
                className="aegis-chat-send"
                disabled={blank || tooLong || send.isPending || mustAccept}
                aria-label={send.isPending ? "Sending message" : "Send message"}
              >
                <ArrowUp aria-hidden="true" />
              </Button>
            </div>
            {tooLong ? (
              <p id="chatbot-message-error" role="alert">
                Message is too long.
              </p>
            ) : null}
          </form>
        ) : null}
        <div className="aegis-chat-footer-meta">
          <details className="aegis-chat-info">
            <summary>
              <Info aria-hidden="true" /> About this assistant
            </summary>
            <p>
              Chats are saved in History. Delete a chat at any time; a chat that
              raised a safety concern stays with Guidance. Everything you type
              here is screened by an automated keyword check. General questions
              and recent messages in the chat may be sent to Gemini to write the
              answer; your name and school records are not. For urgent concerns,
              contact Guidance directly.
            </p>
          </details>
          <span className="aegis-chat-footnote">
            <ShieldCheck aria-hidden="true" /> Here for your school day
          </span>
        </div>
      </footer>
    </section>
  )
}

function ChatBubble({ message }: { message: ChatMessage }) {
  const isUser = message.role === "user"

  return (
    <div
      className={`aegis-chat-message ${isUser ? "aegis-chat-message--user" : ""}`}
      data-chat-role={message.role}
    >
      {!isUser ? (
        <span className="aegis-chat-message-avatar">
          <AegiMark />
        </span>
      ) : null}
      <div className="aegis-chat-message-content">
        <span className="aegis-chat-message-label">
          {isUser ? "You" : "Aegi"}
        </span>
        <div className="aegis-chat-bubble">
          <p>{message.text}</p>
          {message.response ? (
            <ResponseDetail response={message.response} />
          ) : null}
        </div>
      </div>
    </div>
  )
}

/**
 * The structured payload the assistant returned with its reply.
 *
 * Rendered because the numbers are the point of the question — a student asking
 * "what is my average?" wants the average, not just "here is your information".
 */
function ResponseDetail({ response }: { response: ChatResponse }) {
  const grades = response.data.grade_summary
  const attendance = response.data.attendance_summary
  const resources = response.data.resources ?? []
  const plan = response.data.intervention_recommendations
  const sources = response.data.knowledge ?? []
  const flag = response.data.flag

  if (
    !grades &&
    !attendance &&
    resources.length === 0 &&
    !plan &&
    sources.length === 0 &&
    !response.escalated &&
    !flag
  ) {
    return null
  }

  return (
    <div className="aegis-chat-response space-y-2 border-t border-border/40 pt-3 text-xs">
      {grades ? (
        <p>
          {/* An absent average renders as a dash, never a 0. */}
          Average:{" "}
          {typeof grades.average === "number"
            ? `${grades.average.toFixed(2)}%`
            : "—"}
          {typeof grades.subject_count === "number"
            ? ` · ${grades.subject_count} subject(s)`
            : ""}
        </p>
      ) : null}

      {attendance ? (
        <p>
          Present: {attendance.present_days ?? "—"} · Late:{" "}
          {attendance.late_days ?? "—"} · Absent:{" "}
          {attendance.absent_days ?? "—"}
        </p>
      ) : null}

      {resources.length > 0 ? (
        <ResourceRecommendations resources={resources} />
      ) : null}

      {/*
        6.3.4. The reply already lists the strategies; this is the same plan in
        structured form, so a counselor can read the pattern each step answers.
        It is a proposal — nothing here is saved.
      */}
      {plan && (plan.strategies?.length ?? 0) > 0 ? (
        <InterventionPlanDetail plan={plan} />
      ) : null}

      {sources.length > 0 ? (
        <div className="aegis-chat-sources space-y-0.5">
          <p className="text-muted-foreground">Answered from:</p>
          <ul className="space-y-0.5">
            {sources.map((source, index) => (
              <li key={source.chunk_id ?? `${source.title}-${index}`}>
                {source.source_url ? (
                  <a
                    href={source.source_url}
                    target="_blank"
                    rel="noreferrer"
                    className="underline"
                  >
                    {source.source_label || source.title || "School document"}
                  </a>
                ) : (
                  source.source_label || source.title || "School document"
                )}
              </li>
            ))}
          </ul>
        </div>
      ) : null}

      {/*
        A flag means a guidance counselor has been told. Saying so is
        important: the reply text is a template, and only this fact tells the
        user that something was actually done.
      */}
      {flag ? (
        <p className="flex items-center gap-1 font-medium">
          <ShieldAlert aria-hidden="true" />A guidance counselor has been
          notified.
        </p>
      ) : response.escalated ? (
        <Badge variant="destructive">Notified Guidance</Badge>
      ) : null}
    </div>
  )
}

/**
 * The guidance chatbot's per-student plan. Steps open a prefilled intervention
 * form, and the profile link opens the full record.
 */
function InterventionPlanDetail({
  plan,
}: {
  plan: InterventionRecommendations
}) {
  const name = plan.student?.name ?? "this student"
  const studentId = plan.student?.id
  const profileUrl = studentId
    ? `/app/students/${encodeURIComponent(studentId)}`
    : null
  const planUrl = studentId
    ? `/app/interventions?student=${encodeURIComponent(studentId)}`
    : null

  return (
    <div className="aegis-chat-intervention space-y-1">
      <p className="font-medium">Intervention plan for {name}</p>
      {plan.goal ? (
        <p>
          <span className="font-medium">Goal:</span> {plan.goal}
        </p>
      ) : null}
      {(plan.patterns?.length ?? 0) > 0 ? (
        <p className="text-muted-foreground">
          Patterns:{" "}
          {plan.patterns?.map((pattern) => pattern.detail).join("; ")}
        </p>
      ) : null}
      <ol className="list-decimal space-y-1 pl-4">
        {plan.strategies?.map((strategy, index) => {
          const logistics = [strategy.owner, strategy.timeframe]
            .filter(Boolean)
            .join(" · ")
          const body = (
            <>
              <span className="font-medium">{strategy.title}</span>
              {strategy.reason ? (
                <span className="text-muted-foreground">
                  {" "}
                  — {strategy.reason}
                </span>
              ) : null}
              {logistics ? (
                <span className="block text-muted-foreground">
                  {logistics}
                </span>
              ) : null}
            </>
          )
          return (
            <li key={`${strategy.title}-${index}`}>
              {planUrl ? (
                <a
                  href={planUrl}
                  className="block rounded hover:underline focus-visible:underline"
                >
                  {body}
                </a>
              ) : (
                body
              )}
            </li>
          )
        })}
      </ol>
      {profileUrl || planUrl ? (
        <div className="flex flex-wrap gap-3 pt-1">
          {profileUrl ? (
            <a href={profileUrl} className="underline">
              View student profile
            </a>
          ) : null}
          {planUrl ? (
            <a href={planUrl} className="underline">
              Open intervention plan
            </a>
          ) : null}
        </div>
      ) : null}
    </div>
  )
}

const RESOURCE_TYPE_LABELS: Record<string, string> = {
  study_activity: "Study activity",
  learning_resource: "Learning resource",
  learning_strategy: "Learning strategy",
}

function groupResources(resources: readonly LearningResource[]) {
  const groups = new Map<string, LearningResource[]>()
  for (const resource of resources) {
    const subject = resource.subject?.trim() || "General"
    const group = groups.get(subject)
    if (group) group.push(resource)
    else groups.set(subject, [resource])
  }
  return [...groups.entries()]
}

function safeResourceUrl(value?: string | null): string | null {
  const url = value?.trim()
  if (!url || !/^https?:\/\//i.test(url)) return null
  return url
}

/**
 * Resource recommendations grouped by subject. Each card links to the resource
 * when it has a public URL and keeps a separate control for the description and
 * topic, so a student can open one specific resource per subject without a
 * wall of text.
 */
function ResourceRecommendations({
  resources,
}: {
  resources: readonly LearningResource[]
}) {
  const [openKey, setOpenKey] = useState<string | null>(null)
  const groups = groupResources(resources)

  return (
    <div className="aegis-chat-resources">
      <p className="aegis-chat-resources-heading">
        <BookOpen aria-hidden="true" />
        Recommended resources
      </p>
      {groups.map(([subject, items]) => (
        <section
          key={subject}
          className="aegis-chat-resource-group"
          aria-label={`${subject} resources`}
        >
          <h4 className="aegis-chat-resource-subject">{subject}</h4>
          <ul className="aegis-chat-resource-list">
            {items.map((resource, index) => {
              const key =
                resource.learning_item_id ??
                resource.id ??
                `${resource.title}-${index}`
              const isOpen = openKey === key
              const title = resource.title ?? "Untitled resource"
              const typeLabel =
                resource.item_type &&
                (RESOURCE_TYPE_LABELS[resource.item_type] ?? resource.item_type)
              const url = safeResourceUrl(resource.url)
              const toggleDetails = () =>
                setOpenKey(isOpen ? null : key)
              const summary = (
                <span className="aegis-chat-resource-copy">
                  <span className="aegis-chat-resource-title-row">
                    <span className="aegis-chat-resource-title">{title}</span>
                    {typeLabel ? (
                      <span className="aegis-chat-resource-type">
                        {typeLabel}
                      </span>
                    ) : null}
                  </span>
                  {resource.reason ? (
                    <span className="aegis-chat-resource-reason">
                      {resource.reason}
                    </span>
                  ) : null}
                </span>
              )
              return (
                <li key={key} className="aegis-chat-resource">
                  <div className="aegis-chat-resource-row">
                    {url ? (
                      <a
                        href={url}
                        target="_blank"
                        rel="noopener noreferrer"
                        className="aegis-chat-resource-button aegis-chat-resource-link"
                      >
                        {summary}
                        <ExternalLink
                          aria-hidden="true"
                          className="aegis-chat-resource-open"
                        />
                      </a>
                    ) : (
                      <button
                        type="button"
                        className="aegis-chat-resource-button"
                        aria-expanded={isOpen}
                        onClick={toggleDetails}
                      >
                        {summary}
                        <ChevronDown
                          aria-hidden="true"
                          className="aegis-chat-resource-chevron"
                        />
                      </button>
                    )}
                    {url ? (
                      <button
                        type="button"
                        className="aegis-chat-resource-toggle"
                        aria-label={`Details for ${title}`}
                        aria-expanded={isOpen}
                        onClick={toggleDetails}
                      >
                        <ChevronDown
                          aria-hidden="true"
                          className="aegis-chat-resource-chevron"
                        />
                      </button>
                    ) : null}
                  </div>
                  {isOpen ? (
                    <div className="aegis-chat-resource-detail">
                      {resource.topic ? (
                        <p>
                          <span className="font-medium">Topic:</span>{" "}
                          {resource.topic}
                        </p>
                      ) : null}
                      <p>
                        {resource.description ||
                          "No description is attached to this resource yet. Ask your teacher for the activity details."}
                      </p>
                    </div>
                  ) : null}
                </li>
              )
            })}
          </ul>
        </section>
      ))}
    </div>
  )
}
