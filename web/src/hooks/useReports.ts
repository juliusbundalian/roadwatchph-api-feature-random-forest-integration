import { useQuery } from '@tanstack/react-query'
import { api } from '@/api/client'
import type { ReportResponse } from '@/types'

export function useReport(detectionId: string) {
  return useQuery({
    queryKey: ['report', detectionId],
    queryFn: () => api.get(`reports/${detectionId}?format=json`).json<ReportResponse>(),
    enabled: !!detectionId,
  })
}

export function getReportPdfUrl(detectionId: string) {
  const base = import.meta.env.VITE_API_URL ?? 'http://localhost:8000'
  return `${base}/reports/${detectionId}?format=pdf`
}
