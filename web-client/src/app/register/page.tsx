"use client"

import React, { useEffect, useMemo, useRef, useState } from "react"
import { useRouter } from "next/navigation"
import { CheckCircle, Mic, Stethoscope, UploadCloud } from "lucide-react"

import { useAuth } from "@/components/providers/supabase-auth-provider"
import { Button } from "@/components/watermelon/Button"
import { Card, CardContent, CardDescription, CardFooter, CardHeader, CardTitle } from "@/components/watermelon/Card"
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
  hospital_name?: string | null
  medical_specialty?: string | null
}

export default function RegisterPage() {
  const router = useRouter()
  const { session, user } = useAuth()
  const [step, setStep] = useState<"form" | "voice_enroll">("form")
  const [fullName, setFullName] = useState("")
  const [clinic, setClinic] = useState("")
  const [specialty, setSpecialty] = useState("")
  const [isRecording, setIsRecording] = useState(false)
  const [timeLeft, setTimeLeft] = useState(ENROLLMENT_SECONDS)
  const [audioBlob, setAudioBlob] = useState<Blob | null>(null)
  const [isSubmitting, setIsSubmitting] = useState(false)
  const [feedback, setFeedback] = useState<string | null>(null)
  const [error, setError] = useState<string | null>(null)

  const mediaRecorderRef = useRef<MediaRecorder | null>(null)
  const streamRef = useRef<MediaStream | null>(null)
  const chunksRef = useRef<BlobPart[]>([])

  useEffect(() => {
    setFullName((user?.user_metadata?.full_name as string | undefined) || "")
  }, [user?.user_metadata?.full_name])

  useEffect(() => {
    if (!session?.access_token) {
      return
    }

    authorizedJsonFetch<DoctorProfile>(session.access_token, "/doctors/me")
      .then((profile) => {
        setFullName(profile.name || (user?.user_metadata?.full_name as string | undefined) || "")
        setClinic(profile.hospital_name || "")
        setSpecialty(profile.medical_specialty || "")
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

  const canFinish = Boolean(audioBlob) && !isSubmitting
  const enrollmentStatus = useMemo(() => {
    if (isSubmitting) {
      return "Uploading voice enrollment..."
    }
    if (isRecording) {
      return `Recording... ${timeLeft}s remaining`
    }
    if (audioBlob) {
      return "Enrollment clip captured. Ready to upload."
    }
    return "Ready to record (20 seconds)"
  }, [audioBlob, isRecording, isSubmitting, timeLeft])

  const persistDoctorProfile = async () => {
    if (!session?.access_token) {
      return
    }

    await authorizedJsonFetch(session.access_token, "/doctors/me", {
      method: "PUT",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({
        name: fullName,
        hospital_name: clinic,
        medical_specialty: specialty,
      }),
    })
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

  const handleContinueToVoiceSetup = async () => {
    try {
      setError(null)
      await persistDoctorProfile()
      setStep("voice_enroll")
    } catch (saveError) {
      setError(saveError instanceof Error ? saveError.message : "Doctor profile could not be saved.")
    }
  }

  const handleSubmitEnrollment = async () => {
    if (!audioBlob || !session?.access_token) {
      return
    }

    setIsSubmitting(true)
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

      setFeedback("Enrollment Successful")
      window.setTimeout(() => router.push("/dashboard"), 900)
    } catch (submitError) {
      const message =
        submitError instanceof TypeError
          ? `Voice enrollment could not reach the backend at ${publicEnv.backendUrl}. Check that FastAPI is running and that CORS allows your current web origin.`
          : submitError instanceof Error
            ? submitError.message
            : `Voice enrollment failed. Check NEXT_PUBLIC_BACKEND_URL (${publicEnv.backendUrl}) and the FastAPI server.`
      setError(message)
    } finally {
      setIsSubmitting(false)
    }
  }

  return (
    <div className="flex min-h-screen items-center justify-center bg-beige p-4">
      <Card className="w-full max-w-md border-none bg-white shadow-soft transition-all duration-300">
        {step === "form" && (
          <>
            <CardHeader className="space-y-4 text-center">
              <div className="mx-auto flex h-14 w-14 items-center justify-center rounded-full bg-navy/10 p-3">
                <Stethoscope className="h-8 w-8 text-navy" />
              </div>
              <div>
                <CardTitle className="text-2xl font-bold">Doctor Enrollment</CardTitle>
                <CardDescription>Confirm your profile, then record a 20 second calibration sample.</CardDescription>
              </div>
            </CardHeader>
            <CardContent className="space-y-4">
              <div className="space-y-2">
                <label className="text-sm font-medium text-navy">Full Name</label>
                <Input placeholder="Dr. Arjun Mehta" value={fullName} onChange={(event) => setFullName(event.target.value)} />
              </div>
              <div className="space-y-2">
                <label className="text-sm font-medium text-navy">Hospital / Clinic</label>
                <Input placeholder="Apollo Hospital" value={clinic} onChange={(event) => setClinic(event.target.value)} />
              </div>
              <div className="space-y-2">
                <label className="text-sm font-medium text-navy">Specialty</label>
                <Input placeholder="General Physician" value={specialty} onChange={(event) => setSpecialty(event.target.value)} />
              </div>
              {error ? <div className="rounded-lg border border-red-200 bg-red-50 px-4 py-3 text-sm font-medium text-red-700">{error}</div> : null}
            </CardContent>
            <CardFooter>
              <Button className="h-12 w-full text-lg" onClick={handleContinueToVoiceSetup}>
                Continue to Voice Setup
              </Button>
            </CardFooter>
          </>
        )}

        {step === "voice_enroll" && (
          <>
            <CardHeader className="text-center">
              <CardTitle className="text-2xl font-bold">Voice Model Training</CardTitle>
              <CardDescription>
                Recording begins only when you tap the mic. The clip is uploaded as multipart form-data to the FastAPI backend.
              </CardDescription>
            </CardHeader>
            <CardContent className="space-y-6">
              <div className="space-y-3 rounded-lg border border-sky-blue/30 bg-sky-blue/20 p-4">
                <p className="mb-2 block text-sm font-medium text-teal">Please read the following:</p>
                <ul className="space-y-2 text-sm text-navy">
                  {GUIDED_SENTENCES.map((sentence, index) => (
                    <li key={index} className="flex gap-2">
                      <span className="font-semibold text-teal">-</span>
                      <span>{sentence}</span>
                    </li>
                  ))}
                </ul>
              </div>

              <div className="flex flex-col items-center justify-center space-y-4 py-4">
                <div className={`relative flex h-24 w-24 items-center justify-center ${isRecording ? "animate-pulse" : ""}`}>
                  {isRecording ? (
                    <>
                      <div className="absolute inset-0 rounded-full bg-teal/20 animate-ping"></div>
                      <div className="absolute inset-2 rounded-full bg-teal/30 animate-pulse"></div>
                    </>
                  ) : null}
                  <button
                    className={`relative z-10 flex h-16 w-16 items-center justify-center rounded-full text-white transition-all duration-300 ${
                      isRecording ? "bg-teal shadow-[0_0_20px_rgba(86,124,128,0.6)]" : "bg-navy hover:bg-navy/90"
                    }`}
                    onClick={isRecording ? () => void stopRecording() : () => void handleStartRecording()}
                    type="button"
                  >
                    {isRecording ? <UploadCloud className="h-6 w-6 animate-bounce" /> : <Mic className="h-6 w-6" />}
                  </button>
                </div>

                <div className="h-6 text-center">
                  {audioBlob && !isRecording ? (
                    <span className="flex items-center gap-1 text-sm font-semibold text-emerald-600">
                      <CheckCircle className="h-4 w-4" /> Enrollment clip ready
                    </span>
                  ) : (
                    <span className="text-sm font-semibold text-teal">{enrollmentStatus}</span>
                  )}
                </div>
              </div>

              {feedback ? <div className="rounded-lg border border-emerald-200 bg-emerald-50 px-4 py-3 text-sm font-medium text-emerald-700">{feedback}</div> : null}
              {error ? <div className="rounded-lg border border-red-200 bg-red-50 px-4 py-3 text-sm font-medium text-red-700">{error}</div> : null}
            </CardContent>
            <CardFooter className="flex gap-3">
              <Button className="flex-1" onClick={() => setStep("form")} variant="outline">
                Back
              </Button>
              <Button className="flex-1" disabled={!canFinish} onClick={handleSubmitEnrollment} variant="shimmer">
                {isSubmitting ? "Submitting..." : "Finish Enrollment"}
              </Button>
            </CardFooter>
          </>
        )}
      </Card>
    </div>
  )
}
