import { useState, type ComponentProps } from "react"
import { Eye, EyeOff } from "lucide-react"

import { Input } from "@/components/ui/input"
import { cn } from "@/lib/utils"

/**
 * A password control with a show/hide toggle.
 *
 * Typing a password blind is how people lock themselves out of their own
 * account: a mistyped character is invisible until the sign-in fails. Every
 * password field offers the reveal, and this is the one place it is built, so a
 * new field cannot quietly ship without it.
 *
 * `Input`'s own props pass straight through, so this is a drop-in where a raw
 * `<Input type="password">` sat. The toggle is `type="button"` — a bare button
 * inside a form submits it — and `aria-pressed` carries the state.
 */
export function PasswordInput({
  className,
  disabled,
  ...props
}: ComponentProps<typeof Input>) {
  const [visible, setVisible] = useState(false)

  return (
    <div className="relative">
      <Input
        {...props}
        type={visible ? "text" : "password"}
        disabled={disabled}
        // Room for the toggle so a long value never sits under it. The
        // `::-ms-*` variants hide the browser's own reveal and clear buttons
        // (Edge/IE draw them over ours), the same suppression the recovery
        // page's stylesheet makes.
        className={cn(
          "pr-9 [&::-ms-clear]:hidden [&::-ms-reveal]:hidden",
          className
        )}
      />
      <button
        type="button"
        aria-label={visible ? "Hide password" : "Show password"}
        aria-pressed={visible}
        disabled={disabled}
        onClick={() => setVisible((value) => !value)}
        className="absolute inset-y-0 right-0 flex w-9 items-center justify-center rounded-r-sm text-muted-foreground transition-colors hover:text-foreground focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring disabled:pointer-events-none disabled:opacity-50"
      >
        {visible ? (
          <EyeOff aria-hidden="true" className="size-4" />
        ) : (
          <Eye aria-hidden="true" className="size-4" />
        )}
      </button>
    </div>
  )
}
