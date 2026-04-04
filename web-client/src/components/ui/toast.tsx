"use client"

import React, { useEffect, useState } from "react"
import { Check, X, AlertCircle, Info } from "lucide-react"
import { Card, CardContent } from "@/components/watermelon/Card"

type ToastType = "success" | "error" | "info"

interface Toast {
  id: string
  type: ToastType
  title?: string
  message: string
  description?: string
  duration?: number
}

type ToastOptions = {
  type?: ToastType
  title: string
  description?: string
  duration?: number
}

interface ToastContextType {
  showToast: (type: ToastType, message: string, duration?: number) => void
  toast: (options: ToastOptions) => void
}

export const ToastContext = React.createContext<ToastContextType | null>(null)

export function useToast() {
  const context = React.useContext(ToastContext)
  if (!context) {
    throw new Error("useToast must be used within a ToastProvider")
  }
  return context
}

export function ToastProvider({ children }: { children: React.ReactNode }) {
  const [toasts, setToasts] = useState<Toast[]>([])

  const enqueueToast = (toast: Toast) => {
    const { id, duration = 3000 } = toast

    setToasts(prev => [...prev, toast])

    if (duration > 0) {
      setTimeout(() => {
        setToasts(prev => prev.filter(toast => toast.id !== id))
      }, duration)
    }
  }

  const showToast = (type: ToastType, message: string, duration = 3000) => {
    const id = Math.random().toString(36).substr(2, 9)
    enqueueToast({ id, type, message, duration })
  }

  const toast = ({ type = "info", title, description, duration = 3000 }: ToastOptions) => {
    const id = Math.random().toString(36).substr(2, 9)
    enqueueToast({
      id,
      type,
      title,
      message: title,
      description,
      duration,
    })
  }

  const removeToast = (id: string) => {
    setToasts(prev => prev.filter(toast => toast.id !== id))
  }

  return (
    <ToastContext.Provider value={{ showToast, toast }}>
      {children}
      <div className="fixed bottom-4 right-4 z-50 space-y-2">
        {toasts.map(toast => (
          <ToastCard key={toast.id} toast={toast} onClose={() => removeToast(toast.id)} />
        ))}
      </div>
    </ToastContext.Provider>
  )
}

function ToastCard({ toast, onClose }: { toast: Toast; onClose: () => void }) {
  const [isVisible, setIsVisible] = useState(false)

  useEffect(() => {
    setIsVisible(true)
  }, [])

  const getIcon = () => {
    switch (toast.type) {
      case "success":
        return <Check className="h-5 w-5 text-emerald-600" />
      case "error":
        return <AlertCircle className="h-5 w-5 text-red-600" />
      case "info":
        return <Info className="h-5 w-5 text-blue-600" />
    }
  }

  const getBorderColor = () => {
    switch (toast.type) {
      case "success":
        return "border-emerald-200 bg-emerald-50"
      case "error":
        return "border-red-200 bg-red-50"
      case "info":
        return "border-blue-200 bg-blue-50"
    }
  }

  return (
    <Card className={`min-w-[300px] max-w-md transition-all duration-300 ${isVisible ? 'translate-x-0 opacity-100' : 'translate-x-full opacity-0'} ${getBorderColor()}`}>
      <CardContent className="flex items-center gap-3 p-4">
        {getIcon()}
        <div className="flex-1">
          <p className="text-sm font-medium text-navy">{toast.title || toast.message}</p>
          {toast.description ? <p className="mt-1 text-sm text-navy/70">{toast.description}</p> : null}
        </div>
        <button
          className="text-navy/40 hover:text-navy/60 transition-colors"
          onClick={onClose}
        >
          <X className="h-4 w-4" />
        </button>
      </CardContent>
    </Card>
  )
}
