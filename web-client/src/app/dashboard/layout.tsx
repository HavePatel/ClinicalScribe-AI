import { Suspense } from "react"

import DashboardShell from "@/components/dashboard/DashboardShell"

export default function DashboardLayout({ children }: { children: React.ReactNode }) {
  return (
    <Suspense fallback={<div>Loading...</div>}>
      <DashboardShell>{children}</DashboardShell>
    </Suspense>
  )
}
