"use client"

import React, { useState } from "react"
import { useRouter } from "next/navigation"
import { ArrowRight, Building2, ShieldCheck, Stethoscope, UserPlus } from "lucide-react"

import { Button } from "@/components/watermelon/Button"
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from "@/components/watermelon/Card"
import { Input } from "@/components/watermelon/Input"
import { createClient } from "@/lib/supabase/client"

type RegistrationForm = {
  fullName: string
  email: string
  hospital: string
  specialty: string
  password: string
}

const INITIAL_FORM: RegistrationForm = {
  fullName: "",
  email: "",
  hospital: "",
  specialty: "",
  password: "",
}

export default function StartPage() {
  const router = useRouter()
  const supabase = createClient()
  const [isGoogleLoading, setIsGoogleLoading] = useState(false)
  const [isRegistering, setIsRegistering] = useState(false)
  const [error, setError] = useState<string | null>(null)
  const [success, setSuccess] = useState<string | null>(null)
  const [form, setForm] = useState<RegistrationForm>(INITIAL_FORM)

  const handleGoogleSignIn = async () => {
    setError(null)
    setSuccess(null)
    setIsGoogleLoading(true)

    const { error: signInError } = await supabase.auth.signInWithOAuth({
      provider: "google",
      options: {
        redirectTo: `${window.location.origin}/auth/callback?next=${encodeURIComponent("/dashboard")}`,
      },
    })

    if (signInError) {
      setError(signInError.message)
      setIsGoogleLoading(false)
    }
  }

  const handleManualRegistration = async () => {
    if (!form.fullName.trim() || !form.email.trim() || !form.hospital.trim() || !form.specialty.trim() || !form.password) {
      setError("Please complete every field before creating your account.")
      return
    }

    setError(null)
    setSuccess(null)
    setIsRegistering(true)

    try {
      const { data, error: signUpError } = await supabase.auth.signUp({
        email: form.email.trim(),
        password: form.password,
        options: {
          emailRedirectTo: `${window.location.origin}/auth/callback?next=${encodeURIComponent("/dashboard")}`,
          data: {
            full_name: form.fullName.trim(),
            hospital_name: form.hospital.trim(),
            medical_specialty: form.specialty.trim(),
          },
        },
      })

      if (signUpError) {
        throw signUpError
      }

      const session = data.session
      const user = data.user
      const identities = user?.identities || []

      if (session?.access_token && user?.id) {
        const { error: doctorError } = await supabase.from("doctors").upsert({
          id: user.id,
          name: form.fullName.trim(),
          email: form.email.trim(),
          hospital_name: form.hospital.trim(),
          medical_specialty: form.specialty.trim(),
        })

        if (doctorError) {
          throw doctorError
        }

        setForm(INITIAL_FORM)
        router.replace("/settings")
        return
      }

      if (user?.id && identities.length === 0) {
        setError("This email already appears to be registered. Try signing in instead. If you expected a new verification email, check Supabase Auth email delivery settings.")
        return
      }

      setForm(INITIAL_FORM)
      setSuccess("Account created. A verification email was requested. If it does not arrive, check spam and verify Supabase Auth email delivery settings.")
    } catch (registrationError) {
      setError(registrationError instanceof Error ? registrationError.message : "Registration failed.")
    } finally {
      setIsRegistering(false)
    }
  }

  return (
    <div className="min-h-screen bg-[radial-gradient(circle_at_top,_rgba(86,124,128,0.18),_transparent_34%),linear-gradient(180deg,_#f7f3ea_0%,_#efe8db_100%)] px-4 py-8">
      <div className="mx-auto grid min-h-[calc(100vh-4rem)] max-w-6xl items-center gap-8 lg:grid-cols-[1.1fr_0.9fr]">
        <div className="space-y-6">
          <div className="inline-flex items-center gap-3 rounded-full border border-teal/20 bg-white/70 px-4 py-2 text-sm text-navy shadow-soft">
            <span className="flex h-8 w-8 items-center justify-center rounded-full bg-navy text-white">
              <Stethoscope className="h-4 w-4" />
            </span>
            Secure clinical documentation with live voice workflows
          </div>

          <div className="space-y-4">
            <h1 className="font-heading text-5xl font-bold leading-tight text-navy md:text-6xl">
              ClinicalScribe for connected patient intake and voice-first charting.
            </h1>
            <p className="max-w-2xl text-lg leading-8 text-navy/70">
              Start with Google or create a manual doctor account, complete the one-time profile setup, then move
              straight into voice enrollment and the live patient queue.
            </p>
          </div>

          <div className="grid gap-4 sm:grid-cols-2">
            <div className="rounded-3xl border border-white/60 bg-white/80 p-5 shadow-soft">
              <ShieldCheck className="h-8 w-8 text-teal" />
              <h2 className="mt-4 font-heading text-xl font-semibold text-navy">Supabase Auth</h2>
              <p className="mt-2 text-sm leading-6 text-navy/65">
                Google OAuth and secure session cookies keep the doctor identity aligned across Next.js and FastAPI.
              </p>
            </div>
            <div className="rounded-3xl border border-white/60 bg-white/80 p-5 shadow-soft">
              <Building2 className="h-8 w-8 text-teal" />
              <h2 className="mt-4 font-heading text-xl font-semibold text-navy">One-Time Onboarding</h2>
              <p className="mt-2 text-sm leading-6 text-navy/65">
                Hospital, specialty, and voiceprint flow into the doctor profile before the dashboard opens.
              </p>
            </div>
          </div>
        </div>

        <div className="space-y-6">
          <Card className="border-none bg-white/95 shadow-soft backdrop-blur">
            <CardHeader className="space-y-4">
              <div className="flex h-14 w-14 items-center justify-center rounded-2xl bg-navy text-white shadow-soft">
                <Stethoscope className="h-7 w-7" />
              </div>
              <div>
                <CardTitle className="font-heading text-3xl font-bold text-navy">Start Your Session</CardTitle>
                <CardDescription className="mt-2 text-base text-navy/65">
                  Continue with Google or create a manual doctor profile tied to your Supabase workspace.
                </CardDescription>
              </div>
            </CardHeader>
            <CardContent className="space-y-4">
              <Button
                className="h-12 w-full gap-2 bg-navy text-base hover:bg-navy/90"
                disabled={isGoogleLoading}
                onClick={handleGoogleSignIn}
              >
                <span>{isGoogleLoading ? "Redirecting..." : "Continue with Google"}</span>
                <ArrowRight className="h-4 w-4" />
              </Button>

              <div className="flex items-center gap-3 text-xs uppercase tracking-[0.3em] text-navy/35">
                <span className="h-px flex-1 bg-navy/10" />
                or create manually
                <span className="h-px flex-1 bg-navy/10" />
              </div>

              <div className="grid gap-4">
                <Input
                  onChange={(event) => setForm((current) => ({ ...current, fullName: event.target.value }))}
                  placeholder="Full Name"
                  value={form.fullName}
                />
                <Input
                  onChange={(event) => setForm((current) => ({ ...current, email: event.target.value }))}
                  placeholder="Email"
                  type="email"
                  value={form.email}
                />
                <div className="grid gap-4 sm:grid-cols-2">
                  <Input
                    onChange={(event) => setForm((current) => ({ ...current, hospital: event.target.value }))}
                    placeholder="Hospital"
                    value={form.hospital}
                  />
                  <Input
                    onChange={(event) => setForm((current) => ({ ...current, specialty: event.target.value }))}
                    placeholder="Specialty"
                    value={form.specialty}
                  />
                </div>
                <Input
                  onChange={(event) => setForm((current) => ({ ...current, password: event.target.value }))}
                  placeholder="Password"
                  type="password"
                  value={form.password}
                />
              </div>

              <Button
                className="h-12 w-full gap-2 bg-teal text-base text-white hover:bg-teal/90"
                disabled={isRegistering}
                onClick={handleManualRegistration}
              >
                <UserPlus className="h-4 w-4" />
                <span>{isRegistering ? "Creating Account..." : "Create Doctor Account"}</span>
              </Button>

              {error ? <div className="rounded-xl border border-red-200 bg-red-50 px-4 py-3 text-sm text-red-700">{error}</div> : null}
              {success ? <div className="rounded-xl border border-emerald-200 bg-emerald-50 px-4 py-3 text-sm text-emerald-700">{success}</div> : null}
            </CardContent>
          </Card>
        </div>
      </div>
    </div>
  )
}
