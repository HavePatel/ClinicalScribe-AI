"use client"

export const dynamic = "force-dynamic"

import React, { useCallback, useEffect, useMemo, useRef, useState } from "react"
import { useParams, useRouter } from "next/navigation"
import { Activity, AlertTriangle, ChevronLeft, Clock, Download, Droplet, Edit, Heart, Phone, Pill, Thermometer, UserCircle } from "lucide-react"

import { useAuth } from "@/components/providers/supabase-auth-provider"
import { Card, CardContent } from "@/components/watermelon/Card"
import { Tabs } from "@/components/watermelon/Tabs"
import { Input } from "@/components/watermelon/Input"
import { ShimmerButton } from "@/components/ui/shimmer-button"
import { useToast } from "@/components/ui/toast"
import { authorizedBlobFetch, authorizedJsonFetch } from "@/lib/backend"
import { createClient } from "@/lib/supabase/client"
import { mapBackendPatient, type BackendPatient, type Patient, useMedicalStore } from "@/store/useMedicalStore"

type PatientVisit = {
  id: string
  created_at?: string | null
  soap_json?: {
    subjective?: string
    objective?: string
    assessment?: string
    plan?: string
    vitals_string?: string
    active_medications?: string[]
  } | null
  billing_codes?: Array<{ code?: string; description?: string }>
  status?: string | null
}

type ProfileForm = {
  age: string
  gender: string
  bloodType: string
  phone: string
}

type EditingSoap = {
  subjective: string
  objective: string
  assessment: string
  plan: string
}

