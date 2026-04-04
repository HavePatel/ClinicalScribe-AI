"use client"

export const dynamic = "force-dynamic"

import React, { useEffect, useMemo, useState } from "react"

import { useAuth } from "@/components/providers/supabase-auth-provider"
import { Card, CardContent } from "@/components/watermelon/Card"
import { authorizedJsonFetch } from "@/lib/backend"

type DoctorProfile = {
  doctor_id?: string
  name?: string | null
  email?: string | null
  hospital_name?: string | null
  medical_specialty?: string | null
}

export default function ProfilePage() {
  const { session, user } = useAuth()
  const [doctorProfile, setDoctorProfile] = useState<DoctorProfile | null>(null)

  useEffect(() => {
    if (!session?.access_token) {
      return
    }

    authorizedJsonFetch<DoctorProfile>(session.access_token, "/doctors/me")
      .then(setDoctorProfile)
      .catch(() => setDoctorProfile(null))
  }, [session?.access_token])

  const doctorName = useMemo(() => {
    return doctorProfile?.name || user?.user_metadata?.full_name || user?.user_metadata?.name || "Doctor"
  }, [doctorProfile?.name, user?.user_metadata])

  return (
    <div className="mx-auto max-w-3xl space-y-6">
      <Card className="border-none bg-white shadow-soft">
        <CardContent className="space-y-5 p-8 text-navy">
          <div>
            <h1 className="font-heading text-3xl font-bold">Doctor Profile</h1>
            <p className="mt-2 text-navy/60">This header is sourced from your authenticated Supabase session and persisted doctor profile.</p>
          </div>
          <div className="grid grid-cols-1 gap-4 md:grid-cols-2">
            <div className="rounded-xl bg-beige/60 p-4">
              <p className="text-xs font-medium uppercase tracking-wide text-navy/50">Name</p>
              <p className="mt-2 text-lg font-semibold">{doctorName}</p>
            </div>
            <div className="rounded-xl bg-beige/60 p-4">
              <p className="text-xs font-medium uppercase tracking-wide text-navy/50">Email</p>
              <p className="mt-2 text-lg font-semibold">{doctorProfile?.email || user?.email || "Not available"}</p>
            </div>
            <div className="rounded-xl bg-beige/60 p-4">
              <p className="text-xs font-medium uppercase tracking-wide text-navy/50">Hospital</p>
              <p className="mt-2 text-lg font-semibold">{doctorProfile?.hospital_name || "Not set"}</p>
            </div>
            <div className="rounded-xl bg-beige/60 p-4">
              <p className="text-xs font-medium uppercase tracking-wide text-navy/50">Specialty</p>
              <p className="mt-2 text-lg font-semibold">{doctorProfile?.medical_specialty || "Not set"}</p>
            </div>
          </div>
        </CardContent>
      </Card>
    </div>
  )
}
