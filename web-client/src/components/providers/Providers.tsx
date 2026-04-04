"use client"

import React from "react"

import { SupabaseAuthProvider } from "@/components/providers/supabase-auth-provider"
import { ThemeProvider } from "@/components/providers/theme-provider"
import { ToastProvider } from "@/components/ui/toast"

export function Providers({ children }: { children: React.ReactNode }) {
  return (
    <ThemeProvider>
      <SupabaseAuthProvider>
        <ToastProvider>{children}</ToastProvider>
      </SupabaseAuthProvider>
    </ThemeProvider>
  )
}