export default function PatientEHRPage() {
  const router = useRouter()
  const params = useParams<{ id: string }>()
  const patientId = String(params.id)
  const supabase = useMemo(() => createClient(), [])
  const { session, user, isLoading: isAuthLoading } = useAuth()
  const { currentPatient, setCurrentPatient, updatePatient } = useMedicalStore()
  const { showToast, toast } = useToast()

  const [patient, setPatient] = useState<Patient | null>(currentPatient?.id === patientId ? currentPatient : null)
  const [visits, setVisits] = useState<PatientVisit[]>([])
  const [activeTab, setActiveTab] = useState("Overview")
  const [isEditingProfile, setIsEditingProfile] = useState(false)
  const [isSavingProfile, setIsSavingProfile] = useState(false)
  const [isExportingEhr, setIsExportingEhr] = useState(false)
  const [editingVisitId, setEditingVisitId] = useState<string | null>(null)
  const [editingSoap, setEditingSoap] = useState<EditingSoap | null>(null)
  const [isSavingSoap, setIsSavingSoap] = useState(false)
  const [profileForm, setProfileForm] = useState<ProfileForm>({
    age: "",
    gender: "",
    bloodType: "",
    phone: "",
  })
  const patientRef = useRef<Patient | null>(patient)
  const currentPatientRef = useRef<Patient | null>(currentPatient?.id === patientId ? currentPatient : null)

  useEffect(() => {
    patientRef.current = patient
  }, [patient])

  useEffect(() => {
    currentPatientRef.current = currentPatient?.id === patientId ? currentPatient : null
  }, [currentPatient, patientId])

  const refreshData = useCallback(async () => {
    if (isAuthLoading || !session?.access_token || !patientId) {
      return false
    }

    const [patientResult, visitsResult] = await Promise.allSettled([
      authorizedJsonFetch<BackendPatient>(session.access_token, `/patients/${patientId}`),
      authorizedJsonFetch<PatientVisit[]>(session.access_token, `/patients/${patientId}/visits`),
    ])

    let hasPatient = false

    if (patientResult.status === "fulfilled") {
      const mapped = mapBackendPatient(patientResult.value)
      const mergedPatient = mergePatientDetails(patientRef.current, currentPatientRef.current, mapped)
      setPatient(mergedPatient)
      updatePatient(mergedPatient)
      setCurrentPatient(mergedPatient)
      hasPatient = true
    } else if (!patientRef.current && !currentPatientRef.current) {
      router.push("/dashboard")
      return false
    }

    if (visitsResult.status === "fulfilled") {
      setVisits(visitsResult.value)
    } else {
      setVisits([])
    }

    return hasPatient
  }, [isAuthLoading, patientId, router, session?.access_token, setCurrentPatient, updatePatient])

  useEffect(() => {
    if (isAuthLoading || !session?.access_token || !patientId) {
      return
    }

    void refreshData()
  }, [isAuthLoading, patientId, refreshData, session?.access_token])

  useEffect(() => {
    if (!patient) {
      return
    }

    setProfileForm({
      age: patient.age > 0 ? String(patient.age) : "",
      gender: patient.gender && patient.gender !== "Not provided" ? patient.gender : "",
      bloodType: patient.bloodType && patient.bloodType !== "--" ? patient.bloodType : "",
      phone: patient.phone && patient.phone !== "--" ? patient.phone : "",
    })
  }, [patient])

  const latestVisit = visits[0] || null
  const activeMedications = useMemo(() => latestVisit?.soap_json?.active_medications || [], [latestVisit?.soap_json?.active_medications])
  const billingCodes = useMemo(() => latestVisit?.billing_codes || [], [latestVisit?.billing_codes])

  const parseVitals = (vitalsString?: string | null) => {
    if (!vitalsString) {
      return {
        temperature: null,
        bloodPressure: null,
        heartRate: null,
        spo2: null,
      }
    }

    const tempMatch = vitalsString.match(/(?:temp|temperature)[:\s]*(\d+(?:\.\d+)?)[\u00B0\s]*[fFcC]?/i)
    const bpMatch = vitalsString.match(/(?:bp|blood pressure)[:\s]*(\d+\/\d+)/i)
    const hrMatch = vitalsString.match(/(?:hr|heart rate)[:\s]*(\d+)(?:\s*(?:beats per minute|bpm))?/i)
    const spo2Match = vitalsString.match(/(?:spo2|oxygen saturation|o2 saturation|o2)[:\s]*(\d+)(?:\s*(?:percentage|percent|%))?/i)

    return {
      temperature: tempMatch ? `${tempMatch[1]}\u00B0F` : null,
      bloodPressure: bpMatch ? bpMatch[1] : null,
      heartRate: hrMatch ? `${hrMatch[1]} bpm` : null,
      spo2: spo2Match ? `${spo2Match[1]}%` : null,
    }
  }

  const handleProfileFieldChange = (field: keyof ProfileForm, value: string) => {
    setProfileForm((prev) => ({ ...prev, [field]: value }))
  }

  const handleSaveProfile = async () => {
    if (!patient?.id || !user?.id) {
      return
    }

    setIsSavingProfile(true)

    try {
      const { data, error } = await supabase
        .from("patients")
        .update({
          age: profileForm.age.trim() ? Number(profileForm.age) : null,
          gender: profileForm.gender.trim() || null,
          blood_type: profileForm.bloodType.trim() || null,
          phone: profileForm.phone.trim() || null,
        })
        .eq("id", patientId)
        .eq("primary_doctor_id", user.id)
        .select("id,name,primary_doctor_id,date_of_birth,age,gender,blood_type,phone,allergies,history,created_at")
        .single()

      if (error) {
        console.error("Failed to update patient profile:", error)
        console.log("Supabase update error object:", error)
        const errorDetails = error.code ? `${error.code}: ${error.message}` : error.message
        showToast("error", `Failed to save profile. ${errorDetails}`)
        return
      }

      const updatedPatient = mergePatientDetails(
        patient,
        currentPatient?.id === patient.id ? currentPatient : null,
        mapBackendPatient(data as BackendPatient),
      )
      setPatient(updatedPatient)
      updatePatient(updatedPatient)
      setCurrentPatient(updatedPatient)

      const didRefreshSucceed = await refreshData()
      if (!didRefreshSucceed) {
        showToast("error", "Profile saved, but refreshing the latest patient data failed.")
        return
      }

      router.refresh()
      setIsEditingProfile(false)
      toast({ type: "success", title: "Success", description: "Patient record saved to Supabase" })
    } catch (saveError) {
      console.error("Failed to refresh patient profile after save:", saveError)
      console.log("Profile save/refresh error object:", saveError)
      showToast("error", "Profile saved, but refreshing the latest patient data failed.")
    } finally {
      setIsSavingProfile(false)
    }
  }

  const handleCancelProfileEdit = () => {
    if (patient) {
      setProfileForm({
        age: patient.age > 0 ? String(patient.age) : "",
        gender: patient.gender && patient.gender !== "Not provided" ? patient.gender : "",
        bloodType: patient.bloodType && patient.bloodType !== "--" ? patient.bloodType : "",
        phone: patient.phone && patient.phone !== "--" ? patient.phone : "",
      })
    }

    setIsEditingProfile(false)
  }

  const handleDownloadEhrReport = async () => {
    if (!session?.access_token) {
      return
    }

    setIsExportingEhr(true)
    try {
      const blob = await authorizedBlobFetch(session.access_token, `/patients/${patientId}/export-ehr`)
      const url = URL.createObjectURL(blob)
      const link = document.createElement("a")
      link.href = url
      link.download = `patient-${patientId}-ehr-summary.pdf`
      link.click()
      URL.revokeObjectURL(url)
      toast({ type: "success", title: "Success", description: "EHR report downloaded successfully" })
    } catch (downloadError) {
      console.error("Failed to download EHR report:", downloadError)
      showToast("error", "Failed to compile EHR report")
    } finally {
      setIsExportingEhr(false)
    }
  }

  const handleEditSoap = (visit: PatientVisit) => {
    setEditingVisitId(visit.id)
    setEditingSoap({
      subjective: visit.soap_json?.subjective || "",
      objective: visit.soap_json?.objective || "",
      assessment: visit.soap_json?.assessment || "",
      plan: visit.soap_json?.plan || "",
    })
  }

  const handleCancelSoapEdit = () => {
    setEditingVisitId(null)
    setEditingSoap(null)
  }

  const handleSaveSoap = async (visitId: string) => {
    if (!session?.access_token || !editingSoap) {
      return
    }

    setIsSavingSoap(true)
    try {
      const updatedVisit = await authorizedJsonFetch<PatientVisit>(session.access_token, `/visits/${visitId}/update-soap`, {
        method: "POST",
        body: JSON.stringify({ soap_json: editingSoap }),
      })

      setVisits((prev) =>
        prev.map((visit) =>
          visit.id === visitId
            ? {
                ...visit,
                ...updatedVisit,
                soap_json: {
                  ...visit.soap_json,
                  ...updatedVisit.soap_json,
                },
              }
            : visit,
        ),
      )
      setEditingVisitId(null)
      setEditingSoap(null)
      toast({ type: "success", title: "SOAP Note Updated", description: "The edited note was saved successfully." })
    } catch (saveError) {
      console.error("Failed to update SOAP note:", saveError)
      showToast("error", "Failed to update SOAP note")
    } finally {
      setIsSavingSoap(false)
    }
  }

  const handleDownloadSoap = async (visitId: string) => {
    if (!session?.access_token) {
      return
    }

    try {
      const blob = await authorizedBlobFetch(session.access_token, `/visits/${visitId}/soap.pdf`)
      const url = URL.createObjectURL(blob)
      const link = document.createElement("a")
      link.href = url
      link.download = `visit-${visitId}-soap.pdf`
      link.click()
      URL.revokeObjectURL(url)
    } catch (downloadError) {
      console.error("Failed to download SOAP PDF:", downloadError)
      showToast("error", "Failed to download SOAP PDF")
    }
  }

  if (!patient) {
    return null
  }

  const vitals = parseVitals(latestVisit?.soap_json?.vitals_string)
  const vitalCards = [
    { label: "Temperature", value: vitals.temperature, icon: Thermometer },
    { label: "Blood Pressure", value: vitals.bloodPressure, icon: Heart },
    { label: "Heart Rate", value: vitals.heartRate, icon: Activity },
    { label: "SpO2", value: vitals.spo2, icon: Droplet },
  ]

  return (
    <div className="space-y-6">
      <div className="flex items-center gap-4">
        <button className="inline-flex items-center gap-2 rounded-lg border border-teal/15 bg-white px-4 py-2 text-sm font-medium text-navy/70 hover:text-navy" onClick={() => router.push("/dashboard")} type="button">
          <ChevronLeft className="h-4 w-4 text-teal" /> Back to Queue
        </button>
      </div>

      <Card className="border-none bg-white shadow-sm">
        <CardContent className="space-y-6 p-6">
          <div className="flex flex-col gap-6 lg:flex-row lg:items-start">
            <div className="flex h-20 w-20 items-center justify-center rounded-2xl bg-teal/10 font-heading text-3xl font-bold text-teal">
              {patient.initials}
            </div>
            <div className="flex-1">
              <div className="flex items-start justify-between gap-4">
                <div>
                  <h1 className="font-heading text-3xl font-bold text-navy">{patient.name}</h1>
                  <div className="mt-2 flex flex-wrap items-center gap-4 text-sm text-navy/70">
                    <span className="flex items-center gap-1"><UserCircle className="h-4 w-4 text-teal" /> {patient.age || "--"} yrs, {patient.gender}</span>
                    <span className="flex items-center gap-1"><Activity className="h-4 w-4 text-teal" /> {patient.bloodType}</span>
                    <span className="flex items-center gap-1"><Phone className="h-4 w-4 text-teal" /> {patient.phone}</span>
                  </div>
                </div>
                <div className="flex flex-wrap items-center justify-end gap-2">
                  <ShimmerButton
                    className="rounded-lg bg-teal px-4 py-2 text-sm text-white hover:bg-teal/90"
                    disabled={isExportingEhr}
                    onClick={handleDownloadEhrReport}
                    type="button"
                  >
                    <span className="inline-flex items-center gap-2">
                      <Download className="h-4 w-4" />
                      {isExportingEhr ? "Compiling EHR..." : "Download EHR"}
                    </span>
                  </ShimmerButton>
                  {!isEditingProfile ? (
                    <button
                      className="rounded-lg border border-teal/20 px-4 py-2 text-sm font-medium text-teal hover:bg-teal/5"
                      onClick={() => setIsEditingProfile(true)}
                      type="button"
                    >
                      Edit Profile
                    </button>
                  ) : (
                    <div className="flex gap-2">
                      <button
                        className="rounded-lg border border-slate-200 px-4 py-2 text-sm font-medium text-navy hover:bg-slate-50"
                        disabled={isSavingProfile}
                        onClick={handleCancelProfileEdit}
                        type="button"
                      >
                        Cancel
                      </button>
                      <button
                        className="rounded-lg bg-teal px-4 py-2 text-sm font-medium text-white hover:bg-teal/90 disabled:opacity-50"
                        disabled={isSavingProfile}
                        onClick={handleSaveProfile}
                        type="button"
                      >
                        {isSavingProfile ? "Saving..." : "Save Profile"}
                      </button>
                    </div>
                  )}
                </div>
              </div>
            </div>
          </div>

          {isEditingProfile ? (
            <div className="grid grid-cols-1 gap-4 md:grid-cols-2 lg:grid-cols-4">
              <ProfileField label="Age">
                <Input
                  min="0"
                  onChange={(event) => handleProfileFieldChange("age", event.target.value)}
                  placeholder="Age"
                  type="number"
                  value={profileForm.age}
                />
              </ProfileField>
              <ProfileField label="Gender">
                <select
                  className="flex h-10 w-full rounded-lg border border-teal/20 bg-white px-3 py-2 text-sm text-navy focus:outline-none focus:ring-2 focus:ring-teal/20"
                  onChange={(event) => handleProfileFieldChange("gender", event.target.value)}
                  value={profileForm.gender}
                >
                  <option value="">Select gender</option>
                  <option value="Male">Male</option>
                  <option value="Female">Female</option>
                  <option value="Other">Other</option>
                </select>
              </ProfileField>
              <ProfileField label="Blood Group">
                <Input
                  onChange={(event) => handleProfileFieldChange("bloodType", event.target.value)}
                  placeholder="e.g. A+"
                  value={profileForm.bloodType}
                />
              </ProfileField>
              <ProfileField label="Phone">
                <Input
                  onChange={(event) => handleProfileFieldChange("phone", event.target.value)}
                  placeholder="Phone number"
                  value={profileForm.phone}
                />
              </ProfileField>
            </div>
          ) : null}
        </CardContent>
      </Card>

      <Tabs activeTab={activeTab} onChange={setActiveTab} tabs={["Overview", "Visits", "Medications", "Vitals", "Billing"]} />

      <div>
        {activeTab === "Overview" && (
          <div className="grid grid-cols-1 gap-6 md:grid-cols-3">
            <Card className="col-span-1 border-teal/10 bg-gradient-to-br from-white to-sky-blue/5 shadow-sm md:col-span-3">
              <CardContent className="p-6">
                <div className="mb-4 flex flex-col gap-3 md:flex-row md:items-center md:justify-between">
                  <h3 className="flex items-center gap-2 font-heading text-lg font-semibold text-navy">
                    <Heart className="h-5 w-5 text-teal" /> Latest Vitals Summary
                  </h3>
                  <p className="text-sm text-navy/50">Most recent data extracted from the latest visit.</p>
                </div>
                <div className="grid grid-cols-1 gap-4 md:grid-cols-4">
                  <div className="rounded-xl border border-teal/5 bg-white p-4 shadow-soft md:col-span-4">
                    <p className="text-sm font-medium text-navy/50">Vitals</p>
                    <p className="mt-1 text-lg font-semibold text-navy">{latestVisit?.soap_json?.vitals_string || "No vitals captured yet."}</p>
                  </div>
                  {vitalCards.map(({ label, value, icon: Icon }) => (
                    <div className="rounded-xl border border-teal/5 bg-white p-4 shadow-soft" key={label}>
                      <p className="flex items-center gap-1 text-sm font-medium text-navy/50">
                        <Icon className="h-4 w-4 text-teal" /> {label}
                      </p>
                      <p className={`mt-1 text-2xl font-bold ${value ? "text-navy" : "text-navy/35"}`}>{value || "--"}</p>
                    </div>
                  ))}
                </div>
              </CardContent>
            </Card>

            <Card className="border-yellow-200 bg-yellow-50/50 shadow-sm">
              <CardContent className="p-5">
                <h3 className="mb-3 flex items-center gap-2 font-heading text-lg font-semibold text-yellow-900">
                  <Clock className="h-5 w-5" /> Medical History
                </h3>
                {patient.metadata.medical_history.length > 0 ? (
                  <ul className="space-y-2">
                    {patient.metadata.medical_history.map((item, index) => (
                      <li className="flex gap-2 text-sm text-yellow-800" key={index}>
                        <span className="font-bold text-yellow-600">•</span> {item}
                      </li>
                    ))}
                  </ul>
                ) : (
                  <p className="text-sm font-medium text-yellow-700/60">No recorded history.</p>
                )}
              </CardContent>
            </Card>

            <Card className="border-red-200 bg-red-50/50 shadow-sm">
              <CardContent className="p-5">
                <h3 className="mb-3 flex items-center gap-2 font-heading text-lg font-semibold text-red-900">
                  <AlertTriangle className="h-5 w-5" /> Allergies
                </h3>
                {patient.metadata.allergies.length > 0 ? (
                  <div className="flex flex-wrap gap-2">
                    {patient.metadata.allergies.map((item, index) => (
                      <span className="rounded-full bg-red-100 px-3 py-1 text-xs font-semibold text-red-800" key={index}>
                        {item}
                      </span>
                    ))}
                  </div>
                ) : (
                  <p className="text-sm font-medium text-red-700/60">No known allergies.</p>
                )}
              </CardContent>
            </Card>

            <Card className="border-sky-200 bg-sky-50/50 shadow-sm">
              <CardContent className="p-5">
                <h3 className="mb-3 flex items-center gap-2 font-heading text-lg font-semibold text-sky-900">
                  <Pill className="h-5 w-5" /> Current Meds
                </h3>
                {activeMedications.length > 0 ? (
                  <div className="space-y-3">
                    {activeMedications.map((medication, index) => (
                      <div className="flex items-center justify-between" key={index}>
                        <div>
                          <p className="text-sm font-semibold text-sky-900">{medication}</p>
                          <p className="text-xs text-sky-800/70">Latest SOAP summary</p>
                        </div>
                        <span className="h-2 w-2 rounded-full bg-emerald-500"></span>
                      </div>
                    ))}
                  </div>
                ) : (
                  <p className="text-sm font-medium text-sky-700/60">No active medications.</p>
                )}
              </CardContent>
            </Card>
          </div>
        )}

        {activeTab === "Visits" && (
          <div className="space-y-4">
            {visits.length > 0 ? visits.map((visit) => (
              <Card className="border-none bg-transparent shadow-none" key={visit.id}>
                <CardContent className="p-0">
                  <div className="w-full rounded-2xl bg-white p-8 shadow-sm">
                    <div className="flex flex-col gap-4 md:flex-row md:items-start md:justify-between">
                      <div className="space-y-2">
                        <div className="flex items-center justify-between gap-3">
                          <h3 className="font-heading text-lg font-semibold text-navy">Visit {visit.id.slice(0, 8)}</h3>
                          <span className="text-xs font-medium uppercase text-navy/50">{visit.status || "unknown"}</span>
                        </div>
                        <p className="text-sm text-navy/60">{visit.created_at ? new Date(visit.created_at).toLocaleString() : "Unknown date"}</p>
                      </div>
                      <div className="flex flex-wrap gap-2">
                        <button
                          className="inline-flex items-center justify-center rounded-lg border border-teal/20 px-4 py-2 text-sm font-medium text-teal hover:bg-teal/5 disabled:cursor-not-allowed disabled:opacity-60"
                          disabled={isSavingSoap}
                          onClick={() => handleDownloadSoap(visit.id)}
                          type="button"
                        >
                          <Download className="mr-2 h-4 w-4" /> Download PDF
                        </button>
                        {editingVisitId === visit.id ? (
                          <>
                            <button
                              className="inline-flex items-center justify-center rounded-lg border border-teal/20 px-4 py-2 text-sm font-medium text-teal hover:bg-teal/5"
                              disabled={isSavingSoap}
                              onClick={handleCancelSoapEdit}
                              type="button"
                            >
                              Cancel
                            </button>
                            <button
                              className="inline-flex items-center justify-center rounded-lg bg-[#2F4156] px-4 py-2 text-sm font-medium text-white hover:bg-[#2F4156]/90 disabled:cursor-not-allowed disabled:opacity-60"
                              disabled={isSavingSoap}
                              onClick={() => handleSaveSoap(visit.id)}
                              type="button"
                            >
                              {isSavingSoap ? "Saving..." : "Save Changes"}
                            </button>
                          </>
                        ) : (
                          <button
                            className="inline-flex items-center justify-center rounded-lg border border-teal/20 px-4 py-2 text-sm font-medium text-teal hover:bg-teal/5"
                            onClick={() => handleEditSoap(visit)}
                            type="button"
                          >
                            <Edit className="mr-2 h-4 w-4" /> Edit Note
                          </button>
                        )}
                      </div>
                    </div>

                    <div className="mt-8 space-y-6">
                      {editingVisitId === visit.id && editingSoap ? (
                        <>
                          <SoapEditorField
                            label="Subjective"
                            onChange={(value) => setEditingSoap((prev) => (prev ? { ...prev, subjective: value } : null))}
                            value={editingSoap.subjective}
                          />
                          <SoapEditorField
                            label="Objective"
                            onChange={(value) => setEditingSoap((prev) => (prev ? { ...prev, objective: value } : null))}
                            value={editingSoap.objective}
                          />
                          <SoapEditorField
                            label="Assessment"
                            onChange={(value) => setEditingSoap((prev) => (prev ? { ...prev, assessment: value } : null))}
                            value={editingSoap.assessment}
                          />
                          <SoapEditorField
                            label="Plan"
                            onChange={(value) => setEditingSoap((prev) => (prev ? { ...prev, plan: value } : null))}
                            value={editingSoap.plan}
                          />
                        </>
                      ) : (
                        <>
                          <SoapReadOnlyBlock label="Subjective" value={visit.soap_json?.subjective} />
                          <SoapReadOnlyBlock label="Objective" value={visit.soap_json?.objective} />
                          <SoapReadOnlyBlock label="Assessment" value={visit.soap_json?.assessment} />
                          <SoapReadOnlyBlock label="Plan" value={visit.soap_json?.plan} />
                        </>
                      )}
                    </div>
                  </div>
                </CardContent>
              </Card>
            )) : <div className="rounded-xl border-2 border-dashed border-teal/10 py-12 text-center font-medium text-navy/40">No visits yet.</div>}
          </div>
        )}

        {activeTab === "Medications" && (
          <div className="rounded-xl border-2 border-dashed border-teal/10 py-12 text-center font-medium text-navy/40">
            {activeMedications.length > 0 ? activeMedications.join(", ") : "No medications documented yet."}
          </div>
        )}

        {activeTab === "Vitals" && (
          <div className="rounded-xl border-2 border-dashed border-teal/10 py-12 text-center font-medium text-navy/40">
            {latestVisit?.soap_json?.vitals_string || "No vitals documented yet."}
          </div>
        )}

        {activeTab === "Billing" && (
          <div className="rounded-xl border-2 border-dashed border-teal/10 py-12 text-center font-medium text-navy/40">
            {billingCodes.length > 0 ? billingCodes.map((code) => `${code.code || ""} ${code.description || ""}`.trim()).join(", ") : "No billing codes yet."}
          </div>
        )}
      </div>
    </div>
  )
}

