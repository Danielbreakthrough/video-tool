'use client'

import { useMemo, useState } from 'react'
import { Check, Copy, Loader2, Sparkles, Trash2 } from 'lucide-react'
import { toast } from 'sonner'
import { Field, FilePick, SelectField } from '@/components/studio/fields'
import { Button } from '@/components/ui/button'
import { Input } from '@/components/ui/input'
import { Textarea } from '@/components/ui/textarea'
import type { Assets, Connection } from '@/lib/studio-api'
import { uid, type Project } from '@/lib/studio-types'
import type { StoryDetails } from './story-project-details'

export interface StoryDraftScene {
  id: string
  title: string
  narration: string
  visualCue: string
  imagePrompt: string
  imageKey: string
  zoom: 'in' | 'out'
}

function wordsIn(text: string) {
  return text.trim().split(/\s+/).filter(Boolean).length
}

function splitManualScript(script: string, targetWords: number) {
  const targetScenes = Math.max(2, Math.min(60, Math.ceil(targetWords / 95)))
  const chunkSize = Math.max(70, Math.ceil(targetWords / targetScenes))
  const sentences = script
    .trim()
    .split(/\n\s*\n/)
    .flatMap((paragraph) => paragraph.match(/[^.!?]+[.!?]+|[^.!?]+$/g) ?? [])
    .map((sentence) => sentence.trim())
    .filter(Boolean)
  const scenes: string[] = []
  let chunk: string[] = []
  let count = 0
  for (const sentence of sentences) {
    const sentenceWords = wordsIn(sentence)
    if (chunk.length && count + sentenceWords > chunkSize) {
      scenes.push(chunk.join(' '))
      chunk = []
      count = 0
    }
    chunk.push(sentence)
    count += sentenceWords
  }
  if (chunk.length) scenes.push(chunk.join(' '))
  return scenes
}

function sceneFromSaved(scene: Project['scenes'][number], index: number): StoryDraftScene {
  const imagePrompt = scene.imagePrompt || scene.visualCue || ''
  return {
    id: scene.id || uid(),
    title: scene.title || `Scene ${index + 1}`,
    narration: scene.say || scene.text || '',
    visualCue: scene.visualCue || imagePrompt,
    imagePrompt,
    imageKey: scene.imageKey || uid(),
    zoom: scene.zoom || (index % 2 === 0 ? 'in' : 'out'),
  }
}

