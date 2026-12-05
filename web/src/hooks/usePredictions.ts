import { useQuery, useMutation, useQueryClient } from '@tanstack/react-query'
import { api } from '@/api/client'
import type { RepairPredictionResponse } from '@/types'

export function usePrediction(detectionId: string) {
  return useQuery({
    queryKey: ['prediction', detectionId],
    queryFn: () => api.get(`predictions/${detectionId}`).json<RepairPredictionResponse>(),
    enabled: !!detectionId,
  })
}

export function useRunPrediction() {
  const queryClient = useQueryClient()

  return useMutation({
    mutationFn: (detectionId: string) =>
      api.post(`predictions/${detectionId}`).json<RepairPredictionResponse>(),
    onSuccess: (_data, detectionId) => {
      queryClient.invalidateQueries({ queryKey: ['prediction', detectionId] })
      queryClient.invalidateQueries({ queryKey: ['detection', detectionId] })
      queryClient.invalidateQueries({ queryKey: ['detections'] })
    },
  })
}