function ProfileField({
  label,
  children,
}: {
  label: string
  children: React.ReactNode
}) {
  return (
    <div>
      <label className="mb-2 block text-sm font-medium text-navy/70">{label}</label>
      {children}
    </div>
  )
}

function SoapReadOnlyBlock({ label, value }: { label: string; value?: string | null }) {
  return (
    <div className="space-y-2">
      <p className="text-sm font-semibold uppercase tracking-[0.12em] text-navy/45">{label}</p>
      <div className="rounded-xl border border-slate-100 bg-slate-50 px-5 py-4 text-sm leading-7 text-navy/80">
        {value?.trim() || "No content yet."}
      </div>
    </div>
  )
}

function SoapEditorField({
  label,
  value,
  onChange,
}: {
  label: string
  value: string
  onChange: (value: string) => void
}) {
  const textareaRef = useRef<HTMLTextAreaElement | null>(null)

  useEffect(() => {
    const element = textareaRef.current
    if (!element) {
      return
    }
    element.style.height = "0px"
    element.style.height = `${element.scrollHeight}px`
  }, [value])

  return (
    <div className="space-y-2">
      <label className="text-sm font-semibold uppercase tracking-[0.12em] text-navy/45">{label}</label>
      <textarea
        ref={textareaRef}
        className="min-h-[120px] w-full resize-none overflow-hidden rounded-xl border border-slate-200 bg-slate-50 px-5 py-4 text-sm leading-7 text-navy outline-none transition focus:border-teal/40 focus:bg-white focus:ring-2 focus:ring-teal/10"
        onChange={(event) => onChange(event.target.value)}
        rows={1}
        value={value}
      />
    </div>
  )
}

