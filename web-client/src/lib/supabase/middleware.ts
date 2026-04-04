import { createServerClient } from "@supabase/ssr"
import { NextResponse, type NextRequest } from "next/server"
import type { CookieOptions } from "@supabase/ssr"

import { publicEnv } from "@/lib/env"

const PUBLIC_PATHS = ["/sign-in", "/auth/callback"]
const WELCOME_PATH = "/welcome"
const ENROLLMENT_PATH = "/settings"

export async function updateSession(request: NextRequest) {
  let response = NextResponse.next({
    request: {
      headers: request.headers,
    },
  })

  const supabase = createServerClient(publicEnv.supabaseUrl, publicEnv.supabaseAnonKey, {
    cookies: {
      getAll() {
        return request.cookies.getAll()
      },
      setAll(cookiesToSet: Array<{ name: string; value: string; options: CookieOptions }>) {
        cookiesToSet.forEach(({ name, value }: { name: string; value: string; options: CookieOptions }) =>
          request.cookies.set(name, value),
        )
        response = NextResponse.next({
          request: {
            headers: request.headers,
          },
        })
        cookiesToSet.forEach(({ name, value, options }: { name: string; value: string; options: CookieOptions }) =>
          response.cookies.set(name, value, options),
        )
      },
    },
  })

  const {
    data: { user },
  } = await supabase.auth.getUser()
  const {
    data: { session },
  } = await supabase.auth.getSession()

  const isPublicPath = PUBLIC_PATHS.some(
    (path) => request.nextUrl.pathname === path || request.nextUrl.pathname.startsWith(`${path}/`),
  )

  if (!user && request.nextUrl.pathname !== "/" && !isPublicPath) {
    const url = request.nextUrl.clone()
    url.pathname = "/"
    url.searchParams.set("next", request.nextUrl.pathname + request.nextUrl.search)
    return NextResponse.redirect(url)
  }

  if (!user || !session?.access_token) {
    return response
  }

  if (request.nextUrl.pathname === "/sign-in") {
    const url = request.nextUrl.clone()
    url.pathname = "/dashboard"
    url.search = ""
    return NextResponse.redirect(url)
  }

  try {
    const doctorResponse = await fetch(`${publicEnv.backendUrl}/doctors/me`, {
      headers: {
        Authorization: `Bearer ${session.access_token}`,
      },
      cache: "no-store",
    })

    if (!doctorResponse.ok) {
      return response
    }

    const doctorProfile = (await doctorResponse.json()) as {
      hospital_name?: string | null
      medical_specialty?: string | null
      voiceprint?: unknown
    }

    const hasBranding = Boolean(doctorProfile.hospital_name) && Boolean(doctorProfile.medical_specialty)
    const hasVoiceprint =
      (Array.isArray(doctorProfile.voiceprint) && doctorProfile.voiceprint.length > 0) ||
      (typeof doctorProfile.voiceprint === "string" && doctorProfile.voiceprint.trim().length > 2)
    const pathname = request.nextUrl.pathname

    if (pathname === "/") {
      const url = request.nextUrl.clone()
      url.pathname = !hasBranding ? WELCOME_PATH : hasVoiceprint ? "/dashboard" : ENROLLMENT_PATH
      url.search = ""
      return NextResponse.redirect(url)
    }

    if (!hasBranding && pathname !== WELCOME_PATH) {
      const url = request.nextUrl.clone()
      url.pathname = WELCOME_PATH
      url.search = ""
      return NextResponse.redirect(url)
    }

    if (hasBranding && !hasVoiceprint && pathname !== ENROLLMENT_PATH && pathname !== WELCOME_PATH) {
      const url = request.nextUrl.clone()
      url.pathname = ENROLLMENT_PATH
      url.search = ""
      return NextResponse.redirect(url)
    }

    if (hasBranding && pathname === WELCOME_PATH) {
      const url = request.nextUrl.clone()
      url.pathname = hasVoiceprint ? "/dashboard" : ENROLLMENT_PATH
      url.search = ""
      return NextResponse.redirect(url)
    }

    if (hasBranding && hasVoiceprint && pathname === ENROLLMENT_PATH) {
      const url = request.nextUrl.clone()
      url.pathname = "/dashboard"
      url.search = ""
      return NextResponse.redirect(url)
    }
  } catch {
    return response
  }

  return response
}
