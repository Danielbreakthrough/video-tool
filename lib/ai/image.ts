import {
  AiError,
  cloudflareSettings,
  mapProviderError,
  modelsFor,
  openRouterSettings,
  parseProvider,
  providerFetch,
  requireProvider,
} from './config'
import type { AiAspect, AiProvider } from './types'

export interface ImageRequest {
  prompt: string
  aspect: AiAspect
  provider: AiProvider
}

export interface GeneratedImage {
  bytes: Buffer
  mime: string
  provider: AiProvider
  model: string
}

const ASPECTS: AiAspect[] = ['16:9', '9:16', '1:1']
const MAX_PROMPT_CHARS = 2000

export function parseImageRequest(raw: unknown): ImageRequest {
  if (!raw || typeof raw !== 'object' || Array.isArray(raw)) throw new AiError('Check the image request.', 400, 'bad_request')
  const data = raw as Record<string, unknown>
  const prompt = typeof data.prompt === 'string' ? data.prompt.trim() : ''
  if (!prompt) throw new AiError('Add an image prompt before generating an image.', 400, 'bad_request')
  if (prompt.length > MAX_PROMPT_CHARS) {
    throw new AiError(`Image prompts are limited to ${MAX_PROMPT_CHARS} characters (FLUX.1 schnell's maximum).`, 400, 'bad_request')
  }
  const aspect = typeof data.aspect === 'string' && (ASPECTS as string[]).includes(data.aspect) ? (data.aspect as AiAspect) : '16:9'
  return { prompt, aspect, provider: parseProvider(data.provider) }
}

function framing(aspect: AiAspect) {
  if (aspect === '9:16') return ' Vertical portrait composition, framed for a 9:16 video.'
  if (aspect === '1:1') return ' Square composition, framed for a 1:1 video.'
  return ' Wide cinematic composition, framed for a 16:9 video.'
}

function buildPrompt(prompt: string, aspect: AiAspect) {
  // FLUX.1 schnell on Workers AI accepts at most 2048 characters.
  const suffix = `${framing(aspect)} Realistic photograph, natural lighting, no text, no captions, no watermarks, no logos.`
  const base = prompt.length + suffix.length > 2048 ? prompt.slice(0, 2048 - suffix.length).trimEnd() : prompt
  return `${base}${suffix}`
}

async function cloudflareImage(prompt: string): Promise<{ bytes: Buffer; mime: string }> {
  const cf = cloudflareSettings()
  const url = `https://api.cloudflare.com/client/v4/accounts/${cf.accountId}/ai/run/${cf.imageModel}`
  const res = await providerFetch(
    'cloudflare',
    url,
    {
      method: 'POST',
      headers: { Authorization: `Bearer ${cf.apiToken}`, 'Content-Type': 'application/json' },
      body: JSON.stringify({
        prompt,
        steps: 4,
        seed: Math.floor(Math.random() * 1_000_000_000) + 1,
      }),
    },
    45_000,
    'image',
  )
  const data = (await res.json().catch(() => null)) as { success?: boolean; result?: unknown; errors?: unknown } | null
  if (!data || typeof data !== 'object') {
    throw new AiError('Cloudflare Workers AI returned an unreadable image response. Try again.', 502, 'invalid_response')
  }
  if (data.success === false) throw mapProviderError('cloudflare', 400, data, 'image')
  const result = data.result as { image?: unknown; images?: unknown } | null
  const base64 =
    result && typeof result.image === 'string'
      ? result.image
      : result && Array.isArray(result.images) && typeof result.images[0] === 'string'
        ? (result.images[0] as string)
        : ''
  if (!base64) throw new AiError('Cloudflare Workers AI did not return an image. Try again.', 502, 'invalid_response')
  const bytes = Buffer.from(base64, 'base64')
  if (!bytes.length) throw new AiError('Cloudflare Workers AI returned an empty image. Try again.', 502, 'invalid_response')
  return { bytes, mime: 'image/jpeg' }
}

async function openRouterImage(prompt: string, aspect: AiAspect): Promise<{ bytes: Buffer; mime: string }> {
  const or = openRouterSettings()
  const res = await providerFetch(
    'openrouter',
    'https://openrouter.ai/api/v1/images',
    {
      method: 'POST',
      headers: {
        Authorization: `Bearer ${or.apiKey}`,
        'Content-Type': 'application/json',
        'X-Title': 'Image Story Studio',
      },
      body: JSON.stringify({
        model: or.imageModel,
        prompt,
        response_format: 'b64_json',
        aspect_ratio: aspect,
        n: 1,
      }),
    },
    55_000,
    'image',
  )
  const data = (await res.json().catch(() => null)) as
    | { data?: { b64_json?: unknown; url?: unknown; media_type?: unknown }[] }
    | null
  const first = Array.isArray(data?.data) ? data.data[0] : null
  if (!first) throw new AiError('OpenRouter did not return an image. Try again.', 502, 'invalid_response')
  let mime = typeof first.media_type === 'string' && first.media_type.startsWith('image/') ? first.media_type : 'image/png'

  if (typeof first.b64_json === 'string' && first.b64_json) {
    const bytes = Buffer.from(first.b64_json.replace(/^data:[^,]+,/, ''), 'base64')
    if (!bytes.length) throw new AiError('OpenRouter returned an empty image. Try again.', 502, 'invalid_response')
    return { bytes, mime }
  }

  if (typeof first.url === 'string' && /^https:\/\//.test(first.url)) {
    try {
      const imageRes = await fetch(first.url, { cache: 'no-store', signal: AbortSignal.timeout(30_000) })
      if (!imageRes.ok) throw new Error('download failed')
      const bytes = Buffer.from(await imageRes.arrayBuffer())
      if (!bytes.length) throw new Error('empty image')
      const contentType = imageRes.headers.get('content-type')
      if (contentType?.startsWith('image/')) mime = contentType.split(';')[0]
      return { bytes, mime }
    } catch {
      throw new AiError('OpenRouter generated an image but it could not be downloaded. Try again.', 502, 'provider_error')
    }
  }

  throw new AiError('OpenRouter returned an image response without image data. Try again.', 502, 'invalid_response')
}

export async function generateSceneImage(request: ImageRequest): Promise<GeneratedImage> {
  const { prompt, aspect, provider } = request
  requireProvider(provider)
  const model = modelsFor(provider).image
  const fullPrompt = buildPrompt(prompt, aspect)
  const { bytes, mime } = provider === 'cloudflare'
    ? await cloudflareImage(fullPrompt)
    : await openRouterImage(fullPrompt, aspect)
  return { bytes, mime, provider, model }
}
