"use client"

import React, { useEffect, useState } from "react"
import { useRouter } from "next/navigation"
import { Building2, Stethoscope } from "lucide-react"

import { useAuth } from "@/components/providers/supabase-auth-provider"
import { Button } from "@/components/watermelon/Button"
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from "@/components/watermelon/Card"
import { Input } from "@/components/watermelon/Input"
import { authorizedJsonFetch } from "@/lib/backend"

type DoctorProfile = {
  doctor_id?: string
  name?: string | null
  hospital_name?: string | null
  medical_specialty?: string | null
}

export default function WelcomePage() {
  const router = useRouter()
  const { session, user } = useAuth()
  const [hospitalName, setHospitalName] = useState("")
  const [medicalSpecialty, setMedicalSpecialty] = useState("")
  const [isSaving, setIsSaving] = useState(false)
  const [error, setError] = useState<string | null>(null)

  useEffect(() => {
    if (!session?.access_token) {
      return
    }

    authorizedJsonFetch<DoctorProfile>(session.access_token, "/doctors/me")
      .then((profile) => {
        setHospitalName(profile.hospital_name || "")
        setMedicalSpecialty(profile.medical_specialty || "")
      })
      .catch(() => undefined)
  }, [session?.access_token])

  const handleSave = async () => {
    if (!session?.access_token) {
      return
    }

    setIsSaving(true)
    setError(null)
    try {
      await authorizedJsonFetch(session.access_token, "/doctors/me", {
        method: "PUT",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          name: user?.user_metadata?.full_name || user?.user_metadata?.name || user?.email,
          hospital_name: hospitalName,
          medical_specialty: medicalSpecialty,
        }),
      })
      router.push("/settings")
    } catch (saveError) {
      setError(saveError instanceof Error ? saveError.message : "Profile could not be saved.")
    } finally {
      setIsSaving(false)
    }
  }

  return (
    <div className="flex min-h-screen items-center justify-center bg-[radial-gradient(circle_at_top,_rgba(86,124,128,0.18),_transparent_38%),linear-gradient(180deg,_#f6f1e8_0%,_#efe9de_100%)] p-4">
      <Card className="w-full max-w-lg border-none bg-white shadow-soft">
        <CardHeader className="space-y-4 text-center">
          <div className="mx-auto flex h-16 w-16 items-center justify-center rounded-2xl bg-navy text-white">
            <Building2 className="h-8 w-8" />
          </div>
          <div>
            <CardTitle className="font-heading text-3xl font-bold text-navy">Welcome</CardTitle>
            <CardDescription className="text-base text-navy/65">
              Finish your clinic branding once, then we will move you into settings.
            </CardDescription>
          </div>
        </CardHeader>
        <CardContent className="space-y-5">
          <div className="space-y-2">
            <label className="text-sm font-medium text-navy">Hospital Name</label>
            <Input value={hospitalName} onChange={(event) => setHospitalName(event.target.value)} placeholder="Apollo Hospital" />
          </div>
          <div className="space-y-2">
            <label className="text-sm font-medium text-navy">Medical Specialty</label>
            <Input value={medicalSpecialty} onChange={(event) => setMedicalSpecialty(event.target.value)} placeholder="Internal Medicine" />
          </div>
          {error ? <div className="rounded-lg border border-red-200 bg-red-50 px-4 py-3 text-sm text-red-700">{error}</div> : null}
          <Button
            className="h-12 w-full gap-2 bg-teal text-white hover:bg-teal/90"
            disabled={isSaving || !hospitalName.trim() || !medicalSpecialty.trim()}
            onClick={handleSave}
          >
            <Stethoscope className="h-4 w-4" />
            <span>{isSaving ? "Saving..." : "Continue To Enrollment"}</span>
          </Button>
        </CardContent>
      </Card>
    </div>
  )
}
