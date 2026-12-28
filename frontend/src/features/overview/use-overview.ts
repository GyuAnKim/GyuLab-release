import { useQuery } from '@tanstack/react-query'
import { gyulabApi } from '@/api/client'

export function useOverviewQuery() {
  return useQuery({
    queryKey: ['overview'],
    queryFn: gyulabApi.getOverview,
  })
}
