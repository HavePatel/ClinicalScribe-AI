import * as React from "react"
import { X } from "lucide-react"

interface DialogProps {
  isOpen: boolean
  onClose: () => void
  title: string
  description?: string
  children: React.ReactNode
}

export function Dialog({ isOpen, onClose, title, description, children }: DialogProps) {
  if (!isOpen) return null

  return (
    <div className="fixed inset-0 z-50 flex items-center justify-center p-4">
      {/* Backdrop */}
      <div 
        className="fixed inset-0 bg-navy/40 backdrop-blur-sm transition-opacity" 
        onClick={onClose} 
      />
      {/* Modal */}
      <div className="relative z-50 w-full max-w-lg rounded-xl bg-white p-6 shadow-soft transition-all">
        <button 
          onClick={onClose}
          className="absolute right-4 top-4 text-navy/50 hover:text-navy"
        >
          <X className="h-5 w-5" />
        </button>
        <div className="mb-5 space-y-1">
          <h2 className="font-heading text-2xl font-semibold text-navy">{title}</h2>
          {description && <p className="text-sm text-navy/70">{description}</p>}
        </div>
        <div>
          {children}
        </div>
      </div>
    </div>
  )
}
