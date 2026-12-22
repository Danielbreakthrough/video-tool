'use client'

import { useState } from 'react'
import useSWR from 'swr'
import { toast } from 'sonner'
import { Check, Clapperboard, Copy, Download, FileText, ImageIcon, Loader2, Square } from 'lucide-react'
import { Button } from '@/components/ui/button'
import { cancelJob, fetchJob, fileUrl, startRender, type Connection, type JobStatus } from '@/lib/studio-api'
import { estimateSeconds, formatTime, projectNotices, sceneNotices } from '@/lib/studio-estimate'
import type { Studio } from '@/hooks/use-studio'
import { NoticeList } from './fields'

function Chapters({ job }: { job: JobStatus }) {
  const [copied, setCopied] = useState(false)
  const chapters = job.report?.chapters ?? []
  if (!chapters.length) return null
  const text = chapters.map((c) => `${c.stamp} ${c.label}`).join('\n')
  return (
    <div className="flex flex-col gap-2">
      <div className="flex items-center justify-between">
        <h3 className="text-sm font-semibold">YouTube chapters</h3>
        <Button
          variant="ghost"
          size="xs"
          onClick={async () => {
            await navigator.clipboard.writeText(text)
            setCopied(true)
            setTimeout(() => setCopied(false), 1500)
          }}
        >
          {copied ? <Check aria-hidden /> : <Copy aria-hidden />}
          {copied ? 'Copied' : 'Copy'}
        </Button>
      </div>
      <pre className="max-h-40 overflow-auto rounded-md bg-muted p-3 font-mono text-xs leading-relaxed">{text}</pre>
      {chapters.length < 3 && <p className="text-xs text-muted-foreground">YouTube needs at least 3 chapters starting at 0:00 to show them.</p>}
    </div>
  )
}

export function RenderPanel({ studio, connection, onNeedConnection }: { studio: Studio; connection: Connection; onNeedConnection: () => void }) {
  const { project, assets } = studio
  const [jobId, setJobId] = useState<string | null>(null)
  const [starting, setStarting] = useState(false)

  const { data: job } = useSWR(jobId ? ['job', jobId, connection.url] : null, () => fetchJob(connection, jobId!), {
    refreshInterval: (j) => (j && ['done', 'error', 'cancelled'].includes(j.status) ? 0 : 1500),
  })

  const missingImages = project.scenes.filter((s) => (s.type === 'image' || s.type === 'sketch') && !(s.imageKey && assets.images[s.imageKey])).length
  const notices = projectNotices(project, missingImages)
  const sceneErrors = project.scenes.filter((s) => sceneNotices(project, s, !!(s.imageKey && assets.images[s.imageKey])).some((n) => n.severity === 'error'))
  const blocked = sceneErrors.length > 0
  const running = job && (job.status === 'queued' || job.status === 'running')

  const render = async () => {
    setStarting(true)
    try {
      const { id } = await startRender(connection, project, assets)
      setJobId(id)
    } catch (e) {
      const err = e as Error & { status?: number }
      toast.error(err.message)
      if (err.status === 0 || err.status === 401) onNeedConnection()
    } finally {
      setStarting(false)
    }
  }

  return (
    <section aria-labelledby="render-heading" className="flex flex-col gap-4 rounded-xl border bg-card p-4">
      <div className="flex items-baseline justify-between">
        <h2 id="render-heading" className="font-hand text-2xl font-bold">
          Render
        </h2>
        <span className="text-sm text-muted-foreground">{`about ${formatTime(estimateSeconds(project))}`}</span>
      </div>

      <NoticeList notices={notices} />
      {blocked && (
        <p className="text-sm text-destructive">
          {`Fix scene${sceneErrors.length > 1 ? 's' : ''} ${sceneErrors.map((s) => project.scenes.indexOf(s) + 1).join(', ')} before rendering.`}
        </p>
      )}

      {running ? (
        <div className="flex flex-col gap-3" aria-live="polite">
          <div className="flex items-center justify-between text-sm">
            <span className="flex items-center gap-2">
              <Loader2 className="size-4 animate-spin" aria-hidden />
              {job.message}
            </span>
            <span className="tabular-nums text-muted-foreground">{`${Math.round(job.progress)}%`}</span>
          </div>
          <div className="h-2 overflow-hidden rounded-full bg-muted" role="progressbar" aria-valuenow={Math.round(job.progress)} aria-valuemin={0} aria-valuemax={100} aria-label="Render progress">
            <div className="h-full rounded-full bg-marker transition-[width] duration-500" style={{ width: `${job.progress}%` }} />
          </div>
          <Button
            variant="outline"
            onClick={async () => {
              await cancelJob(connection, job.id).catch(() => {})
              setJobId(null)
            }}
          >
            <Square aria-hidden />
            Cancel
          </Button>
        </div>
      ) : (
        <Button size="lg" className="h-11 bg-marker text-marker-foreground hover:bg-marker/90" onClick={render} disabled={starting || blocked}>
          {starting ? <Loader2 className="animate-spin" aria-hidden /> : <Clapperboard aria-hidden />}
          {starting ? 'Uploading…' : job?.status === 'done' ? 'Render again' : 'Render video'}
        </Button>
      )}

      {job?.status === 'error' && (
        <div className="flex flex-col gap-2 rounded-md border border-destructive/30 bg-destructive/5 p-3 text-sm text-destructive">
          <p className="font-medium">{job.message}</p>
          {job.log && <pre className="max-h-40 overflow-auto whitespace-pre-wrap font-mono text-xs">{job.log}</pre>}
        </div>
      )}

      {job && job.warnings?.length > 0 && <NoticeList notices={job.warnings.map((w) => ({ severity: 'warn' as const, message: w }))} />}

      {job?.status === 'done' && (
        <div className="flex flex-col gap-4">
          <video key={job.id} controls className="w-full rounded-lg bg-foreground" src={fileUrl(connection, job.id, 'video')}>
            <track kind="captions" src={fileUrl(connection, job.id, 'srt')} />
          </video>
          <p className="text-xs text-muted-foreground">
            {`${formatTime(job.report?.duration ?? 0)} long · ${job.report?.boards ?? 0} boards · ${job.report?.width}×${job.report?.height} · rendered in ${formatTime(job.elapsed ?? 0)}`}
          </p>
          <div className="grid grid-cols-3 gap-2">
            <Button render={<a href={fileUrl(connection, job.id, 'video', true)} download />} nativeButton={false}>
              <Download aria-hidden />
              MP4
            </Button>
            <Button variant="outline" render={<a href={fileUrl(connection, job.id, 'srt', true)} download />} nativeButton={false} disabled={!job.files?.includes('srt')}>
              <FileText aria-hidden />
              SRT
            </Button>
            <Button variant="outline" render={<a href={fileUrl(connection, job.id, 'thumb', true)} download />} nativeButton={false} disabled={!job.files?.includes('thumb')}>
              <ImageIcon aria-hidden />
              Thumb
            </Button>
          </div>
          {job.files?.includes('thumb') && (
            <img src={fileUrl(connection, job.id, 'thumb') || '/placeholder.svg'} alt="Generated YouTube thumbnail" className="w-full rounded-md border" />
          )}
          <Chapters job={job} />
        </div>
      )}
    </section>
  )
}
