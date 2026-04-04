import { Suspense } from "react"

import CommandCenterPage from "@/components/dashboard/CommandCenterPage"

export const dynamic = "force-dynamic"

export default function DashboardPage() {
  return (
    <Suspense fallback={<div>Loading...</div>}>
      <CommandCenterPage />
    </Suspense>
  )
}
