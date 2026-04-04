import * as React from "react"

interface TabsProps {
  tabs: string[]
  activeTab: string
  onChange: (tab: string) => void
  className?: string
}

export function Tabs({ tabs, activeTab, onChange, className = "" }: TabsProps) {
  return (
    <div className={`flex items-center gap-2 border-b border-teal/20 ${className}`}>
      {tabs.map((tab) => {
        const isActive = activeTab === tab
        return (
          <button
            key={tab}
            onClick={() => onChange(tab)}
            className={`px-4 py-3 text-sm font-medium transition-colors relative ${
              isActive ? "text-teal" : "text-navy/60 hover:text-navy"
            }`}
          >
            {tab}
            {isActive && (
              <span className="absolute bottom-[-1px] left-0 w-full h-[2px] bg-teal rounded-t-full" />
            )}
          </button>
        )
      })}
    </div>
  )
}
