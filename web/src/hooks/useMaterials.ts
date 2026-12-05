import { useQuery } from '@tanstack/react-query'
import { api } from '@/api/client'
import type { MaterialResponse } from '@/types'

export function useMaterials() {
  return useQuery({
    queryKey: ['materials'],
    queryFn: () => api.get('materials').json<MaterialResponse[]>(),
  })
}
