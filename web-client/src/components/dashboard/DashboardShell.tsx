"use client"

import React, { useEffect, useMemo, useState } from "react"
import Link from "next/link"
import { usePathname, useRouter, useSearchParams } from "next/navigation"
import { Bell, ChevronDown, LayoutDashboard, LogOut, Search, Settings, Users } from "lucide-react"

import { useAuth } from "@/components/providers/supabase-auth-provider"
import { authorizedJsonFetch } from "@/lib/backend"

type DoctorProfile = {
  doctor_id?: string
  name?: string | null
  email?: string | null
  hospital_name?: string | null
  medical_specialty?: string | null
}

export default function DashboardShell({ children }: { children: React.ReactNode }) {
  const pathname = usePathname()
  const router = useRouter()
  const searchParams = useSearchParams()
  const { session, user, signOut } = useAuth()
  const [doctorProfile, setDoctorProfile] = useState<DoctorProfile | null>(null)
  const [globalSearch, setGlobalSearch] = useState("")

  const navItems = [
    { name: "Command Center", href: "/dashboard", icon: LayoutDashboard },
    { name: "Patients", href: "/patients", icon: Users },
    { name: "Settings", href: "/settings", icon: Settings },
  ]

  useEffect(() => {
    const token = session?.access_token
    if (!token) {
      return
    }

    authorizedJsonFetch<DoctorProfile>(token, "/doctors/me")
      .then(setDoctorProfile)
      .catch(() => setDoctorProfile(null))
  }, [session?.access_token])

  useEffect(() => {
    setGlobalSearch(searchParams.get("q") || "")
  }, [searchParams])

  const doctorName = useMemo(() => {
    return (
      doctorProfile?.name ||
      user?.user_metadata?.full_name ||
      user?.user_metadata?.name ||
      user?.email ||
      "Doctor"
    )
  }, [doctorProfile?.name, user?.email, user?.user_metadata])

  const doctorInitials = doctorName
    .split(" ")
    .filter(Boolean)
    .slice(0, 2)
    .map((part: string) => part[0]?.toUpperCase() ?? "")
    .join("") || "DR"

  const handleSignOut = async () => {
    await signOut()
    router.replace("/")
  }

  const submitGlobalSearch = () => {
    const normalized = globalSearch.trim()
    const nextParams = new URLSearchParams(searchParams.toString())
    if (normalized) {
      nextParams.set("q", normalized)
    } else {
      nextParams.delete("q")
    }
    router.push(`/dashboard${nextParams.toString() ? `?${nextParams.toString()}` : ""}`)
  }

  return (
    <div className="flex h-screen bg-beige/30">
      <aside className="flex w-64 flex-col bg-navy text-white shadow-soft">
        <div className="flex items-center gap-3 border-b border-white/10 p-6">
          <div className="flex h-8 w-8 items-center justify-center rounded-md bg-teal font-bold text-white">CS</div>
          <span className="shrink-0 font-heading text-lg font-semibold tracking-wide">ClinicalScribe</span>
        </div>

        <nav className="flex-1 space-y-2 p-4">
          {navItems.map((item) => {
            const isActive = pathname === item.href
            return (
              <Link
                key={item.href}
                href={item.href}
                className={`flex items-center gap-3 rounded-lg px-4 py-3 transition-colors ${
                  isActive ? "bg-teal text-white shadow-soft" : "text-white/70 hover:bg-white/5 hover:text-white"
                }`}
              >
                <item.icon className="h-5 w-5" />
                <span className="text-sm font-medium">{item.name}</span>
              </Link>
            )
          })}
        </nav>

        <div className="border-t border-white/10 p-4">
          <button
            className="flex w-full items-center gap-3 rounded-lg px-4 py-3 text-left text-white/70 transition-colors hover:bg-red-500/10 hover:text-red-300"
            onClick={handleSignOut}
            type="button"
          >
            <LogOut className="h-5 w-5" />
            <span className="text-sm font-medium">Log Out</span>
          </button>
        </div>
      </aside>

      <div className="relative flex h-full flex-1 flex-col overflow-hidden">
        <header className="relative z-10 flex h-16 shrink-0 items-center justify-between border-b border-teal/10 bg-white px-8 shadow-sm">
          <div className="flex items-center gap-4 text-navy">
            <div className="relative">
              <Search className="absolute left-3 top-1/2 h-4 w-4 -translate-y-1/2 text-navy/40" />
              <input
                type="text"
                placeholder="Global Search..."
                value={globalSearch}
                onChange={(event) => setGlobalSearch(event.target.value)}
                onKeyDown={(event) => {
                  if (event.key === "Enter") {
                    submitGlobalSearch()
                  }
                }}
                className="w-64 rounded-full border-none bg-beige/50 py-2 pl-9 pr-4 text-sm focus:outline-none focus:ring-2 focus:ring-teal/50"
              />
            </div>
            <button className="rounded-full bg-teal px-4 py-2 text-sm font-medium text-white hover:bg-teal/90" onClick={submitGlobalSearch} type="button">
              Search
            </button>
          </div>

          <div className="flex items-center gap-6">
            <button className="relative text-navy/60 transition-colors hover:text-navy" type="button">
              <Bell className="h-5 w-5" />
              <span className="absolute -right-1 -top-1 h-2 w-2 rounded-full border border-white bg-red-400"></span>
            </button>
            <div className="group flex cursor-pointer items-center gap-3 border-l border-teal/10 pl-6">
              <div className="text-right">
                <p className="font-heading text-sm font-semibold text-navy transition-colors group-hover:text-teal">
                  {doctorName}
                </p>
                <p className="text-xs text-navy/60">{doctorProfile?.email || user?.email || "Authenticated doctor"}</p>
              </div>
              <div className="flex h-10 w-10 items-center justify-center rounded-full bg-sky-blue/30 font-bold text-teal">
                {doctorInitials}
              </div>
              <ChevronDown className="h-4 w-4 text-navy/40 group-hover:text-navy" />
            </div>
          </div>
        </header>

        <main className="relative z-0 flex-1 overflow-auto p-4 md:p-8">
          <div className="mx-auto w-full max-w-7xl">{children}</div>
        </main>
      </div>
    </div>
  )
}

