"use client"

export const dynamic = "force-dynamic"

import React, { useEffect, useMemo, useRef, useState } from "react"
import { useParams, useRouter, useSearchParams } from "next/navigation"
import { Download, Edit, FileText, Loader2, Mic, Save, X } from "lucide-react"

import { useAuth } from "@/components/providers/supabase-auth-provider"
import { Dialog } from "@/components/watermelon/Dialog"
import { Button } from "@/components/watermelon/Button"
import { Card, CardContent, CardHeader, CardTitle } from "@/components/watermelon/Card"
import { MorphingButton } from "@/components/ui/morphing-button"
import { useToast } from "@/components/ui/toast"
import { useMedicalStore } from "@/store/useMedicalStore"
import { authorizedBlobFetch, authorizedJsonFetch } from "@/lib/backend"
import { toWebSocketUrl } from "@/lib/env"

type TranscriptEntry = {
  id: string
  speaker: string
  text: string
  isFinal: boolean
  timestamp: number
}

type VisitPayload = {
  id: string
  patient_id?: string | null
  soap_json?: Record<string, unknown> | null
  billing_codes?: Array<Record<string, string>>
  transcript_history?: Array<{
    speaker?: string
    text?: string
    is_final?: boolean
    timestamp?: number
  }>
}

type PatientPayload = {
  id: string
  name?: string
}