export function StoryScriptReview({
  details,
  savedScenes,
  draftScenes,
  assets,
  connection,
  onImageChange,
  onDraftChange,
  onDetailsChange,
  onBack,
  onContinue,
}: {
  details: StoryDetails
  savedScenes: Project['scenes']
  draftScenes: StoryDraftScene[]
  assets: Assets
  connection: Connection
  onImageChange: (key: string, file: Blob | null) => void
  onDraftChange: (scenes: StoryDraftScene[]) => void
  onDetailsChange: (details: StoryDetails) => void
  onBack: () => void
  onContinue: () => void
}) {
  const [manualScript, setManualScript] = useState('')
  const [generating, setGenerating] = useState(false)
  const [error, setError] = useState('')
  const [copied, setCopied] = useState(false)
  const targetWords = details.durationMinutes * 130
  const targetScenes = Math.max(2, Math.min(60, Math.ceil(targetWords / 95)))
  const currentWords = useMemo(() => draftScenes.reduce((total, scene) => total + wordsIn(scene.narration), 0), [draftScenes])
  const estimatedMinutes = currentWords / 130
  const missingImages = draftScenes.filter((scene) => !assets.images[scene.imageKey]).length
  const canContinue = draftScenes.length > 0
    && draftScenes.every((scene) => scene.narration.trim() && scene.imagePrompt.trim() && assets.images[scene.imageKey])

  const generate = async () => {
    setGenerating(true)
    setError('')
    try {
      const response = await fetch(`${connection.url}/api/generate-script`, {
        method: 'POST',
        headers: {
          'Content-Type': 'application/json',
          ...(connection.password ? { 'X-Password': connection.password } : {}),
        },
        body: JSON.stringify({
          title: details.title,
          description: details.description,
          durationMinutes: details.durationMinutes,
          language: details.language,
          voice: details.voice,
        }),
      })
      const data = await response.json().catch(() => ({}))
      if (!response.ok) throw new Error(data.error || `Script generation failed (${response.status}).`)
      if (!Array.isArray(data.scenes) || !data.scenes.length) throw new Error('The generated script did not contain any scenes. Please retry or write one manually.')

      const nextDetails = { ...details, title: data.title || details.title, description: data.description || details.description }
      onDetailsChange(nextDetails)
      onDraftChange(data.scenes.map((scene: { title?: string; narration?: string; visualCue?: string; imagePrompt?: string }, index: number) => {
        const visualCue = String(scene.visualCue || '').trim()
        const imagePrompt = String(scene.imagePrompt || visualCue).trim()
        return {
          id: uid(),
          title: String(scene.title || `Scene ${index + 1}`).trim(),
          narration: String(scene.narration || '').trim(),
          visualCue,
          imagePrompt,
          imageKey: uid(),
          zoom: index % 2 === 0 ? 'in' : 'out',
        }
      }))
    } catch (cause) {
      setError(cause instanceof Error ? cause.message : 'Script generation failed. Your manual script is still available.')
    } finally {
      setGenerating(false)
    }
  }

  const useManualScript = () => {
    const parts = splitManualScript(manualScript, targetWords)
    if (!parts.length) {
      setError('Write some narration first, then choose Use this script.')
      return
    }
    if (parts.length > 60) {
      setError('This script creates more than 60 scenes. Add paragraph breaks or shorten the script before using it.')
      return
    }
    onDraftChange(parts.map((narration, index) => {
      const title = `Scene ${index + 1}`
      const imagePrompt = `Create a cinematic still image for this moment: ${narration}`
      return { id: uid(), title, narration, visualCue: imagePrompt, imagePrompt, imageKey: uid(), zoom: index % 2 === 0 ? 'in' : 'out' }
    }))
    setError('')
  }

  const updateScene = (id: string, patch: Partial<StoryDraftScene>) => {
    onDraftChange(draftScenes.map((scene) => scene.id === id ? { ...scene, ...patch } : scene))
  }

  const restoreSavedScript = () => {
    const imageScenes = savedScenes.filter((scene) => scene.type === 'image')
    if (imageScenes.length) onDraftChange(imageScenes.map(sceneFromSaved))
  }

  const scriptText = draftScenes.map((scene, index) => [
    `SCENE ${index + 1}: ${scene.title}`,
    `NARRATION (${details.voice}): ${scene.narration}`,
    `IMAGE PROMPT: ${scene.imagePrompt}`,
    `CAMERA: slow zoom ${scene.zoom}`,
  ].join('\n')).join('\n\n')

  const copyText = async (text: string, successMessage: string) => {
    try {
      await navigator.clipboard.writeText(text)
      toast.success(successMessage)
      return true
    } catch {
      toast.error('Could not copy text. Check clipboard permissions and try again.')
      return false
    }
  }

  const copyScript = async () => {
    const copied = await copyText(scriptText, 'Full script copied to clipboard.')
    if (copied) {
      setCopied(true)
      window.setTimeout(() => setCopied(false), 1600)
    }
  }

  return (
    <section aria-labelledby="script-review-heading" className="flex flex-col gap-6 rounded-2xl border bg-card p-5 shadow-sm md:p-8">
      <div className="flex flex-col gap-2">
        <p className="text-xs font-semibold uppercase tracking-[0.18em] text-marker">Script and storyboard</p>
        <h2 id="script-review-heading" className="text-balance text-2xl font-semibold tracking-tight md:text-3xl">Write, generate, then review</h2>
        <p className="max-w-2xl text-sm leading-relaxed text-muted-foreground">Each scene needs one image. Reuse an uploaded image across scenes or upload a different image for every scene. AI creates the full narration and image prompts, not images.</p>
      </div>

      <div className="flex flex-col gap-4 rounded-xl border bg-background p-4 md:flex-row md:items-center md:justify-between">
        <div className="flex flex-col gap-1">
          <p className="text-sm font-semibold">OpenRouter · openrouter/free</p>
          <p className="max-w-2xl text-xs leading-relaxed text-muted-foreground">Script and image-prompt drafting only. Generated image prompts are ready to copy into an image generator; no paid or image-generation model is used.</p>
        </div>
        <Button type="button" onClick={generate} disabled={generating}>
          {generating ? <Loader2 className="animate-spin" aria-hidden /> : <Sparkles aria-hidden />}
          {generating ? 'Writing scenes…' : 'Generate full script'}
        </Button>
      </div>

      {error && <p role="alert" className="rounded-lg border border-destructive/30 bg-destructive/5 px-4 py-3 text-sm leading-relaxed text-destructive">{error}</p>}

      <div className="flex flex-col gap-3">
        <Field label="Or write the narration yourself" htmlFor="manual-story-script" hint="We split your voiceover into scenes based on the target runtime, then draft a starting image prompt for every scene.">
          <Textarea id="manual-story-script" value={manualScript} rows={5} maxLength={30000} placeholder="A full narration script…" onChange={(event) => setManualScript(event.target.value)} />
        </Field>
        <div className="flex flex-wrap items-center justify-between gap-3">
          <p className="text-xs text-muted-foreground">Target: about {targetWords.toLocaleString()} words · around {targetScenes} scenes · {details.voice}</p>
          <Button type="button" variant="outline" onClick={useManualScript} disabled={!manualScript.trim()}>Use this script</Button>
        </div>
      </div>

      {draftScenes.length > 0 && (
        <div className="flex flex-col gap-4 border-t pt-5">
          <div className="flex flex-wrap items-center justify-between gap-3">
            <div>
              <h3 className="font-semibold">{draftScenes.length} scenes · {draftScenes.length} image slots</h3>
              <p className="text-xs leading-relaxed text-muted-foreground">Estimated narration runtime: {estimatedMinutes.toFixed(1)} min · {missingImages ? `${missingImages} image${missingImages === 1 ? '' : 's'} still needed` : 'all scene images uploaded'} · repeated images are allowed</p>
            </div>
            <div className="flex flex-wrap gap-2">
              {savedScenes.some((scene) => scene.type === 'image') && <Button type="button" size="sm" variant="outline" onClick={restoreSavedScript}>Restore saved script</Button>}
              <Button type="button" size="sm" variant="outline" onClick={copyScript} disabled={!scriptText.trim()}>
                {copied ? <Check aria-hidden /> : <Copy aria-hidden />}
                {copied ? 'Copied script' : 'Copy full script'}
              </Button>
            </div>
          </div>
          {Math.abs(estimatedMinutes - details.durationMinutes) > Math.max(0.5, details.durationMinutes * 0.2) && (
            <p className="rounded-lg bg-muted px-3 py-2 text-xs leading-relaxed text-muted-foreground">Narration length is outside the selected runtime. Adjust the script to get closer to the target.</p>
          )}

          {draftScenes.map((scene, index) => {
            const selectedImage = assets.images[scene.imageKey]
            const imageOptions = [
              { value: 'new', label: 'Upload a new image' },
              ...Object.keys(assets.images).map((key, imageIndex) => ({ value: key, label: (assets.images[key] as File).name || `Uploaded image ${imageIndex + 1}` })),
            ]
            return (
              <article key={scene.id} className="flex flex-col gap-4 rounded-xl border bg-background p-4">
                <div className="flex items-center justify-between gap-3">
                  <div>
                    <p className="text-xs font-medium uppercase tracking-wider text-muted-foreground">Scene {index + 1}</p>
                    <p className="text-sm font-semibold">{scene.title || 'Untitled scene'}</p>
                  </div>
                  <Button type="button" variant="ghost" size="icon-sm" aria-label={`Remove scene ${index + 1}`} onClick={() => onDraftChange(draftScenes.filter((item) => item.id !== scene.id))}><Trash2 aria-hidden /></Button>
                </div>
                <Field label="Scene heading" htmlFor={`scene-title-${scene.id}`}>
                  <Input id={`scene-title-${scene.id}`} maxLength={60} value={scene.title} onChange={(event) => updateScene(scene.id, { title: event.target.value })} />
                </Field>
                <Field label="Full narration" htmlFor={`scene-narration-${scene.id}`}>
                  <Textarea id={`scene-narration-${scene.id}`} rows={5} maxLength={6000} value={scene.narration} onChange={(event) => updateScene(scene.id, { narration: event.target.value })} />
                </Field>
                <Field label="Image prompt" htmlFor={`scene-prompt-${scene.id}`}>
                  <Textarea id={`scene-prompt-${scene.id}`} rows={3} maxLength={1000} value={scene.imagePrompt} onChange={(event) => updateScene(scene.id, { imagePrompt: event.target.value, visualCue: event.target.value })} />
                  <Button type="button" size="sm" variant="outline" className="self-start" onClick={() => copyText(scene.imagePrompt, `Scene ${index + 1} image prompt copied.`)} disabled={!scene.imagePrompt.trim()}>
                    <Copy aria-hidden />
                    Copy image prompt
                  </Button>
                </Field>
                <div className="grid gap-4 sm:grid-cols-2">
                  <SelectField label="Scene motion" value={scene.zoom} onChange={(zoom) => updateScene(scene.id, { zoom })} options={[{ value: 'in', label: 'Slow zoom in' }, { value: 'out', label: 'Slow zoom out' }]} hint="A gentle camera move runs throughout this image scene." />
                  <SelectField label="Use an existing image" value={selectedImage ? scene.imageKey : 'new'} onChange={(key) => updateScene(scene.id, { imageKey: key === 'new' ? uid() : key })} options={imageOptions} hint="Selecting an uploaded image reuses it in this scene." />
                </div>
                <FilePick
                  label={selectedImage ? 'Scene image' : 'Upload scene image'}
                  accept="image/png,image/jpeg,image/webp,image/gif"
                  file={selectedImage}
                  onChange={(file) => file && onImageChange(scene.imageKey, file)}
                  hint="One image is required per scene. Choose different images for distinct moments, or reuse one above."
                />
              </article>
            )
          })}
          <Button type="button" variant="outline" className="self-start" onClick={() => {
            const index = draftScenes.length
            const title = `Scene ${index + 1}`
            const imagePrompt = `Create a cinematic still image for this moment in the story.`
            onDraftChange([...draftScenes, { id: uid(), title, narration: '', visualCue: imagePrompt, imagePrompt, imageKey: uid(), zoom: index % 2 === 0 ? 'in' : 'out' }])
          }}>Add scene</Button>
        </div>
      )}

      <div className="flex flex-col gap-3 border-t pt-5 sm:flex-row sm:items-center sm:justify-between">
        <Button type="button" variant="outline" onClick={onBack}>Back to idea</Button>
        <Button type="button" size="lg" onClick={onContinue} disabled={!canContinue}>Continue to render <span aria-hidden>→</span></Button>
      </div>
    </section>
  )
}
