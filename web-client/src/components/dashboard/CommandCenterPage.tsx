"use client"

import { createBrowserClient } from "@supabase/ssr"
import React, { useCallback, useEffect, useMemo, useState } from "react"
import { useRouter, useSearchParams } from "next/navigation"
import { Activity, CalendarCheck, Clock3, FileText, Plus, Search, ShieldCheck, UserCircle } from "lucide-react"

import { useAuth } from "@/components/providers/supabase-auth-provider"
import { useToast } from "@/components/ui/toast"
import { Dialog } from "@/components/watermelon/Dialog"
import { Input } from "@/components/watermelon/Input"
import { Button } from "@/components/watermelon/Button"
import { Card, CardContent } from "@/components/watermelon/Card"
import { ShimmerButton } from "@/components/ui/shimmer-button"
import { MinimalCarousel, CarouselCard } from "@/components/ui/minimal-carousel"
import { authorizedJsonFetch } from "@/lib/backend"
import { publicEnv } from "@/lib/env"
import { mapBackendPatient, type BackendPatient, type Patient, useMedicalStore } from "@/store/useMedicalStore"

type ActiveQueueVisit = {
  id: string
  patient_id?: string | null
  status?: string | null
  created_at?: string | null
  patient?: BackendPatient | null
}

const INITIAL_NEW_PATIENT = { name: "", age: "", gender: "", phone: "" }

