import { useQuery } from '@tanstack/react-query'
import { api } from '@/api/client'
import type { DetectedPotholeResponse, DetectionsQuery } from '@/types'

export function useDetections(query: DetectionsQuery = {}) {
  const params = new URLSearchParams()
  if (query.device_id) params.set('device_id', query.device_id)
  if (query.severity) params.set('severity', query.severity)
  if (query.status) params.set('status', query.status)
  if (query.limit) params.set('limit', String(query.limit))
  if (query.offset) params.set('offset', String(query.offset))

  return useQuery({
    queryKey: ['detections', query],
    queryFn: async () => {
      const qs = params.toString()
      return api.get(`detections${qs ? `?${qs}` : ''}`).json<DetectedPotholeResponse[]>()
    },
  })
}

export function useDetection(id: string) {
  return useQuery({
    queryKey: ['detection', id],
    queryFn: () => api.get(`detections/${id}`).json<DetectedPotholeResponse>(),
    enabled: !!id,
  })
}
