import { publicEnv } from "@/lib/env"

export class AuthorizedFetchError extends Error {
  status: number

  constructor(status: number, message: string) {
    super(message)
    this.name = "AuthorizedFetchError"
    this.status = status
  }
}

export async function authorizedJsonFetch<T>(
  token: string,
  path: string,
  init: RequestInit = {},
): Promise<T> {
  const headers = new Headers(init.headers ?? {})
  headers.set("Authorization", `Bearer ${token}`)
  if (init.body && !headers.has("Content-Type")) {
    headers.set("Content-Type", "application/json")
  }

  const response = await fetch(`${publicEnv.backendUrl}${path}`, {
    ...init,
    headers,
    cache: "no-store",
  })

  if (!response.ok) {
    const message = await response.text()
    throw new AuthorizedFetchError(response.status, message || `Request failed with ${response.status}`)
  }

  return response.json() as Promise<T>
}

export async function authorizedBlobFetch(token: string, path: string): Promise<Blob> {
  const response = await fetch(`${publicEnv.backendUrl}${path}`, {
    headers: {
      Authorization: `Bearer ${token}`,
    },
    cache: "no-store",
  })

  if (!response.ok) {
    const message = await response.text()
    throw new Error(message || `Request failed with ${response.status}`)
  }

  return response.blob()
}
