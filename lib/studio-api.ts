import type { Project } from './studio-types'

const API_KEY = 'wbs-api-url'
const PW_KEY = 'wbs-password'

const PUBLIC_APP_PASSWORD = process.env.NEXT_PUBLIC_APP_PASSWORD || ''

export interface Connection {
  url: string
  password: string
}

export function defaultApiUrl() {
  return (process.env.NEXT_PUBLIC_API_URL || '/backend').replace(/\/$/, '')
}

export function loadConnection(): Connection {
  if (typeof window === 'undefined') {
    return {
      url: defaultApiUrl(),
      password: PUBLIC_APP_PASSWORD,
    }
  }

  return {
    url: (localStorage.getItem(API_KEY) || defaultApiUrl()).replace(/\/$/, ''),
    password: localStorage.getItem(PW_KEY) || PUBLIC_APP_PASSWORD,
  }
}

export function saveConnection(c: Connection) {
  localStorage.setItem(API_KEY, c.url.replace(/\/$/, '') || defaultApiUrl())
  localStorage.setItem(PW_KEY, c.password)
}

export interface Health {
  ok: boolean
  ffmpeg: boolean
  fonts: number
  passwordRequired: boolean
  busy: number
}

export interface Chapter {
  t: number
  label: string
  stamp: string
}

export interface JobStatus {
  id: string
  status: 'queued' | 'running' | 'done' | 'error' | 'cancelled'
  progress: number
  message: string
  log?: string
  warnings: string[]
  title: string
  elapsed?: number
  files?: string[]
  report?: {
    duration: number
    chapters: Chapter[]
    boards: number
    width: number
    height: number
    warnings: string[]
  }
}

export class ApiError extends Error {
  status: number

  constructor(message: string, status: number) {
    super(message)
    this.status = status
  }
}

async function call<T>(
  c: Connection,
  path: string,
  init: RequestInit = {},
): Promise<T> {
  let res: Response

  try {
    res = await fetch(`${c.url}${path}`, {
      ...init,
      headers: {
        ...(init.headers || {}),
        ...(c.password ? { 'X-Password': c.password } : {}),
      },
    })
  } catch {
    throw new ApiError(
      'Cannot reach the render server. Check the server URL, or wake it up on Render.',
      0,
    )
  }

  const data = await res.json().catch(() => ({}))

  if (!res.ok) {
    throw new ApiError(data.error || `Server error (${res.status})`, res.status)
  }

  return data as T
}

export const fetchHealth = (c: Connection) =>
  call<Health>(c, '/api/health')

export const checkAuth = (c: Connection) =>
  call<{ ok: boolean }>(c, '/api/auth', { method: 'POST' })

export const fetchJob = (c: Connection, id: string) =>
  call<JobStatus>(c, `/api/jobs/${id}`)

export const cancelJob = (c: Connection, id: string) =>
  call<JobStatus>(c, `/api/jobs/${id}/cancel`, { method: 'POST' })

export function fileUrl(
  c: Connection,
  id: string,
  kind: 'video' | 'srt' | 'thumb',
  download = false,
) {
  const q = new URLSearchParams()

  if (c.password) q.set('pw', c.password)
  if (download) q.set('download', '1')

  const qs = q.toString()

  return `${c.url}/api/jobs/${id}/${kind}${qs ? `?${qs}` : ''}`
}

export interface Assets {
  images: Record<string, Blob>
  characters: Record<string, Blob>
  music?: Blob
  logo?: Blob
  hand?: Blob
}

function fileFrom(blob: Blob, fallback: string) {
  const named = blob as File

  return named.name
    ? named
    : new File([blob], fallback, { type: blob.type })
}

export async function startRender(
  c: Connection,
  project: Project,
  assets: Assets,
) {
  const form = new FormData()

  form.append('project', JSON.stringify(project))

  for (const s of project.scenes) {
    if (
      (s.type === 'image' || s.type === 'sketch') &&
      s.imageKey &&
      assets.images[s.imageKey]
    ) {
      form.append(
        `img_${s.imageKey}`,
        fileFrom(assets.images[s.imageKey], `${s.imageKey}.png`),
      )
    }
  }

  for (const character of project.characters ?? []) {
    const image = assets.characters[character.id]

    if (image) {
      form.append(
        `character_${character.id}`,
        fileFrom(image, `${character.id}.png`),
      )
    }
  }

  if (assets.music) {
    form.append('music', fileFrom(assets.music, 'music.mp3'))
  }

  if (assets.logo) {
    form.append('logo', fileFrom(assets.logo, 'logo.png'))
  }

  if (assets.hand) {
    form.append('hand', fileFrom(assets.hand, 'hand.png'))
  }

  return call<{ id: string }>(c, '/api/generate', {
    method: 'POST',
    body: form,
  })
}