export default function CommandCenterPage() {
  const router = useRouter()
  const searchParams = useSearchParams()
  const supabase = useMemo(
    () =>
      createBrowserClient(
        process.env.NEXT_PUBLIC_SUPABASE_URL!,
        process.env.NEXT_PUBLIC_SUPABASE_ANON_KEY!,
      ),
    [],
  )
  const { session } = useAuth()
  const { toast } = useToast()
  const { setPatients, setCurrentPatient } = useMedicalStore()

  const [searchQuery, setSearchQuery] = useState(searchParams.get("q") || "")
  const [patients, setPatientRows] = useState<Patient[]>([])
  const [activeQueue, setActiveQueue] = useState<Array<ActiveQueueVisit & { mappedPatient: Patient }>>([])
  const [isAddOpen, setIsAddOpen] = useState(false)
  const [isSaving, setIsSaving] = useState(false)
  const [loadError, setLoadError] = useState<string | null>(null)
  const [admissionMode, setAdmissionMode] = useState<"new" | "returning">("new")
  const [newPatient, setNewPatient] = useState(INITIAL_NEW_PATIENT)
  const [returningPatientId, setReturningPatientId] = useState("")
  const [searchResults, setSearchResults] = useState<BackendPatient[]>([])
  const [selectedReturningPatient, setSelectedReturningPatient] = useState<BackendPatient | null>(null)

  useEffect(() => {
    setSearchQuery(searchParams.get("q") || "")
  }, [searchParams])

  const loadQueueAndRoster = useCallback(async () => {
    if (!session?.access_token) {
      setPatients([])
      setPatientRows([])
      setActiveQueue([])
      return
    }

    try {
      const [rosterRows, queueRows] = await Promise.all([
        authorizedJsonFetch<BackendPatient[]>(session.access_token, "/patients"),
        authorizedJsonFetch<ActiveQueueVisit[]>(session.access_token, "/queue"),
      ])

      const mappedRoster = (rosterRows || []).map(mapBackendPatient)
      const enrichedQueue = (queueRows || [])
        .map((visit) => {
          const patientRow = visit.patient || null
          if (!patientRow?.id) {
            return null
          }
          return {
            ...visit,
            mappedPatient: mapBackendPatient(patientRow),
          }
        })
        .filter((visit): visit is ActiveQueueVisit & { mappedPatient: Patient } => Boolean(visit))

      setPatients(mappedRoster)
      setPatientRows(mappedRoster)
      setActiveQueue(enrichedQueue)
      setLoadError(null)
    } catch (error) {
      console.error("Failed to load dashboard queue:", error)
      setPatients([])
      setPatientRows([])
      setActiveQueue([])
      setLoadError(error instanceof Error ? error.message : "Dashboard data could not be loaded.")
    }
  }, [session?.access_token, setPatients])

  useEffect(() => {
    void loadQueueAndRoster()
  }, [loadQueueAndRoster])

  const resolveAccessToken = useCallback(async () => {
    if (session?.access_token) {
      return session.access_token
    }

    const {
      data: { user },
      error: userError,
    } = await supabase.auth.getUser()

    console.log("User found:", user)

    if (userError) {
      console.error("Fetch failed:", userError)
    }

    if (!user) {
      const {
        data: { session: fallbackSession },
      } = await supabase.auth.getSession()

      if (!fallbackSession) {
        const missingSessionError = new Error("Missing authenticated session")
        console.error("Fetch failed:", missingSessionError)
        throw missingSessionError
      }

      return fallbackSession.access_token ?? null
    }

    const { data: sessionData } = await supabase.auth.getSession()
    if (!sessionData.session?.access_token) {
      const missingSessionError = new Error("Missing authenticated session")
      console.error("Fetch failed:", missingSessionError)
      throw missingSessionError
    }

    return sessionData.session.access_token
  }, [session?.access_token, supabase])

  const normalizedSearch = searchQuery.trim().toLowerCase()
  const filteredQueue = useMemo(() => {
    if (!normalizedSearch) {
      return activeQueue
    }
    return activeQueue.filter(({ mappedPatient, id }) => {
      return (
        mappedPatient.name.toLowerCase().includes(normalizedSearch) ||
        mappedPatient.id.toLowerCase().includes(normalizedSearch) ||
        id.toLowerCase().includes(normalizedSearch)
      )
    })
  }, [activeQueue, normalizedSearch])

  const visibleQueue = filteredQueue.slice(0, 5)

  const carouselData: CarouselCard[] = [
    { id: "1", title: "Patients Synced", value: `${patients.length} in roster`, color: "bg-teal", icon: CalendarCheck },
    { id: "2", title: "Active Queue", value: `${activeQueue.length} visit${activeQueue.length === 1 ? "" : "s"}`, color: "bg-amber-500", icon: Clock3 },
    { id: "3", title: "Pending Notes", value: "Live pipeline", color: "bg-emerald-600", icon: FileText },
    { id: "4", title: "On-Call Status", value: "Authenticated", color: "bg-navy", icon: ShieldCheck },
  ]

  const handleQueuePatient = async (patient: BackendPatient) => {
    const accessToken = await resolveAccessToken()
    if (!accessToken || !patient.id) {
      return
    }

    const existingVisit = activeQueue.find((visit) => visit.patient_id === patient.id)
    if (existingVisit) {
      toast({ type: "success", title: "Already In Queue", description: "This patient already has an active visit." })
      return
    }

    setIsSaving(true)
    try {
      const visitId = crypto.randomUUID()
      await authorizedJsonFetch(accessToken, `/visits/ensure/${visitId}?patient_id=${patient.id}`)
      await loadQueueAndRoster()
      setIsAddOpen(false)
      setReturningPatientId("")
      setSearchResults([])
      setSelectedReturningPatient(null)
      setNewPatient(INITIAL_NEW_PATIENT)
      toast({ type: "success", title: "Patient Queued", description: "The visit was added to the active queue." })
    } catch (error) {
      console.error("Fetch failed:", error)
      console.error("Failed to queue patient:", error)
      setLoadError(error instanceof Error ? error.message : "Patient could not be added to the queue.")
    } finally {
      setIsSaving(false)
    }
  }

  const handleCreatePatient = async () => {
    const accessToken = await resolveAccessToken()
    if (!accessToken) {
      console.error("Fetch failed:", new Error("Missing authenticated session while creating patient."))
      return
    }

    if (!newPatient.name.trim()) {
      console.error("Fetch failed:", new Error("Patient name is required before enrollment."))
      return
    }

    setIsSaving(true)
    try {
      const patientData = {
        name: newPatient.name.trim(),
        age: newPatient.age ? Number(newPatient.age) : null,
        gender: newPatient.gender || null,
        phone: newPatient.phone || null,
      }
      const apiUrl = process.env.NEXT_PUBLIC_API_URL || publicEnv.backendUrl

      console.log("API URL:", process.env.NEXT_PUBLIC_API_URL)

      let response: Response
      try {
        console.log("Attempting to send data...")
        response = await fetch(`${apiUrl}/patients`, {
          method: "POST",
          headers: {
            Authorization: `Bearer ${accessToken}`,
            "Content-Type": "application/json",
          },
          body: JSON.stringify(patientData),
          cache: "no-store",
        })
      } catch (err) {
        const message = err instanceof Error ? err.message : "Unknown network error"
        console.error("Fetch failed:", err)
        alert(`Network Error: ${message}`)
        throw err
      }

      if (!response.ok) {
        const message = await response.text()
        throw new Error(message || `Request failed with ${response.status}`)
      }

      alert("Success!")

      const createdPatient = (await response.json()) as BackendPatient
      await handleQueuePatient(createdPatient)
    } catch (error) {
      console.error("Fetch failed:", error)
      console.error("Failed to create patient:", error)
      setLoadError(error instanceof Error ? error.message : "Patient could not be created.")
      setIsSaving(false)
    }
  }

  const handleAddPatientSubmit = async (event: React.FormEvent<HTMLFormElement>) => {
    event.preventDefault()
    console.log("Current Session:", session)

    try {
      if (admissionMode === "new") {
        await handleCreatePatient()
        return
      }

      if (!selectedReturningPatient) {
        console.error("Fetch failed:", new Error("No returning patient selected for queueing."))
        return
      }

      await handleQueuePatient(selectedReturningPatient)
    } catch (error) {
      console.error("Fetch failed:", error)
    }
  }

  const handleSearchReturningPatients = async () => {
    const accessToken = await resolveAccessToken()
    if (!accessToken || !returningPatientId.trim()) {
      setSearchResults([])
      return
    }

    try {
      const results = await authorizedJsonFetch<BackendPatient[]>(
        accessToken,
        `/patients/search?q=${encodeURIComponent(returningPatientId.trim())}`,
      )
      setSearchResults(results || [])
      setSelectedReturningPatient((results || [])[0] || null)
    } catch (error) {
      console.error("Returning patient search failed:", error)
      setLoadError(error instanceof Error ? error.message : "Patient search failed.")
    }
  }

  const handleOpenVisit = (visitId: string, patient: Patient) => {
    setCurrentPatient(patient)
    router.push(`/visit/live/${visitId}?patientId=${patient.id}`)
  }

  const handleViewEhr = (patient: Patient) => {
    setCurrentPatient(patient)
    router.push(`/ehr/${patient.id}`)
  }

  return (
    <div className="space-y-8">
      <div className="mb-4">
        <MinimalCarousel cards={carouselData} />
      </div>

      <div className="flex flex-col gap-4 md:flex-row md:items-center md:justify-between">
        <div>
          <h1 className="flex items-center gap-2 font-heading text-3xl font-bold text-navy">Patient Queue</h1>
          <p className="mt-1 text-navy/60">Command Center shows the first 5 active visits. The full roster stays on the Patients page.</p>
        </div>
        <div className="flex items-center gap-3">
          <Button className="border-[#567C80] text-[#567C80] hover:bg-[#567C80]/5 hover:text-[#567C80]" onClick={() => router.push("/patients")} variant="outline">
            View All Patients
          </Button>
          <ShimmerButton className="flex items-center gap-2 rounded-lg bg-teal text-white hover:bg-teal/90" onClick={() => setIsAddOpen(true)}>
            <Plus className="h-4 w-4" /> Add Patient
          </ShimmerButton>
        </div>
      </div>

      <div className="relative max-w-lg">
        <Search className="absolute left-3 top-1/2 h-5 w-5 -translate-y-1/2 text-teal" />
        <Input
          className="h-12 border-teal/40 bg-white pl-10 text-base shadow-sm"
          onChange={(event) => {
            const value = event.target.value
            setSearchQuery(value)
            const nextParams = new URLSearchParams(searchParams.toString())
            if (value.trim()) {
              nextParams.set("q", value.trim())
            } else {
              nextParams.delete("q")
            }
            router.replace(`/dashboard${nextParams.toString() ? `?${nextParams.toString()}` : ""}`)
          }}
          placeholder="Filter active queue by patient or visit ID..."
          value={searchQuery}
        />
      </div>

      {loadError ? <div className="rounded-xl border border-red-200 bg-red-50 px-4 py-3 text-sm text-red-700">{loadError}</div> : null}

      <div className="grid grid-cols-1 gap-6 pb-12 md:grid-cols-2 lg:grid-cols-3">
        {visibleQueue.map((visit) => {
          const patient = visit.mappedPatient
          return (
            <Card key={visit.id} className="shadow-soft transition-colors hover:border-teal/50">
              <CardContent className="flex h-full flex-col space-y-6 p-6">
                <div className="flex items-start justify-between gap-3">
                  <div className="flex items-center gap-4">
                    <div className="flex h-12 w-12 flex-col items-center justify-center rounded-full border border-teal/10 bg-sky-blue/20 text-lg font-bold text-teal">
                      {patient.initials}
                    </div>
                    <div>
                      <h3 className="font-heading text-lg font-semibold text-navy">{patient.name}</h3>
                      <p className="text-sm text-navy/60">
                        {patient.id.slice(0, 8)} Ã¢â‚¬Â¢ {patient.gender}, {patient.age || "--"}y
                      </p>
                    </div>
                  </div>
                  <span className="rounded-full bg-teal/10 px-3 py-1 text-[11px] font-semibold uppercase tracking-[0.18em] text-teal">
                    {visit.status || "active"}
                  </span>
                </div>

                <div className="grid grid-cols-2 gap-2 border-y border-teal/10 py-4 text-sm text-navy/70">
                  <div className="flex items-center gap-2 truncate">
                    <Activity className="h-4 w-4 shrink-0 text-teal" />
                    <span className="truncate">{patient.bloodType}</span>
                  </div>
                  <div className="flex items-center gap-2 truncate">
                    <UserCircle className="h-4 w-4 shrink-0 text-teal" />
                    <span className="truncate">{patient.phone}</span>
                  </div>
                </div>

                <div className="rounded-xl bg-beige/40 px-4 py-3 text-xs text-navy/60">
                  Visit ID {visit.id.slice(0, 8)} Ã¢â‚¬Â¢ queued {visit.created_at ? new Date(visit.created_at).toLocaleString() : "just now"}
                </div>

                <div className="mt-auto grid grid-cols-2 gap-3 pt-2">
                  <ShimmerButton className="flex h-10 w-full items-center justify-center bg-[#2F4156] px-0 text-xs text-white hover:bg-[#2F4156]/90" onClick={() => handleOpenVisit(visit.id, patient)}>
                    Start Visit
                  </ShimmerButton>
                  <Button className="h-10 w-full border-[#567C80] text-xs text-[#567C80] hover:bg-[#567C80]/5 hover:text-[#567C80]" onClick={() => handleViewEhr(patient)} variant="outline">
                    View EHR
                  </Button>
                </div>
              </CardContent>
            </Card>
          )
        })}
        {visibleQueue.length === 0 && (
          <div className="col-span-full rounded-xl border-2 border-dashed border-teal/20 bg-white/50 py-12 text-center text-navy/50">
            {searchQuery.trim() ? "No active visits match your search." : "No active visits yet. Queue a new or returning patient to get started."}
          </div>
        )}
      </div>

      <Dialog
        description="Choose whether you are enrolling a new patient or queuing an existing record."
        isOpen={isAddOpen}
        onClose={() => setIsAddOpen(false)}
        title="Add Patient To Queue"
      >
        <form className="space-y-5 pt-2" onSubmit={(event) => void handleAddPatientSubmit(event)}>
          <div className="grid grid-cols-2 gap-2 rounded-xl bg-beige/50 p-1">
            <button
              className={`rounded-lg px-4 py-2 text-sm font-medium transition-colors ${admissionMode === "new" ? "bg-white text-navy shadow-sm" : "text-navy/60"}`}
              onClick={() => setAdmissionMode("new")}
              type="button"
            >
              New Patient
            </button>
            <button
              className={`rounded-lg px-4 py-2 text-sm font-medium transition-colors ${admissionMode === "returning" ? "bg-white text-navy shadow-sm" : "text-navy/60"}`}
              onClick={() => setAdmissionMode("returning")}
              type="button"
            >
              Returning Patient
            </button>
          </div>

          {admissionMode === "new" ? (
            <div className="space-y-4">
              <div className="space-y-2">
                <label className="text-sm font-medium text-navy">Full Name</label>
                <Input onChange={(event) => setNewPatient({ ...newPatient, name: event.target.value })} placeholder="e.g. Rahul Sharma" value={newPatient.name} />
              </div>
              <div className="grid grid-cols-2 gap-4">
                <div className="space-y-2">
                  <label className="text-sm font-medium text-navy">Age</label>
                  <Input onChange={(event) => setNewPatient({ ...newPatient, age: event.target.value })} placeholder="e.g. 34" type="number" value={newPatient.age} />
                </div>
                <div className="space-y-2">
                  <label className="text-sm font-medium text-navy">Gender</label>
                  <select
                    className="flex h-11 w-full rounded-md border border-teal/30 bg-white px-3 py-2 text-sm text-navy focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-teal"
                    onChange={(event) => setNewPatient({ ...newPatient, gender: event.target.value })}
                    value={newPatient.gender}
                  >
                    <option value="">Select...</option>
                    <option value="Male">Male</option>
                    <option value="Female">Female</option>
                    <option value="Other">Other</option>
                  </select>
                </div>
              </div>
              <div className="space-y-2">
                <label className="text-sm font-medium text-navy">Phone</label>
                <Input onChange={(event) => setNewPatient({ ...newPatient, phone: event.target.value })} placeholder="+91..." value={newPatient.phone} />
              </div>
            </div>
          ) : (
            <div className="space-y-4">
              <div className="space-y-2">
                <label className="text-sm font-medium text-navy">Patient ID Search</label>
                <div className="flex gap-3">
                  <Input
                    onChange={(event) => setReturningPatientId(event.target.value)}
                    placeholder="Paste a patient UUID or type a name"
                    value={returningPatientId}
                  />
                  <Button className="bg-[#2F4156] text-white hover:bg-[#2F4156]/90" onClick={handleSearchReturningPatients} type="button">
                    Search
                  </Button>
                </div>
              </div>

              <div className="space-y-2">
                {searchResults.map((patient) => {
                  const isSelected = selectedReturningPatient?.id === patient.id
                  return (
                    <button
                      key={patient.id}
                      className={`w-full rounded-xl border px-4 py-3 text-left transition-colors ${isSelected ? "border-teal bg-teal/5" : "border-teal/10 bg-white hover:border-teal/40"}`}
                      onClick={() => setSelectedReturningPatient(patient)}
                      type="button"
                    >
                      <div className="font-medium text-navy">{patient.name || "Unnamed Patient"}</div>
                      <div className="mt-1 text-xs text-navy/60">{patient.id}</div>
                    </button>
                  )
                })}
                {returningPatientId.trim() && searchResults.length === 0 ? (
                  <div className="rounded-xl border border-dashed border-teal/20 bg-beige/40 px-4 py-5 text-sm text-navy/55">
                    No patient matched that search yet.
                  </div>
                ) : null}
              </div>
            </div>
          )}

          <div className="flex justify-end gap-3 border-t border-teal/10 pt-4">
            <Button onClick={() => setIsAddOpen(false)} type="button" variant="ghost">Cancel</Button>
            {admissionMode === "new" ? (
              <Button className="bg-teal text-white hover:bg-teal/90" disabled={isSaving || !newPatient.name.trim()} type="submit">
                {isSaving ? "Saving..." : "Enroll & Queue"}
              </Button>
            ) : (
              <Button
                className="bg-teal text-white hover:bg-teal/90"
                disabled={isSaving || !selectedReturningPatient?.id}
                type="submit"
              >
                {isSaving ? "Saving..." : "Queue Patient"}
              </Button>
            )}
          </div>
        </form>
      </Dialog>
    </div>
  )
}

