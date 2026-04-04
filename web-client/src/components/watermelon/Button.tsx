import * as React from "react"
import { Slot } from "@radix-ui/react-slot"

export interface ButtonProps
  extends React.ButtonHTMLAttributes<HTMLButtonElement> {
  asChild?: boolean
  variant?: "solid" | "outline" | "ghost" | "morphing" | "shimmer"
  size?: "default" | "sm" | "lg" | "icon"
}

const Button = React.forwardRef<HTMLButtonElement, ButtonProps>(
  ({ className = "", variant = "solid", size = "default", asChild = false, ...props }, ref) => {
    const Comp = asChild ? Slot : "button"

    let variantClasses = "bg-navy text-white hover:bg-navy/90"
    if (variant === "outline") variantClasses = "border border-navy text-navy hover:bg-navy/5"
    if (variant === "ghost") variantClasses = "hover:bg-navy/5 text-navy"
    if (variant === "morphing") variantClasses = "bg-teal text-white hover:bg-teal/90 transition-all duration-300 rounded-full"
    if (variant === "shimmer") variantClasses = "bg-sky-blue text-navy font-medium relative overflow-hidden before:absolute before:inset-0 before:-translate-x-full before:animate-[shimmer_2s_infinite] before:bg-gradient-to-r before:from-transparent before:via-white/50 before:to-transparent"

    let sizeClasses = "h-10 px-4 py-2"
    if (size === "sm") sizeClasses = "h-9 rounded-md px-3"
    if (size === "lg") sizeClasses = "h-11 rounded-md px-8"
    if (size === "icon") sizeClasses = "h-10 w-10"

    const baseClasses = "inline-flex items-center justify-center whitespace-nowrap rounded-lg font-medium ring-offset-background transition-colors focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring focus-visible:ring-offset-2 disabled:pointer-events-none disabled:opacity-50"

    return (
      <Comp
        className={`${baseClasses} ${variantClasses} ${sizeClasses} ${className}`}
        ref={ref}
        {...props}
      />
    )
  }
)
Button.displayName = "Button"

export { Button }
