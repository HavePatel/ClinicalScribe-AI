"use client"

export const dynamic = "force-dynamic"

import React, { useCallback, useEffect, useMemo, useState } from "react"
import { useRouter, useSearchParams } from "next/navigation"
import { Activity, Clock3, Search, UserCircle } from "lucide-react"

import { useAuth } from "@/components/providers/supabase-auth-provider"
import { useToast } from "@/components/ui/toast"
import { Button } from "@/components/watermelon/Button"
import { Card, CardContent } from "@/components/watermelon/Card"
import { Input } from "@/components/watermelon/Input"
import { authorizedJsonFetch } from "@/lib/backend"
import { mapBackendPatient, type BackendPatient, type Patient, useMedicalStore } from "@/store/useMedicalStore"

type ActiveQueueVisit = {
  id: string
  patient_id?: string | null
  status?: string | null
  created_at?: string | null
  patient?: BackendPatient | null
}

export default function PatientsPage() {
  const router = useRouter()
  const searchParams = useSearchParams()
  const { session } = useAuth()
  const { toast } = useToast()
  const { setPatients, setCurrentPatient } = useMedicalStore()

  const [searchQuery, setSearchQuery] = useState(searchParams.get("q") || "")
  const [patients, setPatientRows] = useState<Patient[]>([])
  const [activeQueue, setActiveQueue] = useState<Array<ActiveQueueVisit & { mappedPatient: Patient }>>([])
  const [loadError, setLoadError] = useState<string | null>(null)
  const [isQueuingPatientId, setIsQueuingPatientId] = useState<string | null>(null)

  const loadData = useCallback(async () => {
    if (!session?.access_token) {
      setPatientRows([])
      setActiveQueue([])
      setPatients([])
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

      setPatientRows(mappedRoster)
      setActiveQueue(enrichedQueue)
      setPatients(mappedRoster)
      setLoadError(null)
    } catch (error) {
      console.error("Failed to load patients page:", error)
      setLoadError(error instanceof Error ? error.message : "Patients could not be loaded.")
    }
  }, [session?.access_token, setPatients])

  useEffect(() => {
    void loadData()
  }, [loadData])

  useEffect(() => {
    setSearchQuery(searchParams.get("q") || "")
  }, [searchParams])

  const normalizedSearch = searchQuery.trim().toLowerCase()
  const filteredPatients = useMemo(() => {
    if (!normalizedSearch) {
      return patients
    }
    return patients.filter((patient) => {
      return patient.name.toLowerCase().includes(normalizedSearch) || patient.id.toLowerCase().includes(normalizedSearch)
    })
  }, [patients, normalizedSearch])

  const activeVisitByPatientId = useMemo(() => {
    const lookup = new Map<string, ActiveQueueVisit & { mappedPatient: Patient }>()
    activeQueue.forEach((visit) => {
      if (visit.patient_id) {
        lookup.set(visit.patient_id, visit)
      }
    })
    return lookup
  }, [activeQueue])

  const handleOpenVisit = (visitId: string, patient: Patient) => {
    setCurrentPatient(patient)
    router.push(`/visit/live/${visitId}?patientId=${patient.id}`)
  }

  const handleViewEhr = (patient: Patient) => {
    setCurrentPatient(patient)
    router.push(`/ehr/${patient.id}`)
  }

  const handleQueuePatient = async (patient: Patient) => {
    if (!session?.access_token) {
      return
    }

    const existingVisit = activeVisitByPatientId.get(patient.id)
    if (existingVisit) {
      handleOpenVisit(existingVisit.id, patient)
      return
    }

    setIsQueuingPatientId(patient.id)
    try {
      const visitId = crypto.randomUUID()
      await authorizedJsonFetch(session.access_token, `/visits/ensure/${visitId}?patient_id=${patient.id}`)
      await loadData()
      toast({ type: "success", title: "Patient Queued", description: "A new visit was added for this patient." })
    } catch (error) {
      console.error("Failed to queue patient from roster:", error)
      setLoadError(error instanceof Error ? error.message : "Patient could not be queued.")
    } finally {
      setIsQueuingPatientId(null)
    }
  }

  return (
    <div className="space-y-8 pb-12">
      <div className="space-y-2">
        <h1 className="font-heading text-3xl font-bold text-navy">Patients</h1>
        <p className="text-navy/60">Full longitudinal roster plus every active visit currently in your queue.</p>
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
            router.replace(`/patients${nextParams.toString() ? `?${nextParams.toString()}` : ""}`)
          }}
          placeholder="Search the full patient roster..."
          value={searchQuery}
        />
      </div>

      {loadError ? <div className="rounded-xl border border-red-200 bg-red-50 px-4 py-3 text-sm text-red-700">{loadError}</div> : null}

      <section className="space-y-4">
        <div className="flex items-center justify-between">
          <h2 className="font-heading text-2xl font-semibold text-navy">Active Queue</h2>
          <div className="rounded-full bg-teal/10 px-4 py-2 text-sm font-medium text-teal">{activeQueue.length} active visit{activeQueue.length === 1 ? "" : "s"}</div>
        </div>

        <div className="grid grid-cols-1 gap-4 lg:grid-cols-2">
          {activeQueue.map((visit) => (
            <Card key={visit.id} className="border border-teal/10 bg-white shadow-soft">
              <CardContent className="flex items-center justify-between gap-4 p-5">
                <div>
                  <div className="font-heading text-lg font-semibold text-navy">{visit.mappedPatient.name}</div>
                  <div className="mt-1 text-sm text-navy/60">Visit {visit.id.slice(0, 8)} • {visit.status || "active"}</div>
                </div>
                <Button className="bg-[#2F4156] text-white hover:bg-[#2F4156]/90" onClick={() => handleOpenVisit(visit.id, visit.mappedPatient)}>
                  Resume Visit
                </Button>
              </CardContent>
            </Card>
          ))}
          {activeQueue.length === 0 ? (
            <div className="col-span-full rounded-xl border-2 border-dashed border-teal/20 bg-white/60 py-12 text-center text-navy/50">
              No active visits right now.
            </div>
          ) : null}
        </div>
      </section>

      <section className="space-y-4">
        <div className="flex items-center justify-between">
          <h2 className="font-heading text-2xl font-semibold text-navy">Longitudinal Roster</h2>
          <div className="rounded-full bg-beige px-4 py-2 text-sm font-medium text-navy/70">{filteredPatients.length} patient{filteredPatients.length === 1 ? "" : "s"}</div>
        </div>

        <div className="grid grid-cols-1 gap-6 md:grid-cols-2 xl:grid-cols-3">
          {filteredPatients.map((patient) => {
            const activeVisit = activeVisitByPatientId.get(patient.id)
            return (
              <Card key={patient.id} className="shadow-soft transition-colors hover:border-teal/40">
                <CardContent className="flex h-full flex-col space-y-6 p-6">
                  <div className="flex items-start justify-between gap-3">
                    <div>
                      <h3 className="font-heading text-lg font-semibold text-navy">{patient.name}</h3>
                      <p className="text-sm text-navy/60">{patient.id.slice(0, 8)} • {patient.gender}, {patient.age || "--"}y</p>
                    </div>
                    {activeVisit ? (
                      <span className="rounded-full bg-teal/10 px-3 py-1 text-[11px] font-semibold uppercase tracking-[0.18em] text-teal">Active</span>
                    ) : (
                      <span className="rounded-full bg-beige px-3 py-1 text-[11px] font-semibold uppercase tracking-[0.18em] text-navy/60">Roster</span>
                    )}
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

                  {activeVisit ? (
                    <div className="rounded-xl bg-teal/5 px-4 py-3 text-xs text-teal">
                      <Clock3 className="mr-2 inline h-4 w-4" /> Visit {activeVisit.id.slice(0, 8)} is currently active.
                    </div>
                  ) : null}

                  <div className="mt-auto grid grid-cols-2 gap-3 pt-2">
                    {activeVisit ? (
                      <Button className="bg-[#2F4156] text-white hover:bg-[#2F4156]/90" onClick={() => handleOpenVisit(activeVisit.id, patient)}>
                        Resume Visit
                      </Button>
                    ) : (
                      <Button className="bg-[#2F4156] text-white hover:bg-[#2F4156]/90" disabled={isQueuingPatientId === patient.id} onClick={() => void handleQueuePatient(patient)}>
                        {isQueuingPatientId === patient.id ? "Queuing..." : "Add To Queue"}
                      </Button>
                    )}
                    <Button className="border-[#567C80] text-[#567C80] hover:bg-[#567C80]/5 hover:text-[#567C80]" onClick={() => handleViewEhr(patient)} variant="outline">
                      View EHR
                    </Button>
                  </div>
                </CardContent>
              </Card>
            )
          })}
          {filteredPatients.length === 0 ? (
            <div className="col-span-full rounded-xl border-2 border-dashed border-teal/20 bg-white/60 py-12 text-center text-navy/50">
              No patients match your search.
            </div>
          ) : null}
        </div>
      </section>
    </div>
  )
}