function mergePatientDetails(...patients: Array<Patient | null | undefined>): Patient {
  const fallback = patients.find(Boolean)

  if (!fallback) {
    throw new Error("mergePatientDetails requires at least one patient")
  }

  const mergedMetadata = patients.reduce(
    (acc, entry) => ({
      allergies: acc.allergies.length > 0 ? acc.allergies : entry?.metadata.allergies || [],
      medical_history: acc.medical_history.length > 0 ? acc.medical_history : entry?.metadata.medical_history || [],
      immunizations: acc.immunizations.length > 0 ? acc.immunizations : entry?.metadata.immunizations || [],
    }),
    {
      allergies: [] as string[],
      medical_history: [] as string[],
      immunizations: [] as string[],
    },
  )

  const mergedVisits = patients.find((entry) => (entry?.visits.length || 0) > 0)?.visits || fallback.visits

  return {
    ...fallback,
    name: patients.find((entry) => entry?.name && entry.name !== "Unnamed Patient")?.name || fallback.name,
    initials: patients.find((entry) => entry?.initials && entry.initials !== "PT")?.initials || fallback.initials,
    age: patients.find((entry) => (entry?.age || 0) > 0)?.age || fallback.age,
    gender: patients.find((entry) => entry?.gender && entry.gender !== "Not provided")?.gender || fallback.gender,
    bloodType: patients.find((entry) => entry?.bloodType && entry.bloodType !== "--")?.bloodType || fallback.bloodType,
    phone: patients.find((entry) => entry?.phone && entry.phone !== "--")?.phone || fallback.phone,
    metadata: mergedMetadata,
    visits: mergedVisits,
  }
}
