'use client'

import { useState } from 'react'
import { Loader2 } from 'lucide-react'
import { toast } from 'sonner'
import { Button } from '@/components/ui/button'
import { Dialog, DialogContent, DialogDescription, DialogFooter, DialogHeader, DialogTitle } from '@/components/ui/dialog'
import { Input } from '@/components/ui/input'
import { checkAuth, defaultApiUrl, fetchHealth, type Connection } from '@/lib/studio-api'
import { Field } from './fields'

export function ConnectionDialog({
  open,
  onOpenChange,
  connection,
  onSave,
}: {
  open: boolean
  onOpenChange: (v: boolean) => void
  connection: Connection
  onSave: (c: Connection) => void
}) {
  const [url, setUrl] = useState(connection.url)
  const [password, setPassword] = useState(connection.password)
  const [testing, setTesting] = useState(false)

  const test = async () => {
    setTesting(true)
    const c = { url: url.trim().replace(/\/$/, '') || defaultApiUrl(), password }
    try {
      const h = await fetchHealth(c)
      if (h.passwordRequired) await checkAuth(c)
      if (!h.ffmpeg) toast.warning('Connected, but ffmpeg is missing on the server.')
      else toast.success('Connected to the render server.')
      onSave(c)
      onOpenChange(false)
    } catch (e) {
      toast.error((e as Error).message)
    } finally {
      setTesting(false)
    }
  }

  return (
    <Dialog open={open} onOpenChange={onOpenChange}>
      <DialogContent>
        <DialogHeader>
          <DialogTitle>Render server</DialogTitle>
          <DialogDescription>
            The Python backend that draws and encodes your video. Use your Render URL in production. Free Render servers sleep, so the first call can take about a minute.
          </DialogDescription>
        </DialogHeader>
        <form
          className="flex flex-col gap-4"
          onSubmit={(e) => {
            e.preventDefault()
            test()
          }}
        >
          <Field label="Server URL" htmlFor="api-url" hint={`Default: ${defaultApiUrl()}`}>
            <Input id="api-url" value={url} onChange={(e) => setUrl(e.target.value)} placeholder="https://your-api.onrender.com" />
          </Field>
          <Field label="Password" htmlFor="api-pw" hint="Matches APP_PASSWORD on the server. Saved only in this browser.">
            <Input id="api-pw" type="password" value={password} onChange={(e) => setPassword(e.target.value)} autoComplete="current-password" />
          </Field>
          <DialogFooter>
            <Button type="submit" disabled={testing}>
              {testing && <Loader2 className="animate-spin" aria-hidden />}
              Test & save
            </Button>
          </DialogFooter>
        </form>
      </DialogContent>
    </Dialog>
  )
}
