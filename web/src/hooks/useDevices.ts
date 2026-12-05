import { useQuery } from '@tanstack/react-query'
import { api } from '@/api/client'
import type { DeviceResponse } from '@/types'

export function useDevices() {
  return useQuery({
    queryKey: ['devices'],
    queryFn: () => api.get('devices').json<DeviceResponse[]>(),
  })
}
