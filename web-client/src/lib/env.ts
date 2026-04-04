const requiredPublicEnv = {
  NEXT_PUBLIC_SUPABASE_URL: process.env.NEXT_PUBLIC_SUPABASE_URL,
  NEXT_PUBLIC_SUPABASE_ANON_KEY: process.env.NEXT_PUBLIC_SUPABASE_ANON_KEY,
  NEXT_PUBLIC_BACKEND_URL: process.env.NEXT_PUBLIC_BACKEND_URL,
}

for (const [key, value] of Object.entries(requiredPublicEnv)) {
  if (!value) {
    throw new Error(`Missing required environment variable: ${key}`)
  }
}

export const publicEnv = {
  supabaseUrl: requiredPublicEnv.NEXT_PUBLIC_SUPABASE_URL as string,
  supabaseAnonKey: requiredPublicEnv.NEXT_PUBLIC_SUPABASE_ANON_KEY as string,
  backendUrl: requiredPublicEnv.NEXT_PUBLIC_BACKEND_URL as string,
}

export function toWebSocketUrl(pathname: string): string {
  const backendUrl = new URL(publicEnv.backendUrl)
  backendUrl.protocol = backendUrl.protocol === "https:" ? "wss:" : "ws:"
  backendUrl.pathname = pathname
  backendUrl.search = ""
  return backendUrl.toString()
}
