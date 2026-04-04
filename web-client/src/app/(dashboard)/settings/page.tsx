"use client"

export const dynamic = "force-dynamic"

import React, { useEffect, useMemo, useRef, useState } from "react"
import { CheckCircle, Mic, Save, Stethoscope, UploadCloud } from "lucide-react"

import { useAuth } from "@/components/providers/supabase-auth-provider"
import { useToast } from "@/components/ui/toast"
import { Button } from "@/components/watermelon/Button"
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from "@/components/watermelon/Card"
import { Input } from "@/components/watermelon/Input"
import { authorizedJsonFetch } from "@/lib/backend"
import { publicEnv } from "@/lib/env"

const GUIDED_SENTENCES = [
  "Patient presents with a 3-day history of acute lower back pain.",
  "Temp is 98.6, heart rate is 72, blood pressure is 120 over 80.",
  "I am prescribing 500mg of amoxicillin, twice daily for seven days.",
]

const ENROLLMENT_SECONDS = 20

type DoctorProfile = {
  doctor_id?: string
  name?: string | null
  email?: string | null
  hospital_name?: string | null
  medical_specialty?: string | null
}

export default function SettingsPage() {
  const { session, user } = useAuth()
  const { toast } = useToast()
  const [fullName, setFullName] = useState("")
  const [hospitalName, setHospitalName] = useState("")
  const [medicalSpecialty, setMedicalSpecialty] = useState("")
  const [isSavingProfile, setIsSavingProfile] = useState(false)
  const [isRecording, setIsRecording] = useState(false)
  const [timeLeft, setTimeLeft] = useState(ENROLLMENT_SECONDS)
  const [audioBlob, setAudioBlob] = useState<Blob | null>(null)
  const [isSubmittingVoice, setIsSubmittingVoice] = useState(false)
  const [feedback, setFeedback] = useState<string | null>(null)
  const [error, setError] = useState<string | null>(null)

  const mediaRecorderRef = useRef<MediaRecorder | null>(null)
  const streamRef = useRef<MediaStream | null>(null)
  const chunksRef = useRef<BlobPart[]>([])

  useEffect(() => {
    setFullName((user?.user_metadata?.full_name as string | undefined) || (user?.user_metadata?.name as string | undefined) || "")
  }, [user?.user_metadata?.full_name, user?.user_metadata?.name])

  useEffect(() => {
    if (!session?.access_token) {
      return
    }

    authorizedJsonFetch<DoctorProfile>(session.access_token, "/doctors/me")
      .then((profile) => {
        setFullName(profile.name || (user?.user_metadata?.full_name as string | undefined) || "")
        setHospitalName(profile.hospital_name || "")
        setMedicalSpecialty(profile.medical_specialty || "")
      })
      .catch(() => undefined)
  }, [session?.access_token, user?.user_metadata?.full_name])

  useEffect(() => {
    if (!isRecording) {
      return
    }

    const timer = window.setInterval(() => {
      setTimeLeft((previous) => {
        if (previous <= 1) {
          window.clearInterval(timer)
          void stopRecording()
          return 0
        }
        return previous - 1
      })
    }, 1000)

    return () => window.clearInterval(timer)
  }, [isRecording])

  useEffect(() => {
    return () => {
      streamRef.current?.getTracks().forEach((track) => track.stop())
    }
  }, [])

  const enrollmentStatus = useMemo(() => {
    if (isSubmittingVoice) {
      return "Uploading voice enrollment..."
    }
    if (isRecording) {
      return `Recording... ${timeLeft}s remaining`
    }
    if (audioBlob) {
      return "Enrollment clip captured. Ready to upload."
    }
    return "Ready to record a 20 second calibration clip"
  }, [audioBlob, isRecording, isSubmittingVoice, timeLeft])

  const persistDoctorProfile = async () => {
    if (!session?.access_token) {
      return
    }

    await authorizedJsonFetch(session.access_token, "/doctors/me", {
      method: "PUT",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({
        name: fullName,
        hospital_name: hospitalName,
        medical_specialty: medicalSpecialty,
      }),
    })
  }

  const handleSaveProfile = async () => {
    if (!session?.access_token) {
      return
    }

    setIsSavingProfile(true)
    setFeedback(null)
    setError(null)
    try {
      await persistDoctorProfile()
      setFeedback("Clinical details saved.")
      toast({ type: "success", title: "Settings Saved", description: "Clinical details were updated." })
    } catch (saveError) {
      setError(saveError instanceof Error ? saveError.message : "Settings could not be saved.")
    } finally {
      setIsSavingProfile(false)
    }
  }

  const stopRecording = async () => {
    const recorder = mediaRecorderRef.current
    if (recorder && recorder.state !== "inactive") {
      recorder.stop()
    }
    streamRef.current?.getTracks().forEach((track) => track.stop())
    streamRef.current = null
    setIsRecording(false)
  }

  const handleStartRecording = async () => {
    try {
      setError(null)
      setFeedback(null)
      setAudioBlob(null)
      setTimeLeft(ENROLLMENT_SECONDS)
      chunksRef.current = []

      const stream = await navigator.mediaDevices.getUserMedia({ audio: true })
      const recorder = new MediaRecorder(stream, { mimeType: "audio/webm" })
      streamRef.current = stream
      mediaRecorderRef.current = recorder

      recorder.ondataavailable = (event) => {
        if (event.data.size > 0) {
          chunksRef.current.push(event.data)
        }
      }

      recorder.onstop = () => {
        const blob = new Blob(chunksRef.current, { type: "audio/webm" })
        setAudioBlob(blob.size > 0 ? blob : null)
      }

      recorder.start()
      setIsRecording(true)
    } catch (recordingError) {
      setError(recordingError instanceof Error ? recordingError.message : "Microphone access failed.")
    }
  }

  const handleSubmitEnrollment = async () => {
    if (!audioBlob || !session?.access_token) {
      return
    }

    setIsSubmittingVoice(true)
    setError(null)
    setFeedback(null)

    try {
      await persistDoctorProfile()

      const formData = new FormData()
      formData.append("audio", audioBlob, "voice-enrollment.webm")
      formData.append("audio_format", "webm")

      const response = await fetch(`${publicEnv.backendUrl}/enroll-voice`, {
        method: "POST",
        headers: {
          Authorization: `Bearer ${session.access_token}`,
        },
        body: formData,
      })

      if (!response.ok) {
        const message = await response.text()
        throw new Error(message || "Voice enrollment failed.")
      }

      setFeedback("Voice enrollment completed.")
      toast({ type: "success", title: "Voice Setup Saved", description: "Calibration and enrollment are complete." })
    } catch (submitError) {
      const message =
        submitError instanceof TypeError
          ? `Voice enrollment could not reach the backend at ${publicEnv.backendUrl}. Check that FastAPI is running and that CORS allows your current web origin.`
          : submitError instanceof Error
            ? submitError.message
            : `Voice enrollment failed. Check NEXT_PUBLIC_BACKEND_URL (${publicEnv.backendUrl}) and the FastAPI server.`
      setError(message)
    } finally {
      setIsSubmittingVoice(false)
    }
  }

  return (
    <div className="mx-auto max-w-5xl space-y-6 pb-12">
      <div className="space-y-2">
        <h1 className="font-heading text-3xl font-bold text-navy">Account & Clinical Settings</h1>
        <p className="text-navy/60">Manage clinic identity and voice enrollment from one settings dashboard.</p>
      </div>

      <div className="grid gap-6 xl:grid-cols-[1.05fr_0.95fr]">
        <Card className="border-none bg-white shadow-soft">
          <CardHeader>
            <CardTitle className="font-heading text-2xl font-bold text-navy">Clinical Details</CardTitle>
            <CardDescription>Hospital branding, specialty, and account metadata used throughout the workspace.</CardDescription>
          </CardHeader>
          <CardContent className="space-y-5">
            <div className="space-y-2">
              <label className="text-sm font-medium text-navy">Doctor Name</label>
              <Input onChange={(event) => setFullName(event.target.value)} placeholder="Dr. Arjun Mehta" value={fullName} />
            </div>
            <div className="space-y-2">
              <label className="text-sm font-medium text-navy">Hospital Name</label>
              <Input onChange={(event) => setHospitalName(event.target.value)} placeholder="Apollo Hospital" value={hospitalName} />
            </div>
            <div className="space-y-2">
              <label className="text-sm font-medium text-navy">Medical Specialty</label>
              <Input onChange={(event) => setMedicalSpecialty(event.target.value)} placeholder="Internal Medicine" value={medicalSpecialty} />
            </div>
            <div className="flex justify-end border-t border-teal/10 pt-4">
              <Button className="bg-[#2F4156] text-white hover:bg-[#2F4156]/90" disabled={isSavingProfile} onClick={handleSaveProfile}>
                <Save className="mr-2 h-4 w-4" /> {isSavingProfile ? "Saving..." : "Save Clinical Details"}
              </Button>
            </div>
          </CardContent>
        </Card>

        <Card className="border-none bg-white shadow-soft">
          <CardHeader>
            <CardTitle className="font-heading text-2xl font-bold text-navy">Voice Setup</CardTitle>
            <CardDescription>Calibration and enrollment now live directly inside settings.</CardDescription>
          </CardHeader>
          <CardContent className="space-y-6">
            <div className="space-y-3 rounded-xl border border-sky-blue/30 bg-sky-blue/15 p-4">
              <p className="text-sm font-medium text-teal">Read these sample lines during enrollment:</p>
              <ul className="space-y-2 text-sm text-navy/75">
                {GUIDED_SENTENCES.map((sentence) => (
                  <li key={sentence} className="flex gap-2">
                    <span className="font-semibold text-teal">-</span>
                    <span>{sentence}</span>
                  </li>
                ))}
              </ul>
            </div>

            <div className="flex flex-col items-center justify-center gap-4 rounded-2xl border border-dashed border-teal/20 bg-beige/30 px-4 py-6 text-center">
              <div className={`relative flex h-24 w-24 items-center justify-center ${isRecording ? "animate-pulse" : ""}`}>
                {isRecording ? (
                  <>
                    <div className="absolute inset-0 rounded-full bg-teal/20 animate-ping"></div>
                    <div className="absolute inset-2 rounded-full bg-teal/30 animate-pulse"></div>
                  </>
                ) : null}
                <button
                  className={`relative z-10 flex h-16 w-16 items-center justify-center rounded-full text-white transition-all duration-300 ${
                    isRecording ? "bg-teal shadow-[0_0_20px_rgba(86,124,128,0.6)]" : "bg-[#2F4156] hover:bg-[#2F4156]/90"
                  }`}
                  onClick={isRecording ? () => void stopRecording() : () => void handleStartRecording()}
                  type="button"
                >
                  {isRecording ? <UploadCloud className="h-6 w-6 animate-bounce" /> : <Mic className="h-6 w-6" />}
                </button>
              </div>

              <div className="min-h-6 text-sm font-medium text-teal">{enrollmentStatus}</div>
              {audioBlob && !isRecording ? (
                <div className="inline-flex items-center gap-2 rounded-full bg-emerald-50 px-4 py-2 text-sm font-medium text-emerald-700">
                  <CheckCircle className="h-4 w-4" /> Clip ready for upload
                </div>
              ) : null}

              <Button className="w-full bg-teal text-white hover:bg-teal/90" disabled={!audioBlob || isSubmittingVoice} onClick={handleSubmitEnrollment}>
                <Stethoscope className="mr-2 h-4 w-4" /> {isSubmittingVoice ? "Submitting..." : "Finish Enrollment"}
              </Button>
            </div>
          </CardContent>
        </Card>
      </div>

      {feedback ? <div className="rounded-lg border border-emerald-200 bg-emerald-50 px-4 py-3 text-sm text-emerald-700">{feedback}</div> : null}
      {error ? <div className="rounded-lg border border-red-200 bg-red-50 px-4 py-3 text-sm text-red-700">{error}</div> : null}
    </div>
  )
}