export default function LiveVisitPage() {
  const preferredMimeType = "audio/webm;codecs=opus"
  const recorderChunkMs = 4000
  const router = useRouter()
  const params = useParams<{ id: string }>()
  const searchParams = useSearchParams()
  const patientId = searchParams.get("patientId")
  const visitId = String(params.id)

  const { session, isLoading } = useAuth()
  const { patients, currentPatient, setCurrentPatient } = useMedicalStore()
  const { showToast, toast } = useToast()

  const [patientName, setPatientName] = useState<string>(currentPatient?.name || "Patient")
  const [transcripts, setTranscripts] = useState<TranscriptEntry[]>([])
  const [soapResponse, setSoapResponse] = useState("")
  const [savedSoapResponse, setSavedSoapResponse] = useState("")
  const [isRecording, setIsRecording] = useState(false)
  const [isProcessing, setIsProcessing] = useState(false)
  const [isPreparing, setIsPreparing] = useState(false)
  const [isEditingSoap, setIsEditingSoap] = useState(false)
  const [isSavingSoap, setIsSavingSoap] = useState(false)
  const [isEndingVisit, setIsEndingVisit] = useState(false)
  const [wsStatus, setWsStatus] = useState<"disconnected" | "connecting" | "open">("disconnected")
  const [dialogMessage, setDialogMessage] = useState<string | null>(null)

  const wsRef = useRef<WebSocket | null>(null)
  const mediaRecorderRef = useRef<MediaRecorder | null>(null)
  const mediaStreamRef = useRef<MediaStream | null>(null)
  const reconnectAttemptedRef = useRef(false)
  const intentionalCloseRef = useRef(false)

  useEffect(() => {
    if (!currentPatient && patientId) {
      const found = patients.find((patient) => patient.id === patientId)
      if (found) {
        setCurrentPatient(found)
        setPatientName(found.name)
      }
    }
  }, [currentPatient, patientId, patients, setCurrentPatient])

  useEffect(() => {
    if (isLoading || !session?.access_token) {
      return
    }

    if (!patientId) {
      setDialogMessage("This visit is missing a patient id, so the real-time session cannot start.")
      return
    }

    const token = session.access_token

    authorizedJsonFetch<PatientPayload>(token, `/patients/${patientId}`)
      .then((patient) => setPatientName(patient.name || "Patient"))
      .catch(() => undefined)

    authorizedJsonFetch<VisitPayload>(token, `/visits/${visitId}`)
      .then((visit) => {
        if (visit.transcript_history?.length) {
          setTranscripts(
            visit.transcript_history.map((entry, index) => ({
              id: `${visit.id}-${index}`,
              speaker: entry.speaker || "Unknown",
              text: entry.text || "",
              isFinal: Boolean(entry.is_final),
              timestamp: Number(entry.timestamp || index),
            })),
          )
        }

        if (visit.soap_json) {
          const formattedSoap = JSON.stringify(visit.soap_json, null, 2)
          setSoapResponse(formattedSoap)
          setSavedSoapResponse(formattedSoap)
        }
      })
      .catch(() => undefined)
  }, [isLoading, patientId, session?.access_token, visitId])

  useEffect(() => {
    return () => {
      intentionalCloseRef.current = true
      wsRef.current?.close()
      mediaRecorderRef.current?.stop()
      mediaStreamRef.current?.getTracks().forEach((track) => track.stop())
    }
  }, [])

  const connectWebSocket = async (token: string) => {
    setWsStatus("connecting")

    const socketUrl = new URL(toWebSocketUrl(`/ws/stream/${visitId}`))
    socketUrl.searchParams.set("token", token)
    if (patientId) {
      socketUrl.searchParams.set("patient_id", patientId)
    }

    const socket = new WebSocket(socketUrl)
    socket.binaryType = "arraybuffer"

    socket.onopen = () => {
      reconnectAttemptedRef.current = false
      setWsStatus("open")
      socket.send(
        JSON.stringify({
          type: "CONFIG",
          audio_format: "webm",
          mime_type: preferredMimeType,
          chunk_ms: recorderChunkMs,
          stream_mode: "buffered",
        }),
      )
    }

    socket.onmessage = (event) => {
      try {
        const data = JSON.parse(event.data)

        if (data.type === "SUMMARY_READY") {
          setIsProcessing(false)
          const formattedSoap = JSON.stringify(data.payload?.soap_json || data.payload || {}, null, 2)
          setSoapResponse(formattedSoap)
          setSavedSoapResponse(formattedSoap)
          setIsEditingSoap(false)
          return
        }

        if (data.type === "error") {
          setIsProcessing(false)
          setDialogMessage(data.message || "The live stream reported an error.")
          return
        }

        if (typeof data.text === "string") {
          setTranscripts((previous) => [
            ...previous,
            {
              id: `${Date.now()}-${previous.length}`,
              speaker: data.speaker || "Unknown",
              text: data.text,
              isFinal: Boolean(data.is_final),
              timestamp: Number(data.timestamp || previous.length),
            },
          ])
        }
      } catch {
        return
      }
    }

    socket.onclose = () => {
      wsRef.current = null
      setWsStatus("disconnected")

      if (!intentionalCloseRef.current && !reconnectAttemptedRef.current) {
        reconnectAttemptedRef.current = true
        window.setTimeout(() => {
          void connectWebSocket(token)
        }, 900)
        return
      }

      if (!intentionalCloseRef.current) {
        setDialogMessage("The live transcription socket closed unexpectedly. Please reconnect and try again.")
      }
    }

    socket.onerror = () => {
      setWsStatus("disconnected")
    }

    wsRef.current = socket
    return socket
  }

  const ensureVisit = async () => {
    if (!session?.access_token || !patientId) {
      throw new Error("Missing authenticated session or patient context.")
    }

    await authorizedJsonFetch(session.access_token, `/visits/ensure/${visitId}?patient_id=${patientId}`)
  }

  const startRecording = async () => {
    if (!session?.access_token) {
      router.replace("/sign-in")
      return
    }

    try {
      setDialogMessage(null)
      setIsPreparing(true)
      intentionalCloseRef.current = false
      await ensureVisit()

      if (!wsRef.current || wsRef.current.readyState !== WebSocket.OPEN) {
        await connectWebSocket(session.access_token)
      }

      const stream = await navigator.mediaDevices.getUserMedia({ audio: true })
      const mimeType = MediaRecorder.isTypeSupported(preferredMimeType) ? preferredMimeType : "audio/webm"
      const recorder = new MediaRecorder(stream, { mimeType })
      mediaStreamRef.current = stream
      mediaRecorderRef.current = recorder

      recorder.ondataavailable = async (event) => {
        if (event.data.size <= 0) {
          return
        }

        const currentSocket = wsRef.current
        if (!currentSocket || currentSocket.readyState !== WebSocket.OPEN) {
          return
        }

        const buffer = await event.data.arrayBuffer()
        currentSocket.send(buffer)
      }

      recorder.start(recorderChunkMs)
      setIsRecording(true)
    } catch (error) {
      setDialogMessage(error instanceof Error ? error.message : "Unable to start recording.")
    } finally {
      setIsPreparing(false)
    }
  }

  const stopRecording = () => {
    setIsRecording(false)
    setIsProcessing(true)

    mediaRecorderRef.current?.stop()
    mediaStreamRef.current?.getTracks().forEach((track) => track.stop())
    mediaStreamRef.current = null

    const currentSocket = wsRef.current
    if (currentSocket?.readyState === WebSocket.OPEN) {
      currentSocket.send(JSON.stringify({ action: "FINISH" }))
      return
    }

    setIsProcessing(false)
    setDialogMessage("The stream disconnected before finalization. Please reconnect and try again.")
  }

  const handleToggleRecording = () => {
    if (isRecording) {
      stopRecording()
      return
    }

    void startRecording()
  }

  const handleDownloadPdf = async () => {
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
    } catch (error) {
      setDialogMessage(error instanceof Error ? error.message : "PDF download failed.")
    }
  }

  const handleSaveSoap = async () => {
    if (!session?.access_token) {
      return
    }

    let parsedSoap: Record<string, unknown>
    try {
      parsedSoap = JSON.parse(soapResponse)
    } catch {
      showToast("error", "SOAP JSON is invalid. Fix the formatting before saving.")
      return
    }

    setIsSavingSoap(true)
    try {
      const updatedVisit = await authorizedJsonFetch<VisitPayload>(session.access_token, `/visits/${visitId}/update-soap`, {
        method: "POST",
        body: JSON.stringify({ soap_json: parsedSoap }),
      })

      const formattedSoap = JSON.stringify(updatedVisit.soap_json || parsedSoap, null, 2)
      setSoapResponse(formattedSoap)
      setSavedSoapResponse(formattedSoap)
      setIsEditingSoap(false)
      toast({ type: "success", title: "SOAP Note Updated", description: "Changes were saved and synced." })
    } catch (error) {
      console.error("Failed to save SOAP note:", error)
      showToast("error", "Failed to save SOAP note")
    } finally {
      setIsSavingSoap(false)
    }
  }

  const handleCancelSoapEdit = () => {
    setSoapResponse(savedSoapResponse)
    setIsEditingSoap(false)
  }

  const handleEndVisit = async () => {
    if (!session?.access_token) {
      return
    }

    setIsEndingVisit(true)
    try {
      await authorizedJsonFetch(session.access_token, `/visits/${visitId}/complete`, { method: "POST" })
      toast({ type: "success", title: "Visit Completed", description: "The patient was removed from the active queue." })
      router.push("/dashboard")
    } catch (error) {
      console.error("Failed to end visit:", error)
      showToast("error", "Visit could not be completed")
    } finally {
      setIsEndingVisit(false)
    }
  }

  const transcriptPlaceholder = useMemo(() => {
    if (isPreparing) {
      return "Preparing the visit handshake..."
    }
    if (isProcessing) {
      return "Generating SOAP summary..."
    }
    return "Start recording to begin transcribing..."
  }, [isPreparing, isProcessing])

  return (
    <>
      <div className="flex h-[calc(100vh-8rem)] gap-6 overflow-hidden">
        <Card className="flex h-full flex-1 flex-col overflow-hidden rounded-r-none border-none border-r border-teal/10 bg-white shadow-sm">
          <CardHeader className="flex shrink-0 flex-row items-center justify-between border-b border-navy/10 bg-navy/5 px-6 py-4">
            <CardTitle className="flex items-center gap-2 text-lg">
              <Mic className={`h-5 w-5 ${wsStatus === "open" ? "animate-pulse text-teal" : "text-navy"}`} />
              Live Transcript
            </CardTitle>
            <div className="flex items-center gap-2 text-xs font-semibold text-navy/50">
              <span className={`h-2 w-2 rounded-full ${wsStatus === "open" ? "bg-emerald-500" : wsStatus === "connecting" ? "bg-amber-400 animate-pulse" : "bg-red-500"}`}></span>
              {patientName} · {wsStatus}
            </div>
          </CardHeader>
          <CardContent className="flex-1 space-y-4 overflow-y-auto p-6">
            {transcripts.length === 0 ? (
              <div className="flex h-full flex-col items-center justify-center gap-2 text-navy/40">
                <FileText className="h-12 w-12 opacity-20" />
                <p>{transcriptPlaceholder}</p>
              </div>
            ) : null}
            {transcripts.map((entry) => (
              <div key={entry.id} className="mb-4 flex flex-col last:mb-0">
                <div className="mb-1 flex items-center gap-2">
                  <span
                    className={`rounded px-2 py-0.5 text-xs font-bold ${
                      entry.speaker === "Doctor" ? "bg-teal/10 text-teal" : entry.speaker === "Patient" ? "bg-sky-blue/20 text-navy" : "bg-navy/10 text-navy/70"
                    }`}
                  >
                    {entry.speaker}
                  </span>
                  <span className="text-[10px] text-navy/40">{entry.isFinal ? "Final" : "Draft"}</span>
                </div>
                <p className="text-sm text-navy/80">{entry.text}</p>
              </div>
            ))}
          </CardContent>
        </Card>

        <div className="flex w-[450px] shrink-0 flex-col gap-6 overflow-y-auto pb-2 pr-2">
          <Card className="shrink-0 border-none bg-white shadow-sm">
            <CardContent className="p-6">
              <div className="flex flex-col items-center justify-center gap-6 py-4">
                <div className="-mt-4 flex w-full flex-col items-center justify-center">
                  <MorphingButton isRecording={isRecording && wsStatus === "open"} onToggle={handleToggleRecording} />
                </div>
                <div className="space-y-1 text-center">
                  <h3 className="font-heading text-lg font-semibold text-navy">Visit Processing</h3>
                  <p className="text-sm text-navy/60">Streams 4 second `audio/webm;codecs=opus` chunks to the Stitcher engine.</p>
                </div>

                <Button className="mt-2 h-12 w-full" disabled={isRecording || isPreparing || isProcessing} variant="shimmer">
                  {isPreparing ? (
                    <><Loader2 className="mr-2 h-5 w-5 animate-spin" /> Preparing Session...</>
                  ) : isProcessing ? (
                    <><Loader2 className="mr-2 h-5 w-5 animate-spin" /> Generating SOAP...</>
                  ) : (
                    <>Stop recording to trigger SOAP finalization</>
                  )}
                </Button>
                <Button
                  className="h-11 w-full border-[#567C80] text-[#567C80] hover:bg-[#567C80]/5 hover:text-[#567C80]"
                  disabled={isRecording || isPreparing || isProcessing || isSavingSoap || isEndingVisit}
                  onClick={handleEndVisit}
                  variant="outline"
                >
                  {isEndingVisit ? "Ending Visit..." : "End Visit"}
                </Button>
              </div>
            </CardContent>
          </Card>

          <Card className="flex h-full min-h-[300px] flex-1 flex-col border-none bg-white shadow-sm">
            <CardHeader className="flex shrink-0 flex-row items-center justify-between border-b border-navy/10 bg-navy/5 px-6 py-4">
              <CardTitle className="flex items-center gap-2 text-sm font-bold text-navy">
                <FileText className="h-4 w-4 text-teal" /> Draft SOAP Note
              </CardTitle>
              {soapResponse ? (
                <div className="flex items-center gap-2">
                  {!isEditingSoap ? (
                    <>
                      <Button className="h-9 text-xs" disabled={isSavingSoap} onClick={() => setIsEditingSoap(true)} variant="outline">
                        <Edit className="mr-2 h-4 w-4" /> Edit
                      </Button>
                      <Button className="h-9 text-xs" disabled={isSavingSoap} onClick={handleDownloadPdf} variant="outline">
                        <Download className="mr-2 h-4 w-4" /> Download
                      </Button>
                    </>
                  ) : (
                    <>
                      <Button className="h-9 text-xs text-teal hover:bg-teal/5" disabled={isSavingSoap} onClick={handleCancelSoapEdit} variant="ghost">
                        <X className="mr-2 h-4 w-4" /> Cancel
                      </Button>
                      <Button className="h-9 bg-[#2F4156] text-xs text-white hover:bg-[#2F4156]/90" disabled={isSavingSoap} onClick={handleSaveSoap}>
                        <Save className="mr-2 h-4 w-4" /> {isSavingSoap ? "Saving..." : "Save"}
                      </Button>
                      <Button className="h-9 text-xs" disabled={isSavingSoap} onClick={handleDownloadPdf} variant="outline">
                        <Download className="mr-2 h-4 w-4" /> Download
                      </Button>
                    </>
                  )}
                </div>
              ) : null}
            </CardHeader>
            <CardContent className="flex h-full flex-1 flex-col p-0">
              <textarea
                className="flex-1 resize-none border-0 bg-white p-6 font-body text-sm leading-relaxed text-navy placeholder:text-navy/30 focus:outline-none focus:ring-0 disabled:cursor-default disabled:bg-white"
                disabled={!isEditingSoap}
                onChange={(event) => setSoapResponse(event.target.value)}
                placeholder="AI generated clinical notes will appear here. You can manually edit them before saving."
                value={soapResponse}
              />
              {soapResponse && isEditingSoap ? (
                <div className="flex shrink-0 gap-3 border-t border-teal/10 bg-gray-50 p-4">
                  <Button className="flex-1 text-xs text-teal hover:bg-teal/5" disabled={isSavingSoap} onClick={handleCancelSoapEdit} variant="ghost">
                    <X className="mr-2 h-4 w-4" /> Cancel
                  </Button>
                  <Button className="flex-1 bg-[#2F4156] text-xs text-white hover:bg-[#2F4156]/90" disabled={isSavingSoap} onClick={handleSaveSoap}>
                    <Save className="mr-2 h-4 w-4" /> {isSavingSoap ? "Saving..." : "Save Changes"}
                  </Button>
                </div>
              ) : null}
            </CardContent>
          </Card>
        </div>
      </div>

      <Dialog description="The realtime session needs attention." isOpen={Boolean(dialogMessage)} onClose={() => setDialogMessage(null)} title="Connection Error">
        <div className="space-y-4">
          <p className="text-sm text-navy/70">{dialogMessage}</p>
          <Button className="w-full" onClick={() => setDialogMessage(null)}>Dismiss</Button>
        </div>
      </Dialog>
    </>
  )
}
