"use client"

import { usePathname } from "next/navigation"

import DashboardShell from "@/components/dashboard/DashboardShell"

export default function DashboardLayout({ children }: { children: React.ReactNode }) {
  const pathname = usePathname()

  if (pathname === "/") {
    return <>{children}</>
  }

  return <DashboardShell>{children}</DashboardShell>
}
