import { useState } from 'react'
import { useQueryClient } from '@tanstack/react-query'
import { api } from '@/api/client'
import { useAuthStore } from '@/store/authStore'
import { useDevices } from '@/hooks/useDevices'
import { Button } from '@/components/ui/button'
import { Card, CardContent, CardHeader, CardTitle } from '@/components/ui/card'
import { Dialog, DialogHeader, DialogTitle, DialogDescription } from '@/components/ui/dialog'
import { HugeiconsIcon } from '@hugeicons/react'
import { PlusSignIcon } from '@hugeicons/core-free-icons'
import type { DeviceRegisterSuccess } from '@/types'

export default function DeviceRegister() {
  const [label, setLabel] = useState('')
  const [modalOpen, setModalOpen] = useState(false)
  const [error, setError] = useState('')
  const [loading, setLoading] = useState(false)
  const [justRegistered, setJustRegistered] = useState(false)
  const setCredentials = useAuthStore((s) => s.setCredentials)
  const { data: devices, isLoading } = useDevices()
  const queryClient = useQueryClient()

  async function handleSubmit(e: React.FormEvent) {
    e.preventDefault()
    setLoading(true)
    setError('')

    try {
      const res = await api
        .post('devices', { json: { label } })
        .json<DeviceRegisterSuccess>()
      setCredentials(res.device_id, res.api_key)
      setModalOpen(false)
      setLabel('')
      setJustRegistered(true)
      queryClient.invalidateQueries({ queryKey: ['devices'] })
      setTimeout(() => setJustRegistered(false), 3000)
    } catch {
      setError('Failed to register device.')
    } finally {
      setLoading(false)
    }
  }

  return (
    <>
      <Card>
        <CardHeader className="flex flex-row items-center justify-between">
          <CardTitle>Registered Devices</CardTitle>
          <Button onClick={() => setModalOpen(true)}>
            <HugeiconsIcon icon={PlusSignIcon} className="size-4" />
            Add Device
          </Button>
        </CardHeader>
        <CardContent>
          {justRegistered && (
            <p className="mb-4 rounded-md border border-success-border bg-success-bg px-4 py-2 text-sm text-success-foreground">
              Device registered successfully!
            </p>
          )}
          {isLoading ? (
            <p className="text-sm text-muted-foreground">Loading...</p>
          ) : !devices?.length ? (
            <p className="text-sm text-muted-foreground">No devices registered yet.</p>
          ) : (
            <div className="grid gap-4 sm:grid-cols-2 xl:grid-cols-3">
              {devices.map((d) => (
                <Card key={d.device_id} className="border">
                  <CardContent className="p-4">
                    <div className="flex items-center gap-2">
                      <span className="size-2 rounded-full bg-success" />
                      <span className="text-xs font-medium text-success">Active</span>
                    </div>
                    <p className="mt-2 font-medium">{d.label}</p>
                    <p className="mt-1 font-mono text-xs text-muted-foreground">
                      {d.device_id}
                    </p>
                    <p className="mt-1 text-xs text-muted-foreground">
                      Registered {new Date(d.registered_at).toLocaleDateString()}
                    </p>
                  </CardContent>
                </Card>
              ))}
            </div>
          )}
        </CardContent>
      </Card>

      <Dialog open={modalOpen} onOpenChange={setModalOpen}>
        <DialogHeader>
          <DialogTitle>Register Device</DialogTitle>
          <DialogDescription>
            Create a new device and generate an API key.
          </DialogDescription>
        </DialogHeader>
        <form onSubmit={handleSubmit} className="space-y-4">
          <div className="space-y-2">
            <label htmlFor="label" className="text-sm font-medium">
              Device Label
            </label>
            <input
              id="label"
              type="text"
              value={label}
              onChange={(e) => setLabel(e.target.value)}
              placeholder="e.g. vehicle-route-01"
              required
              autoFocus
              className="w-full rounded-md border border-input bg-background px-3 py-2 text-sm ring-offset-background focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring"
            />
          </div>

          {error && <p className="text-sm text-destructive">{error}</p>}

          <div className="flex justify-end gap-3">
            <Button type="button" variant="outline" onClick={() => setModalOpen(false)}>
              Cancel
            </Button>
            <Button type="submit" disabled={loading}>
              {loading ? 'Registering...' : 'Register'}
            </Button>
          </div>
        </form>
      </Dialog>
    </>
  )
}
