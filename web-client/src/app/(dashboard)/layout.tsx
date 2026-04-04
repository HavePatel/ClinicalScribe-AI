"use client"

import { Suspense } from "react"
import { usePathname } from "next/navigation"

import DashboardShell from "@/components/dashboard/DashboardShell"

export default function DashboardLayout({ children }: { children: React.ReactNode }) {
  const pathname = usePathname()

  if (pathname === "/") {
    return <>{children}</>
  }

  return (
    <Suspense fallback={<div>Loading...</div>}>
      <DashboardShell>{children}</DashboardShell>
    </Suspense>
  )
}
