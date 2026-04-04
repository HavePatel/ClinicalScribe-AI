"use client"

import { createBrowserClient } from "@supabase/auth-helpers-nextjs"
import { publicEnv } from "@/lib/env"

export function createClient() {
  return createBrowserClient(publicEnv.supabaseUrl, publicEnv.supabaseAnonKey)
}
